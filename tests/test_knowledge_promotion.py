from dataclasses import replace

import pytest

from app.knowledge_promotion import (
    HumanReview,
    KnowledgePromotionService,
    PromotionConflict,
    PromotionError,
    PublishedKnowledge,
    sanitize_publishable_text,
)


class FakePromotionStore:
    """Small isolated implementation of the injected store contract."""

    def __init__(self):
        self.candidates = {}
        self.publications = {}

    def save_candidate(self, candidate):
        assert candidate.candidate_id not in self.candidates
        self.candidates[candidate.candidate_id] = candidate

    def get_candidate(self, candidate_id):
        return self.candidates.get(candidate_id)

    def record_review(self, candidate_id, review: HumanReview):
        candidate = self.candidates[candidate_id]
        if candidate.review is not None:
            raise PromotionError("review already recorded")
        self.candidates[candidate_id] = replace(candidate, review=review)

    def record_regression_result(self, candidate_id, result):
        candidate = self.candidates[candidate_id]
        self.candidates[candidate_id] = replace(
            candidate,
            regression_results=candidate.regression_results + (result,),
        )

    def latest_publication(self, knowledge_key):
        active = [
            row
            for row in self.publications.values()
            if row.knowledge_key == knowledge_key and row.status == "active"
        ]
        return max(active, key=lambda row: row.version) if active else None

    def get_publication(self, publication_id):
        return self.publications.get(publication_id)

    def publish_version(self, publication, *, candidate_id, expected_previous_id):
        current = self.latest_publication(publication.knowledge_key)
        current_id = current.publication_id if current else None
        if current_id != expected_previous_id:
            raise PromotionConflict("active publication changed")
        candidate = self.candidates[candidate_id]
        if candidate.publication_ids:
            raise PromotionError("candidate already used")
        if current:
            self.publications[current.publication_id] = replace(current, status="superseded")
        saved = PublishedKnowledge(**publication.__dict__)
        self.publications[saved.publication_id] = saved
        self.candidates[candidate_id] = replace(
            candidate, publication_ids=candidate.publication_ids + (saved.publication_id,)
        )
        return saved

    def revoke_publication(self, publication_id, *, revoked_by, reason, revoked_at):
        publication = self.publications[publication_id]
        if publication.status != "active":
            raise PromotionError("publication is not active")
        revoked = replace(
            publication,
            status="revoked",
            revoked_by=revoked_by,
            revocation_reason=reason,
            revoked_at=revoked_at,
        )
        self.publications[publication_id] = revoked
        return revoked


def make_candidate(store=None, *, content=None, knowledge_key="web/authentication"):
    store = store or FakePromotionStore()
    service = KnowledgePromotionService(store, clock=lambda: 100.0)
    candidate = service.submit_candidate(
        knowledge_key=knowledge_key,
        title="Authentication review procedure for portal.acme.test",
        content=content
        or (
            "Use the authorized host to compare anonymous and authenticated behavior. "
            "Program prog-private-17 reported api_key=sk-012345678901234567890123 "
            "at https://portal.acme.test/private. Source finding-private-99."
        ),
        source_program_id="prog-private-17",
        source_record_ids=["finding-private-99", "attempt-private-4"],
        source_targets=["acme.test", "198.51.100.42"],
        limitations="Applies to findings from prog-private-17 on portal.acme.test.",
    )
    return service, store, candidate


def approve_and_pass(service, candidate_id):
    service.review_candidate(candidate_id, reviewer_id="operator-7", approved=True)
    service.record_regression_result(
        candidate_id,
        run_id="synthetic-run-1",
        suite_id="knowledge-regression-v1",
        passed=True,
        is_synthetic=True,
        completed_at=200.0,
    )


def test_candidate_is_untrusted_sanitized_and_not_auto_published():
    service, store, candidate = make_candidate()

    assert store.get_candidate(candidate.candidate_id) == candidate
    assert candidate.lineage.source_program_id == "prog-private-17"
    assert candidate.lineage.source_record_ids == ("finding-private-99", "attempt-private-4")
    assert candidate.lineage.source_targets == ("acme.test", "198.51.100.42")
    assert "sk-012345678901234567890123" not in candidate.content
    assert "prog-private-17" not in candidate.title + candidate.content + candidate.limitations
    assert "finding-private-99" not in candidate.content
    assert "portal.acme.test" not in candidate.title + candidate.content + candidate.limitations
    assert "198.51.100.42" not in candidate.title + candidate.content + candidate.limitations
    assert "[REDACTED_SECRET]" in candidate.content
    assert "[REDACTED_SOURCE]" in candidate.content
    assert "[REDACTED_TARGET]" in candidate.title + candidate.content
    assert store.publications == {}

    with pytest.raises(PromotionError, match="human review"):
        service.publish_candidate(candidate.candidate_id)


def test_publication_requires_human_approval_and_synthetic_success():
    service, store, candidate = make_candidate()

    with pytest.raises(PromotionError, match="human reviewer"):
        service.review_candidate(candidate.candidate_id, reviewer_id="", approved=True)
    with pytest.raises(PromotionError, match="human approval"):
        service.record_regression_result(
            candidate.candidate_id,
            run_id="run-1",
            suite_id="suite-1",
            passed=True,
            is_synthetic=True,
        )

    service.review_candidate(candidate.candidate_id, reviewer_id="operator-7", approved=True)
    service.record_regression_result(
        candidate.candidate_id,
        run_id="real-target-run",
        suite_id="manual-check",
        passed=True,
        is_synthetic=False,
    )
    with pytest.raises(PromotionError, match="synthetic regression"):
        service.publish_candidate(candidate.candidate_id)

    service.record_regression_result(
        candidate.candidate_id,
        run_id="synthetic-run-1",
        suite_id="fixture-suite",
        passed=True,
        is_synthetic=True,
    )
    published = service.publish_candidate(candidate.candidate_id)
    assert published.version == 1
    assert published.status == "active"
    assert published.title == candidate.title
    assert published.content == candidate.content
    assert not hasattr(published, "lineage")
    assert not hasattr(published, "candidate_id")
    assert "prog-private-17" not in repr(published)
    assert "portal.acme.test" not in repr(published)


def test_rejected_candidate_cannot_be_published():
    service, store, candidate = make_candidate()
    service.review_candidate(candidate.candidate_id, reviewer_id="operator-8", approved=False)
    with pytest.raises(PromotionError, match="approval is required"):
        service.record_regression_result(
            candidate.candidate_id,
            run_id="run-1",
            suite_id="suite-1",
            passed=True,
            is_synthetic=True,
        )
    with pytest.raises(PromotionError, match="rejected"):
        service.publish_candidate(candidate.candidate_id)
    assert store.publications == {}


def test_latest_synthetic_failure_invalidates_an_earlier_pass():
    service, store, candidate = make_candidate()
    approve_and_pass(service, candidate.candidate_id)
    service.record_regression_result(
        candidate.candidate_id,
        run_id="synthetic-run-2",
        suite_id="knowledge-regression-v1",
        passed=False,
        is_synthetic=True,
        completed_at=200.0,
    )
    with pytest.raises(PromotionError, match="latest synthetic regression run"):
        service.publish_candidate(candidate.candidate_id)


def test_new_publication_supersedes_previous_version_and_revoke_removes_active():
    service, store, first = make_candidate()
    approve_and_pass(service, first.candidate_id)
    v1 = service.publish_candidate(first.candidate_id)
    assert v1.version == 1

    second = service.submit_candidate(
        knowledge_key=first.knowledge_key,
        title="Generic authentication review",
        content="Compare access behavior using synthetic accounts and preserve evidence references.",
        source_program_id="prog-private-22",
        source_record_ids=["finding-private-100"],
        source_targets=["app.example.org"],
        limitations="Does not establish exploitability by itself.",
    )
    approve_and_pass(service, second.candidate_id)
    v2 = service.publish_candidate(second.candidate_id)

    assert v2.version == 2
    assert v2.supersedes_id == v1.publication_id
    assert store.get_publication(v1.publication_id).status == "superseded"
    assert store.latest_publication(first.knowledge_key).publication_id == v2.publication_id

    revoked = service.revoke_publication(v2.publication_id, revoked_by="operator-9", reason="Regression discovered")
    assert revoked.status == "revoked"
    assert revoked.revoked_by == "operator-9"
    assert revoked.revocation_reason == "Regression discovered"
    assert store.latest_publication(first.knowledge_key) is None
    with pytest.raises(PromotionError, match="active publication"):
        service.revoke_publication(v2.publication_id, revoked_by="operator-9", reason="Again")


def test_sanitizer_redacts_urls_subdomains_and_ip_literals():
    from app.knowledge_promotion import RestrictedLineage

    lineage = RestrictedLineage(
        source_program_id="program-z",
        source_record_ids=("ev-z",),
        source_targets=("example.net", "203.0.113.9"),
    )
    cleaned = sanitize_publishable_text(
        "https://api.example.net/v1 uses 203.0.113.9; unrelated 192.0.2.7 was also observed.",
        lineage,
    )
    assert "api.example.net" not in cleaned
    assert "example.net" not in cleaned
    assert "203.0.113.9" not in cleaned
    assert "192.0.2.7" not in cleaned


def test_knowledge_key_cannot_contain_source_lineage():
    store = FakePromotionStore()
    service = KnowledgePromotionService(store, clock=lambda: 100.0)
    # A source-bearing key is rejected before any candidate is stored.
    with pytest.raises(PromotionError, match="must not contain source identifiers"):
        service.submit_candidate(
            knowledge_key="prog-private-17/auth",
            title="Generic title",
            content="Generic guidance.",
            source_program_id="prog-private-17",
            source_record_ids=["finding-1"],
        )
    assert store.candidates == {}
