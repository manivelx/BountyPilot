import json

import pytest

from app.context import ContextBuilder
from app.domain import Observation
from app.store import Store


def _store(tmp_path):
    store = Store(str(tmp_path / "isolated.sqlite"))
    for pid in ("program-a", "program-b"):
        store.create_program(id=pid, name=pid, config={})
        store.mission(id=f"mission-{pid[-1]}", name="mission", goal="goal", config={}, state="BOOT", program_id=pid)
    return store


def test_context_manifest_rejects_cross_program_references(tmp_path):
    store = _store(tmp_path)
    builder = ContextBuilder(store)
    with pytest.raises(ValueError, match="CONTEXT_SOURCE_SCOPE_MISMATCH"):
        builder.build("mission-a", "master", [{"role": "user", "content": "safe"}],
                      source_refs=[{"type": "program", "id": "program-b"}])


def test_context_manifest_rejects_cross_program_memory_projection(tmp_path):
    store = _store(tmp_path)
    from app.memory import MemoryManager
    memory = MemoryManager(store)
    other = memory.upsert("mission-b", "run", "private", "program-b-only")
    builder = ContextBuilder(store)
    with pytest.raises(ValueError, match="CONTEXT_SOURCE_SCOPE_MISMATCH"):
        builder.build("mission-a", "worker", [{"role": "user", "content": "safe"}],
                      source_refs=[{"type": "memory_projection", "id": other["memory_id"]}], package_id="wp-1")


def test_observations_preserve_temporal_conflicts_and_lineage(tmp_path):
    store = _store(tmp_path)
    first = Observation("program-a", "mission-a", "service returned 200", source_ids=["ev-a"], contradiction_key="service-status")
    second = Observation("program-a", "mission-a", "service returned 404", source_ids=["ev-b"], contradiction_key="service-status")
    store.save_observation(first)
    store.save_observation(second)
    rows = {row["id"]: row for row in store.observations("mission-a")}
    assert rows[first.id]["temporal_state"] == "contradicted"
    assert rows[second.id]["temporal_state"] == "contradicted"
    assert rows[second.id]["observed_at"] is not None
    assert rows[second.id]["recorded_at"] is not None
    assert json.loads(rows[second.id]["source_ids"]) == ["ev-b"]


def test_observation_cannot_claim_another_program(tmp_path):
    store = _store(tmp_path)
    forged = Observation("program-b", "mission-a", "cross-boundary", source_ids=["ev-b"])
    with pytest.raises(ValueError, match="OBSERVATION_PROGRAM_MISMATCH"):
        store.save_observation(forged)


def test_stop_is_durable_and_continue_is_explicit(tmp_path):
    store = _store(tmp_path)
    store.request_stop("mission-a")
    reopened = Store(str(tmp_path / "isolated.sqlite"))
    assert reopened.getkv("mission-a", "stop_requested") is True
    assert reopened.stop_history("mission-a")[-1]["action"] == "STOP"
    epoch = reopened.clear_stop_for_continue("mission-a")
    assert epoch == 2
    assert reopened.getkv("mission-a", "stop_requested") is False


def test_event_window_is_bounded_and_reports_limit(tmp_path):
    store = _store(tmp_path)
    for idx in range(8):
        store.event("mission-a", "test.event", {"index": idx})
    page = store.event_window("mission-a", limit=3)
    assert [row["id"] for row in page["events"]] == [6, 7, 8]
    assert page["truncated"] is True
    assert page["latest_seq"] == 8

