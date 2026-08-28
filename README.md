# LinkSweep

A fast, zero-dependency dead-link checker for Markdown files, built as a GitHub Action.

No `npm install`, no Docker image to pull, no config file to write. It's one Python
script that uses only the standard library, so the action starts in under a second.

**What it checks:**

- External `http(s)://` links — via HTTP `HEAD` (falling back to `GET` when a server
  rejects `HEAD`), with one retry on transient network errors.
- Local file links (`[text](../docs/setup.md)`) — resolved relative to the file that
  contains them, or to the repo root for links starting with `/`.
- Anchors (`[text](#installation)` or `[text](guide.md#installation)`) — validated
  against the target file's actual headings, using GitHub's heading-to-slug rules.
- Links inside fenced or inline code blocks are correctly ignored, so documentation
  examples that show markdown/URL syntax don't trigger false positives.

## Usage

```yaml
name: Check links
on:
  pull_request:
  schedule:
    - cron: '0 6 * * 1' # weekly, since external links rot over time

jobs:
  linksweep:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: <your-username>/linksweep@v1
```

## Inputs

| Input           | Default     | Description                                              |
|------------------|-------------|------------------------------------------------------------|
| `path`           | `**/*.md`   | Glob pattern for markdown files to scan                    |
| `ignore`         | `''`        | Comma-separated regex patterns; matching URLs are skipped  |
| `timeout`        | `5`         | Per-request timeout (seconds) for external links           |
| `workers`        | `8`         | Concurrent workers for external link checks                 |
| `fail-on-error`  | `true`      | Whether to fail the job when broken links are found         |

## Example: ignoring flaky or local-only links

```yaml
- uses: <your-username>/linksweep@v1
  with:
    path: 'docs/**/*.md'
    ignore: 'localhost,internal\.example\.com'
```

## Running it locally

```bash
python3 linksweep.py --path "**/*.md"
```

Exit code is `1` if any broken links were found (and `fail-on-error` is `true`),
`0` otherwise — so it also works as a pre-commit hook or a plain CI step outside
of GitHub Actions.

## Why another link checker?

Most Markdown link checkers ship as an npm package or a Docker image, which means a
few extra seconds of cold start on every run just to check some links. LinkSweep is a
single script with no dependencies beyond Python's standard library — the whole tool
is small enough to read in a few minutes.

## License

MIT
