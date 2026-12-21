---
title: Future Work Scorecard
version: 0.1.0
status: active
updated: '2026-12-21'
source_registry: 00_Admin/backlog/future_work_registry.yaml
generated_by: 00_Admin/scripts/generate_future_work_scorecard.py
---

<!-- markdownlint-disable-next-line MD025 -->
# Future Work Scorecard

> Auto-generated. Do not edit manually; update the registry and regenerate.

<!-- markdownlint-disable MD013 -->
| ID | Title | Domain | Repo | Priority | Benefit | Effort | Readiness | Deferred Risk | Next Review |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| fw_20260216_01 | Protected-path authority evidence enforcement for workflow edits | governance | ai_ops | medium | high | m | deferred | medium | 2027-01-15 |
| fw_20260716_01 | Advanced run-family version resolution and migration automation | tooling | both | medium | medium | l | deferred | low | 2027-01-15 |
| fw_20261106_02 | Verify cited closeout receipt before active-artifact removal | validation | ai_ops | medium | high | m | deferred | medium | 2027-01-15 |
| fw_20261218_02 | Confirm the run-family architecture is still recommended practice for AI-first work | governance | ai_ops | medium | high | m | ready | medium | 2027-01-15 |
| fw_20261023_02 | Bounded read-only cross-repository relocation-reference sweep, Tier 3 | tooling | ai_ops | low | medium | m | partial | low | OVERDUE (2026-12-15) |
| fw_20260315_01 | Session-state infrastructure for context routing fast-path evaluation | integration | ai_ops | low | medium | xl | deferred | low | 2027-01-15 |
| fw_20261018_01 | Parked closeout security gate rework and post-landing cost measurement | validation | ai_ops | low | medium | l | partial | low | 2027-01-15 |
<!-- markdownlint-enable MD013 -->

## Notes

- Registry and scorecard should be updated together in the same change.
- From the workspace root, use `python ai_ops/00_Admin/scripts/generate_future_work_scorecard.py`.
  From a nested framework repository root, use `python ../ai_ops/00_Admin/scripts/generate_future_work_scorecard.py`.
