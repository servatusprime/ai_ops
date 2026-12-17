---
title: Runbook: Repo Validator
version: 1.3.0
status: active
license: Apache-2.0
created: 2026-01-13
updated: 2026-12-13
owner: ai_ops
related:
  - 00_Admin/configs/validator/validator_config.yaml
  - 00_Admin/scripts/validate_repo_rules.py
  - 00_Admin/specs/spec_repo_metadata_standard.md
---
<!-- markdownlint-disable MD013 -->
<!-- markdownlint-disable-next-line MD025 -->
# Runbook: Repo Validator

## Purpose

Run the repo validator after drafting new documents or completing heavy edits to catch structural issues early.

## When to Run

- After drafting a new document.
- After a heavy edit batch (6+ files or 3+ directories).
- Before requesting review.

Optional:

- Run via pre-commit on-demand hook (`--hook-stage manual`).

Fast path:

- If only Markdown changed, run markdownlint only.
- If only YAML changed, run yamllint only.

## External Repo Fallback

If the target repo does not include ai_ops validator scripts:

- Run the repo's documented lint/validation steps (if any).
- If no lint rules exist, run a minimal check:
  - `markdownlint` (if config exists)
  - `yamllint` (if config exists)
  - Repo-specific tests (if documented)
- Report what ran and what was skipped.

## How to Run

From repo root:

```powershell
python 00_Admin/scripts/validate_repo_rules.py --config 00_Admin/configs/validator/validator_config.yaml
```

Markdown lint (run on changed paths):

```powershell
markdownlint <changed_paths>
```

If canonical files or directories were added or removed, refresh structure maps:

```powershell
00_Admin/scripts/generate_repo_structure.ps1
```

Manual pre-commit hook:

```powershell
pre-commit run re-projects-validator --hook-stage manual
```

## Interpreting Results

- Errors: must fix before commit.
- Warnings: investigate and fix when feasible, or document in commit/push summary.

## Validator Rule Pointers

Use this runbook as the operational entry point for rule-related questions.

- Canonical rule source:
  `00_Admin/configs/validator/validator_config.yaml`
- Rule engine:
  `00_Admin/scripts/validate_repo_rules.py`
- Metadata field contract:
  `00_Admin/specs/spec_repo_metadata_standard.md`

Quick rule discovery (read-only):

```powershell
Select-String -Path 00_Admin/configs/validator/validator_config.yaml -Pattern "code:|description:"
```

## Monorepo Baseline (Current Canonical Path)

Cross-repo flag mode is not implemented. Canonical execution is per-repo:

1. Run validator in `ai_ops` from the `ai_ops` root.
2. Run validator in the governed repo from that repo root.
3. Capture any command divergences explicitly in workbook evidence.

Example baseline:

```powershell
Write-Host "ai_ops"
powershell -NoProfile -ExecutionPolicy Bypass -File 00_Admin/scripts/run_markdownlint.ps1 <changed_paths>
python 00_Admin/scripts/validate_repo_rules.py --config 00_Admin/configs/validator/validator_config.yaml

Write-Host "governed_repo"
powershell -NoProfile -ExecutionPolicy Bypass -File 00_Admin/scripts/run_markdownlint.ps1 <changed_paths>
python 00_Admin/scripts/validate_repo_rules.py --config 00_Admin/configs/validator/validator_config.yaml
```

See `00_Admin/configs/validator/validator_config.yaml` for planned XR* roadmap
rules.

## Shared Engine Consumer

To migrate a governed repository to this shared engine, keep its
repository-specific validator configuration. CI should check out `ai_ops` and
the consumer repository as siblings under the GitHub workspace and install the
pinned Markdownlint package at the workspace root. From the consumer repository
root, run:

```powershell
python ../ai_ops/00_Admin/scripts/validate_repo_rules.py --repo-root . --config 00_Admin/configs/validator/validator_config.yaml
```

Do not copy the engine into the consumer repository. Update its workflow and
tests to use the sibling engine while preserving the local validator config.

## VS029: model_profile Field Check (Warning)

VS029 is a warning-only, new-artifact-only rule. It checks that new workbook
and runbook files (including templates) include a `model_profile` frontmatter
field. Existing files are not flagged. This rule does not cause a hard error.

## VS030: status Field Value Check (Error)

VS030 is an error-level rule. It checks that workbooks (`wb_*.md` in
`90_Sandbox/ai_workbooks/**`) and runbooks (`rb_*.md` in `00_Admin/runbooks/`)
have a `status` field value from the canonical allowed set:
`planned`, `stub`, `active`, `completed`, `deprecated`.
Any other value (e.g., `executing`, `draft`, `wip`) is flagged as an error.
Files missing `status` entirely are not flagged by VS030 (caught by VS003/VS006).

## VS031: Workflow Routing Contract Check (Error)

VS031 is an error-level rule. It enforces the `workflow_routing_drift_contract`
declared in `00_Admin/configs/context_routing.yaml`. It checks that all workflow
files (`.ai_ops/workflows/*.md`) contain:

1. The `## Context Routing Hook` section heading.
2. The canonical contract substring:
   `` `context_routing.yaml` as the canonical onboarding ``

The substring matches the actual wording present in all workflow files:
`` Use `00_Admin/configs/context_routing.yaml` as the canonical onboarding ``
(the sentence continues on a second line; the check matches within the first line).

Any workflow file missing either the section or the canonical substring is flagged
as an error. This rule makes the routing contract machine-verifiable rather
than prose-only.

## Outputs

The validator prints a list of errors and warnings to stdout. No files are modified.
