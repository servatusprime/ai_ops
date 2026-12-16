#!/usr/bin/env python3
"""Install or verify the trusted closeout Git-hook launcher outside the worktree."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import runpy
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

LAUNCHER_SOURCE = "00_Admin/scripts/hooks/trusted_closeout_security_launcher.py"
HEAD_ADAPTER_SOURCE = "00_Admin/scripts/hooks/validate_closeout_security_head.py"
HEAD_VALIDATOR_SOURCE = "00_Admin/scripts/validate_closeout_security_receipt.py"
HEAD_TARGET_PATHS_SOURCE = "00_Admin/scripts/target_paths.py"
HOOK_NAMES = (
    "applypatch-msg", "pre-applypatch", "post-applypatch",
    "pre-commit", "prepare-commit-msg", "commit-msg", "post-commit",
    "pre-rebase", "post-checkout", "post-merge", "pre-push",
    "pre-receive", "update", "proc-receive", "post-receive", "post-update",
    "reference-transaction", "push-to-checkout", "pre-auto-gc", "post-rewrite",
    "pre-merge-commit", "sendemail-validate", "fsmonitor-watchman",
    "p4-changelist", "p4-prepare-changelist", "p4-post-changelist", "p4-pre-submit",
    "post-index-change",
)
STATE_NAME = "install_state.json"
INSTALL_DIR_NAME = "ai_ops_closeout_hooks"
STATE_SCHEMA = "2.0.0"
BASE_MANAGED_FILE_NAMES = {"trusted_closeout_security_launcher.py"}


class InstallError(RuntimeError):
    pass


def run_git(repo: Path, *args: str) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise InstallError(detail or f"git {' '.join(args)} failed ({result.returncode})")
    return result.stdout


def git_text(repo: Path, *args: str) -> str:
    return run_git(repo, *args).decode("utf-8", errors="strict").strip()


def repo_context(repo_arg: Path) -> tuple[Path, Path, Path, str]:
    try:
        repo = Path(git_text(repo_arg, "rev-parse", "--show-toplevel")).resolve()
        git_dir = Path(git_text(repo, "rev-parse", "--path-format=absolute", "--git-dir")).resolve()
        common_dir = Path(git_text(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
        head = git_text(repo, "rev-parse", "--verify", "HEAD")
    except (InstallError, UnicodeError) as exc:
        raise InstallError(f"cannot resolve repository/Git metadata: {exc}") from exc
    if len(head) != 40 or any(char not in "0123456789abcdef" for char in head):
        raise InstallError("HEAD is not a full lowercase commit SHA")
    return repo, git_dir, common_dir, head


def effective_hooks_setting(repo: Path) -> tuple[str | None, Path]:
    raw = subprocess.run(
        ["git", "-C", str(repo), "config", "--get", "core.hooksPath"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if raw.returncode not in {0, 1}:
        raise InstallError(raw.stderr.decode("utf-8", errors="replace").strip() or "cannot read core.hooksPath")
    effective_values = raw.stdout.decode("utf-8", errors="strict").splitlines()
    if len(effective_values) > 1:
        raise InstallError("core.hooksPath contains a multiline value; resolve it before installation")
    setting = effective_values[0] if effective_values else None
    if setting is not None:
        scope = config_origin_scope(repo)
        if scoped_hooks_setting(repo, scope) != setting:
            raise InstallError("cannot identify the effective core.hooksPath value unambiguously")
    if setting is None:
        hooks_path = Path(git_text(repo, "rev-parse", "--path-format=absolute", "--git-path", "hooks")).resolve()
    else:
        candidate = Path(setting).expanduser()
        hooks_path = (candidate if candidate.is_absolute() else repo / candidate).resolve()
    return setting, hooks_path


def scoped_hooks_setting(repo: Path, scope: str) -> str | None:
    scoped = subprocess.run(
        ["git", "-C", str(repo), "config", f"--{scope}", "--get-all", "core.hooksPath"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if scoped.returncode not in {0, 1}:
        raise InstallError(
            scoped.stderr.decode("utf-8", errors="replace").strip() or "cannot inspect core.hooksPath values"
        )
    values = scoped.stdout.decode("utf-8", errors="strict").splitlines()
    if len(values) > 1:
        raise InstallError(f"multiple core.hooksPath values in {scope} config are ambiguous")
    return values[0] if values else None


def source_from_head(repo: Path, head: str) -> bytes | None:
    result = subprocess.run(
        ["git", "-C", str(repo), "show", f"{head}:{LAUNCHER_SOURCE}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    return result.stdout if result.returncode == 0 else None


def validate_captured_head_compatibility(repo: Path, head: str) -> None:
    """Refuse installation unless captured HEAD can serve every launcher gate."""

    components: dict[str, bytes] = {}
    for relative in (HEAD_ADAPTER_SOURCE, HEAD_VALIDATOR_SOURCE, HEAD_TARGET_PATHS_SOURCE):
        try:
            components[relative] = run_git(repo, "show", f"{head}:{relative}")
        except InstallError as exc:
            raise InstallError(
                f"captured HEAD is incompatible with the trusted launcher; required component is missing: {relative}"
            ) from exc
    with tempfile.TemporaryDirectory(prefix="aiops-closeout-install-preflight-") as directory:
        temp = Path(directory)
        adapter_path = temp / "validate_closeout_security_head.py"
        adapter_path.write_bytes(components[HEAD_ADAPTER_SOURCE])
        try:
            spec = importlib.util.spec_from_file_location("_captured_closeout_adapter", adapter_path)
            if spec is None or spec.loader is None:
                raise InstallError("cannot load captured HEAD closeout adapter during install preflight")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        except InstallError:
            raise
        except Exception as exc:
            raise InstallError(f"captured HEAD closeout adapter cannot be loaded: {exc}") from exc
        policy_reader = getattr(module, "head_forced_t2", None)
        if not callable(policy_reader):
            raise InstallError("captured HEAD adapter has no strict forced-T2 policy reader")
        try:
            policy = policy_reader(repo, head)
        except (Exception, SystemExit) as exc:
            raise InstallError(f"captured HEAD forced-T2 policy reader is unusable: {exc}") from exc
        if (
            not isinstance(policy, tuple)
            or len(policy) != 2
            or not isinstance(policy[0], set)
            or not all(isinstance(value, str) and value for value in policy[0])
            or not isinstance(policy[1], tuple)
            or not all(isinstance(value, str) and value for value in policy[1])
        ):
            raise InstallError("captured HEAD forced-T2 policy reader returned an incompatible result")
        helper_path = temp / "target_paths.py"
        helper_path.write_bytes(components[HEAD_TARGET_PATHS_SOURCE])
        try:
            helpers = runpy.run_path(str(helper_path))
            parse_paths = helpers.get("parse_name_only_z")
            is_protected = helpers.get("path_is_protected")
            if not callable(parse_paths) or not callable(is_protected):
                raise InstallError("captured HEAD target_paths.py lacks required path parser functions")
            if parse_paths(b"README.md" + bytes((0,))) != ["README.md"]:
                raise InstallError("captured HEAD target_paths.py parser returned an incompatible result")
            if not is_protected("00_Admin/configs/example.yaml", set(), ("00_Admin/configs/",)):
                raise InstallError("captured HEAD target_paths.py protection matcher is incompatible")
        except InstallError:
            raise
        except Exception as exc:
            raise InstallError(f"captured HEAD target_paths.py cannot serve launcher admission: {exc}") from exc


def approved_launcher_bytes(
    repo: Path,
    head: str,
    bootstrap_source: Path | None,
    expected_sha256: str | None,
) -> bytes:
    tracked = source_from_head(repo, head)
    if tracked is not None:
        if expected_sha256 and hashlib.sha256(tracked).hexdigest() != expected_sha256.lower():
            raise InstallError("HEAD launcher digest does not match --expected-sha256")
        return tracked
    if bootstrap_source is None or not expected_sha256:
        raise InstallError(
            "trusted launcher is absent from HEAD; bootstrap requires both --bootstrap-source and --expected-sha256"
        )
    try:
        payload = bootstrap_source.resolve(strict=True).read_bytes()
    except OSError as exc:
        raise InstallError(f"cannot read bootstrap launcher source: {exc}") from exc
    actual = hashlib.sha256(payload).hexdigest()
    if actual != expected_sha256.lower():
        raise InstallError(f"bootstrap launcher SHA-256 mismatch: expected {expected_sha256}, observed {actual}")
    return payload


def remove_legacy_adapter_block(payload: bytes) -> bytes:
    """Remove only the recognized one-file admission shim from the legacy wrapper."""

    marker = b'shim_dir="$(mktemp -d "$repo_root/tmp/closeout-security-head.XXXXXX")"'
    marker_lines = [index for index, line in enumerate(payload.splitlines()) if line.strip() == marker]
    suspicious = (b"validate_closeout_security_head.py", b"closeout-security-head.")
    if not marker_lines:
        if any(value in payload for value in suspicious):
            raise InstallError("existing pre-commit hook has an unsupported closeout adapter block")
        return payload
    if len(marker_lines) != 1:
        raise InstallError("existing pre-commit hook has multiple legacy adapter blocks")

    lines = payload.splitlines(keepends=True)
    marker_index = marker_lines[0]
    starts = [index for index, line in enumerate(lines[:marker_index]) if line.strip() == b'mkdir -p "$repo_root/tmp"']
    if len(starts) != 1:
        raise InstallError("existing pre-commit hook has an unsupported legacy adapter setup")
    start = starts[0]
    ends = [
        index for index, line in enumerate(lines[marker_index + 1 :], marker_index + 1)
        if line.strip().endswith(b"--staged")
    ]
    if not ends:
        raise InstallError("existing pre-commit hook has an incomplete legacy adapter invocation")
    end = ends[0]
    block = b"".join(lines[start : end + 1])
    flattened = b" ".join(block.replace(bytes((92, 13, 10)), b" ").replace(bytes((92, 10)), b" ").split())
    common = (
        b'mkdir -p "$repo_root/tmp"',
        marker,
        b"trap 'rm -rf " + b'"$shim_dir"' + b"' EXIT",
        b'git -C "$repo_root" show HEAD:00_Admin/scripts/hooks/validate_closeout_security_head.py > "$shim_dir/'
        b'validate_closeout_security_head.py"',
    )
    invocations = (
        b'python -I "$shim_dir/validate_closeout_security_head.py" --repo-root "$repo_root" '
        b'--receipt "$repo_root/.ai_ops/local/closeout_security/latest.yaml" --staged',
        b'"$INSTALL_PYTHON" -I "$shim_dir/validate_closeout_security_head.py" --repo-root "$repo_root" '
        b'--receipt "$repo_root/.ai_ops/local/closeout_security/latest.yaml" --staged',
    )
    expected_blocks = [b" ".join((*common, invocation)) for invocation in invocations]
    if flattened not in expected_blocks:
        raise InstallError("existing pre-commit hook legacy adapter block differs from the recognized safe form")
    start_offset = sum(len(line) for line in lines[:start])
    end_offset = sum(len(line) for line in lines[: end + 1])
    return payload[:start_offset] + payload[end_offset:]


def adapt_legacy_pre_commit_hook(hook_name: str, source: Path, payload: bytes) -> bytes:
    """Pin the legacy wrapper and remove its redundant one-file admission shim."""

    if hook_name != "pre-commit":
        return payload
    payload = remove_legacy_adapter_block(payload)
    hardcoded_git_hooks = b"$repo_root/.git/hooks"
    expected_argument = b'--hook-dir="$repo_root/.git/hooks"'
    if hardcoded_git_hooks not in payload:
        return payload
    if payload.count(expected_argument) != 1:
        raise InstallError(
            "existing pre-commit hook contains an unsupported hard-coded .git/hooks path; "
            "resolve it before installing the trusted launcher"
        )
    resolved_hooks_dir = source.resolve().parent.as_posix()
    replacement = f"--hook-dir={shell_quote(resolved_hooks_dir)}".encode("utf-8")
    return payload.replace(expected_argument, replacement, 1)


def delegate_descriptor(
    repo: Path,
    previous_hooks: Path,
    hook_name: str,
    target: Path,
    head: str,
) -> dict[str, str]:
    source = previous_hooks / hook_name
    try:
        lexical_source = Path(os.path.abspath(source))
        relative = lexical_source.relative_to(repo.resolve()).as_posix()
    except ValueError:
        relative = None
    source_kind: str
    source_path: str
    payload: bytes
    mode: int
    if relative is not None:
        tree = subprocess.run(
            ["git", "-C", str(repo), "ls-tree", "-z", head, "--", relative],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if tree.returncode:
            raise InstallError(
                tree.stderr.decode("utf-8", errors="replace").strip() or "cannot inspect HEAD hook entry"
            )
        entries = [entry for entry in tree.stdout.split(b"\0") if entry]
        if len(entries) > 1:
            raise InstallError(f"HEAD contains ambiguous hook path entries: {relative}")
        if entries:
            metadata = entries[0].split(b"\t", 1)[0].decode("ascii", errors="strict").split()
            if len(metadata) != 3 or metadata[0] == "120000":
                raise InstallError(f"cannot safely pin tracked symlink or malformed hook entry: {relative}")
            mode = int(metadata[0], 8)
            if os.name != "nt" and not mode & 0o111:
                return {"kind": "none"}
            blob = subprocess.run(
                ["git", "-C", str(repo), "show", f"{head}:{relative}"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            if blob.returncode:
                raise InstallError(
                    blob.stderr.decode("utf-8", errors="replace").strip() or f"cannot read HEAD hook: {relative}"
                )
            payload = blob.stdout
            source_kind, source_path = "repo_relative", relative
        elif source.is_file():
            resolved_source = source.resolve()
            try:
                payload = resolved_source.read_bytes()
                mode = resolved_source.stat().st_mode
            except OSError as exc:
                raise InstallError(f"cannot pin existing {hook_name} hook: {exc}") from exc
            if os.name != "nt" and not os.access(resolved_source, os.X_OK):
                return {"kind": "none"}
            source_kind, source_path = "repo_relative", relative
        else:
            return {"kind": "none"}
    elif source.is_file():
        resolved_source = source.resolve()
        try:
            payload = resolved_source.read_bytes()
            mode = resolved_source.stat().st_mode
        except OSError as exc:
            raise InstallError(f"cannot pin existing {hook_name} hook: {exc}") from exc
        if os.name != "nt" and not os.access(resolved_source, os.X_OK):
            return {"kind": "none"}
        source_kind, source_path = "absolute", str(resolved_source)
    else:
        return {"kind": "none"}
    payload = adapt_legacy_pre_commit_hook(hook_name, source, payload)
    first_line = payload.splitlines()[0].strip().lower() if payload.splitlines() else b""
    if first_line.startswith(b"#!") and b"python" in first_line:
        runner, suffix = "python", ".py"
    elif first_line.startswith(b"#!") and any(value in first_line for value in (b"/sh", b"bash")):
        runner, suffix = "shell", ".sh"
    elif first_line.startswith((b"@echo", b"rem ")):
        runner, suffix = "batch", ".cmd"
    elif payload.startswith(b"MZ"):
        runner, suffix = "native", ".exe"
    elif payload.startswith(b"\x7fELF"):
        runner, suffix = "native", ".bin"
    else:
        runner, suffix = "shell", ".sh"
    relative_snapshot = f"delegates/{hook_name}.pin{suffix}"
    snapshot = target / relative_snapshot
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    snapshot.write_bytes(payload)
    if os.name != "nt":
        snapshot.chmod(stat.S_IMODE(mode))
    return {
        "kind": "pinned",
        "snapshot": relative_snapshot,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "runner": runner,
        "source_kind": source_kind,
        "source_path": source_path,
    }


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def shell_quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def python_shell_path() -> str:
    value = Path(sys.executable).resolve()
    rendered = value.as_posix()
    if os.name == "nt" and len(rendered) >= 3 and rendered[1:3] == ":/":
        return "/" + rendered[0].lower() + rendered[2:]
    return rendered


def wrapper_text(hook_dir: Path, event: str) -> str:
    launcher = '"$HOOK_DIR/trusted_closeout_security_launcher.py"'
    delegate = f'"$HOOK_DIR/{event}.delegate.json"'
    prefix = "#!/bin/sh\nset -eu\nHOOK_DIR=$(CDPATH= cd -- \"$(dirname -- \"$0\")\" && pwd)\n"
    common = (
        "--repo-root \"$(git rev-parse --show-toplevel)\" "
        f"--event {event} --delegate-file {delegate} --hook-args \"$@\""
    )
    return prefix + f"exec {shell_quote(python_shell_path())} -I {launcher} {common}\n"


def contained_metadata_target(target: Path, common_dir: Path, repo: Path) -> None:
    resolved_target = target.resolve()
    try:
        resolved_target.relative_to(common_dir.resolve())
    except ValueError as exc:
        raise InstallError("launcher installation directory must remain under Git common metadata") from exc
    # A primary worktree's .git directory is nested under the root, but is still Git metadata.
    if resolved_target == repo.resolve() or not resolved_target.name:
        raise InstallError("invalid launcher installation directory")


def config_origin_scope(repo: Path) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), "config", "--show-origin", "--get", "core.hooksPath"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode:
        return "local"
    output = result.stdout.decode("utf-8", errors="replace").strip()
    origin, separator, _value = output.partition("\t")
    if not separator:
        raise InstallError("cannot determine the source config scope for core.hooksPath")
    if origin.casefold() != "file:" and origin.casefold().startswith(("command line:", "environment:")):
        raise InstallError("core.hooksPath is supplied outside a persistent Git config file")
    for scope in ("worktree", "local", "global", "system"):
        scoped = subprocess.run(
            ["git", "-C", str(repo), "config", f"--{scope}", "--show-origin", "--get", "core.hooksPath"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if scoped.returncode:
            continue
        scoped_origin, scoped_separator, _scoped_value = scoped.stdout.decode(
            "utf-8", errors="replace"
        ).strip().partition("\t")
        if scoped_separator and scoped_origin == origin:
            return scope
    raise InstallError("cannot map the effective core.hooksPath value to a Git config scope")


def load_state(target: Path) -> dict[str, Any]:
    path = target / STATE_NAME
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise InstallError(f"cannot read trusted hook installation state: {exc}") from exc
    if not isinstance(value, dict) or value.get("schema_version") != STATE_SCHEMA:
        raise InstallError("trusted hook installation state is invalid")
    return value


def expected_managed_names(hook_names: list[str], pinned_delegates: dict[str, Any]) -> set[str]:
    names = set(BASE_MANAGED_FILE_NAMES)
    for hook_name in hook_names:
        names.add(hook_name)
        names.add(f"{hook_name}.delegate.json")
    for delegate in pinned_delegates.values():
        names.add(delegate["snapshot"])
    return names


def validate_state(state: dict[str, Any], target: Path, common_dir: Path) -> None:
    if state.get("repo_common_dir") != str(common_dir.resolve()):
        raise InstallError("existing launcher state belongs to another Git repository")
    if state.get("installed_hooks_path") != str(target.resolve()):
        raise InstallError("trusted hook installation state names a different hooks directory")
    if state.get("config_scope") not in {"local", "worktree"}:
        raise InstallError("installation state has an invalid config scope")
    previous = state.get("previous_hooks_setting")
    if previous is not None and not isinstance(previous, str):
        raise InstallError("installation state has an invalid previous hooks path")
    previous_destination = state.get("previous_destination_hooks_setting")
    if previous_destination is not None and not isinstance(previous_destination, str):
        raise InstallError("installation state has an invalid prior destination hooks path")
    hook_names = state.get("hook_names")
    if (
        not isinstance(hook_names, list)
        or not all(isinstance(name, str) and name in HOOK_NAMES for name in hook_names)
    ):
        raise InstallError("installation state has an invalid hook event list")
    if len(set(hook_names)) != len(hook_names):
        raise InstallError("installation state has duplicate hook events")
    pinned_delegates = state.get("pinned_delegates")
    if not isinstance(pinned_delegates, dict) or not set(pinned_delegates).issubset(hook_names):
        raise InstallError("installation state has an invalid pinned-delegate manifest")
    for hook_name, delegate in pinned_delegates.items():
        if (
            not isinstance(delegate, dict)
            or not isinstance(delegate.get("snapshot"), str)
            or not delegate["snapshot"].startswith(f"delegates/{hook_name}.pin.")
            or not isinstance(delegate.get("sha256"), str)
            or len(delegate["sha256"]) != 64
            or any(char not in "0123456789abcdef" for char in delegate["sha256"])
            or delegate.get("runner") not in {"python", "shell", "batch", "native"}
        ):
            raise InstallError(f"installation state has an invalid pinned delegate: {hook_name}")
    source_head = state.get("installed_from_head")
    if not isinstance(source_head, str) or len(source_head) != 40 or any(
        char not in "0123456789abcdef" for char in source_head
    ):
        raise InstallError("installation state has an invalid source HEAD")
    managed = state.get("managed_files")
    expected = expected_managed_names(hook_names, pinned_delegates)
    if not isinstance(managed, dict) or set(managed) != expected:
        raise InstallError("installation state has an incomplete or conflicting managed-file manifest")
    for relative, digest in managed.items():
        if not isinstance(relative, str) or not isinstance(digest, str) or len(digest) != 64 or any(
            char not in "0123456789abcdef" for char in digest
        ):
            raise InstallError("installation state contains an invalid managed-file digest")


def reject_unmanaged_files(target: Path, state: dict[str, Any]) -> None:
    expected_files = set(state["managed_files"]) | {STATE_NAME}
    expected_dirs: set[str] = set()
    for relative in expected_files:
        parent = Path(relative).parent
        while parent != Path("."):
            expected_dirs.add(parent.as_posix())
            parent = parent.parent
    actual_files: set[str] = set()
    actual_dirs: set[str] = set()
    for child in target.rglob("*"):
        relative = child.relative_to(target).as_posix()
        if child.is_dir() and not child.is_symlink():
            actual_dirs.add(relative)
        else:
            actual_files.add(relative)
    if actual_files != expected_files or actual_dirs != expected_dirs:
        extra = sorted((actual_files | actual_dirs) - (expected_files | expected_dirs))
        missing = sorted((expected_files | expected_dirs) - (actual_files | actual_dirs))
        raise InstallError(f"launcher metadata inventory differs from its manifest; extra={extra}, missing={missing}")


def reject_other_trusted_install(previous_hooks: Path, target: Path) -> None:
    if previous_hooks.resolve() == target.resolve():
        return
    marker = previous_hooks / STATE_NAME
    if marker.exists():
        raise InstallError(
            "effective core.hooksPath contains another closeout launcher state; "
            "resolve the existing installation before installing here"
        )


def check_install(repo_arg: Path) -> None:
    repo, _git_dir, common_dir, head = repo_context(repo_arg)
    validate_captured_head_compatibility(repo, head)
    target = common_dir / INSTALL_DIR_NAME
    state = load_state(target)
    validate_state(state, target, common_dir)
    reject_unmanaged_files(target, state)
    _setting, hooks_path = effective_hooks_setting(repo)
    if hooks_path != target.resolve():
        raise InstallError("core.hooksPath no longer points to the trusted launcher directory")
    for relative, digest in state.get("managed_files", {}).items():
        path = (target / relative).resolve()
        try:
            path.relative_to(target.resolve())
        except ValueError as exc:
            raise InstallError("managed file path escapes the launcher directory") from exc
        if not path.is_file() or sha256(path) != digest:
            raise InstallError(f"installed launcher file is missing or changed: {relative}")
    print(f"trusted closeout hooks verified: {target}")


def install(
    repo_arg: Path,
    *,
    bootstrap_source: Path | None = None,
    expected_sha256: str | None = None,
) -> None:
    repo, _git_dir, common_dir, head = repo_context(repo_arg)
    previous_setting, previous_hooks = effective_hooks_setting(repo)
    target = common_dir / INSTALL_DIR_NAME
    contained_metadata_target(target, common_dir, repo)
    if target.exists() or target.is_symlink():
        state_file = target / STATE_NAME
        if state_file.is_file():
            check_install(repo)
            return
        raise InstallError(f"launcher directory already exists without trusted state: {target}")
    reject_other_trusted_install(previous_hooks, target)
    launcher_bytes = approved_launcher_bytes(repo, head, bootstrap_source, expected_sha256)
    validate_captured_head_compatibility(repo, head)
    origin_scope = config_origin_scope(repo) if previous_setting is not None else "local"
    # A repository-specific hooks path must never be written to a user-wide or
    # system-wide config. A local override is reversible: uninstall removes it,
    # revealing the original global/system setting again.
    config_scope = "worktree" if origin_scope == "worktree" else "local"
    previous_destination_setting = scoped_hooks_setting(repo, config_scope)
    hook_names = list(HOOK_NAMES)
    try:
        target.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise InstallError(f"launcher directory became occupied before install: {target}") from exc
    try:
        launcher_path = target / "trusted_closeout_security_launcher.py"
        launcher_path.write_bytes(launcher_bytes)
        if os.name != "nt":
            launcher_path.chmod(launcher_path.stat().st_mode | stat.S_IXUSR)
        descriptors = {
            name: delegate_descriptor(repo, previous_hooks, name, target, head)
            for name in hook_names
        }
        for hook_name in hook_names:
            (target / f"{hook_name}.delegate.json").write_text(
                json.dumps(descriptors[hook_name], sort_keys=True) + "\n", encoding="utf-8", newline="\n"
            )
            wrapper = target / hook_name
            wrapper.write_text(wrapper_text(target, hook_name), encoding="utf-8", newline="\n")
            if os.name != "nt":
                wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
        pinned_delegates = {
            name: {
                "snapshot": descriptor["snapshot"],
                "sha256": descriptor["sha256"],
                "runner": descriptor["runner"],
            }
            for name, descriptor in descriptors.items()
            if descriptor["kind"] == "pinned"
        }
        managed = sorted(expected_managed_names(hook_names, pinned_delegates))
        state = {
            "schema_version": STATE_SCHEMA,
            "repo_common_dir": str(common_dir),
            "installed_hooks_path": str(target.resolve()),
            "previous_hooks_setting": previous_setting,
            "previous_destination_hooks_setting": previous_destination_setting,
            "config_scope": config_scope,
            "installed_from_head": head,
            "hook_names": hook_names,
            "pinned_delegates": pinned_delegates,
            "managed_files": {relative: sha256(target / relative) for relative in managed},
        }
        (target / STATE_NAME).write_text(
            json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
        command = ["git", "-C", str(repo), "config", f"--{config_scope}", "core.hooksPath", str(target.resolve())]
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise InstallError(detail or "failed to point core.hooksPath at trusted metadata hooks")
    except Exception:
        # Do not erase a partial install: leave it for inspection and report the exact target.
        raise InstallError(f"installation stopped after writing {target}; inspect metadata before retrying") from None
    print(f"trusted closeout hooks installed under Git metadata: {target}")
    print("A separate runtime admission check is still required before protected publication.")


def uninstall(repo_arg: Path) -> None:
    repo, _git_dir, common_dir, _head = repo_context(repo_arg)
    target = common_dir / INSTALL_DIR_NAME
    state = load_state(target)
    validate_state(state, target, common_dir)
    reject_unmanaged_files(target, state)
    _setting, hooks_path = effective_hooks_setting(repo)
    if hooks_path != target.resolve():
        raise InstallError("core.hooksPath changed after installation; refusing to remove or override it")
    for relative, digest in state.get("managed_files", {}).items():
        path = (target / relative).resolve()
        try:
            path.relative_to(target.resolve())
        except ValueError as exc:
            raise InstallError("managed file path escapes the launcher directory") from exc
        if not path.is_file() or sha256(path) != digest:
            raise InstallError(f"managed file changed; refusing to delete it: {relative}")
    scope = state["config_scope"]
    previous_destination = state.get("previous_destination_hooks_setting")
    if previous_destination is None:
        command = ["git", "-C", str(repo), "config", f"--{scope}", "--unset", "core.hooksPath"]
    else:
        command = ["git", "-C", str(repo), "config", f"--{scope}", "core.hooksPath", str(previous_destination)]
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if result.returncode not in ({0, 5} if previous_destination is None else {0}):
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise InstallError(detail or "failed to restore prior core.hooksPath")
    for relative in state["managed_files"]:
        (target / relative).unlink()
    (target / STATE_NAME).unlink()
    for directory in sorted(
        (entry for entry in target.rglob("*") if entry.is_dir() and not entry.is_symlink()),
        key=lambda entry: len(entry.parts),
        reverse=True,
    ):
        directory.rmdir()
    try:
        target.rmdir()
    except OSError:
        raise InstallError(f"left non-empty metadata directory for manual inspection: {target}") from None
    print("trusted closeout hooks removed; previous core.hooksPath restored")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--install", action="store_true")
    actions.add_argument("--check", action="store_true")
    actions.add_argument("--uninstall", action="store_true")
    parser.add_argument("--bootstrap-source", type=Path)
    parser.add_argument("--expected-sha256")
    args = parser.parse_args(argv)
    try:
        if args.install:
            install(
                args.repo_root,
                bootstrap_source=args.bootstrap_source,
                expected_sha256=args.expected_sha256,
            )
        elif args.check:
            check_install(args.repo_root)
        else:
            uninstall(args.repo_root)
        return 0
    except InstallError as exc:
        print(f"closeout-hook-installer: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
