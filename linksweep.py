#!/usr/bin/env python3
"""LinkSweep: a zero-dependency dead-link checker for Markdown files."""

import argparse
import concurrent.futures
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

USER_AGENT = "linksweep/1.0 (+https://github.com/linksweep/linksweep)"

FENCED_CODE_RE = re.compile(r"```.*?```", re.S)
INLINE_CODE_RE = re.compile(r"`[^`\n]*`")

LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
REF_LINK_RE = re.compile(r"^\s*\[[^\]]+\]:\s*(\S+)", re.M)
AUTOLINK_RE = re.compile(r"<(https?://[^>\s]+)>")

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$", re.M)

SKIP_SCHEMES = ("mailto:", "tel:", "javascript:")


def strip_code(text: str) -> str:
    """Blank out fenced/inline code so links inside code examples aren't checked,
    while preserving line numbers and offsets for accurate reporting."""
    text = FENCED_CODE_RE.sub(lambda m: "\n".join("" for _ in m.group(0).split("\n")), text)
    text = INLINE_CODE_RE.sub(lambda m: " " * len(m.group(0)), text)
    return text


def slugify(heading: str) -> str:
    s = heading.strip().lower()
    s = re.sub(r"[^\w\s-]", "", s)
    s = re.sub(r"\s+", "-", s)
    return s


def extract_links(raw_text: str):
    """Return list of (url, line_number) tuples found in the given markdown text."""
    text = strip_code(raw_text)
    links = []
    for pattern in (LINK_RE, REF_LINK_RE, AUTOLINK_RE):
        for m in pattern.finditer(text):
            url = m.group(1)
            line = text.count("\n", 0, m.start()) + 1
            links.append((url, line))
    return links


def heading_slugs(raw_text: str) -> set:
    text = strip_code(raw_text)
    slugs = set()
    seen = {}
    for m in HEADING_RE.finditer(text):
        base = slugify(m.group(2))
        n = seen.get(base, 0)
        seen[base] = n + 1
        slugs.add(base if n == 0 else f"{base}-{n}")
    return slugs


def check_external(url: str, timeout: float):
    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = resp.status
                if status < 400:
                    return True, str(status)
                return False, str(status)
        except urllib.error.HTTPError as e:
            if method == "HEAD" and e.code in (403, 405, 501):
                continue  # some servers reject HEAD; retry with GET
            return False, str(e.code)
        except Exception as e:
            if method == "HEAD":
                continue
            return False, type(e).__name__ + ": " + str(e)
    return False, "unreachable"


def check_external_with_retry(url: str, timeout: float):
    ok, reason = check_external(url, timeout)
    if not ok and reason not in ("404", "410"):
        time.sleep(0.5)
        ok, reason = check_external(url, timeout)
    return ok, reason


def check_local(url: str, source_file: Path, repo_root: Path):
    path_part, _, anchor = url.partition("#")
    if not path_part:
        target = source_file
    elif path_part.startswith("/"):
        target = repo_root / path_part.lstrip("/")
    else:
        target = (source_file.parent / path_part).resolve()

    if not target.exists():
        return False, "file not found"

    if anchor and target.suffix.lower() == ".md":
        try:
            slugs = heading_slugs(target.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            return False, "could not read target file"
        if anchor not in slugs:
            return False, f"anchor not found: #{anchor}"

    return True, "ok"


def classify(url: str):
    if url.startswith(("http://", "https://")):
        return "external"
    if url.startswith(SKIP_SCHEMES):
        return "skip"
    return "local"


def find_markdown_files(pattern: str) -> list:
    cwd = Path(".").resolve()
    return sorted(set(cwd.glob(pattern)))


def main():
    parser = argparse.ArgumentParser(description="Check Markdown files for dead links.")
    parser.add_argument("--path", default="**/*.md")
    parser.add_argument("--ignore", default="")
    parser.add_argument("--timeout", type=float, default=5)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--fail-on-error", default="true")
    args = parser.parse_args()

    fail_on_error = args.fail_on_error.strip().lower() not in ("false", "0", "no")
    ignore_patterns = [re.compile(p) for p in args.ignore.split(",") if p.strip()]

    files = find_markdown_files(args.path)
    if not files:
        print(f"::warning::No markdown files matched pattern '{args.path}'")
        return 0

    repo_root = Path(".").resolve()
    per_file_links = {}
    external_urls = set()

    for f in files:
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError as e:
            print(f"::warning file={f}::Could not read file: {e}")
            continue
        links = extract_links(text)
        per_file_links[f] = links
        for url, _ in links:
            if classify(url) == "external" and not any(p.search(url) for p in ignore_patterns):
                external_urls.add(url)

    print(f"Scanning {len(files)} markdown file(s), {len(external_urls)} unique external URL(s)...")

    external_results = {}
    if external_urls:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            future_to_url = {
                pool.submit(check_external_with_retry, url, args.timeout): url
                for url in external_urls
            }
            for future in concurrent.futures.as_completed(future_to_url):
                url = future_to_url[future]
                external_results[url] = future.result()

    total = ok = broken = skipped = 0
    broken_report = []

    for f, links in per_file_links.items():
        for url, line in links:
            kind = classify(url)
            total += 1

            if kind == "skip":
                skipped += 1
                continue

            if any(p.search(url) for p in ignore_patterns):
                skipped += 1
                continue

            if kind == "external":
                success, reason = external_results[url]
            else:
                success, reason = check_local(url, f, repo_root)

            if success:
                ok += 1
            else:
                broken += 1
                broken_report.append((f, line, url, reason))
                print(f"::error file={f},line={line}::Broken link: {url} ({reason})")

    print()
    print("LinkSweep summary")
    print("------------------")
    print(f"  checked: {total}   ok: {ok}   broken: {broken}   skipped: {skipped}")

    if broken_report:
        print()
        print("Broken links:")
        for f, line, url, reason in broken_report:
            print(f"  {f}:{line}  {url}  -> {reason}")

    if broken and fail_on_error:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
