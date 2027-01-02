---
title: Crosscheck Review - <subject>
version: 0.4.2
status: active
license: Apache-2.0
created: YYYY-MM-DD
owner: ai_ops
reviewer: <agent_name>
review_type: completion  # design | mid_execution | completion
provenance: reviewer_authored  # reviewer_authored | snapshot_bound | relay
scope: <one-line description of what is being reviewed>
review_direction: top-down  # top-down | bottom-up | hybrid
review_strictness: strict  # standard | strict
workbook_ref: <path/to/workbook.md>  # workbook under review; enables routing to scope/authority
authority_level: 3  # authority level of the reviewed artifact (0-4)
path_basis: workspace_root  # path anchor used in evidence refs: workspace_root | repo_root | relative
evidence_schema: path_line_or_command  # required evidence format: path:line OR command + key output
---

<!-- markdownlint-disable MD024 MD025 MD041 -->
# Crosscheck Review - <subject>

## AI-First Guidance

- Keep findings concise and actionable.
- Use severity ordering to reduce review time.
- Thrift is not minimalism. Thrift is efficiency -- the minimum cost to achieve
  the required outcome.
- **Checklists are mandatory gates.** Verify each item explicitly; mark pass or fail with evidence.
  Do not publish a review until every checklist item is verified.
- In `strict` reviews, every finding must cite evidence (`path:line` or command output snippet).
- Distinguish verified defects from improvement proposals.

## Executive Summary

<2-3 sentences summarizing overall assessment and key findings.>

## Review Context

- **Artifact(s) reviewed**: <paths or IDs>
- **Review type**: <design | mid_execution | completion>
- **Review direction**: <top-down | bottom-up | hybrid>
- **Review strictness**: <standard | strict>
- **Reviewer**: <agent name>
- **Date**: YYYY-MM-DD

## Evidence Ledger (Required)

Evidence schema: every finding citation must reference an entry in this ledger.
Acceptable forms: `path:line` (file evidence) or `command -> key output line` (command evidence).
Narrative-only evidence is not acceptable in `strict` reviews.

| Evidence ID | Type | Location/Command | Key Output |
| --- | --- | --- | --- |
| E-01 | file | `<path/to/file.md:42>` | `<observed content>` |
| E-02 | command | `<command>` | `<key line>` |

For an applicable review, record the first-consumer trace in one existing
evidence-ledger row and link supporting evidence from that row. Follow
`/crosscheck` for the trigger, required trace fields, blocking, history, and
non-applicability rules.

## CSCC (Cold-Start Capacity Constrained) Readiness Audit

| Check | Status | Evidence |
| --- | --- | --- |
| Cold-start read order explicit | pass/fail | E-xx |
| Manual gates are explicit | pass/fail | E-xx |
| Validation evidence machine-verifiable | pass/fail | E-xx |
| No hidden defaults for business parameters | pass/fail | E-xx |

## Source Control Traceability (Bottom-Up)

Use this section for `bottom-up` and `hybrid` reviews. Keep it concise.

### Changed Files Inventory

| File | Change Type | Authorized By | Track/Task |
| --- | --- | --- | --- |
| `<path/to/file.md>` | modified | `A3` | Track A |
| `<path/to/new.md>` | new | `B11` | Track B |
| `<path/to/untraced.md>` | modified | **UNTRACED** | -- |

### Traceability Summary

- Total files changed: N
- Traced to workbook tasks/scope: N
- Untraced changes: N
- Returning surface declared complete changed-files list: yes/no/not_applicable
- Unscoped changed-files sweep reconciled: yes/no/not_available

### Untraced Changes (Requires Justification)

1. `<path/to/file.md>` - Reason: <why change is acceptable or remediation needed>

### Returning Surface Changed-Files Declaration

| Surface/Return | Declared Complete List | Reconciled Against Sweep | Gaps |
| --- | --- | --- | --- |
| `<surface or return artifact>` | `<yes/no/not_applicable>` | `<yes/no/not_available>` | `<none or gap>` |

### Unresolved External Evidence

Use when a fetch, runtime check, or canonical validator is bound to another
surface.

| Item | Canonical Command/Endpoint | Current Surface | Owning Retry Surface | Substitute Run | Canonical Re-Validation Owed |
| --- | --- | --- | --- | --- | --- |
| `<item>` | `<command or endpoint>` | `<surface>` | `<surface>` | `<none or command + divergence>` | `<yes/no>` |

### VS025 Disposition (If Applicable)

- VS025 warnings found: N
- Disposition:
  - `<path>` - intentional | oversight - <short reason>

## Findings (Ordered by Severity)

Severity is `Blocker`, `Major`, `Minor` or `Low` (rules: `crosscheck.md` "Loop Control").
Class is `defect`, `governance` or `record`; Blocker and Major are reserved for the first two.
Every finding cites evidence (`E-xx`); a Blocker or Major also states a failure scenario.
If a severity has no findings, write "None." under it.

### Blocker and Major

#### <finding title>

- Severity: `<Blocker | Major>`
- Class: `<defect | governance>`
- <Description of the issue>
- Evidence: `E-xx`
- Failure scenario: <concrete input or state, then the wrong or unsafe result>
- Enforcement type: `<code_enforced | doc_only | process_gap>`
- Disposition: `<patch_now | proposal_seed | follow_on_workbook>`
- Fix: <Recommended resolution>

### Minor and Low (Non-Blocking)

#### <finding title>

- Severity: `<Minor | Low>`
- Class: `<defect | governance | record>`
- <Description>
- Evidence: `E-xx`
- Enforcement type: `<code_enforced | doc_only | process_gap>`
- Disposition: `<patch_now | proposal_seed | follow_on_workbook>`
- Fix: <Recommended resolution>

## Verified, Tried and Carried

- Tier and level: `<tier 1, loop n of cap | tier 2>`; reviewer model level `<level>`
- Delta mode: `<full | delta since round n>`; files or lanes re-reviewed: <list>
- Verified: <claims checked against live evidence, with `E-xx`>
- Tried and not settled: <checks attempted that did not conclude, and why>
- Accepted residuals carried in: <finding IDs from earlier rounds; not re-reviewed>

## Proposal vs Verified Guard

- Verified defects (must fix now): <count>
- Improvement proposals (not defects): <count>
- Speculative recommendations explicitly marked as proposal seeds: yes/no

## Accepted Finding Destination Matrix (Required)

| Finding | Priority | Disposition | Destination Type | Target Path / No-Action Rationale | Placement Verified |
| --- | --- | --- | --- | --- | --- |
| `<F-01>` | `<high/medium/low>` | `<patch_now/proposal_seed/follow_on_workbook>` | `<canonical_doc/template/validator/config/script/backlog/no_action_with_reason>` | `<path or rationale>` | `<yes/no>` |

High-priority or accepted findings require a verified destination. Prose-only
acknowledgement is not sufficient.

## Canonical Promotion Gate Coverage (Conditional)

| Named Runbook Gate | Workbook Evidence | Representative Content Sample | Status |
| --- | --- | --- | --- |
| `<gate name>` | `<path:line>` | `<path:line or sample description>` | `<pass/fail/not_applicable>` |

For Level 3+ promotion, list gates individually. Generic gate-coverage claims
are invalid when promoted content encodes judgment.

## Operator Decision Completeness

| Decision | Rationale | Actor | Date | Status |
| --- | --- | --- | --- | --- |
| `<decision>` | `<required rationale>` | `<operator>` | `<YYYY-MM-DD>` | `<accepted/rework/pending>` |

Empty decision or rationale fields remain pending and block convergence.

## Completed-Workbook Divergence Audit (Completion Reviews)

- Latest crosscheck verdict matches current outputs: yes/no
- Later review artifacts inspected: `<paths or none>`
- Later evidence overturns acceptance: yes/no
- Re-review required and completed: yes/no/not_applicable

## Scope Integrity

- <Confirm no scope drift beyond intended work>
- <Note any unintended side effects>

## Scope Verification (Bottom-Up)

- [ ] All changed files are accounted for in workbook scope
- [ ] No files outside declared `shared_files` were modified without justification
- [ ] New files are referenced in appropriate indexes/guides/runbooks
- [ ] No policy/spec changes occurred without required approval level
- [ ] Collateral edits are documented and minimal

## Repo Axis Compliance

### Clarity Pass (Cold-Start Read)

- [ ] A low-context reader can follow inputs, steps, and outputs without inference.
- [ ] Required files/templates are named with explicit paths.
- [ ] Ambiguous terms are clarified or linked.
- [ ] Mode differences (inside vs external) are explicit where applicable.

### Thrift Pass

- [ ] No bloat introduced (remove redundancy, tighten wording).
- [ ] Unnecessary additions identified and flagged.
- [ ] Execution scope is minimal (no processing of trash/archived items without cause).
- [ ] Internal cycle burden check: touched docs do not add avoidable read hops.
- [ ] Relocation check: moved content has explicit landing zone and valid pointer.

### Context Pass (Downstream Placement)

- [ ] Operational context is placed downstream, near consumers (not in upstream governance).
- [ ] No upstream files carry operational detail that belongs in downstream docs.
- [ ] Downstream artifacts reference upstream governance by path, not by inline copy.
- [ ] Context routing is centralized where applicable (config YAML, not per-file duplication).

### Governance Pass (Upstream Placement)

- [ ] Governance rules are placed upstream (specs, policies, guides), not in downstream operational docs.
- [ ] Authority gates are explicit and referenced from canonical upstream sources.
- [ ] No downstream artifacts introduce governance rules without upstream backing.
- [ ] Enforcement surfaces (validators, linters) are aligned with upstream rule sources.
- [ ] Ledger Candidate Audit: does this work introduce any governance decisions that are irreversible,
  cross-cutting, or non-obvious? If yes, raise as a Ledger Candidate in the Findings section.

### Streamlining Pass

- [ ] Touched docs reduce or preserve execution efficiency for cold-start agents.
- [ ] Required read order is explicit and does not force unnecessary backtracking.
- [ ] No duplicate normative rule blocks remain without a provenance note.

## Smoke Pass Checklist

- [ ] Terminology alignment: canonical terms used correctly
- [ ] Scope integrity: no unapproved expansions or orphaned references
- [ ] Reference integrity: all cited paths resolve
- [ ] Artifact completeness: required sections/deliverables present

## Reviewer Integrity Check

- [ ] Review is objective and evidence-based
- [ ] Findings are actionable (each has a recommended fix)
- [ ] Severity classifications are appropriate
- [ ] No personal preferences disguised as findings

## Review Status

Status: <Acceptable | Acceptable with minor cleanup | Needs revision | Blocking issues>

Verdict: <Pass | Acceptable with notes | Needs revision | Blocking issues>

Keep the verdict line unindented, alone between blank lines and the only one in the report. `Pass` goes with
Status `Acceptable`, `Acceptable with notes` with `Acceptable with minor cleanup`; `Needs revision` and
`Blocking issues` do not pass. Only the `Verdict:` line is checked; a `Status` that disagrees with it is not caught.
(An `active_gate` pause report may instead say `Awaiting owner approval`.)

A delivered report has front matter `status: completed`, `path_basis: repo_root`, a repo-relative
`workbook_ref`, a named `reviewer` other than the workbook owner and `provenance: reviewer_authored`. A
completed Level 3+ workbook names the report in `review_ref` (VS043). The check shows the report is declared and
bound to that workbook, not that it is independent; a report can be forged.

Use Needs revision or Blocking issues only while a `defect` or `governance` Blocker or Major is open;
`record` findings alone give Acceptable with minor cleanup.

---

## Review Timing Patterns

> **Template guidance only - remove this entire section before publishing the
> review.**

| Review Type | When | Focus | Output |
| --- | --- | --- | --- |
| Design | Before execution begins | Architecture, scope, approach | Approve/revise plan |
| Mid-execution | After significant milestones | Progress, direction, early issues | Course corrections |
| Completion | After all tasks done | Quality, completeness, compliance | Accept/reject deliverables |

Choose review type based on workbook complexity:

- **Simple (1-5 tasks)**: Completion review only
- **Medium (6-14 tasks)**: Completion review, optional mid-execution
- **Complex (15+ tasks)**: Design review + mid-execution checkpoint + completion review
