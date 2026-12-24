#!/usr/bin/env python3
"""Check repository-local Markdown and HTML image links."""

from __future__ import annotations

import argparse
import concurrent.futures
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRECTORIES = {".git", "dist", "node_modules", "playwright-report", "test-results"}
# Only the end of the link text matters, so a badge inside a link is fine. The
# target may hold one pair of parentheses, as Wikipedia addresses do.
MARKDOWN_LINK = re.compile(r"\]\(((?:[^()]|\([^()]*\))*)\)")
REFERENCE = re.compile(r"^ {0,3}\[(?!\^)[^\]]+\]:[ \t]*(\S+)", re.MULTILINE)
HTML_LINK = re.compile(r"\b(?:src|href)=\"([^\"]*)\"")
HTML_SRCSET = re.compile(r"\bsrcset=\"([^\"]+)\"")
HTML_ANCHOR = re.compile(r"\b(?:id|name)=\"([^\"]+)\"")
FENCED_CODE = re.compile(r"^(`{3,}|~{3,}).*?^\1", re.MULTILINE | re.DOTALL)
HEADING = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t#]*$", re.MULTILINE)


def targets(text: str) -> list[str]:
    srcset_targets = [
        candidate.strip().split()[0]
        for srcset in HTML_SRCSET.findall(text)
        for candidate in srcset.split(",")
        if candidate.strip()
    ]
    links = MARKDOWN_LINK.findall(text) + REFERENCE.findall(text) + HTML_LINK.findall(text)
    # A target may be followed by a title: [text](page.md "Title").
    return [(link.split() or [""])[0].strip("<>") for link in links] + srcset_targets


def anchors(text: str) -> set[str]:
    """Return the names GitHub gives the headings, plus any set in HTML."""
    found = set(HTML_ANCHOR.findall(text))
    seen: dict[str, int] = {}
    for heading in HEADING.findall(FENCED_CODE.sub("", text)):
        words = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)
        slug = re.sub(r"[^\w\- ]", "", words.strip().lower()).replace(" ", "-")
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        found.add(f"{slug}-{count}" if count else slug)
    return found


def markdown_files(root: Path = ROOT) -> list[Path]:
    return [
        path
        for path in sorted(root.rglob("*.md"))
        if not any(part in SKIP_DIRECTORIES for part in path.relative_to(root).parts)
    ]


def check(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    for markdown in markdown_files(root):
        source = markdown.relative_to(root)
        for target in targets(markdown.read_text(encoding="utf-8")):
            if not target:
                errors.append(f"{source}: empty link")
                continue
            parsed = urlsplit(target)
            if parsed.scheme or parsed.netloc:
                continue
            local = unquote(parsed.path)
            resolved = root / local.lstrip("/") if local.startswith("/") else markdown.parent / local
            if not local:
                resolved = markdown
            if not resolved.exists():
                errors.append(f"{source}: missing {target}")
            elif (
                parsed.fragment
                and resolved.suffix == ".md"
                and unquote(parsed.fragment) not in anchors(resolved.read_text(encoding="utf-8"))
            ):
                errors.append(f"{source}: no heading for {target}")
    return errors


def external_urls(root: Path = ROOT) -> list[str]:
    urls: set[str] = set()
    for markdown in markdown_files(root):
        for target in targets(markdown.read_text(encoding="utf-8")):
            parsed = urlsplit(target)
            if parsed.scheme in {"http", "https"}:
                urls.add(parsed._replace(fragment="").geturl())
    return sorted(urls)


def check_external_url(url: str) -> str | None:
    request = urllib.request.Request(
        url,
        method="HEAD",
        headers={"User-Agent": "homelab-blueprint-link-audit"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            if response.status >= 400:
                return f"{url}: HTTP {response.status}"
    except urllib.error.HTTPError as exc:
        if exc.code in {401, 403, 405, 429}:
            return None
        return f"{url}: HTTP {exc.code}"
    except (OSError, urllib.error.URLError) as exc:
        return f"{url}: {exc}"
    return None


def check_external(root: Path = ROOT) -> list[str]:
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        results = executor.map(check_external_url, external_urls(root))
    return sorted(result for result in results if result is not None)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--external", action="store_true", help="also check external citations")
    args = parser.parse_args()
    errors = check()
    if args.external:
        errors.extend(check_external())
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    scope = "local and external" if args.external else "repository-local"
    print(f"All {scope} links resolve.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
