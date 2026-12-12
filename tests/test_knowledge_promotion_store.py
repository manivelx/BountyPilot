import pytest

from app.knowledge_promotion import KnowledgePromotionService, PromotionConflict, PromotionError
from app.store import Store


def create_ready_candidate(store, key="web/authentication", program_id="private-program-1"):
    service = KnowledgePromotionService(store, clock=lambda: 100.0)
    candidate = service.submit_candidate(
        knowledge_key=key,
        title="Generic authentication review",
        content="Compare anonymous and authenticated behavior with synthetic accounts.",
        source_program_id=program_id,
        source_record_ids=["finding-private-17", "attempt-private-8"],
        source_targets=["portal.private.example"],
        limitations="This method alone does not establish exploitability.",
    )
    service.review_candidate(candidate.candidate_id, reviewer_id="operator-1", approved=True)
    service.record_regression_result(
        candidate.candidate_id,
        run_id="synthetic-suite-run-1",
        suite_id="synthetic-suite-v1",
        passed=True,
        is_synthetic=True,
        completed_at=200.0,
    )
    return service, candidate


def test_store_persists_restricted_lineage_and_public_catalog_omits_it(tmp_path):
    store = Store(str(tmp_path / "promotion.sqlite"))
    service, candidate = create_ready_candidate(store)

    restricted = store.get_candidate(candidate.candidate_id)
    assert restricted.lineage.source_program_id == "private-program-1"
    assert restricted.lineage.source_record_ids == ("finding-private-17", "attempt-private-8")
    assert restricted.review.reviewer_id == "operator-1"
    assert restricted.regression_results[0].is_synthetic

    published = service.publish_candidate(candidate.candidate_id)
    public_rows = store.active_knowledge_publications(candidate.knowledge_key)
    assert len(public_rows) == 1
    assert public_rows[0]["publication_id"] == published.publication_id
    assert not ({"candidate_id", "source_program_id", "source_record_ids", "source_targets", "reviewer_id"} & set(public_rows[0]))
    assert "private-program-1" not in repr(public_rows)
    assert "portal.private.example" not in repr(public_rows)

    columns = {r["name"] for r in store.db.execute("PRAGMA table_info(knowledge_publications)").fetchall()}
    assert not ({"candidate_id", "source_program_id", "source_record_ids", "source_targets", "reviewer_id"} & columns)
    store.db.close()


def test_store_atomic_versions_supersede_and_revoke(tmp_path):
    store = Store(str(tmp_path / "versions.sqlite"))
    service1, first = create_ready_candidate(store)
    v1 = service1.publish_candidate(first.candidate_id)

    service2, second = create_ready_candidate(store)
    v2 = service2.publish_candidate(second.candidate_id)
    assert v2.version == 2
    assert v2.supersedes_id == v1.publication_id
    assert store.get_publication(v1.publication_id).status == "superseded"
    assert store.latest_publication(first.knowledge_key).publication_id == v2.publication_id

    revoked = service2.revoke_publication(v2.publication_id, revoked_by="operator-2", reason="New disconfirming review")
    assert revoked.status == "revoked"
    assert store.latest_publication(first.knowledge_key) is None
    assert store.active_knowledge_publications(first.knowledge_key) == []

    # Version numbers remain monotonic after revocation, while the revoked row
    # stays intact and no active document is falsely marked superseded.
    service3, third = create_ready_candidate(store)
    v3 = service3.publish_candidate(third.candidate_id)
    assert v3.version == 3
    assert v3.supersedes_id is None
    assert store.get_publication(v2.publication_id).status == "revoked"
    store.db.close()


def test_store_publish_cas_rejects_a_stale_active_head(tmp_path):
    store = Store(str(tmp_path / "cas.sqlite"))
    service, candidate = create_ready_candidate(store)
    published = service.publish_candidate(candidate.candidate_id)
    assert store.latest_publication(candidate.knowledge_key).publication_id == published.publication_id

    _, stale_candidate = create_ready_candidate(store)
    from app.knowledge_promotion import PublicationDraft

    with pytest.raises(PromotionConflict, match="ACTIVE_PUBLICATION_CHANGED"):
        store.publish_version(
            PublicationDraft(
                publication_id="knowledge-stale-cas",
                knowledge_key=stale_candidate.knowledge_key,
                version=1,
                title=stale_candidate.title,
                content=stale_candidate.content,
                limitations=stale_candidate.limitations,
                content_sha256=stale_candidate.content_sha256,
                created_at=300.0,
            ),
            candidate_id=stale_candidate.candidate_id,
            expected_previous_id=None,
        )
    assert store.get_candidate(stale_candidate.candidate_id).publication_ids == ()
    store.db.close()
