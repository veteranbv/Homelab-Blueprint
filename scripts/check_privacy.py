#!/usr/bin/env python3
"""Reject common private-infrastructure identifiers in public content."""

from __future__ import annotations

import codecs
import ipaddress
import os
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BINARY_SUFFIXES = {
    ".br",
    ".eot",
    ".gif",
    ".gz",
    ".ico",
    ".jpeg",
    ".jpg",
    ".mp3",
    ".mp4",
    ".otf",
    ".pdf",
    ".png",
    ".ttf",
    ".wasm",
    ".webp",
    ".woff",
    ".woff2",
    ".zip",
}
SKIP_DIRECTORIES = {"node_modules", "dist", "playwright-report", "test-results", "__pycache__", ".git"}
PATTERNS = {
    "local user path": re.compile(r"(?:/Users|(?<![\w.-])/home)/[A-Za-z0-9._-]+"),
    "1Password reference": re.compile(r"op://"),
    "MAC address": re.compile(r"\b[0-9A-Fa-f]{2}([:-])(?:[0-9A-Fa-f]{2}\1){4}[0-9A-Fa-f]{2}\b"),
    # The end may be a wildcard: 192.168.<n>.x names a network as well as an address does.
    "private 10/8 address": re.compile(r"\b10\.\d{1,3}(?:\.(?:\d{1,3}|[xX*])){2}(?!\w)"),
    "private 172.16/12 address": re.compile(r"\b172\.(?:1[6-9]|2\d|3[01])(?:\.(?:\d{1,3}|[xX*])){2}(?!\w)"),
    "private 192.168/16 address": re.compile(r"\b192\.168\.\d{1,3}\.(?:\d{1,3}|[xX*])(?!\w)"),
    "email address": re.compile(r"(?<!/)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE),
    "local hostname": re.compile(r"\b[A-Za-z0-9][A-Za-z0-9.-]*\.(?:local|lan|home\.arpa|internal|ts\.net)\b", re.IGNORECASE),
    "VLAN identifier": re.compile(
        r"(?<![A-Za-z0-9])VLANs?(?:[\s_-]*(?:IDs?|tags?))?[\"']?[\s_:=#-]*\d{1,4}\b", re.IGNORECASE
    ),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY"),
    # The name may carry a prefix (POSTGRES_PASSWORD) or be a quoted JSON key.
    "assigned secret": re.compile(
        r"(?<![\w-])[\w-]*(?:password|passwd|token|api[_-]?key|secret(?:[_-](?:access[_-])?key)?)"
        r"[\"']?\s*[:=]\s*"
        r"(?:[\"'][A-Za-z0-9_./+=-]{12,}[\"']|(?:gh[pousr]_|sk-|xox[baprs]-)[A-Za-z0-9_-]{8,}"
        r"|[A-Za-z0-9_+=/-]{16,})",
        re.IGNORECASE,
    ),
}
IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\.?\d)")
IPV6 = re.compile(r"(?<![0-9A-Za-z_:])(?=[0-9A-Fa-f:]*:)[0-9A-Fa-f:]{2,}(?![0-9A-Za-z_:])")
SKIP_FILES = {Path(__file__).resolve()}
# The vendored review evaluator's test and fixture model commit metadata with
# synthetic addresses (`example.test`, a numeric-id GitHub noreply form), and
# its source repository rejects real identities in them. Only the email check
# is relaxed, only for these exact files; every other check still applies.
SYNTHETIC_EMAIL_FILES = {
    Path(".github/scripts/fixtures/codex_review/synthetic_review.json"),
    Path(".github/scripts/test_review_contract.py"),
}


def read_text(path: Path) -> str | None:
    if path.suffix.lower() in BINARY_SUFFIXES:
        return None
    data = path.read_bytes()
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", "replace")
    if b"\0" in data:
        return None
    # One byte of another encoding must not hide the rest of the file.
    return data.decode("utf-8", "replace")


def configured_terms() -> list[str]:
    raw = os.environ.get("BLUEPRINT_PRIVATE_TERMS", "")
    return [term.strip() for term in raw.split(",") if len(term.strip()) >= 4]


def scan(root: Path = ROOT, private_terms: list[str] | None = None) -> list[str]:
    errors: list[str] = []
    terms = configured_terms() if private_terms is None else private_terms
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if (
            not path.is_file()
            or any(part in SKIP_DIRECTORIES for part in relative.parts)
            or path.resolve() in SKIP_FILES
        ):
            continue
        if any(term.casefold() in str(relative).casefold() for term in terms):
            errors.append(f"{relative}: configured private term in the file name")
        text = read_text(path)
        if text is None:
            continue
        for label, pattern in PATTERNS.items():
            if label == "email address" and relative in SYNTHETIC_EMAIL_FILES:
                continue
            for match in pattern.finditer(text):
                if (
                    label == "email address"
                    and relative == Path(".github/scripts/review_contract.py")
                    and match.group().casefold() == "noreply@github.com"
                ):
                    continue
                line = text.count("\n", 0, match.start()) + 1
                errors.append(f"{relative}:{line}: {label}")
        for pattern in (IPV4, IPV6):
            for match in pattern.finditer(text):
                try:
                    address = ipaddress.ip_address(match.group())
                except ValueError:
                    continue
                if address.is_loopback or address.is_unspecified:
                    continue
                line = text.count("\n", 0, match.start()) + 1
                errors.append(f"{relative}:{line}: literal IP address")
        lowered = text.casefold()
        for term in terms:
            index = lowered.find(term.casefold())
            if index >= 0:
                line = text.count("\n", 0, index) + 1
                errors.append(f"{relative}:{line}: configured private term")
    return errors


def main() -> int:
    errors = scan()
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("No configured private-infrastructure patterns found (defense-in-depth scan).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
