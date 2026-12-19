---
title: Runbundle README Template
version: 0.3.0
status: active
license: Apache-2.0
created: 2026-02-01
updated: 2026-07-16
owner: ai_ops
related:
  - 00_Admin/guides/ai_operations/guide_workflows.md
  - 00_Admin/guides/ai_operations/guide_ai_ops_vocabulary.md
  - 00_Admin/specs/spec_run_family_composition.md
description: Template for runbundle README files.
---

# Runbundle: <runbundle_title>

## Purpose

Briefly describe why this runbundle exists and what it executes.

## Scope

- **Target**: <repo or module>
- **Focus areas**: <bullets>

## Contents

See the generated run-family map for navigation. The manifest owns the ordered
runbook references. A runbook may be shared across bundles.

## Intake / Admission Contract (Conditional)

Complete this section when the runbundle is an **intake or admission provider**:
it accepts heterogeneous or variable inputs (consultant packages, vendor
exports, mixed formats) and normalizes them for downstream consumers. Omit it
for runbundles whose inputs are fixed and homogeneous.

An intake provider MUST make admission explicit and lossless in the audit sense:
every received item resolves to exactly one disposition and **nothing
disappears silently**.

- **Source immutability and provenance snapshot.** Preserve originals unmodified.
  Record an inventory that preserves original names, relative paths, sizes,
  content hashes, and timestamps where available, plus package relationships
  (xrefs, sidecars, dependencies). Freeze and hash the received package before
  any conversion.
- **Format / capability matrix.** For each anticipated input class, declare how
  it is read, what capability or tool it requires, and whether that capability
  is verified. Unsupported or partially supported formats are named, not
  skipped.
- **Admission disposition (per item).** Every inventoried item receives one
  disposition:

  | Disposition | Meaning |
  | --- | --- |
  | `admitted` | Read and normalized as authoritative for its role. |
  | `conversion_required` | Usable only after a pinned, receipted conversion. |
  | `reference_only` | Retained as context/evidence; never authoritative geometry or data. |
  | `quarantine` | Held for review (ambiguous currency, backups, unexplained conflicts). |
  | `unsupported` | No admission path yet; a future adapter is required. |
  | `blocked` | A dependency or gate prevents admission until resolved. |

- **Admission receipt.** The run MUST emit a receipt stating what was read, what
  was converted, what was retained only as evidence, what was quarantined, and
  what remains blocked. The receipt is run evidence and stays separate from the
  reusable definition (see `spec_run_family_composition.md`). Its canonical shape
  is `00_Admin/configs/validator/schema_run_family_intake_receipt.yaml`, enforced
  by `validate_run_family_graph.py --intake-receipt <path>`, which rejects a
  receipt with an item missing a disposition, missing provenance, or an
  admitted/converted item with no admission evidence.

Format-capability matrix starter:

| Input class | Read path / capability | Capability verified | Default disposition |
| --- | --- | --- | --- |
| `<class>` | `<tool_or_parser>` | `yes/no/conditional` | `<disposition>` |

## Execution Strategy

| Artifact | Mode | Model Tier | Isolation | Actor | Notes |
| --- | --- | --- | --- | --- | --- |
| `rb_<runbook_id>` | subagent | low | none | Executor | bounded, repeatable |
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

## Authority Source

The colocated manifest owns identity, membership and order. An optional
control graph describes branches, loops and handoffs. Maps provide navigation
and never control a run.

## CSCC Preflight

- [ ] Consumer manifest IDs, constraints, profiles, and resolved homes are valid.
- [ ] Runbook path and companion artifacts are valid.
- [ ] Parent program references are valid (if present).
- [ ] Compacted context source is known (runbundle README or runbook body if standalone).
- [ ] Local gates/approvals are explicit before execution.
- [ ] Validation command paths are known.

## Status

- [ ] Runbundle created
- [ ] Execution in progress
- [ ] Execution complete
- [ ] Closeout complete

## Maintenance

- Update this README when new artifacts are added.
- Update the `updated` date whenever contents change.

## Axis Mapping

- Primary axis: `execution`
- Quality axes: `clarity`, `thrift`, `context`, `governance`

## References

- `<path/to/runbook_or_guide>`
