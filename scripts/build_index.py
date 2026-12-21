#!/usr/bin/env python3
"""Build the public index of AI contribution policies for popular GitHub repositories.

Finds the most starred repositories per language with the GitHub search API
(in star ranges, so each search stays small), lists their policy files with
batched GraphQL queries, downloads the files from raw.githubusercontent.com and
classifies them with the same code as the command line tool.

Rate limits: one GraphQL point per batch of repositories, files from raw (no API
cost), a blob cache keyed by git object id (unchanged files are never fetched
twice), the previous index as a cache (unchanged repositories are not read
again), a pause between calls and a time budget.

    python3 scripts/build_index.py --out site/data --previous https://claniel.github.io/ai-contribution-policy/data/index.json
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import gzip
import hashlib
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "ai-contribution-policy", "scripts"))
import ai_contribution_policy as acp  # noqa: E402

LANGUAGES = [
    "Python", "JavaScript", "TypeScript", "Go", "Rust", "Java", "C++", "C", "C#", "PHP", "Ruby", "Kotlin",
    "Swift", "Shell", "Dart", "Scala", "Elixir", "Haskell", "Lua", "Zig", "Nix", "Julia", "OCaml", "Clojure",
]
STAR_RANGES = ["stars:>=50000", "stars:20000..49999", "stars:10000..19999", "stars:5000..9999", "stars:2000..4999", "stars:1000..1999"]
SEARCH = """
query($q: String!, $after: String) {
  rateLimit { cost remaining resetAt }
  search(query: $q, type: REPOSITORY, first: 100, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { ... on Repository { nameWithOwner stargazerCount isArchived isFork isPrivate } }
  }
}
"""
# Any change to the rules reads every repository again (files still come from the blob cache).
with open(acp.__file__, "rb") as _fh:
    RULES_ID = hashlib.sha1(_fh.read()).hexdigest()[:10]
REFRESH_DAYS = 28  # read a repository again after this long even when its files did not change
EVIDENCE_KEEP = 3


def log(*args) -> None:
    print(*args, file=sys.stderr, flush=True)


class Pacer:
    """Keeps GraphQL use polite: a pause between calls and a wait when the budget runs low."""

    def __init__(self, gh: acp.GitHub, pause: float, floor: int = 60):
        self.gh = gh
        self.pause = pause
        self.floor = floor

    def query(self, query: str, variables: Optional[dict] = None) -> dict:
        if self.gh.remaining is not None and self.gh.remaining < self.floor and self.gh.reset_at:
            reset = datetime.strptime(self.gh.reset_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            wait = (reset - datetime.now(timezone.utc)).total_seconds() + 5
            if wait > 0:
                log(f"GraphQL budget low ({self.gh.remaining} left), waiting {int(wait)}s")
                time.sleep(min(wait, 3700))
        for attempt in range(3):
            try:
                data = self.gh.graphql(query, variables)
                time.sleep(self.pause)
                return data
            except acp.CheckError as error:
                if attempt == 2:
                    raise
                log(f"GraphQL failed ({error}), trying again")
                time.sleep(10 * (attempt + 1))
        return {}


def discover(pacer: Pacer, languages: List[str], per_language: int, overall: int, min_stars: int) -> Dict[str, int]:
    """owner/name -> stars for the most starred repositories per language and overall."""
    found: Dict[str, int] = {}

    def run(base: str, quota: int) -> int:
        added = 0
        for stars in STAR_RANGES:
            low = int(stars.split(":")[1].lstrip(">=").split("..")[0])
            if low < min_stars and not stars.startswith("stars:>="):
                break
            after = None
            while added < quota:
                data = pacer.query(SEARCH, {"q": f"{base} {stars} archived:false fork:false sort:stars-desc", "after": after})
                search = data.get("search") or {}
                for node in search.get("nodes") or []:
                    if not node or node.get("isArchived") or node.get("isFork") or node.get("isPrivate"):
                        continue
                    if node["nameWithOwner"] not in found and added < quota:
                        found[node["nameWithOwner"]] = node["stargazerCount"]
                        added += 1
                info = search.get("pageInfo") or {}
                if not info.get("hasNextPage"):
                    break
                after = info.get("endCursor")
            if added >= quota:
                break
        return added

    if overall:
        log(f"overall: {run('is:public', overall)} repositories")
    for language in languages:
        quoted = f'"{language}"' if " " in language else language
        log(f"{language}: {run(f'language:{quoted}', per_language)} repositories")
    return found


def chunks(items: List[str], size: int):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def list_batch(pacer: Pacer, repos: List[str]) -> Dict[str, acp.RepoFiles]:
    """Policy files of several repositories in one GraphQL query (about one point)."""
    import json as _json

    parts = []
    owners = sorted({r.split("/")[0] for r in repos}, key=str.lower)
    for i, repo in enumerate(repos):
        owner, name = repo.split("/")
        parts.append(f"r{i}: repository(owner: {_json.dumps(owner)}, name: {_json.dumps(name)}) "
                     f"{{ {acp.REPO_FIELDS} {acp.tree_fields(acp.DIR_ALIASES)} }}")
    for i, owner in enumerate(owners):
        parts.append(f"c{i}: repository(owner: {_json.dumps(owner)}, name: \".github\") "
                     f"{{ defaultBranchRef {{ target {{ oid }} }} {acp.tree_fields(('', '.github', 'docs'))} }}")
    data = pacer.query("query { rateLimit { cost remaining resetAt } " + " ".join(parts) + " }")
    community = {owner.lower(): data.get(f"c{i}") for i, owner in enumerate(owners)}
    out: Dict[str, acp.RepoFiles] = {}
    for i, repo in enumerate(repos):
        node = data.get(f"r{i}")
        if not node:
            continue
        out[repo] = acp.repo_files_from_graphql(node, community.get(repo.split("/")[0].lower()))
    return out


class BlobCache:
    """Files by git object id, gzipped on disk. An object id never changes its content."""

    def __init__(self, folder: Optional[str]):
        self.folder = folder
        self.hits = 0
        if folder:
            os.makedirs(folder, exist_ok=True)

    def _path(self, oid: str) -> str:
        return os.path.join(self.folder or "", oid[:2], oid + ".gz")

    def get(self, oid: str) -> Optional[str]:
        if not self.folder:
            return None
        try:
            with gzip.open(self._path(oid), "rt", encoding="utf-8") as fh:
                self.hits += 1
                return fh.read()
        except OSError:
            return None

    def put(self, oid: str, text: str) -> None:
        if not self.folder:
            return
        path = self._path(oid)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as fh:
            fh.write(text)


def signature(info: acp.RepoFiles) -> str:
    parts = [acp.__version__, RULES_ID] + sorted(f"{f.path}:{f.oid}" for f in info.files)
    return hashlib.sha1("\n".join(parts).encode()).hexdigest()[:16]


def entry_for(info: acp.RepoFiles, policy: acp.Policy, stars: int, today: str) -> dict:
    keep = [e for e in policy.evidence if e.signal == policy.verdict] or policy.evidence
    if policy.mixed:  # the milder rule first, then the lines that ban some AI use
        keep = keep[:1] + [e for e in policy.evidence if e.signal == "forbids"]
    entry = {
        "repo": info.repo,
        "stars": info.stars or stars,
        "language": info.language,
        "description": (info.description or "")[:140],
        "verdict": policy.verdict,
        "evidence": [
            {k: v for k, v in e.to_dict().items() if k in ("file", "line", "text", "url", "signal", "curated", "declared")}
            for e in keep[:EVIDENCE_KEEP]
        ],
        "files_checked": policy.files_checked[:12],
        "commit": info.commit,
        "checked": today,
        "read": today,
        "signature": signature(info),
    }
    if policy.mixed:
        entry["mixed"] = True
    if policy.closed:
        entry["closed"] = {k: v for k, v in policy.closed.to_dict().items() if k in ("file", "line", "text", "url")}
    if info.archived:
        entry["archived"] = True
    if policy.agent_prs:
        entry["agent_prs"] = {k: v for k, v in policy.agent_prs.to_dict().items() if k in ("file", "line", "text", "url")}
    return entry


PREVIOUS_GENERATED: Dict[str, str] = {}


def load_previous(source: Optional[str]) -> Dict[str, dict]:
    if not source:
        return {}
    try:
        if source.startswith("https://"):
            req = urllib.request.Request(source, headers={"User-Agent": acp.USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as response:
                data = json.load(response)
        else:
            with open(source, encoding="utf-8") as fh:
                data = json.load(fh)
    except (OSError, ValueError) as error:
        log(f"no previous index ({error}); building from scratch")
        return {}
    if data.get("generated"):
        PREVIOUS_GENERATED["value"] = data["generated"]
    return {r["repo"].lower(): r for r in data.get("repos") or []}


def write_outputs(out: str, entries: List[dict], meta: dict) -> None:
    os.makedirs(out, exist_ok=True)
    entries.sort(key=lambda e: (-int(e.get("stars") or 0), e["repo"].lower()))
    counts: Dict[str, int] = {name: 0 for name in acp.ORDER}
    for e in entries:
        counts[e["verdict"]] = counts.get(e["verdict"], 0) + 1
    payload = {
        "name": "AI contribution policies of popular GitHub repositories",
        "generated": meta["generated"],
        "tool": f"ai-contribution-policy {acp.__version__}",
        "source": acp.HOME,
        "note": "Detection is automatic and can miss things. Every verdict links to the lines it is based on.",
        "verdicts": {name: {"title": acp.VERDICTS[name][0], "meaning": acp.VERDICTS[name][1], "exit_code": acp.VERDICTS[name][2]}
                     for name in acp.ORDER},
        "counts": counts,
        "total": len(entries),
        "repos": entries,
    }
    with open(os.path.join(out, "index.json"), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(out, "index.csv"), "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["repo", "stars", "language", "verdict", "evidence", "evidence_url", "checked"])
        for e in entries:
            first = (e.get("evidence") or [{}])[0]
            writer.writerow([e["repo"], e.get("stars"), e.get("language") or "", e["verdict"], first.get("text", ""),
                             first.get("url", ""), e.get("checked")])
    colors = {"forbids": "critical", "disclosure": "yellow", "allowed": "brightgreen", "agents": "blue",
              "unclear": "lightgrey", "none": "lightgrey"}
    words = {"forbids": "no AI", "disclosure": "disclose", "allowed": "allowed", "agents": "agent rules",
             "unclear": "unclear", "none": "none found"}
    for e in entries:
        owner, name = e["repo"].split("/")
        folder = os.path.join(out, "repos", owner)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, f"{name}.json"), "w", encoding="utf-8") as fh:
            json.dump(e, fh, ensure_ascii=False, indent=1)
        badge_dir = os.path.join(out, "badge", owner)
        os.makedirs(badge_dir, exist_ok=True)
        with open(os.path.join(badge_dir, f"{name}.json"), "w", encoding="utf-8") as fh:
            json.dump({"schemaVersion": 1, "label": "AI policy", "message": words[e["verdict"]],
                       "color": colors[e["verdict"]]}, fh)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="site/data")
    parser.add_argument("--languages", default=",".join(LANGUAGES))
    parser.add_argument("--per-language", type=int, default=60)
    parser.add_argument("--overall", type=int, default=300, help="most starred repositories of any language")
    parser.add_argument("--min-stars", type=int, default=1000)
    parser.add_argument("--extra", action="append", default=[], help="file with more owner/repo lines")
    parser.add_argument("--previous", help="previous index.json (path or https URL) used as a cache")
    parser.add_argument("--blob-cache", help="folder for cached files by object id")
    parser.add_argument("--batch", type=int, default=10)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--pause", type=float, default=0.7, help="seconds between GraphQL calls")
    parser.add_argument("--max-minutes", type=float, default=80)
    parser.add_argument("--no-follow", action="store_true")
    parser.add_argument("--from-previous", action="store_true",
                        help="only write the output files from --previous, without any GitHub request")
    args = parser.parse_args(argv)

    if args.from_previous:
        previous = load_previous(args.previous)
        if not previous:
            log("--from-previous needs a readable --previous index")
            return 1
        generated = PREVIOUS_GENERATED.get("value") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        write_outputs(args.out, list(previous.values()), {"generated": generated})
        log(f"wrote {len(previous)} repositories from the previous index")
        return 0
    token = acp.find_token()
    if not token:
        log("a token is needed: set GITHUB_TOKEN")
        return 1
    started = time.monotonic()
    gh = acp.GitHub(token, timeout=60, raw_auth=True)
    pacer = Pacer(gh, args.pause)
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    previous = load_previous(args.previous)
    blobs = BlobCache(args.blob_cache)

    languages = [x.strip() for x in args.languages.split(",") if x.strip()]
    stars = discover(pacer, languages, args.per_language, args.overall, args.min_stars)
    for path in args.extra:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.split("#", 1)[0].strip()
                if line:
                    owner, name = acp.parse_repo(line)
                    stars.setdefault(f"{owner}/{name}", 0)
    repos = sorted(stars, key=lambda r: -stars[r])
    log(f"{len(repos)} repositories to check")

    entries: Dict[str, dict] = {}
    reused = read = failed = 0
    stale_before = (now - timedelta(days=REFRESH_DAYS)).strftime("%Y-%m-%d")
    out_of_time = False
    for batch in chunks(repos, args.batch):
        if (time.monotonic() - started) / 60 > args.max_minutes:
            out_of_time = True
            break
        try:
            infos = list_batch(pacer, batch)
        except acp.CheckError as error:
            log(f"batch failed: {error}")
            failed += len(batch)
            continue
        todo: List[Tuple[str, acp.RepoFiles]] = []
        for repo in batch:
            info = infos.get(repo)
            if not info:
                failed += 1
                continue
            if info.archived:
                continue
            old = previous.get(info.repo.lower())
            if old and old.get("signature") == signature(info) and (old.get("read") or "") >= stale_before:
                old = dict(old, checked=today, stars=info.stars or old.get("stars"), language=info.language)
                entries[info.repo.lower()] = old
                reused += 1
            else:
                todo.append((repo, info))

        def work(item: Tuple[str, acp.RepoFiles]) -> Tuple[str, Optional[dict]]:
            repo, info = item
            try:
                texts, urls = acp.read_texts(gh, info, not args.no_follow, blobs.get, blobs.put)
                policy = acp.classify(texts, urls, acp.curated_for(info.repo), info.repo)
                policy.files_checked = [f.path for f in info.files if f.path in texts] + [
                    p for p in policy.files_checked if p not in {f.path for f in info.files}
                ]
                return repo, entry_for(info, policy, stars.get(repo, 0), today)
            except Exception as error:  # one broken repository must not stop the index
                log(f"{repo}: {type(error).__name__}: {error}")
                return repo, None

        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            for repo, entry in pool.map(work, todo):
                if entry:
                    entries[entry["repo"].lower()] = entry
                    read += 1
                else:
                    failed += 1
        log(f"{len(entries)} done ({reused} unchanged, {read} read, {failed} failed), "
            f"GraphQL left {gh.remaining}, raw {gh.raw_calls}, cached files {blobs.hits}")

    if out_of_time:
        log("time budget used up: keeping the previous result for the rest")
    for key, old in previous.items():
        if key not in entries and old["repo"] in stars or (out_of_time and key not in entries):
            entries[key] = old
    write_outputs(args.out, list(entries.values()), {"generated": now.strftime("%Y-%m-%dT%H:%M:%SZ")})
    log(f"wrote {len(entries)} repositories to {args.out} in {int(time.monotonic() - started)}s; "
        f"GraphQL calls {gh.api_calls}, raw files {gh.raw_calls}")
    return 0 if entries else 1


if __name__ == "__main__":
    sys.exit(main())
