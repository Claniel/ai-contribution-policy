# Security policy

## Reporting a problem

Please report security problems privately through
[GitHub private vulnerability reporting](https://github.com/Claniel/ai-contribution-policy/security/advisories/new).
Do not open a public issue for them. You will get an answer within a week.

## What counts

- The checker leaking a GitHub token to any host other than api.github.com.
- Text from a checked repository or web page that gets the checker, the hook or the site to run code,
  inject HTML or script into the index page, or write files outside its output folder.
- The Claude Code hook allowing or blocking commands it should not.

## What the tool does

It reads public files over HTTPS from api.github.com, raw.githubusercontent.com and the project's own
website. It never runs code from the repositories it checks. The command line tool sends the token only to
api.github.com, and to raw.githubusercontent.com for private repositories. The index builder, which runs
in GitHub Actions with the workflow token, also sends it to raw.githubusercontent.com for a higher rate
limit.

## Supported versions

Only the latest release gets fixes.
