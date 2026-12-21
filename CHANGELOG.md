# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-21

### Added

- `ai-contribution-policy check OWNER/REPO`: verdict (forbids, disclosure, allowed, agents, unclear,
  none), quoted evidence with links to the exact lines, and what to do. `--json`, `--quiet`, exit codes
  2 (forbids), 3 (disclosure), 0 and 1 (error).
- `agent_prs`: projects that allow AI help but want a person to open the pull request ("PRs opened by AI
  agents are not accepted") are reported separately, and the Claude Code hook blocks `gh pr create` there.
- Reads `AI_POLICY.md` and similar names, `CONTRIBUTING`, pull request templates, `CODE_OF_CONDUCT`,
  contribution guide folders, the README's AI policy or contributing section, agent files, the owner's
  shared `.github` repository, and up to four linked guides on the project's own site.
- Built-in policies for projects that keep their rules outside a repository: Gentoo, NetBSD, Zig, LLVM,
  the Linux kernel, the Apache Software Foundation, curl and Firefox.
- Machine readable line for maintainers: `<!-- ai-policy: allow | disclose | no-ai -->`.
- Agent Skill for Claude Code, Codex, Gemini CLI, Cursor and other Agent Skills tools; Claude Code plugin
  marketplace with two plugins (`ai-contribution-policy` and `ai-policy-guard` with a `PreToolUse` hook
  that blocks `gh pr create` against projects that forbid AI); Gemini CLI extension.
- Weekly index of popular repositories on GitHub Pages, with JSON, CSV, per-repository files and
  shields.io endpoint badges.
- AI_POLICY.md templates for maintainers (welcome, disclose, no AI) and a pull request template.
- Accuracy measurement on 98 hand-labelled repositories (`scripts/evaluate.py`).

[1.0.0]: https://github.com/Claniel/ai-contribution-policy/releases/tag/v1.0.0
