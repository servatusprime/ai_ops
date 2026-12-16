#!/usr/bin/env python3
"""Run closeout admission from one captured HEAD before candidate-controlled hooks."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ADAPTER = "00_Admin/scripts/hooks/validate_closeout_security_head.py"
VALIDATOR = "00_Admin/scripts/validate_closeout_security_receipt.py"
TARGET_PATHS = "00_Admin/scripts/target_paths.py"
RECEIPT = ".ai_ops/local/closeout_security/latest.yaml"
POLICY = "00_Admin/configs/closeout_security_tiers.yaml"
STATE_NAME = "install_state.json"
INSTALL_DIR_NAME = "ai_ops_closeout_hooks"
STATE_SCHEMA = "2.0.0"
BASE_MANAGED_FILES = {"trusted_closeout_security_launcher.py"}
MIN_FORCED_T2_PREFIXES = (
    ".ai_ops/workflows/",
    "00_Admin/configs/",
    "00_Admin/policies/",
    "00_Admin/specs/",
    "01_Resources/templates/config/",
    ".githooks/",
)
BUILTIN_PROTECTED_FILES = {
    "agents.md", "claude.md", ".pre-commit-config.yaml", "security.md",
    "00_admin/scripts/closeout_security_prepass.py",
    "00_admin/scripts/validate_closeout_security_receipt.py",
    "00_admin/scripts/target_paths.py",
    "00_admin/scripts/check_outside_writes.py",
    "00_admin/scripts/hooks/guard_workspace_writes.py",
    "00_admin/scripts/hooks/validate_closeout_security_head.py",
    "00_admin/scripts/record_closeout_security_review.py",
    "00_admin/scripts/emit_closeout_security_snapshot.py",
    "00_admin/scripts/closeout_applicability.py",
    "00_admin/scripts/validate_work_savepoint_receipt.py",
    "00_admin/scripts/hooks/install_closeout_security_launcher.py",
    "00_admin/scripts/hooks/trusted_closeout_security_launcher.py",
    "00_admin/configs/closeout_security_tiers.yaml",
}


class LauncherError(RuntimeError):
    pass


def git(repo: Path, *args: str, input_bytes: bytes | None = None) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        input=input_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise LauncherError(detail or f"git {' '.join(args)} failed ({result.returncode})")
    return result.stdout


def expected_managed_files(hook_names: list[str], pinned_delegates: dict[str, dict[str, str]]) -> set[str]:
    paths = set(BASE_MANAGED_FILES)
    for event in hook_names:
        paths.update({event, f"{event}.delegate.json"})
    paths.update(delegate["snapshot"] for delegate in pinned_delegates.values())
    return paths


def verify_installation(repo: Path, delegate_file: Path, event: str) -> tuple[dict, str]:
    try:
        common_dir = Path(
            git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").decode("utf-8").strip()
        ).resolve()
        hook_dir = common_dir / INSTALL_DIR_NAME
        if delegate_file.resolve() != (hook_dir / f"{event}.delegate.json").resolve():
            raise LauncherError("delegate descriptor is outside the trusted Git metadata installation")
        configured = git(repo, "config", "--get", "core.hooksPath").decode("utf-8", errors="strict").strip()
        configured_path = Path(configured).expanduser()
        configured_path = (configured_path if configured_path.is_absolute() else repo / configured_path).resolve()
        if configured_path != hook_dir.resolve():
            raise LauncherError("effective core.hooksPath no longer points to the trusted metadata launcher")
        state_path = hook_dir / STATE_NAME
        state_bytes = state_path.read_bytes()
        state = json.loads(state_bytes.decode("utf-8"))
    except LauncherError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise LauncherError(f"trusted launcher installation state is unavailable: {exc}") from exc
    if not isinstance(state, dict) or state.get("schema_version") != STATE_SCHEMA:
        raise LauncherError("trusted launcher installation state has an unsupported schema")
    if state.get("repo_common_dir") != str(common_dir) or state.get("installed_hooks_path") != str(hook_dir.resolve()):
        raise LauncherError("trusted launcher installation state belongs to another Git metadata directory")
    hook_names = state.get("hook_names")
    if (
        not isinstance(hook_names, list)
        or not all(isinstance(name, str) and name for name in hook_names)
    ):
        raise LauncherError("trusted launcher installation state does not include this hook event")
    if len(hook_names) != len(set(hook_names)) or event not in hook_names:
        raise LauncherError("trusted launcher installation state does not include this hook event")
    pinned = state.get("pinned_delegates")
    if not isinstance(pinned, dict) or not set(pinned).issubset(hook_names):
        raise LauncherError("trusted launcher pinned-delegate manifest is invalid")
    for hook_name, descriptor in pinned.items():
        if (
            not isinstance(descriptor, dict)
            or not isinstance(descriptor.get("snapshot"), str)
            or not descriptor["snapshot"].startswith(f"delegates/{hook_name}.pin.")
            or not isinstance(descriptor.get("sha256"), str)
            or len(descriptor["sha256"]) != 64
            or any(character not in "0123456789abcdef" for character in descriptor["sha256"])
            or descriptor.get("runner") not in {"python", "shell", "batch", "native"}
        ):
            raise LauncherError(f"trusted launcher pinned-delegate entry is invalid: {hook_name}")
    managed = state.get("managed_files")
    if not isinstance(managed, dict) or set(managed) != expected_managed_files(hook_names, pinned):
        raise LauncherError("trusted launcher managed-file manifest is incomplete")
    for relative, digest in managed.items():
        relative_path = Path(relative)
        if (
            relative_path.is_absolute()
            or ".." in relative_path.parts
            or not isinstance(digest, str)
            or len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest)
        ):
            raise LauncherError("trusted launcher managed-file manifest contains an unsafe entry")
        path = (hook_dir / relative_path).resolve()
        try:
            path.relative_to(hook_dir.resolve())
        except ValueError as exc:
            raise LauncherError("trusted launcher managed file escapes Git metadata") from exc
        try:
            observed = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as exc:
            raise LauncherError(f"trusted launcher managed file is unavailable: {relative}: {exc}") from exc
        if observed != digest:
            raise LauncherError(f"trusted launcher managed file changed: {relative}")
    expected_files = set(managed) | {STATE_NAME}
    expected_dirs: set[str] = set()
    for relative in expected_files:
        parent = Path(relative).parent
        while parent != Path("."):
            expected_dirs.add(parent.as_posix())
            parent = parent.parent
    actual_files: set[str] = set()
    actual_dirs: set[str] = set()
    for child in hook_dir.rglob("*"):
        relative = child.relative_to(hook_dir).as_posix()
        if child.is_dir() and not child.is_symlink():
            actual_dirs.add(relative)
        else:
            actual_files.add(relative)
    if actual_files != expected_files or actual_dirs != expected_dirs:
        raise LauncherError("trusted launcher metadata inventory differs from the install manifest")
    return state, hashlib.sha256(state_bytes).hexdigest()


def capture_state(repo: Path) -> tuple[str, str]:
    head = git(repo, "rev-parse", "--verify", "HEAD").decode("ascii").strip()
    if len(head) != 40 or any(char not in "0123456789abcdef" for char in head):
        raise LauncherError("HEAD is not a full lowercase commit SHA")
    tree = git(repo, "write-tree").decode("ascii").strip()
    if len(tree) not in {40, 64}:
        raise LauncherError("index did not produce a full tree ID")
    return head, tree


def assert_state(repo: Path, expected: tuple[str, str], actor: str) -> None:
    try:
        observed = capture_state(repo)
    except LauncherError as exc:
        raise LauncherError(f"{actor} left Git state unverifiable: {exc}") from exc
    if observed != expected:
        raise LauncherError(f"{actor} changed HEAD or the index; closeout admission stopped")


def staged_paths(repo: Path) -> list[str]:
    raw = git(repo, "diff", "--cached", "--name-only", "-z", "--no-renames", "--")
    values = raw.split(b"\0")
    if values and values[-1] == b"":
        values.pop()
    paths = [value.decode("utf-8", errors="surrogateescape") for value in values]
    if any(not value for value in paths):
        raise LauncherError("Git returned an empty staged path")
    if any("\\" in value for value in paths):
        raise LauncherError("Git returned a staged path containing a literal backslash")
    seen: dict[str, str] = {}
    for path in paths:
        key = path.casefold()
        previous = seen.get(key)
        if previous is not None and previous != path:
            raise LauncherError(f"case-colliding staged paths are ambiguous: {previous!r}, {path!r}")
        seen[key] = path
    return paths


def forced_t2_paths(repo: Path, head: str) -> tuple[set[str], tuple[str, ...]]:
    """Use the captured HEAD adapter's strict YAML policy loader for routing."""

    try:
        with tempfile.TemporaryDirectory(prefix="aiops-closeout-policy-") as directory:
            adapter_path = trusted_sources(repo, head, Path(directory))
            spec = importlib.util.spec_from_file_location("_ai_ops_captured_closeout_adapter", adapter_path)
            if spec is None or spec.loader is None:
                raise LauncherError("cannot load the captured HEAD closeout adapter for policy routing")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            policy_reader = getattr(module, "head_forced_t2", None)
            if not callable(policy_reader):
                raise LauncherError("captured HEAD adapter has no strict forced-T2 policy reader")
            files, prefixes = policy_reader(repo, head)
    except SystemExit as exc:
        raise LauncherError(f"cannot parse captured HEAD forced-T2 policy: {exc}") from exc
    except LauncherError:
        raise
    except (ImportError, OSError, AttributeError, ValueError) as exc:
        raise LauncherError(f"cannot load captured HEAD forced-T2 policy reader: {exc}") from exc
    if not isinstance(files, set) or not all(isinstance(value, str) and value for value in files):
        raise LauncherError("captured HEAD forced-T2 files are invalid")
    if not isinstance(prefixes, tuple) or not all(isinstance(value, str) and value for value in prefixes):
        raise LauncherError("captured HEAD forced-T2 prefixes are invalid")
    return files, prefixes


def is_protected(path: str, policy_files: set[str], policy_prefixes: tuple[str, ...]) -> bool:
    key = path.replace("\\", "/").casefold()
    files = BUILTIN_PROTECTED_FILES | {value.replace("\\", "/").casefold() for value in policy_files}
    prefixes = tuple(value.replace("\\", "/").casefold() for value in policy_prefixes) + tuple(
        value.casefold() for value in MIN_FORCED_T2_PREFIXES
    )
    return key in files or any(key.startswith(prefix) for prefix in prefixes)


def message_has_trailer(message_file: Path | None) -> bool:
    if message_file is None or not message_file.is_file():
        return False
    try:
        lines = message_file.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise LauncherError(f"cannot read commit message for closeout admission: {exc}") from exc
    return any(line.strip().startswith("Closeout-Security:") for line in lines)


def trusted_sources(repo: Path, head: str, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for relative in (ADAPTER, VALIDATOR, TARGET_PATHS):
        try:
            payload = git(repo, "show", f"{head}:{relative}")
        except LauncherError as exc:
            raise LauncherError(
                f"trusted HEAD component is unavailable ({relative}); protected commit blocked"
            ) from exc
        target = directory / Path(relative).name
        target.write_bytes(payload)
    return directory / Path(ADAPTER).name


def run_gate(repo: Path, head: str, expected_state: tuple[str, str], message_file: Path | None) -> int:
    with tempfile.TemporaryDirectory(prefix="aiops-closeout-head-") as temp:
        temp_path = Path(temp)
        adapter = trusted_sources(repo, head, temp_path)
        command = [
            sys.executable, "-I", str(adapter),
            "--repo-root", str(repo),
            "--receipt", str(repo / RECEIPT),
            "--staged",
        ]
        if message_file is not None:
            command.extend(["--commit-msg-file", str(message_file)])
        env = os.environ.copy()
        env["AI_OPS_TRUSTED_HEAD"] = head
        result = subprocess.run(command, cwd=repo, env=env, check=False)
        assert_state(repo, expected_state, "trusted closeout validator")
        return result.returncode


def load_delegate(delegate_file: Path) -> dict[str, str]:
    try:
        value = json.loads(delegate_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise LauncherError(f"cannot read installed delegate descriptor: {exc}") from exc
    if not isinstance(value, dict) or value.get("kind") not in {"none", "pinned"}:
        raise LauncherError("installed delegate descriptor is malformed")
    if value.get("kind") == "pinned":
        if (
            not isinstance(value.get("snapshot"), str)
            or not isinstance(value.get("sha256"), str)
            or value.get("runner") not in {"python", "shell", "batch", "native"}
        ):
            raise LauncherError("pinned delegate descriptor is incomplete")
    return value


def resolve_delegate(
    hook_dir: Path,
    repo: Path,
    event: str,
    descriptor: dict[str, str],
    state: dict,
) -> tuple[Path, str, str | None] | None:
    if descriptor["kind"] == "none":
        return None
    if descriptor["kind"] != "pinned":
        raise LauncherError("mutable hook delegates are not permitted")
    pinned = state["pinned_delegates"].get(event)
    if not isinstance(pinned, dict) or any(
        descriptor.get(key) != pinned.get(key) for key in ("snapshot", "sha256", "runner")
    ):
        raise LauncherError("installed delegate descriptor differs from the pinned manifest")
    relative = Path(descriptor["snapshot"])
    if relative.is_absolute() or ".." in relative.parts:
        raise LauncherError("pinned delegate snapshot path is unsafe")
    target = (hook_dir / relative).resolve()
    try:
        target.relative_to(hook_dir.resolve())
    except ValueError as exc:
        raise LauncherError("pinned delegate snapshot escapes Git metadata") from exc
    try:
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
    except OSError as exc:
        raise LauncherError(f"pinned delegate snapshot is unavailable: {exc}") from exc
    if digest != descriptor["sha256"]:
        raise LauncherError("pinned delegate snapshot digest mismatch")
    source_path = descriptor.get("source_path")
    if descriptor.get("source_kind") == "repo_relative" and isinstance(source_path, str):
        source_path = str((repo / source_path).resolve())
    elif descriptor.get("source_kind") == "absolute" and isinstance(source_path, str):
        source_path = str(Path(source_path).resolve())
    else:
        raise LauncherError("pinned delegate source identity is invalid")
    return target, descriptor["runner"], source_path


def run_delegate(
    repo: Path,
    delegate: tuple[Path, str, str | None] | None,
    hook_args: list[str],
) -> int:
    if delegate is None:
        return 0
    path, runner, source_path = delegate
    if runner == "python":
        command = [sys.executable, str(path)]
    elif runner == "batch":
        command = [os.environ.get("COMSPEC", "cmd.exe"), "/c", str(path)]
    elif runner == "native":
        command = [str(path)]
    else:
        shell = shutil.which("bash") or shutil.which("sh")
        if not shell:
            raise LauncherError("cannot run the pinned shell hook delegate: bash/sh is unavailable")
        command = [shell, str(path)]
    command.extend(hook_args)
    env = os.environ.copy()
    env["AI_OPS_CLOSEOUT_HOOK_ACTIVE"] = "1"
    if source_path:
        env["AI_OPS_PINNED_HOOK_SOURCE"] = source_path
    result = subprocess.run(command, cwd=repo, env=env, check=False)
    return result.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--event", required=True)
    parser.add_argument("--delegate-file", type=Path, required=True)
    parser.add_argument("--hook-args", nargs=argparse.REMAINDER, default=[])
    args = parser.parse_args(argv)
    repo = args.repo_root.resolve()
    if os.environ.get("AI_OPS_CLOSEOUT_HOOK_ACTIVE") == "1":
        print("closeout-security-launcher: recursive Git hook invocation is blocked", file=sys.stderr)
        return 1
    try:
        state_before, state_hash_before = verify_installation(repo, args.delegate_file, args.event)
        hook_dir = args.delegate_file.resolve().parent
        descriptor = load_delegate(args.delegate_file)
        delegate = resolve_delegate(hook_dir, repo, args.event, descriptor, state_before)
        hook_args = list(args.hook_args)
        initial = capture_state(repo) if args.event in {"pre-commit", "commit-msg"} else None
        head = initial[0] if initial else ""
        protected_paths = False
        paths: list[str] = []
        if initial:
            paths = staged_paths(repo)
            policy_files, policy_prefixes = forced_t2_paths(repo, head)
            protected_paths = any(is_protected(path, policy_files, policy_prefixes) for path in paths)

        if args.event == "pre-commit":
            if protected_paths:
                result = run_gate(repo, head, initial, None)
                if result:
                    return result
                assert_state(repo, initial, "trusted closeout validator")
                state_after_gate, state_hash_after_gate = verify_installation(repo, args.delegate_file, args.event)
                if state_hash_after_gate != state_hash_before or state_after_gate != state_before:
                    raise LauncherError("trusted installation changed during pre-commit admission")
            state_before_delegate, state_hash_before_delegate = verify_installation(
                repo, args.delegate_file, args.event
            )
            if state_hash_before_delegate != state_hash_before or state_before_delegate != state_before:
                raise LauncherError("trusted installation changed before pre-commit delegation")
            result = run_delegate(repo, delegate, hook_args)
            assert_state(repo, initial, "previous pre-commit hook")
            state_after_delegate, state_hash_after_delegate = verify_installation(
                repo, args.delegate_file, args.event
            )
            if state_hash_after_delegate != state_hash_before or state_after_delegate != state_before:
                raise LauncherError("effective hooksPath or trusted install manifest changed during delegation")
            if protected_paths:
                gate_result = run_gate(repo, head, initial, None)
                if gate_result:
                    return gate_result
                assert_state(repo, initial, "trusted closeout validator")
                state_after_gate, state_hash_after_gate = verify_installation(repo, args.delegate_file, args.event)
                if state_hash_after_gate != state_hash_before or state_after_gate != state_before:
                    raise LauncherError("trusted installation changed during post-delegate admission")
            return result

        if args.event == "commit-msg":
            if not hook_args:
                raise LauncherError("commit-msg hook did not receive a message file")
            message_file = Path(hook_args[0]).resolve()
            if not message_file.is_file():
                raise LauncherError(f"commit message file is unavailable: {message_file}")
            had_trailer = message_has_trailer(message_file)
        else:
            message_file = None
            had_trailer = False

        state_before_delegate, state_hash_before_delegate = verify_installation(
            repo, args.delegate_file, args.event
        )
        if state_hash_before_delegate != state_hash_before or state_before_delegate != state_before:
            raise LauncherError("trusted installation changed before hook delegation")
        result = run_delegate(repo, delegate, hook_args)
        if initial:
            assert_state(repo, initial, f"previous {args.event} hook")
        state_after_delegate, state_hash_after_delegate = verify_installation(
            repo, args.delegate_file, args.event
        )
        if state_hash_after_delegate != state_hash_before or state_after_delegate != state_before:
            raise LauncherError("effective hooksPath or trusted install manifest changed during delegation")

        if args.event == "commit-msg" and message_file is not None:
            # Inspect the delegate's final message. Preserve the trigger if it
            # removed an entry trailer, and catch delegates that add one.
            has_final_trailer = message_has_trailer(message_file)
            if protected_paths or had_trailer or has_final_trailer:
                gate_result = run_gate(repo, head, initial, message_file)
                if gate_result:
                    return gate_result
                assert_state(repo, initial, "trusted closeout validator")
                state_after_gate, state_hash_after_gate = verify_installation(repo, args.delegate_file, args.event)
                if state_hash_after_gate != state_hash_before or state_after_gate != state_before:
                    raise LauncherError("trusted installation changed during commit-msg admission")
        return result
    except LauncherError as exc:
        print(f"closeout-security-launcher: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
