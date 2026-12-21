# Contributing

Thanks for helping. The most useful contributions are:

- **A verdict that is wrong.** Open a [wrong verdict issue](https://github.com/Claniel/ai-contribution-policy/issues/new?template=wrong-verdict.yml) with the repository and a link to its rule.
- **A new wording the checker misreads.** Add a short excerpt to `tests/test_real_policies.py` (with the source link), then change the rules in `skills/ai-contribution-policy/scripts/ai_contribution_policy.py` until it passes.
- **A project with a written AI rule** that should be in the index: add it to `data/extra-repos.txt`.

## AI policy

AI-assisted contributions are welcome. Read [AI_POLICY.md](AI_POLICY.md): you must understand and test
what you submit, and write the pull request description yourself.

## Development

Everything is Python standard library, version 3.8 or newer. There is nothing to install.

```bash
python -m unittest discover -s tests -v          # unit tests, no network
python skills/ai-contribution-policy/scripts/ai_contribution_policy.py check owner/repo
GITHUB_TOKEN=... python scripts/evaluate.py      # accuracy on the hand labelled repositories (network)
```

The checker is one file on purpose, so the skill, the pip package, the hook and the index all run the same
code. Keep it that way: no dependencies, no second copy.

### Rules for changing the classifier

- Never add a rule that makes the checker say `forbids` for a project that does not forbid AI. A missed
  ban is bad; a false ban is worse.
- Every new pattern needs a test with a real excerpt and its link.
- Run `scripts/evaluate.py` before you open the pull request and paste the summary into it.

### The site

`site/` is a static page with no build step. To try it with real data:

```bash
GITHUB_TOKEN=... python scripts/build_index.py --out site/data --languages Python --per-language 10 --overall 0
python -m http.server -d site 8000
```

The browser test is in `tests/browser/` and runs in CI.

## Pull requests

- One change per pull request, with a test.
- Plain English in docs and messages.
- By contributing you agree that your work is released under the MIT license.
