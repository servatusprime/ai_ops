"""Order rules and maps: each rule fails on a planted defect and passes when fixed."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))


def load_module(name: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


validator = load_module("validate_run_family_graph")
generator = load_module("generate_run_family_views")

HOME = "00_Admin/runbooks"
SCRIPT = "tools/do_work.py"


def _manifest(root: Path, artifact_id: str, kind: str, **extra) -> None:
    folder = root / HOME / artifact_id
    folder.mkdir(parents=True, exist_ok=True)
    headings = validator.README_HEADINGS.get(kind, ())
    readme = f"# {artifact_id}\n\n" + "".join(f"## {heading}\n\n" for heading in headings)
    (folder / "README.md").write_text(readme, encoding="utf-8")
    manifest = {
        "manifest_version": "0.1.0",
        "artifact_id": artifact_id,
        "artifact_kind": kind,
        "canonical_home": f"{HOME}/{artifact_id}/README.md",
        "artifact_version": "0.1.0",
        "interface_version": "1.0.0",
        "lifecycle": "active",
        "steward": "maintainers",
        "content_sha256": hashlib.sha256(artifact_id.encode()).hexdigest(),
        "consumes": [],
        "parameter_profiles": {},
        **extra,
    }
    (folder / "manifest.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")


def _edge(consumer: str, provider: str, order: int, **extra) -> dict:
    return {
        "consumer_id": consumer,
        "provider_id": provider,
        "version_constraint": ">=0.1.0",
        "interface_constraint": "1",
        "parameter_profile": "none",
        "route_order": order,
        "optional": False,
        "gates": [],
        "entry_artifacts": [],
        "exit_artifacts": [],
        "idempotency": {"key_fields": ["run_instance_id"], "replay_safe": True},
        **extra,
    }


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Two programs share one bundle; one of them lists it twice."""
    # A governed root finds the generator in its sibling ai_ops checkout.
    sibling = tmp_path / "ai_ops/00_Admin/scripts/generate_run_family_views.py"
    sibling.parent.mkdir(parents=True)
    sibling.write_text("# fixture generator target\n", encoding="utf-8")
    tmp_path = tmp_path / "governed"
    tmp_path.mkdir()
    (tmp_path / "tools").mkdir()
    (tmp_path / SCRIPT).write_text("print('x')\n", encoding="utf-8")
    profile = {"order_checks": {"runner_profiles": ["profiles/*.json"], "script_roots": ["tools"]}}
    (tmp_path / HOME).mkdir(parents=True)
    (tmp_path / HOME / "run_family_execution_profile.yaml").write_text(yaml.safe_dump(profile), encoding="utf-8")
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles/bundle.json").write_text('{"variables": {"name": "value"}}', encoding="utf-8")
    none = {"none": {}}
    _manifest(tmp_path, "run_program_first", "runprogram", parameter_profiles=none, consumes=[
        _edge("run_program_first", "rnb_shared", 1, summary="first pass"),
        _edge("run_program_first", "rnb_shared", 2, summary="second pass after review",
              when={"operator_choice": "second pass"}),
    ])
    _manifest(tmp_path, "run_program_second", "runprogram", parameter_profiles=none,
              consumes=[_edge("run_program_second", "rnb_shared", 1)])
    _manifest(tmp_path, "rnb_shared", "runbundle", parameter_profiles=none,
              consumes=[_edge("rnb_shared", "rb_work", 1)])
    _manifest(tmp_path, "rb_work", "runbook", steps=[
        {"step_id": "work", "route_order": 1, "summary": "Do the work", "script": SCRIPT},
        {"step_id": "review", "route_order": 2, "summary": "Look at it", "operator_stop": "Accept?"},
    ])
    return tmp_path


def _findings(root: Path, rule: str) -> list[str]:
    return validator.order_rule_findings(root, validator.discover_manifests(root), {rule})


def _rewrite(root: Path, artifact_id: str, change) -> None:
    path = root / HOME / artifact_id / "manifest.yaml"
    manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(manifest)
    path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")


def _write_views(root: Path) -> None:
    assert generator.main(["--repo-root", str(root), "--maps", "--write"]) == 0


def test_clean_repository_passes_every_rule_and_the_graph(repo):
    _write_views(repo)
    manifests = validator.discover_manifests(repo)
    validator.validate_graph(validator.graph_from_manifests(manifests))
    assert validator.order_rule_findings(repo, manifests, set(validator.ORDER_RULES)) == []


def test_r1_shared_artifact_naming_a_consumer(repo):
    (repo / HOME / "rnb_shared/README.md").write_text("Used by run_program_second.\n", encoding="utf-8")
    assert any("names its consumer run_program_second" in item for item in _findings(repo, "R1"))


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda m: m["steps"][0].update(script="tools/missing.py"), "does not resolve"),
        (lambda m: m["steps"][1].update(route_order=1), "route_order must be a unique"),
        (lambda m: m["steps"][0].update(when={"maybe": True}), "not one of the three forms"),
        (lambda m: m["steps"][0].update(gates=["be careful"]), "names nothing that enforces it"),
        (lambda m: m["steps"][0].update(gates=[{"gate": "g", "enforced_by": {"step": "gone"}}]), "does not exist"),
    ],
)
def test_r2_planted_defects(repo, change, message):
    _rewrite(repo, "rb_work", change)
    assert any(message in item for item in _findings(repo, "R2"))


def _gate(kind: str, target: str) -> dict:
    return {"gate": "checked first", "enforced_by": {kind: target}}


def _add_check_runbook(repo, order: int, **edge_extra) -> None:
    """A second Runbook in the shared bundle, run at `order` beside rb_work (order 1)."""
    _manifest(repo, "rb_check", "runbook", steps=[
        {"step_id": "validate", "route_order": 1, "summary": "Check it", "script": SCRIPT},
    ])
    _rewrite(repo, "rnb_shared",
             lambda m: m["consumes"].append(_edge("rnb_shared", "rb_check", order, **edge_extra)))


def _gate_work_step(repo, gate: dict) -> None:
    _rewrite(repo, "rb_work", lambda m: m["steps"][0].update(gates=[gate]))


def test_r2_gate_enforced_earlier_in_the_composition(repo):
    _add_check_runbook(repo, 0)
    _gate_work_step(repo, _gate("step", "rb_check.validate"))
    assert _findings(repo, "R2") == []


@pytest.mark.parametrize("order, edge_extra", [(2, {}), (0, {"optional": True})])
def test_r2_gate_enforcer_that_runs_late_or_maybe_is_refused(repo, order, edge_extra):
    _add_check_runbook(repo, order, **edge_extra)
    _gate_work_step(repo, _gate("step", "rb_check.validate"))
    assert any("not enforced before it" in item for item in _findings(repo, "R2"))


@pytest.mark.parametrize("target", ["rb_other.review", "review"])
def test_r2_gate_cannot_borrow_an_unrelated_stop(repo, target):
    _manifest(repo, "rb_other", "runbook", steps=[
        {"step_id": "review", "route_order": 1, "summary": "Elsewhere", "operator_stop": "Accept?"},
    ])
    _gate_work_step(repo, _gate("operator_stop", target))
    assert any("not enforced before it" in item for item in _findings(repo, "R2"))


def test_r2_shared_gate_must_hold_for_every_consumer(repo):
    _add_check_runbook(repo, 0)
    _rewrite(repo, "rnb_shared", lambda m: m["consumes"].pop())
    _manifest(repo, "rnb_first_only", "runbundle", parameter_profiles={"none": {}},
              consumes=[_edge("rnb_first_only", "rb_check", 1)])
    _rewrite(repo, "run_program_first",
             lambda m: m["consumes"].append(_edge("run_program_first", "rnb_first_only", 0)))
    _gate_work_step(repo, _gate("step", "rb_check.validate"))
    findings = [item for item in _findings(repo, "R2") if "not enforced before it" in item]
    assert findings and all("run_program_second" in item for item in findings)


def test_r2_receipt_gate_needs_a_listed_receipt(repo):
    _gate_work_step(repo, _gate("receipt", "approval"))
    assert any("is the receipt: approval" in item for item in _findings(repo, "R2"))
    _rewrite(repo, "rnb_shared",
             lambda m: m["consumes"][0].update(entry_artifacts=["repo:run_logs/{approval}.json"]))
    assert _findings(repo, "R2") == []


def test_r2_repeat_needs_a_reason(repo):
    _rewrite(repo, "run_program_first", lambda m: m["consumes"][1].pop("summary"))
    assert any("repeated entry rnb_shared" in item for item in _findings(repo, "R2"))


def test_r3_runner_profile_order_and_unlisted_script(repo):
    (repo / "profiles/bundle.json").write_text(
        '{"steps": [{"argv": ["repo:tools/other.py"]}]}', encoding="utf-8"
    )
    findings = _findings(repo, "R3")
    assert any("holds its own step order" in item for item in findings)
    assert any("unlisted script: tools/other.py" in item for item in findings)


def test_r3_and_r7_settings_stay_inside_the_repository(repo):
    profile = {"order_checks": {"runner_profiles": ["../*.json"], "script_roots": [".."]}}
    (repo / HOME / "run_family_execution_profile.yaml").write_text(yaml.safe_dump(profile), encoding="utf-8")
    assert any("leaves the repository" in item for item in _findings(repo, "R3"))
    assert any("script root does not exist: .." in item for item in _findings(repo, "R7"))


def test_map_is_never_written_outside_its_folder(repo):
    _rewrite(repo, "run_program_first", lambda m: m.update(artifact_id="run_program_a/../../b"))
    with pytest.raises(validator.ContractError):
        _write_views(repo)


def test_r5_stale_map_is_reported(repo):
    _write_views(repo)
    assert _findings(repo, "R5") == []
    _rewrite(repo, "rb_work", lambda m: m["steps"][0].update(summary="Changed"))
    assert any("map_first.md" in item for item in _findings(repo, "R5"))


def test_r5_leaves_a_locally_generated_registry_alone(repo):
    _write_views(repo)
    registry = repo / HOME / "run_family_registry.yaml"
    registry.write_text("generated_by: 00_Admin/scripts/own_generator.py\n", encoding="utf-8")
    manifests = validator.discover_manifests(repo)
    assert any("registry" in finding for finding in
               validator.order_rule_findings(repo, manifests, {"R5"}, registry_owner="shared"))
    assert validator.order_rule_findings(repo, manifests, {"R5"}, registry_owner="local") == []


def test_r7_script_outside_every_runbook(repo):
    (repo / "tools/loose.py").write_text("pass\n", encoding="utf-8")
    assert any("tools/loose.py" in item for item in _findings(repo, "R7"))
    _rewrite(repo, "rb_work", lambda m: m.update(libraries=["tools/loose.py"]))
    assert _findings(repo, "R7") == []


def test_map_lists_order_from_top_down(repo):
    _write_views(repo)
    text = (repo / HOME / "run_program_first/map_first.md").read_text(encoding="utf-8")
    assert text.index("| 1.1 | rnb_shared | rb_work |") < text.index("| 2.1 | rnb_shared | rb_work |")
    assert "operator chooses second pass" in text
    assert "operator stop: Accept?" in text


def test_rules_are_off_unless_named(repo, capsys):
    _rewrite(repo, "rb_work", lambda m: m["steps"][0].update(script="tools/missing.py"))
    assert validator.main(["--discover", "--repo-root", str(repo)]) == 0
    assert validator.main(["--discover", "--repo-root", str(repo), "--enable-rules", "R2"]) == 1
    assert "does not resolve" in capsys.readouterr().err


def test_all_order_rules_are_available_through_cli(repo, capsys):
    assert validator.ORDER_RULES == tuple(f"R{n}" for n in range(1, 8))
    (repo / HOME / "rnb_shared/README.md").write_text("# Missing headings\n", encoding="utf-8")
    result = validator.main(["--repo-root", str(repo), "--discover", "--enable-rules", "R4,R6"])
    output = capsys.readouterr()
    assert result == 1
    assert "R4:" in output.err
    assert "unknown rules" not in output.err


def test_repo_validator_accepts_and_forwards_all_order_rules(repo, monkeypatch):
    import subprocess
    repo_validator = load_module("validate_repo_rules")
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="{}", stderr="")
    monkeypatch.setattr(repo_validator.subprocess, "run", run)
    errors = []
    repo_validator.check_run_family_graph_contract({"enable_rules": list(validator.ORDER_RULES)}, str(repo), errors)
    assert errors == []
    assert "--enable-rules=R1,R2,R3,R4,R5,R6,R7" in calls[0]
    repo_validator.check_run_family_graph_contract({"enable_rules": ["R8"]}, str(repo), errors)
    assert any("enable_rules" in error for error in errors)
