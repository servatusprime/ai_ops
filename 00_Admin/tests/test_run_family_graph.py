"""Unittest coverage for run-family validation, resolution, and views."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

ADMIN = Path(__file__).resolve().parents[1]
SCRIPTS = ADMIN / "scripts"
FIXTURES = Path(__file__).parent / "fixtures" / "run_family"
VALID = FIXTURES / "run_family_shared_valid.yaml"
TEST_TEMP_ROOT = ADMIN.parent.parent / "tmp" / "test_run_family_graph"


def load_module(name: str):
    path = SCRIPTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


validator = load_module("validate_run_family_graph")
resolver = load_module("resolve_run_family")
generator = load_module("generate_run_family_views")
repo_validator = load_module("validate_repo_rules")


def load(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def ensure_sibling_ai_ops_fixture(root: Path) -> None:
    target = (
        root.resolve().parent
        / "ai_ops/00_Admin/scripts/generate_run_family_views.py"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("# fixture generator target\n", encoding="utf-8")


def contained_temporary_directory() -> tempfile.TemporaryDirectory:
    """Create test scratch under the repository-contained workspace temp root."""
    TEST_TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT, prefix="run-family-")


def assert_contained_paths(container: Path, *paths: Path) -> None:
    """Fail if fixture outputs resolve outside the test's contained container."""
    base = container.resolve(strict=True)
    for path in paths:
        resolved = path.resolve(strict=False)
        try:
            resolved.relative_to(base)
        except ValueError as exc:
            raise AssertionError(
                f"fixture path escaped contained root: {resolved} not under {base}"
            ) from exc


class RunFamilyGraphTests(unittest.TestCase):
    def test_r5_registry_authority_is_configured_not_self_declared(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            registry = root / generator.DEFAULT_TARGETS["registry"]
            registry.parent.mkdir(parents=True)
            registry.write_text("generated_by: untrusted/local.py\n", encoding="utf-8")
            with (
                mock.patch.object(generator, "render_maps", return_value={}),
                mock.patch.object(generator, "stale_maps", side_effect=lambda _: []),
                mock.patch.object(generator, "graph_from_manifests", return_value={}),
                mock.patch.object(generator, "build_views", return_value={}),
                mock.patch.object(generator, "check_views", return_value=["registry"]) as check,
            ):
                self.assertEqual(generator.stale_order_views(root, []), ["registry"])
                check.assert_called_once()
                check.reset_mock()
                self.assertEqual(generator.stale_order_views(root, [], registry_owner="local"), [])
                check.assert_not_called()
                with self.assertRaises(ValueError):
                    generator.stale_order_views(root, [], registry_owner="unknown")
    def test_vs036_orchestrates_contract_and_drift_checks(self):
        completed = subprocess.CompletedProcess([], 0, stdout="pass", stderr="")
        with mock.patch.object(
            repo_validator.subprocess, "run", side_effect=[completed, completed]
        ) as run:
            errors = []
            repo_validator.check_run_family_graph_contract(
                {
                    "validator_script": "00_Admin/scripts/validate_run_family_graph.py",
                    "generator_script": "00_Admin/scripts/generate_run_family_views.py",
                    "registry": "00_Admin/runbooks/run_family_registry.yaml",
                    "runbooks_readme": "00_Admin/runbooks/README.md",
                },
                str(ADMIN.parent),
                errors,
            )
        self.assertEqual(errors, [])
        self.assertEqual(run.call_count, 2)
        validator_command = run.call_args_list[0].args[0]
        generator_command = run.call_args_list[1].args[0]
        self.assertIn("--discover", validator_command)
        self.assertIn("--check-files", validator_command)
        self.assertIn("--check", generator_command)

    def test_track_b_ranges_and_both_reuse_levels(self):
        graph = validator.validate_graph(load(VALID))
        edges = {
            (edge["consumer_id"], edge["provider_id"]): edge
            for edge in graph["consumes"]
        }
        self.assertEqual(
            edges[("runprogram-alpha", "runbundle-shared")]["version_constraint"],
            ">=1.2,<2",
        )
        self.assertEqual(
            edges[("runbundle-shared", "runbook-shared")]["version_constraint"],
            ">=2,<3",
        )
        self.assertIn(("runprogram-beta", "runbundle-shared"), edges)
        self.assertIn(("runbundle-secondary", "runbook-shared"), edges)
        alpha_edge = edges[("runprogram-alpha", "runbundle-shared")]
        self.assertTrue(alpha_edge["gates"])
        self.assertTrue(alpha_edge["entry_artifacts"])
        self.assertTrue(alpha_edge["exit_artifacts"])
        self.assertEqual(
            alpha_edge["idempotency"]["key_fields"], ["run_instance_id"]
        )

    def test_manifest_unknown_top_level_field_fails_closed(self):
        with contained_temporary_directory() as tmp:
            path = Path(tmp) / "manifest.yaml"
            path.write_text(
                """manifest_version: '0.1.0'
artifact_id: runprogram-alpha
artifact_kind: runprogram
canonical_home: 00_Admin/runbooks/runprogram-alpha/README.md
artifact_version: 1.0.0
interface_version: 1.0.0
lifecycle: active
promotion_target: 00_Admin/runbooks/runprogram-alpha/README.md
promotion_gate: requestor approval
steward: repo_maintainers
content_sha256: 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
entry_artifacts: []
consumes: []
parameter_profiles: {}
routes: []
""",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                validator.ContractError,
                "unsupported manifest fields: routes",
            ):
                validator.graph_from_manifests([path])

    def test_manifest_required_fields_and_types_fail_closed(self):
        base = """manifest_version: '0.1.0'
artifact_id: runprogram-alpha
artifact_kind: runprogram
canonical_home: 00_Admin/runbooks/runprogram-alpha/README.md
artifact_version: 1.0.0
interface_version: 1.0.0
lifecycle: active
promotion_target: 00_Admin/runbooks/runprogram-alpha/README.md
promotion_gate: requestor approval
steward: repo_maintainers
content_sha256: 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
entry_artifacts: []
consumes: []
parameter_profiles: {}
"""
        with contained_temporary_directory() as tmp:
            path = Path(tmp) / "manifest.yaml"

            path.write_text(base.replace("consumes: []\n", ""), encoding="utf-8")
            with self.assertRaisesRegex(
                validator.ContractError, "missing manifest fields: consumes"
            ):
                validator.graph_from_manifests([path])

            path.write_text(base.replace("consumes: []", "consumes: null"), encoding="utf-8")
            with self.assertRaisesRegex(
                validator.ContractError, "manifest consumes must be a list"
            ):
                validator.graph_from_manifests([path])

            path.write_text(
                base.replace("parameter_profiles: {}", "parameter_profiles: null"),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                validator.ContractError,
                "manifest parameter_profiles must be a mapping",
            ):
                validator.graph_from_manifests([path])

    def test_legacy_manifest_fields_are_optional_but_validated(self):
        base = """manifest_version: '0.1.0'
artifact_id: runbook-legacy
artifact_kind: runbook
canonical_home: 02_Modules/example/docs/runbooks/runbook-legacy/README.md
artifact_version: 1.0.0
interface_version: 1.0.0
lifecycle: active
steward: repo_maintainers
content_sha256: 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
consumes: []
parameter_profiles: {}
"""
        with contained_temporary_directory() as tmp:
            path = Path(tmp) / "manifest.yaml"
            path.write_text(base, encoding="utf-8")
            graph = validator.graph_from_manifests([path])
            self.assertEqual(graph["artifacts"][0]["artifact_id"], "runbook-legacy")

            path.write_text(
                base + "entry_artifacts: [7]\n", encoding="utf-8"
            )
            with self.assertRaisesRegex(
                validator.ContractError,
                "entry_artifacts must be a string array",
            ):
                validator.graph_from_manifests([path])

            path.write_text(base + "promotion_gate: ''\n", encoding="utf-8")
            with self.assertRaisesRegex(
                validator.ContractError,
                "manifest promotion_gate must be a non-empty string",
            ):
                validator.graph_from_manifests([path])

    def test_version_range_evaluation_is_sole_provider_only(self):
        self.assertTrue(validator.version_satisfies(">=1.2,<2", "1.2.0"))
        self.assertTrue(validator.version_satisfies(">=2,<3", "2.0.0"))
        self.assertFalse(validator.version_satisfies(">=2,<3", "1.2.0"))
        graph = load(VALID)
        graph["consumes"][0]["version_constraint"] = ">=2,<3"
        with self.assertRaisesRegex(
            validator.ContractError, "version constraint not satisfied"
        ):
            validator.validate_graph(graph)

    def test_all_negative_fixtures_fail(self):
        cases = {
            "run_family_duplicate_home.yaml": "duplicate canonical_home",
            "run_family_missing_home.yaml": "missing fields: canonical_home",
            "run_family_cycle.yaml": "consumption cycle",
            "run_family_incompatible_interface.yaml": "incompatible interface",
            "run_family_manual_reverse_index.yaml": "top-level consumed_by",
            "run_family_copied_fork.yaml": "copied implementation hash",
        }
        for filename, message in cases.items():
            with self.subTest(filename=filename):
                with self.assertRaisesRegex(validator.ContractError, message):
                    validator.validate_graph(
                        load(FIXTURES / "negative" / filename)
                    )

    def test_hidden_parent_default_fails(self):
        graph = load(VALID)
        target = next(
            row for row in graph["artifacts"]
            if row["artifact_id"] == "runbundle-shared"
        )
        target["canonical_home"] = (
            "00_Admin/runbooks/run_program_alpha/"
            "run_bundles/rnb_shared/manifest.yaml"
        )
        with self.assertRaisesRegex(
            validator.ContractError, "hidden parent default"
        ):
            validator.validate_graph(graph)

    def test_retired_module_runbook_home_fails(self):
        graph = load(VALID)
        target = next(
            row for row in graph["artifacts"]
            if row["artifact_id"] == "runbook-shared"
        )
        target["canonical_home"] = (
            "02_Modules/example/runbooks/rb_shared.md"
        )
        with self.assertRaisesRegex(
            validator.ContractError, "retired module runbooks home"
        ):
            validator.validate_graph(graph)

    def test_alias_records_and_fields_fail_closed(self):
        graph = load(VALID)
        graph["aliases"] = [{"alias_id": "old-runbook"}]
        with self.assertRaisesRegex(
            validator.ContractError, "unsupported top-level fields: aliases"
        ):
            validator.validate_graph(graph)

        graph = load(VALID)
        graph["artifacts"][0]["alias_id"] = "old-runprogram"
        with self.assertRaisesRegex(
            validator.ContractError, "unsupported fields: alias_id"
        ):
            validator.validate_graph(graph)

        graph = load(VALID)
        graph["consumes"][0]["alias_id"] = "old-edge"
        with self.assertRaisesRegex(
            validator.ContractError, "unsupported fields: alias_id"
        ):
            validator.validate_graph(graph)

    def test_missing_affected_consumer_disposition_fails(self):
        graph = validator.validate_graph(load(VALID))
        receipt = load(FIXTURES / "run_receipt_valid.yaml")
        receipt["affected_consumers"] = [
            row for row in receipt["affected_consumers"]
            if row["consumer_id"] != "runprogram-beta"
        ]
        with self.assertRaisesRegex(
            validator.ContractError,
            "missing affected-consumer disposition: runprogram-beta",
        ):
            validator.validate_affected_consumer_dispositions(
                graph, receipt, {"runbook-shared"}
            )

    def test_provider_receipt_valid_passes(self):
        receipt = load(FIXTURES / "provider_receipt_valid.yaml")
        self.assertIsNone(validator.validate_provider_receipt(receipt))

    def test_provider_receipt_negatives_fail(self):
        base = load(FIXTURES / "provider_receipt_valid.yaml")

        unknown_top_level = {**base, "operator_note": "not in schema"}
        with self.assertRaisesRegex(
            validator.ContractError,
            "provider receipt has unsupported fields: operator_note",
        ):
            validator.validate_provider_receipt(unknown_top_level)

        unknown_nested = {**base}
        unknown_nested["validated_capabilities"] = [
            {"capability": "x", "evidence_ref": "e", "status": "pass"}
        ]
        with self.assertRaisesRegex(
            validator.ContractError,
            r"capability\[0\] has unsupported fields: status",
        ):
            validator.validate_provider_receipt(unknown_nested)

        incomplete = {**base}
        del incomplete["substantiated_by"]
        with self.assertRaisesRegex(
            validator.ContractError, "missing fields: substantiated_by"
        ):
            validator.validate_provider_receipt(incomplete)

        bad_capability = {**base, "validated_capabilities": [{"capability": "x"}]}
        with self.assertRaisesRegex(
            validator.ContractError, r"capability\[0\] needs capability and evidence_ref"
        ):
            validator.validate_provider_receipt(bad_capability)

        bad_authority = {**base, "authority": "canonical"}
        with self.assertRaisesRegex(
            validator.ContractError, "authority must be derived_non_authoritative"
        ):
            validator.validate_provider_receipt(bad_authority)

        bad_capability_type = {
            **base,
            "validated_capabilities": [{"capability": 1, "evidence_ref": "e"}],
        }
        with self.assertRaisesRegex(
            validator.ContractError, r"capability\[0\] needs capability and evidence_ref"
        ):
            validator.validate_provider_receipt(bad_capability_type)

        bad_artifact_type = {**base, "entry_artifacts": [7]}
        with self.assertRaisesRegex(
            validator.ContractError, "entry_artifacts must be a string array"
        ):
            validator.validate_provider_receipt(bad_artifact_type)

    def test_intake_receipt_valid_passes(self):
        receipt = load(FIXTURES / "intake_receipt_valid.yaml")
        self.assertIsNone(validator.validate_intake_receipt(receipt))

    def test_intake_receipt_negatives_fail(self):
        no_disposition = load(FIXTURES / "intake_receipt_valid.yaml")
        del no_disposition["items"][0]["disposition"]
        with self.assertRaisesRegex(
            validator.ContractError, "disposition must be one of"
        ):
            validator.validate_intake_receipt(no_disposition)

        unknown_top_level = load(FIXTURES / "intake_receipt_valid.yaml")
        unknown_top_level["operator_note"] = "not in schema"
        with self.assertRaisesRegex(
            validator.ContractError,
            "intake receipt has unsupported fields: operator_note",
        ):
            validator.validate_intake_receipt(unknown_top_level)

        unknown_nested = load(FIXTURES / "intake_receipt_valid.yaml")
        unknown_nested["items"][0]["provenance"]["timestamp"] = "not in schema"
        with self.assertRaisesRegex(
            validator.ContractError,
            r"intake item existing_ground.xml provenance has unsupported fields: timestamp",
        ):
            validator.validate_intake_receipt(unknown_nested)

        no_provenance = load(FIXTURES / "intake_receipt_valid.yaml")
        del no_provenance["items"][0]["provenance"]
        with self.assertRaisesRegex(
            validator.ContractError, "missing provenance"
        ):
            validator.validate_intake_receipt(no_provenance)

        admitted_no_evidence = load(FIXTURES / "intake_receipt_valid.yaml")
        del admitted_no_evidence["items"][0]["evidence_ref"]
        with self.assertRaisesRegex(
            validator.ContractError, "requires evidence_ref"
        ):
            validator.validate_intake_receipt(admitted_no_evidence)

        negative_size = load(FIXTURES / "intake_receipt_valid.yaml")
        negative_size["items"][0]["provenance"]["size_bytes"] = -1
        with self.assertRaisesRegex(
            validator.ContractError, "size_bytes must be a non-negative integer"
        ):
            validator.validate_intake_receipt(negative_size)

        integer_provider = load(FIXTURES / "intake_receipt_valid.yaml")
        integer_provider["provider_id"] = 7
        with self.assertRaisesRegex(
            validator.ContractError, "provider_id must be a non-empty string"
        ):
            validator.validate_intake_receipt(integer_provider)

        invalid_evidence_ref = load(FIXTURES / "intake_receipt_valid.yaml")
        invalid_evidence_ref["items"][0]["disposition"] = "reference_only"
        invalid_evidence_ref["items"][0]["evidence_ref"] = 7
        with self.assertRaisesRegex(
            validator.ContractError,
            "evidence_ref must be a non-empty string",
        ):
            validator.validate_intake_receipt(invalid_evidence_ref)

    def test_execution_graph_valid_passes(self):
        graph = load(FIXTURES / "execution_graph_valid.yaml")
        self.assertIsNone(validator.validate_execution_graph(graph))

    def test_execution_graph_negatives_fail(self):
        no_owner = load(FIXTURES / "execution_graph_valid.yaml")
        del no_owner["reasoning_owner"]
        with self.assertRaisesRegex(
            validator.ContractError, "missing fields: reasoning_owner"
        ):
            validator.validate_execution_graph(no_owner)

        agentic_no_pack = load(FIXTURES / "execution_graph_valid.yaml")
        del agentic_no_pack["nodes"][0]["onboarding"]
        with self.assertRaisesRegex(
            validator.ContractError, r"\(agentic\) needs a non-empty"
        ):
            validator.validate_execution_graph(agentic_no_pack)

        det_no_hash = load(FIXTURES / "execution_graph_valid.yaml")
        det_no_hash["nodes"][2]["determinism"]["content_hashed"] = False
        with self.assertRaisesRegex(
            validator.ContractError, r"\(deterministic\) must declare"
        ):
            validator.validate_execution_graph(det_no_hash)

        unbounded_loop = load(FIXTURES / "execution_graph_valid.yaml")
        del unbounded_loop["edges"][1]["loop"]["max_cycles"]
        with self.assertRaisesRegex(
            validator.ContractError, "needs max_cycles"
        ):
            validator.validate_execution_graph(unbounded_loop)

        bad_escalation = load(FIXTURES / "execution_graph_valid.yaml")
        bad_escalation["edges"][1]["loop"]["on_exceed"]["escalate_to"] = "reviewer"
        with self.assertRaisesRegex(
            validator.ContractError, "reasoning_owner or operator"
        ):
            validator.validate_execution_graph(bad_escalation)

        undeclared_cycle = load(FIXTURES / "execution_graph_valid.yaml")
        undeclared_cycle["edges"].append(
            {"from": "accept", "to": "intake", "condition": "restart"}
        )
        with self.assertRaisesRegex(
            validator.ContractError, "undeclared cycle"
        ):
            validator.validate_execution_graph(undeclared_cycle)

        unknown_node = load(FIXTURES / "execution_graph_valid.yaml")
        unknown_node["edges"][0]["to"] = "ghost"
        with self.assertRaisesRegex(
            validator.ContractError, "unknown node id: ghost"
        ):
            validator.validate_execution_graph(unknown_node)

        missing_endpoint = load(FIXTURES / "execution_graph_valid.yaml")
        del missing_endpoint["edges"][0]["from"]
        with self.assertRaisesRegex(validator.ContractError, "requires nonempty from and to"):
            validator.validate_execution_graph(missing_endpoint)

        malformed_endpoint = load(FIXTURES / "execution_graph_valid.yaml")
        malformed_endpoint["edges"][0]["from"] = ["invalid"]
        with self.assertRaisesRegex(validator.ContractError, "requires nonempty from and to"):
            validator.validate_execution_graph(malformed_endpoint)

        composition_leak = load(FIXTURES / "execution_graph_valid.yaml")
        composition_leak["nodes"][0]["consumes"] = ["something"]
        with self.assertRaisesRegex(
            validator.ContractError, "must not carry composition/identity"
        ):
            validator.validate_execution_graph(composition_leak)

        agentic_no_gate = load(FIXTURES / "execution_graph_valid.yaml")
        del agentic_no_gate["nodes"][1]["gate"]
        with self.assertRaisesRegex(
            validator.ContractError, r"\(agentic\) must declare a gate"
        ):
            validator.validate_execution_graph(agentic_no_gate)

        agentic_no_handoff = load(FIXTURES / "execution_graph_valid.yaml")
        del agentic_no_handoff["nodes"][1]["handoff"]
        with self.assertRaisesRegex(
            validator.ContractError, "must declare handoff.return_contract"
        ):
            validator.validate_execution_graph(agentic_no_handoff)

        duplicate_id = load(FIXTURES / "execution_graph_valid.yaml")
        duplicate_id["nodes"][1]["id"] = "intake"
        with self.assertRaisesRegex(
            validator.ContractError, "node id is duplicated: intake"
        ):
            validator.validate_execution_graph(duplicate_id)

        bad_checkpoint = load(FIXTURES / "execution_graph_valid.yaml")
        bad_checkpoint["edges"][0]["checkpoint"] = "whenever"
        with self.assertRaisesRegex(
            validator.ContractError, "checkpoint must be one of"
        ):
            validator.validate_execution_graph(bad_checkpoint)

        empty_evidence = load(FIXTURES / "execution_graph_valid.yaml")
        empty_evidence["edges"][0]["entry_evidence"] = "  "
        with self.assertRaisesRegex(
            validator.ContractError, "entry_evidence must be a non-empty string"
        ):
            validator.validate_execution_graph(empty_evidence)

        empty_owner = load(FIXTURES / "execution_graph_valid.yaml")
        empty_owner["owner_id"] = ""
        with self.assertRaisesRegex(
            validator.ContractError, "owner_id must be a non-empty string"
        ):
            validator.validate_execution_graph(empty_owner)

        agentic_no_write_scope = load(FIXTURES / "execution_graph_valid.yaml")
        del agentic_no_write_scope["nodes"][0]["handoff"]["write_scope"]
        with self.assertRaisesRegex(
            validator.ContractError, "must declare handoff.write_scope"
        ):
            validator.validate_execution_graph(agentic_no_write_scope)

        extra_graph_field = load(FIXTURES / "execution_graph_valid.yaml")
        extra_graph_field["foo"] = "bar"
        with self.assertRaisesRegex(
            validator.ContractError, "graph has unsupported fields: foo"
        ):
            validator.validate_execution_graph(extra_graph_field)

        extra_node_field = load(FIXTURES / "execution_graph_valid.yaml")
        extra_node_field["nodes"][0]["foo"] = "bar"
        with self.assertRaisesRegex(
            validator.ContractError, "node .* has unsupported fields: foo"
        ):
            validator.validate_execution_graph(extra_node_field)

        extra_edge_field = load(FIXTURES / "execution_graph_valid.yaml")
        extra_edge_field["edges"][0]["foo"] = "bar"
        with self.assertRaisesRegex(
            validator.ContractError, "edge .* has unsupported fields: foo"
        ):
            validator.validate_execution_graph(extra_edge_field)

        critical_missing_control = load(FIXTURES / "execution_graph_valid.yaml")
        del critical_missing_control["edges"][0]["checkpoint"]
        with self.assertRaisesRegex(
            validator.ContractError, "is critical .* and must declare: checkpoint"
        ):
            validator.validate_execution_graph(critical_missing_control)

        named_routes = load(FIXTURES / "execution_graph_valid.yaml")
        named_routes["routes"] = [{"route_id": "legacy"}]
        with self.assertRaisesRegex(validator.ContractError, "unsupported fields: routes"):
            validator.validate_execution_graph(named_routes)

    def test_execution_graph_nested_parity_rejected(self):
        base = load(FIXTURES / "execution_graph_valid.yaml")
        cases = [
            (lambda d: d["nodes"][0]["interface"].__setitem__("foo", "x"), "interface has unsupported"),
            (lambda d: d["nodes"][0]["handoff"].__setitem__("foo", "x"), "handoff has unsupported"),
            (lambda d: d["nodes"][2]["determinism"].__setitem__("foo", "x"), "determinism has unsupported"),
            (lambda d: d["nodes"][0]["onboarding"].__setitem__("foo", "x"), "onboarding has unsupported"),
            (lambda d: d["edges"][1]["loop"].__setitem__("foo", "x"), "loop has unsupported"),
            (lambda d: d["edges"][1]["loop"]["on_exceed"].__setitem__("foo", "x"), "on_exceed has unsupported"),
            (lambda d: d["edges"][0].__setitem__("critical", "true"), "critical must be a boolean"),
        ]
        for mutate, message in cases:
            with self.subTest(message=message):
                graph = load(FIXTURES / "execution_graph_valid.yaml")
                mutate(graph)
                with self.assertRaisesRegex(validator.ContractError, message):
                    validator.validate_execution_graph(graph)
        self.assertIsNone(validator.validate_execution_graph(base))

    def test_run_state_nested_parity_rejected(self):
        graph = load(FIXTURES / "execution_graph_valid.yaml")
        counter_extra = load(FIXTURES / "execution_graph_run_state_valid.yaml")
        counter_extra["loop_counters"][0]["foo"] = "x"
        with self.assertRaisesRegex(validator.ContractError, "loop_counter.* has unsupported"):
            validator.validate_execution_graph_run_state(counter_extra, graph)
        bad_receipt = load(FIXTURES / "execution_graph_run_state_valid.yaml")
        bad_receipt["handoff_receipts"].append(123)
        with self.assertRaisesRegex(validator.ContractError, "handoff_receipts must be non-empty"):
            validator.validate_execution_graph_run_state(bad_receipt, graph)

    def test_canonical_execution_graph_template_validates(self):
        template = load(
            ADMIN.parent
            / "01_Resources/templates/workflows/execution_graph_template.yaml"
        )
        self.assertIsNone(validator.validate_execution_graph(template))

    def test_execution_graph_run_state_valid_passes(self):
        state = load(FIXTURES / "execution_graph_run_state_valid.yaml")
        graph = load(FIXTURES / "execution_graph_valid.yaml")
        self.assertIsNone(validator.validate_execution_graph_run_state(state, graph))
        # standalone (no graph) still validates shape
        self.assertIsNone(validator.validate_execution_graph_run_state(state))

    def test_execution_graph_run_state_negatives_fail(self):
        graph = load(FIXTURES / "execution_graph_valid.yaml")

        running_no_current = load(FIXTURES / "execution_graph_run_state_valid.yaml")
        del running_no_current["current_node"]
        with self.assertRaisesRegex(
            validator.ContractError, "status running needs current_node"
        ):
            validator.validate_execution_graph_run_state(running_no_current, graph)

        wrong_hash = load(FIXTURES / "execution_graph_run_state_valid.yaml")
        wrong_hash["graph_sha256"] = "0" * 64
        with self.assertRaisesRegex(
            validator.ContractError, "does not match the supplied graph"
        ):
            validator.validate_execution_graph_run_state(wrong_hash, graph)

        loop_exceeds = load(FIXTURES / "execution_graph_run_state_valid.yaml")
        loop_exceeds["loop_counters"][0]["count"] = 9
        with self.assertRaisesRegex(
            validator.ContractError, "exceeded max_cycles"
        ):
            validator.validate_execution_graph_run_state(loop_exceeds, graph)

        ghost_node = load(FIXTURES / "execution_graph_run_state_valid.yaml")
        ghost_node["current_node"] = "ghost"
        with self.assertRaisesRegex(
            validator.ContractError, "current_node is not a graph node"
        ):
            validator.validate_execution_graph_run_state(ghost_node, graph)

        owner_mismatch = load(FIXTURES / "execution_graph_run_state_valid.yaml")
        owner_mismatch["owner_id"] = "run_program_other"
        with self.assertRaisesRegex(
            validator.ContractError, "owner_id .* does not match graph owner_id"
        ):
            validator.validate_execution_graph_run_state(owner_mismatch, graph)

        empty_state_owner = load(FIXTURES / "execution_graph_run_state_valid.yaml")
        empty_state_owner["owner_id"] = ""
        with self.assertRaisesRegex(
            validator.ContractError, "owner_id must be a non-empty string"
        ):
            validator.validate_execution_graph_run_state(empty_state_owner)

        extra_state_field = load(FIXTURES / "execution_graph_run_state_valid.yaml")
        extra_state_field["foo"] = "bar"
        with self.assertRaisesRegex(
            validator.ContractError, "run-state has unsupported fields: foo"
        ):
            validator.validate_execution_graph_run_state(extra_state_field, graph)

    def test_standalone_validator_cli_routes(self):
        script = SCRIPTS / "validate_run_family_graph.py"
        for arg, fixture in (
            ("--execution-graph", "execution_graph_valid.yaml"),
            ("--provider-receipt", "provider_receipt_valid.yaml"),
            ("--intake-receipt", "intake_receipt_valid.yaml"),
        ):
            with self.subTest(arg=arg):
                result = subprocess.run(
                    [sys.executable, str(script), arg, str(FIXTURES / fixture)],
                    check=False, capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
        # no source and no standalone arg -> contract error (exit 1)
        empty = subprocess.run(
            [sys.executable, str(script)], check=False,
            capture_output=True, text=True,
        )
        self.assertEqual(empty.returncode, 1)
        self.assertIn("supply a composition source", empty.stderr)

    def test_registry_readme_parity_fails(self):
        registry = {
            "artifacts": [
                {
                    "artifact_id": "runbook-shared",
                    "artifact_kind": "runbook",
                }
            ]
        }
        with self.assertRaisesRegex(
            validator.ContractError, "README/registry parity"
        ):
            validator.validate_registry_readme_parity(
                registry, "# Runbooks Index\n"
            )

    def test_resolver_locks_exact_versions_and_is_deterministic(self):
        graph = load(VALID)
        first = resolver.resolve(
            graph,
            root_id="runprogram-alpha",
            variant="standard",
            run_instance_id="test-run-001",
        )
        second = resolver.resolve(
            graph,
            root_id="runprogram-alpha",
            variant="standard",
            run_instance_id="test-run-001",
        )
        self.assertEqual(first, second)
        lock, context = first
        self.assertEqual(
            [row["artifact_id"] for row in lock["resolved_artifacts"]],
            ["runbook-shared", "runbundle-shared", "runprogram-alpha"],
        )
        self.assertEqual(
            {edge["artifact_version"] for edge in lock["resolved_edges"]},
            {"1.2.0", "2.0.0"},
        )
        self.assertFalse(
            any(
                any(symbol in edge["artifact_version"] for symbol in "<>=")
                for edge in lock["resolved_edges"]
            )
        )
        self.assertEqual(
            context["selected_artifact_ids"],
            ["runbook-shared", "runbundle-shared", "runprogram-alpha"],
        )
        self.assertEqual(
            [lock["root_consumer_id"]] + [edge["provider_id"] for edge in lock["resolved_edges"]],
            ["runprogram-alpha", "runbundle-shared", "runbook-shared"],
        )
        self.assertTrue(lock["gates"])
        self.assertTrue(lock["receipt_references"])
        self.assertEqual(context["resolved_interfaces"]["runbook-shared"], "2")
        self.assertEqual(context["required_gates"], lock["gates"])

    def test_generated_reverse_edges_are_derived_and_deterministic(self):
        first = generator.build_views(load(VALID))
        second = generator.build_views(load(VALID))
        self.assertEqual(first, second)
        registry = first["registry"]
        self.assertEqual(registry["authority"], "derived_non_authoritative")
        self.assertEqual(registry["registry_version"], generator.REGISTRY_VERSION)
        self.assertEqual(registry["generator_version"], generator.GENERATOR_VERSION)
        shared_bundle = next(
            row for row in registry["artifacts"]
            if row["artifact_id"] == "runbundle-shared"
        )
        self.assertEqual(
            shared_bundle["consumed_by"],
            ["runprogram-alpha", "runprogram-beta"],
        )

    def test_generator_outputs_are_stable_across_hash_seeds(self):
        script = SCRIPTS / "generate_run_family_views.py"
        output_sets = []
        with contained_temporary_directory() as directory:
            container = Path(directory) / "container"
            root = container / "governed_root"
            container.mkdir()
            root.mkdir()
            ensure_sibling_ai_ops_fixture(root)
            assert_contained_paths(container, root.parent / "ai_ops")
            aggregate = load(VALID)
            for artifact in aggregate["artifacts"]:
                manifest = {
                    "manifest_version": "0.1.0",
                    **artifact,
                    "promotion_target": artifact["canonical_home"],
                    "promotion_gate": "requestor approval",
                    "entry_artifacts": [],
                    "consumes": [
                        edge
                        for edge in aggregate["consumes"]
                        if edge["consumer_id"] == artifact["artifact_id"]
                    ],
                    "parameter_profiles": {},
                }
                manifest_path = (
                    root
                    / "00_Admin/runbooks"
                    / artifact["artifact_id"]
                    / "manifest.yaml"
                )
                manifest_path.parent.mkdir(parents=True, exist_ok=True)
                manifest_path.write_text(
                    yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8"
                )
            for seed in ("0", "1", "7", "15"):
                env = os.environ.copy()
                env["PYTHONHASHSEED"] = seed
                result = subprocess.run(
                    [
                        sys.executable,
                        str(script),
                        "--repo-root",
                        str(root),
                        "--write",
                    ],
                    check=False,
                    capture_output=True,
                    text=True,
                    env=env,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                output_sets.append(
                    tuple(
                        (root / target).read_bytes()
                        for target in (
                            "00_Admin/runbooks/run_family_registry.yaml",
                            "00_Admin/reports/generated/graphs/run_family_graph.yaml",
                            "00_Admin/reports/generated/graphs/artifact_dependency_graph.yaml",
                            "00_Admin/reports/generated/graphs/governance_routing_graph.yaml",
                        )
                    )
                )
            self.assertEqual(len(set(output_sets)), 1)

    def test_governed_root_generator_provenance_resolves(self):
        with contained_temporary_directory() as directory:
            container = Path(directory) / "container"
            root = container / "governed_root"
            container.mkdir()
            root.mkdir()
            ensure_sibling_ai_ops_fixture(root)
            assert_contained_paths(container, root.parent / "ai_ops")
            views = generator.build_views(load(VALID), root)
            for view in views.values():
                self.assertEqual(
                    view["generated_by"],
                    "../ai_ops/00_Admin/scripts/generate_run_family_views.py",
                )
                self.assertTrue((root / view["generated_by"]).resolve().is_file())
                self.assertEqual(view["generator_version"], generator.GENERATOR_VERSION)

    def test_governed_root_generator_provenance_rejects_missing_target(self):
        with contained_temporary_directory() as directory:
            container = Path(directory) / "container"
            root = container / "governed_root"
            container.mkdir()
            root.mkdir()
            (root.parent / "ai_ops").mkdir()
            assert_contained_paths(container, root.parent / "ai_ops")
            with self.assertRaisesRegex(ValueError, "resolvable sibling ai_ops"):
                generator.build_views(load(VALID), root)

    def test_governance_routing_projects_workflows_specs_and_vs036(self):
        with contained_temporary_directory() as directory:
            container = Path(directory) / "container"
            root = container / "governed_root"
            container.mkdir()
            root.mkdir()
            ensure_sibling_ai_ops_fixture(root)
            assert_contained_paths(container, root.parent / "ai_ops")
            routing = root / "00_Admin/configs/context_routing.yaml"
            validator_config = (
                root / "00_Admin/configs/validator/validator_config.yaml"
            )
            workflow = root / ".ai_ops/workflows/work.md"
            routing.parent.mkdir(parents=True)
            validator_config.parent.mkdir(parents=True)
            workflow.parent.mkdir(parents=True)
            routing.write_text(
                "commands:\n"
                "  work:\n"
                "    default:\n"
                "      read_on_demand:\n"
                "        - ai_ops/00_Admin/specs/spec_artifact_graph_identity.md\n",
                encoding="utf-8",
            )
            validator_config.write_text(
                "rules:\n"
                "  - id: VS036\n"
                "    enabled: true\n"
                "    params:\n"
                "      validator_script: 00_Admin/scripts/validate_run_family_graph.py\n"
                "      generator_script: 00_Admin/scripts/generate_run_family_views.py\n"
                "      registry: 00_Admin/runbooks/run_family_registry.yaml\n"
                "      runbooks_readme: 00_Admin/runbooks/README.md\n",
                encoding="utf-8",
            )
            workflow.write_text(
                "# Work\n\n### Run-Family Graph Hook\n",
                encoding="utf-8",
            )
            view = generator.build_governance_routing_view(root)
        self.assertEqual(view["authority"], "derived_non_authoritative")
        self.assertEqual(
            view["scope"], "run_family_workflow_spec_validator_projection"
        )
        node_ids = {node["id"] for node in view["nodes"]}
        self.assertIn("command:work", node_ids)
        self.assertIn("validator:VS036", node_ids)
        self.assertIn(
            "artifact:00_Admin/specs/spec_artifact_graph_identity.md",
            node_ids,
        )
        edge_kinds = {edge["kind"] for edge in view["edges"]}
        self.assertTrue({"implemented_by", "reads_on_demand", "invokes"} <= edge_kinds)

    def test_example_evidence_is_non_authoritative(self):
        lock = load(FIXTURES / "run_instance_lock_valid.yaml")
        context = load(FIXTURES / "run_family_context_pack_valid.yaml")
        receipt = load(FIXTURES / "run_receipt_valid.yaml")
        self.assertEqual(lock["authority"], "derived_resolution_evidence")
        self.assertEqual(context["authority"], "derived_non_authoritative")
        self.assertEqual(
            receipt["authority"], "execution_evidence_non_authoritative"
        )
        self.assertTrue(lock["selected_route"])
        self.assertTrue(lock["receipt_references"])
        self.assertTrue(context["resolved_interfaces"])
        self.assertTrue(context["required_gates"])
        self.assertTrue(receipt["inputs"])
        self.assertTrue(receipt["gates"])

    def test_generator_write_check_and_drift_modes(self):
        script = SCRIPTS / "generate_run_family_views.py"
        with contained_temporary_directory() as directory:
            container = Path(directory) / "container"
            root = container / "governed_root"
            container.mkdir()
            root.mkdir()
            ensure_sibling_ai_ops_fixture(root)
            assert_contained_paths(container, root.parent / "ai_ops")
            write = subprocess.run(
                [
                    sys.executable, str(script), "--repo-root", str(root),
                    "--input", str(VALID), "--write",
                ],
                check=False, capture_output=True, text=True,
            )
            self.assertEqual(write.returncode, 0, write.stderr)
            check = subprocess.run(
                [
                    sys.executable, str(script), "--repo-root", str(root),
                    "--input", str(VALID), "--check",
                ],
                check=False, capture_output=True, text=True,
            )
            self.assertEqual(check.returncode, 0, check.stderr)
            target = (
                root / "00_Admin" / "reports" / "generated" / "graphs"
                / "run_family_graph.yaml"
            )
            target.write_text(
                target.read_text(encoding="utf-8") + "# drift\n",
                encoding="utf-8",
            )
            drift = subprocess.run(
                [
                    sys.executable, str(script), "--repo-root", str(root),
                    "--input", str(VALID), "--check",
                ],
                check=False, capture_output=True, text=True,
            )
            self.assertEqual(drift.returncode, 1)
            self.assertIn("drift:", drift.stderr)

    def test_generator_skip_registry_limits_write_and_check_targets(self):
        script = SCRIPTS / "generate_run_family_views.py"
        with contained_temporary_directory() as directory:
            container = Path(directory) / "container"
            root = container / "governed_root"
            container.mkdir()
            root.mkdir()
            ensure_sibling_ai_ops_fixture(root)
            assert_contained_paths(container, root.parent / "ai_ops")
            registry = root / "00_Admin" / "runbooks" / "run_family_registry.yaml"
            registry.parent.mkdir(parents=True, exist_ok=True)
            registry.write_text("local registry owner\n", encoding="utf-8")
            write = subprocess.run(
                [
                    sys.executable, str(script), "--repo-root", str(root),
                    "--input", str(VALID), "--skip-registry", "--write",
                ],
                check=False, capture_output=True, text=True,
            )
            self.assertEqual(write.returncode, 0, write.stderr)
            result = json.loads(write.stdout)
            self.assertEqual(
                set(result["outputs"]),
                set(generator.DEFAULT_TARGETS) - {"registry"},
            )
            self.assertEqual(registry.read_text(encoding="utf-8"), "local registry owner\n")
            check = subprocess.run(
                [
                    sys.executable, str(script), "--repo-root", str(root),
                    "--input", str(VALID), "--skip-registry", "--check",
                ],
                check=False, capture_output=True, text=True,
            )
            self.assertEqual(check.returncode, 0, check.stderr)
            self.assertEqual(set(json.loads(check.stdout)["outputs"]), set(result["outputs"]))

    def test_dedicated_validator_cli_and_schema_yaml(self):
        script = SCRIPTS / "validate_run_family_graph.py"
        positive = subprocess.run(
            [sys.executable, str(script), "--input", str(VALID)],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(positive.returncode, 0, positive.stderr)
        negative = subprocess.run(
            [
                sys.executable,
                str(script),
                "--input",
                str(FIXTURES / "negative" / "run_family_cycle.yaml"),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(negative.returncode, 1)
        self.assertIn("consumption cycle", negative.stderr)
        for name in (
            "schema_run_family_consumption.yaml",
            "schema_run_family_registry.yaml",
            "schema_run_family_manifest.yaml",
            "schema_run_instance_lock.yaml",
            "schema_run_family_context_pack.yaml",
            "schema_run_receipt.yaml",
            "schema_run_family_provider_receipt.yaml",
            "schema_run_family_intake_receipt.yaml",
            "schema_execution_graph.yaml",
            "schema_execution_graph_run_state.yaml",
        ):
            schema = load(ADMIN / "configs" / "validator" / name)
            self.assertTrue(schema["$schema"].endswith("2020-12/schema"))

    def test_schema_matches_runtime_edge_and_manifest_contract(self):
        consumption = load(
            ADMIN / "configs" / "validator"
            / "schema_run_family_consumption.yaml"
        )
        manifest = load(
            ADMIN / "configs" / "validator"
            / "schema_run_family_manifest.yaml"
        )
        required_edge_fields = {
            "gates", "entry_artifacts", "exit_artifacts", "idempotency"
        }
        consumption_edge = consumption["$defs"]["consumes_edge"]
        manifest_edge = manifest["$defs"]["consumer_edge"]
        self.assertTrue(required_edge_fields <= set(consumption_edge["required"]))
        self.assertTrue(required_edge_fields <= set(manifest_edge["required"]))
        self.assertIn("content_sha256", manifest["required"])
        self.assertNotIn("promotion_target", manifest["required"])
        self.assertNotIn("promotion_gate", manifest["required"])
        self.assertNotIn("entry_artifacts", manifest["required"])
        gate = manifest["$defs"]["gate"]
        self.assertEqual(gate["type"], "object")
        self.assertEqual(set(gate["required"]), {"gate", "enforced_by"})
        # R2 requires a mapping even though the shape helper accepts legacy labels.
        self.assertNotIn("oneOf", gate)
        self.assertFalse(validator._when_ok({"parameter": "x", "equals": None}))
        equals = manifest["$defs"]["when"]["oneOf"][1]["properties"]["equals"]
        self.assertEqual(equals, {"not": {"type": "null"}})
        script_pattern = manifest["$defs"]["step"]["properties"]["script"]["pattern"]
        for path in ("../escape.py", "a/../escape.py", "/escape.py", r"C:\escape.py", r"a\..\escape.py"):
            self.assertIsNone(re.fullmatch(script_pattern, path))
            self.assertFalse(validator.is_repo_relative(path))
        self.assertIsNotNone(re.fullmatch(script_pattern, "scripts/run.py"))
        self.assertIn("else", manifest["allOf"][0])
        self.assertTrue(
            validator.ARTIFACT_REQUIRED <= set(manifest["required"])
        )
        self.assertEqual(
            list(validator.ARTIFACT_REQUIRED_ORDER),
            [
                "artifact_id",
                "artifact_kind",
                "canonical_home",
                "artifact_version",
                "interface_version",
                "lifecycle",
                "steward",
                "content_sha256",
            ],
        )
        self.assertTrue(
            validator.ARTIFACT_REQUIRED
            <= set(consumption["$defs"]["artifact"]["required"])
        )
        self.assertTrue(validator.EDGE_REQUIRED <= set(consumption_edge["required"]))
        self.assertTrue(validator.EDGE_REQUIRED <= set(manifest_edge["required"]))
        consumption_pattern = consumption["$defs"]["version_constraint"]["pattern"]
        manifest_pattern = manifest_edge["properties"]["version_constraint"]["pattern"]
        for pattern in (consumption_pattern, manifest_pattern):
            for edge in load(VALID)["consumes"]:
                self.assertIsNotNone(
                    re.fullmatch(pattern, edge["version_constraint"])
                )
            self.assertIsNotNone(re.fullmatch(pattern, "1.2.0"))
            self.assertIsNone(re.fullmatch(pattern, "latest"))

    def _graph_without_edge(self, consumer: str, provider: str) -> dict:
        document = load(VALID)
        document["consumes"] = [
            edge
            for edge in document["consumes"]
            if (edge["consumer_id"], edge["provider_id"]) != (consumer, provider)
        ]
        return document

    def test_containment_passes_the_valid_fixture(self):
        graph = validator.validate_graph(load(VALID))
        self.assertEqual(validator.validate_containment(graph), [])

    def test_containment_flags_a_runbundle_with_no_runbook(self):
        document = self._graph_without_edge("runbundle-secondary", "runbook-shared")
        graph = validator.validate_graph(document)
        self.assertEqual(
            validator.validate_containment(graph),
            ["runbundle-secondary: runbundle consumes no runbook"],
        )

    def test_containment_flags_a_runprogram_with_no_runbundle(self):
        document = self._graph_without_edge("runprogram-beta", "runbundle-shared")
        graph = validator.validate_graph(document)
        self.assertEqual(
            validator.validate_containment(graph),
            ["runprogram-beta: runprogram consumes no runbundle"],
        )

    def test_containment_exemption_baselines_and_reports_stale_entries(self):
        document = self._graph_without_edge("runbundle-secondary", "runbook-shared")
        graph = validator.validate_graph(document)
        self.assertEqual(
            validator.validate_containment(graph, {"runbundle-secondary"}), []
        )
        stale = validator.validate_containment(
            graph, {"runbundle-secondary", "runbundle-shared", "no-such-artifact", "runbook-shared"}
        )
        self.assertEqual(
            stale,
            [
                "no-such-artifact: stale containment exemption",
                "runbook-shared: stale containment exemption",
                "runbundle-shared: stale containment exemption",
            ],
        )

    def test_containment_cli_warns_then_fails_by_severity(self):
        with contained_temporary_directory() as tmp:
            source = Path(tmp) / "graph.yaml"
            source.write_text(
                yaml.safe_dump(self._graph_without_edge("runbundle-secondary", "runbook-shared")),
                encoding="utf-8",
            )
            base = [sys.executable, str(SCRIPTS / "validate_run_family_graph.py"), "--input", str(source)]
            clean = subprocess.run(base, capture_output=True, text=True, check=False)
            self.assertEqual(clean.returncode, 0, clean.stderr)
            self.assertNotIn("warnings", json.loads(clean.stdout))
            warned = subprocess.run(
                [*base, "--check-containment"], capture_output=True, text=True, check=False
            )
            self.assertEqual(warned.returncode, 0, warned.stderr)
            self.assertEqual(
                json.loads(warned.stdout)["warnings"],
                ["runbundle-secondary: runbundle consumes no runbook"],
            )
            failed = subprocess.run(
                [*base, "--check-containment", "--containment-severity=error"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(failed.returncode, 1)
            self.assertIn("consumes no runbook", failed.stderr)
            exempt = subprocess.run(
                [
                    *base,
                    "--check-containment",
                    "--containment-severity=error",
                    "--containment-exempt=runbundle-secondary",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(exempt.returncode, 0, exempt.stderr)

    def test_vs036_containment_params_pass_through_and_warn(self):
        reported = json.dumps(
            {"result": "pass", "warnings": ["runbundle-x: runbundle consumes no runbook"]}
        )
        validated = subprocess.CompletedProcess([], 0, stdout=reported, stderr="")
        generated = subprocess.CompletedProcess([], 0, stdout="pass", stderr="")
        with mock.patch.object(
            repo_validator.subprocess, "run", side_effect=[validated, generated]
        ) as run:
            errors: list[str] = []
            warnings: list[str] = []
            repo_validator.check_run_family_graph_contract(
                {
                    "containment_severity": "warning",
                    "containment_exempt": ["runbundle-old"],
                },
                str(ADMIN.parent),
                errors,
                warnings,
            )
        self.assertEqual(errors, [])
        self.assertEqual(
            warnings, ["VS036: containment: runbundle-x: runbundle consumes no runbook"]
        )
        command = run.call_args_list[0].args[0]
        self.assertIn("--check-containment", command)
        self.assertIn("--containment-severity=warning", command)
        self.assertIn("--containment-exempt=runbundle-old", command)

    def test_vs036_exemption_list_alone_switches_containment_on_as_a_warning(self):
        done = subprocess.CompletedProcess([], 0, stdout="{}", stderr="")
        with mock.patch.object(
            repo_validator.subprocess, "run", side_effect=[done, done]
        ) as run:
            repo_validator.check_run_family_graph_contract(
                {"containment_exempt": ["runbundle-old"]}, str(ADMIN.parent), [], []
            )
        command = run.call_args_list[0].args[0]
        self.assertIn("--check-containment", command)
        self.assertIn("--containment-severity=warning", command)
        self.assertIn("--containment-exempt=runbundle-old", command)

    def test_vs036_rejects_option_shaped_exemption_ids(self):
        for bad in ("--check-files", "-x", "a b", ""):
            errors: list[str] = []
            with mock.patch.object(repo_validator.subprocess, "run") as run:
                repo_validator.check_run_family_graph_contract(
                    {"containment_severity": "warning", "containment_exempt": [bad]},
                    str(ADMIN.parent),
                    errors,
                    [],
                )
            self.assertEqual(run.call_count, 0, bad)
            self.assertEqual(len(errors), 1, bad)


class RunFamilyOrderAndLockTests(unittest.TestCase):
    def test_live_lock_detects_source_and_binding_changes(self):
        with contained_temporary_directory() as directory:
            root = Path(directory)
            ids = [("program", "runprogram"), ("bundle", "runbundle"), ("book", "runbook")]
            paths = []
            for name, kind in ids:
                folder = root / "00_Admin" / "runbooks" / name
                folder.mkdir(parents=True)
                home = folder / "README.md"
                home.write_text(f"# {name}\n", encoding="utf-8")
                manifest = {
                    "manifest_version": "0.2.0", "artifact_id": name, "artifact_kind": kind,
                    "canonical_home": home.relative_to(root).as_posix(),
                    "artifact_version": "1.0.0", "interface_version": "1.0.0",
                    "lifecycle": "active", "steward": "maintainers",
                    "content_sha256": validator.canonical_content_sha256(home),
                    "parameter_profiles": {"default": {}}, "consumes": [],
                }
                if name != "book":
                    provider = "bundle" if name == "program" else "book"
                    edge = {"consumer_id": name, "provider_id": provider,
                            "version_constraint": ">=1.0.0", "interface_constraint": "1.0.0",
                            "parameter_profile": "default", "route_order": 0, "optional": False,
                            "gates": [], "entry_artifacts": [], "exit_artifacts": [],
                            "idempotency": {"key_fields": ["run_instance_id"], "replay_safe": True}}
                    if name == "bundle":
                        edge["when"] = {"parameter": "enabled", "equals": True}
                    manifest["consumes"] = [edge]
                else:
                    manifest["steps"] = [{"step_id": "check", "route_order": 0,
                                          "summary": "Check", "operator_stop": "Review"}]
                path = folder / "manifest.yaml"
                path.write_text(yaml.safe_dump(manifest), encoding="utf-8")
                paths.append(path)
            graph = validator.graph_from_manifests(paths)
            with self.assertRaisesRegex(ValueError, "missing condition parameter"):
                resolver.resolve(graph, root_id="program", variant="full", run_instance_id="r", repo_root=root)
            lock, _ = resolver.resolve(graph, root_id="program", variant="full", run_instance_id="r",
                                       parameters={"enabled": True}, repo_root=root)
            self.assertEqual(lock["resolved_steps"]["book"][0]["step_id"], "check")
            resolver.check_live_lock(lock, root)
            skipped, _ = resolver.resolve(graph, root_id="program", variant="minimal", run_instance_id="r",
                                          parameters={"enabled": False}, repo_root=root)
            self.assertNotIn("book", skipped["resolved_steps"])
            manifest = yaml.safe_load(paths[-1].read_text(encoding="utf-8"))
            manifest["steps"][0]["summary"] = "Changed"
            paths[-1].write_text(yaml.safe_dump(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "differs from live"):
                resolver.check_live_lock(lock, root)
            manifest["steps"][0]["summary"] = "Check"
            paths[-1].write_text(yaml.safe_dump(manifest), encoding="utf-8")
            (paths[0].parent / "README.md").write_text("changed", encoding="utf-8")
            with self.assertRaisesRegex(validator.ContractError, "content hash mismatch"):
                resolver.check_live_lock(lock, root)

    def test_r4_rejects_order_tables_and_run_records(self):
        with contained_temporary_directory() as directory:
            root = Path(directory)
            home = root / "README.md"
            headings = validator.README_HEADINGS["runprogram"]
            home.write_text("\n".join(f"## {h}" for h in headings) +
                            "\n## Sequence and Naming\n| Step | Runbook |\n| --- | --- |\n"
                            "| 1 | x |\n## Execution Log\n", encoding="utf-8")
            manifest = {"artifact_kind": "runprogram", "canonical_home": "README.md"}
            findings = validator._readme_order_findings(root, "program", manifest)
            self.assertTrue(any("run record" in f for f in findings))
            self.assertTrue(any("order table" in f for f in findings))
            home.write_text("\n".join(f"## {h}" for h in headings) +
                            "\n## Sequence and Naming\nStep | Runbook\n--- | ---\n1 | x\n", encoding="utf-8")
            self.assertTrue(any("order table" in f for f in
                validator._readme_order_findings(root, "program", manifest)))
            home.write_text("\n".join(f"## {h}" for h in headings), encoding="utf-8")
            self.assertEqual(validator._readme_order_findings(root, "program", manifest), [])

    def test_r6_checks_control_reachability_in_manifest_order(self):
        with contained_temporary_directory() as directory:
            root = Path(directory)
            graph = load(FIXTURES / "execution_graph_valid.yaml")
            graph["owner_id"] = "program"
            graph["nodes"][0]["executor_ref"] = "first"
            graph["nodes"][1]["executor_ref"] = "second"
            (root / "execution_graph.yaml").write_text(yaml.safe_dump(graph), encoding="utf-8")
            manifest = {"consumes": [{"provider_id": "first", "route_order": 0},
                                     {"provider_id": "second", "route_order": 1}]}
            self.assertEqual(validator._control_order_findings(root / "manifest.yaml", "program", manifest), [])
            graph["edges"].append({"from": graph["nodes"][0]["id"], "to": graph["nodes"][3]["id"],
                                   "condition": "skip reconciliation"})
            (root / "execution_graph.yaml").write_text(yaml.safe_dump(graph), encoding="utf-8")
            self.assertTrue(any("bypasses required second" in f for f in
                validator._control_order_findings(root / "manifest.yaml", "program", manifest)))
            graph["edges"][-1]["loop"] = {"condition": "skip", "max_cycles": 1,
                                            "on_exceed": {"escalate_to": "operator"}}
            (root / "execution_graph.yaml").write_text(yaml.safe_dump(graph), encoding="utf-8")
            self.assertTrue(any("bypasses required second" in f for f in
                validator._control_order_findings(root / "manifest.yaml", "program", manifest)))
            manifest["consumes"][1]["optional"] = True
            self.assertEqual(validator._control_order_findings(root / "manifest.yaml", "program", manifest), [])
            manifest["consumes"][0]["route_order"] = 2
            self.assertTrue(any("disagrees" in f for f in
                validator._control_order_findings(root / "manifest.yaml", "program", manifest)))


class CanonicalContentHashTests(unittest.TestCase):
    def test_markdown_line_endings_are_portable(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "README.md"
            path.write_bytes(bytes((97, 13, 10, 98, 13, 10)))
            windows = validator.canonical_content_sha256(path)
            legacy = validator.canonical_content_sha256(path, "0.1.0")
            path.write_bytes(bytes((97, 10, 98, 10)))
            self.assertEqual(windows, validator.canonical_content_sha256(path))
            self.assertNotEqual(legacy, validator.canonical_content_sha256(path, "0.1.0"))
            path.write_bytes(bytes((97, 10, 98)))
            self.assertNotEqual(windows, validator.canonical_content_sha256(path))

    def test_manifest_projection_preserves_hash_version(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "manifest.yaml"
            data = {
                "manifest_version": "0.2.0",
                "artifact_id": "rb_example",
                "artifact_kind": "runbook",
                "canonical_home": "README.md",
                "artifact_version": "1.0.0",
                "interface_version": "1.0.0",
                "lifecycle": "active",
                "steward": "maintainers",
                "content_sha256": "a" * 64,
                "consumes": [],
                "parameter_profiles": {},
            }
            path.write_text(yaml.safe_dump(data), encoding="utf-8")
            graph = validator.graph_from_manifests([path])
            self.assertEqual("0.2.0", graph["artifacts"][0]["manifest_version"])
            original_hash = graph["artifacts"][0]["manifest_sha256"]
            validator.validate_graph(graph)
            data["parameter_profiles"]["changed"] = {}
            path.write_text(yaml.safe_dump(data), encoding="utf-8")
            changed = validator.graph_from_manifests([path])
            self.assertNotEqual(original_hash, changed["artifacts"][0]["manifest_sha256"])

    def test_runbook_profiles_bind_script_and_step(self):
        data = {
            "manifest_version": "0.2.0", "artifact_kind": "runbook",
            "steps": [{"step_id": "check", "script": "scripts/check.py"}],
            "parameter_profiles": {"check": {"argv": ["python", "repo:scripts/check.py"]}},
        }
        self.assertEqual([], validator._runbook_profile_findings("rb_example", data))
        data["parameter_profiles"]["check"]["argv"] = ["{qgis_python}", "repo:scripts/check.py"]
        self.assertEqual([], validator._runbook_profile_findings("rb_example", data))
        data["parameter_profiles"]["check"]["argv"] = ["python", "-c", "print('other')", "repo:scripts/check.py"]
        self.assertTrue(validator._runbook_profile_findings("rb_example", data))
        data["parameter_profiles"]["check"]["argv"] = ["python", "repo:scripts/other.py"]
        self.assertTrue(validator._runbook_profile_findings("rb_example", data))
        data["parameter_profiles"]["extra"] = {"argv": ["python", "other.py"]}
        self.assertTrue(validator._runbook_profile_findings("rb_example", data))

    def test_resolver_rejects_colliding_output_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "lock.yaml"
            with self.assertRaises(SystemExit) as result:
                resolver.main(["--input", "unused.yaml", "--root-id", "root",
                               "--variant", "default", "--run-instance-id", "test",
                               "--output-lock", str(output), "--output-context-pack", str(output)])
            self.assertEqual(result.exception.code, 2)
            self.assertFalse(output.exists())

    def test_non_markdown_preserves_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "data.bin"
            path.write_bytes(bytes((97, 13, 10)))
            windows = validator.canonical_content_sha256(path)
            path.write_bytes(bytes((97, 10)))
            self.assertNotEqual(windows, validator.canonical_content_sha256(path))


if __name__ == "__main__":
    unittest.main()
