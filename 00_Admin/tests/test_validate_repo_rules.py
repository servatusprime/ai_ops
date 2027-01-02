"""Focused tests for VS024 workbook frontmatter topology validation."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "validate_repo_rules.py"
spec = importlib.util.spec_from_file_location("validate_repo_rules", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


VALID_FRONTMATTER = """---
title: Test workbook
model_profile: reasoning:high | standard:medium
ai_role: executor
execution_topology: hybrid
activated_lanes:
  - Coordinator
  - Executor
  - Reviewer
delegation_policy: explicit_only
convergence_profile: iterative_convergence_standard
---

# Test workbook
"""


class WorkbookTopologyContractTests(unittest.TestCase):
    def run_check(self, frontmatter: str) -> tuple[list[str], list[str]]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wb_test.md"
            path.write_text(frontmatter, encoding="utf-8")
            errors: list[str] = []
            warnings: list[str] = []
            mod.check_workbook_topology_contract(
                [str(path)], errors, warnings, "error", "VS024"
            )
            return errors, warnings

    def test_valid_frontmatter_passes(self) -> None:
        errors, warnings = self.run_check(VALID_FRONTMATTER)
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])

    def test_invalid_topology_vocabulary_is_rejected(self) -> None:
        invalid = VALID_FRONTMATTER.replace(
            "execution_topology: hybrid", "execution_topology: distributed"
        ).replace("  - Reviewer", "  - Reviewer\n  - Reviewer")
        invalid = invalid.replace(
            "delegation_policy: explicit_only", "delegation_policy: guess"
        ).replace(
            "convergence_profile: iterative_convergence_standard",
            "convergence_profile: custom",
        )
        errors, _ = self.run_check(invalid)
        self.assertGreaterEqual(len(errors), 4)
        self.assertTrue(any("execution_topology" in error for error in errors))
        self.assertTrue(any("duplicates" in error for error in errors))
        self.assertTrue(any("delegation_policy" in error for error in errors))
        self.assertTrue(any("convergence_profile" in error for error in errors))

    def test_unknown_model_profile_is_rejected(self) -> None:
        invalid = VALID_FRONTMATTER.replace(
            "model_profile: reasoning:high | standard:medium", "model_profile: banana"
        )
        errors, _ = self.run_check(invalid)
        self.assertTrue(any("model_profile" in error for error in errors))

    def test_optional_role_assignments_must_use_model_levels(self) -> None:
        invalid = VALID_FRONTMATTER.replace(
            "---\n\n# Test workbook",
            "role_assignments:\n  reviewer: maximum\n---\n\n# Test workbook",
        )
        errors, _ = self.run_check(invalid)
        self.assertTrue(any("role_assignments" in error for error in errors))

    def test_required_routing_fields_cannot_be_empty(self) -> None:
        invalid = VALID_FRONTMATTER.replace(
            "model_profile: reasoning:high | standard:medium", "model_profile: ''"
        ).replace(
            "activated_lanes:\n  - Coordinator\n  - Executor\n  - Reviewer",
            "activated_lanes: []",
        )
        errors, _ = self.run_check(invalid)
        self.assertTrue(any("model_profile" in error for error in errors))
        self.assertTrue(any("activated_lanes" in error for error in errors))

    def test_missing_ai_role_is_rejected(self) -> None:
        invalid = VALID_FRONTMATTER.replace("ai_role: executor\n", "")
        errors, _ = self.run_check(invalid)
        self.assertTrue(any("ai_role" in error for error in errors))

    def test_template_passes_vs024(self) -> None:
        template = (
            Path(__file__).resolve().parents[2]
            / "01_Resources"
            / "templates"
            / "workflows"
            / "wb_template_generic.md"
        )
        errors: list[str] = []
        warnings: list[str] = []
        mod.check_required_sections(
            [str(template)],
            [
                "## Cold-Start Execution Contract",
                "## Pre-Execution Readiness Gate",
                "## Ordered Execution Queue",
                "## Verification Checklist",
                "## Selfcheck Results",
            ],
            errors,
            warnings,
            "error",
            "VS024",
        )
        mod.check_workbook_topology_contract([str(template)], errors, warnings, "error", "VS024")
        self.assertEqual(errors, [])

    def test_malformed_non_scalar_values_report_errors_without_crashing(self) -> None:
        invalid = VALID_FRONTMATTER.replace(
            "execution_topology: hybrid", "execution_topology: {kind: hybrid}"
        ).replace(
            "  - Reviewer", "  - {name: Reviewer}"
        ).replace(
            "delegation_policy: explicit_only", "delegation_policy: [explicit_only]"
        ).replace(
            "convergence_profile: iterative_convergence_standard",
            "convergence_profile: {name: standard}",
        )
        errors, _ = self.run_check(invalid)
        self.assertGreaterEqual(len(errors), 4)


class WorkbookPresenceTests(unittest.TestCase):
    """VS040: every bundle or program folder has a README and, at authority_level 3 or higher, a workbook."""

    BUNDLE = "90_Sandbox/ai_workbooks/wb_a"

    def run_check(self, files: dict[str, str], baseline: list[str] | None = None) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in files.items():
                path = Path(tmp, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            errors: list[str] = []
            warnings: list[str] = []
            mod.check_workbook_presence(
                tmp,
                list(mod._DEFAULT_CONTAINER_GLOBS),
                3,
                "wb_*.md",
                baseline or [],
                errors,
                warnings,
                "error",
                "VS040",
            )
            return errors

    def readme(self, level_line: str) -> dict[str, str]:
        return {f"{self.BUNDLE}/README.md": f"---\n{level_line}\n---\n# A\n"}

    def test_level_3_readme_without_workbook_is_flagged(self) -> None:
        errors = self.run_check(self.readme("authority_level: 3"))
        self.assertEqual(len(errors), 1)
        self.assertIn("VS040", errors[0])

    def test_a_workbook_satisfies_the_folder(self) -> None:
        files = self.readme("authority_level: 3")
        files[f"{self.BUNDLE}/wb_x.md"] = "x"
        self.assertEqual(self.run_check(files), [])

    def test_nested_workbook_satisfies_a_program(self) -> None:
        files = {
            "90_Sandbox/ai_workbooks/work_program_p/README.md": "---\nauthority_level: 4\n---\n",
            "90_Sandbox/ai_workbooks/work_program_p/work_packets/b/wb_x.md": "x",
        }
        self.assertEqual(self.run_check(files), [])

    def test_level_below_3_needs_no_workbook(self) -> None:
        self.assertEqual(self.run_check(self.readme("authority_level: 2")), [])

    def test_missing_readme_is_flagged(self) -> None:
        errors = self.run_check({f"{self.BUNDLE}/notes.md": "x"})
        self.assertEqual(len(errors), 1)
        self.assertIn("no README.md", errors[0])

    def test_missing_or_unreadable_level_counts_as_level_3(self) -> None:
        for readme in (
            "---\nstatus: active\n---\n",
            "---\nauthority_level: TBD\n---\n",
            "---\nauthority_level: # 0-4\n---\n",
            "# no frontmatter\n",
        ):
            errors = self.run_check({f"{self.BUNDLE}/README.md": readme})
            self.assertEqual(len(errors), 1, readme)
            self.assertIn("needs at least one", errors[0])
            with_workbook = {f"{self.BUNDLE}/README.md": readme, f"{self.BUNDLE}/wb_x.md": "x"}
            self.assertEqual(self.run_check(with_workbook), [], readme)

    def test_level_forms_that_carry_a_number_are_read(self) -> None:
        for value in ("3", '"3"', "Level 3", "3  # note", "L3"):
            errors = self.run_check(self.readme(f"authority_level: {value}"))
            self.assertEqual(len(errors), 1, value)
        self.assertEqual(self.run_check(self.readme("authority_level: Level 2")), [])

    def test_bom_is_skipped_and_nested_keys_do_not_override(self) -> None:
        bom = self.run_check({f"{self.BUNDLE}/README.md": "\ufeff---\nauthority_level: 3\n---\n"})
        self.assertEqual(len(bom), 1)
        nested = self.run_check(
            {f"{self.BUNDLE}/README.md": "---\nauthority_level: 3\nother:\n  authority_level: 2\n---\n"}
        )
        self.assertEqual(len(nested), 1)

    def test_workbook_in_a_sibling_folder_does_not_count(self) -> None:
        files = self.readme("authority_level: 3")
        files["90_Sandbox/ai_workbooks/wb_b/wb_x.md"] = "x"
        self.assertEqual(len(self.run_check(files)), 2)  # wb_a lacks a workbook; wb_b lacks a README

    def test_loose_files_and_unrelated_folders_are_ignored(self) -> None:
        files = {"90_Sandbox/ai_workbooks/wb_loose.md": "x", "90_Sandbox/ai_workbooks/notes/README.md": "x"}
        self.assertEqual(self.run_check(files), [])

    def test_baseline_exclude_skips_a_listed_folder(self) -> None:
        files = {f"{self.BUNDLE}/notes.md": "x"}
        self.assertEqual(self.run_check(files, baseline=[self.BUNDLE]), [])

    def test_nested_and_differently_named_readmes_at_level_3_need_their_own_workbook(self) -> None:
        files = self.readme("authority_level: 3")
        files[f"{self.BUNDLE}/wb_x.md"] = "x"
        files[f"{self.BUNDLE}/sub/README.md"] = "---\nauthority_level: 3\n---\n"
        files["90_Sandbox/ai_workbooks/audit_x/README.md"] = "---\nauthority_level: 3\n---\n"
        files["90_Sandbox/ai_workbooks/audit_y/README.md"] = "---\nauthority_level: 2\n---\n"
        self.assertEqual(len(self.run_check(files)), 2)


class RunbundleCompletenessTests(unittest.TestCase):
    """VS019: a runbundle folder carries the files the guides list."""

    def test_runbundle_missing_manifest_is_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp, "00_Admin/runbooks/rnb_x")
            bundle.mkdir(parents=True)
            (bundle / "README.md").write_text("x", encoding="utf-8")
            errors: list[str] = []
            warnings: list[str] = []
            mod.check_program_completeness(
                "",
                [],
                [],
                [],
                errors,
                warnings,
                "error",
                tmp,
                runbundle_globs=["00_Admin/runbooks/rnb_*"],
                required_runbundle_files=["README.md", "manifest.yaml"],
            )
            self.assertEqual(len(errors), 1)
            self.assertIn("manifest.yaml", errors[0])

    def test_a_loose_runbook_file_is_not_a_runbundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "00_Admin/runbooks").mkdir(parents=True)
            Path(tmp, "00_Admin/runbooks/rnb_loose.md").write_text("x", encoding="utf-8")
            errors: list[str] = []
            warnings: list[str] = []
            mod.check_program_completeness(
                "", [], [], [], errors, warnings, "error", tmp,
                runbundle_globs=["00_Admin/runbooks/rnb_*"],
                required_runbundle_files=["README.md", "manifest.yaml"],
            )
            self.assertEqual(errors, [])


class BundleFileBudgetTests(unittest.TestCase):
    """VS041: a bundle folder holds at most file_budget files."""

    BUNDLE = "90_Sandbox/ai_workbooks/wb_a"

    def run_check(self, files: dict[str, str], budget: int = 3) -> tuple[list[str], list[str]]:
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in files.items():
                path = Path(tmp, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            errors: list[str] = []
            warnings: list[str] = []
            mod.check_bundle_file_budget(
                tmp, list(mod._DEFAULT_BUNDLE_GLOBS), budget, [], errors, warnings, "warning", "VS041"
            )
            return errors, warnings

    def many(self, count: int) -> dict[str, str]:
        return {f"{self.BUNDLE}/n{i}.md": "x" for i in range(count)}

    def test_over_budget_bundle_warns_without_failing(self) -> None:
        errors, warnings = self.run_check(self.many(4))
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("VS041", warnings[0])

    def test_within_budget_passes(self) -> None:
        self.assertEqual(self.run_check(self.many(3)), ([], []))

    def test_readme_file_budget_raises_the_limit(self) -> None:
        files = self.many(4)
        files[f"{self.BUNDLE}/README.md"] = "---\nfile_budget: 6  # reason: four workbooks\n---\n"
        self.assertEqual(self.run_check(files), ([], []))

    def test_nested_files_count(self) -> None:
        files = {f"{self.BUNDLE}/sub/n{i}.md": "x" for i in range(4)}
        self.assertEqual(len(self.run_check(files)[1]), 1)


class WorkbookPresenceWiringTests(unittest.TestCase):
    """The rule is enabled in the live config and reaches the engine's main()."""

    def test_rule_is_enabled_in_the_live_config(self) -> None:
        config = SCRIPT.parents[1] / "configs" / "validator" / "validator_config.yaml"
        rules = mod.parse_config(str(config))["rules"]
        self.assertTrue(any(rule.get("id") == "VS040" and rule.get("enabled") for rule in rules))
        self.assertTrue(any(rule.get("id") == "VS041" and rule.get("enabled") for rule in rules))

    def test_engine_run_from_another_directory_flags_a_bundle_without_a_workbook(self) -> None:
        config_text = (
            "version: 0.1.1\nvalidator_id: validator_v1\nrules:\n  - id: VS040\n    enabled: true\n"
            "    paths:\n      - 90_Sandbox/ai_workbooks/**/README.md\n    params:\n      severity: error\n"
        )
        config_rel = "00_Admin/configs/validator/validator_config.yaml"
        for with_workbook, expected in ((True, 0), (False, 1)):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "00_Admin/configs/validator").mkdir(parents=True)
                (root / config_rel).write_text(config_text, encoding="utf-8")
                bundle = root / "90_Sandbox/ai_workbooks/wb_b"
                bundle.mkdir(parents=True)
                (bundle / "README.md").write_text("---\nauthority_level: 3\n---\n", encoding="utf-8")
                if with_workbook:
                    (bundle / "wb_x.md").write_text("x\n", encoding="utf-8")
                run = subprocess.run(
                    [
                        sys.executable, str(SCRIPT), "--repo-root", ".", "--structure-root", str(root),
                        "--config", config_rel,
                    ],
                    cwd=root,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(run.returncode, expected, run.stdout + run.stderr)


class CompletionEvidenceTests(unittest.TestCase):
    """VS042 completeness and VS043 review on a two-workbook bundle."""

    BUNDLE = "90_Sandbox/ai_workbooks/wb_a"
    FIRST = f"{BUNDLE}/wb_first.md"
    REVIEW = f"{BUNDLE}/review_first.md"
    DRAFT = f"{BUNDLE}/drafts/wb_first/note.md"

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def workbook(
        self,
        name: str = "wb_first",
        status: str = "completed",
        consumer: str = "test run",
        rows: str = "",
        review_ref: str | None = None,
        created: str = "2027-01-05",
        level: int = 3,
    ) -> None:
        self.write(
            f"{self.BUNDLE}/{name}.md",
            f"---\nid: {name}\nowner: ai_ops\nstatus: {status}\ncreated: {created}\n"
            f"authority_level: {level}\nreview_ref: {review_ref or self.REVIEW}\n---\n# W\n\n"
            "## Outputs and Target Files\n\n| Path | Change | Consumer |\n| --- | --- | --- |\n"
            f"| `a.py` | edit | {consumer} |\n\n"
            f"## Draft and Script Dispositions\n\n| Item | Disposition |\n| --- | --- |\n{rows}",
        )

    def report(self, verdict: str = "Pass", reviewer: str = "Claude Opus", target: str | None = None) -> None:
        self.write(
            self.REVIEW,
            f"---\nstatus: completed\nreviewer: {reviewer}\nprovenance: reviewer_authored\n"
            f"workbook_ref: {target or self.FIRST}\npath_basis: repo_root\n---\n# R\n\nVerdict: {verdict}\n",
        )

    def placed_row(self) -> str:
        self.write(self.DRAFT, "draft\n")
        digest = mod._sha256_file(str(self.root / self.DRAFT))
        return f"| `drafts/wb_first/note.md` | placed: docs/note.md sha256:{digest} |\n"

    def completeness(self, name: str = FIRST, **kwargs: object) -> list[str]:
        errors: list[str] = []
        mod.check_workbook_completeness([str(self.root / name)], str(self.root), errors, **kwargs)
        return errors

    def review(self, **kwargs: object) -> list[str]:
        errors: list[str] = []
        mod.check_workbook_review([str(self.root / self.FIRST)], str(self.root), errors, **kwargs)
        return errors

    def assert_one(self, errors: list[str], fragment: str) -> None:
        self.assertEqual(len(errors), 1, errors)
        self.assertIn(fragment, errors[0])

    def test_complete_workbook_passes_both_rules(self) -> None:
        self.workbook(rows=self.placed_row())
        self.report()
        self.assertEqual(self.completeness() + self.review(), [])

    def test_acceptable_with_notes_passes(self) -> None:
        self.workbook()
        self.report(verdict="Acceptable with notes")
        self.assertEqual(self.review(), [])

    def test_report_filled_from_the_template_passes(self) -> None:
        template = SCRIPT.parents[2] / "01_Resources/templates/workflows/peer_review_template.md"
        text = template.read_text(encoding="utf-8").split("## Review Timing Patterns")[0]
        for old, new in (
            ("status: active", "status: completed"),
            ("reviewer: <agent_name>", "reviewer: Claude Opus"),
            ("workbook_ref: <path/to/workbook.md>", f"workbook_ref: {self.FIRST}"),
            ("path_basis: workspace_root", "path_basis: repo_root"),
            ("Verdict: <Pass | Acceptable with notes | Needs revision | Blocking issues>", "Verdict: Pass"),
        ):
            self.assertIn(old, text)
            text = text.replace(old, new)
        self.workbook()
        self.write(self.REVIEW, text)
        self.assertEqual(self.review(), [])

    def test_output_without_a_consumer_fails(self) -> None:
        for consumer in ("", "<who or what uses it>"):
            self.workbook(consumer=consumer)
            self.assert_one(self.completeness(), "names no consumer")

    def test_unaccounted_draft_fails(self) -> None:
        self.workbook()
        self.write(self.DRAFT, "draft\n")
        self.assert_one(self.completeness(), "has no disposition")

    def test_reason_accounts_for_a_draft(self) -> None:
        self.write(self.DRAFT, "draft\n")
        self.workbook(rows="| drafts/wb_first/note.md | superseded by the owner's text |\n")
        self.assertEqual(self.completeness(), [])

    def test_changed_draft_fails(self) -> None:
        self.workbook(rows=self.placed_row())
        self.write(self.DRAFT, "changed\n")
        self.assert_one(self.completeness(), "no longer matches")

    def test_later_target_edit_passes(self) -> None:
        self.workbook(rows=self.placed_row())
        self.write("docs/note.md", "edited after completion\n")
        self.assertEqual(self.completeness(), [])

    def test_open_siblings_draft_does_not_fail_a_completed_workbook(self) -> None:
        self.workbook()
        self.workbook("wb_second", status="active")
        self.write(f"{self.BUNDLE}/drafts/wb_second/other.md", "x\n")
        self.write(f"{self.BUNDLE}/helper.py", "x\n")
        self.assertEqual(self.completeness(), [])

    def test_loose_script_is_checked_once_every_workbook_is_completed(self) -> None:
        self.workbook()
        self.workbook("wb_second")
        self.write(f"{self.BUNDLE}/helper.py", "x\n")
        self.assert_one(self.completeness(), "'helper.py' has no disposition")
        self.workbook("wb_second", rows="| helper.py | one-off probe, not reused |\n")
        self.assertEqual(self.completeness(), [])

    def test_missing_review_fails(self) -> None:
        self.workbook(review_ref="null")
        self.assert_one(self.review(), "names no review_ref")
        self.workbook()
        self.assert_one(self.review(), "evidence does not exist")

    def test_blocking_review_fails(self) -> None:
        self.workbook()
        for verdict in ("Needs revision", "Blocking issues"):
            self.report(verdict=verdict)
            self.assert_one(self.review(), "passing verdict")

    def test_report_for_another_workbook_fails(self) -> None:
        self.workbook()
        self.report(target=f"{self.BUNDLE}/wb_second.md")
        self.assert_one(self.review(), "exact workbook")

    def test_reviewer_equal_to_owner_fails(self) -> None:
        self.workbook()
        self.report(reviewer="AI_OPS")
        self.assert_one(self.review(), "distinct from workbook owner")

    def test_level_below_3_needs_no_review(self) -> None:
        self.workbook(level=2, review_ref="null")
        self.assertEqual(self.review(), [])

    def test_scope_follows_status_and_rule_date(self) -> None:
        for status, created in (("active", "2027-01-05"), ("completed", "2026-12-30")):
            self.workbook(status=status, created=created, consumer="", review_ref="null")
            self.assertEqual(
                self.completeness(created_after="2026-12-30") + self.review(created_after="2026-12-30"), []
            )
        self.workbook(status="active", consumer="", review_ref="null")
        self.assert_one(self.completeness(require_claim=False), "names no consumer")
        self.assert_one(self.review(require_claim=False), "names no review_ref")

    def edit(self, name: str, old: str, new: str) -> None:
        text = (self.root / name).read_text(encoding="utf-8")
        self.assertIn(old, text)
        self.write(name, text.replace(old, new, 1))

    def test_nested_status_line_does_not_skip_the_rules(self) -> None:
        for extra in ("related:\n  status: done\n", "description: >-\n  status: of the thing\n"):
            self.workbook(consumer="", review_ref="null")
            self.edit(self.FIRST, "owner: ai_ops\n", "owner: ai_ops\n" + extra)
            self.assert_one(self.completeness(), "names no consumer")
            self.assert_one(self.review(), "names no review_ref")

    def test_repeated_or_unreadable_claim_field_is_reported(self) -> None:
        for bad in ("status: completed\nstatus: completed\n", "status: [completed]\n"):
            self.workbook()
            self.edit(self.FIRST, "status: completed\n", bad)
            self.assert_one(self.completeness(), "unreadable or repeated")
            self.assert_one(self.review(), "unreadable or repeated")

    def test_other_completion_claims_are_enforced(self) -> None:
        for claim in ("execution_status: completed", "completion_state: ready_for_receipt"):
            self.workbook(status="active", consumer="", review_ref="null")
            self.edit(self.FIRST, "status: active\n", f"status: active\n{claim}\n")
            self.assert_one(self.completeness(), "names no consumer")
            self.assert_one(self.review(), "names no review_ref")

    def test_omitted_created_and_authority_level_stay_in_scope(self) -> None:
        self.workbook(consumer="", review_ref="null")
        self.edit(self.FIRST, "created: 2027-01-05\n", "")
        self.edit(self.FIRST, "authority_level: 3\n", "")
        self.assert_one(self.completeness(created_after="2026-12-30"), "names no consumer")
        self.assert_one(self.review(created_after="2026-12-30"), "names no review_ref")

    def test_report_status_and_provenance_are_required(self) -> None:
        for old, new in (("status: completed", "status: active"), ("reviewer_authored", "relay")):
            self.workbook()
            self.report()
            self.edit(self.REVIEW, old, new)
            self.assert_one(self.review(), "status completed" if old.startswith("status") else "reviewer_authored")

    def test_deleted_draft_with_a_placed_row_fails(self) -> None:
        self.workbook(rows=self.placed_row())
        (self.root / self.DRAFT).unlink()
        self.assert_one(self.completeness(), "draft is missing")

    def test_notes_file_named_like_a_workbook_does_not_hold_the_bundle_open(self) -> None:
        self.workbook()
        self.write(f"{self.BUNDLE}/wb_first_compacted_context.md", "# notes\n")
        self.write(f"{self.BUNDLE}/helper.py", "x\n")
        self.assert_one(self.completeness(), "'helper.py' has no disposition")

    def test_sibling_missing_id_or_status_still_holds_the_bundle_open(self) -> None:
        self.workbook()
        self.write(f"{self.BUNDLE}/helper.py", "x\n")
        for text in ("---\nstatus: active\n---\n", "---\nid: wb_b\n---\n## Ordered Execution Queue\n"):
            self.write(f"{self.BUNDLE}/wb_b.md", text)
            self.assertEqual(self.completeness(), [], text)

    def test_consumer_table_without_a_path_column_is_checked(self) -> None:
        self.workbook()
        self.edit(self.FIRST, "## Draft and", "| File | Consumer |\n| --- | --- |\n| b.py | |\n\n## Draft and")
        self.assert_one(self.completeness(), "output 'b.py' names no consumer")

    def test_nested_workbook_dispositions_count_for_the_parent(self) -> None:
        self.workbook()
        self.write(f"{self.BUNDLE}/sub/run.py", "x\n")
        self.write(f"{self.BUNDLE}/sub/drafts/wb_child/probe.py", "x\n")
        self.write(
            f"{self.BUNDLE}/sub/wb_child.md",
            "---\nid: wb_child\nstatus: completed\n---\n## Draft and Script Dispositions\n\n"
            "| Item | Disposition |\n| --- | --- |\n| run.py | one-off |\n",
        )
        self.assertEqual(self.completeness(), [])

    def test_helper_table_in_outputs_is_not_read_as_outputs(self) -> None:
        self.workbook()
        helper_table = "### Notes\n\n| Term | Meaning |\n| --- | --- |\n| a | b |\n\n"
        self.edit(self.FIRST, "## Draft and", helper_table + "## Draft and")
        self.assertEqual(self.completeness(), [])
        self.edit(self.FIRST, "| Path | Change | Consumer |", "| Item | Change | User |")
        self.assert_one(self.completeness(), "Path or Consumer column")

    def test_only_the_verdict_line_is_checked_and_the_template_says_so(self) -> None:
        self.workbook()
        self.report()
        self.edit(self.REVIEW, "# R\n", "# R\n\nStatus: Blocking issues\n")
        self.assertEqual(self.review(), [])
        template = SCRIPT.parents[2] / "01_Resources/templates/workflows/peer_review_template.md"
        self.assertIn("Only the `Verdict:` line is checked", template.read_text(encoding="utf-8"))

    def test_live_config_and_engine_reject_a_bad_workbook(self) -> None:
        live = mod.parse_config(str(SCRIPT.parents[1] / "configs/validator/validator_config.yaml"))
        rules = {rule["id"]: rule for rule in live["rules"]}
        for rule_id in ("VS042", "VS043"):
            self.assertEqual(rules[rule_id]["params"]["created_after"], "2026-12-30")
            bad = {"validator_id": "validator_v1", "version": "0.1.0", "rules": [{"id": rule_id, "enabled": True}]}
            self.assertTrue(mod.validate_config_envelope(bad, "c.yaml", "C:/repo"))
        config_rel = "00_Admin/configs/validator/validator_config.yaml"
        self.write(
            config_rel,
            "version: 0.1.0\nvalidator_id: validator_v1\nrules:\n" + "".join(
                f"  - id: {rule_id}\n    enabled: true\n    paths:\n      - 90_Sandbox/ai_workbooks/**/wb_*.md\n"
                "    params:\n      created_after: 2026-12-30\n"
                for rule_id in ("VS042", "VS043")
            ),
        )
        self.workbook(consumer="", review_ref="null")
        run = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo-root", ".", "--structure-root", str(self.root),
             "--config", config_rel],
            cwd=self.root, capture_output=True, text=True,
        )
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("VS042", run.stdout)
        self.assertIn("VS043", run.stdout)


class EngineSharingTests(unittest.TestCase):
    """The engine runs from ai_ops against a governed repo's own root and config."""

    def test_config_version_used_by_governed_repos_is_accepted(self) -> None:
        self.assertIn("0.1.1", mod.SUPPORTED_CONFIG_VERSIONS)
        self.assertNotIn("0.2.0", mod.SUPPORTED_CONFIG_VERSIONS)

    def test_envelope_rejects_a_bare_wildcard_baseline_and_a_bad_level(self) -> None:
        def problems(rule: dict) -> list[str]:
            config = {"validator_id": "validator_v1", "version": "0.1.1", "rules": [rule]}
            return mod.validate_config_envelope(config, "config.yaml", "C:/repo")

        def with_params(rule_id: str, **params: object) -> dict:
            return {"id": rule_id, "enabled": True, "params": params}

        self.assertTrue(problems(with_params("VS003", baseline_exclude=["*"])))
        self.assertTrue(problems(with_params("VS003", baseline_exclude=["../x"])))
        self.assertFalse(problems(with_params("VS003", baseline_exclude=["docs/a.md"])))
        self.assertTrue(problems(with_params("VS040", min_authority_level="high")))
        self.assertTrue(problems(with_params("VS041", default_file_budget="many")))

    def test_relative_repo_root_resolves_against_the_caller_directory(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as tmp:
            previous = os.getcwd()
            os.chdir(tmp)
            try:
                resolved = mod.resolve_repo_root(".", "C:/somewhere/else")
            finally:
                os.chdir(previous)
            self.assertEqual(os.path.normcase(resolved), os.path.normcase(os.path.realpath(tmp)))

    def test_baseline_exclude_in_the_config_skips_listed_files(self) -> None:
        config_rel = "00_Admin/configs/validator/validator_config.yaml"
        base = (
            "version: 0.1.1\nvalidator_id: validator_v1\nrules:\n  - id: VS003\n    enabled: true\n"
            "    paths:\n      - docs/*.md\n"
        )
        for baseline, expected in (("    params:\n      baseline_exclude:\n        - docs/legacy.md\n", 0), ("", 1)):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "00_Admin/configs/validator").mkdir(parents=True)
                (root / config_rel).write_text(base + baseline, encoding="utf-8")
                (root / "docs").mkdir()
                (root / "docs/legacy.md").write_text("---\ntitle: x\n---\n# x\n", encoding="utf-8")
                (root / "docs/ok.md").write_text("---\nstatus: active\n---\n# ok\n", encoding="utf-8")
                run = subprocess.run(
                    [
                        sys.executable, str(SCRIPT), "--repo-root", ".", "--structure-root", str(root),
                        "--config", config_rel,
                    ],
                    cwd=root,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(run.returncode, expected, run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()
