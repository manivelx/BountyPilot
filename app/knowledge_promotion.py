"""Reviewed promotion of program experience into generic global knowledge.

This module deliberately owns no database and performs no model or network
calls.  Its store protocol separates restricted candidate/review records from
the public knowledge catalog.  A production store must enforce that separation
and make publication/supersession atomic.

Candidate text is untrusted.  The service stores only a sanitized candidate
draft, keeps source lineage on the restricted candidate record, and publishes
only after an authenticated human review and a passing synthetic regression
run.  Callers must supply the complete source target inventory from
authoritative BountyPilot records; the sanitizer also removes URLs and IP
addresses as a defense-in-depth measure.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import time
import uuid
from dataclasses import dataclass, replace
from typing import Optional, Protocol, Sequence
from urllib.parse import urlsplit


class PromotionError(ValueError):
    """A candidate is not eligible for the requested promotion transition."""


class PromotionConflict(RuntimeError):
    """The current published version changed during a promotion operation."""


@dataclass(frozen=True)
class RestrictedLineage:
    """Restricted source references; never copied into a public document."""

    source_program_id: str
    source_record_ids: tuple[str, ...]
    source_targets: tuple[str, ...]


@dataclass(frozen=True)
class HumanReview:
    reviewer_id: str
    approved: bool
    reviewed_at: float
    note: str = ""
    actor_type: str = "human"


@dataclass(frozen=True)
class RegressionResult:
    run_id: str
    suite_id: str
    passed: bool
    is_synthetic: bool
    completed_at: float


@dataclass(frozen=True)
class PromotionCandidate:
    """Sanitized draft and private lineage kept in candidate storage only."""

    candidate_id: str
    knowledge_key: str
    title: str
    content: str
    limitations: str
    content_sha256: str
    created_at: float
    lineage: RestrictedLineage
    review: Optional[HumanReview] = None
    regression_results: tuple[RegressionResult, ...] = ()
    publication_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class PublicationDraft:
    """Public fields only.  This type intentionally has no lineage fields."""

    publication_id: str
    knowledge_key: str
    version: int
    title: str
    content: str
    limitations: str
    content_sha256: str
    created_at: float
    supersedes_id: Optional[str] = None
    status: str = "active"


@dataclass(frozen=True)
class PublishedKnowledge(PublicationDraft):
    revoked_by: Optional[str] = None
    revocation_reason: Optional[str] = None
    revoked_at: Optional[float] = None


class KnowledgePromotionStore(Protocol):
    """Storage contract expected by :class:`KnowledgePromotionService`.

    ``save_candidate``, ``get_candidate``, ``record_review`` and
    ``record_regression_result`` operate on restricted candidate storage.
    Implementations must authorize reads/writes to those records separately
    from the public catalog.

    ``publish_version`` must atomically compare ``expected_previous_id``,
    create the new public version, mark the prior active version superseded,
    and record the candidate's publication ID in its restricted metadata.  It
    must not add ``candidate_id`` or candidate lineage to the public document.
    ``revoke_publication`` must atomically remove a revoked version from active
    retrieval while retaining its audit record.
    """

    def save_candidate(self, candidate: PromotionCandidate) -> None: ...

    def get_candidate(self, candidate_id: str) -> Optional[PromotionCandidate]: ...

    def record_review(self, candidate_id: str, review: HumanReview) -> None: ...

    def record_regression_result(
        self, candidate_id: str, result: RegressionResult
    ) -> None: ...

    def latest_publication(self, knowledge_key: str) -> Optional[PublishedKnowledge]: ...

    def get_publication(self, publication_id: str) -> Optional[PublishedKnowledge]: ...

    def publish_version(
        self,
        publication: PublicationDraft,
        *,
        candidate_id: str,
        expected_previous_id: Optional[str],
    ) -> PublishedKnowledge: ...

    def revoke_publication(
        self,
        publication_id: str,
        *,
        revoked_by: str,
        reason: str,
        revoked_at: float,
    ) -> PublishedKnowledge: ...


_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.I | re.S),
    re.compile(r"(?i)\b(?:gh[pousr]_[A-Za-z0-9_]{16,}|github_pat_[A-Za-z0-9_]{16,}|xox[baprs]-[A-Za-z0-9-]{12,}|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9_-]{20,})\b"),
    re.compile(r"\b[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(
        r"(?i)\b(api[_-]?key|access[_-]?token|access[_-]?key|client[_-]?secret|"
        r"password|passwd|secret|authorization|refresh[_-]?token)\b"
        r"\s*[:=]\s*(?:\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s,;]+)"
    ),
)
_URL_RE = re.compile(r"(?i)\b(?:https?|ftp)://[^\s<>\"'`]+")
_IPV4_RE = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]{0,127}$")


def _source_target_hosts(target: str) -> set[str]:
    raw = str(target or "").strip()
    if not raw:
        return set()
    candidate = raw if "://" in raw else "//" + raw.lstrip("/")
    try:
        host = urlsplit(candidate).hostname
    except ValueError:
        host = None
    hosts = {str(host).rstrip(".").lower()} if host else set()
    # A scope entry may be a bare IP or a hostname with no scheme.
    stripped = raw.removeprefix("*.").split("/", 1)[0].split(":", 1)[0]
    if stripped:
        hosts.add(stripped.rstrip(".").lower())
    return {h for h in hosts if h}


def _replace_literal(text: str, value: str, marker: str) -> str:
    value = str(value or "").strip()
    if not value:
        return text
    # IDs are matched as whole tokens so a short identifier does not erase a
    # substring of unrelated prose.
    escaped = re.escape(value)
    pattern = re.compile(r"(?<![A-Za-z0-9_])" + escaped + r"(?![A-Za-z0-9_])", re.I)
    return pattern.sub(marker, text)


def sanitize_publishable_text(text: str, lineage: RestrictedLineage) -> str:
    """Redact obvious secrets and source-specific identifiers from plain text.

    This is deterministic defense in depth, not a semantic anonymizer.  A
    reviewer must still inspect the sanitized candidate for indirect disclosure
    or identifying narrative before approving it.
    """

    result = str(text or "")
    for pattern in _SECRET_PATTERNS:
        result = pattern.sub("[REDACTED_SECRET]", result)
    result = _URL_RE.sub("[REDACTED_TARGET]", result)

    for value in (lineage.source_program_id, *lineage.source_record_ids):
        result = _replace_literal(result, value, "[REDACTED_SOURCE]")

    target_hosts: set[str] = set()
    for target in lineage.source_targets:
        result = _replace_literal(result, target, "[REDACTED_TARGET]")
        target_hosts.update(_source_target_hosts(target))

    # A root target also covers its subdomains; an exact host target covers
    # descendants without matching a similarly suffixed, unrelated hostname.
    for host in sorted(target_hosts, key=len, reverse=True):
        try:
            ipaddress.ip_address(host)
        except ValueError:
            host_re = re.compile(
                r"(?<![A-Za-z0-9.-])(?:[A-Za-z0-9-]+\.)*"
                + re.escape(host)
                + r"(?![A-Za-z0-9.-])",
                re.I,
            )
            result = host_re.sub("[REDACTED_TARGET]", result)
        else:
            result = _replace_literal(result, host, "[REDACTED_TARGET]")

    # URLs are always redacted above.  Remove any remaining IP literal even if
    # the caller's source-target inventory was incomplete.
    def redact_ip(match: re.Match[str]) -> str:
        value = match.group(0)
        try:
            ipaddress.ip_address(value)
        except ValueError:
            return value
        return "[REDACTED_TARGET]"

    result = _IPV4_RE.sub(redact_ip, result)
    return result.strip()


class KnowledgePromotionService:
    """Create restricted candidates and publish reviewed generic knowledge."""

    def __init__(self, store: KnowledgePromotionStore, *, clock=time.time):
        self.store = store
        self._clock = clock

    def submit_candidate(
        self,
        *,
        knowledge_key: str,
        title: str,
        content: str,
        source_program_id: str,
        source_record_ids: Sequence[str],
        source_targets: Sequence[str] = (),
        limitations: str = "",
    ) -> PromotionCandidate:
        """Save an untrusted, sanitized candidate; never auto-publish it."""

        key = str(knowledge_key or "").strip().lower()
        if not _KEY_RE.fullmatch(key) or ".." in key:
            raise PromotionError("knowledge_key must be a generic lowercase catalog key")
        program_id = str(source_program_id or "").strip()
        record_ids = tuple(dict.fromkeys(str(x).strip() for x in source_record_ids if str(x).strip()))
        targets = tuple(dict.fromkeys(str(x).strip() for x in source_targets if str(x).strip()))
        if not program_id:
            raise PromotionError("source_program_id is required for restricted lineage")
        if not record_ids:
            raise PromotionError("at least one source record is required")

        lineage = RestrictedLineage(program_id, record_ids, targets)
        clean_title = sanitize_publishable_text(title, lineage)
        clean_content = sanitize_publishable_text(content, lineage)
        clean_limitations = sanitize_publishable_text(limitations, lineage)
        if not clean_title:
            raise PromotionError("a non-empty publishable title is required")
        if not clean_content:
            raise PromotionError("non-empty publishable content is required")

        # Do not permit source identifiers in the global lookup key.  Keys are
        # catalog taxonomy, not program-derived labels.
        for sensitive in (program_id, *record_ids, *targets):
            if sensitive and sensitive.casefold() in key.casefold():
                raise PromotionError("knowledge_key must not contain source identifiers or targets")

        candidate = PromotionCandidate(
            candidate_id="cand-" + uuid.uuid4().hex,
            knowledge_key=key,
            title=clean_title,
            content=clean_content,
            limitations=clean_limitations,
            content_sha256=hashlib.sha256(
                (clean_title + "\n" + clean_content + "\n" + clean_limitations).encode("utf-8")
            ).hexdigest(),
            created_at=float(self._clock()),
            lineage=lineage,
        )
        self.store.save_candidate(candidate)
        return candidate

    def review_candidate(
        self,
        candidate_id: str,
        *,
        reviewer_id: str,
        approved: bool,
        note: str = "",
    ) -> PromotionCandidate:
        """Record a human decision from an authenticated review workflow.

        The application adapter must derive/validate ``reviewer_id`` from the
        authenticated operator session; it must not accept a model-supplied ID.
        Review notes remain in restricted candidate storage and are never
        included in public text.
        """

        candidate = self._candidate(candidate_id)
        if candidate.review is not None:
            raise PromotionError("candidate has already received a human review; submit a new revision")
        reviewer = str(reviewer_id or "").strip()
        if not reviewer:
            raise PromotionError("an authenticated human reviewer is required")
        review = HumanReview(
            reviewer_id=reviewer,
            approved=bool(approved),
            reviewed_at=float(self._clock()),
            note=str(note or "").strip(),
            actor_type="human",
        )
        self.store.record_review(candidate_id, review)
        return self._candidate(candidate_id)

    def record_regression_result(
        self,
        candidate_id: str,
        *,
        run_id: str,
        suite_id: str,
        passed: bool,
        is_synthetic: bool,
        completed_at: Optional[float] = None,
    ) -> PromotionCandidate:
        """Persist a regression result supplied by the trusted test runner.

        Production storage must authenticate the runner and validate that the
        fixture set is synthetic.  A caller-controlled boolean alone is not an
        adequate production trust boundary.
        """

        candidate = self._candidate(candidate_id)
        if not candidate.review or not candidate.review.approved:
            raise PromotionError("human approval is required before regression validation")
        run = str(run_id or "").strip()
        suite = str(suite_id or "").strip()
        if not run or not suite:
            raise PromotionError("run_id and suite_id are required for regression provenance")
        result = RegressionResult(
            run_id=run,
            suite_id=suite,
            passed=bool(passed),
            is_synthetic=bool(is_synthetic),
            completed_at=float(self._clock() if completed_at is None else completed_at),
        )
        self.store.record_regression_result(candidate_id, result)
        return self._candidate(candidate_id)

    def publish_candidate(self, candidate_id: str) -> PublishedKnowledge:
        """Publish a new global version after both mandatory promotion gates."""

        candidate = self._candidate(candidate_id)
        review = candidate.review
        if not review or review.actor_type != "human" or not review.reviewer_id:
            raise PromotionError("explicit human review is required before publication")
        if not review.approved:
            raise PromotionError("a rejected candidate cannot be published")
        if candidate.publication_ids:
            raise PromotionError("candidate has already been published; submit a new revision")

        synthetic_runs = [r for r in candidate.regression_results if r.is_synthetic]
        if not synthetic_runs:
            raise PromotionError("a passing synthetic regression run is required before publication")
        # Candidate storage orders equal-time results by insertion order. Use
        # that same tie-break so a later failed run cannot be hidden by an
        # earlier passing result with the same timestamp.
        latest_synthetic = max(
            enumerate(synthetic_runs), key=lambda pair: (pair[1].completed_at, pair[0])
        )[1]
        if not latest_synthetic.passed:
            raise PromotionError("the latest synthetic regression run did not pass")

        previous = self.store.latest_publication(candidate.knowledge_key)
        previous_id = previous.publication_id if previous else None
        version = (previous.version + 1) if previous else 1
        publication = PublicationDraft(
            publication_id="knowledge-" + uuid.uuid4().hex,
            knowledge_key=candidate.knowledge_key,
            version=version,
            title=candidate.title,
            content=candidate.content,
            limitations=candidate.limitations,
            content_sha256=candidate.content_sha256,
            created_at=float(self._clock()),
            supersedes_id=previous_id,
        )
        return self.store.publish_version(
            publication,
            candidate_id=candidate_id,
            expected_previous_id=previous_id,
        )

    def revoke_publication(
        self,
        publication_id: str,
        *,
        revoked_by: str,
        reason: str,
    ) -> PublishedKnowledge:
        """Revoke an active public version by an authenticated human operator."""

        publication = self.store.get_publication(str(publication_id or ""))
        if publication is None:
            raise PromotionError("published knowledge record was not found")
        if publication.status != "active":
            raise PromotionError("only an active publication can be revoked")
        actor = str(revoked_by or "").strip()
        explanation = str(reason or "").strip()
        if not actor or not explanation:
            raise PromotionError("a human revoker and reason are required")
        return self.store.revoke_publication(
            publication.publication_id,
            revoked_by=actor,
            reason=explanation,
            revoked_at=float(self._clock()),
        )

    def _candidate(self, candidate_id: str) -> PromotionCandidate:
        candidate = self.store.get_candidate(str(candidate_id or ""))
        if candidate is None:
            raise PromotionError("promotion candidate was not found")
        return candidate
