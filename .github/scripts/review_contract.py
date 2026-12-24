# Vendored copy of the shared exact-version review evaluator. Do not
# edit here; change it at its source and re-vendor.
"""Exact-version Codex code+security review qualification.

One evaluator shared by the maintainer's review CLI and the required `review-gate`
Actions job, which loads this file by path from trusted default-branch code. It is
therefore standard-library only; `test_review_contract.py` enforces that.

A PR qualifies only when all of these hold for the live head:

* open, ready-for-review lifecycle, complete paginated evidence;
* a present, unedited request from the exact repository owner targeting the
  full head SHA (the generated marker's head, or the only commit a hand-typed
  request names; prose mentions never authorize another target), created
  after the last lifecycle reset (ready, reopen, force-push, base change), so
  an older generation cannot qualify a force-push back;
* code review: the bot's typed `codex-review-state:v1` summary reports
  `completed` on the full head with no unresolved findings, its table row
  agrees and completed after that request, and an unedited, immutable receipt
  of the same kind and commit arrived after the request;
* security review is advisory: it is never required or awaited, but unresolved
  findings it reports on the current head block. A security entry that is all
  null with no security row or marker means it never ran and does not block;
  any other unrecognized or contradictory security entry blocks. A completed
  security review whose typed state leaves `has_unresolved_findings` null
  counts as clean only when Codex's own unedited receipt for the head states
  the exact clean result and the summary's security marker confirms
  completion on the full head;
* zero unresolved review threads from any author.

Reactions, request echoes, clean prose, response counts and the summary's
mutable edit time are never evidence. Unknown schema versions, statuses or
contradictory evidence block. Reasons are stable machine-readable codes.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal, NotRequired, TypedDict, cast

SCHEMA_VERSION = 1
BOT_LOGIN = "chatgpt-codex-connector[bot]"
Kind = Literal["code_review", "security_review"]
KINDS: tuple[Kind, ...] = ("code_review", "security_review")
# Code review is the hard gate. Security review is advisory (owner decision
# 2026-10-27): never required or awaited, but unresolved findings it reports on
# the current head block until addressed, like any other finding.
REQUIRED_KINDS: tuple[Kind, ...] = ("code_review",)

# Receipts are posted a second or two before the summary row records completion.
RECEIPT_SKEW = timedelta(seconds=120)

_SHA_RE = re.compile(r"\b[0-9a-f]{40}\b")
_REQUEST_RE = re.compile(r"\A\s*@codex[ \t]+(security[ \t]+)?review(?=\s|\Z)", re.IGNORECASE)
_REQUEST_MARKER_RE = re.compile(r"<!-- homelab-review-request:v1 (\{[^\n]*?\}) -->")
_SUMMARY_MARKER = "<!-- codex-pull-request-review-summary -->"
_STATE_RE = re.compile(r"<!-- codex-review-state:(v\d+) (\{[^\n]*?\}) -->")
_RECEIPT_MARKER = "<!-- codex-review-receipt:v1 -->"
_RECEIPT_ANY_VERSION_RE = re.compile(r"<!-- codex-review-receipt:(v\d+) -->")
_REVIEWED_COMMIT_RE = re.compile(r"\*\*Reviewed commit:\*\*\s*`([0-9a-f]{10,40})`")
# Codex's explicit clean security result, as a whole line of its own receipt.
# Codex can send it with a typed `has_unresolved_findings: null`.
_SECURITY_CLEAN_RE = re.compile(
    r"^Security review completed\. No security issues were found in this pull request\.[ \t]*$",
    re.MULTILINE,
)
_SECURITY_MARKER_RE = re.compile(r"<!-- codex-security-review:(v\d+) (\{[^\n]*?\}) -->")
_SECURITY_MARKER_ANY_RE = re.compile(r"<!-- codex-security-review:")
# The typed entry Codex writes for a review that never ran on this PR, as it
# does on every PR while automatic security review is off.
_NOT_RUN_ENTRY = {
    "commit_sha": None,
    "has_any_findings": None,
    "has_unresolved_findings": None,
    "status": None,
}
# Advisory kinds are never awaited, but these say the typed entry is not one we
# understand or contradicts the summary, so it could be hiding findings.
_ADVISORY_BLOCKING = frozenset(
    {"summary_kind_missing", "summary_kind_unknown", "summary_row_contradicts_state"}
)
_ROW_RE = re.compile(
    r"^\|[^|]*\*\*(Code Review|Security Review)\*\*\s*\|(?P<status>[^|]*)\|"
    r"\s*`(?P<sha>[0-9a-f]{7,40})`\s*\|",
    re.MULTILINE,
)
_ROW_TIME_RE = re.compile(r'<relative-time datetime="([^"]+)">')
_FAILURE_RE = re.compile(
    r"Codex Review: Something went wrong|usage limits have been reached", re.IGNORECASE
)
# Owner rule: no AI attribution anywhere, and only the owner's identity pushes.
_AI_TOOLS = r"(claude|anthropic|codex|openai|chatgpt|copilot|cursor|gemini)"
ATTRIBUTION_RE = re.compile(
    rf"^\s*(co-authored-by:.*{_AI_TOOLS}.*|.*generated (with|by) \[?{_AI_TOOLS}.*)$",
    re.IGNORECASE,
)
_BOT_EMAIL_RE = re.compile(r"\[bot\]@users\.noreply\.github\.com$", re.IGNORECASE)
_ALLOWED_BOT_EMAIL_RE = re.compile(
    r"^(?:49699333\+)?dependabot\[bot\]@users\.noreply\.github\.com$",
    re.IGNORECASE,
)
_GITHUB_WEBFLOW_COMMITTER_EMAIL = "noreply@github.com"
_DEPENDABOT_MANIFEST_FILES = frozenset(
    {"uv.lock", "pyproject.toml", "package-lock.json", "package.json", "go.mod", "go.sum"}
)
_REQUIREMENTS_RE = re.compile(r"^requirements.*\.txt$")
_DEV_GROUP_RE = re.compile(
    r"\b(dev(elopment)?[- ]dependencies|minor[- ]and[- ]patch)\b", re.IGNORECASE
)
_SEMVER_BUMP_RE = re.compile(
    r"\bfrom\s+v?(?P<maj1>\d+)\.(?P<min1>\d+)\.(?P<pat1>\d+)"
    r"(?:\.(?P<rev1>\d+))?(?P<suf1>(?:\.\w|[-+_a-zA-Z])[^\s,;)]*)?"
    r"\s+to\s+v?(?P<maj2>\d+)\.(?P<min2>\d+)\.(?P<pat2>\d+)"
    r"(?:\.(?P<rev2>\d+))?(?P<suf2>(?:\.\w|[-+_a-zA-Z])[^\s,;)]*)?",
    re.IGNORECASE,
)
# Dependabot's commit message names every update twice: a line with its versions
# and an entry in the metadata list at the end. It links to release notes but
# never quotes them, so it holds no text written upstream.
_GROUP_UPDATE_RE = re.compile(r"^Updates `(?P<name>[^`]+)`(?P<versions>.*)$", re.MULTILINE)
_GROUP_ENTRY_RE = re.compile(r"^- dependency-name: ([\"']?)(?P<name>\S+)\1$", re.MULTILINE)
_ROW_KIND: dict[str, Kind] = {"Code Review": "code_review", "Security Review": "security_review"}
_STATUSES = {"completed", "running"}
LIFECYCLE_EVENTS = {
    "ReadyForReviewEvent",
    "ReopenedEvent",
    "ConvertToDraftEvent",
    "HeadRefForcePushedEvent",
    "BaseRefChangedEvent",
    "BaseRefForcePushedEvent",
    "AutomaticBaseChangeSucceededEvent",
}


class Comment(TypedDict):
    id: int
    author: str  # REST form: bots carry the `[bot]` suffix
    author_type: str  # GraphQL __typename: User | Bot | ...
    created_at: str
    edited: bool
    body: str
    last_edited_at: NotRequired[str | None]


class Review(Comment):
    state: str
    commit_sha: str


class CommitInfo(TypedDict):
    sha: str
    message: str
    author_email: str
    committer_email: str


class LifecycleEvent(TypedDict):
    type: str
    created_at: str


class Snapshot(TypedDict):
    """Normalized live PR evidence. `complete` is False if any page was missing."""

    repository: str
    owner: str
    owner_type: str
    number: int
    state: str
    draft: bool
    head_sha: str
    base_ref: str
    base_sha: str
    comments: list[Comment]
    reviews: list[Review]
    unresolved_threads: int
    lifecycle_events: list[LifecycleEvent]
    title: str
    body: str
    commits: list[CommitInfo]
    complete: bool
    incomplete_reasons: list[str]
    pr_author: NotRequired[str]
    changed_files: NotRequired[list[str]]
    has_renamed_files: NotRequired[bool]


@dataclass
class KindResult:
    state: str = "not_requested"
    commit_sha: str | None = None
    completed_at: str | None = None
    receipt_id: int | None = None
    reasons: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, object]:
        return {
            "state": self.state,
            "commit_sha": self.commit_sha,
            "completed_at": self.completed_at,
            "receipt_id": self.receipt_id,
            "reasons": self.reasons,
        }


@dataclass
class Verdict:
    qualified: bool
    head_sha: str
    base_sha: str
    epoch: str | None
    requests: dict[str, dict[str, object] | None]
    kinds: dict[str, KindResult]
    reasons: list[str]
    evidence_time: str | None
    exemption: str | None = None

    def to_json(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "schema_version": SCHEMA_VERSION,
            "qualified": self.qualified,
            "head_sha": self.head_sha,
            "base_sha": self.base_sha,
            "lifecycle_epoch": self.epoch,
            "requests": self.requests,
            "kinds": {kind: result.to_json() for kind, result in self.kinds.items()},
            "reasons": self.reasons,
            "evidence_time": self.evidence_time,
        }
        if self.exemption is not None:
            payload["exemption"] = self.exemption
        return payload


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def format_time(value: datetime | None) -> str | None:
    return value.isoformat().replace("+00:00", "Z") if value else None


def request_body(head_sha: str, base_ref: str, base_sha: str) -> str:
    """The exact owner request the maintainer's review CLI posts.

    The first line is the bare `@codex review <head>` command, so repositories
    still on the retired polling gate (which matches only that line) recognize
    it during migration.
    """
    marker = json.dumps(
        {"head_sha": head_sha, "base_ref": base_ref, "base_sha": base_sha},
        sort_keys=True,
        separators=(",", ":"),
    )
    return (
        f"@codex review {head_sha}\n\nAgainst `{base_ref}` at `{base_sha}`.\n\n"
        f"<!-- homelab-review-request:v1 {marker} -->"
    )


def _request_kinds(body: str) -> tuple[Kind, ...]:
    match = _REQUEST_RE.match(body)
    if not match:
        return ()
    # Either command authorizes a generation for both kinds. Observed on this
    # account, `@codex security review` starts an ordinary code review; security
    # review runs only through the owner's "whenever code review runs" setting.
    # Each kind still needs its own typed completion and receipt.
    return KINDS


def _marker(body: str) -> dict[str, str] | None:
    """The generated request's structured head/base, or None when absent or malformed."""
    match = _REQUEST_MARKER_RE.search(body)
    if not match:
        return None
    try:
        marker = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None
    if not isinstance(marker, dict):
        return None
    head, base = marker.get("head_sha"), marker.get("base_sha")
    if not all(isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{40}", sha) for sha in (head, base)):
        return None
    return {"head_sha": cast(str, head), "base_sha": cast(str, base)}


def _request_head(body: str) -> str | None:
    """The one head a request targets, or None when it names none or several.

    A generated request names its head in the marker and may mention only that
    head and its base. A hand-typed request must name exactly one full commit,
    so prose mentioning the current head never authorizes a different target.
    """
    named = set(_SHA_RE.findall(body))
    if _REQUEST_MARKER_RE.search(body):
        marker = _marker(body)
        if marker is None or not named <= {marker["head_sha"], marker["base_sha"]}:
            return None
        return marker["head_sha"]
    return named.pop() if len(named) == 1 else None


def _request_base(body: str) -> str | None:
    marker = _marker(body)
    return marker["base_sha"] if marker else None


def _is_bot(comment: Comment) -> bool:
    return comment["author"] == BOT_LOGIN and comment["author_type"] == "Bot"


def _receipt_kind(body: str) -> Kind | None:
    """Kind of an immutable receipt, or None when not exactly one kind."""
    if _RECEIPT_MARKER not in body:
        return None
    security = "Codex Security Review" in body
    code = "### 💡 Codex Review" in body or re.search(r"^Codex Review:", body, re.M) is not None
    if security == code:
        return None
    return "security_review" if security else "code_review"


def _lifecycle_epoch(snapshot: Snapshot) -> datetime | None:
    times = [
        parse_time(event["created_at"])
        for event in snapshot["lifecycle_events"]
        if event["type"] in LIFECYCLE_EVENTS
    ]
    known = [time for time in times if time is not None]
    return max(known) if known else None


@dataclass
class _Summary:
    state: dict[str, object]
    rows: dict[Kind, tuple[str, str, datetime | None]]
    security_head: str | None = None  # full head of a single completed v1 security marker
    security_marker: bool = False  # any codex-security-review marker, any version or status


def _parse_summary(snapshot: Snapshot, reasons: list[str]) -> _Summary | None:
    summaries = [
        c for c in snapshot["comments"] if _is_bot(c) and c["body"].startswith(_SUMMARY_MARKER)
    ]
    if not summaries:
        return None
    if len(summaries) > 1:
        reasons.append("summary_ambiguous")
        return None
    body = summaries[0]["body"]
    states = _STATE_RE.findall(body)
    if len(states) != 1:
        reasons.append("summary_state_missing" if not states else "summary_state_ambiguous")
        return None
    version, payload = states[0]
    if version != "v1":
        reasons.append("summary_state_unknown_version")
        return None
    try:
        state = json.loads(payload)
    except json.JSONDecodeError:
        reasons.append("summary_state_malformed")
        return None
    if not isinstance(state, dict):
        reasons.append("summary_state_malformed")
        return None
    rows: dict[Kind, tuple[str, str, datetime | None]] = {}
    for match in _ROW_RE.finditer(body):
        kind = _ROW_KIND[match.group(1)]
        if kind in rows:
            reasons.append("summary_rows_ambiguous")
            return None
        status_cell = match.group("status")
        times = _ROW_TIME_RE.findall(status_cell)
        status = "completed" if "**Completed**" in status_cell else "other"
        rows[kind] = (status, match.group("sha"), parse_time(times[0]) if len(times) == 1 else None)
    return _Summary(
        state=cast(dict[str, object], state),
        rows=rows,
        security_head=_security_head(body),
        security_marker=_SECURITY_MARKER_ANY_RE.search(body) is not None,
    )


def _not_run(kind: Kind, entry: dict[str, object], summary: _Summary) -> bool:
    """Whether the typed entry is Codex's exact never-ran shape with nothing contradicting it."""
    if entry != _NOT_RUN_ENTRY or kind in summary.rows:
        return False
    return kind != "security_review" or not summary.security_marker


def _security_head(body: str) -> str | None:
    """Full head of the summary's one `codex-security-review:v1` completed marker."""
    markers = _SECURITY_MARKER_RE.findall(body)
    if len(markers) != 1 or markers[0][0] != "v1":
        return None
    try:
        marker = json.loads(markers[0][1])
    except json.JSONDecodeError:
        return None
    if not isinstance(marker, dict) or marker.get("status") != "completed":
        return None
    head = marker.get("headSha")
    return head if isinstance(head, str) and re.fullmatch(r"[0-9a-f]{40}", head) else None


def _latest_request(
    snapshot: Snapshot, kind: Kind, epoch: datetime | None
) -> tuple[Comment, datetime] | None:
    latest: tuple[Comment, datetime] | None = None
    for comment in snapshot["comments"]:
        if comment["edited"]:
            continue
        if comment["author"] != snapshot["owner"] or comment["author_type"] != "User":
            continue
        if kind not in _request_kinds(comment["body"]):
            continue
        if _request_head(comment["body"]) != snapshot["head_sha"]:
            continue
        created = parse_time(comment["created_at"])
        if created is None or (epoch is not None and created <= epoch):
            continue
        if latest is None or created > latest[1]:
            latest = (comment, created)
    return latest


def _receipt(snapshot: Snapshot, kind: Kind, after: datetime, until: datetime) -> Comment | None:
    """Latest unedited bot receipt of exactly `kind` for the head in (after, until]."""
    matches = _receipts(snapshot, kind, after, until)
    return matches[-1] if matches else None


def _receipts(
    snapshot: Snapshot, kind: Kind, after: datetime | None, until: datetime
) -> list[Comment]:
    """Unedited bot receipts of exactly `kind` for the head in (after, until], oldest first."""
    head = snapshot["head_sha"]
    candidates: list[Comment] = []
    for comment in snapshot["comments"]:
        reviewed = _REVIEWED_COMMIT_RE.findall(comment["body"])
        if len(reviewed) == 1 and head.startswith(reviewed[0]):
            candidates.append(comment)
    for review in snapshot["reviews"]:
        if review["state"] != "DISMISSED" and review["commit_sha"] == head:
            candidates.append(review)
    matches: list[tuple[datetime, Comment]] = []
    for item in candidates:
        created = parse_time(item["created_at"])
        if (
            _is_bot(item)
            and not item["edited"]
            and not _FAILURE_RE.search(item["body"])
            and _receipt_kind(item["body"]) == kind
            and created is not None
            and (after is None or after < created)
            and created <= until
        ):
            matches.append((created, item))
    return [item for _, item in sorted(matches, key=lambda match: match[0])]


def _failures(snapshot: Snapshot, after: datetime) -> list[datetime]:
    """Bot failure replies (untyped: they apply to every kind) after `after`."""
    times = [
        parse_time(c["created_at"])
        for c in snapshot["comments"]
        if _is_bot(c) and _FAILURE_RE.search(c["body"])
    ]
    return sorted(t for t in times if t is not None and t > after)


def _evaluate_kind(
    snapshot: Snapshot,
    kind: Kind,
    epoch: datetime | None,
    summary: _Summary | None,
) -> tuple[KindResult, datetime | None]:
    result = KindResult()
    request = _latest_request(snapshot, kind, epoch)
    if request is None:
        result.reasons.append("request_missing")
        return result, None
    requested_at = request[1]
    result.state = "requested"
    failures = _failures(snapshot, requested_at)
    if summary is None:
        if failures:
            result.state = "error"
            result.reasons.append("review_error_reported")
        else:
            result.reasons.append("summary_missing")
        return result, None
    entry = summary.state.get(kind)
    if not isinstance(entry, dict):
        result.state = "blocked"
        result.reasons.append("summary_kind_missing")
        return result, None
    status, sha = entry.get("status"), entry.get("commit_sha")
    unresolved = entry.get("has_unresolved_findings")
    if _not_run(kind, cast(dict[str, object], entry), summary):
        result.state = "not_run"
        result.reasons.append("summary_kind_not_run")
        return result, None
    if status not in _STATUSES or not isinstance(sha, str):
        result.state = "blocked"
        result.reasons.append("summary_kind_unknown")
        return result, None
    result.commit_sha = sha
    if sha != snapshot["head_sha"]:
        if failures:
            result.state = "error"
            result.reasons.append("review_error_reported")
        else:
            result.state = "stale"
            result.reasons.append("summary_other_commit")
        return result, None
    if status == "running":
        if failures:
            result.state = "error"
            result.reasons.append("review_error_reported")
        else:
            result.state = "running"
        return result, None
    row = summary.rows.get(kind)
    if row is None or row[0] != "completed" or not sha.startswith(row[1]) or row[2] is None:
        result.state = "blocked"
        result.reasons.append("summary_row_contradicts_state")
        return result, None
    completed_at = row[2]
    result.completed_at = format_time(completed_at)
    if completed_at <= requested_at:
        result.state = "stale"
        result.reasons.append("completed_before_request")
        return result, None
    window = (requested_at, completed_at + RECEIPT_SKEW)
    if unresolved is not False and not (
        unresolved is None and _explicit_security_clean(snapshot, kind, entry, summary, *window)
    ):
        result.state = "findings"
        result.reasons.append("unresolved_findings")
        return result, None
    receipt = _receipt(snapshot, kind, *window)
    if receipt is None:
        result.state = "blocked"
        result.reasons.append("receipt_missing")
        return result, None
    receipt_at = parse_time(receipt["created_at"])
    if any(
        receipt_at is None or failure >= receipt_at for failure in _failures(snapshot, requested_at)
    ):
        result.state = "error"
        result.reasons.append("review_error_reported")
        return result, None
    result.state = "completed"
    result.receipt_id = receipt["id"]
    # Freshness must cover the receipt that made this kind qualify, which can
    # follow the summary's completion time by up to RECEIPT_SKEW.
    return result, max(completed_at, receipt_at) if receipt_at else completed_at


def _explicit_security_clean(
    snapshot: Snapshot,
    kind: Kind,
    entry: dict[str, object],
    summary: _Summary,
    after: datetime | None,
    until: datetime,
) -> bool:
    """Whether a null-findings security completion is Codex's explicit clean result.

    Codex's security review can finish with typed `has_unresolved_findings: null`
    yet state the clean result in its receipt. That counts only when the summary
    claims no findings, its security marker confirms completion on the full head,
    and every unedited bot security receipt for the head in this request's window
    states the exact clean line. Anything else stays unknown and blocks.
    """
    if kind != "security_review" or entry.get("has_any_findings") not in (None, False):
        return False
    if summary.security_head != snapshot["head_sha"]:
        return False
    receipts = _receipts(snapshot, kind, after, until)
    return bool(receipts) and all(_SECURITY_CLEAN_RE.search(r["body"]) for r in receipts)


def has_attribution(text: str) -> bool:
    return any(ATTRIBUTION_RE.match(line) for line in text.splitlines())


def _is_dependabot_email(email: str) -> bool:
    return bool(_ALLOWED_BOT_EMAIL_RE.fullmatch(email))


def _is_dependabot_committer_email(email: str) -> bool:
    return _is_dependabot_email(email) or email.lower() == _GITHUB_WEBFLOW_COMMITTER_EMAIL


def _identity_violations(snapshot: Snapshot) -> list[str]:
    """AI attribution or app/bot authorship anywhere that can reach main."""
    reasons: list[str] = []
    if has_attribution(snapshot["title"]) or has_attribution(snapshot["body"]):
        reasons.append("ai_attribution_in_description")
    for commit in snapshot["commits"]:
        short = commit["sha"][:7]
        if has_attribution(commit["message"]):
            reasons.append(f"ai_attribution_in_commit:{short}")
        for email in (commit["author_email"], commit["committer_email"]):
            if _BOT_EMAIL_RE.search(email) and not _is_dependabot_email(email):
                reasons.append(f"non_owner_commit:{short}")
                break
    return reasons


def _head_findings(snapshot: Snapshot, summary: _Summary | None, kind: Kind) -> bool:
    """Whether the typed summary reports unresolved findings of `kind` on the head."""
    entry = summary.state.get(kind) if summary else None
    return (
        isinstance(entry, dict)
        and entry.get("commit_sha") == snapshot["head_sha"]
        and entry.get("has_unresolved_findings") is True
    )


def _head_summary_blocking(
    snapshot: Snapshot,
    summary: _Summary | None,
    kind: Kind,
    epoch: datetime | None = None,
) -> list[str]:
    """Fail-closed summary checks on the current head, even without an active request."""
    if summary is None:
        return []
    entry = summary.state.get(kind)
    if not isinstance(entry, dict):
        return ["summary_kind_missing"]
    typed_entry = cast(dict[str, object], entry)
    if _not_run(kind, typed_entry, summary):
        return []
    status, sha = typed_entry.get("status"), typed_entry.get("commit_sha")
    if status not in _STATUSES or not isinstance(sha, str):
        return ["summary_kind_unknown"]
    if sha != snapshot["head_sha"]:
        return []
    unresolved = typed_entry.get("has_unresolved_findings")
    if unresolved is True:
        return ["unresolved_findings"]
    if status == "running":
        return []
    row = summary.rows.get(kind)
    if row is None or row[0] != "completed" or not sha.startswith(row[1]) or row[2] is None:
        return ["summary_row_contradicts_state"]
    if unresolved is False:
        return []
    if unresolved is None and _explicit_security_clean(
        snapshot,
        kind,
        typed_entry,
        summary,
        epoch,
        row[2] + RECEIPT_SKEW,
    ):
        return []
    return ["unresolved_findings"] if kind == "security_review" else ["findings_unknown"]


def _is_docs_only_path(path: str) -> bool:
    if not path or path.startswith("/"):
        return False
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return False
    if parts[-1] == "AGENTS.md":
        return False
    return path == "README.md" or (path.startswith("docs/") and path.endswith(".md"))


def _is_dependabot_manifest_path(path: str) -> bool:
    if not path or path.startswith("/"):
        return False
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return False
    if path.startswith(".github/"):
        return False
    base = parts[-1]
    return base in _DEPENDABOT_MANIFEST_FILES or bool(_REQUIREMENTS_RE.match(base))


def _is_minor_or_patch_bump(match: re.Match[str]) -> bool:
    if match.group("suf1") or match.group("suf2"):
        return False
    maj1, min1, pat1 = int(match.group("maj1")), int(match.group("min1")), int(match.group("pat1"))
    maj2, min2, pat2 = int(match.group("maj2")), int(match.group("min2")), int(match.group("pat2"))
    rev1 = int(match.group("rev1") or 0)
    rev2 = int(match.group("rev2") or 0)
    if maj1 == maj2 == 0:  # a new 0.x version may break what the last one allowed
        return min1 == min2 and (pat2, rev2) > (pat1, rev1)
    return maj1 == maj2 and (min2, pat2, rev2) > (min1, pat1, rev1)


def _is_minor_or_patch_group(message: str) -> bool:
    """Whether Dependabot's commit message lists only minor or patch updates.

    A group title names no versions, and the PR body can show only the first
    update before upstream release notes start, so neither can decide this.
    """
    updates = list(_GROUP_UPDATE_RE.finditer(message))
    names = [entry.group("name") for entry in _GROUP_ENTRY_RE.finditer(message)]
    if not updates or sorted(update.group("name") for update in updates) != sorted(names):
        return False
    bumps = [_SEMVER_BUMP_RE.fullmatch(update.group("versions").strip()) for update in updates]
    return all(bump is not None and _is_minor_or_patch_bump(bump) for bump in bumps)


def review_exemption(snapshot: Snapshot) -> str | None:
    """Return an explicit Codex-review exemption name, or None when review is required.

    Exemptions never waive lifecycle, thread, attribution, or finding checks;
    they only remove the requirement to wait for a Codex code-review receipt.
    """
    files = snapshot.get("changed_files") or []
    if not files or snapshot.get("has_renamed_files"):
        return None
    owner = snapshot.get("owner")
    if (
        owner
        and snapshot.get("pr_author") == owner
        and all(_is_docs_only_path(path) for path in files)
    ):
        return "docs_only"
    if snapshot.get("pr_author") == "dependabot[bot]" and all(
        _is_dependabot_manifest_path(path) for path in files
    ):
        commits = snapshot.get("commits") or []
        if not commits or not all(
            _is_dependabot_email(commit["author_email"])
            and _is_dependabot_committer_email(commit["committer_email"])
            for commit in commits
        ):
            return None
        title = snapshot.get("title") or ""
        matches = list(_SEMVER_BUMP_RE.finditer(title))
        if matches:
            if all(_is_minor_or_patch_bump(match) for match in matches):
                return "dependabot_minor_or_patch"
            return None
        if _DEV_GROUP_RE.search(title) and all(
            _is_minor_or_patch_group(commit["message"]) for commit in commits
        ):
            return "dependabot_minor_or_patch"
    return None


def evaluate(snapshot: Snapshot) -> Verdict:
    reasons: list[str] = []
    if not snapshot["complete"]:
        reasons.append("evidence_incomplete")
    if snapshot["state"] != "OPEN":
        reasons.append("pull_request_not_open")
    if snapshot["draft"]:
        reasons.append("pull_request_draft")
    if snapshot["owner_type"] != "User":
        reasons.append("owner_not_user")
    if snapshot["unresolved_threads"]:
        reasons.append("unresolved_threads")
    reasons.extend(_identity_violations(snapshot))
    epoch = _lifecycle_epoch(snapshot)
    latest_requests = {kind: _latest_request(snapshot, kind, epoch) for kind in KINDS}
    for comment in snapshot["comments"]:
        # An edited current-generation request makes its authorization ambiguous
        # unless a strictly newer unedited owner request supersedes both its
        # creation and its last edit timestamp.
        created = parse_time(comment["created_at"])
        edited_at = parse_time(comment.get("last_edited_at"))
        req_kinds = _request_kinds(comment["body"])
        if (
            comment["edited"]
            and (
                epoch is None
                or created is None
                or created >= epoch
                or edited_at is None
                or edited_at >= epoch
            )
            and comment["author"] == snapshot["owner"]
            and req_kinds
            and snapshot["head_sha"] in _SHA_RE.findall(comment["body"])  # any claim on this head
        ):
            superseded = (
                created is not None
                and edited_at is not None
                and all(
                    (latest := latest_requests[kind]) is not None
                    and latest[1] > created
                    and latest[1] > edited_at
                    for kind in req_kinds
                )
            )
            if not superseded:
                reasons.append("request_edited")
                break
    if any(
        _RECEIPT_ANY_VERSION_RE.search(c["body"]) and _RECEIPT_MARKER not in c["body"]
        for c in [*snapshot["comments"], *snapshot["reviews"]]
        if _is_bot(c)
    ):
        reasons.append("receipt_unknown_version")

    summary = _parse_summary(snapshot, reasons)
    exemption = review_exemption(snapshot)
    kinds: dict[str, KindResult] = {}
    completions: list[datetime] = []
    required_complete = True
    for kind in KINDS:
        result, completed = _evaluate_kind(snapshot, kind, epoch, summary)
        kinds[kind] = result
        if kind in REQUIRED_KINDS:
            if completed is not None:
                completions.append(completed)
            elif exemption is not None:
                summary_blocks = _head_summary_blocking(snapshot, summary, kind, epoch)
                if result.state == "findings" or _head_findings(snapshot, summary, kind):
                    required_complete = False
                    reasons.append(f"{kind}:unresolved_findings")
                elif summary_blocks:
                    required_complete = False
                    reasons.extend(f"{kind}:{reason}" for reason in summary_blocks)
                elif result.state == "blocked" and _ADVISORY_BLOCKING.intersection(result.reasons):
                    required_complete = False
                    reasons.extend(f"{kind}:{reason}" for reason in result.reasons)
                else:
                    result.state = "exempt"
                    result.reasons = [f"exempt:{exemption}"]
            else:
                required_complete = False
                reasons.extend(f"{kind}:{reason}" for reason in result.reasons or [result.state])
        elif result.state == "findings" or _head_findings(snapshot, summary, kind):
            # Advisory kinds never gate on completion, but findings they report
            # for this head block even when a newer request superseded them.
            reasons.append(f"{kind}:unresolved_findings")
        elif result.state == "blocked" and _ADVISORY_BLOCKING.intersection(result.reasons):
            # An entry we cannot read could carry findings: block, never pass.
            reasons.extend(f"{kind}:{reason}" for reason in result.reasons)
        elif completed is not None:
            completions.append(completed)  # the gate must also be newer than these
        elif advisory_blocks := _head_summary_blocking(snapshot, summary, kind, epoch):
            # Unrecognized, contradictory, or ambiguous null-findings entries on the
            # head must also block when no owner request exists or after a newer retry.
            reasons.extend(f"{kind}:{reason}" for reason in advisory_blocks)

    requests: dict[str, dict[str, object] | None] = {}
    for kind in KINDS:
        latest = latest_requests[kind]
        requests[kind] = (
            {
                "id": latest[0]["id"],
                "created_at": latest[0]["created_at"],
                "base_sha": _request_base(latest[0]["body"]),
            }
            if latest
            else None
        )
    unique = list(dict.fromkeys(reasons))
    return Verdict(
        qualified=not unique,
        head_sha=snapshot["head_sha"],
        base_sha=snapshot["base_sha"],
        epoch=format_time(epoch),
        requests=requests,
        kinds=kinds,
        reasons=unique,
        evidence_time=format_time(max(completions)) if required_complete and completions else None,
        exemption=exemption,
    )


# --------------------------------------------------------------------------
# Live collection through an injected `gh`-style JSON runner.

GhRunner = Callable[[list[str]], object]

_CONNECTIONS: dict[str, tuple[str, str]] = {
    "comments": (
        "",
        "databaseId createdAt lastEditedAt body author { __typename login }",
    ),
    "reviews": (
        "",
        "databaseId state submittedAt lastEditedAt body commit { oid } author { __typename login }",
    ),
    "reviewThreads": ("", "isResolved"),
    "commits": ("", "commit { oid message author { email } committer { email } }"),
    "files": ("", "path changeType"),
    "timelineItems": (
        ", itemTypes: [READY_FOR_REVIEW_EVENT, REOPENED_EVENT, CONVERT_TO_DRAFT_EVENT, "
        "HEAD_REF_FORCE_PUSHED_EVENT, BASE_REF_CHANGED_EVENT, BASE_REF_FORCE_PUSHED_EVENT, "
        "AUTOMATIC_BASE_CHANGE_SUCCEEDED_EVENT]",
        "__typename "
        + " ".join(f"... on {name} {{ createdAt }}" for name in sorted(LIFECYCLE_EVENTS)),
    ),
}


def _connection(key: str, *, after: bool) -> str:
    args, nodes = _CONNECTIONS[key]
    cursor = ", after: $after" if after else ""
    return (
        f"{key}(first: 100{cursor}{args}) "
        f"{{ pageInfo {{ hasNextPage endCursor }} nodes {{ {nodes} }} }}"
    )


_PR_FIELDS = "state isDraft headRefOid baseRefName baseRefOid"
_FIRST_QUERY = (
    "query($owner: String!, $repo: String!, $pr: Int!) { repository(owner: $owner, "
    "name: $repo) { owner { __typename login } pullRequest(number: $pr) { "
    f"{_PR_FIELDS} title body author {{ __typename login }} "
    + " ".join(_connection(key, after=False) for key in _CONNECTIONS)
    + " } } }"
)


def _page_query(key: str) -> str:
    return (
        "query($owner: String!, $repo: String!, $pr: Int!, $after: String!) { "
        "repository(owner: $owner, name: $repo) { pullRequest(number: $pr) { "
        f"{_PR_FIELDS} {_connection(key, after=True)} }} }} }}"
    )


def _final_query() -> str:
    """Identity plus the filtered lifecycle count and newest event, re-read after pagination."""
    args, nodes = _CONNECTIONS["timelineItems"]
    return (
        "query($owner: String!, $repo: String!, $pr: Int!) { repository(owner: $owner, "
        f"name: $repo) {{ pullRequest(number: $pr) {{ {_PR_FIELDS} "
        f"timelineItems(last: 1{args}) {{ filteredCount nodes {{ {nodes} }} }} }} }} }}"
    )


class EvidenceError(Exception):
    """Live evidence could not be collected consistently."""


JsonDict = dict[str, object]


def _obj(value: object) -> JsonDict:
    return cast(JsonDict, value) if isinstance(value, dict) else {}


def _nodes(connection: object, key: str, incomplete: list[str]) -> list[JsonDict]:
    """Connection nodes; anything missing, null or malformed marks evidence incomplete."""
    if not isinstance(connection, dict):
        incomplete.append(f"{key}_missing")
        return []
    nodes = connection.get("nodes")
    if not isinstance(nodes, list) or not isinstance(connection.get("pageInfo"), dict):
        incomplete.append(f"{key}_malformed")
        return []
    if any(not isinstance(node, dict) for node in nodes):
        incomplete.append(f"{key}_null_node")
    return [cast(JsonDict, node) for node in nodes if isinstance(node, dict)]


def _graphql(gh: GhRunner, repo: str, number: int, query: str, after: str | None) -> JsonDict:
    owner, _, name = repo.partition("/")
    args = ["api", "graphql", "-f", f"query={query}", "-F", f"owner={owner}"]
    args += ["-F", f"repo={name}", "-F", f"pr={number}"]
    if after is not None:
        args += ["-f", f"after={after}"]
    repository = _obj(_obj(_obj(gh(args)).get("data")).get("repository"))
    if not _obj(repository.get("pullRequest")):
        raise EvidenceError(f"PR #{number} not found in {repo}")
    return repository


def _identity(pull: JsonDict) -> tuple[object, ...]:
    return tuple(pull.get(key) for key in _PR_FIELDS.split())


def _comment(node: JsonDict) -> Comment:
    author = _obj(node.get("author"))
    login = str(author.get("login") or "")
    author_type = str(author.get("__typename") or "")
    identifier = node.get("databaseId")
    last_edited_raw = node.get("lastEditedAt")
    last_edited_at = (
        str(last_edited_raw) if isinstance(last_edited_raw, str) and last_edited_raw else None
    )
    return Comment(
        id=identifier if isinstance(identifier, int) else 0,
        author=f"{login}[bot]" if author_type == "Bot" else login,
        author_type=author_type,
        created_at=str(node.get("createdAt") or node.get("submittedAt") or ""),
        edited=last_edited_raw is not None,
        last_edited_at=last_edited_at,
        body=str(node.get("body") or ""),
    )


def collect(gh: GhRunner, repo: str, number: int) -> Snapshot:
    """Read all evidence, fail closed on head/base/lifecycle movement mid-read."""
    repository = _graphql(gh, repo, number, _FIRST_QUERY, None)
    pull = _obj(repository.get("pullRequest"))
    identity = _identity(pull)
    incomplete: list[str] = []
    nodes: dict[str, list[JsonDict]] = {}
    paginated = False
    if pull.get("state") not in {"OPEN", "CLOSED", "MERGED"} or not isinstance(
        pull.get("isDraft"), bool
    ):
        incomplete.append("pull_request_state_malformed")
    for key in _CONNECTIONS:
        connection = pull.get(key)
        collected = _nodes(connection, key, incomplete)
        page = _obj(_obj(connection).get("pageInfo"))
        while page.get("hasNextPage"):
            cursor = page.get("endCursor")
            if not isinstance(cursor, str) or not cursor:
                incomplete.append(f"{key}_cursor_missing")
                break
            paginated = True
            later = _obj(_graphql(gh, repo, number, _page_query(key), cursor).get("pullRequest"))
            if _identity(later) != identity:
                raise EvidenceError(f"PR #{number} changed while reading {key}")
            more = later.get(key)
            collected += _nodes(more, key, incomplete)
            page = _obj(_obj(more).get("pageInfo"))
        nodes[key] = collected
    if paginated and not incomplete:
        # Incomplete evidence already blocks with its own reason. Identity
        # alone cannot see a draft/ready flip or a force-push away and back
        # while later pages were read; the filtered lifecycle count and newest
        # event can (GitHub's `totalCount` ignores `itemTypes`).
        final = _obj(_graphql(gh, repo, number, _final_query(), None).get("pullRequest"))
        timeline = _obj(final.get("timelineItems"))
        filtered_count = timeline.get("filteredCount")
        listed = timeline.get("nodes")
        latest = [_obj(n) for n in listed][-1:] if isinstance(listed, list) else []
        seen = nodes["timelineItems"][-1:]
        if (
            _identity(final) != identity
            or isinstance(filtered_count, bool)
            or not isinstance(filtered_count, int)
            or filtered_count != len(nodes["timelineItems"])
            or [(n.get("__typename"), n.get("createdAt")) for n in latest]
            != [(n.get("__typename"), n.get("createdAt")) for n in seen]
        ):
            raise EvidenceError(f"PR #{number} lifecycle changed while reading evidence")
    owner = _obj(repository.get("owner"))
    pr_author_obj = _obj(pull.get("author"))
    pr_author_login = str(pr_author_obj.get("login") or "")
    pr_author_type = str(pr_author_obj.get("__typename") or "")
    pr_author = f"{pr_author_login}[bot]" if pr_author_type == "Bot" else pr_author_login
    reviews = [
        Review(
            **_comment(node),
            state=str(node.get("state") or ""),
            commit_sha=str(_obj(node.get("commit")).get("oid") or ""),
        )
        for node in nodes["reviews"]
    ]
    return Snapshot(
        repository=repo,
        owner=str(owner.get("login") or ""),
        owner_type=str(owner.get("__typename") or ""),
        number=number,
        state=str(pull.get("state") or ""),
        draft=pull.get("isDraft") is True,
        head_sha=str(pull.get("headRefOid") or ""),
        base_ref=str(pull.get("baseRefName") or ""),
        base_sha=str(pull.get("baseRefOid") or ""),
        pr_author=pr_author,
        changed_files=[str(n.get("path") or "") for n in nodes["files"]],
        has_renamed_files=any(
            str(n.get("changeType") or "").upper() == "RENAMED" for n in nodes["files"]
        ),
        comments=[_comment(node) for node in nodes["comments"]],
        reviews=reviews,
        unresolved_threads=sum(
            1 for n in nodes["reviewThreads"] if n.get("isResolved") is not True
        ),
        title=str(pull.get("title") or ""),
        body=str(pull.get("body") or ""),
        commits=[
            CommitInfo(
                sha=str(_obj(n.get("commit")).get("oid") or ""),
                message=str(_obj(n.get("commit")).get("message") or ""),
                author_email=str(_obj(_obj(n.get("commit")).get("author")).get("email") or ""),
                committer_email=str(
                    _obj(_obj(n.get("commit")).get("committer")).get("email") or ""
                ),
            )
            for n in nodes["commits"]
        ],
        lifecycle_events=[
            LifecycleEvent(type=str(n.get("__typename")), created_at=str(n.get("createdAt") or ""))
            for n in nodes["timelineItems"]
        ],
        complete=not incomplete,
        incomplete_reasons=incomplete,
    )


def summarize(verdict: Verdict) -> Iterable[str]:
    """Markdown lines for a job summary."""
    state = "qualified" if verdict.qualified else "blocked"
    yield f"## Review qualification: **{state}**"
    yield ""
    yield f"Head `{verdict.head_sha}`; lifecycle epoch `{verdict.epoch or 'none'}`."
    if verdict.exemption:
        yield f"Exemption: `{verdict.exemption}`."
    yield ""
    yield "| Review | State | Commit | Completed | Receipt |"
    yield "| --- | --- | --- | --- | --- |"
    for kind, result in verdict.kinds.items():
        yield (
            f"| {kind} | {result.state} | `{(result.commit_sha or '-')[:12]}` | "
            f"{result.completed_at or '-'} | {result.receipt_id or '-'} |"
        )
    if verdict.reasons:
        yield ""
        yield "Blocking reasons: " + ", ".join(f"`{reason}`" for reason in verdict.reasons)
