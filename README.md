# AI contribution policy checker

[![Tests](https://github.com/Claniel/ai-contribution-policy/actions/workflows/tests.yml/badge.svg)](https://github.com/Claniel/ai-contribution-policy/actions/workflows/tests.yml)
[![Live checks](https://github.com/Claniel/ai-contribution-policy/actions/workflows/live.yml/badge.svg)](https://github.com/Claniel/ai-contribution-policy/actions/workflows/live.yml)
[![Release](https://img.shields.io/github/v/release/Claniel/ai-contribution-policy)](https://github.com/Claniel/ai-contribution-policy/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![AI policy: allowed](https://img.shields.io/badge/AI_policy-allowed-2e7d4f)](AI_POLICY.md)

**Does this open source project accept AI-generated pull requests?** Check before you open one.

`ai-contribution-policy` reads a repository's `AI_POLICY.md`, `CONTRIBUTING.md`, pull request template,
code of conduct and `AGENTS.md`, and tells you whether AI-assisted contributions are **forbidden**, allowed
only with **disclosure**, or **allowed** with rules. It quotes the exact lines it based that on, with links,
and tells you what to do next.

It comes as a command line tool, an [Agent Skill](https://agentskills.io) for **Claude Code, Codex,
Gemini CLI, Cursor** and other coding agents, a Claude Code hook that blocks `gh pr create` against
projects that forbid AI, and a [searchable index of popular repositories](https://claniel.github.io/ai-contribution-policy/).

![Terminal output of ai-contribution-policy check jhy/jsoup: it forbids AI contributions, with the quoted line from CONTRIBUTING.md and what to do](docs/demo.svg)

## Contents

- [Quick start](#quick-start)
- [Use it from your coding agent](#use-it-from-your-coding-agent-claude-code-codex-gemini-cli-cursor)
- [Block AI pull requests to projects that forbid them](#block-ai-pull-requests-to-projects-that-forbid-them-claude-code-hook)
- [Index of popular repositories](#index-of-ai-policies-in-popular-repositories)
- [Verdicts and exit codes](#verdicts-and-exit-codes)
- [How detection works](#how-detection-works)
- [Accuracy](#accuracy)
- [For maintainers: AI_POLICY.md templates and badges](#for-maintainers-ai_policymd-templates-and-badges)
- [FAQ](#faq)

## Quick start

One command, Python 3.8 or newer, no dependencies:

```bash
pipx run --spec git+https://github.com/Claniel/ai-contribution-policy ai-contribution-policy check django/django
```

With [uv](https://docs.astral.sh/uv/):

```bash
uvx --from git+https://github.com/Claniel/ai-contribution-policy ai-contribution-policy check django/django
```

Or download the single file and run it:

```bash
curl -fsSLO https://raw.githubusercontent.com/Claniel/ai-contribution-policy/main/skills/ai-contribution-policy/scripts/ai_contribution_policy.py
python3 ai_contribution_policy.py check https://github.com/ghostty-org/ghostty
```

More ways to call it:

```bash
ai-contribution-policy check owner/repo another/repo   # several at once
ai-contribution-policy check owner/repo --json         # for scripts and agents
ai-contribution-policy check owner/repo --quiet        # just the verdict
ai-contribution-policy verdicts                        # list verdicts and exit codes
```

It works without a GitHub token (about five API calls per repository, so up to about a dozen checks per
hour). With a token it uses one GraphQL call per check. It picks up `GITHUB_TOKEN`, `GH_TOKEN` or
`gh auth token` by itself, or pass `--token`.

## Use it from your coding agent (Claude Code, Codex, Gemini CLI, Cursor)

The skill in [`skills/ai-contribution-policy`](skills/ai-contribution-policy/SKILL.md) tells the agent to
run the check before it forks, commits, pushes or opens a pull request in someone else's repository, to
stop when the project forbids AI contributions, and to follow the disclosure rules when they apply.

**Claude Code**, as a plugin:

```text
/plugin marketplace add Claniel/ai-contribution-policy
/plugin install ai-contribution-policy@ai-contribution-policy
```

**Codex, Cursor, Gemini CLI, OpenCode and other agents** that read Agent Skills:

```bash
npx skills add Claniel/ai-contribution-policy
```

Or copy the folder by hand: `skills/ai-contribution-policy` goes to `~/.agents/skills/` (Codex, Gemini
CLI, Cursor), `~/.claude/skills/` (Claude Code) or `.cursor/skills/` in a project.

**Gemini CLI**:

```bash
gemini skills install https://github.com/Claniel/ai-contribution-policy.git --path skills/ai-contribution-policy
```

The repository is also a Gemini CLI extension (`gemini extensions install https://github.com/Claniel/ai-contribution-policy`).

## Block AI pull requests to projects that forbid them (Claude Code hook)

Install the second plugin, which adds a `PreToolUse` hook on top of the skill:

```text
/plugin install ai-policy-guard@ai-contribution-policy
```

Every `gh pr create` that Claude Code runs is checked first. When the target project forbids AI
contributions, or says that AI agents may not open pull requests ("a human must submit it"), the command
is denied, and Claude is told why, with the quoted rule. When the project requires disclosure, Claude is
reminded to disclose in the pull request body. Other commands are left alone, and a failed check never
blocks you. Set `AI_POLICY_HOOK=off` to turn it off for a session.

To set it up without the plugin, copy the script to `~/.claude/hooks/` and add the block from
[`examples/claude-code-hook/settings.json`](examples/claude-code-hook/settings.json) to your
`~/.claude/settings.json`.

## Index of AI policies in popular repositories

**[claniel.github.io/ai-contribution-policy](https://claniel.github.io/ai-contribution-policy/)** lists
the most starred repositories in 24 languages plus well-known projects with written AI rules, with their
verdict, the line it is based on and the date it was checked. A GitHub Action rebuilds it every week.

Other tools can use the data:

- [`data/index.json`](https://claniel.github.io/ai-contribution-policy/data/index.json): every repository, verdict and evidence
- [`data/index.csv`](https://claniel.github.io/ai-contribution-policy/data/index.csv): the same as a spreadsheet
- `data/repos/OWNER/REPO.json`: one repository
- `data/badge/OWNER/REPO.json`: a [shields.io endpoint](https://shields.io/badges/endpoint-badge) for a live badge

## Verdicts and exit codes

| Verdict | Exit code | Meaning |
| --- | --- | --- |
| `forbids` | 2 | The project does not accept contributions made with AI tools. |
| `disclosure` | 3 | AI help is allowed, but you must say that you used it, and usually how. |
| `allowed` | 0 | AI help is allowed with rules: you review, understand and test the work. |
| `agents` | 0 | No written AI rule, but the repo has instructions for coding agents (`AGENTS.md`, `CLAUDE.md`, ...). |
| `unclear` | 0 | AI is mentioned without a clear rule. Read the quoted lines. |
| `none` | 0 | No AI rule found in the contribution files. |
| error | 1 | The check failed (bad name, network, rate limit). |

Policies that ban one kind of AI use and allow another ("AI-assisted code is fine if you disclose it,
fully generated pull requests are closed") get the milder verdict and `"mixed": true`, and the banning
line is quoted too. If the project takes no outside pull requests at all, the result has a `closed` field.
If it allows AI help but wants a person, not an AI agent, to open the pull request ("We will not accept
PRs opened by AI agents"), the result has an `agent_prs` field with that line, whatever the verdict.

Use the exit code in a script or a CI job:

```bash
ai-contribution-policy check "$UPSTREAM" --quiet
case $? in
  2) echo "This project does not accept AI-assisted contributions."; exit 1 ;;
  3) echo "Remember to disclose AI use in the pull request." ;;
esac
```

<details>
<summary>Example JSON output</summary>

```json
{
  "repo": "ghostty-org/ghostty",
  "checked_at": "2026-12-21T19:02:11Z",
  "tool": "ai-contribution-policy 1.0.0",
  "verdict": "disclosure",
  "title": "Allowed with disclosure",
  "meaning": "AI help is allowed, but you must say that you used it, and usually how.",
  "evidence": [
    {
      "file": "AI_POLICY.md",
      "line": 5,
      "text": "All AI usage in any form must be disclosed.",
      "signal": "disclosure",
      "url": "https://github.com/ghostty-org/ghostty/blob/<commit>/AI_POLICY.md?plain=1#L5"
    }
  ],
  "advice": ["Say that you used AI, which tool, and what it did, in the pull request description.", "..."],
  "files_checked": ["AI_POLICY.md", "CONTRIBUTING.md", "AGENTS.md", "README.md"],
  "exit_code": 3
}
```

</details>

## How detection works

1. **Find the files.** One GraphQL query (or a few REST calls without a token) lists the repository root,
   `.github/` and `docs/`, and the owner's shared `.github` repository. It picks `AI_POLICY.md` and
   similar names (`AI.md`, `LLM_POLICY.md`, `AI_USAGE.md`), `CONTRIBUTING`, pull request templates,
   `CODE_OF_CONDUCT`, contribution guides split over several files, the README, and agent files
   (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.github/copilot-instructions.md`, `.cursorrules`).
2. **Read them** from raw.githubusercontent.com (no API cost), and up to four guides they link to, but
   only on the project's own site or in its owner's repositories. Links to other projects' policies and
   forum threads are not followed.
3. **Read each sentence.** Headings, wrapped lines, lists, code blocks, reStructuredText and HTML are
   handled. A sentence counts when it is about AI as a way of writing the contribution. AI as a product
   feature ("add a new LLM provider"), rules about AI review bots, rules only about issue comments, and
   lines about how a rule is enforced do not count. A README counts only in its AI policy or
   contributing section.
4. **Decide.** A ban narrowed by a condition ("unreviewed", "fully autonomous", "that you do not
   understand", "good first issues") is a rule, not a ban. A template that offers "I did not use AI" next
   to "I used AI and describe it" asks for disclosure.
5. **Built-in policies.** Some projects keep their rules outside any repository: Gentoo, NetBSD, Zig,
   LLVM, the Linux kernel, the Apache Software Foundation, curl and Firefox. Those are built in, each with
   its source link.

The checker never runs code from the repository, and sends your token only to GitHub (api.github.com, and
raw.githubusercontent.com for private repositories).

## Accuracy

Measured with `python scripts/evaluate.py` on 147 repositories whose rules were read by hand on
2026-12-21 ([`tests/data`](tests/data)):

| Sample | Repositories | Result |
| --- | --- | --- |
| Development set (the rules were tuned on it) | 68 | 66 correct (97%), no false "forbids" |
| Held-out set, first run before any change | 30 | 22 correct (73%), no false "forbids" |
| First full index: every repository it called "forbids" | 77 | 56 right, **21 wrong** (73% precision) |
| Second full index, after fixing those | 57 | 56 right, 1 wrong (98% precision) |
| Third full index, after fixing that one | 56 | 56 right, none wrong |
| All of the above after the fixes | 147 | "forbids" 56 of 56 right, no false "forbids"; 123 of 125 four-way labels right |

The held-out set was labelled from the projects' texts before the checker ran on it. Its first run missed
three bans worded in ways the rules did not know yet ("We'll immediately reject", "No ... are allowed",
"We ask you not to open"), read two pull request templates that ask you to describe AI use as no rule,
and followed links into a project's AI product docs.

The first run of the index over 1,755 popular repositories was the harder test, because those policies
were not picked for being clear. Every "forbids" in it was read by hand, and 21 of 77 were wrong: rules
for AI agents ("PRs opened by AI agents are not accepted", now reported as `agent_prs`), conditions
("if you cannot understand the generated code, do not contribute it"), rules about descriptions only,
"does not ban AI. Such a ban would not work", and a disclosure template line ("If no AI was used, write
...") read as a declaration. The second run had one new mistake, a rule about screenshots that lists "an
AI agent's screenshot capability" as one source. All of them are fixed and part of the evaluation now, so
these numbers are no longer an independent measure either.

A false "forbids" is the error this project treats as the worst one: the weekly live CI run fails if it
happens on any of these 147 repositories. Read the evidence links when the decision matters; detection is
automatic and can miss things.

## For maintainers: AI_POLICY.md templates and badges

Make your rule easy to find for people and tools:

1. Put it in **`AI_POLICY.md`** in the repository root, or in a section titled "AI policy" in
   `CONTRIBUTING.md`.
2. Start from a template: [AI welcome](templates/AI_POLICY.welcome.md),
   [disclosure required](templates/AI_POLICY.disclose.md) or [no AI](templates/AI_POLICY.no-ai.md), and a
   [pull request template with an AI disclosure section](templates/pull_request_template.disclose.md).
3. Keep the first line, a comment such as `<!-- ai-policy: disclose -->`. Tools read it as your exact
   answer. The values are `allow`, `disclose` and `no-ai`.
4. Write the rule as a plain sentence: "AI-generated contributions are not accepted", "All AI use must be
   disclosed in the pull request description".
5. Add a badge that links to it:

```markdown
[![AI policy: allowed](https://img.shields.io/badge/AI_policy-allowed-2e7d4f)](AI_POLICY.md)
[![AI policy: disclose](https://img.shields.io/badge/AI_policy-disclose-b26a00)](AI_POLICY.md)
[![AI policy: no AI](https://img.shields.io/badge/AI_policy-no_AI-b42318)](AI_POLICY.md)
```

If your repository is in the index, a live badge is also available:
`https://img.shields.io/endpoint?url=https://claniel.github.io/ai-contribution-policy/data/badge/OWNER/REPO.json`

Run the checker on your own repository to see what contributors and their agents will see.

## FAQ

**Which projects ban AI-generated pull requests?**
Among others: Gentoo, NetBSD, Zig, alacritty, jsoup, stb, SDL, yt-dlp, mgba, Servo, OpenTTD, Idris 2,
chezmoi and QGIS. The [index](https://claniel.github.io/ai-contribution-policy/) lets
you filter by verdict.

**My project's verdict is wrong. How do I fix it?**
[Open an issue](https://github.com/Claniel/ai-contribution-policy/issues/new?template=wrong-verdict.yml)
with the link to your rule. The fastest fix on your side is an `AI_POLICY.md` with the
`<!-- ai-policy: ... -->` line.

**Does it work for GitLab, Codeberg or Gerrit projects?**
Not yet. It reads GitHub repositories, plus the built-in project policies listed above.

**Does it upload my code or send data anywhere?**
No. It only reads public files from GitHub and the project's own website.

**Is the result legal advice?**
No. It is a quick reading of what the project wrote. The project's own text always wins.

**Why does a project without any rule get exit code 0?**
Because nothing stops you. Disclosing AI help is still good manners and never hurts.

## Related

- [open-source-ai-contribution-policies](https://github.com/melissawm/open-source-ai-contribution-policies),
  a hand-maintained list of policies with links, which this checker uses as a test source.
- The policy reader started in [fixhunt](https://github.com/Claniel/fixhunt), a tool that finds bugs worth
  fixing and respects these rules.

## Contributing

Issues and pull requests are welcome, especially new real-world wordings the checker misreads. See
[CONTRIBUTING.md](CONTRIBUTING.md). AI-assisted contributions are welcome under the rules in
[AI_POLICY.md](AI_POLICY.md). To report a security problem, see [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE). Quoted policy excerpts in the tests and the index belong to their projects and are
linked to their sources.
