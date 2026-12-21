"""Packaging and text checks: versions agree, manifests are valid, public text is clean."""

import json
import os
import re
import subprocess
import sys
import unittest

from _path import ROOT

import ai_contribution_policy as acp

TEXT_EXT = (".md", ".py", ".json", ".yml", ".yaml", ".toml", ".html", ".css", ".js", ".mjs", ".txt", ".svg", ".cfg")
DASHES = re.compile("[\u2014\u2013]| -{2} ")
SKIP_DIRS = {".git", "node_modules", "__pycache__", "_site", "shots", ".cache", "fonts"}


def text_files():
    for folder, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            if name.endswith(TEXT_EXT) and name != "package-lock.json":
                yield os.path.join(folder, name)


def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


class VersionTest(unittest.TestCase):
    def test_versions_agree(self):
        version = acp.__version__
        self.assertRegex(read("pyproject.toml"), r'(?m)^version = "%s"$' % re.escape(version))
        self.assertIn(f'version: "{version}"', read("skills/ai-contribution-policy/SKILL.md"))
        self.assertEqual(json.loads(read("gemini-extension.json"))["version"], version)
        for plugin in json.loads(read(".claude-plugin/marketplace.json"))["plugins"]:
            self.assertEqual(plugin["version"], version, plugin["name"])
        self.assertIn(f"## [{version}]", read("CHANGELOG.md"))


class ManifestTest(unittest.TestCase):
    def test_json_files_parse(self):
        for path in text_files():
            if path.endswith(".json"):
                with open(path, encoding="utf-8") as fh:
                    json.load(fh)

    def test_skill_frontmatter(self):
        text = read("skills/ai-contribution-policy/SKILL.md")
        match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
        self.assertTrue(match, "SKILL.md starts with YAML frontmatter")
        fields = dict(re.findall(r"(?m)^([a-z_-]+):\s*(.*)$", match.group(1)))
        self.assertEqual(fields["name"], "ai-contribution-policy")
        self.assertRegex(fields["name"], r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
        self.assertLessEqual(len(fields["description"]), 1024)
        self.assertLessEqual(len(fields["compatibility"]), 500)
        self.assertLessEqual(len(text.splitlines()), 500)
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "skills/ai-contribution-policy/scripts/ai_contribution_policy.py")))

    def test_marketplace_points_at_the_skill(self):
        data = json.loads(read(".claude-plugin/marketplace.json"))
        names = [p["name"] for p in data["plugins"]]
        self.assertEqual(names, ["ai-contribution-policy", "ai-policy-guard"])
        for plugin in data["plugins"]:
            for skill in plugin["skills"]:
                self.assertTrue(os.path.isfile(os.path.join(ROOT, skill, "SKILL.md")), skill)
        hook = data["plugins"][1]["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        self.assertIn("${CLAUDE_PLUGIN_ROOT}/skills/ai-contribution-policy/scripts/ai_contribution_policy.py", hook)

    def test_entry_point(self):
        self.assertIn('ai-contribution-policy = "ai_contribution_policy:main"', read("pyproject.toml"))


class PublicTextTest(unittest.TestCase):
    def test_no_long_dashes(self):
        bad = []
        for path in text_files():
            with open(path, encoding="utf-8") as fh:
                for number, line in enumerate(fh, 1):
                    if DASHES.search(line):
                        bad.append(f"{os.path.relpath(path, ROOT)}:{number}")
        self.assertEqual(bad, [])

    def test_no_local_paths(self):
        pattern = re.compile(r"/root/|/home/\w|/tmp/claude|scratchpad|/opt/")
        bad = []
        for path in text_files():
            if path.endswith("test_packaging.py"):
                continue
            with open(path, encoding="utf-8") as fh:
                for number, line in enumerate(fh, 1):
                    if pattern.search(line):
                        bad.append(f"{os.path.relpath(path, ROOT)}:{number}")
        self.assertEqual(bad, [])


class ScriptTest(unittest.TestCase):
    def test_single_file_runs_on_its_own(self):
        script = os.path.join(ROOT, "skills/ai-contribution-policy/scripts/ai_contribution_policy.py")
        out = subprocess.run([sys.executable, "-I", script, "--version"], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(acp.__version__, out.stdout)


if __name__ == "__main__":
    unittest.main()
