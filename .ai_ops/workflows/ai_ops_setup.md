---
name: ai_ops_setup
description: Run ai_ops setup scripts for skills, commands, and supported instruction surfaces
kind: workflow
version: 0.3.9
status: active
owner: ai_ops
license: Apache-2.0
claude:
  argument-hint: null
  disable-model-invocation: true
  user-invocable: true
  allowed-tools: null
  model: null
codex:
  metadata:
    short-description: Run ai_ops setup scripts for supported skills, commands, and instruction surfaces.
  interface:
    display_name: ai_ops_setup
    short_description: Install or verify ai_ops setup wrappers.
  policy:
    allow_implicit_invocation: false
exports:
  claude_plugin:
    enabled: true
    skill_name: ai_ops_setup
  codex:
    enabled: true
    skill_name: ai_ops_setup
  claude_project:
    enabled: true
    skill_name: ai_ops_setup
---

<!-- markdownlint-disable MD013 MD025 MD041 -->

# /ai_ops_setup

## Purpose

Run the appropriate ai_ops setup scripts for the user's tool(s), or confirm the
instructions-only lane when that is the correct surface behavior.

## Setup Contract (Mandatory)

`/ai_ops_setup` is the only lane that writes setup completion receipts.

- Required contract version is read from `00_Admin/configs/setup_contract.yaml` `required_version`.
- Local receipt path is read from `00_Admin/configs/setup_contract.yaml` `receipt_path` (default: `.ai_ops/local/setup/state.yaml`).
- Local operator state is stored under `.ai_ops/local/**` and must not be committed.
- Retained ai_ops behavior must be governed in tracked repo sources first
  (`.ai_ops/workflows/`, approved setup docs, and approved export lanes).
- Tool runtime folders such as `.agents/skills/`, `.claude/skills/`, and
  are downstream install surfaces, not source-of-truth authoring surfaces.
- If a user wants a retained skill/command behavior change, transition to
  `/work` and update upstream sources before reinstalling.

## Modality Confirmation (Mandatory)

Before any setup actions, capture explicit confirmation:

| Field | Values | Required |
| --- | --- | --- |
| `active_surface` | `codex_desktop` \| `codex_cli` \| `codex_ide` \| `claude_code` \| `claude_app` \| `claude_app_plugin` \| `remote_control` \| `github_copilot` \| `cursor` \| `gemini_cli` \| `other` | Yes |
| `installation_target` | `skills` \| `commands` \| `both` \| `none` | Yes |
| `install_scope` | `workspace` \| `repo` \| `user` | Yes |
| `governed_validation_policy` | `ai_ops` \| `repo_native` | Yes |

**Rules:**

1. Do NOT assume installation target. Default is `none` until user confirms.
2. If user says "just set up" without specifying, ask explicitly.
3. Record confirmation in session context before proceeding.
4. If `installation_target` is `none`, skip all install scripts and confirm no action taken.
5. If `install_scope` is not specified, default to `workspace` and confirm with user.
6. If `governed_validation_policy` is not specified, default to `ai_ops` and confirm with user.
7. If `active_surface` is `claude_app`, `installation_target` must be `none`.
   This is an instructions-only lane with direct workflow references.
8. If `active_surface` is `claude_app_plugin`, use the `claude_app_plugin`
   install lane: run `setup_cowork_plugin.bat|.sh` to package `.claude/skills/`
   into a `.plugin` zip. This is distinct from `claude_app` (instructions-only)
   — the plugin lane produces a distributable artifact that delivers skills to
   Cowork and Claude desktop. Supported `install_scope`: `workspace` (default)
   and `repo`. `installation_target` must be `skills` or `none`.
9. If `active_surface` is `github_copilot`, `commands` is not a valid ai_ops
   install lane. Use instructions-only (`none`) or project skills (`skills`).
10. If `active_surface` is `github_copilot`, interpret `skills` as project
    skills in `.claude/skills/` via `setup_claude_skills.*`, plus tracked repo
    instructions in `.github/copilot-instructions.md`.
11. If the selected script lane does not support the requested `install_scope`,
    stop and ask for a supported scope before writing anything.
12. If `active_surface` is `remote_control`, treat as `claude_code` for all
    install purposes. `remote_control` is a surface extension -- one local
    Claude Code session reachable from multiple devices (terminal, browser,
    phone). Topology and lane contracts are unchanged from `claude_code`.
13. If `active_surface` is `codex_desktop`, `codex_cli`, or `codex_ide`, the
    installable ai_ops surface is skills. `commands` and `both` are not valid
    Codex install targets. In Codex Desktop, enabled skills are also exposed
    in the `/` menu; do not generate a second custom-command wrapper for them.

**Install scope behavior:**

| Scope | Install Root | Workflow Pointer | Script Flag |
| --- | --- | --- | --- |
| `workspace` | `<workspace_root>/.agents/skills/`, `.claude/skills/`, or surface-native command folders | `ai_ops/.ai_ops/workflows/` | `--workspace` when supported |
| `repo` | `ai_ops/.agents/skills/`, `ai_ops/.claude/skills/`, or repo-local command folders | `.ai_ops/workflows/` | surface default |
| `user` | `$HOME/.agents/skills/` or another surface-native user folder when supported | `ai_ops/.ai_ops/workflows/` | `--user` when supported |

For `claude_app_plugin`, install scope controls which `.claude/skills/` tree is
packaged into the `.plugin` zip output:

| Scope | Skills Source | Output | Script Flag |
| --- | --- | --- | --- |
| `workspace` (default) | `<workspace_root>/.claude/skills/` | `<workspace_root>/ai-ops-skills.plugin` | `--workspace` |
| `repo` | `<repo_root>/.claude/skills/` | configurable via `--output` | `--repo` |

For Codex, local skill discovery follows the official repository scan: `.agents/skills/`
folders from the current working directory up through the active repository root,
plus the user skill directory `$HOME/.agents/skills/`. A workspace-level install
is discoverable from a repo only when that install folder is on this scan path.
When sibling projects are separate Git repositories and Codex is opened inside
each repo, use repo scope for each repo or user scope; a parent workspace folder
outside the active repo root is not a reliable shared install location.

## Codex Desktop Skill Contract

Treat each ai_ops workflow as one Codex skill. Codex Desktop exposes enabled
skills in its `/` command menu and offers `$` as a direct skill picker:

- A skill is a directory with a `SKILL.md` containing YAML frontmatter fields
  `name` and `description`. `agents/openai.yaml` is optional UI and invocation
  metadata; the generated ai_ops Codex skills use it for display names and
  `allow_implicit_invocation` policy.
- In Codex Desktop, type `/` to browse/filter commands and enabled skills, or
  type `$` to open the skill picker. Select the `ai_ops_setup` skill there to
  run this workflow. The official docs specify `/skills` and `$skill-name` for
  Codex CLI and the IDE extension.
- `allow_implicit_invocation: false` means Codex must not select that skill
  automatically. Explicit invocation from the Desktop `/` or `$` picker
  remains available.
- The model's initial available-skills catalog has a context budget. The
  default is 2% of model context; with a large skill set, Codex may omit some
  entries and show a warning. This does not by itself mean a skill was not
  installed. Check the skill's discovery path and the Desktop picker.
- `skills.max_context_tokens` in Codex configuration can increase the catalog
  budget, up to 10,000 tokens. Set it only when the operator wants more skill
  metadata in model context; this can increase context use. Restart Codex if a
  skill or configuration change does not appear.
- If a skill is present in the official path and works through `$` but is
  missing from `/`, treat that as a Desktop menu regression rather than an
  installation failure. Record the app version and report it through the
  app's `/feedback` command; repeating the install or restart does not repair
  a menu-only regression.

For Codex Desktop, select `skills` or `none` as the installation target. Use
`.agents/skills/` for repo-local skills and `$HOME/.agents/skills/` for user
scope. Do not use `.codex/skills/` as the primary Desktop target; it is retained
only as an explicitly requested compatibility mirror.

Current ai_ops support notes:

- Codex Desktop, CLI, and IDE skills support `workspace`, `repo`, and `user`,
  subject to Codex's repository scan rules above.
- Claude skills support `workspace` and `repo`.
- Claude app (`claude.ai` / Claude desktop) is instructions-only: use
  `installation_target: none`; no install script lane applies.
- For `claude_app`, ai_ops should treat topology and delegation as
  artifact-carried operator guidance rather than runtime-enforced behavior:
  do not assume installed skill discovery, plugin-profile routing, or native
  subagent delegation controls on this surface.
- Cowork (`claude_app_plugin`) uses the plugin install lane via
  `setup_cowork_plugin.bat|.sh`. Skills are packaged from `.claude/skills/`
  into a distributable `.plugin` zip. Supported scopes: `workspace` and `repo`.
  The `.plugin` file must be installed manually via Cowork Settings → Plugins.
- GitHub Copilot skills follow the current Claude skill lane
  (`setup_claude_skills.*`) and therefore support `workspace` and `repo`.
- GitHub Copilot repo instructions (`.github/copilot-instructions.md`) are
  tracked project files, not install-script outputs.

## Workspace Topology

Detect workspace topology before resolving any install paths. All three configs are
supported. Workspace root detection must precede every path and `work_repos` calculation.

| Config | Description | Workspace Root | ai_ops Location | `work_repos` Basis |
| --- | --- | --- | --- | --- |
| **A — ai_ops as workspace root** | ai_ops is the mono-repo workspace root; no parent workspace directory | ai_ops repo root | `.` (same as workspace root) | Not applicable (no external repos in this mode) |
| **B — ai_ops nested in workspace** | ai_ops is one repo inside a larger workspace; other target repos sit alongside it | Parent directory above ai_ops | `<workspace_root>/ai_ops/` | Paths relative to workspace root (e.g. `my_project/`) |
| **C — ai_ops standalone, external workspace** | ai_ops is a standalone repo but the tool's workspace root is a different directory (e.g. IDE opened at a parent folder) | Tool's active workspace root | Absolute or relative path from workspace root to ai_ops | Same as Config B: relative to workspace root |

**Detection procedure:**

1. Ask the user: "Is ai_ops the root of your workspace, or is it nested inside a larger directory?"
   - If unsure, check whether the parent directory of ai_ops contains other repos or is the IDE's opened workspace.
2. Capture `workspace_root`:
   - Config A: `workspace_root` = ai_ops repo root.
   - Config B: `workspace_root` = parent directory above ai_ops.
   - Config C: `workspace_root` = tool's active workspace root (may differ from ai_ops parent).
3. Resolve all install paths relative to `workspace_root`.
4. For `work_repos` entries in `.ai_ops/local/config.yaml`:
   - Config A: no external `work_repos` entries needed (only one repo).
   - Config B/C: paths are relative to `workspace_root`. Example:

     ```yaml
     workspace:
       work_repos:
         - path: ai_ops/         # Config B: ai_ops itself (for direct mode)
           sandbox_dir: 90_Sandbox
           savepoint_validation:
             minimum_commands: []
         - path: my_project/     # Config B: a target repo alongside ai_ops
           sandbox_dir: 90_Sandbox
           savepoint_validation:
             minimum_commands: []
     ```

Local files (`.ai_ops/local/**`) are always relative to the ai_ops repo root regardless of topology.
Only install target paths and `work_repos` shift between configs.

## Inputs and Preconditions

- Target tool(s): Codex Desktop, Codex CLI, Codex IDE, Claude, GitHub Copilot,
  Cursor, Gemini
- OS: Windows or Mac/Linux
- Workspace topology: Config A (ai_ops = workspace root), Config B (nested), or Config C (standalone)
- Desired installs: skills, commands, or both (must be explicitly confirmed)

## Target Repo Preservation Preflight (Mandatory)

Before writing setup state or installing wrappers in a target repo, inspect the
target's own instructions and configuration layers. Setup is additive: a missing
setup receipt does not authorize replacing other machine-local or repo-native
configuration.

1. Read the target `AGENTS.md` and `README.md`. If present, read its bootstrap or
   workspace config such as `aiops.yaml`, and follow any referenced framework
   repo or profile instructions. Read existing `.ai_ops/local/config.yaml`,
   `.ai_ops/local/setup/state.yaml`, and active `.ai_ops/local/work_state.yaml`
   before deciding which setup paths are missing.
2. Inspect only the intended write targets and their install roots. Record which
   targets exist, are ignored/tracked, or have local edits. Preserve other files
   under `.ai_ops/local/`, `.local/`, and tool settings folders; do not copy
   profiles or repo overlays into the ai_ops config template.
3. If a target config exists, merge only the user-confirmed fields and preserve
   unknown keys and repo-specific settings. If it is missing, create the setup
   config from the contract template only after reading adjacent repo config;
   set the confirmed modality and validation policy without fabricating model,
   validator, work-repo, or profile choices. Do not rewrite active work state.
4. Treat configured repo lists as additive and idempotent. Match existing
   entries by resolved repo path, add only missing repos, and retain all fields
   such as `validator_config`, `savepoint_validation`, and custom commands.
   Template examples with empty command lists apply only to a genuinely new
   registration; never use them to replace an existing list.
5. If a settings or config target is dirty, has conflicting local choices, or
   cannot be reconciled without replacing user-authored values, stop before the
   write. Review the exact target diff and get requestor approval for that
   replacement. A read-only `--check` result does not authorize `--write`.
6. Verify `.ai_ops/local/**` setup outputs are ignored. Keep this setup lane
   limited to declared targets; do not write the enclosing workspace root or
   private profile/data files unless they are explicitly named in scope.

## Model Availability Note

`/ai_ops_setup` can reliably confirm runtime surface and install scope, but cannot reliably auto-detect all model
tiers/providers available to a user across vendors and account plans.

Model availability should be treated as user-declared configuration captured via `/customize` (recommended) and
optionally tuned via `/profiles`.

## Context Routing Hook

Use `00_Admin/configs/context_routing.yaml` as the canonical onboarding
contract.

1. Apply `commands._defaults.guard_profile` and
   `commands.ai_ops_setup.guard_profile`.
2. Resolve onboarding tier in order: `fresh_bootstrap`,
   `resume_same_scope`, `recenter` (fallback `fresh_bootstrap` when state is
   unknown).
3. Enforce BRG-01:
   if bootstrap requirements are missing or unverifiable, apply
   `fresh_bootstrap` tier (read `AGENTS.md`) before lane steps.
4. Load `always_read`; expand `read_on_demand` only when needed.
5. Emit route metadata: `bootstrap_path`, `resume_basis`, and `reads_applied`.
6. If requested action requires canonical remediation edits outside setup
   scope, transition to `/work`.

## Steps

1. **Confirm modality** (mandatory gate):
   - Ask: "Which tool are you using?" -> captures `active_surface` (distinguish
     Codex Desktop, CLI, and IDE extension)
   - Ask: "Install skills, commands, both, or none?" -> captures `installation_target`
   - Ask: "For governed repos, use ai_ops validators/linters or repo-native tooling?" -> captures `governed_validation_policy`
   - If `installation_target` is `none`, stop and confirm no install performed.
2. Detect OS or ask if not detectable.
3. For an existing target repo, run the Target Repo Preservation Preflight.
   If `AGENTS.md` is missing, point the user to the onboarding guide in
   `HUMANS.md` before making setup writes.
4. For a new top-level governed repository, bootstrap the minimum governed
   shape before installing tool surfaces:
   - choose exactly one domain anchor (`--domain-dir src`, for example), or
     record a no-domain `--exception-id`;
   - run one documented command from the workspace root:
     `python ai_ops/00_Admin/scripts/bootstrap_governed_repo.py --repo-root
     <repo_root> --ai-ops-root ai_ops --workspace-root . --domain-dir <domain>`
     (use `--exception-id <id>` instead of `--domain-dir` for a no-domain repo);
   - the command creates only missing `AGENTS.md`, `README.md`, `00_Admin/`,
     `90_Sandbox/`, local work-state/receipt evidence, and the ai_ops
     `workspace.work_repos` registration; it does not overwrite non-empty
     files or copy domain-specific content;
   - it runs the structural validator before reporting success. If the target
     already contains non-empty root instructions, transition to `/work` and
     reconcile manually rather than overwriting them.
5. If `.ai_ops/local/config.yaml` exists, update only
   `customizations.validation_policy.governed_mode` with the confirmed
   `governed_validation_policy`, preserving all other keys and values. If it is
   missing, first inspect the target's repo-native config and local state, then
   create it from the template with only confirmed setup values populated. Do
   not replace `aiops.yaml`, `.local/profile.yaml`, or other configuration with
   this template.
6. **Configure target/external repos** (governed workflow prerequisite):
   - Ask: "Do you have external repos you want ai_ops to govern (for `/work_savepoint`, `/closeout`, and `/lint` in
     Governed or External mode)?"
   - If yes: for each target repo, merge an entry into the existing
     `workspace.work_repos` list in the ai_ops stack's
     `.ai_ops/local/config.yaml` (not the target repo's local config):
     - `path:` — relative to `workspace_root` (see Workspace Topology section for Config A/B/C).
       Absolute paths are also accepted for repos outside the workspace. At runtime,
       relative paths are joined with the workspace root before comparing to the resolved
       `<target_repo>`; absolute paths are compared directly.
     - `sandbox_dir:` — subdirectory used for work artifacts (default: `90_Sandbox`).
     - `savepoint_validation.minimum_commands:` — validator commands to run before savepoint. Default `[]`; populate
       when repo-native validators are identified via `/customize` or manual edit.
   - Add only repos not already present by resolved path. Preserve all existing
     entries and custom fields, including validator configuration and populated
     `savepoint_validation.minimum_commands`. Never replace an existing list
     with the example below. This example applies only to a new registration:

     ```yaml
     workspace:
       work_repos:
         - path: ai_ops/
           sandbox_dir: 90_Sandbox
           savepoint_validation:
             minimum_commands: []
         - path: my_project/
           sandbox_dir: 90_Sandbox
           savepoint_validation:
             minimum_commands: []
     ```

   - If no external repos are known at setup time, skip and add entries manually later,
     or re-invoke `/ai_ops_setup` at any time to add new repos to `work_repos`.
   - If `governed_validation_policy` is `repo_native`, `work_repos` entries are still used for repo-root resolution
     at runtime; `minimum_commands` is ignored (validators are auto-detected from the repo's native tooling).

6a. **Report selected-repo quality-gate readiness (read-only)**:

- Limit this inventory to repos selected or added in the current setup. Do not
     rescan every `work_repos` entry during routine setup. If no governed repo is
     selected, report that no repo inventory was performed.
- For each selected repo, report its central registration and exact declared
     `validator_config` path, if any; whether that path exists; and any evident
     repo-native validator config path. Do not infer rule coverage from a file name
     or choose a validator without owner confirmation.
- Report `savepoint_validation.minimum_commands` as `UNAVAILABLE` when missing
     or empty, and as `configured, not executed` when nonempty. Setup does not run
     these commands or claim they pass. If unavailable, ask whether the owner wants
     an existing repo-specific command registered; do not invent one or edit target
     repository settings.
- Resolve the effective hook directory with
     `git -C <target_repo> config --show-origin --get core.hooksPath`; when unset,
     use `git -C <target_repo> rev-parse --git-path hooks`. Report which
     `pre-commit`, `commit-msg`, and
     `pre-push` entrypoints are present there, plus relevant hook config files such
     as `.pre-commit-config.yaml` or `.githooks/`. Distinguish quality checks from
     documented operator/safety guards. Do not treat a pre-push approval guard as
     validation or infer that an uninstalled config is an active hook.
- List `.github/workflows/*.yml` and `.yaml` files when present. File presence
     does not establish a required merge check. Report required-check enforcement
     as `Unknown` unless live provider branch-protection evidence was directly
     verified; do not infer it from workflow YAML.
- Present one compact row per selected repo with validator config,
     minimum-command state, effective hook entrypoints, workflow files, and
     required-check state. Do not write configs, hooks, CI, or branch protection
     as part of this report.

7. Check existing installation state for the selected surface and scope:
   - If wrappers already exist at the target scope root, report "already
     installed" and make no changes. Use `--force` only after the requestor
     approves the exact install root and the overwrite plan.
8. Run the matching script(s) from `.ai_ops/setup/` with the resolved scope flag:
   - Claude skills: `setup_claude_skills.bat|.sh [--workspace|--repo]`
   - Claude app: no install script; confirm direct workflow-reference lane
     and Filesystem access when repo files are needed
   - Cowork plugin: `setup_cowork_plugin.bat|.sh [--workspace|--repo] [--output <path>]`
     Packages `.claude/skills/` into a `.plugin` zip for Cowork installation.
     Use `--dry-run` to preview skill count and output path before writing.
   - Codex Desktop/CLI/IDE skills:
     `setup_codex_skills.bat|.sh [--workspace|--repo|--user]`; use the
     current official Codex paths in `.agents/skills/` or `$HOME/.agents/skills/`.
     In Desktop, use `/` to find enabled skills or `$` to open the skill picker.
     `/skills` and `$skill-name` are documented for CLI and IDE extension use.
   - Claude native subagents (`.claude/agents/`):
     `setup_claude_agents.bat|.sh --repo` -- regenerates via `/profiles`
     (`regenerate_profiles.py`) into the repo-local generated surfaces. The
     legacy `--workspace` path is disabled because it has no source-bound
     preview token; do not invoke it. For sessions launched from a larger
     workspace, use repo-local discovery when available or apply the profile
     envelope manually until a reviewed workspace install lane exists. Run
     alongside `setup_claude_skills.*`, not instead of it.
   - GitHub Copilot skills: reuse `setup_claude_skills.bat|.sh [--workspace|--repo]`
     on surfaces that support project skills from `.claude/skills/`
   - GitHub Copilot instructions: no install script; verify
     `.github/copilot-instructions.md` exists and confirm instructions-only lane
   - Commands: `setup_cursor.bat|.sh`, `setup_gemini.bat|.sh`
   - Echo resolved install root and workflow pointer before executing.
9. For Claude installs, ensure plugin skeleton folders exist:
   - `plugins/ai-ops-governance/agents/`
   - `plugins/ai-ops-governance/commands/`
   - `plugins/ai-ops-governance/.claude-plugin/`

10. For Codex installs, use the official primary skills path by default:
    repository `.agents/skills/` or user `$HOME/.agents/skills/`. The
    compatibility mirror (`.codex/skills/` or `$HOME/.codex/skills/`) is
    on-demand only when explicitly requested. If a skill is on disk but absent
    from the model's initial catalog, follow the Codex Desktop Skill Contract
    before reinstalling it.

11. If retained ai_ops behavior needs to persist, confirm the source edit
    belongs in tracked repo surfaces and not in the installed runtime folder.
12. Report results and note where files were installed.
13. Ensure local setup-state surfaces exist:

- `.ai_ops/local/config.yaml` (when local overrides are created),
- `.ai_ops/local/profiles/active_crew.yaml` (when profile state exists),
- `.ai_ops/local/setup/state.yaml` (setup receipt).

1. Write/update setup receipt with:

- required setup contract version,
- installed surface summary,
- timestamp.

1. Report whether setup-gated lanes are now ready:

- `/work`
- `/customize`
- `/profiles`

1. Recommend post-setup model declaration:

- "Run `/customize` to declare available models and default reasoning tier in `.ai_ops/local/config.yaml`."
- "Run `/profiles` if you want behavior tuning per model family after declaration."

2. Recommend hooks configuration and two-file permission separation (structural governance enforcement):

- "For hooks, use the template at `01_Resources/templates/config/hooks_template.json`.
  If `.claude/settings.local.json` is missing, create it from the template after
  confirming the path is ignored. If it already exists, merge only the `hooks`
  key and preserve all other settings such as `env` and `permissions`; never
  replace the whole file with this hooks-only template. Review the exact change
  and stop if existing hook definitions conflict. The template holds one hook,
  the blocking PreToolUse workspace write guard. The dynamic PostToolUse npx
  Markdown hook is disabled pending a repository-local integrity-controlled
  replacement. After editing a settings file, confirm in a new session that a
  write to a protected path is denied."
- "Keep `.claude/settings.local.json` for hooks and machine-local overrides only.
  Do not duplicate `allow`/`deny` entries that already appear in the committed
  `.claude/settings.json`. The two-file separation is: `settings.json` (committed,
  allow/deny rules, portable across machines) and `settings.local.json` (gitignored,
  hooks + machine-local keys only)."
- "Verify `.claude/settings.local.json` is listed in `.gitignore` before committing."
- "Run the settings synchronizer in check mode first. Before `--write`, review
  the exact per-target diff and confirm that each target is clean or that its
  dirty changes have been reconciled. Do not use `--write --all` to bypass a
  dirty/conflicting target, and never use `--strict` without explicit approval
  for each affected target; it drops target-only allow entries. A read-only
  check report does not approve a write. The synchronizer refuses workspace
  escapes and symlink/reparse targets, and filters commands that must remain
  prompt-gated."

3. New machine onboarding — workspace and global `~/.claude/` configuration:

3a. **Workspace `settings.json`** (committed, portable):

- "Ensure a committed `.claude/settings.json` exists at the workspace root. This is the
  primary allow/deny permission file — it persists across machines and applies to all
  Claude Code sessions in the workspace."
- "Populate it from the global settings template using `sync_claude_settings.py --write`
  (run from workspace root). This strips global-only keys (`defaultMode`,
  `additionalDirectories`, `effortLevel`) and propagates only `allow`/`deny` rules."
- "For governed repos, run `sync_claude_settings.py --write --target <repo>/.claude/settings.json`
  only after the target-specific diff is reviewed and approved. Add repo-specific
  allow entries only when the synchronizer permits them; commands classified as
  prompt-required (including `conda` commands) must remain prompt-gated and are
  filtered from the allow list."
- "Run `sync_claude_settings.py --check` periodically to detect drift as the template evolves."

3b. **Global `~/.claude/settings.json`** (user-global, new machine only):

- "On a new machine with no existing `~/.claude/settings.json`, apply the global
  settings template from `01_Resources/templates/config/settings_global_template.json`.
  If the file already exists, do not replace it as a setup side effect: review
  and merge the intended permission changes, or obtain explicit approval for a
  documented replacement after preserving the existing file."

## Lane

Default lane: Coordinator -> Builder.

## Risks and Limits

- Do not perform canonical remediation edits outside setup scope -- transition
  to `/work` and update upstream sources first (see Setup Contract).
- Do not assume an installation target; default is `none` until explicitly
  confirmed (see Modality Confirmation).
- Do not treat tool runtime folders (`.agents/skills/`, `.claude/skills/`,
  command folders) as source-of-truth authoring surfaces -- they are
  downstream install outputs.
- Do not assume command folders exist; if missing, read
  `.ai_ops/workflows/ai_ops_setup.md` directly.

## Outputs

- Modality/scope confirmation summary (`active_surface`, `installation_target`,
  `install_scope`, `governed_validation_policy`).
- Updated `.ai_ops/local/config.yaml` (governed-mode policy, `work_repos`
  entries) when configured.
- Installed skill/command wrapper files at the confirmed scope, or an
  explicit "no action taken" confirmation when `installation_target` is
  `none`.
- Setup receipt (`.ai_ops/local/setup/state.yaml`): contract version,
  installed surface summary, timestamp.
- Readiness report for setup-gated lanes (`/work`, `/customize`, `/profiles`).
- Selected-repo quality-gate inventory with exact configured paths, `UNAVAILABLE`
  or `configured, not executed` minimum-command state, effective hook entrypoints,
  workflow-file presence, and required-check state (`Unknown` unless verified from
  live provider evidence). This report is read-only and limited to repos selected
  or added during the current setup invocation.

## Resources

- `00_Admin/configs/setup_contract.yaml` (required contract version, receipt
  path)
- `01_Resources/templates/config/hooks_template.json` (hooks template for
  structural governance enforcement)
- `01_Resources/templates/config/settings_global_template.json` (global
  `~/.claude/settings.json` template)
- `00_Admin/scripts/sync_claude_settings.py` (workspace/repo settings sync)
- [Codex Build skills](https://developers.openai.com/codex/skills/) (official
  local skill format, discovery paths, invocation, and catalog budget; checked
  2026-11-24)
- [Codex Desktop slash commands](https://learn.chatgpt.com/docs/reference/slash-commands)
  (enabled skills in `/` and `$` skill picker; checked 2026-11-24)
- [Codex configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference)
  (`skills.max_context_tokens`; checked 2026-11-24)
