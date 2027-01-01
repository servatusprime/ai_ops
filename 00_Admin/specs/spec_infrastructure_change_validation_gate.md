---
title: Spec - Infrastructure Change Validation Gate
id: spec_infrastructure_change_validation_gate
module: admin
version: 0.4.0
status: active
license: Apache-2.0
created: 2026-02-24
updated: 2026-12-30
owner: ai_ops
owners: ["ai_ops"]
ai_generated: true
spec_archetype: governance_spec
description: Canonical validation gate contract for infrastructure-touching changes.
---

# Spec - Infrastructure Change Validation Gate

## Purpose

Standardize validation requirements for infrastructure-touching changes
(workflows, validators, scripts, routing configs, manifest schemas).

## Scope

Applies to workbook, runbook, workflow, script, validator, config, and manifest-schema changes
that touch ai_ops infrastructure or governed-repo infrastructure managed by ai_ops.

## Trigger Conditions

Run this gate when a change touches one or more of:

- `.ai_ops/workflows/**`
- `00_Admin/scripts/**`
- `00_Admin/configs/**`
- validator schema files

## Gate Checklist

1. **Affected Surface Inventory**
   - list touched infrastructure files
   - list declared dependent workbooks/runbooks
2. **Baseline Capture**
   - run pre-change validation commands
   - record pass/fail + notable warnings
3. **Post-Change Validation**
   - rerun same checks
   - compare regression signals
4. **Rollback Readiness**
   - define immediate rollback action
   - confirm rollback owner/trigger
5. **Negative-Test Evidence** (when a validator is new or modified)
   - supply a fixture, deliberately broken copy, or recorded known-bad input
     that the validator rejects
   - record the failing command and the specific finding; a passing happy-path
     run alone is insufficient
6. **Canonical Reuse** (material canonical code or workflow change)
   - record the intended outcome, canonical implementation, affected consumer and
     behavior evidence in the workbook's existing Outputs and Verification sections
   - exercise a fresh consumer from canonical sources, without manual patches or
     sandbox dependencies; if a fresh run is unavailable, record the limit and the
     equivalent behavior evidence, or leave the outcome unverified for an owner
     decision
   - review the diff for duplicate logic and missing behavior; extend the existing
     implementation when it can safely deliver the outcome
   - a named consumer or a passing structural check alone does not prove reuse
7. **Closeout Evidence**
   - include commands and outcomes in workbook
   - include unresolved risks explicitly

## Minimum Required Commands

- `python 00_Admin/scripts/validate_repo_rules.py`
- `python 00_Admin/scripts/validate_workflow_frontmatter.py` when workflow sources are touched
- `python 00_Admin/scripts/run_release_quality_gate.py --dry-run`

## Pass Criteria

- no new high-severity validation regressions
- all required commands executed or explicitly blocked with workaround rationale
- every new or modified validator has a recorded known-bad rejection
- rollback action documented
- each material change has fresh-consumer evidence, or a recorded limit

## Change Log

- 0.4.0 (2026-12-30): Added the canonical reuse check for material changes.
- 0.2.0 (2026-05-05): Metadata normalized to declare spec_archetype.
  Existing version history remains in Git history and prior frontmatter dates.
