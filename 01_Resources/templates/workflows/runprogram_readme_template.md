---
title: Runprogram README Template
version: 0.3.1
status: active
license: Apache-2.0
created: 2026-02-01
updated: 2026-12-18
owner: ai_ops
related:
  - 00_Admin/guides/ai_operations/guide_workflows.md
  - 00_Admin/guides/ai_operations/guide_ai_ops_vocabulary.md
  - 00_Admin/specs/spec_run_family_composition.md
  - 01_Resources/templates/workflows/run_family_map_template.md
description: Template for runprogram README files.
---

# Runprogram: <runprogram_title>

## Purpose

Briefly describe why this runprogram exists and what it coordinates.

## Scope

- **Target**: <repo or module>
- **Focus areas**: <bullets>

## Runbundles

See the generated run-family map for navigation. The manifest owns the ordered
runbundle references. A runbundle may be shared across programs.

## Execution Strategy

| Artifact | Mode | Model Tier | Isolation | Actor | Notes |
| --- | --- | --- | --- | --- | --- |
| `rnb_<bundle_01>` | subagent | low | none | Executor | bounded, repeatable |
| `rnb_<bundle_02>` | subagent | medium | worktree | Executor | writes to shared surface |
| `Manual step` | operator | n/a | n/a | requestor | human-only gate |

**Modes:** `direct` (current session), `subagent` (spawned agent), `operator` (human action)

**Model tiers:** portable `low`, `medium`, or `high` capability levels

**Isolation:** `none`, `worktree` (isolated git worktree), `venv`, `container`

**Actor:** `executor`, `requestor`, `approver`, `external_operator`

## Sequence and Naming

Use short, stable names for reusable artifacts. The manifest orders the
consumed artifacts. Conditions and repeated entries belong there, with a
summary explaining each repeat. Add a control graph only for branches, loops
or handoffs. Keep run records in run logs.

## Staged Reconciliation and Identity Preservation (Conditional)

Complete this section when the runprogram reconciles, blends, or composes inputs
across **ordered stages** (for example: normalize -> reconcile source A ->
reconcile source B against the A-derived result). Omit it for programs whose
runbundles are independent and orderless.

- **Distinct identities persist across stages.** Each source and each stage
  output is a separately identifiable artifact end to end. A stage MUST NOT
  collapse two distinct sources into one identity, and a later stage's output
  MUST NOT overwrite the identity of an input it consumed.
- **Explicit stage order and boundaries.** State the stage sequence and the
  boundary/relationship assumptions between stages (inputs may coincide,
  overlap, or differ; do not assume they coincide). Encode strict order in
  the manifest using `route_order`.
- **Per-stage acceptance disposition.** Each stage output carries a disposition:
  `candidate` -> `validated` (passed the stage's QA/residual checks) ->
  `accepted` (approved for downstream consumption). Downstream stages consume
  only `accepted` artifacts unless a stage explicitly declares otherwise.
- **Provenance retained.** Blended or composite outputs record which sources and
  which stage produced them, so a consumer can trace any cell/feature back to
  its origin and exclusion rules.

Stage table starter:

| Stage | Inputs (identities) | Output (identity) | Acceptance gate | Disposition |
| --- | --- | --- | --- | --- |
| `NN` | `<source_a>`, `<source_b>` | `<stage_output>` | `<QA/residual gate>` | `candidate/validated/accepted` |

## Authority Source

The colocated manifest owns identity, membership and order. An optional
control graph describes branches, loops and handoffs. Maps provide navigation
and never control a run.

## CSCC Preflight

- [ ] Consumer manifest IDs, constraints, profiles, and resolved homes are valid.
- [ ] Runprogram README and manifest references are valid.
- [ ] Runbundle inventory reflects current execution scope.
- [ ] Compacted context source is known (runprogram or runbundle README).
- [ ] Gate owners/approval mode are explicit.
- [ ] Validation command paths are known.

## Status

- [ ] Runprogram created
- [ ] Active runbundles in progress
- [ ] All runbundles complete
- [ ] Closeout complete

## Maintenance

- Update this README when adding/removing runbundles.
- Update the `updated` date whenever contents change.

## Axis Mapping

- Primary axis: `execution`
- Quality axes: `clarity`, `thrift`, `context`, `governance`

## References

- `<path/to/runbook_or_guide>`
- Optional `execution_graph.yaml` (see `spec_execution_control_graph.md`)
