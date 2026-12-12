# Migration: 10.35.4 → 11.0.0

## Database

The v11 schema is additive. Store startup creates new tables if missing. Existing Programs, Missions, Tasks, Evidence, Findings, Events, KV memory records and authorization data remain intact.

## Authorization behavior

A target-authorization uncertainty is now an operator-review state instead of automatic silent re-planning. This is intentionally aligned with the requirement that BountyPilot should ask the operator before denying an action when the system cannot prove the authorization boundary.

The operator resolves the decision through `/api/missions/{mid}/authorization/resolve`.

## Providers

A direct Astra Responses provider is added alongside the existing local Qwen and Model Router routes. It is disabled by default until configured and explicitly enabled.

## Forge

Forge is removed from the BountyPilot distribution. It remains a separate future product.

## Rollback

Because the schema is additive, the previous application can read the original tables. Keep a database backup before moving to v11 if the installation contains valuable mission/evidence history. Do not delete v11 tables after they contain data; treat them as forward-only additive records.
