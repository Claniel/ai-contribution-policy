"""The command line, the JSON output, exit codes and the Claude Code hook, without network."""
import contextlib
import io
import json
import os
import unittest
from unittest import mock

import _path  # noqa: F401
import ai_contribution_policy as acp


class FakeGitHub:
    """Answers the REST and raw requests of one small repository."""

    def __init__(self, files, meta=None):
        self.token = None
        self.files = files  # path -> text
        self.meta = meta or {}
        self.api_calls = 0
        self.raw_calls = 0
        self.remaining = None
        self.requests = []

    def rest(self, path, allow_404=False):
        self.api_calls += 1
        self.requests.append(path)
        if path == "/repos/octo/demo":
            meta = {"full_name": "octo/demo", "default_branch": "main", "stargazers_count": 42, "language": "Python",
                    "description": "A demo"}
            meta.update(self.meta)
            return meta
        prefix = "/repos/octo/demo/contents"
        if path.startswith(prefix):
            folder = path[len(prefix):].split("?")[0].lstrip("/")
            entries = []
            seen = set()
            for p in self.files:
                parent, _, name = p.rpartition("/")
                if parent == folder:
                    entries.append({"name": name, "type": "file", "path": p, "sha": "s" + p, "size": len(self.files[p])})
                elif (parent + "/").startswith(folder + "/" if folder else ""):
                    rest = parent[len(folder):].lstrip("/") if folder else parent
                    top = rest.split("/")[0]
                    if top and top not in seen:
                        seen.add(top)
                        entries.append({"name": top, "type": "dir", "path": (folder + "/" if folder else "") + top})
            return entries if entries or not folder else None
        if allow_404:
            return None
        raise acp.CheckError("not found: " + path)

    def raw(self, owner, name, ref, path, private=False):
        self.raw_calls += 1
        if f"{owner}/{name}" != "octo/demo":
            return None
        return self.files.get(path)


FORBIDS = {"CONTRIBUTING.md": "# Contributing\n\n## AI policy\n\nWe do not accept AI-generated pull requests.\n"}
DISCLOSE = {"AI_POLICY.md": "# AI policy\n\nAll AI usage in any form must be disclosed in the pull request.\n"}
AGENT_RULE = {"AI_POLICY.md": "# AI policy\n\nAI-assisted code is welcome if you disclose it in the pull request.\n\n"
                              "We will not accept pull requests opened by AI agents.\n"}
NOTHING = {"CONTRIBUTING.md": "# Contributing\n\nRun the tests before you send a pull request.\n"}


def run_main(argv, gh):
    out = io.StringIO()
    with mock.patch.object(acp, "GitHub", lambda token=None, **kw: gh), contextlib.redirect_stdout(out):
        code = acp.main(argv)
    return code, out.getvalue()


class ParseRepoTest(unittest.TestCase):
    def test_forms(self):
        for text in ("octo/demo", "https://github.com/octo/demo", "https://github.com/octo/demo.git",
                     "github.com/octo/demo/tree/main/docs", "git@github.com:octo/demo.git", "http://www.github.com/octo/demo/"):
            self.assertEqual(acp.parse_repo(text), ("octo", "demo"), text)
        for text in ("", "demo", "https://gitlab.com/octo/demo", "octo/demo/extra/../x y"):
            with self.assertRaises(acp.CheckError, msg=text):
                acp.parse_repo(text)


class CheckTest(unittest.TestCase):
    def test_check_without_token_reads_files(self):
        gh = FakeGitHub(FORBIDS)
        result = acp.check("octo/demo", gh=gh)
        self.assertIsNone(result.error)
        self.assertEqual(result.policy.verdict, "forbids")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("CONTRIBUTING.md", result.policy.files_checked)
        evidence = result.policy.evidence[0]
        self.assertEqual(evidence.line, 5)
        self.assertEqual(evidence.url, "https://github.com/octo/demo/blob/main/CONTRIBUTING.md?plain=1#L5")

    def test_unknown_repo_is_an_error(self):
        result = acp.check("octo/missing", gh=FakeGitHub({}))
        self.assertIsNotNone(result.error)
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.to_dict()["verdict"], "error")


class MainTest(unittest.TestCase):
    def setUp(self):
        os.environ.pop("AI_POLICY_HOOK", None)

    def test_exit_codes(self):
        for files, code in ((FORBIDS, 2), (DISCLOSE, 3), (NOTHING, 0)):
            got, _ = run_main(["check", "octo/demo", "--no-token"], FakeGitHub(files))
            self.assertEqual(got, code)

    def test_bare_repo_means_check(self):
        code, out = run_main(["octo/demo", "--no-token", "--no-color"], FakeGitHub(FORBIDS))
        self.assertEqual(code, 2)
        self.assertIn("Forbids AI contributions", out)
        self.assertIn("We do not accept AI-generated pull requests.", out)
        self.assertIn("CONTRIBUTING.md?plain=1#L5", out)

    def test_json(self):
        code, out = run_main(["check", "octo/demo", "--json", "--no-token"], FakeGitHub(DISCLOSE))
        data = json.loads(out)
        self.assertEqual(code, 3)
        self.assertEqual(data["verdict"], "disclosure")
        self.assertEqual(data["exit_code"], 3)
        self.assertEqual(data["repo"], "octo/demo")
        self.assertTrue(data["evidence"][0]["url"].startswith("https://github.com/octo/demo/blob/"))
        self.assertTrue(any("say that you used ai" in step.lower() for step in data["advice"]))

    def test_quiet(self):
        _, out = run_main(["check", "octo/demo", "-q", "--no-token"], FakeGitHub(NOTHING))
        self.assertEqual(out.strip(), "octo/demo: none")

    def test_verdicts_command(self):
        code, out = run_main(["verdicts"], FakeGitHub({}))
        self.assertEqual(code, 0)
        for name in acp.ORDER:
            self.assertIn(name, out)


def event(command, cwd="/tmp"):
    return json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": cwd,
                       "tool_input": {"command": command}})


class HookTest(unittest.TestCase):
    def checker_for(self, files):
        def checker(repo, token=None):
            return acp.check(repo, gh=FakeGitHub(files))
        return checker

    def test_blocks_pr_to_a_project_that_forbids_ai(self):
        code, out = acp.hook_main(event("gh pr create --repo octo/demo --title x --body y"), token="",
                                  checker=self.checker_for(FORBIDS))
        self.assertEqual(code, 0)
        data = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(data["permissionDecision"], "deny")
        self.assertIn("We do not accept AI-generated pull requests.", data["permissionDecisionReason"])

    def test_adds_context_for_disclosure(self):
        code, out = acp.hook_main(event("cd repo && gh pr create -R octo/demo --fill"), token="",
                                  checker=self.checker_for(DISCLOSE))
        data = json.loads(out)["hookSpecificOutput"]
        self.assertNotIn("permissionDecision", data)
        self.assertIn("disclosure", data["additionalContext"])

    def test_blocks_agent_pr_where_agents_may_not_open_prs(self):
        code, out = acp.hook_main(event("gh pr create --repo octo/demo --fill"), token="",
                                  checker=self.checker_for(AGENT_RULE))
        data = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(data["permissionDecision"], "deny")
        self.assertIn("opened by AI agents", data["permissionDecisionReason"])
        result = acp.check("octo/demo", gh=FakeGitHub(AGENT_RULE))
        self.assertEqual(result.policy.verdict, "disclosure")
        self.assertEqual(result.to_dict()["agent_prs"]["line"], 5)
        self.assertIn("AI agents may not open pull requests here", acp.format_text(result))

    def test_leaves_other_commands_alone(self):
        def boom(repo, token=None):
            raise AssertionError("must not run")
        for command in ("gh pr list", "git push", "gh issue create --title x", "ls"):
            self.assertEqual(acp.hook_main(event(command), token="", checker=boom), (0, ""))
        self.assertEqual(acp.hook_main(json.dumps({"tool_name": "Write", "tool_input": {}}), token="", checker=boom), (0, ""))
        self.assertEqual(acp.hook_main("not json", token="", checker=boom), (0, ""))

    def test_failed_check_never_blocks(self):
        code, out = acp.hook_main(event("gh pr create --repo octo/missing"), token="", checker=self.checker_for({}))
        self.assertEqual((code, out), (0, ""))

    def test_can_be_switched_off(self):
        with mock.patch.dict(os.environ, {"AI_POLICY_HOOK": "off"}):
            self.assertEqual(acp.hook_main(event("gh pr create --repo octo/demo"), token="",
                                           checker=self.checker_for(FORBIDS)), (0, ""))

    def test_pr_target(self):
        self.assertEqual(acp.pr_target("gh pr create --repo https://github.com/a/b", None), "a/b")
        self.assertEqual(acp.pr_target("gh pr create -R a/b --fill", None), "a/b")
        self.assertEqual(acp.pr_target("gh pr create --repo=a/b", None), "a/b")


if __name__ == "__main__":
    unittest.main()
