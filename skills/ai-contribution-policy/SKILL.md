---
name: ai-contribution-policy
description: Check a GitHub project's AI contribution policy before you fork, commit, push or open a pull request in someone else's repository. Tells you whether AI-assisted contributions are allowed, must be disclosed, or are forbidden, quoting the exact lines from CONTRIBUTING, AI_POLICY.md, AGENTS.md, the code of conduct and the pull request template. Use it whenever you are about to contribute to an open source project, run gh repo fork or gh pr create, or the user asks if a project accepts AI-generated pull requests.
license: MIT
compatibility: Needs Python 3.8 or newer and network access to api.github.com and raw.githubusercontent.com. Works without a token; uses GITHUB_TOKEN, GH_TOKEN or `gh auth token` when present.
metadata:
  version: "1.0.0"
  homepage: https://github.com/Claniel/ai-contribution-policy
---

# Check the AI contribution policy before you contribute

Many open source projects now have rules about AI-assisted pull requests. Some
ban them, some require you to say that you used AI, and some only ask that a
human reviews the work. Breaking these rules gets pull requests closed and
contributors banned. Check first, every time.

## When to run the check

Run it before any of these, when the repository is not owned by the user:

- forking or cloning a repository in order to contribute to it
- creating a branch or commits meant for someone else's project
- `git push` to a fork, `gh repo fork`, `gh pr create`, or opening a merge request
- answering "can I send a PR to X?" or "does X accept AI code?"

One check per repository per task is enough. Skip it for the user's own repositories.

## How to run it

The checker is one Python file with no dependencies, next to this file:

```bash
python3 scripts/ai_contribution_policy.py check OWNER/REPO
```

Use the path of this skill's folder (for example `~/.claude/skills/ai-contribution-policy/scripts/...`).
If the file is not there, run it from GitHub instead:

```bash
pipx run --spec git+https://github.com/Claniel/ai-contribution-policy ai-contribution-policy check OWNER/REPO
# or
uvx --from git+https://github.com/Claniel/ai-contribution-policy ai-contribution-policy check OWNER/REPO
```

`OWNER/REPO` can also be a full URL such as `https://github.com/django/django`.
Add `--json` when you want to parse the result. The exit code tells you the verdict:

| Exit | Verdict | Meaning |
| --- | --- | --- |
| 2 | `forbids` | The project does not accept AI-assisted contributions. |
| 3 | `disclosure` | AI help is allowed, but you must say that you used it. |
| 0 | `allowed` | AI help is allowed with rules (review, test, understand). |
| 0 | `agents` | No written rule, but the repo has instructions for coding agents. |
| 0 | `unclear` | AI is mentioned without a clear rule. Read the quoted lines. |
| 0 | `none` | No AI rule found in the contribution files. |
| 1 | error | The check failed. Do the manual check below. |

If the JSON has a `closed` field, the project does not take outside pull requests at all.
If it has an `agent_prs` field (the text output says "AI agents may not open pull
requests here"), the project wants a person to open the pull request, whatever the verdict.

## What to do with the verdict

**forbids**: stop. Do not fork, commit, push or open a pull request with work you
(an AI agent) wrote for this project. Tell the user plainly, quote the evidence line
and its link, and offer options: the user writes the change themselves, opens an
issue describing the problem (if the project accepts AI-free issues), or picks
another project. Never hide AI involvement or reword the work to get around the
rule.

**disclosure**: you may continue, but disclose. Follow the exact mechanism the
evidence describes. Common ones:

- a section in the pull request description (use the template below)
- a checkbox or section in the pull request template: fill it in, never delete it
- a commit trailer such as `Assisted-by: <tool>` or `Generated-by: <tool>`, in the format the project shows
- a label on the pull request

Suggested pull request section, adjusted to what really happened:

```markdown
### AI disclosure
This pull request was prepared with help from <tool and model>. It <wrote the first
draft of the code / suggested the fix / wrote the tests>. I reviewed, ran and
tested every change, and I can explain each line.
```

**allowed**: continue, and follow the quoted rules. Usually that means the user
must understand and test the change, the description and replies are written by
a person, and AI tools are not listed as co-authors when the project says so.

**agents**: read the agent instruction file (`AGENTS.md`, `CLAUDE.md`,
`.github/copilot-instructions.md`) and follow it.

**unclear** or **none**: read `CONTRIBUTING.md` yourself before you open the pull
request. Saying that AI helped is still good manners and never hurts.

**agent_prs** (with any verdict): do not run `gh pr create`, open issues or post
comments on the project yourself. Prepare the branch and a draft description that
follows the rules above, then tell the user to review it and open the pull request
themselves, quoting the evidence line.

## Manual check when the tool fails

Read these files in the repository, and in the owner's `.github` repository when
the repo has none of its own: `AI_POLICY.md` (or similar), `CONTRIBUTING.md`,
`.github/pull_request_template.md`, `CODE_OF_CONDUCT.md`, `AGENTS.md`. Search for
"AI", "LLM", "generated", "Copilot", "ChatGPT" and "disclose".

## Limits

Detection is automatic and reads only the files above and up to four guides they
link to. It can miss a rule that lives on a website, a mailing list or a wiki. The
evidence links point to the exact lines, so read them when the decision matters. If
the project's own text says something different from the verdict, the project wins.
