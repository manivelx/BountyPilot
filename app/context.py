"""Deterministic, program-scoped inference context construction and provenance."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid


_SECRET_KEYS = re.compile(r"(?:^|[_-])(?:password|passwd|secret|api[_-]?key|access[_-]?token|refresh[_-]?token|credential|cookie|private[_-]?key|client[_-]?secret)(?:$|[_-])", re.I)
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)(\b(?:password|passwd|secret|api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|authorization|cookie)\b\s*[:=]\s*)([^\s,;]+)"
)
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}")
_URL_CREDENTIALS = re.compile(r"(https?://)[^/@\s:]+:[^/@\s]+@", re.I)
_PEM = re.compile(r"-----BEGIN [^-]+-----.*?-----END [^-]+-----", re.S)


def _digest(value) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8", errors="replace")).hexdigest()


def redact_text(value: str) -> tuple[str, int]:
    """Mask common credential forms before a model request or durable trace."""
    text = str(value or "")
    count = 0

    def mask_assignment(match):
        nonlocal count
        count += 1
        return match.group(1) + "[REDACTED]"

    text, n = _BEARER.subn("Bearer [REDACTED]", text); count += n
    text = _SECRET_ASSIGNMENT.sub(mask_assignment, text)
    text, n = _URL_CREDENTIALS.subn(r"\1[REDACTED]@", text); count += n
    text, n = _PEM.subn("[REDACTED PRIVATE KEY]", text); count += n
    return text, count


def redact_value(value, key=""):
    if _SECRET_KEYS.search(str(key or "")):
        return "[REDACTED]", 1
    if isinstance(value, dict):
        result = {}; count = 0
        for child_key, child_value in value.items():
            result[child_key], n = redact_value(child_value, child_key); count += n
        return result, count
    if isinstance(value, list):
        result = []; count = 0
        for child in value:
            cleaned, n = redact_value(child); result.append(cleaned); count += n
        return result, count
    if isinstance(value, str):
        return redact_text(value)
    return value, 0


class ContextBuilder:
    """Build exact, redacted payloads from BountyPilot state and persist manifests.

    The builder receives only a mission ID and prepared messages. Program identity is
    read from the authoritative mission row; a caller cannot supply it as authority.
    These persisted bundles are diagnostics/replay projections, never domain state.
    """

    def __init__(self, store, max_chars=None):
        self.store = store
        self.max_chars = max(1024, int(max_chars or os.getenv("CONTEXT_MAX_CHARS", "80000")))

    @staticmethod
    def _message_chars(messages):
        return sum(len(str(item.get("content", ""))) for item in messages if isinstance(item, dict))

    def _fit_master(self, messages):
        messages = [dict(m) for m in messages]
        excluded = []
        if self._message_chars(messages) <= self.max_chars or not messages:
            return messages, excluded
        try:
            user = json.loads(str(messages[-1].get("content", "")))
        except Exception:
            return messages, excluded
        ctx = user.get("context") if isinstance(user, dict) else None
        if not isinstance(ctx, dict):
            return messages, excluded
        # These fields are retrieval conveniences. Required authorization, current
        # state, package contracts, evidence references and the initial briefing stay.
        optional = [
            (ctx.get("retrieved_memory"), "graph"),
            (ctx.get("retrieved_memory"), "operator"),
            (ctx.get("retrieved_memory"), "runs"),
            (ctx.get("retrieved_memory"), "authorization"),
            (ctx.get("retrieved_memory"), "findings"),
            (ctx.get("retrieved_memory"), "graph"),
            (ctx, "worker_advisories"),
            (ctx, "capabilities"),
            (ctx, "tool_knowledge"),
            (ctx.get("program"), "previous_runs"),
            (ctx.get("memory_context"), "memories"),
        ]
        seen = set()
        for parent, key in optional:
            if not isinstance(parent, dict) or key not in parent:
                continue
            identity=(id(parent),key)
            if identity in seen: continue
            seen.add(identity); parent.pop(key, None); excluded.append(key)
            messages[-1]["content"] = json.dumps(user, ensure_ascii=False, separators=(",", ":"), default=str)
            if self._message_chars(messages) <= self.max_chars:
                break
        return messages, excluded

    def build(self, mission_id, role, messages, *, source_refs=None, package_id="", policy_version="target-only-v1"):
        mission = self.store.get_mission(mission_id)
        if not mission:
            raise ValueError("MISSION_NOT_FOUND")
        role = str(role or "").lower()
        if role not in {"master", "worker"}:
            raise ValueError("INVALID_CONTEXT_ROLE")
        messages, excluded = self._fit_master(messages) if role == "master" else (messages, [])
        redacted_messages, redactions = redact_value(messages)
        if not isinstance(redacted_messages, list):
            raise ValueError("INVALID_CONTEXT_MESSAGES")
        chars = self._message_chars(redacted_messages)
        if chars > self.max_chars:
            raise ValueError("CONTEXT_BUDGET_EXCEEDED")

        program_id = mission["program_id"]
        program = self.store.get_program(program_id) if program_id else None
        revisions = self.store.scope_revisions(program_id) if program_id else []
        mission_config=json.loads(mission['config'] or '{}')
        pinned_revision_id = str(mission_config.get('scope_revision_id') or '')
        active_revision = next((r for r in revisions if str(r['id']) == pinned_revision_id), None)
        if active_revision is None and revisions:
            active_revision = revisions[-1]
        scope_revision_id = str(active_revision["id"] if active_revision else "")
        scope_terms = {
            "network_scope": active_revision["network_scope"] if active_revision else "",
            "code_scope": active_revision["code_scope"] if active_revision else "",
            "exclusions": active_revision["exclusions"] if active_revision else "",
            "rules": active_revision["rules"] if active_revision and "rules" in active_revision.keys() else "",
            "rate_limit": active_revision["rate_limit"] if active_revision and "rate_limit" in active_revision.keys() else "",
            "forbidden_actions": active_revision["forbidden_actions"] if active_revision and "forbidden_actions" in active_revision.keys() else "",
            "briefing": active_revision["briefing"] if active_revision and "briefing" in active_revision.keys() else "",
        }
        if not active_revision:
            scope_terms = {key: str(mission_config.get(key, "") or "") for key in scope_terms}
        watermark = self.store.db.execute("SELECT COALESCE(MAX(id),0) FROM events WHERE mission=?", (mission_id,)).fetchone()[0]
        source_refs = list(source_refs or [])[:500]
        manifest = {
            "context_id": "ctx-" + uuid.uuid4().hex[:16],
            "program_id": program_id,
            "program_revision": int(active_revision["version"] or 0) if active_revision else None,
            "mission_id": mission_id,
            "role": role,
            "package_id": str(package_id or ""),
            "scope_revision_id": scope_revision_id,
            "authorization_revision": _digest(scope_terms),
            "scope_sha256": _digest(scope_terms),
            "stop_epoch": int(self.store.getkv(mission_id, "stop_epoch", 0) or 0),
            "source_watermark": int(watermark or 0),
            "source_refs": source_refs,
            "excluded_fields": excluded,
            "exclusion_reason": "token_budget" if excluded else "",
            "source_count": len(source_refs),
            "policy_version": policy_version,
            "builder_version": "context-builder-v1",
            "redaction_version": "credential-patterns-v1",
            "tokenizer_version": "char-estimate-4-v1",
            "created_at": time.time(),
            "input_chars": chars,
            "estimated_tokens": max(1, (chars + 3) // 4),
            "max_chars": self.max_chars,
            "redaction_count": int(redactions),
            "payload_sha256": _digest(redacted_messages),
            "status": "prepared",
        }
        manifest = self.store.save_context_bundle(mission_id, role, manifest, redacted_messages)
        return {"manifest": manifest, "messages": redacted_messages}
