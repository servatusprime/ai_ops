---
title: Guide: AI Workbooks
version: 1.11.6
status: active
license: Apache-2.0
last_updated: 2026-12-16
owner: ai_ops
related:
- ./guide_markdown_authoring.md
- ../architecture/guide_repository_structure.md
- 00_Admin/specs/spec_repo_metadata_standard.md
- ../../specs/spec_workbook_structure.md
---

<!-- markdownlint-disable MD013 -->
<!-- markdownlint-disable-next-line MD025 -->
# Guide: AI Workbooks

## Purpose

Defines the expected structure and lint-safe authoring practices for AI workbooks in `90_Sandbox/ai_workbooks/`.
Covers required sections, front matter schema, phase conventions, and the relationship to workbook specs and templates.

This guide defines the expected structure and lint-safe practices for AI workbooks in `90_Sandbox/ai_workbooks/`. Use
it alongside the markdown authoring guide and the repo lint configuration.

Related specs and template:

- `00_Admin/specs/spec_workbook_structure.md` (governance)
- `00_Admin/specs/spec_repo_metadata_standard.md` (front-matter fields)
- `00_Admin/specs/spec_workbundle_dependency_tracking.md` (depends_on/affects contract)
- `00_Admin/specs/spec_work_mode.md` (mode rules and placement decision echo)
- `00_Admin/specs/spec_infrastructure_change_validation_gate.md` (infra-touching validation gate)
- `01_Resources/templates/workflows/wb_template_generic.md` (starter template)
- `01_Resources/templates/workflows/workbundle_readme_template.md` (workbundle README)
- `01_Resources/templates/workflows/workprogram_readme_template.md` (workprogram README)
- `01_Resources/templates/workflows/runprogram_readme_template.md` (runprogram README)
- `01_Resources/templates/workflows/runbundle_readme_template.md` (runbundle README)
- `01_Resources/templates/workflows/governed_repo_bootstrap.md` (governed-repo bootstrap starter)

Note: The spec defines mandatory requirements; this guide provides practical authoring guidance. If there is a
conflict, the spec wins.

Terminology shorthand:

- `CSCC` = cold-start, capacity-constrained. Canonical definition: `guide_ai_ops_vocabulary.md` §9 Operational Vocabulary.

## Template Selection Addendum

This guide is downstream of `00_Admin/guides/ai_operations/guide_workflows.md`.
Keep governance upstream and use this guide/templates for workbook-specific
execution context.

Use `01_Resources/templates/workflows/wb_template_generic.md`, the one workbook template: fill
cues for what only the author knows and a trigger table for conditional contracts. A first run
of a lane configuration or a bounded single-run fix uses the same template; its trigger table
names the extra blocks (2.14 to 2.17 for a first run).

For heavy edits/replacements of canonical guidance artifacts, maintain a
relocation map (`keep/move/remove/derive`) before removing canonical sections.

Shape checkpoint:

- If one objective starts spreading across multiple sibling workbooks or
  workbundles, stop and reassess whether the work should consolidate under one
  control bundle or escalate to a workprogram.
- Initial design crosschecks should verify this placement choice explicitly
  instead of only reviewing the local artifact in isolation.

## 1) Structure and lint rules

- Front matter first, then keep exactly one H1 that matches the `title`; use lower-level headings for sections.
- Blank lines around headings, lists, and blockquotes; use ASCII dashes (no control characters).
- Avoid file-wide markdownlint disables for new workbooks; use narrow, block-scoped disables only if required.
- Save with LF endings; set IDE EOL to `LF`.
- Run `pre-commit run --all-files` or `npx markdownlint .` before staging.
- When touching workbook files, convert CRLF to LF so linting remains consistent.
- Before drafting, scan 2-3 similar workbooks and match their depth; keep MVP scope unless a gap is proven.
- Before execution, confirm the requestor's pre-approval preference (whole workbook vs per phase) and record it in the
  workbook or workbundle README.
- For newly created workbooks, run an initial-draft selfcheck before handoff:
  required sections present, section order sane, and markdownlint pass recorded
  in `Selfcheck Results` as iteration `0`.

## 2) Required workbook sections

The one normative list of required sections is `spec_workbook_structure.md` section 4: the
five headings VS024 pins, the reviewer-checked content areas and the gate behaviors. The
workbook template (`wb_template_generic.md`) lays them out in order and carries a trigger
table; the conditional contracts in this section (2.1 onward) are read only when a trigger
fires.

### VS035 R-6 forward_handoff

Ordinary active workbooks may contain open tasks. Completed workbooks require
all tasks checked or an exact R-6 allowance for each unexplained open task.
When declared, the allowance uses uniquely listed, exact open task labels
for the workbook identified by its own id, with a nonempty rationale. It does not
complete the receiving work or grant execution or acceptance authority. Do not
combine it with active_gate; the canonical rules and limits are in
spec_workbook_structure.md.

### VS035 active review pause

Keep a workbook active when a real review gate blocks the next queue item. Use
active_gate only when the review report is already in the same repo and records
the exact workbook, open gate and one blocking verdict: Needs revision while
review work remains, or Awaiting owner approval after review clears but the
requestor decision is pending. The latter is a pause only, not an approval or
execution authority. Put the verdict on one visible top-level line outside
comments and code; conflicting
top-level verdicts fail. Reports with HTML block/visibility elements,
declarations, processing instructions, multiline openers or CDATA outside
comments or fenced code are rejected. Same-line inline-code spans are masked; put multiline examples in fenced blocks. Complete every earlier queue item, including
indented nested task rows, first. Keep the gate at column zero; do not put indented
fenced code or raw markup in the workbook body. Later items stay visibly unchecked.
The verdict must be an unindented paragraph bounded by blank lines or document
boundaries. Quote the dotted gate ID as a string; keep metadata flat and do not use
YAML merge keys. Use exact `---` lines for active-gate frontmatter boundaries.

The report must bind the gate with top-level `reviewed_gate_id` metadata; a gate
mention in prose is not enough. The validator checks the pause structure; it does
not decide project facts or operator intent. It grants no execution or promotion
authority. Do not convert a review pause into a checklist allowance, add a new
review workflow, or mark the workbook completed. See spec_workbook_structure.md
for the enforced fields and failure cases. This reuses the workbook queue and
existing review evidence to keep the pause visible to a cold-start CSCC agent.

## 2.0.1 Approvals and Decisions

The `## Approvals and Decisions` section is a mandatory near-top section that front-loads all
pre-authorizations and open decisions before execution begins.

**Format:**

```markdown
## Approvals and Decisions

**Resolve all open items in Phase 0 before proceeding to Phase 1.**

### Pre-Authorized

- [x] [What is already approved] -- authorized by requestor [date]

### Open Items (resolve in Phase 0)

- [ ] [Open question needing resolution] -- @requestor

### Locked Design Decisions

- **[Decision label]:** [Decision and rationale]
```

**Execution rule:** If any Open Item remains unresolved at the end of Phase 0, the workbook MUST
NOT proceed to Phase 1. The Phase 0 Ambiguity Stop Gate (task 0.4) enforces this.

**Dual benefit:**

1. Executor is hard-stopped on unresolved decisions -- no guessing mid-execution.
2. Pre-authorized items allow the executor to run without intermediate stop-approvals.

**Placement:** Between `## Status Checklist` (Sec.2) and `## Ordered Execution Queue` (Sec.4).
See the template: `01_Resources/templates/workflows/wb_template_generic.md`.

## 2.1 Capability-Gated Execution

Use a capability-gated execution profile (the "Capability-Gated
Execution Profile") when one or more execution steps have low reliability for the current
executor (tooling, modality, or model capability limits); the skeleton's Trigger Table points
here. If the row fires and nothing turns out to be gated, record `not_applicable` and a
one-line reason in the Readiness Gate.

| Gate ID | Step | Type | Executor | Confirmer | Rationale |
| --- | --- | --- | --- | --- | --- |
| `G-01` | `<step>` | `handoff` or `checkpoint` | `<role>` | `<role>` | `<why gated>` |

- `handoff`: the step passes to a different role (requestor, external operator or a
  higher-capability agent); the executor stops and resumes only after that role reports
  completion.
- `checkpoint`: the executor produces the output and another role confirms it before
  downstream execution continues.
- Actor-neutral roles: `requestor`, `executor`, `approver`, `external_operator`; use these
  instead of tool or agent names.
- Model selection when spawning: read-only exploration at the low tier, implementation and
  file writes at the medium tier, high-stakes or architectural decisions at the high tier;
  record the tier in the gate row when it is a constraint.

When the executor reaches a gated step it cannot perform, it records:

```text
GATE REACHED: <gate_id>
  Step: <step description>
  Gate type: <handoff|checkpoint>
  Current executor cannot proceed because: <specific limitation>
  Required action: <what the gated role must do>
  Resume condition: <what must be true before executor resumes>
```

Rules:

- Each gate MUST state who executes the gated step and who confirms acceptance.
- Approver sign-off evidence is required regardless of whether the approver is
  human or a higher-capability agent. Record the sign-off in the workbook
  execution notes or selfcheck table.
- Gates may appear at any workflow step, not only at phase boundaries.
- Domain extension rule: downstream repos consume the capability-gate profile
  via reference to `C41` and only add domain-specific gates. Do not duplicate
  the gate type definitions or actor-neutral role vocabulary.

## 2.2 Parameter Manifest Contract

When a workbook or runbook depends on business parameters, define a parameter
manifest (the skeleton's Trigger Table points here); if the row fires and the work turns out
to have no business parameters, record `parameters: none`.

Business-logic parameters/values are values that change deliverable content
(for example geometry, classification, stationing) rather than runtime behavior
(for example log level, thread count, retry timing).

Parameter authority rule (precedence, highest to lowest):

1. Approved customization overrides (when approved).
2. Explicit requestor-provided run inputs.
3. Canonical baseline values (persisted manifest/config fallback).

Resolved effective values MUST be written to the manifest before dependent
execution begins. Scripts and runbooks MUST reference manifest or explicit
input parameters -- never hidden internal defaults for business-logic values.

Lifecycle note: the parameter manifest may be run-scoped/transient, but
resolved effective business values MUST be preserved in execution evidence
(run manifests/log outputs).

Manifest template:

```yaml
parameter_manifest:
  contract_id: '<C42 or domain contract ID>'
  contract_version: '<version>'
  parameters:
    required:
      - name: '<param_name>'
        source: '<baseline | requestor | override>'
        value: '<resolved value>'
    optional:
      - name: '<param_name>'
        source: '<baseline | requestor | override>'
        value: '<resolved value or null>'
        default_label: '<runtime | technical>'
  override_source: '<path to override document or "none">'
```

Additional guidance:

- Workbooks and runbooks MUST state required requestor-provided inputs before
  execution begins. If inputs are missing, gate the run as blocked.
- Hardcoded defaults for business-logic parameters are prohibited. Technical
  and runtime defaults (e.g., thread count, log level) are permitted only when
  explicitly labeled as such.
- Use YAML for hierarchical parameter configs. Use CSV only for tabular
  repeated records (not primary contract authority).
- Domain boundary rule: domains map `C42` contract fields to domain-specific
  parameter names. Domains do not weaken the contract behavior (e.g., domains
  must not silently fall back to hidden defaults).

## 2.3 Export Bundle Contract

When a workbook produces a portable deliverable bundle, apply this export bundle contract
(the skeleton's Trigger Table points here). The bundle is `<bundle_id>/` holding a required
`README.md` (the bundle manifest) and the deliverable files; the README carries at least:

```yaml
bundle_manifest:
  bundle_id: '<unique identifier>'
  created_at: '<ISO 8601 timestamp>'
  artifacts:
    - path: '<relative path within bundle>'
      type: '<file type description>'
  portability_check: '<pass | fail | not_run>'
  privacy_check: '<pass | fail | not_run>'
```

Portability, privacy and completeness checks before delivery:

- No project-file patching while the authoring tool has the file open.
- Relative datasource paths only -- no absolute or user-specific paths (portability).
- Metadata scrub before bundling, so no user-specific metadata remains (privacy).
- Every manifest artifact exists at its declared path (completeness).
- Domain-specific close-file edit guards where applicable.

Keep governance wording tool-agnostic so equivalent controls apply to non-GIS
project bundles. Domain repos reference `C40` for normative rationale and only
add domain-specific implementation details.

## 2.4 Project and Naming Contract Checks

When a workbook touches project architecture or module naming:

- Treat display/product naming as mutable, but filesystem module paths as
  stable unless a migration workbook is explicitly approved.
- If project suitcase folders are in scope, include verification for
  `project_metadata.yaml` baseline keys:
  `project_id`, `storage_prefix`, `crs`, `aoi_source`,
  `data_contract_version`.
- Ensure run provenance artifacts are written to
  `<work_repo>/Projects/<project>/admin/run_logs/`.

## 2.5 Execution Root Invariant

Workbooks with command examples MUST declare `execution_root` in front matter
and normalize command blocks to that root.

Rules:

- Validate current CWD against `execution_root` before running relative-path
  commands.
- If the active CWD differs, commands MUST include explicit root handling
  (`Push-Location`/`Pop-Location` or equivalent).
- Validation evidence should record the environment and root used.

## 2.6 Runtime Import Gate

Workbooks that run scripts with non-stdlib dependencies MUST include a
preflight runtime import gate before execution steps.

Rules:

- List critical modules explicitly (for example `fitz`, `geopandas`, `yaml`).
- Run import smoke checks in the target execution environment:
  - `python -c "import <module>; print(<module>.__name__)"`
- If any required module import fails, mark the run blocked until dependency
  remediation is complete.
- Record module gate evidence in `Selfcheck Results` with environment tags.

For a heavy external toolchain beyond Python imports (desktop GIS or CAD applications, model
weights, font or locale packs, datum grids), also list each dependency with its version pin and
isolation hazard (env-var pinning, sandboxed write limits), using the "Runtime Environment &
External Data Gate" table of `01_Resources/templates/workflows/rb_template_generic.md`.

## 2.7 Offline Dependency Staging Contract

When package-index/network access is constrained, workbooks MUST declare an
offline dependency mode before execution.

Rules:

- Declare dependency mode: `online`, `offline`, or `hybrid`.
- For `offline`/`hybrid`, declare artifact source:
  - internal mirror URL, or
  - wheelhouse path.
- Provide reproducible install commands (for example
  `pip install --no-index --find-links <wheelhouse> <package>`).
- Record dependency-source evidence in execution notes and selfcheck rows.

## 2.8 CLI Contract Drift Gate

Workbooks that include Python script command blocks SHOULD run CLI drift checks
before execution to catch stale flag names.

Rules:

- Run `python 00_Admin/scripts/validate_workbook_cli_contracts.py` against the
  active workbook.
- Treat unknown CLI flags as blocking.
- Treat unresolved script paths and Python parse failures as warnings by
  default; upgrade to blocking in strict lanes.

## 2.9 Planning Outputs

Workbooks MUST include a short Planning Outputs section: assumptions, risks, success criteria, and a planning
checklist.

For Planning Outputs vs Program Spec vs Execution Spine boundaries, use the table in
`00_Admin/guides/ai_operations/guide_workflows.md`.

Planning Outputs placement (required):

```markdown
## Planning Outputs

### Assumptions

- <assumption>

### Risks & Mitigations

- Risk: <risk>. Mitigation: <mitigation>.

### Success Criteria

- <success criterion>

### Planning Checklist

- [ ] Assumptions documented
- [ ] Risks and mitigations documented
- [ ] Success criteria defined
```

When program artifacts exist, recommended read order is: Program Spec -> Execution Spine -> Workbook Planning Outputs.

## 2.10 CSCC Placement and Dependency Contracts

For CSCC readiness and downstream context placement, workbooks SHOULD include
these contracts when applicable:

- **Placement decision record** for new workbook/workbundle creation:
  - `requested_scope_echo`
  - `candidate_workbundle_echo`
  - `relevance_result`
  - `placement_decision_echo`
- **Dependency impact declarations** in frontmatter:
  - `depends_on`
  - `affects.artifacts`
  - `affects.workbooks`
- **Infrastructure change validation gate** whenever infra surfaces are touched
  (`.ai_ops/workflows/**`, `00_Admin/scripts/**`, `00_Admin/configs/**`,
  validator schemas).

Normative sources:

- `00_Admin/specs/spec_work_mode.md`
- `00_Admin/specs/spec_workbundle_dependency_tracking.md`
- `00_Admin/specs/spec_infrastructure_change_validation_gate.md`

## 2.11 Regeneration & Refresh Safety Pattern

When a workbook or runbook **regenerates or refreshes outputs that are already
accepted** (published deliverables, canonical exports, prior validated
results), use a **snapshot -> stage -> validate -> promote** sequence instead
of overwriting the accepted artifact directly.

Pattern:

1. **Snapshot**: copy or otherwise preserve the current accepted artifact
   before regeneration starts (for example to a `_prior`/`_baseline` path or a
   tagged commit).
2. **Stage**: write the regenerated output to a staging location distinct from
   the accepted path.
3. **Validate**: run the relevant validation commands (and, where behavior
   must be preserved, the Behavior-Parity Check in §2.12) against the staged
   output.
4. **Promote**: only after validation passes, replace the accepted artifact
   with the staged output. Record what was promoted and the validation
   evidence.

If validation fails, the accepted artifact is untouched and the staged output
is discarded or fixed and re-validated.

This pattern is declared via the conditional "Regeneration/refresh safety"
readiness-gate line in the workbook/runbook templates. If a run does not
regenerate any accepted output, record `not_applicable` for that line.

## 2.12 Behavior-Parity Check for Refactors and Regenerations

When a workbook **refactors** an artifact (script, config, pipeline doc) or
**regenerates** a deliverable that **must preserve behavior**, define and
record a parity check against an accepted baseline before treating the
refactor/regeneration as complete.

A parity check compares the new/regenerated artifact's observable behavior or
output against the accepted baseline -- for example: identical CLI flags and
exit codes, equivalent config-resolved values, matching row/feature counts, or
no unexpected diff in a generated report beyond the intended change.

Record:

- the baseline reference (path, commit, or prior accepted output),
- the parity dimension(s) checked,
- the result (`pass`/`fail`/`not_applicable` with rationale).

This check is co-located with the Regeneration & Refresh Safety pattern
(§2.11) -- both are declared via conditional readiness-gate lines and may be
satisfied together for the same change. If the refactor/regeneration is not
behavior-preserving by design (for example, an intentional behavior change),
record `not_applicable` with a one-line rationale referencing the approved
scope that authorizes the behavior change.

## 2.13 Reuse-First Capability Check (Thrift Check Extension)

Before authoring a new durable script, tool, or automation capability, check
whether an existing canonical capability already does (or nearly does) the
job.

- Search for an existing canonical script/tool/module that covers the need
  (for example under `00_Admin/scripts/`, shared library modules, or other
  canonical capability locations referenced by `AGENTS.md`).
- If a canonical capability exists and fits, reuse or extend it instead of
  forking.
- If forking or duplicating is genuinely necessary (for example, a
  governed-repo-local variant with different dependencies), record the
  rationale and log a consolidation follow-on (future-work entry or workbook
  task) so the duplication does not silently persist.

This extends the existing optional Thrift Check (which covers reusing
guides/templates) to runtime **code capabilities**. It directly mitigates
template/capability drift -- the meta-risk of repeatedly drafting similar
scripts from scratch instead of converging on one canonical implementation.

## 2.14 First-Run Semantics

Trigger: the first reliable execution attempt of a lane configuration (not the first task in a
session).

- The objective is controlled learning with audit evidence, not maximum throughput.
- Unknowns found during the run go into the defect log (2.16) and become explicit follow-on
  controls.
- The run's output should stabilize into ordinary use of the workbook template, or escalate its
  blocked conditions explicitly.

## 2.15 Hotfix and Recovery Loop

Trigger: an unexpected failure or output mismatch during a first run.

- Capture the failure evidence, apply the minimal fix, and rerun the failed step only.
- Exit when the step passes or the blocker is escalated.

## 2.16 Defect Log

Trigger: a first run records defects. Keep the log in the workbook's Execution Notes:

| Defect ID | Step | Symptom | Root Cause | Fix | Status |
| --- | --- | --- | --- | --- | --- |

## 2.17 Seed Capture Log

Trigger: a first run surfaces follow-on ideas. Keep the log in the workbook's Execution Notes:

| Seed ID | Observation | Proposed Scope | Disposition |
| --- | --- | --- | --- |

## 3) Naming and file layout

- Name files `wb_<topic>_<phase>.md` (e.g., `wb_gis_data_source_discovery_combined_final.md`).
- Keep workbooks in `90_Sandbox/ai_workbooks/`; reference other repo paths explicitly.

## 3.1) Workbundles and companion artifacts

A Workbundle is a transient folder that groups a workbook with any companion artifacts required for execution.

- Folder pattern: `wb_<workbook_id>_<YYYY-MM-DD>/`.
- Place a program-owned, sequence-governed workbundle as a direct child of
  `90_Sandbox/ai_workbooks/work_program_<program_id>/`; do not add an
  intermediate container directory.
- Keep standalone or operational workbundles at
  `90_Sandbox/ai_workbooks/wb_<workbook_id>_<YYYY-MM-DD>/` when they have
  independent sequencing and status, even if a Workprogram exists.
- The workbook file MAY live in the workbundle or be referenced from the workbundle README.
- Companion artifacts are allowed only when execution needs supporting material (notes, draft guides, comparisons,
  scratch analyses).

- For each companion artifact, declare intent at creation time:
- `lifecycle: transient` means it MUST be routed to `99_Trash/` after execution.
- `lifecycle: promote` means it MUST be mirrored to its permanent repo location during execution.
- Use the companion front matter fields defined in `00_Admin/guides/ai_operations/guide_workflows.md`.

Workbundles are only used when the workbook depends on companion artifacts; otherwise a standalone workbook file is
preferred.

Sequencing: a bundle README holds its own order and batches; a workprogram's execution spine
holds sequence and gate authority. No separate queue file is kept.

Frontmatter self-check (required before marking "done"):

- [ ] Required fields present (title, id, status, version, created, updated,
      owner, ai_role, authority_level, description)
- [ ] Orchestration routing fields present (`execution_topology`,
      `activated_lanes`, `delegation_policy`, `convergence_profile`; plus
      `parallel_coordination_id` when needed)
- [ ] Frontmatter matches repo conventions (status values, date formats, LF endings)

Registry tables MUST use full, copy-pasteable paths so agents can locate artifacts without guessing.

Parallel work metadata (front matter):

- `execution_mode`: `sequential`, `parallel_safe`, or `parallel_with_locks`
- `depends_on`: list of workbook ids that must complete first
- `shared_files`: list of high-contention files (or empty list)
- `lock_scope`: `none`, `file`, or `section`

Use these fields to express preference and coordination guidance, not hard enforcement unless a validator rule is
enabled.

### Execution Topology Routing Fields

Use these frontmatter fields for early execution classification before a reader
enters the full workbook body:

```yaml
execution_topology: single_agent | multi_agent | hybrid
activated_lanes:
  - Coordinator
  - Executor
  - Reviewer
delegation_policy: none | explicit_only | coordinator_judgment | conditional | proactive_allowed
convergence_profile: iterative_convergence_minimal | iterative_convergence_standard
parallel_coordination_id: <string-or-omit>
```

Rules:

- `execution_topology` declares whether the run stays in one lead agent,
  explicitly uses subagents, or mixes both patterns. It is an initial routing
  value for cold-start parsing, not an operating-policy preference; where a
  schema requires a value, `single_agent` is the cheap initialization.
- `activated_lanes` declares only the canonical lanes actually participating in
  this run. It is not an inventory of every lane ai_ops knows about.
- `delegation_policy` describes how child work may be spawned. It is not a
  permission override. Under `coordinator_judgment` the lead decides per task
  whether local work or a bounded sidecar has the better net benefit; neither
  single-agent nor multi-agent execution is normatively preferred.
- `convergence_profile` names the review/rework loop posture for the lane.
- `parallel_coordination_id` is conditional. Use it only when sibling active
  artifacts may run concurrently and need a shared coordination identifier.

Canonical lanes:

- `Coordinator`
- `Planner`
- `Researcher`
- `Executor`
- `Builder`
- `Reviewer`
- `Linter`
- `Closer`

Baseline lane sequence:

- Use `Coordinator -> Executor -> Reviewer` unless the task shape clearly
  requires additional lanes. This is a lane baseline, not a topology
  preference; `delegation_policy` governs whether any lane is delegated.

### `role_assignments` (optional; compatibility field)

Declares per-role model tier overrides for compatibility while the
canonical lane model is being promoted. When present, it allows a workbook to
specify different model tiers for the broad compatibility keys
(`coordinator`, `executor`, `validator`, `builder`). All fields are optional;
absent fields inherit `model_profile`.

```yaml
role_assignments_values: low | medium | high
role_assignments:
  coordinator: medium   # orchestrates; plans and manages handoffs
  executor: medium      # executes current workbook steps (most common field to set)
  validator: high       # evaluates outputs; use high for quality-critical crosscheck
  builder: low          # writes/edits tools and configs; usually lightweight
```

**Common pattern:** Set `executor: medium` and `validator: high` to enable
Elevated Crosscheck while `activated_lanes` expresses the richer canonical lane
path.

| Field | Type | Description |
| --- | --- | --- |
| `role_assignments` | optional object | Per-role compatibility overrides (`low`/`medium`/`high`) for deprecated broad-role keys |

### Delegation Intent Markers (conditional)

When a workbook or canonical template needs to express delegated execution
intent, keep the syntax surface-agnostic.

Use this pattern on delegated steps:

```markdown
- [ ] 1.2 Map current state **[Agent: Researcher | medium]**
      Delegation Brief: Return findings only, include file references, and do not edit files.
```

Rules:

- Use canonical lane names such as `Planner`, `Researcher`, `Executor`,
  `Builder`, `Reviewer`, `Linter`, and `Closer`.
- Keep model tiers to `low`, `medium`, or `high`.
- Add a one-line `Delegation Brief:` directly below the delegated step so the
  task objective, boundaries, and expected output shape travel with the step.
- The brief names the canonical tool or script the lane is expected to use, or
  states that no canonical capability covers the need (see the Reuse-First
  Capability Check). This prevents a delegated lane from reimplementing an
  existing tool with divergent semantics. It introduces no second tool registry
  or wrapper policy.
- If the delegated step writes, the brief declares a single `write_target`
  path, and a `merge_owner` when overlap with another lane is unavoidable.
- Do not embed provider-specific runtime vocabulary in canonical templates or
  workbook guidance.
- Put surface-specific delegation recipes in skills, governed-repo runbooks,
  or runtime-local artifacts instead of canonical templates.

### Execution Topology Contract (material delegation only)

When delegation is write-capable, shared-state, authority-sensitive, long-running,
or independently resumable, place this section after `## Approvals and Decisions`
and before `## Ordered Execution Queue`. Omit it for non-material delegation.

Template:

```yaml
execution_topology_contract:
  lead_lane: Coordinator
  task_brief: "<one-line mission for the lead lane>"
  spawn_criteria:
    - "<when delegation is justified>"
  do_not_delegate_when:
    - "<when the lead must retain the work>"
  required_context_pack:
    must_read:
      - "<artifact>"
    may_consult:
      - "<artifact>"
  permission_envelope:
    delegated_default: "<read-only findings support|...>"
    lead_agent: "<final integration and authority-surface writes>"
  tool_surface:
    delegated_allowed:
      - "<tool category>"
    delegated_disallowed:
      - "<tool category>"
  skill_surface:
    delegated_allowed:
      - "<skill>"
  lane_return_contracts:
    Reviewer: "<expected return shape>"
  standard_loopbacks:
    - "Reviewer -> Executor"
  escalation_loopbacks:
    - "Any ambiguity -> Requestor"
  write_target: "<single path a delegated write may touch>"
  merge_owner: "<one named lane, only when overlap is unavoidable>"
```

Rules:

- Frontmatter handles early routing. The `execution_topology_contract` handles
  auditable task shaping.
- Books and runbooks are the authoritative home for the full contract.
  Spines should carry only the coordination summary and references to
  child execution artifacts.
- Selective-subagent rule: use subagents only for bounded sidecar tasks where
  delegation is actually efficient.
- Keep sequencing, architecture judgment, final integration, and authority-
  surface review in the lead lane.

### `model_profile` Usage

`model_profile` declares the AI model tier for the workbook or runbook.

- **In templates**: use tier-only descriptors (e.g., `"high"`,
  `"reasoning:high | standard:medium"`). Templates are provider-agnostic.
- **In active workbooks and runbooks**: provider-specific names are allowed
  (e.g., `"claude-sonnet-4.6:high"`).
- **In specs and guides**: document both levels; abstract tiers for templates,
  concrete names for artifact examples.

When loading a workbook for cold-start execution, read both `model_profile`
(tier) and `role_assignments` (per-role overrides) from frontmatter to
determine the correct execution tier for each role.

### Execution Lane Semantics (CSCC Lanes)

When a CSCC agent executes a workbook, lane labels are functional execution
lanes, not personality labels:

- `Coordinator`: sets scope, sequencing, approvals, and handoffs.
- `Planner`: converts approved scope into executable task sequencing.
- `Researcher`: gathers bounded discovery findings and evidence.
- `Executor`: performs workbook tasks and records evidence.
- `Builder`: performs tool/config/script implementation when needed.
- `Reviewer`: evaluates outputs, decisions, and governance fit.
- `Linter`: performs mechanical validation and reports evidence-backed defects.
- `Closer`: finalizes completion and closeout readiness.

Compatibility:

- `Coordinator`, `Executor`, `Builder`, and `Validator` remain the compatibility
  keys for `role_assignments`.
- `activated_lanes` is the canonical lane declaration; `role_assignments` is a
  compatibility-only tier override and must not invent lanes or lower Level-4
  handling.
- Profile labels (`ai-ops-planner`, `ai-ops-reviewer`, `ai-ops-closer`, etc.)
  are derivative subagent presets, generated by `/profiles`
  (`00_Admin/scripts/regenerate_profiles.py`) from
  `.ai_ops/local/profiles/active_crew.yaml`. They do not replace canonical
  lanes -- they are one way to execute a lane's work when a task is
  delegated (see AGENTS.md's Subagent Routing section for when to use one).
  Each preset carries a fixed `model`, preloaded `skills`, and a `tools`/
  `permissionMode` envelope already tuned for that lane's risk profile:

  | Lane | Profile | Model | Preloaded skills |
  | --- | --- | --- | --- |
  | Coordinator | *(none -- lead lane, no worker profile)* | -- | -- |
  | Planner | `ai-ops-planner` | sonnet | `work`, `bootstrap`, `work_status` |
  | Executor | `ai-ops-executor` | sonnet | `work`, `scratchpad`, `customize` |
  | Builder | `ai-ops-builder` | sonnet | `work`, `customize` |
  | Reviewer | `ai-ops-reviewer` | opus | `crosscheck`, `health` |
  | Researcher | `ai-ops-researcher` | sonnet | `work` |
  | Linter | `ai-ops-linter` | haiku (background) | `lint` |
  | Closer | `ai-ops-closer` | sonnet | `closeout`, `harvest` |

  Availability of these custom subagent types depends on the launch
  environment's own discovery of repo-local `.claude/agents/` definitions. The
  legacy workspace-scope agent writer is disabled because it lacks a
  source-bound preview token; if the session cannot discover the repo-local
  definitions, apply the profile's envelope manually rather than assuming it
  is reachable by name.

### CSCC Context Contract (Workbook Execution)

Before executing workbook tasks, confirm these context artifacts are loaded and path-valid:

- active workbook file (`wb_*.md`);
- parent workbundle `README.md` (when workbook is bundled);
- program authority artifacts when present (`execution_spine.md`, `spec_<program_id>.md`, `workbooks_registry.md`);
- active compacted context location (workbundle/program README, or workbook body when standalone);
- `.ai_ops/local/work_state.yaml` active artifact entry for the current run context.

If any required context artifact is missing, execution MUST stop until context is restored.

Before executing workbook tasks, confirm the near-top orchestration fields are
loaded in addition to the context artifacts above:

- frontmatter routing fields:
  `execution_topology`, `activated_lanes`, `delegation_policy`,
  `convergence_profile`
- if the Trigger Table's material-delegation condition fires, the
  `execution_topology_contract` section in the workbook body

For single-agent or otherwise non-material delegation, the frontmatter fields
are the contract and the expanded section is omitted. If the material-delegation
condition fires and the expanded section is missing or malformed, execution MUST
stop until the workbook is corrected. The structure rule and this guide use the
same condition; VS024 validates the frontmatter routing vocabulary and required
values, while reviewers still check the expanded body contract.

If the workbook is in a workbundle, add a "Parallel Work Guidance" section to the workbundle README with a one-line
summary (e.g., "WB-02 and WB-04 may run in parallel; WB-03 must follow WB-01").

Compacted Context placement: the workbundle README is the canonical handoff record. If there is no workbundle or
workprogram, the workbook MUST include a compacted context section for handoff continuity. Treat compacted context
as persistent domain memory tied to the workbook; update it when decisions, scope, or constraints change.

Older workprograms may use `wp_<program_id>_<YYYY-MM-DD>/`.
New workprograms should use `work_program_<program_id>/` per
`00_Admin/guides/ai_operations/guide_workflows.md`. Workbundles should use the
canonical `wb_` prefix.

## 3.2) Procedural Workbooks

Procedural workbooks are single-run, step-by-step sequences with preconditions, postconditions, and validation gates.
They are workbook artifacts (not runbooks) and MUST live inside a workbundle rather than the sandbox root. Reusable
procedures are runbooks; single-run procedures are workbooks.

Example:

- Procedural workbook: "Execute GIS layer QC sequence" (step-by-step checks, pre/postconditions).
- Execution workbook: "Apply approved governance updates" (bounded edits with requestor review gate).

## 3.3) Work Summary Pattern

When a workbundle is complete, add `work_summary.md` at the workbundle root with:

- Scope completed (bullet list)
- Files touched (paths)
- Validation results
- Open risks or follow-ups
- Links to log entries or decisions (if applicable)

Template:

- `01_Resources/templates/workflows/work_summary_template.md`

## 3.4) Task Count Guidance

Workbook complexity thresholds:

- **1-14 tasks**: Single workbook, flat task list. No phases needed.
- **15-24 tasks**: Consider organizing into execution phases (the skeleton's Ordered Execution Queue).
- **25+ tasks**: Split into multiple workbooks grouped in a workbundle; use a workprogram when coordinating
  multiple workbundles.

These are guidelines, not hard rules. A workbook with 20 simple tasks may not need phases, while one with
12 complex tasks may benefit from phasing.

## 3.5) Workspace-Root Shared Artifact Classification

Treat these as workspace-root shared artifacts when touched:

- `.agents/`
- `.claude/`
- `.codex/`

Rules:

- Do not classify these as repo-canonical by default.
- Prefer patching canonical source/generator surfaces first.
- If direct workspace edits are required, record sync intent and owner in the
  active workbook.
- For governed repos, keep ai_ops governance references repo-relative
  (`../ai_ops/...`) and avoid machine-local absolute paths.

## 4) Authoring in Chat

- Emit one fenced block per file with a language hint (e.g., ```markdown).
- Include the intended path as an HTML comment on the first line inside the fence.
- Keep content lint-safe (blank lines, single H1, ASCII separators).

## 5) Minimal Scaffold

The scaffold is `01_Resources/templates/workflows/wb_template_generic.md`; copy it and fill its cues.

## 6) When adding new workbooks

- Cross-link to related workbooks and guides.
- Note required scripts or validators so execution passes without ad-hoc cleanup.
- Keep source content aligned to `.markdownlint.json`; if a rule must be disabled, explain why in the workbook.
- If the request is ambiguous, follow the Request Clarification Gate in `CONTRIBUTING.md` and
  `00_Admin/guides/ai_operations/guide_workflows.md` before drafting.
- If you add a new canonical guide/spec/runbook, update the corresponding index README in the same execution.

## 7) Required References and Deprecation

When authoring or updating a workbook, include `related_refs` in front matter for any applicable guides/specs:

| Topic                | Guide                                                                              |
| :------------------- | :--------------------------------------------------------------------------------- |
| Markdown formatting  | `00_Admin/guides/authoring/guide_markdown_authoring.md`                            |
| YAML front matter    | `00_Admin/guides/authoring/guide_yaml_authoring.md`                                |
| Naming conventions   | `00_Admin/guides/architecture/guide_naming_conventions.md`                         |
| Repository structure | `00_Admin/guides/architecture/guide_repository_structure.md`                       |
| AI Ops Stack         | `00_Admin/guides/ai_operations/guide_ai_operations_stack.md`                       |
| Vocabulary           | `00_Admin/guides/ai_operations/guide_ai_ops_vocabulary.md`                         |

If a workbook deprecates or supersedes files, it MUST:

- Mark the old file `status: deprecated` and point to the replacement.
- Archive the full content (or move to `99_Trash` if appropriate) and leave a stub at the original path.
- Update any internal references to the canonical path.

After execution and verified completion, sandbox workbooks and their associated sandbox artifacts MUST be moved from
`90_Sandbox/` to `99_Trash/` unless explicitly retained by a follow-up workbook.

Before moving a completed workbook to `99_Trash/`, log its Future Work items in
`00_Admin/backlog/future_work_registry.yaml`.

If a handoff is expected, include a `compacted_context` block in the Future Work registry entry for the next agent.

Workbook decisions and run logs:

- Workbook-level decisions are short-lived and may remain only in the workbook.
- Repo-level decisions (cross-cutting governance) MUST be promoted to `00_Admin/decisions/` or
  `00_Admin/reports/` as appropriate (for example, `00_Admin/decisions/decision_ledger.md`).

- After execution, add a concise run entry to `00_Admin/logs/log_workbook_run.md` referencing the workbook and any
  promoted decisions.

## 8) Execution-Local Enforcement Model

This guide defines authoring intent and structure. Execution mechanics are
enforced downstream in workflow and template surfaces to reduce read-hop burden.

Use this split:

- Upstream (this guide): naming, artifact boundaries, workbook qualification.
- Downstream (workflows/templates): pre-execution gates, validation sequence,
  selfcheck loops, and crosscheck readiness checks.

| Requirement | Enforcement Surface |
| --- | --- |
| workbook preflight sections | `01_Resources/templates/workflows/*.md` |
| execution gate order | `.ai_ops/workflows/work.md` + template execution blocks |
| selfcheck loop + evidence rules | templates (`K`/`J`) and workflow closeout checks |
| crosscheck readiness | template QA blocks + `.ai_ops/workflows/crosscheck.md` |
| validation commands | active workbook body (task-local) + `/closeout`/`/health` |

If a rule is repeated in both a guide and a template, keep normative contract
upstream and executable checklist downstream.

## 9) Verification Contract

Workbook authors MUST ensure every execution workbook includes:

- explicit pre-execution readiness gate,
- ordered execution queue,
- verification checklist,
- acceptance evidence capable of observing the claim it supports: a structural
  or existence check does not substantiate a semantic or output-appearance
  claim, and a claim about rendered or visual output requires evidence that can
  actually observe that output. This applies to acceptance claims only; it does
  not impose visual review on non-visual work,
- selfcheck results table,
- requestor review gate.
- initial-draft selfcheck evidence row (iteration `0`) when the workbook is new
  in the current execution lane.

Detailed command sequences, smoke-pass choreography, and retry loops belong in
the workbook template and command workflow artifacts, not repeated prose here.

When a workbook uses a draft bundle for promotion, `DRAFT_INDEX.md` MUST include
section-level delta precision:

- `key_edits`: explicit adds/edits/removals by section heading;
- `reviewed_no_change`: rationale when a file was reviewed and intentionally
  left unchanged.

## 10) Concise Workbook Authoring

The template's fill cues bound each section: prefer targeted deltas over full-file
replacements, write per-resume blocks instead of narration, and cite evidence by path instead of
pasting it.

## 12) Between-Workbook Transition

For multi-workbook workbundles:

- update compacted context/checkpoint status,
- confirm next workbook and shared-file locks,
- archive transient artifacts once migrated into durable logs.

## 12.1) Handoff Artifact Pattern

A **Handoff Artifact** is a thin, purpose-built markdown or YAML file that carries
execution state across a lane boundary or agent handoff without requiring the next
agent to re-read all state surfaces.

**Axis:** Meta (shared context infrastructure, same axis as Compacted Context).

**Purpose:**
Reduce cold-start overhead at phase or agent boundaries by providing a single,
pre-digested context object that covers: what just completed, what is next, what
constraints carry forward, and what is still open.

**When to use:**

- Coordinator-to-Executor phase handoff within a multi-phase workbook.
- Workbundle closeout hand-off to a follow-on workbundle or workprogram.
- Any lane transition where the next agent would otherwise need to read 3+
  state surfaces to reconstruct context.

**Minimal content (required fields):**

```yaml
handoff:
  source_artifact: <workbook_id or workbundle_id>
  destination_lane: <lane name>
  status_summary: <one-sentence completed-state description>
  carry_forward:
    constraints: []          # authority limits, L4 gates, etc.
    blocking_issues: []      # anything still unresolved
  open_items: []             # deferred tasks or pending decisions
  next_step:
    goal: <one-sentence goal for the next lane>
    entry_point: <workbook file path or phase reference>
```

Optional fields: `validation_commands`, `references` (paths), `notes`.

**File naming convention:**

```text
handoff_<source_id>_<YYYY-MM-DD>.md
```

Example: `handoff_wb_governance_ops_01_wb01_2026-03-25.md`

Place in the workbundle root alongside the workbook and README.

**Lifecycle:** Handoff artifacts are `lifecycle: transient`. Route to `99_Trash/`
after the destination lane has acknowledged receipt and begun execution.

Template: `01_Resources/templates/documents/handoff_template.md`

## 12.2) Crosscheck-to-Execution Handoff Format

After a crosscheck completes, findings must be triaged before the next execution
lane begins. Use the **Crosscheck-to-Execution Handoff Table** to translate each
finding into an explicit disposition:

```markdown
## Crosscheck Handoff — <target_id> (<YYYY-MM-DD>)

| Finding ID | Summary | Disposition | Assigned Lane | Target File | Blocking? |
| --- | --- | --- | --- | --- | --- |
| F-01 | <short finding summary> | patch_now | Executor | path/to/file.md | yes |
| F-02 | <short finding summary> | proposal_seed | Coordinator | future_work_registry.yaml | no |
| F-03 | <short finding summary> | follow_on_workbook | Coordinator | (new workbook) | no |
```

**Disposition values:**

- `patch_now` — in-scope, actionable in the current execution lane. Defect and
  governance findings block when required by the review gate. Correct records
  once without reopening substantive review unless the gate or claim changes.
- `proposal_seed` — good idea but not yet authorized; log in future_work_registry.yaml
  and close without action.
- `follow_on_workbook` — requires its own workbook/workbundle; create a FW entry or
  a draft workbook before closing.

**Blocking column:** `yes` means the current workbook's Crosscheck Stop Marker
remains unchecked until this finding is resolved or explicitly deferred with
requestor approval.

**Placement options:**

1. Inline in the workbook's `## Crosscheck Stop Marker` section (preferred for
   small finding sets — 1 to 4 findings).
2. As a standalone `handoff_crosscheck_<target>_<date>.md` in the workbundle root
   (preferred for 5+ findings or when findings span multiple workbooks).

**Lifecycle:** Crosscheck handoff tables are `lifecycle: transient`. Once all
`patch_now` items are resolved and `proposal_seed`/`follow_on_workbook` items
are logged, the table may be archived with the workbundle.

### Accepted Finding Destination Contract

Every accepted or high-priority finding must name one destination type:
`canonical_doc`, `template`, `validator`, `config`, `script`, `backlog`, or
`no_action_with_reason`. The record must include the target path and verified
placement evidence, or an explicit no-action rationale. A finding retained only
as workbook prose is not actualized.

### Operator Decision Completeness

Operator decision records require decision, rationale, actor, and date. Empty
decision or actor fields remain `pending` and block convergence and
closeout. A missing date or rationale on an authorized decision is a record
correction; repair it without reopening substantive review. Authority PDRs remain governed by
`00_Admin/specs/spec_policy_decision_record.md`; this rule also applies to
non-authority operational decisions.

### Iterative Quality Loops

Workbooks with repeated review, adjudication or quality loops instantiate
`01_Resources/templates/workflows/quality_loop_convergence_template.md` (the loop-control
contract: profile, cap, tiers, budget, residuals and operator sign-off). The rules live in
`.ai_ops/workflows/crosscheck.md` "Loop Control".

## 12.3) State Surfaces — Required vs Optional by Tier

This section is **normative**. It defines which state surfaces agents MUST maintain
and which are optional for each workbook/workbundle/workprogram tier.

**Definition — State Surface:** Any file that records execution state for an active
artifact. Includes workbook frontmatter (version, status), workbundle/program README
Status table, `work_state.yaml` active artifacts entry, and harvest/plan docs.

### Required and Optional Surfaces by Tier

| Tier | Required Surfaces | Optional Surfaces |
| --- | --- | --- |
| Solitary workbook (no workbundle) | workbook frontmatter (`version`, `status`); `.ai_ops/local/work_state.yaml` entry | harvest doc; plan doc |
| Workbundle — single workbook | workbook frontmatter; bundle README Status checklist; `work_state.yaml` entry | harvest doc |
| Workbundle — two or more workbooks | each workbook frontmatter; bundle README Status checklist; `work_state.yaml` entry | plan doc; harvest doc |
| Workprogram | each workbook frontmatter; execution spine; program README Status checklist; `work_state.yaml` entry | per-bundle docs; harvest doc |

### Normative Rules

- Agents MUST update required surfaces when a **material** change occurs:
  disposition, next owner, next required gate, scope, or an actionable
  validation finding. A phase transition that changes none of those -- for
  example an internal Executor-to-Reviewer shift inside one agent's own
  context -- requires no update. This matches the event-driven rule in
  `AGENTS.md` Context Management; do not reintroduce a per-transition cadence.
  Optional surfaces MAY be updated at agent discretion.
- Required surfaces are the minimum signal set for resumption and crosscheck. Omitting
  them creates context gaps that increase cold-start overhead.
- `work_state.yaml` is always required because it is the single canonical active-artifact
  index. Update it on activation, on status change, and on closeout; `/closeout` runs
  `update_artifact_status.py --check` and then `--remove` for the published entry. Status values
  are the five in `policy_status_values.md`, and notes are capped at 300 characters.
- The bundle README Status checklist is required for all workbundle tiers because it provides
  the operator at-a-glance view without reading individual workbooks. It is a human-facing
  handoff surface, not a second machine state store; `work_state.yaml` remains the
  machine-authoritative active-artifact index.
- `00_Admin/scripts/update_artifact_status.py --id <artifact_id> --status <status>
  [--note "<text>"]` updates the `work_state.yaml` entry only (use `--dry-run` to preview);
  update the bundle README Status checklist by hand in the same material handoff pass.
  Automatic README synchronization is intentionally not part of the script contract.
  `--remove` deletes an exact-ID entry only when its status is `completed` or `deprecated`;
  closeout sets that status after the final receipt. `--check` reports off-policy statuses,
  over-cap notes and duplicate IDs without writing. A machine parity validator is not implied by this
  contract and would require separate approval.
- Harvest docs and plan docs are optional because they are supplementary artifacts —
  their absence does not block resumption.

### Update Cadence

Required surfaces MUST be updated at these material triggers:

1. Workbook/workbundle activated (status: planned → active)
2. Phase completion **that changes disposition, next owner, or the next
   required gate** — a phase whose completion changes none of those needs no
   update
3. Scope change or new dependency discovered
4. An actionable validation finding (a result requiring action)
5. Completion / closeout (status: active → completed)

Optional surfaces SHOULD be updated at the same triggers when they exist.

### Relationship to Handoff Artifact Pattern

The Handoff Artifact (§12.1) is a transient supplement to required surfaces — it does
not replace them. When a handoff artifact is used, the required surfaces MUST still be
updated before the handoff file is written.

See also: `spec_workbundle_dependency_tracking.md` (affects/depends_on contract).

## 12.4) Delegated Lane Interruption Recovery

This section is **normative**. It defines the recovery protocol when a delegated
execution lane is interrupted before completing all phases.

### Definition

An **interruption** is any of the following events that halt a delegated lane
mid-execution:

- Agent timeout (context window exhaustion or session hard limit reached)
- User kill signal (explicit abort or task cancellation)
- Infrastructure failure (tool error, network loss, or environment crash mid-phase)

Normal phase completion is not an interruption. Graceful stop-gate pauses
(ambiguity gates, operator escalations) are not interruptions.

### Checkpoint Surface

The **Ordered Execution Queue** checkbox state is the canonical checkpoint. No
separate checkpoint file is needed.

- The last completed `[x]` item marks the safe resume point.
- The resuming agent reads the workbook to identify the last checked item and
  continues from the next unchecked item.
- If no items are checked, the lane resumes from Phase 0.

### Recovery Authority

No re-authorization is required for a restart after interruption. The original
delegation scope, authority level, and workbook design decisions apply unchanged
to the resumed or restarted lane. The resuming agent does not need a new dispatch
from the Coordinator unless the scope has changed.

### Merge Behavior

If partial output exists (a file was partially written before interruption), the
resuming agent **must read the current file state before writing**. Do not assume
a clean slate. The read-before-write requirement prevents duplication or overwrite
of partial progress. If the partial state is corrupt or ambiguous, the agent must
stop and surface the ambiguity rather than silently overwriting.

### Out of Scope

This protocol covers execution-lane recovery only. The following are engineering
concerns and are explicitly out of scope:

- Retries for external API failures or rate limits
- CI/CD flakiness or transient test failures
- Network connectivity errors

Those failure modes have their own operational procedures and are not governed
by this workbook recovery protocol.

## 13) Pre-Flight Checklist: Do I Need a Workbook?

Before starting work, ask:

- [ ] Are there 6+ file operations?
- [ ] Do changes affect 3+ directories?
- [ ] Is this multi-step work that could need resumption?
- [ ] Could this fail partway requiring rollback?
- [ ] Might someone ask "what is the status?"
- [ ] Did my analysis produce action items?
- [ ] Do changes span multiple artifact types?
- [ ] Are there cross-module or cross-layer changes?

If any box is checked, create a workbook.

If fewer than 6 operations in the same directory, confirm with the decision tree in CONTRIBUTING.md.

## 14) Work Proposals vs Execution Workbooks

Work Proposals are governance-only artifacts for Level 4 changes.

- Use Work Proposals to document scope, rationale, and approvals.
- Use Execution Workbooks to perform the approved edits.
- Do not execute a Work Proposal directly.

Location:

- Work Proposals live inside their Workbundle or Workprogram folder.
- Use `status: stub` while pending approval.
- Move proposals to `99_Trash/` with the rest of the workbundle artifacts after execution.

Pattern:

1. Draft Work Proposal in the workbundle/program folder.
2. Obtain human approval.
3. Draft Execution Workbook referencing the approved proposal.
4. Execute the workbook and log the run.

Level 4 changes MUST start with a Work Proposal and execution workbooks MUST reference the approved proposal. Use
`work_proposal_*.md` naming and keep proposals inside the workbundle or workprogram folder.

Approval details MUST be recorded in both the Work Proposal and the execution workbook.

Work Proposal sync rule: The governing work proposal MUST be kept in sync with execution
state. Update the proposal when approval is granted, when execution begins (record execution
start and executing agent), and when execution completes (record final status and scope
summary). A proposal that diverges from actual execution state is a governance gap.

Reference: `00_Admin/guides/ai_operations/guide_work_proposals.md`.

Terminology guardrail: use **work proposal** (not "implementation plan") for Level 4 governance changes.

### Proposal Necessity Threshold

Use this threshold before creating a work proposal:

- **Required**:
  - Level 4 scope touching canonical governance surfaces
    (`00_Admin/policies/**`, `00_Admin/specs/**`, `.ai_ops/workflows/**`,
    `00_Admin/configs/**`, `AGENTS.md`, `CONTRIBUTING.md`).
- **Usually not required**:
  - Level 3 workbook/template/guidance updates already approved inside an
    active workbook lane.
- **Not required**:
  - sandbox-only evidence artifacts and transient notes.

If uncertain, record a `proposal_seed` disposition and request requestor
confirmation before execution.

## 15) Pre-Review for New Artifact Types

If an artifact type does not have a guide/spec/template, use a pre-review step:

1. Draft the new artifact as a companion file inside the workbundle.
2. Reference any closest guides/specs/templates that exist.
3. Ask for review/approval before promotion to `00_Admin/`.
4. Promote the approved draft to its canonical location.

This avoids implicit interpretation when creating new artifact types.

## 16) Execution Models for Multi-Phase Workbundles

Single-agent execution (recommended):

- Read Phase 1 as the authoritative change definition
- Execute Phase 2 steps using Phase 1 content
- Update execution log as you go

Multi-agent handoff (when needed):

- Agent A reviews Phase 1 and documents adjustments
- Agent B executes Phase 2 using Phase 1 outputs
- Use workbundle README as the handoff checkpoint

Phase 1 is definitional and does not require separate execution unless changes are needed.

## 17) Handoff Payload

When work moves between lanes or agents, include a compacted context block per
`00_Admin/guides/ai_operations/guide_ai_operations_stack.md`. Treat compacted context as persistent domain memory
for the workbook (keep it current, not exhaustive). For Level 4 work, the handoff MUST include:

- `proposal_id`
- `target_files`
- `status_checksum`
- `validation_commands`

## 18) Workbundle Status vs Phase Status

Workbundle status reflects orchestration readiness. Phase status reflects
completion of each phase. A workbundle can be active while Phase 1 is stub and
Phase 2 is active. This is expected for multi-phase workbundles. Both use the five values in
`policy_status_values.md`.

## 19) Verification Command Guidance

Verification commands are examples. If tooling or output differs, use equivalent checks and document the substitution.
The intent is to verify presence, correctness, and link integrity, not to enforce a specific regex pattern.

## Appendix A: Anti-Patterns

> Decision: Kept inline (WB-03b). Extraction would add a new file and cross-reference overhead; these examples
> are directly contextual to workbook authoring.

### Anti-Pattern 1: Implementation Without Workbook

Wrong:

```text

I found 35 issues in the audit. Here are PowerShell commands to fix them:

mv file1.md file2.md
mv file3.md file4.md
... (30 more commands)

```text

Right:

```

I completed the audit and identified 35 issues (report in outputs/).

Based on repository patterns, I recommend creating a workbook:

- ID: wb_repo_consistency_remediation_01
- Scope: Address 8 critical issues from audit
- Authority: File renames, moves per audit recommendations
- Inputs: audit_report_2026-01-12.md
- Preconditions: Clean working dir, backup branch

Should I draft this workbook?

```text

### Anti-Pattern 2: Skipping Verification

Wrong: "Changes applied successfully!"

Right:

```

Step 3 completed. Verification:

- Files renamed: [list with old->new names]
- Cross-references updated: [list of files updated]
- Tests passing: [output or link to results]
- Next step ready: [yes/no with blockers if any]

```text

### Anti-Pattern 3: Assuming Authority

Wrong: "I'll update all the policies to match the new standard..."

Right:

```

This change affects policies (Level 4 - governance). Requires human approval. Should I:

1. Document rationale in 90_Sandbox/
2. Create proposal for your review
3. Wait for approval before proceeding?

```text

### Anti-Pattern 4: Vague Scope

Wrong: "Fix the naming issues"

Right:

```

Scope: Standardize runbook references and update documentation

- Context: rb_is the canonical runbook prefix per guide_naming_conventions.md
- Changes: Update references in guides and documentation to use rb_ prefix
- Verification: No broken links, tests pass
- Out of scope: Renaming any existing rb_*.md files (covered by separate workbook if needed)

```text

### Anti-Pattern 5: Over-Documenting Workbundles

Wrong:

```

Workbundle Structure:
README.md (context)
wb_workbook_phase_01.md
wb_workbook_phase_02.md
CROSSCHECK_CHECKLIST.md
MANIFEST.md
LESSONS_LEARNED.md
HANDOFF_GUIDE.md

```text

This creates documentation bloat and breaks the portable coordination unit principle.

Right:

```

Workbundle Structure:
README.md (compacted context, all guidance in one place)
wb_workbook_phase_01.md (Phase 1)
wb_workbook_phase_02.md (Phase 2)

```text

Principle: Workbundles are suitcases. Keep them lean and portable (companion artifacts only when execution needs
them, section 3.1). If you need large replacement content, store it as a patch file inside the workbundle (companion
artifact).

Test: Could you zip this folder and hand it to someone as a runnable unit (with canonical references available)? If
yes, you have the right amount of documentation. If no, you have too much.

### Anti-Pattern 6: Inferring Architecture Over Explicit Requirements

Wrong:

```

I see that specs live in 00_Admin/specs/ as individual files with an index. I see that guides live in 00_Admin/guides/
as individual files with an index. Therefore, workbundles should follow the same pattern:

- Workbundle folder references external workbooks
- Workbooks stay in parent directory

```text

Then when told "make it a portable suitcase," ignore that explicit requirement because your inferred model says it
should be a reference container instead.

Right:

```

Explicit requirement: "portable suitcase"

This overrides any pattern inference. Move workbooks into the workbundle folder. If the pattern contradicts the
requirement, the requirement wins.

```text

Principle: Explicit requirements override pattern inference. Patterns describe common practice; requirements describe
this specific case. When they conflict, ask for clarification rather than choosing the pattern.

Test: Did someone give you an explicit instruction? If yes, that is your authority. Pattern inference is useful for
filling gaps, not for overriding explicit direction.
