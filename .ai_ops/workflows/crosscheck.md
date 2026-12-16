---
description: Conduct a structured peer review of work.
name: crosscheck
kind: workflow
version: 0.3.1
status: active
owner: ai_ops
license: Apache-2.0
claude:
  argument-hint: null
  disable-model-invocation: false
  user-invocable: true
  allowed-tools: null
  model: null
codex:
  metadata:
    short-description: Conduct a structured peer review of work.
  interface:
    display_name: crosscheck
    short_description: Conduct a structured peer review of work.
  policy:
    allow_implicit_invocation: true
exports:
  claude_plugin:
    enabled: true
    skill_name: crosscheck
  codex:
    enabled: true
    skill_name: crosscheck
  claude_project:
    enabled: true
    skill_name: crosscheck
---

<!-- markdownlint-disable MD013 -->
# /crosscheck

## Purpose

Conduct a structured crosscheck of work.

## Inputs and Preconditions

- Target artifact(s) or scope must be provided or confirmed.
- Review format defaults to a review file when unspecified. Ask when the choice materially affects scope or authority.
- Review type must be selected: `design`, `mid_execution`, or `completion`.
- Review direction should be selected: `top-down`, `bottom-up`, or `hybrid`.
- Review strictness should be selected: `standard` or `strict`.
  - Default to `strict` for Level 3+ workbooks, governance scope, or 3+ target artifacts.
- If user asks for "audit-style" review, map to `strict + hybrid` unless user
  explicitly overrides direction.
- If inputs are insufficient or the request is illogical, pause and ask for clarification.

## Context Routing Hook

Use `00_Admin/configs/context_routing.yaml` as the canonical onboarding
contract.

1. Apply `commands._defaults.guard_profile` and `commands.crosscheck.guard_profile`.
2. Resolve onboarding tier in order: `fresh_bootstrap`,
   `resume_same_scope`, `recenter` (fallback `fresh_bootstrap` when state is
   unknown).
3. If routing resolved `resume_same_scope`, skip bootstrap rereads and keep
   current scope.
4. Apply bootstrap guard: if bootstrap requirements are missing or
   unverifiable, use `fresh_bootstrap` tier (read `AGENTS.md`) before review
   steps.
5. Load `always_read`; expand `read_on_demand` only when needed.
6. For review outputs, emit route metadata:
   `bootstrap_path`, `resume_basis`, and `reads_applied`.
7. If requested action is remediation/edit work, transition to `/work`.

### Run-Family Graph Hook

For run-family scope, load the identity/composition specs and generated
registry on demand. Verify that outgoing `consumes` edges come from consumer
manifests, reverse/closure views are derived, shared-artifact impact analysis
covers every declared consumer, compatibility is assessed, and each affected
consumer has a receipt or operator-approved disposition. Treat generated graph
content as evidence, never execution or approval authority.

## Decision Matrix (Cold-Start)

Use `00_Admin/guides/ai_operations/guide_workflows.md` for canonical
artifact-selection and execution-context matrices. This block covers only
review-local defaults and workflow-specific deltas.

### Decision Matrix - Inside (Maintainer)

- No active artifacts: ask for explicit review targets.
- Multiple active artifacts: ask which to review.
- Active workbundle/workprogram/workbook/runbundle/runprogram/runbook: confirm whether to limit review to that scope.
- Review direction defaults:
  - `design` review -> `top-down`
  - `mid_execution` review -> `top-down`
  - `completion` review -> `bottom-up`
  - Level 3+ workbook or governance scope -> `hybrid` (required)

### Decision Matrix - Governed External (Maintainer)

- Confirm governed target repo and active artifact path before review.
- Default to `hybrid` for Level 3+ workbook or governance reviews in the
  governed repo.
- Use repo-relative ai_ops governance references in findings, not machine-local
  absolute paths.
- If git is unavailable on the active surface, use the workbook's Ordered
  Execution Queue and evidence ledger for bottom-up coverage.

### Decision Matrix - External (User)

- No active artifacts: ask for explicit targets.
- Multiple active artifacts: ask which to review.
- Active user artifacts: confirm review scope and format.
- Default to `top-down` unless user asks for audit-style review.
- Audit-style review defaults to `strict + hybrid` unless user explicitly
  overrides direction.
- Use `bottom-up` for pre-commit gate checks.

## Steps

### Inside Repo (Maintainer)

<!-- markdownlint-disable MD029 -->
1. If routing resolved `resume_same_scope`, keep current target scope and skip
   bootstrap rereads.
2. If bootstrap requirements are missing or unverifiable, apply bootstrap
   guard: use `fresh_bootstrap` tier (read `AGENTS.md`) before review steps.
3. Use the requested review style, or the default when unspecified. Ask when the choice materially affects scope or authority.
   - **Default**: If unspecified, use **Review File** (non-destructive).
4. Use the requested review type or the default if unspecified: `design`, `mid_execution`, or
   `completion`.
   - **Default**: `mid_execution`
5. If user requested audit-style review, set strictness to `strict` and
   direction to `hybrid` unless user explicitly overrides direction.
6. Use the requested review direction or the applicable default if unspecified.
   - **Default** by review type:
     - design or mid-execution -> `top-down`
     - completion -> `bottom-up`
   - **Override**: if scope is Level 3+ workbook or governance, use `hybrid`.
7. Use `01_Resources/templates/workflows/peer_review_template.md` for
   structured crosschecks.
8. Build an evidence ledger first (paths, line refs, command outputs) before writing findings.
9. Apply direction-specific passes:
   - **Top-down**: verify task completion and acceptance criteria.
   - **Bottom-up**: inventory changed files (staged + unstaged) using an
     unscoped changed-files sweep when source control is available; map each
     file to authorized scope (`python <ai_ops>/00_Admin/scripts/check_outputs_declared.py --workbook <path>`
     does the mapping against the workbook's Outputs table; its output is triage input, not a verdict);
     reconcile the returned changed-files declaration when one exists; flag untraced edits. A file
     written outside the authorized scope is a `governance` finding and blocks until attributed; a
     file that is in scope but missing from the declared outputs is a `record` finding.
     If git is unavailable (for example `claude_app` surface), base the
     inventory on the workbook's Ordered Execution Queue and evidence ledger
     rather than staged diff.
   - **Hybrid**: run top-down first, then bottom-up, then reconcile discrepancies.
   Within these existing passes, trace a consequential handoff when Level 3+
   governed work crosses a boundary that changes authority, enables a
   protected write, or admits a completion receipt. Add the trace to the
   existing evidence ledger: last proven state and evidence; next required
   review or approval and its owner; first consuming gate or command and the
   artifact/verdict it accepts; controlling contract and critical acceptance
   and refusal evidence; any mutable-state or post-lock revalidation, rollback,
   or exact-value binding the consumer requires; and each unresolved gap and
   owner. Verify control order and predicates against existing tests or other
   evidence rather than intended behavior. A valid owner-approval wait is a
   blocking state, not proof of approval. A materially unproven or contradictory
   handoff blocks readiness. Preserve historical blocking reports; when the
   next consumer requires a different verdict contract, provide a separate
   typed report that the consumer accepts instead of appending a passing
   verdict to incompatible history. For non-applicable reviews, add no trace or
   review step.
10. For workbook/runbook/spine scope, run an execution-topology
    alignment pass:
    - verify `execution_topology`, `activated_lanes`, `delegation_policy`, and
      `convergence_profile` are present when required,
    - verify the `execution_topology_contract` matches the Ordered Execution
      Queue and delegated-step markers,
    - flag lane-declaration gaps (for example missing `Executor` on write
      phases or missing controlling-artifact freeze gates on derivative lanes).
11. For every review type (design, mid_execution or completion) in ai_ops or governed repos with
    `customizations.validation_policy.governed_mode: ai_ops`:
    - Run the shared engine over every registered repo; only the reviewed repo blocks:
      `python <ai_ops>/00_Admin/scripts/validate_workspace.py --target <reviewed repo>`, or `--target .` from inside
      the reviewed repo (for example `python ../ai_ops/00_Admin/scripts/validate_workspace.py --target .`). Include
      `VS025` results.
    - If target repo uses a different validator contract, report equivalent
      readiness signals instead of forcing `VS025`.
    - For each `VS025` warning, record disposition (intentional or oversight).
12. Run a cross-repo reference contract check on touched artifacts:
    - In `ai_ops` scope, flag any concrete governed-repo names or paths in
      canonical `ai_ops` artifacts. These artifacts must use generic
      governed-repo placeholders. In published `ai_ops` artifacts that are not
      canonical, flag concrete names/paths when they act as governance
      references, routes, or operational dependencies.
    - A concrete repo-relative path may appear as a citation in an explicitly
      authorized, ignored `90_Sandbox/` work packet or review report when it
      identifies scoped read-only evidence. Label it read-only. This exception
      grants no authority to modify or operate in that governed repo and does
      not make the citation a portable governance reference.
    - In governed-repo scope, verify ai_ops governance references are
      repo-relative and not machine-local absolute paths.
13. Apply cross-surface evidence discipline:
    - Confirm suspected file-state defects against the authoritative file or
      runtime surface before recording a blocking finding.
    - If a shell, mount, cache, fetch, or portable validator fails, record the
      failed surface, canonical command or endpoint, owning retry surface, and
      whether canonical re-validation is owed.
    - Do not treat portable substitute findings as governed findings unless
      the substitute matches the canonical validator contract or the finding is
      separately verified on the owning surface.
    - See `00_Admin/specs/spec_cross_surface_coordination.md`.
14. Classify each finding by enforcement type:
    - `code_enforced`
    - `doc_only`
    - `process_gap`
15. Mark each recommendation with disposition:
    - `patch_now` (in-scope and actionable)
    - `proposal_seed` (good idea, not yet authorized)
    - `follow_on_workbook` (approved next-lane execution)
    - For high-priority or accepted findings, also require a destination:
      `canonical_doc`, `template`, `validator`, `config`, `script`, `backlog`,
      or `no_action_with_reason`. A disposition without a destination is
      incomplete and blocks completion.
    - Verify destination evidence identifies the target path or the explicit
      no-action rationale; workbook prose alone is not placement evidence.
16. Run an explicit **four-axis** review on all touched artifacts:

    **Clarity axis** — Can a cold-start agent follow inputs, steps, and outputs
    without inference? Are required paths explicit? Are ambiguous terms
    resolved? See `peer_review_template.md` `Clarity Pass (Cold-Start Read)`.

    **Thrift axis** — Is each change purposeful with no bloat? Thrift is not
    minimalism. Thrift is efficiency — the minimum cost to achieve the
    required outcome. (See `guide_ai_ops_vocabulary.md` for definition.) See
    `peer_review_template.md` `Thrift Pass`.

    **Context axis** — Is context placed as far **downstream** as practical?
    Operational detail belongs near the consumer, not in upstream governance
    files. Check for upstream context that should be pushed downstream. See
    `peer_review_template.md` `Context Pass (Downstream Placement)`.

    **Governance axis** — Are governance rules placed as far **upstream** as
    practical? Policy, authority gates, and enforcement rules belong in specs,
    policies, and upstream guides — not duplicated in downstream operational
    docs. Check for downstream governance that should be consolidated upstream.
    See `peer_review_template.md` `Governance Pass (Upstream Placement)`.
17. Run a streamlining pass on touched docs:
    - identify avoidable internal cycle burden (extra read hops/retracing),
    - confirm moved content has explicit landing zone,
    - confirm no dead references were introduced.
18. For workbook/workbundle/workprogram scope, run a placement/shape pass:
    - verify whether the current body of work still fits the chosen control
      artifact,
    - flag unnecessary sibling workbook/workbundle proliferation as
      `process_gap`,
      - recommend consolidation or workprogram escalation when thresholds are
      crossed.
19. Apply review timing patterns:
    - Design review: before implementation starts
    - Mid-execution review: at phase boundaries
    - Completion review: before closeout
20. For Level 3+ canonical promotion reviews:
    - list every applicable runbook gate by name,
    - map each gate to workbook evidence,
    - sample representative promoted content when it encodes judgment,
    - reject generic assertions such as "gate coverage confirmed".
21. Verify operator decision rows contain decision, rationale, date, and actor.
    An empty decision field, or a decision with no actor, is `governance`: it stays pending and
    blocks convergence. A missing rationale or date on a decision that was made is `record`.
22. For completed workbooks, compare the latest crosscheck verdict with current
    outputs and any later review artifacts. If later evidence overturns
    acceptance, require remediation and a new completion crosscheck. A stale count or status is
    `record` and does not overturn acceptance.
23. If inline comments used, remove them before lint/commit.
<!-- markdownlint-enable MD029 -->

### External Repo (User)

1. Apply bootstrap guard before review steps.
2. If routing resolved `resume_same_scope`, continue without bootstrap rereads.
3. Use the requested review style or the default if unspecified.
4. Use the requested review type or the default if unspecified (`design`, `mid_execution`,
   `completion`).
   - **Default**: `mid_execution`
5. If user requested audit-style review, use `strict + hybrid` unless user
   explicitly overrides direction.
6. Use the requested direction or the applicable default. For unspecified
   direction, design and mid-execution use top-down, and completion uses
   bottom-up. Ask when ambiguity materially affects scope or authority.
7. Use simplified review structure (no workbundle context):
   - Summary of changes
   - Key observations
   - Recommendations
8. Do not reference ai_ops internal paths or templates.

## Loop Control

These rules bound every review loop. The workbook's Crosscheck Stop Marker records the
profile, the loops used against the cap, the tier-2 status, the budget and the residual
dispositions; `quality_loop_convergence_template.md` is the loop-control contract.

1. **Two tiers.** Tier 1 is a self-crosscheck that remediates before tier 2. Tier 2 is one
   independent review in a separate session with the review packet and accepted residuals,
   not tier 1's findings. Tier 2 is `not_required` only for Level 0 to 2 work; from Level 3 it
   is mandatory. If no subagent is available, tier 1 is a fresh-context second pass by the same
   agent or an operator-run pass, and the substitute is recorded.
2. **Caps.** `iterative_convergence_minimal` permits 1 tier-1 loop; the standard profile permits
   up to 3. Later tier-1 loops are delta-only, tier 2 runs once, and a tier-2 Major or Blocker
   fix gets at most 2 separate-session delta passes. A workbook declares caps and budget in its
   Stop Marker and `cost_governance`. Any other convergence value stops at the `/work`
   Workbook Preflight Gate until the requestor sets one of the two, recorded in the resume-delta
   block; there is no silent mapping. A partial review records completed and remaining checks,
   evidence, and next action; continuation or packet splitting consumes the same counter.
3. **Cap decisions.** A loop, delta-pass, or review-budget cap hit goes to a decision card,
   never silent acceptance. In-scope remediation and focused verification continue without
   a new request; scope, authority, budget/cap, safety, or publication triggers create a
   decision card.
4. **Severity gating and finding class.** Each finding is `defect` (code or a rule that would
   give a wrong outcome), `governance` (work done without a required approval, authority or
   scope, an approval with no actor, or a gate that did not run) or `record` (a stale count or
   status, a mismatched claim, a missing rationale or date on work that was authorized, wording
   in a record, or a stray check, receipt or file made by an earlier round's fix). The class
   follows the effect of the finding, not the kind of edit that fixes it: a fix to a rule, gate,
   policy or validator makes the finding `defect` or `governance` even though the file is text,
   and a defect an earlier fix introduced stays a `defect`. When a finding could be either class,
   the higher class applies. Only the reviewer assigns or changes a class.
   Blocker and Major are reserved for `defect` and `governance`; a Blocker or Major labelled
   `record` is invalid and goes back to the reviewer to relabel or reclassify, and a dispute
   goes to a decision card. A `record`
   finding never sets the status to Needs revision or Blocking. This rule governs the other
   blocking clauses in this file: only a `defect` or `governance` finding blocks under the
   bottom-up pass, step 21 or step 22; the destination rule in step 15 stays blocking.
   Only a Blocker or Major triggers another round; Minor and Low findings are fixed once by the
   author or listed as residuals. The lead may not reject or downgrade a tier-2 Major or Blocker:
   it goes to a decision card and is listed at the publication gate. `accepted` is never a legal
   disposition for a tier-2 Major or Blocker.
5. **Delta-only reruns, frozen scope.** A rerun reviews only what changed since the last
   round, against the scope frozen at the first round. Only changed lanes are re-reviewed; a
   records-only edit triggers no re-review, even when it changes a count or status (the author
   re-runs `check_outputs_declared.py` and the validator); a changed gate, a changed security
   claim or a changed gate result (a pass that becomes a fail, or the reverse) is not records-only
   and does.
6. **One reviewer type per question, and a findings quality bar.** Each finding carries a
   severity and evidence (path and line, or command output); Major and above also carry a
   failure scenario; the reviewer lists what was verified and what was tried.
7. **Packet capacity (advisory).** Set review intent once in the workbook's
   `cost_governance`; estimate packet cost before dispatch and split an oversized packet into
   explicit bounded lanes. There is no aggregate review-token ceiling. Per-packet sizing,
   loop caps and the Stop Marker remain the controls. If a packet still does not fit the
   available context, emit `PARK` with the exact resume point and preserve receipt and
   manifest hashes.

## Outputs

- Review notes (inline) or review file (markdown), per user choice.
- Review file template precedence:
  - Direct/governed ai_ops lane: use `01_Resources/templates/workflows/peer_review_template.md`.
  - Standalone external lane: use repo-specific template if present.
  - Standalone external lane with no template: use simplified structure from
    External steps and do not reference ai_ops internal template paths.
- If review file and no repo convention exists: name it `review_<target>_<YYYY-MM-DD>.md`.
- Include direction in review context and include source-control traceability for `bottom-up` or `hybrid`.
- For `strict` reviews, include:
  - evidence citations for each finding (file:line or command output),
  - CSCC (cold-start, capacity-constrained) readiness table,
  - thrift + streamlining assessment for touched docs,
  - explicit verdict with blocking vs non-blocking items.

## Resources

- `00_Admin/guides/authoring/guide_ai_assistants.md` (inline note guidance)

## Lane

Default lane: Reviewer (review only). Use `Linter` only when the review is
explicitly limited to mechanical validation output.

## Risks and Limits

- If remediation or edits are requested, stop and transition to `/work` before changes.
- This is a structured review, not an exhaustive audit.
- Findings are scoped to provided artifacts and context.
- Do not expand scope or introduce new requirements without approval.
- Do not rely on `git diff --staged` only; use both staged and unstaged changes for bottom-up coverage.
- Do not close bottom-up review without reconciling the complete changed-files
  declaration against an unscoped changed-files sweep when source control is
  available.
- Do not leave inline comments in canonical documents.
- Do not require workbundle context in external repos.
- Do not assume command folders exist; if missing, read `.ai_ops/workflows/crosscheck.md` manually.
- Do not present speculative script names as mandatory fixes; label them as `proposal_seed` unless authorized.
- Do not mark checklist items as pass/fail without evidence.
