---
title: Future Work Scorecard
version: 0.1.0
status: active
updated: '2026-12-17'
source_registry: 00_Admin/backlog/future_work_registry.yaml
generated_by: 00_Admin/scripts/generate_future_work_scorecard.py
---

<!-- markdownlint-disable-next-line MD025 -->
# Future Work Scorecard

> Auto-generated. Do not edit manually; update the registry and regenerate.

<!-- markdownlint-disable MD013 -->
| ID | Title | Domain | Repo | Priority | Benefit | Effort | Readiness | Deferred Risk | Next Review |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| fw_20261026_01 | Enable governed-repo deterministic closeout admission or an explicit waiver path | workflow | ai_ops | high | high | m | ready | medium | OVERDUE (2026-11-15) |
| fw_20260716_02 | Document R-6 and narrow VS035 active-state enforcement | validation | both | high | high | m | ready | high | OVERDUE (2026-12-15) |
| fw_20260726_01 | Add opt-in static validators to repo health | validation | both | high | high | m | ready | high | OVERDUE (2026-12-15) |
| fw_20261106_01 | Block non-factory profile writes to tracked derivatives | tooling | ai_ops | high | high | m | ready | high | OVERDUE (2026-12-15) |
| fw_20260820_01 | Align repo-wide workbundle placement terminology | documentation | ai_ops | medium | medium | m | ready | medium | OVERDUE (2026-12-15) |
| fw_20260902_02 | Record rule-by-rule validator warning dispositions | validation | ai_ops | medium | high | m | ready | medium | OVERDUE (2026-12-15) |
| fw_20260216_01 | Protected-path authority evidence enforcement for workflow edits | governance | ai_ops | medium | high | m | deferred | medium | 2027-01-15 |
| fw_20260716_01 | Advanced run-family version resolution and migration automation | tooling | both | medium | medium | l | deferred | low | 2027-01-15 |
| fw_20260831_01 | Correct age-based 99_Trash purge guidance | operations | both | medium | high | m | ready | medium | 2027-01-15 |
| fw_20261106_02 | Verify cited closeout receipt before active-artifact removal | validation | ai_ops | medium | high | m | deferred | medium | 2027-01-15 |
| fw_20261204_01 | Finish the shared validator engine rollout in its governed CI consumer | validation | both | medium | medium | s | blocked | medium | 2027-01-15 |
| fw_20261211_01 | Tighten consequential-handoff checks in /crosscheck | governance | ai_ops | medium | high | m | ready | medium | 2027-01-15 |
| fw_20261023_02 | Bounded read-only cross-repository relocation-reference sweep, Tier 3 | tooling | ai_ops | low | medium | m | partial | low | OVERDUE (2026-12-15) |
| fw_20260315_01 | Session-state infrastructure for context routing fast-path evaluation | integration | ai_ops | low | medium | xl | deferred | low | 2027-01-15 |
| fw_20261018_01 | Parked closeout security gate rework and post-landing cost measurement | validation | ai_ops | low | medium | l | partial | low | 2027-01-15 |
| fw_20261212_03 | Close two gaps in a governed repository's identity commit check | security | governed_repo | low | The commit hook checks every added line and never prints an identity value. | S | ready | The commit-time check can pass added text it did not read. The full-repository scan is not affected, and no tracked file name was quoted on 2026-12-12. | 2027-01-15 |
<!-- markdownlint-enable MD013 -->

## Notes

- Registry and scorecard should be updated together in the same change.
- From the workspace root, use `python ai_ops/00_Admin/scripts/generate_future_work_scorecard.py`.
  From a nested framework repository root, use `python ../ai_ops/00_Admin/scripts/generate_future_work_scorecard.py`.
