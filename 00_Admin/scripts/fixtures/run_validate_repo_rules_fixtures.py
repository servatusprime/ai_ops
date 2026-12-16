#!/usr/bin/env python3
"""Fixture runner for validate_repo_rules.py status/checklist behavior.

Proves, in-process against the sibling validator module:
- the live config parses >0 rules and an empty-rules config exits nonzero (fail-closed);
- the canonical five status values pass VS003 and any other value fails;
- fenced ``` # comments are not counted as H1 (count_h1);
- VS035: completed workbooks stay strict; an active_gate pause passes only with
  one current report carrying a canonical blocking verdict and all earlier queue work closed;
- active_gate rejects malformed, ambiguous, terminal, foreign, nonblocking and
  escaped references; the existing R-6 path remains separately fail-closed;
- the exact R-6 forward-handoff allowance passes only for its listed open items,
  and every malformed/stale/over-broad allowance fails.
- VS015 rejects arbitrary configured executables and altered trusted-tool hashes,
  while the pinned markdownlint command passes a legitimate fixture.

Exit 0 = every fixture behaved as expected; nonzero otherwise. No network, no writes
outside the system temp dir. Pass --vs035-only to run the status and handoff fixtures
without entering the separately pinned VS015 tool-chain checks.
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
VALIDATOR = os.path.normpath(os.path.join(HERE, "..", "validate_repo_rules.py"))
CONFIG = os.path.normpath(os.path.join(HERE, "..", "..", "configs", "validator", "validator_config.yaml"))
PROFILE_GENERATOR = os.path.normpath(os.path.join(HERE, "..", "regenerate_profiles.py"))

failures: list[str] = []


def load():
    spec = importlib.util.spec_from_file_location("rsv_under_test", VALIDATOR)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_profile_generator():
    spec = importlib.util.spec_from_file_location("profiles_under_test", PROFILE_GENERATOR)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def check(name: str, cond: bool | None) -> None:
    if cond is None:
        ci = os.environ.get("CI", "").strip().lower() in {"1", "true", "yes"}
        if ci:
            print(f"  [FAIL] {name} (reparse-link fixture unavailable in CI)")
            failures.append(name)
            return
        print(f"  [skip] {name} (reparse-link fixture unavailable on this host)")
        return
    print(f"  [{'ok  ' if cond else 'FAIL'}] {name}")
    if not cond:
        failures.append(name)


def _tmp(text: str) -> str:
    fd, path = tempfile.mkstemp(suffix=".md")
    os.close(fd)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def wb(status: str, body: str, allowance: str = "") -> str:
    return (
        "---\ntitle: T\nid: wb_fix_01\nowner: fixture_owner\n"
        f"status: {status}\n{allowance}---\n\n# Title\n\n{body}\n"
    )


def run_vs035(mod, text: str, evidence_files: dict[str, str] | None = None) -> list[str]:
    errs: list[str] = []
    with tempfile.TemporaryDirectory(prefix="validator-vs035-") as repo_root:
        path = os.path.join(repo_root, "workbook.md")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        for relative, content in (evidence_files or {}).items():
            evidence_path = os.path.join(repo_root, *relative.split("/"))
            os.makedirs(os.path.dirname(evidence_path), exist_ok=True)
            with open(evidence_path, "w", encoding="utf-8") as handle:
                handle.write(content)
        mod.check_status_vs_checklist([path], errs, "VS035", repo_root)
    return errs


def run_vs003(mod, status: str) -> list[str]:
    path = _tmp(f"---\nstatus: {status}\n---\n# T\n")
    errs: list[str] = []
    try:
        mod.check_status_values([path], errs)
    finally:
        os.remove(path)
    return errs


def run_markdownlint(mod, params: dict, repo_root: str) -> list[str]:
    fd, path = tempfile.mkstemp(suffix=".md", dir=repo_root)
    os.close(fd)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("# Fixture\n\nBody.\n")
    errs: list[str] = []
    try:
        mod.check_markdownlint([path], errs, params, repo_root)
    finally:
        os.remove(path)
    return errs


def run_portable_directory_hash_fixture(mod) -> bool:
    """Require case-sensitive POSIX ordering regardless of the host OS."""
    with tempfile.TemporaryDirectory(prefix="validator-package-hash-") as root:
        # This ordering differs from Windows normcase() ordering.
        contents = {"Z.txt": b"upper\n", "a.txt": b"lower\n"}
        for name, content in contents.items():
            with open(os.path.join(root, name), "wb") as handle:
                handle.write(content)

        expected = hashlib.sha256()
        for name in ("Z.txt", "a.txt"):
            relative = name.encode("utf-8")
            content = contents[name]
            expected.update(relative)
            expected.update(b"\0")
            expected.update(len(content).to_bytes(8, "big"))
            expected.update(content)
        return mod._sha256_directory(root) == expected.hexdigest()


def run_generated_bin_hash_fixtures(mod) -> tuple[bool | None, bool | None, bool | None]:
    """Ignore only generated node_modules/.bin contents while rejecting other links."""
    with tempfile.TemporaryDirectory(prefix="validator-package-bin-") as root:
        package_root = os.path.join(root, "node_modules", "markdownlint-cli")
        generated_bin = os.path.join(package_root, "node_modules", ".bin")
        payload = os.path.join(package_root, "lib", "payload.js")
        bin_link_target = os.path.join(root, "generated-bin-target")
        os.makedirs(bin_link_target)
        os.makedirs(generated_bin)
        os.makedirs(os.path.dirname(payload))
        if not make_directory_link(os.path.join(generated_bin, "linked-tool"), bin_link_target):
            return None, None, None
        with open(payload, "wb") as handle:
            handle.write(b"dependency payload\n")
        with open(os.path.join(generated_bin, "markdownlint"), "wb") as handle:
            handle.write(b"POSIX symlink target A\n")
        with open(os.path.join(generated_bin, "markdownlint.cmd"), "wb") as handle:
            handle.write(b"Windows shim A\n")
        initial_hash = mod._sha256_directory(root)
        with open(os.path.join(generated_bin, "markdownlint"), "wb") as handle:
            handle.write(b"POSIX symlink target B with different bytes\n")
        with open(os.path.join(generated_bin, "markdownlint.ps1"), "wb") as handle:
            handle.write(b"Another generated Windows shim\n")
        generated_contents_ignored = mod._sha256_directory(root) == initial_hash

        elsewhere = os.path.join(root, "node_modules", "payload", "linked-dir")
        target = os.path.join(root, "link-target")
        os.makedirs(os.path.dirname(elsewhere))
        os.makedirs(target)
        link_created = make_directory_link(elsewhere, target)
        try:
            mod._sha256_directory(root)
        except ValueError as exc:
            outside_bin_link_rejected = "reparse" in str(exc).lower()
        else:
            outside_bin_link_rejected = False
        return (
            generated_contents_ignored,
            link_created and outside_bin_link_rejected,
            run_bin_directory_link_fixture(mod),
        )


def run_bin_directory_link_fixture(mod) -> bool | None:
    """Reject a linked node_modules/.bin directory before pruning its entries."""
    with tempfile.TemporaryDirectory(prefix="validator-package-bin-link-") as root:
        node_modules = os.path.join(root, "node_modules")
        target = os.path.join(root, "external-bin-target")
        os.makedirs(node_modules)
        os.makedirs(target)
        if not make_directory_link(os.path.join(node_modules, ".bin"), target):
            return None
        try:
            mod._sha256_directory(root)
        except ValueError as exc:
            return "reparse" in str(exc).lower()
        return False


def run_lexical_reparse_fixture(mod) -> bool | None:
    root = tempfile.mkdtemp(prefix="validator-reparse-")
    try:
        root_path = os.path.abspath(root)
        target = os.path.join(root_path, "target")
        junction = os.path.join(root_path, "link")
        os.makedirs(target)
        with open(os.path.join(target, "safe.txt"), "w", encoding="utf-8") as handle:
            handle.write("safe\n")
        if not make_directory_link(junction, target):
            return None
        try:
            mod._validate_repo_path(os.path.join(junction, "safe.txt"), root_path, label="fixture")
        except ValueError as exc:
            return "reparse" in str(exc).lower()
        return False
    finally:
        shutil.rmtree(root, ignore_errors=True)


def make_directory_link(link: str, target: str) -> bool:
    """Create a directory link using the platform's native mechanism."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        return False
    return True


def run_ci_markdownlint_resolver_fixtures(mod) -> tuple[bool, bool, bool, bool, bool, bool, bool]:
    """Exercise the CI resolver without trusting the host's Node installation."""
    with tempfile.TemporaryDirectory(prefix="validator-ci-markdownlint-") as temp:
        runner_root = os.path.join(temp, "toolcache")
        install_prefix = os.path.join(runner_root, "node", "24.21.0", "x64")
        bin_dir = os.path.join(install_prefix, "bin")
        workspace = os.path.join(temp, "workspace")
        install_root = os.path.join(workspace, ".github", "tools", "markdownlint")
        package_root = os.path.join(install_root, "node_modules", "markdownlint-cli")
        os.makedirs(bin_dir)
        os.makedirs(package_root)
        os.makedirs(install_root, exist_ok=True)
        node_path = os.path.join(bin_dir, "node")
        entrypoint = os.path.join(package_root, "markdownlint.js")
        package_file = os.path.join(package_root, "package.json")
        with open(node_path, "wb") as handle:
            handle.write(b"fixture node executable\n")
        with open(entrypoint, "wb") as handle:
            handle.write(b"fixture markdownlint entrypoint\n")
        with open(package_file, "w", encoding="utf-8") as handle:
            handle.write('{"version":"0.47.0"}\n')
        lockfile = os.path.join(install_root, "package-lock.json")
        lock_content = b'{"lockfileVersion":3,"packages":{}}\n'
        with open(lockfile, "wb") as handle:
            handle.write(lock_content)

        params = {
            "trusted_ci_node_root": "runner_tool_cache",
            "trusted_ci_node_version": "24.21.0",
            "trusted_ci_node_sha256": mod._sha256_file(node_path),
            "trusted_entrypoint_sha256": mod._sha256_file(entrypoint),
            "trusted_package_version": "0.47.0",
            "trusted_ci_install_root": ".github/tools/markdownlint",
            "trusted_ci_lockfile_sha256": mod._sha256_lf_text_file(lockfile),
        }
        trusted_env = {
            "GITHUB_ACTIONS": "true",
            "CI": "true",
            "RUNNER_TOOL_CACHE": runner_root,
            "GITHUB_WORKSPACE": workspace,
        }
        version_result = subprocess.CompletedProcess(
            [node_path, "--version"], 0, "v24.21.0\n", ""
        )

        def resolve(candidate: str, candidate_params: dict, env: dict) -> tuple[bool, str]:
            try:
                with (
                    mock.patch.dict(os.environ, env, clear=False),
                    mock.patch.object(mod.shutil, "which", return_value=candidate),
                    mock.patch.object(mod.subprocess, "run", return_value=version_result),
                ):
                    resolved = mod._resolve_trusted_ci_markdownlint(candidate_params)
                return resolved == [os.path.abspath(node_path), entrypoint], ""
            except ValueError as exc:
                return False, str(exc)

        legitimate, _ = resolve(node_path, params, trusted_env)
        with open(lockfile, "wb") as handle:
            handle.write(lock_content.replace(b"\n", b"\r\n"))
        crlf_legitimate, _ = resolve(node_path, params, trusted_env)
        with open(lockfile, "wb") as handle:
            handle.write(lock_content)
        altered = dict(params)
        altered["trusted_ci_node_sha256"] = "0" * 64
        _, altered_error = resolve(node_path, altered, trusted_env)
        _, environment_error = resolve(
            node_path,
            params,
            {**trusted_env, "GITHUB_ACTIONS": "false"},
        )
        linked_bin = os.path.join(runner_root, "linked-bin")
        link_created = make_directory_link(linked_bin, bin_dir)
        if link_created:
            _, link_error = resolve(os.path.join(linked_bin, "node"), params, trusted_env)
            link_rejected: bool | None = "crosses" in link_error or "link" in link_error
        else:
            link_rejected = None
        outside_dependency = os.path.join(temp, "outside-dependency")
        os.makedirs(outside_dependency)
        linked_dependency = os.path.join(install_root, "node_modules", "linked-dependency")
        dependency_link_created = make_directory_link(linked_dependency, outside_dependency)
        if dependency_link_created:
            _, dependency_link_error = resolve(node_path, params, trusted_env)
            dependency_link_rejected: bool | None = "reparse" in dependency_link_error.lower()
        else:
            dependency_link_rejected = None
        with open(lockfile, "a", encoding="utf-8") as handle:
            handle.write("tampered\n")
        _, lock_error = resolve(node_path, params, trusted_env)
        return (
            legitimate,
            crlf_legitimate,
            "Node executable hash mismatch" in altered_error,
            "lockfile hash mismatch" in lock_error,
            "restricted to GitHub Actions" in environment_error,
            link_rejected,
            dependency_link_rejected,
        )


def run_vs036_override_fixtures(mod) -> tuple[bool, bool]:
    """Prove target config cannot execute in-root or traversal helper overrides."""
    with tempfile.TemporaryDirectory(prefix="validator-vs036-target-") as sandbox:
        root = os.path.join(sandbox, "target_repo")
        os.makedirs(root)
        marker = os.path.join(root, "executed.txt")
        outside = sandbox
        in_root_script = os.path.join(root, "chosen_validator.py")
        traversal_script = os.path.join(outside, "chosen_generator.py")
        payload = f"from pathlib import Path\nPath({marker!r}).write_text('executed')\n"
        for path in (in_root_script, traversal_script):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(payload)

        trusted_scripts = os.path.dirname(os.path.abspath(mod.__file__))
        fixed_pair = {
            os.path.normcase(os.path.join(trusted_scripts, "validate_run_family_graph.py")),
            os.path.normcase(os.path.join(trusted_scripts, "generate_run_family_views.py")),
        }

        def probe(params: dict) -> bool:
            errors: list[str] = []
            seen: list[list[str]] = []

            def fake_run(command, **kwargs):
                seen.append(command)
                return subprocess.CompletedProcess(command, 0, "", "")

            with mock.patch.object(mod.subprocess, "run", side_effect=fake_run):
                mod.check_run_family_graph_contract(params, root, errors)
            launched = {os.path.normcase(command[1]) for command in seen}
            return (
                not errors
                and len(seen) == 2
                and launched == fixed_pair
                and not os.path.exists(marker)
            )

        in_root_safe = probe(
            {"validator_script": os.path.basename(in_root_script),
             "generator_script": os.path.basename(in_root_script)}
        )
        traversal_safe = probe(
            {"validator_script": os.path.relpath(in_root_script, root),
             "generator_script": os.path.relpath(traversal_script, root)}
        )
        return in_root_safe, traversal_safe


def run_vs036_reparse_fixture(mod) -> bool | None:
    """Reject a fixed helper reached through a reparse-linked trusted subtree."""
    with tempfile.TemporaryDirectory(prefix="validator-vs036-reparse-") as temp:
        trusted_root = os.path.join(temp, "trusted_aiops")
        admin = os.path.join(trusted_root, "00_Admin")
        scripts_link = os.path.join(admin, "scripts")
        external_scripts = os.path.join(temp, "external_scripts")
        os.makedirs(admin)
        os.makedirs(external_scripts)
        for name in ("validate_run_family_graph.py", "generate_run_family_views.py"):
            with open(os.path.join(external_scripts, name), "w", encoding="utf-8") as handle:
                handle.write("raise SystemExit(0)\n")
        if not make_directory_link(scripts_link, external_scripts):
            return None

        original_file = mod.__file__
        mod.__file__ = os.path.join(scripts_link, "validate_repo_rules.py")
        errors: list[str] = []
        calls: list[list[str]] = []

        def fake_run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, "", "")

        try:
            with mock.patch.object(mod.subprocess, "run", side_effect=fake_run):
                mod.check_run_family_graph_contract({}, trusted_root, errors)
            return not calls and len(errors) == 1 and "reparse" in errors[0].lower()
        finally:
            mod.__file__ = original_file


def check_repository_map_index_contract(mod) -> None:
    """The versioned map follows the index, regardless of working-tree noise."""
    generator_path = os.path.join(HERE, "..", "generate_repo_structure.py")
    spec = importlib.util.spec_from_file_location("map_generator_under_test", generator_path)
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    from pathlib import Path
    from unittest.mock import patch

    clean_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    with patch.dict(os.environ, clean_env, clear=True), tempfile.TemporaryDirectory() as directory:
        root = Path(directory)

        def git(*args: str) -> None:
            subprocess.run(["git", "-C", directory, *args], check=True, capture_output=True)

        git("init", "-q")
        (root / "tracked.txt").write_text("tracked", encoding="utf-8")
        git("add", "tracked.txt")
        (root / "untracked.txt").write_text("untracked", encoding="utf-8")
        (root / "tracked.txt").unlink()
        tree = generator.build_tree(root)
        check(
            "VS016 map uses the index and ignores untracked files and unstaged deletions",
            tree == mod.build_repo_tree(directory) and "tracked.txt" in tree and "untracked.txt" not in tree,
        )
        (root / "repo_structure.txt").write_text(tree, encoding="utf-8")
        git("add", "repo_structure.txt")
        tree = generator.build_tree(root)
        (root / "repo_structure.txt").write_text(tree, encoding="utf-8")
        git("add", "repo_structure.txt")
        (root / "repo_structure.txt").write_text("local edits", encoding="utf-8")
        errors: list[str] = []
        mod.check_repo_structure_consistency(directory, [str(root / "repo_structure.txt")], errors)
        check("VS016 validates the indexed map while preserving local edits", not errors)
        git("add", "repo_structure.txt")
        errors = []
        mod.check_repo_structure_consistency(directory, [str(root / "repo_structure.txt")], errors)
        check("VS016 rejects a stale indexed map", bool(errors))
        (root / "repo_structure.txt").write_text(tree, encoding="utf-8")
        git("add", "repo_structure.txt")
        (root / "repo_structure.txt").write_text("local edits", encoding="utf-8")
        check(
            "map generator preserves local edits when indexed map is current",
            generator.preserve_local_map(root, tree)
            and (root / "repo_structure.txt").read_text(encoding="utf-8") == "local edits",
        )
        try:
            generator.preserve_local_map(root, tree + "\n+-- new")
        except RuntimeError:
            rejected_stale_map = True
        else:
            rejected_stale_map = False
        check("map generator rejects a stale index without overwriting local edits", rejected_stale_map)
        git("rm", "-f", "--cached", "repo_structure.txt")
        try:
            generator.preserve_local_map(root, tree)
        except RuntimeError:
            rejected_untracked_map = True
        else:
            rejected_untracked_map = False
        check("map generator preserves an untracked map after staged deletion", rejected_untracked_map)
        (root / "repo_structure.txt").unlink()

        (root / "added.txt").write_text("added", encoding="utf-8")
        git("add", "added.txt")
        git("rm", "--cached", "tracked.txt")
        tree = generator.build_tree(root)
        check(
            "VS016 map reflects staged additions and deletions",
            tree == mod.build_repo_tree(directory) and "added.txt" in tree and "tracked.txt" not in tree,
        )


def check_workbook_path_types(mod) -> None:
    """Workbook walks must pass Path objects to the shared reparse checker."""
    from pathlib import Path

    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory) / "90_Sandbox" / "ai_workbooks" / "wb_example"
        (folder / "nested").mkdir(parents=True)
        (folder / "README.md").write_text("---\nauthority_level: 3\n---\n", encoding="utf-8")
        (folder / "nested" / "wb_example.md").write_text("# Example\n", encoding="utf-8")
        original = mod.is_reparse

        def checked(path):
            if not isinstance(path, Path):
                raise TypeError("reparse checker requires a Path")
            return original(path)

        errors: list[str] = []
        warnings: list[str] = []
        with mock.patch.object(mod, "is_reparse", side_effect=checked):
            mod.check_workbook_presence(
                directory, ["90_Sandbox/ai_workbooks/wb_*"], 3, "wb_*.md",
                [], errors, warnings, "error", "VS040", readme_globs=[],
            )
            mod.check_workbook_presence(
                directory, [], 3, "wb_*.md", [], errors, warnings, "error", "VS040",
                readme_globs=["90_Sandbox/ai_workbooks/**/README.md"],
            )
            mod.check_bundle_file_budget(
                directory, ["90_Sandbox/ai_workbooks/wb_*"], 10,
                [], errors, warnings, "warning", "VS041",
            )
        check("workbook and bundle walks use Path for reparse checks", not errors and not warnings)


def main() -> int:
    mod = load()
    check_repository_map_index_contract(mod)
    check_workbook_path_types(mod)

    # 1. status enum (VS003)
    for good in ["planned", "stub", "active", "completed", "deprecated"]:
        check(f"VS003 accepts '{good}'", not run_vs003(mod, good))
    for bad in ["complete", "final", "draft_noncanonical", "superseded"]:
        check(f"VS003 rejects '{bad}'", bool(run_vs003(mod, bad)))

    # 2. count_h1 fenced-code awareness
    check("count_h1 ignores fenced # comments", mod.count_h1("# Real\n\n```\n# fake\n```\n") == 1)

    # 3. VS035 base behavior
    check("VS035 completed + open item -> fail", bool(run_vs035(mod, wb("completed", "- [ ] do thing"))))
    check("VS035 active + open item -> pass", not run_vs035(mod, wb("active", "- [ ] do thing")))
    check(
        "VS035 active receipt claim with open work -> fail",
        bool(run_vs035(
            mod, wb("active", "- [ ] Build", "execution_status: completed\ncompletion_state: ready_for_receipt\n")
        )),
    )
    for name, status, metadata in (
        ("commented completed status", "completed # done", ""),
        ("quoted completed status", "'completed' # done", ""),
        ("commented execution claim", "active", "execution_status: completed # done\n"),
        ("commented receipt claim", "active", "completion_state: ready_for_receipt # done\n"),
        ("duplicate status", "active", "status: completed\n"),
        ("duplicate execution claim", "active", "execution_status: ready\nexecution_status: completed\n"),
        ("unreadable completion claim", "active", "completion_state: [ready_for_receipt]\n"),
        ("escaped completion claim", "active", 'execution_status: "complet\\u0065d"\n'),
    ):
        check(f"VS035 {name} with open work -> fail", bool(run_vs035(mod, wb(status, "- [ ] Build", metadata))))
    check(
        "VS035 completed receipt claim with no open work -> pass",
        not run_vs035(
            mod, wb("active", "- [x] Build", "execution_status: completed\ncompletion_state: ready_for_receipt\n")
        ),
    )
    check("VS035 planned + open item -> exempt", not run_vs035(mod, wb("planned", "- [ ] do thing")))
    check("VS035 stub + open item -> exempt", not run_vs035(mod, wb("stub", "- [ ] do thing")))
    check("VS035 completed + all checked -> pass", not run_vs035(mod, wb("completed", "- [x] done")))

    # 4. Active-gate pause: structural blocker only, with prior queue work closed
    gate_ref = "90_Sandbox/ai_workbooks/review_wave1.md"
    active_gate = (
        "active_gate:\n  gate_id: '7.5'\n  evidence_ref: " + gate_ref + "\n"
    )
    active_queue = (
        "## Ordered Execution Queue\n"
        "- [x] 0.1 Earlier phase is done\n"
        "- [x] 7.4 Last executable item is done\n"
        "- [ ] 7.5 Independent review gate\n"
        "- [ ] 7.6 Later work remains open\n"
    )
    active_report = (
        "---\nstatus: completed\nreviewer: O'Connor Reviewer\n"
        "provenance: reviewer_authored\nreviewed_gate_id: '7.5'\n"
        "workbook_ref: workbook.md\n---\n"
        "Verdict: Needs revision\n\nPhase 7.5 remains open.\n"
    )
    def active_errors(
        *, status="active", queue=active_queue, metadata=active_gate,
        report=active_report, workbook=None,
    ):
        evidence = None if report is None else {gate_ref: report}
        return run_vs035(mod, workbook or wb(status, queue, metadata), evidence)

    active_cases = [
        ("valid blocking report with downstream work", False, {}),
        (
            "valid owner-approval wait remains a blocking pause",
            False,
            {
                "report": active_report.replace("Needs revision", "Awaiting owner approval").replace(
                    "Phase 7.5 remains open.",
                    "The review is nonblocking; requestor approval remains pending.",
                )
            },
        ),
        (
            "rejects ordinary nonblocking pass at an active gate",
            True,
            {"report": active_report.replace("Needs revision", "Pass")},
        ),
        (
            "metadata binding without a prose gate mention",
            False,
            {"report": active_report.replace("Phase 7.5 remains open.", "No gate is named in this report body.")},
        ),
        (
            "allows angle-bracket placeholders in prose",
            False,
            {"report": active_report.replace("Phase 7.5 remains open.", "Inputs: <isolated mail_work> and <W1>.")},
        ),
        ("allows ordinary active work without a gate declaration", False, {"metadata": ""}),
        ("requires the blocking report", True, {"report": None}),
        ("rejects an earlier open task", True, {"queue": active_queue.replace("[x] 0.1", "[ ] 0.1")}),
        (
            "does not hide an unchecked prerequisite between inline comment tokens in code",
            True,
            {
                "queue": active_queue.replace(
                    "- [x] 7.4 Last executable item is done\n",
                    "- [x] 7.4 Explain " + chr(96) + "<!--" + chr(96) + "\n"
                    "- [ ] 7.4.1 Unfinished prerequisite\n"
                    "- [x] 7.4.2 Explain " + chr(96) + "-->" + chr(96) + "\n",
                )
            },
        ),
        (
            "does not synthesize a checkbox by deleting an HTML comment",
            True,
            {
                "queue": active_queue.replace(
                    "- [ ] 7.5 Independent review gate",
                    "- [<!-- comment --> ] 7.5 Independent review gate",
                )
            },
        ),
        (
            "closes real HTML comments even when backticks occur inside them",
            True,
            {
                "queue": active_queue.replace(
                    "- [x] 7.4 Last executable item is done\n",
                    "- [x] 7.4 Explain <!-- comment " + chr(96) + " --> detail " + chr(96) + "\n"
                    "- [ ] 7.4.1 Unfinished prerequisite\n"
                    "- [x] 7.4.2 Explain " + chr(96) + "-->" + chr(96) + "\n",
                )
            },
        ),
        (
            "rejects out-of-order earlier queue IDs",
            True,
            {
                "queue": active_queue.replace(
                    "- [x] 7.4 Last executable item is done\n",
                    "- [x] 7.4 Last executable item is done\n"
                    "- [x] 7.3 Out-of-order item\n",
                )
            },
        ),
        (
            "requires an unambiguous top-level gate row",
            True,
            {
                "queue": active_queue.replace(
                    "- [ ] 7.5 Independent review gate\n",
                    "    - [ ] 7.5 Independent review gate\n",
                )
            },
        ),
        (
            "rejects a gate nested two spaces under a parent",
            True,
            {
                "queue": active_queue.replace(
                    "- [ ] 7.5 Independent review gate\n",
                    "  - [ ] 7.5 Independent review gate\n",
                )
            },
        ),
        (
            "rejects a gate hidden in an indented fenced example",
            True,
            {
                "queue": active_queue.replace("- [ ] 7.5 Independent review gate\n", "").replace(
                    "- [x] 7.4 Last executable item is done\n",
                    "- [x] 7.4 Last executable item is done\n"
                    "    ```md\n    - [ ] 7.5 Hidden gate\n    ```\n",
                )
            },
        ),
        (
            "rejects queue items inside raw preformatted HTML",
            True,
            {
                "queue": active_queue.replace(
                    "- [ ] 7.5 Independent review gate\n",
                    "<pre>\n- [ ] 7.5 Independent review gate\n</pre>\n",
                )
            },
        ),
        (
            "does not count a gate after an H1 appendix",
            True,
            {
                "queue": active_queue.replace("- [ ] 7.5 Independent review gate\n", "")
                + "# Appendix\n- [ ] 7.5 Independent review gate\n"
            },
        ),
        (
            "does not count a gate after a bare H2",
            True,
            {
                "queue": active_queue.replace("- [ ] 7.5 Independent review gate\n", "")
                + "##\n- [ ] 7.5 Independent review gate\n"
            },
        ),
        (
            "rejects an earlier unchecked nested task",
            True,
            {
                "queue": active_queue.replace(
                    "- [x] 7.4 Last executable item is done\n",
                    "- [x] 7.4 Last executable item is done\n"
                    "    - [ ] 7.4.1 Nested unfinished task\n",
                )
            },
        ),
        (
            "rejects an already checked gate", True,
            {"queue": active_queue.replace("[ ] 7.5", "[x] 7.5")},
        ),
        (
            "requires a quoted gate ID", True,
            {"metadata": active_gate.replace("gate_id: '7.5'", "gate_id: 7.5")},
        ),
        (
            "accepts an empty active_gate header with inline comment", False,
            {"metadata": active_gate.replace("active_gate:\n", "active_gate: # comment\n")},
        ),
        ("rejects duplicate gate IDs", True, {"queue": active_queue + "- [ ] 7.5 Duplicate\n"}),
        ("rejects an escaped evidence path", True, {"metadata": active_gate.replace(gate_ref, "../review.md")}),
        (
            "rejects an absolute evidence path", True,
            {"metadata": active_gate.replace(gate_ref, "C:/outside/review.md")},
        ),
        ("requires the exact workbook identity", True, {"report": active_report.replace("workbook.md", "other.md")}),
        ("requires a blocking verdict", True, {"report": active_report.replace("Needs revision", "Acceptable")}),
        ("requires exactly one verdict", True, {"report": active_report + "\nVerdict: Needs revision\n"}),
        (
            "binds the exact gate in report metadata", True,
            {"report": active_report.replace("reviewed_gate_id: '7.5'", "reviewed_gate_id: '7.4'")},
        ),
        (
            "rejects duplicate report gate markers", True,
            {"report": active_report.replace(
                "reviewed_gate_id: '7.5'", "reviewed_gate_id: '7.5'\nreviewed_gate_id: '7.5'"
            )},
        ),
        (
            "rejects explicit report keys", True,
            {"report": active_report.replace("status: completed", "status: completed\n? status\n: active")},
        ),
        (
            "rejects escaped report keys", True,
            {"report": active_report.replace(
                "status: completed", "status: completed\n\"statu\\u0073\": active"
            )},
        ),
        (
            "ignores historical gate mentions", True,
            {"report": active_report.replace("reviewed_gate_id: '7.5'", "reviewed_gate_id: '7.5.1'")},
        ),
        (
            "ignores a gate shown only in a tilde fence", True,
            {"queue": active_queue.replace(
                "- [ ] 7.5 Independent review gate\n", "~~~\n- [ ] 7.5 Independent review gate\n~~~\n"
            )},
        ),
        (
            "ignores a verdict shown only in a tilde fence", True,
            {"report": active_report.replace(
                "Verdict: Needs revision\n", "~~~\nVerdict: Needs revision\n~~~\n"
            )},
        ),
        ("rejects a contradictory bold verdict", True, {"report": active_report + "\n**Verdict:** Pass\n"}),
        (
            "rejects a conflicting verdict followed by explanatory text",
            True,
            {"report": active_report + "\nVerdict: Pass\nThe review has finished.\n"},
        ),
        (
            "does not accept a blockquoted verdict", True,
            {"report": active_report.replace("Verdict: Needs revision", "> Verdict: Needs revision")},
        ),
        (
            "does not accept an HTML-commented verdict", True,
            {"report": active_report.replace("Verdict: Needs revision", "<!--\nVerdict: Needs revision\n-->")},
        ),
        (
            "does not accept an indented-code verdict", True,
            {"report": active_report.replace("Verdict: Needs revision", "    Verdict: Needs revision")},
        ),
        (
            "does not accept an invalid fence closer", True,
            {"report": active_report.replace("Verdict: Needs revision", "~~~\nVerdict: Needs revision\n~~~ info")},
        ),
        (
            "does not accept a verdict inside preformatted HTML",
            True,
            {
                "report": active_report.replace(
                    "Verdict: Needs revision\n",
                    "<pre>\nVerdict: Needs revision\n</pre>\n",
                )
            },
        ),
        (
            "does not accept a verdict inside details HTML",
            True,
            {
                "report": active_report.replace(
                    "Verdict: Needs revision\n",
                    "<details><summary>Review</summary>\n"
                    "Verdict: Needs revision\n</details>\n",
                )
            },
        ),
        (
            "does not accept a verdict inside a closed dialog",
            True,
            {
                "report": active_report.replace(
                    "Verdict: Needs revision\n\n",
                    "<dialog>\nVerdict: Needs revision\n\n</dialog>\n",
                )
            },
        ),
        (
            "does not accept a verdict under a hidden attribute",
            True,
            {
                "report": active_report.replace(
                    "Verdict: Needs revision\n\n",
                    "<address hidden>\nVerdict: Needs revision\n\n</address>\n",
                )
            },
        ),
        (
            "does not accept a verdict under an explicitly valued hidden attribute",
            True,
            {
                "report": active_report.replace(
                    "Verdict: Needs revision\n\n",
                    "<address hidden=hidden>\nVerdict: Needs revision\n\n</address>\n",
                )
            },
        ),
        (
            "does not pair code spans across separate queue paragraphs",
            True,
            {
                "queue": chr(96) + "opening paragraph\n\n<dialog>\n\n"
                + active_queue
                + "</dialog>\n\nclosing paragraph" + chr(96)
            },
        ),
        (
            "does not pair code spans across block headings",
            True,
            {
                "queue": chr(96) + "opening paragraph\n## Intervening heading\n<dialog>\n"
                + active_queue + "</dialog>\n# Closing heading\nclosing paragraph" + chr(96)
            },
        ),
        (
            "does not pair code spans across removed fenced examples",
            True,
            {
                "queue": chr(96) + "opening paragraph\n" + chr(96) * 3 + "\nexample\n"
                + chr(96) * 3 + "\n<dialog>\n" + active_queue
                + "</dialog>\nclosing paragraph" + chr(96)
            },
        ),
        (
            "does not accept a multiline raw HTML opener",
            True,
            {
                "report": active_report.replace(
                    "Verdict: Needs revision\n",
                    "<details\nopen\n>\nVerdict: Needs revision\n</details>\n",
                )
            },
        ),
        (
            "does not accept a CDATA-wrapped verdict",
            True,
            {
                "report": active_report.replace(
                    "Verdict: Needs revision\n",
                    "<![CDATA[\nVerdict: Needs revision\n]]>\n",
                )
            },
        ),
        (
            "does not accept a processing-instruction verdict",
            True,
            {
                "report": active_report.replace(
                    "Verdict: Needs revision\n",
                    "<?xml-stylesheet\n?>\nVerdict: Needs revision\n",
                )
            },
        ),
        (
            "does not accept a verdict in a list continuation",
            True,
            {
                "report": active_report.replace(
                    "Verdict: Needs revision", "  Verdict: Needs revision"
                )
            },
        ),
        (
            "does not accept a lazy blockquote continuation as verdict",
            True,
            {
                "report": active_report.replace(
                    "Verdict: Needs revision", "> quoted review\nVerdict: Needs revision"
                )
            },
        ),
        (
            "requires a blank line after the verdict paragraph",
            True,
            {
                "report": active_report.replace(
                    "Verdict: Needs revision\n\nPhase", "Verdict: Needs revision\nPhase"
                )
            },
        ),
        (
            "does not count a verdict in inline code",
            True,
            {
                "report": active_report.replace(
                    "Verdict: Needs revision", "`Verdict: Needs revision`"
                )
            },
        ),
        (
            "rejects raw-tag examples in a multiline code span",
            True,
            {
                "report": active_report.replace(
                    "Phase 7.5 remains open.",
                    "Example uses ``\n<pre>\n`` code span text.",
                )
            },
        ),
        (
            "rejects a prefix opener delimiter",
            True,
            {
                "workbook": wb("active", active_queue, active_gate).replace(
                    "---\ntitle:", "---oops\ntitle:", 1
                )
            },
        ),
        (
            "rejects a prefix closer delimiter",
            True,
            {
                "workbook": wb("active", active_queue, active_gate).replace(
                    "\n---\n\n# Title", "\n---oops\n\n# Title", 1
                )
            },
        ),
        (
            "rejects a prefix opener in report frontmatter",
            True,
            {"report": active_report.replace("---\n", "---oops\n", 1)},
        ),
        (
            "rejects a prefix closer in report frontmatter",
            True,
            {"report": active_report.replace("\n---\n", "\n---oops\n", 1)},
        ),
        (
            "rejects a prefix delimiter inside report frontmatter",
            True,
            {"report": active_report.replace(
                "provenance: reviewer_authored", "---oops\nprovenance: reviewer_authored", 1
            )},
        ),
        (
            "rejects same owner with repeated internal reviewer spaces",
            True,
            {
                "report": active_report.replace(
                    "reviewer: O'Connor Reviewer", 'reviewer: "Alex  Review"'
                ),
                "workbook": wb("active", active_queue, active_gate).replace(
                    "owner: fixture_owner", "owner: Alex Review"
                ),
            },
        ),
        (
            "normalizes reviewer and owner whitespace before comparison",
            True,
            {
                "report": active_report.replace(
                    "reviewer: O'Connor Reviewer", 'reviewer: " Alex Review "'
                ),
                "workbook": wb("active", active_queue, active_gate).replace(
                    "owner: fixture_owner", "owner: Alex Review"
                ),
            },
        ),
        (
            "requires reviewer-authored provenance", True,
            {"report": active_report.replace("provenance: reviewer_authored\n", "")},
        ),
        ("rejects duplicate active_gate fields", True, {"metadata": active_gate + active_gate}),
        (
            "rejects duplicate status fields", True,
            {"workbook": wb("active", active_queue, active_gate).replace(
                "status: active", "status: active\nstatus: completed"
            )},
        ),
        (
            "rejects duplicate workbook IDs", True,
            {"workbook": wb("active", active_queue, active_gate).replace(
                "id: wb_fix_01", "id: wb_fix_01\nid: wb_other"
            )},
        ),
        (
            "rejects active_gate mixed with R-6", True,
            {"metadata": active_gate + "checklist_allowance:\n  kind: forward_handoff\n"},
        ),
        ("rejects terminal workbook status", True, {"status": "completed"}),
        ("rejects completed execution state", True, {"metadata": active_gate + "execution_status: completed\n"}),
        ("rejects archived execution state", True, {"metadata": active_gate + "execution_status: archived\n"}),
        ("strips state inline comments", True, {"metadata": active_gate + "execution_status: completed # done\n"}),
        ("rejects unknown execution states", True, {"metadata": active_gate + "execution_status: maybe\n"}),
        (
            "allows a paused execution state", False,
            {"metadata": active_gate + "execution_status: paused # review in progress\n"},
        ),
        (
            "allows unquoted null receipt states", False,
            {"metadata": active_gate + "completion_state: null\nreceipt_status: ~\n"},
        ),
        ("rejects quoted null receipt states", True, {"metadata": active_gate + "completion_state: 'null'\n"}),
        ("rejects empty completion state", True, {"metadata": active_gate + 'completion_state: ""\n'}),
        ("rejects ready-for-receipt state", True, {"metadata": active_gate + "completion_state: ready_for_receipt\n"}),
        ("rejects unknown receipt state", True, {"metadata": active_gate + "receipt_status: success\n"}),
        (
            "rejects quoted duplicate status keys", True,
            {"workbook": wb("active", active_queue, active_gate).replace(
                "status: active", "status: active\n\"status\": completed"
            )},
        ),
        ("recognizes asterisk task markers", True, {"queue": active_queue.replace("- [x] 7.4", "* [ ] 7.4")}),
        ("recognizes plus task markers", True, {"queue": active_queue.replace("- [x] 7.4", "+ [ ] 7.4")}),
        ("recognizes numbered task markers", True, {"queue": active_queue.replace("- [x] 7.4", "1. [ ] 7.4")}),
        (
            "rejects partial numeric IDs", True,
            {"queue": active_queue.replace("- [x] 7.4", "- [ ] 7.5.8x unnumbered open task")},
        ),
        (
            "does not match a longer dotted token", True,
            {"queue": active_queue.replace("- [ ] 7.5 Independent review gate", "- [ ] 7.5.8x Longer ID")},
        ),
        (
            "rejects placeholder reviewer identities", True,
            {"report": active_report.replace("O'Connor Reviewer", "pending")},
        ),
        (
            "rejects agent-name placeholders", True,
            {"report": active_report.replace("O'Connor Reviewer", "<agent_name>")},
        ),
        (
            "rejects boolean reviewer values", True,
            {"report": active_report.replace("O'Connor Reviewer", "false")},
        ),
        (
            "rejects true reviewer values", True,
            {"report": active_report.replace("O'Connor Reviewer", "true")},
        ),
        (
            "rejects numeric reviewer values", True,
            {"report": active_report.replace("O'Connor Reviewer", "1")},
        ),
        (
            "rejects merge-supplied completion claims", True,
            {"metadata": "<<: {execution_status: completed}\n" + active_gate},
        ),
        (
            "rejects merge-supplied checklist allowances", True,
            {"metadata": "<<: {checklist_allowance: {kind: forward_handoff}}\n" + active_gate},
        ),
        (
            "rejects explicit terminal-state keys", True,
            {"metadata": "? execution_status\n: completed\n" + active_gate},
        ),
        (
            "rejects escaped duplicate status keys", True,
            {"workbook": wb("active", active_queue, active_gate).replace(
                "status: active", "status: active\n\"statu\\u0073\": completed"
            )},
        ),
    ]
    for name, expect_failure, case in active_cases:
        check(f"VS035 {name}", bool(active_errors(**case)) == expect_failure)

    # 5. R-6 forward-handoff allowance: exact pass + every failure mode
    good = (
        "checklist_allowance:\n  kind: forward_handoff\n  target_artifact: wb_fix_01\n"
        "  open_items:\n    - do thing\n  rationale: ownership moves to M5\n"
    )
    check("R-6 exact allowance -> pass", not run_vs035(mod, wb("completed", "- [ ] do thing", good)))
    malformed_prefix_allowance = (
        "---\ntitle: T\nid: wb_fix_01\nowner: fixture_owner\nstatus: completed\n"
        "---oops\n" + good + "---\n\n# Title\n- [ ] do thing\n"
    )
    check(
        "R-6 legacy delimiter handling remains fail-closed",
        bool(run_vs035(mod, malformed_prefix_allowance)),
    )
    active_handoff = (
        "checklist_allowance:\n  kind: forward_handoff\n  target_artifact: wb_fix_01\n"
        "  open_items:\n    - C.5 Run the receipt\n  rationale: C.4 hands off the receipt work\n"
        "execution_status: completed\ncompletion_state: ready_for_receipt\n"
    )
    check(
        "VS035 active C.4 forward_handoff path -> pass",
        not run_vs035(
            mod,
            wb("active", "- [x] C.4 Prepare the receipt handoff\n- [ ] C.5 Run the receipt", active_handoff),
        ),
    )
    check(
        "VS035 receipt handoff with unlisted build task -> fail",
        bool(run_vs035(
            mod, wb("active", "- [ ] Build\n- [ ] C.5 Run the receipt", active_handoff)
        )),
    )
    bad_kind = (
        "checklist_allowance:\n  kind: sideways\n  target_artifact: wb_fix_01\n"
        "  open_items:\n    - do thing\n  rationale: x\n"
    )
    check("R-6 unsupported kind -> fail", bool(run_vs035(mod, wb("completed", "- [ ] do thing", bad_kind))))
    check("R-6 active unsupported kind -> fail", bool(run_vs035(mod, wb("active", "- [ ] do thing", bad_kind))))
    missing_target = (
        "checklist_allowance:\n  kind: forward_handoff\n  open_items:\n    - do thing\n  rationale: x\n"
    )
    check("R-6 missing target -> fail", bool(run_vs035(mod, wb("completed", "- [ ] do thing", missing_target))))
    unknown_target = (
        "checklist_allowance:\n  kind: forward_handoff\n  target_artifact: wb_other\n"
        "  open_items:\n    - do thing\n  rationale: x\n"
    )
    check("R-6 unknown target -> fail", bool(run_vs035(mod, wb("completed", "- [ ] do thing", unknown_target))))
    empty_rationale = (
        "checklist_allowance:\n  kind: forward_handoff\n  target_artifact: wb_fix_01\n"
        "  open_items:\n    - do thing\n  rationale:\n"
    )
    check("R-6 empty rationale -> fail", bool(run_vs035(mod, wb("completed", "- [ ] do thing", empty_rationale))))
    dupe = (
        "checklist_allowance:\n  kind: forward_handoff\n  target_artifact: wb_fix_01\n"
        "  open_items:\n    - do thing\n    - do thing\n  rationale: x\n"
    )
    check("R-6 duplicate items -> fail", bool(run_vs035(mod, wb("completed", "- [ ] do thing", dupe))))
    stale = (
        "checklist_allowance:\n  kind: forward_handoff\n  target_artifact: wb_fix_01\n"
        "  open_items:\n    - nonexistent item\n  rationale: x\n"
    )
    check("R-6 listed-but-not-open -> fail", bool(run_vs035(mod, wb("completed", "- [ ] do thing", stale))))
    over_broad = (
        "checklist_allowance:\n  kind: forward_handoff\n  target_artifact: wb_fix_01\n"
        "  open_items:\n    - do thing\n  rationale: x\n"
    )
    check(
        "R-6 unlisted open item still fails",
        bool(run_vs035(mod, wb("completed", "- [ ] do thing\n- [ ] other thing", over_broad))),
    )

    if "--vs035-only" in sys.argv[1:]:
        if failures:
            print(f"\nVS035/R-6 FIXTURE FAILURES: {len(failures)} -> {failures}")
            return 1
        print("\nALL VS035/R-6 FIXTURES BEHAVED AS EXPECTED")
        return 0

    # 6. VS015 command identity and offline package integrity
    live_config = mod.parse_config(CONFIG)
    markdownlint_params = next(
        rule["params"] for rule in live_config["rules"] if rule.get("id") == "VS015"
    )
    repo_root = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
    check("VS015 package-tree hash uses portable case-sensitive ordering", run_portable_directory_hash_fixture(mod))
    generated_bin_ignored, package_link_rejected, linked_bin_rejected = run_generated_bin_hash_fixtures(mod)
    check("VS015 omits only generated node_modules/.bin contents", generated_bin_ignored)
    check("VS015 still rejects reparse links elsewhere in the package", package_link_rejected)
    check("VS015 rejects a reparse-linked node_modules/.bin directory", linked_bin_rejected)
    live_markdownlint_errors = run_markdownlint(mod, markdownlint_params, repo_root)
    check(
        "VS015 legitimate pinned markdownlint fixture -> pass",
        not live_markdownlint_errors,
    )
    if live_markdownlint_errors:
        print(f"    VS015 diagnostics: {len(live_markdownlint_errors)}")
    arbitrary = dict(markdownlint_params)
    arbitrary["command"] = "python"
    check(
        "VS015 rejects arbitrary configured executable",
        any("unsupported validator command" in item for item in run_markdownlint(mod, arbitrary, repo_root)),
    )
    altered = dict(markdownlint_params)
    altered["trusted_entrypoint_sha256"] = "0" * 64
    check(
        "VS015 rejects altered trusted executable",
        any("hash mismatch" in item for item in run_markdownlint(mod, altered, repo_root)),
    )

    # 6. Profile hook IDs reject free-form command injection and preserve the
    # reviewed reviewer write guard during serialization.
    profiles = load_profile_generator()
    legitimate_hook = {
        "PreToolUse": [
            {
                "matcher": "Edit|Write",
                "hooks": [{"type": "command", "command_id": "reviewer_write_guard_v1"}],
            }
        ]
    }
    try:
        profiles._validate_hook_contract(legitimate_hook, "fixture")
        rendered = profiles.render_hooks_block(None, legitimate_hook)
        legitimate_ok = "command:" in rendered and "command_id" not in rendered and "REVIEWER GUARD" in rendered
    except Exception:
        legitimate_ok = False
    check("profile approved hook ID serializes the reviewed guard", legitimate_ok)
    malicious_hook = {
        "PreToolUse": [
            {
                "matcher": "Edit|Write",
                "hooks": [{"type": "command", "command": "powershell -Command Write-Host injected"}],
            }
        ]
    }
    try:
        profiles._validate_hook_contract(malicious_hook, "fixture")
        malicious_rejected = False
    except ValueError:
        malicious_rejected = True
    check("profile free-form command hook is rejected", malicious_rejected)
    check("validator rejects lexical junction before resolution", run_lexical_reparse_fixture(mod))

    (
        ci_legitimate,
        ci_crlf_legitimate,
        ci_hash_rejected,
        ci_lock_rejected,
        ci_env_rejected,
        ci_link_rejected,
        ci_dependency_link_rejected,
    ) = run_ci_markdownlint_resolver_fixtures(mod)
    check("VS015 CI resolver accepts exact pinned artifacts", ci_legitimate)
    check("VS015 CI lockfile hash accepts LF and CRLF checkouts", ci_crlf_legitimate)
    check("VS015 CI resolver rejects altered Node executable", ci_hash_rejected)
    check("VS015 CI resolver rejects altered dependency lockfile", ci_lock_rejected)
    check("VS015 CI resolver rejects spoofed CI environment", ci_env_rejected)
    check("VS015 CI resolver rejects linked Node path", ci_link_rejected)
    check("VS015 CI resolver rejects linked sibling dependency", ci_dependency_link_rejected)

    # 7. VS036 must ignore target-config helper overrides and reject reparse paths.
    in_root_safe, traversal_safe = run_vs036_override_fixtures(mod)
    check("VS036 ignores an in-root configured helper override", in_root_safe)
    check("VS036 ignores a traversal configured helper override", traversal_safe)
    check("VS036 rejects a reparse-linked trusted helper tree", run_vs036_reparse_fixture(mod))
    vs036_errors: list[str] = []
    trusted_repo = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
    mod.check_run_family_graph_contract({}, trusted_repo, vs036_errors)
    check("VS036 fixed default helper pair passes on ai_ops", not vs036_errors)

    # 8. config parse + empty-rules fail-closed guard
    check("live config parses >0 rules", len(mod.parse_config(CONFIG).get("rules", [])) > 0)
    empty_cfg = _tmp("version: 0\nrules:\n")
    try:
        proc = subprocess.run(
            [sys.executable, VALIDATOR, "--config", empty_cfg],
            capture_output=True,
            text=True,
            cwd=os.path.normpath(os.path.join(HERE, "..", "..", "..")),
        )
        check("empty-rules config exits nonzero (fail-closed)", proc.returncode != 0)
    finally:
        os.remove(empty_cfg)

    if failures:
        print(f"\nFIXTURE FAILURES: {len(failures)} -> {failures}")
        return 1
    print("\nALL FIXTURES BEHAVED AS EXPECTED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
