---
title: Workbook Structure Spec
id: spec_workbook_structure
module: admin
status: active
license: Apache-2.0
version: 0.3.7
created: 2026-01-31
updated: 2026-12-30
owner: ai_ops
ai_generated: true
spec_archetype: governance_spec
related:
  - ../guides/authoring/guide_workbooks.md
  - ../../01_Resources/templates/workflows/wb_template_generic.md
---

<!-- markdownlint-disable-next-line MD025 MD041 -->
# Workbook Structure Spec

## Purpose

Defines enforceable structure, naming, and metadata rules for workbooks in ai_ops and governed repos.
Used by the validator and as the authoritative authoring contract alongside `guide_workbooks.md`.

## 2. Scope

Applies to any file under `90_Sandbox/ai_workbooks/` or other locations explicitly documented as AI workbooks.

## 3. Naming and Locations

### 3.1 File Naming

- Prefix: `wb_`
- Snake_case topic: `gis_data_source_discovery`, `styles_library`, etc.
- Optional suffix: `_phase_1`, `_combined`, `_final`, etc.
- Extension: `.md`

### 3.2 Directory

- Active workbooks live in `90_Sandbox/ai_workbooks/`.
- Reusable templates live in `01_Resources/templates/workflows/`.

### 3.3 Workprogram Governance Artifacts

If a workprogram exists, it MUST include:

- Execution spine: `execution_spine.md`
- Program spec: `spec_<program_id>.md`
- Registry: `workbooks_registry.md`
- README: `README.md`

### 3.4 Dogfood Execution Authority

When a workbook edits governance files that will be consumed during the same
execution session (dogfood pattern), the executing agent MUST record in Phase 0
which file version is authoritative - working-tree or last committed.

- **Working-tree files are authoritative** for agents running in the same session
  where those files were written. The committed state is stale for that session.
- **Committed state is authoritative** for agents bootstrapping fresh in a new
  session where no in-session writes have occurred.
- Record the authority boundary explicitly in Phase 0 when dogfood execution is
  expected. Example: "WB03 changes are in working tree (uncommitted); this run
  executes against working-tree state as authoritative."

## 4. Required Workbook Structure

This section is the one normative home for required workbook sections; `work.md`,
`guide_workbooks.md` and the workbook template point here.

Each workbook MUST include:

1. YAML front matter (see `spec_repo_metadata_standard.md`), including `ai_role`.
2. A visible top-level heading (`# ...`).
3. These five headings, exactly as written. VS024 in `validator_config.yaml` pins them,
   and governed repos pin the same headings in their own validators, so a change here
   changes those pins together:
   - `## Cold-Start Execution Contract`
   - `## Pre-Execution Readiness Gate`
   - `## Ordered Execution Queue`
   - `## Verification Checklist`
   - `## Selfcheck Results`

Reviewer-checked content (headings may be renamed or merged): scope and authority,
inputs and preconditions, outputs and targets, rules and workflow, execution steps.

Required gate behavior:

- The Ordered Execution Queue MUST include a Phase 0 (cold start and ambiguity stop gate).
- The workbook MUST include an explicit crosscheck stop marker before closeout.
- If no workbundle or workprogram README exists, the workbook MUST include compacted
  context for handoff continuity.
- A workbundle or workprogram README that declares `authority_level` 3 or higher MUST have
  at least one `wb_*.md` under its folder (VS040); `/work` creates the two together.
- Status lives in one place: the workbook's Status Checklist, or the bundle README when it
  coordinates; other files point to it and copy no count or status. A bundle folder holds at
  most `file_budget` files (README front matter, default 15; VS041, warning); raise it with a reason.
- Progress is computed, never stored: `workbook_progress.py` reads the Ordered Execution Queue checkboxes
  (tasks ticked per phase) for the lead's report after a bounded set of tasks (`work.md` Outputs).
- The expanded `## Execution Topology Contract` block is required only for material
  delegation as `AGENTS.md` defines it; otherwise it is omitted and the frontmatter lane
  fields stay as they are.
- The section check run by `/work` reports a malformed or unknown topology, lane or
  delegation value and stops the workbook. VS024 also validates the frontmatter
  vocabulary and required routing fields; the expanded material-delegation body
  block remains reviewer-checked.

### VS035 R-6 forward_handoff allowance

VS035 permits ordinary active workbooks to contain open checklist items.
Completed workbooks and workbooks claiming execution_status completed or
completion_state ready_for_receipt must have no unexplained open items.
Completion fields are read with inline comments handled and ambiguous fields
rejected. When an active or
completed workbook contains open dash-checkbox items, a top-level
checklist_allowance may record a bounded forward handoff. The accepted fields are:

- kind is exactly forward_handoff.
- target_artifact is nonempty. If the workbook declares an id, target_artifact
  must equal that exact id; other workbook metadata rules require the id.
- open_items is a list of unique task labels that are currently open.
- rationale is nonempty.

Each listed task must match a currently open checkbox label exactly. For completed
workbooks, every other open dash-checkbox item remains unexplained and fails
VS035. For either status, duplicate or stale list entries, an unsupported kind,
or missing target/rationale also fail. These items are counted outside triple-backtick fenced
code. When no open dash-checkbox item exists, legacy VS035 does not inspect the
checklist_allowance block. The validator checks the declared structure and exact
task binding; it does not decide whether the rationale is semantically sound or
who had authority to make the handoff decision.

For example, a C.4 preparation row may hand off a C.5 receipt-running row. The
allowance only exempts the named open row from VS035's unexplained-open-item
calculation. It does not mark the receiving work complete, satisfy an acceptance
gate, or grant execution, promotion, commit or push authority. The receiving
work remains visible and governed by its owner. Do not use a broad interim
allowance to hide unrelated open work.

An active_gate review pause and checklist_allowance are mutually exclusive. Use
the active_gate contract below only for a current blocking review or owner-approval pause.

### VS035 active review pause

An active workbook with open queue work may use one active_gate declaration only to
record a current blocking review or owner-approval pause:

  active_gate:
    gate_id: "7.5"
    evidence_ref: "90_Sandbox/ai_workbooks/<bundle>/review_<pass>.md"

The report must contain exactly one canonical standalone verdict: Needs revision
when review work remains, or Awaiting owner approval when review is nonblocking
but requestor approval remains outstanding. Awaiting owner approval still blocks
work; it does not record, infer or grant approval or execution, promotion, commit
or push authority. Ordinary nonblocking verdicts such as Pass do not qualify.

The validator requires exact `---` front-matter delimiter lines and unique
top-level status, id, owner and active_gate fields; status must remain active.
Quoted duplicate field names and inline comments, including an empty active_gate
header followed by a comment, are handled by the narrow flat parser; YAML merge
keys, explicit/escaped key spellings and other structured values fail closed. The
quoted gate ID is one exact dotted-numeric item in the single Ordered Execution
Queue section. The gate task must start in column zero and remain unchecked. All
earlier queue items, including indented nested task rows, must be checked, and
later work may remain open. Markdown task markers using dash, plus, asterisk or
numbered-list bullets are recognized; an unnumbered earlier task fails closed. Do
not combine active_gate with checklist_allowance or unknown/terminal
execution state fields. Permitted nonterminal values are execution_status `ready`,
`executing` or `paused`; completion_state and receipt_status, if present, must be
unquoted YAML null (`null` or `~`).
Indented fenced code inside the Ordered Execution Queue is rejected because its
task markers cannot be distinguished from executable queue rows. HTML
block/visibility elements,
declarations and processing instructions in the workbook body are
rejected because they can conceal queue structure. Only same-line inline-code spans are
masked; use fenced code blocks for multiline raw-markup examples.

The evidence reference is a repository-relative Markdown report under
90_Sandbox/ai_workbooks, contained in the configured repo root and free of
reparse-point path components. The completed report must identify the exact
workbook path, name a non-placeholder reviewer distinct from the workbook owner,
declare reviewer_authored provenance, set the unique top-level
`reviewed_gate_id` to the exact gate ID, and contain exactly one canonical blocking
top-level line: Verdict: Needs revision or Verdict: Awaiting owner approval, in an unindented standalone paragraph
bounded by blank lines or document boundaries. Blockquoted, list-continuation,
indented, inline-code, HTML-commented or fenced verdicts do not bind the report.
HTML block/visibility elements, declarations, processing instructions, multiline
openers and CDATA outside comments and fenced code are rejected. Same-line inline-code
spans are masked; use fenced blocks for multiline examples.
Contradictory recognizable top-level verdicts fail closed. Gate mentions in report
prose or fenced/historical text do not bind the report. Missing, ambiguous,
nonblocking, foreign or malformed evidence fails closed.

This records a blocker only. It does not authenticate reviewer identity, owner
attestation or semantic project decisions, and it grants no execution, promotion
or commit authority. Completed status remains strict. The separate R-6
forward_handoff allowance only excuses its exact listed open tasks from this
validator's unexplained-open-item check; it does not claim those tasks are
complete or authorize their execution. The validator does not prove evidence
freshness beyond its exact workbook and gate bindings, so stale blocking evidence
can only keep work paused; it cannot authorize progress or make a terminal
workbook pass.

### VS042 completeness and VS043 review at completion

Both rules are opt-in per repo through its validator config (`created_after`); ai_ops sets `2026-12-30`, so
they apply to workbooks created after that date. A missing or unreadable `created` does not skip them. They act
on a completion claim as VS035 reads it.

VS042 (completeness):

- Every row of the tables with a `Path` or `Consumer` column under `## Outputs and Target Files` names a
  Consumer; at least one such table is required. Other tables there are not checked.
- A workbook owns the files under its bundle's `drafts/<workbook_id>/`. Drafts and scripts elsewhere in the
  bundle are checked once every workbook in the bundle is completed. A `wb_*.md` file counts as a workbook when it has
  a `status`, or an `id` and an Ordered Execution Queue. A nested workbook's rows are relative to its
  own folder.
- Each such file has a row under `## Draft and Script Dispositions` (`Item`, relative to the bundle folder, and
  `Disposition`): `placed: <path> sha256:<hash of the draft>` or a reason. The author matches draft to target
  once, at completion; the validator then checks only that the draft still exists with the recorded hash.

VS043 (review): at `authority_level` 3 or higher, front matter `review_ref` names a sandbox report with
`status: completed`, `reviewer_authored` provenance, a named reviewer other than the workbook owner, this
workbook's repo-relative `workbook_ref` and one standalone `Verdict: Pass` or `Verdict: Acceptable with notes`.
Only the verdict line is checked, not the report's Status line. A repeated or unreadable top-level completion
field fails both rules.

Limits:

- A workbook archived before validation runs is never checked: run the validator after `status: completed` is
  set and before the bundle is archived.
- A draft or script outside an owner folder is never checked while any workbook in the bundle, a deferred one
  included, stays open.
- Only files in the bundle are seen; code never written and manual fixes are not. Sandbox workbooks are
  git-ignored, so the rules run only where validation runs locally, and a repo without a validator hook gets
  them only when someone runs them.
- A review report can be forged. A pass means declared and bound to this workbook, not proven independent.

Execution Steps content MUST include:

- At least one explicit decision gate (proceed, revise, pause or abort), and
- Evidence expectation for verification (file path + section or command output).

## 5. Deprecation and Replacement

- New workbook must list superseded workbook IDs near the top.
- Superseded workbooks should be deleted or replaced with a stub marked `status: deprecated` pointing to the new
  workbook.

## 6. Workbundle Closeout Summary

When a workbundle is closed, a `work_summary.md` MUST be added to the workbundle root summarizing scope, files
 touched, validation results, and follow-ups.

## 7. Versioning and Metadata

- Use semantic-ish versions (0.1.0, 0.1.1, ...). Increment when rules or targets change.
- Required front matter fields follow `spec_repo_metadata_standard.md`.
- Status values follow `policy_status_values.md` (use `completed` for finished work; reserve `deprecated` for
  superseded).
- `model_profile`: declares the AI model tier for workbook execution.
  - In **templates**: use tier-only descriptors (e.g., `"high"`,
    `"reasoning:high | standard:medium"`). Templates are provider-agnostic.
  - In **active workbooks and runbooks**: provider-specific names are allowed
    (e.g., `"claude-sonnet-4.6:high"`).
  - In **specs and guides**: document both levels; abstract tiers for templates,
    concrete names allowed in artifact examples.
- `cost_governance:` (optional): quantitative cost governance levers for token budgets,
  model routing preferences, and alert thresholds. Applies to workbooks, workbundles,
  and workprograms. Absence means all values are `null` - agents apply thrift judgment
  without a hard budget constraint.
  See `00_Admin/specs/spec_cost_governance.md` for the full schema.

## 8. Related References

- Authoring guide: `00_Admin/guides/authoring/guide_workbooks.md`
- Workbook template: `01_Resources/templates/workflows/wb_template_generic.md`
- Policies: `00_Admin/policies/`
- Specs: `00_Admin/specs/`

### 8.1 Cross-Repo Path Rules

The following rules apply to all `related_refs` entries in ai_ops workbooks:

(a) Entries must be repo-relative (e.g., `00_Admin/guides/...`) or use a `../` prefix for
cross-repo references. The patterns `../ai_ops/...` and `../<work_repo>/...` are accepted.

(b) Absolute paths are forbidden. Entries starting with `/`, a drive letter (e.g., `C:\`,
`D:\`), or any machine-specific root must not appear in `related_refs`.

(c) Mixing repo-relative and workspace-absolute paths in the same `related_refs` block is
forbidden. All entries in a block must use the same path anchor convention.

(d) An entry may carry one of two labels: `must_read` (needed to execute) or `may_consult`
(background). This rule moved here from `context_routing.yaml`
`policy.related_refs_classification` (2026-11-04).

## Change Log

- 0.3.7 (2026-12-30): Added the completion rules VS042 (completeness) and VS043 (review) and their limits.
- 0.3.6 (2026-12-16): Permit open tasks in active workbooks while retaining
  declared gate validation and strict completed-workbook checks.
- 0.3.5 (2026-12-10): Defined the fail-closed R-6 forward_handoff contract and its authority boundary.
- 0.3.4 (2026-12-10): Bound active pauses to exact reviewer gate metadata; clarified flat
  parsing, visible verdicts, nested queue rows and state limits.
- 0.3.3 (2026-12-10): Documented the fail-closed VS035 active review pause while preserving strict completed and R-6 behavior.
- 0.3.2 (2026-11-16): Added the workbook-folder rule (VS040), the bundle file budget (VS041),
  status in one place, and computed progress.
- 0.3.1 (2026-11-06): VS024 validates workbook frontmatter routing vocabulary;
  the material-delegation body contract remains reviewer-checked.
- 0.3.0 (2026-11-04): Section 4 is the one home for required workbook sections and pins
  exactly the five VS024 headings; the other content areas are reviewer-checked; the
  topology block is required only for material delegation.
- 0.2.5 (2026-05-05): Metadata normalized to declare spec_archetype.
  Existing version history remains in Git history and prior frontmatter dates.
