"""Choosing files, reading GraphQL answers and following links, without network."""
import unittest

import _path  # noqa: F401
import ai_contribution_policy as acp


def entry(path, oid="o", size=100, kind="blob"):
    return {"name": path.rsplit("/", 1)[-1], "type": kind, "path": path, "oid": oid + path, "size": size}


class PickFilesTest(unittest.TestCase):
    def test_policy_files_from_listing(self):
        listing = {
            "": [entry("README.md"), entry("CONTRIBUTING.md"), entry("AGENTS.md"), entry("setup.py"), entry("docs", kind="tree"),
                 entry("AI_POLICY.md"), entry("huge.md")],
            ".github": [entry(".github/pull_request_template.md"), entry(".github/CODE_OF_CONDUCT.md"),
                        entry(".github/copilot-instructions.md")],
            "docs": [entry("docs/contributing.md"), entry("docs/index.md")],
        }
        files = acp.pick_files("o/r", "abc123", listing)
        paths = [f.path for f in files]
        self.assertEqual(paths[0], "AI_POLICY.md")  # the most specific file first
        for expected in ("README.md", "CONTRIBUTING.md", "AGENTS.md", ".github/pull_request_template.md",
                         ".github/copilot-instructions.md", "docs/contributing.md"):
            self.assertIn(expected, paths)
        self.assertNotIn("setup.py", paths)
        self.assertNotIn("docs/index.md", paths)
        self.assertEqual(files[0].url, "https://github.com/o/r/blob/abc123/AI_POLICY.md")

    def test_big_files_are_skipped(self):
        files = acp.pick_files("o/r", "HEAD", {"": [entry("CONTRIBUTING.md", size=5_000_000)]})
        self.assertEqual(files, [])


class GraphQLTest(unittest.TestCase):
    def test_repo_and_shared_community_files(self):
        node = {
            "nameWithOwner": "Org/Tool", "description": "d", "homepageUrl": "https://tool.dev", "stargazerCount": 5,
            "isArchived": False, "isPrivate": False, "parent": None, "primaryLanguage": {"name": "Go"},
            "defaultBranchRef": {"name": "main", "target": {"oid": "c0ffee"}},
            acp.DIR_ALIASES[""]: {"entries": [entry("README.md")]},
        }
        community = {
            "defaultBranchRef": {"target": {"oid": "beef"}},
            acp.DIR_ALIASES[""]: {"entries": [entry("CONTRIBUTING.md"), entry("AGENTS.md")]},
        }
        info = acp.repo_files_from_graphql(node, community)
        self.assertEqual((info.repo, info.commit, info.language, info.homepage), ("Org/Tool", "c0ffee", "Go", "https://tool.dev"))
        paths = [f.path for f in info.files]
        self.assertIn("Org/.github/CONTRIBUTING.md", paths)
        self.assertNotIn("Org/.github/AGENTS.md", paths)  # agent files of other repos do not apply
        shared = [f for f in info.files if f.repo == "Org/.github"][0]
        self.assertEqual(shared.url, "https://github.com/Org/.github/blob/beef/CONTRIBUTING.md")


class FakeRaw:
    def __init__(self, files):
        self.files = files  # "owner/name:path" -> text
        self.token = None
        self.asked = []

    def raw(self, owner, name, ref, path, private=False):
        self.asked.append(f"{owner}/{name}:{path}")
        return self.files.get(f"{owner}/{name}:{path}")


class LinkFollowingTest(unittest.TestCase):
    def info(self, files):
        return acp.RepoFiles(repo="o/r", branch="main", commit="c1", homepage="https://r.example.org",
                             files=[acp.FileRef(p, "o/r", p, "c1") for p in files])

    def test_follows_ai_policy_links_in_repo_and_on_the_project_site(self):
        gh = FakeRaw({
            "o/r:CONTRIBUTING.md": "Read [our AI policy](docs/ai-policy.md) and the [guide](https://r.example.org/contributing/).",
            "o/r:docs/ai-policy.md": "# AI policy\n\nAll AI usage must be disclosed.",
        })
        pages = {"https://r.example.org/contributing/": "# Contributing\n\nSee [the LLVM policy](https://llvm.org/docs/AIToolPolicy.html)."}
        fetched = []

        def fetch(url):
            fetched.append(url)
            return pages.get(url)

        texts, urls = acp.read_texts(gh, self.info(["CONTRIBUTING.md"]), page_fetcher=fetch)
        self.assertIn("docs/ai-policy.md", texts)
        self.assertEqual(urls["docs/ai-policy.md"], "https://github.com/o/r/blob/c1/docs/ai-policy.md")
        self.assertIn("https://r.example.org/contributing/", texts)
        self.assertNotIn("https://llvm.org/docs/AIToolPolicy.html", fetched)  # another project's policy

    def test_relative_links_in_other_repos_of_the_owner(self):
        gh = FakeRaw({"o/r:CONTRIBUTING.md": "See https://github.com/o/governance/blob/main/CONTRIBUTING.md for the rules."})
        pages = {
            acp.RAW + "/o/governance/HEAD/CONTRIBUTING.md": "Read the [AI Policy](AI_POLICY.md).",
            acp.RAW + "/o/governance/HEAD/AI_POLICY.md": "# AI Policy\n\nAll AI usage in any form must be disclosed.",
        }
        texts, urls = acp.read_texts(gh, self.info(["CONTRIBUTING.md"]), page_fetcher=pages.get)
        key = acp.RAW + "/o/governance/HEAD/AI_POLICY.md"
        self.assertIn(key, texts)
        self.assertEqual(urls[key], "https://github.com/o/governance/blob/HEAD/AI_POLICY.md")
        self.assertEqual(acp.classify(texts, urls).verdict, "disclosure")

    def test_no_link_following(self):
        gh = FakeRaw({"o/r:CONTRIBUTING.md": "Read [our AI policy](docs/ai-policy.md)."})
        texts, _ = acp.read_texts(gh, self.info(["CONTRIBUTING.md"]), follow_links=False)
        self.assertEqual(list(texts), ["CONTRIBUTING.md"])

    def test_blob_cache(self):
        gh = FakeRaw({"o/r:CONTRIBUTING.md": "fresh"})
        info = acp.RepoFiles(repo="o/r", files=[acp.FileRef("CONTRIBUTING.md", "o/r", "CONTRIBUTING.md", "c1", oid="x1")])
        texts, _ = acp.read_texts(gh, info, follow_links=False, blob_cache={"x1": "cached"}.get)
        self.assertEqual(texts["CONTRIBUTING.md"], "cached")
        self.assertEqual(gh.asked, [])


class ProjectUrlTest(unittest.TestCase):
    def test_own_sites(self):
        for url, repo in (("https://book.servo.org/policy/ai-usage.html", "servo/servo"),
                          ("https://docs.brew.sh/Responsible-AI-Usage", "Homebrew/brew"),
                          ("https://docs.pola.rs/development/contributing/", "pola-rs/polars"),
                          ("https://forge.rust-lang.org/policies/llm-usage.html", "rust-lang/rust"),
                          ("https://devguide.python.org/getting-started/ai-tools/", "python/cpython"),
                          (acp.RAW + "/electron/governance/HEAD/policy/ai.md", "electron/electron")):
            self.assertTrue(acp.project_url(url, repo), url)

    def test_other_projects_forums_and_blogs(self):
        for url, repo in (("https://llvm.org/docs/AIToolPolicy.html", "numpy/numpy"),
                          ("https://devguide.python.org/getting-started/ai-tools/", "pyvista/pyvista"),
                          (acp.RAW + "/cloudnative-pg/governance/HEAD/AI_POLICY.md", "mastodon/mastodon"),
                          ("https://discuss.example.org/t/ai-policy/1702", "example/example"),
                          ("https://blog.rust-lang.org/2026/01/01/llm.html", "rust-lang/rust")):
            self.assertFalse(acp.project_url(url, repo), url)

    def test_homepage_counts(self):
        self.assertTrue(acp.project_url("https://docs.k8s.io/contribute/ai/", "kubernetes/website", "https://k8s.io"))


if __name__ == "__main__":
    unittest.main()
