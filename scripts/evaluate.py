#!/usr/bin/env python3
"""Measure the checker against repositories whose rules were read by hand.

    python scripts/evaluate.py                      # uses GITHUB_TOKEN or gh
    python scripts/evaluate.py --markdown report.md

Prints every disagreement, the precision of each verdict, and the overall
accuracy. A label of "not-forbids" (used for the hand review of the index)
only says that the project allows AI help in some form. Exits with 1 when the checker says "forbids" for a repository whose
label is not "forbids": wrongly telling people they may not contribute is
the mistake this project must not make.
"""
import argparse
import json
import os
import sys
import time
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skills", "ai-contribution-policy", "scripts"))
import ai_contribution_policy as acp  # noqa: E402

CLASSES = ["forbids", "disclosure", "allowed", "no-rule"]
DEFAULT_SAMPLES = ("labelled_sample.json", "heldout_sample.json", "index_forbids_review.json")


def label_of(verdict: str) -> str:
    return verdict if verdict in ("forbids", "disclosure", "allowed") else "no-rule"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sample", action="append",
                        help="labelled sample file (default: every file in DEFAULT_SAMPLES)")
    parser.add_argument("--markdown", help="also write a markdown report to this file")
    parser.add_argument("--json", dest="json_out", help="also write the raw results to this file")
    parser.add_argument("--pause", type=float, default=0.5, help="seconds between repositories")
    args = parser.parse_args(argv)

    files = args.sample or [os.path.join(ROOT, "tests", "data", name) for name in DEFAULT_SAMPLES]
    sample = []
    seen = set()
    for path in files:
        with open(path, encoding="utf-8") as fh:
            for item in json.load(fh)["repos"]:
                if item["repo"].lower() not in seen:
                    seen.add(item["repo"].lower())
                    sample.append(item)
    token = acp.find_token(None)
    gh = acp.GitHub(token)
    rows = []
    for item in sample:
        result = acp.check(item["repo"], gh=gh)
        policy = result.policy
        verdict = policy.verdict if policy else "error"
        got = "error" if policy is None else label_of(verdict)
        rows.append({"repo": item["repo"], "label": item["label"], "verdict": verdict, "got": got,
                     "error": result.error, "mixed": bool(policy and policy.mixed),
                     "evidence": [e.text for e in policy.evidence[:2]] if policy else []})
        right = got != "forbids" if item["label"] == "not-forbids" else got == item["label"]
        mark = "ok " if right else "XX "
        print(f"{mark}{item['repo']:38} label={item['label']:10} checker={verdict}"
              f"{' (with limits)' if policy and policy.mixed else ''}{'  ' + result.error if result.error else ''}", flush=True)
        time.sleep(args.pause)

    everything = [r for r in rows if r["got"] != "error"]
    scored = [r for r in everything if r["label"] in CLASSES]
    confusion = Counter((r["label"], r["got"]) for r in scored)
    lines = ["", "| label \\ checker | " + " | ".join(CLASSES) + " |", "|---|" + "---|" * len(CLASSES)]
    for label in CLASSES:
        lines.append(f"| {label} | " + " | ".join(str(confusion[(label, got)]) for got in CLASSES) + " |")
    lines.append("")
    for name in CLASSES:
        predicted = [r for r in scored if r["got"] == name]
        actual = [r for r in scored if r["label"] == name]
        hits = sum(1 for r in predicted if r["label"] == name)
        precision = f"{hits}/{len(predicted)} = {hits / len(predicted):.0%}" if predicted else "n/a"
        recall = f"{hits}/{len(actual)} = {hits / len(actual):.0%}" if actual else "n/a"
        lines.append(f"- {name}: precision {precision}, recall {recall}")
    correct = sum(1 for r in scored if r["got"] == r["label"])
    errors = len(rows) - len(everything)
    lines.append(f"- accuracy: {correct}/{len(scored)} = {correct / max(len(scored), 1):.0%}"
                 + (f" ({errors} failed checks not scored)" if errors else ""))
    review = [r for r in everything if r["label"] == "not-forbids"]
    if review:
        cleared = sum(1 for r in review if r["got"] != "forbids")
        lines.append(f"- projects that allow AI help in some form, from the index review: {cleared}/{len(review)} not called \"forbids\"")
    said_forbids = [r for r in everything if r["got"] == "forbids"]
    false_forbids = [r for r in said_forbids if r["label"] != "forbids"]
    lines.append(f"- \"forbids\" over all {len(everything)} repositories: precision "
                 f"{len(said_forbids) - len(false_forbids)}/{len(said_forbids)}, false \"forbids\": {len(false_forbids)}")
    misses = [r for r in everything if (r["got"] == "forbids") if r["label"] == "not-forbids"] + \
        [r for r in scored if r["got"] != r["label"]]
    if misses:
        lines += ["", "Disagreements:", ""]
        for r in misses:
            lines.append(f"- {r['repo']}: label {r['label']}, checker {r['verdict']}")
    report = "\n".join(lines)
    print(report)
    if args.markdown:
        with open(args.markdown, "w", encoding="utf-8") as fh:
            fh.write(f"## Accuracy on {len(rows)} hand labelled repositories\n{report}\n")
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, indent=1)
    return 1 if false_forbids else 0


if __name__ == "__main__":
    sys.exit(main())
