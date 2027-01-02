#!/usr/bin/env python
"""Minimal repo validator for machine-checkable rules in validator_config.yaml."""

from __future__ import annotations

import argparse
import datetime
import fnmatch
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from path_safety import has_reparse_component, is_reparse  # noqa: E402

ALLOWED_STATUS = {
    "planned",
    "stub",
    "active",
    "completed",
    "deprecated",
    "archived",
    "pending_owner_gate",
}
# VS038 and VS039 were retired on 2026-09-08 (00_Admin/logs/log_workbook_run.md); their ids are not reused.
IMPLEMENTED_RULE_IDS = {f"VS{number:03d}" for number in range(1, 38)} | {"VS040", "VS041", "VS042", "VS043"}
SUPPORTED_CONFIG_VERSIONS = frozenset({"0.1.0", "0.1.1"})
_MARKDOWNLINT_COMMAND = "markdownlint"
_MARKDOWNLINT_FIXED_ARGS = ("--config", ".markdownlint.json")
_SAFE_ISSUE_CODES = frozenset({"VS-CONFIG", *IMPLEMENTED_RULE_IDS})
_WORKBOOK_TOPOLOGIES = frozenset({"single_agent", "multi_agent", "hybrid"})
_WORKBOOK_LANES = frozenset(
    {"Coordinator", "Planner", "Researcher", "Executor", "Builder", "Reviewer", "Linter", "Closer"}
)
_WORKBOOK_DELEGATION_POLICIES = frozenset(
    {"none", "explicit_only", "coordinator_judgment", "conditional", "proactive_allowed"}
)
_WORKBOOK_CONVERGENCE_PROFILES = frozenset(
    {"iterative_convergence_minimal", "iterative_convergence_standard"}
)
_WORKBOOK_MODEL_LEVELS = frozenset({"low", "medium", "high"})
_WORKBOOK_MODEL_PROFILE_LEVELS = frozenset({"low", "medium", "high", "maximum"})


def _sanitize_issue(message: str, repo_root: str) -> str:
    """Keep diagnostics actionable without exposing machine-specific paths."""

    rendered = str(message)
    root = os.path.abspath(repo_root)
    root_variants = {root, root.replace("\\", "/"), root.replace("/", "\\")}
    for variant in sorted(root_variants, key=len, reverse=True):
        rendered = re.sub(
            re.escape(variant) + r"[\\/]",
            "<repo-root>/",
            rendered,
            flags=re.IGNORECASE,
        )
        rendered = re.sub(re.escape(variant), "<repo-root>", rendered, flags=re.IGNORECASE)

    # Redact absolute paths outside the repo while retaining rule ids,
    # repo-relative paths, and the diagnostic message itself.
    rendered = re.sub(
        r"(?<![\w<>])(?:[A-Za-z]:[\\/]|\\\\)(?:[^\s:()]+[\\/])*[^\s:()]+",
        "<external-path>",
        rendered,
    )
    rendered = re.sub(
        r"(?<![\w<>])/(?!/)(?:[^\s:()]+/)+[^\s:()]+",
        "<external-path>",
        rendered,
    )
    return rendered.replace("\\", "/")


def _safe_issue_code(message: str) -> str:
    """Return only a fixed validator code for user-visible diagnostics."""
    for code in _SAFE_ISSUE_CODES:
        if message.startswith(f"{code}:"):
            return code
    return "VALIDATOR"


def _safe_issue_reference(message: str) -> str:
    """Return an opaque reference without exposing diagnostic contents."""
    return hashlib.sha256(message.encode("utf-8", errors="replace")).hexdigest()[:12]


def _safe_issue_summary(message: str, disposition: str) -> str:
    """Keep rule identity and correlation while excluding arbitrary issue text."""
    return f"{_safe_issue_code(message)} {disposition} [ref:{_safe_issue_reference(message)}]"


def _real_path(path: str) -> str:
    """Return a real path while preserving display casing."""
    return os.path.realpath(os.path.abspath(path))


def _comparison_path(path: str) -> str:
    """Return a case-normalized real path for containment comparisons."""
    return os.path.normcase(_real_path(path))


def _is_within(path: str, root: str) -> bool:
    """Return true only when path is root or a descendant of root."""
    try:
        candidate = _comparison_path(path)
        trusted = _comparison_path(root)
        return os.path.commonpath([candidate, trusted]) == trusted
    except ValueError:
        return False


def _is_reparse_point(path: str) -> bool:
    """Reject symlinks/junctions at a security boundary."""
    return is_reparse(Path(path))


def _has_reparse_component(path: str, root: str) -> bool:
    """Detect a reparse point in the lexical path before resolution."""
    return has_reparse_component(Path(path), Path(root))


def _normalize_configured_path(path: str, *, label: str) -> str:
    """Interpret configured paths consistently across Windows and POSIX hosts."""
    value = os.fspath(path)
    if os.name != "nt":
        # Configuration may be authored on Windows and evaluated in Linux CI.
        # Treat backslashes as separators so ``..\\outside`` cannot become a
        # harmless-looking filename inside the repository.
        value = value.replace("\\", "/")
        if re.match(r"^[A-Za-z]:/", value) or value.startswith("//"):
            raise ValueError(f"{label} uses a foreign absolute path: {path}")
    return value


def _validate_repo_path(path: str, repo_root: str, *, label: str, must_exist: bool = True) -> str:
    """Inspect lexical identity before resolving a path for containment."""
    lexical_path = os.path.abspath(_normalize_configured_path(path, label=label))
    lexical_root = os.path.abspath(repo_root)
    if _has_reparse_component(lexical_path, lexical_root):
        raise ValueError(f"{label} crosses a symlink/reparse point: {path}")
    resolved = _real_path(lexical_path)
    trusted_root = _real_path(lexical_root)
    if not _is_within(resolved, trusted_root):
        raise ValueError(f"{label} resolves outside repo root: {path}")
    if must_exist and not os.path.exists(resolved):
        raise ValueError(f"{label} does not exist: {path}")
    return resolved


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_lf_text_file(path: str) -> str:
    """Hash UTF-8 text using canonical LF line endings across checkouts."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        raise
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def _trusted_directory_files(root: str) -> Tuple[Path, List[Path]]:
    """List a trusted tree's files after rejecting links and reparse points."""
    root_path = Path(root)
    if not root_path.is_dir() or _is_reparse_point(str(root_path)):
        raise ValueError(f"trusted package root is missing or reparse-linked: {root}")
    files: List[Path] = []
    for current, directories, names in os.walk(root, topdown=True, followlinks=False):
        # npm creates OS-specific command shims and may use links under these
        # generated bin directories. Exclude only node_modules/.bin before
        # inspecting its entries; dependency package payload remains covered.
        if Path(current).name == "node_modules":
            for name in directories:
                if name == ".bin" and _is_reparse_point(str(Path(current) / name)):
                    raise ValueError(
                        f"trusted package tree contains a reparse directory: {Path(current) / name}"
                    )
            directories[:] = [name for name in directories if name != ".bin"]
        for name in directories:
            directory = Path(current) / name
            if _is_reparse_point(str(directory)):
                raise ValueError(f"trusted package tree contains a reparse directory: {directory}")
        for name in names:
            file_path = Path(current) / name
            if _is_reparse_point(str(file_path)):
                raise ValueError(f"trusted package tree contains a reparse file: {file_path}")
            files.append(file_path)
    return root_path, files


def _sha256_directory(root: str) -> str:
    """Hash a trusted package tree without following links or ambient paths."""
    root_path, files = _trusted_directory_files(root)
    digest = hashlib.sha256()
    # Sort by the package-relative POSIX path. normcase() is platform-specific
    # (case-folding on Windows, identity on POSIX), so it gives the same tree a
    # different digest on GitHub's Linux runner and on local Windows installs.
    for file_path in sorted(files, key=lambda item: item.relative_to(root_path).as_posix()):
        relative = file_path.relative_to(root_path).as_posix().encode("utf-8")
        content = file_path.read_bytes()
        digest.update(relative)
        digest.update(b"\0")
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return digest.hexdigest()


def _resolve_trusted_markdownlint(params: Dict[str, Any]) -> List[str]:
    """Resolve only the pinned node and markdownlint entrypoint from config."""
    command = str(params.get("command", ""))
    if command != _MARKDOWNLINT_COMMAND:
        raise ValueError(f"unsupported validator command: {command!r}")
    if str(params.get("allow_dynamic_resolution", "false")).lower() == "true":
        raise ValueError("dynamic package resolution is disabled by validator policy")
    fixed_args = params.get("fixed_args", [])
    if fixed_args != list(_MARKDOWNLINT_FIXED_ARGS):
        raise ValueError(f"markdownlint fixed args must be {_MARKDOWNLINT_FIXED_ARGS!r}")
    if os.name != "nt":
        return _resolve_trusted_ci_markdownlint(params)
    if params.get("trusted_node_root") != "program_files":
        raise ValueError("markdownlint node root must be the approved program_files token")
    if params.get("trusted_markdownlint_root") != "user_appdata":
        raise ValueError("markdownlint package root must be the approved user_appdata token")

    program_files = os.environ.get("ProgramFiles")
    if not program_files:
        raise ValueError("ProgramFiles is required for the trusted markdownlint tool")
    user_appdata = os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    node_path = os.path.abspath(
        os.path.join(program_files, str(params.get("trusted_node_relative", "")))
    )
    entrypoint = os.path.abspath(
        os.path.join(user_appdata, str(params.get("trusted_markdownlint_relative", "")))
    )
    if _has_reparse_component(node_path, program_files) or _has_reparse_component(entrypoint, user_appdata):
        raise ValueError("trusted markdownlint executable or package crosses a reparse point")
    if not os.path.isfile(node_path) or not os.path.isfile(entrypoint):
        raise ValueError("pinned markdownlint executable or entrypoint is unavailable")

    expected_node = str(params.get("trusted_node_sha256", "")).lower()
    expected_entrypoint = str(params.get("trusted_entrypoint_sha256", "")).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_node) or not re.fullmatch(r"[0-9a-f]{64}", expected_entrypoint):
        raise ValueError("trusted markdownlint hashes are missing or malformed")
    if _sha256_file(node_path) != expected_node:
        raise ValueError("trusted node executable hash mismatch")
    if _sha256_file(entrypoint) != expected_entrypoint:
        raise ValueError("trusted markdownlint entrypoint hash mismatch")

    package_root = str(Path(entrypoint).parent)
    package_file = os.path.join(package_root, "package.json")
    if not os.path.isfile(package_file):
        raise ValueError("trusted markdownlint package metadata is missing")
    try:
        package = json.loads(Path(package_file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("trusted markdownlint package metadata is unreadable") from exc
    if package.get("version") != params.get("trusted_package_version"):
        raise ValueError("trusted markdownlint package version mismatch")
    expected_tree = str(params.get("trusted_package_tree_sha256", "")).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_tree):
        raise ValueError("trusted markdownlint package-tree hash is missing or malformed")
    if _sha256_directory(package_root) != expected_tree:
        raise ValueError("trusted markdownlint package-tree hash mismatch")
    return [node_path, entrypoint]


def _resolve_trusted_ci_markdownlint(params: Dict[str, Any]) -> List[str]:
    """Resolve Markdownlint installed from the repository's integrity-pinned lockfile."""
    if os.environ.get("GITHUB_ACTIONS", "").lower() != "true" or os.environ.get("CI", "").lower() != "true":
        raise ValueError("non-Windows markdownlint execution is restricted to GitHub Actions")
    if params.get("trusted_ci_node_root") != "runner_tool_cache":
        raise ValueError("CI node root must be the approved runner_tool_cache token")
    runner_root = os.environ.get("RUNNER_TOOL_CACHE")
    node_candidate = shutil.which("node")
    if not runner_root or not node_candidate:
        raise ValueError("GitHub runner tool cache or Node executable is unavailable")
    node_path = os.path.abspath(node_candidate)
    if not _is_within(node_path, runner_root) or _has_reparse_component(node_path, runner_root):
        raise ValueError("trusted CI Node executable escapes or crosses a link in RUNNER_TOOL_CACHE")
    expected_version = str(params.get("trusted_ci_node_version", ""))
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", expected_version):
        raise ValueError("trusted CI Node version is missing or malformed")
    expected_node = str(params.get("trusted_ci_node_sha256", "")).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_node):
        raise ValueError("trusted CI Node hash is missing or malformed")
    if _sha256_file(node_path) != expected_node:
        raise ValueError("trusted CI Node executable hash mismatch")
    try:
        version_result = subprocess.run(
            [node_path, "--version"], capture_output=True, text=True, check=False
        )
    except OSError as exc:
        raise ValueError("trusted CI Node version could not be read") from exc
    if version_result.returncode != 0 or version_result.stdout.strip() != f"v{expected_version}":
        raise ValueError(f"trusted CI Node version must be {expected_version}")

    workspace = os.environ.get("GITHUB_WORKSPACE")
    if not workspace or _has_reparse_component(workspace, workspace):
        raise ValueError("GitHub workspace is unavailable or link-routed")
    install_root_token = params.get("trusted_ci_install_root")
    if install_root_token != ".github/tools/markdownlint":
        raise ValueError("CI markdownlint install root must be the approved repository path")
    install_root = Path(workspace) / install_root_token
    lockfile = install_root / "package-lock.json"
    expected_lock = str(params.get("trusted_ci_lockfile_sha256", "")).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_lock):
        raise ValueError("trusted CI markdownlint lockfile hash is missing or malformed")
    if not lockfile.is_file() or _has_reparse_component(str(lockfile), workspace):
        raise ValueError("trusted CI markdownlint lockfile is unavailable or link-routed")
    if _sha256_lf_text_file(str(lockfile)) != expected_lock:
        raise ValueError("trusted CI markdownlint lockfile hash mismatch")
    entrypoint = str(install_root / "node_modules" / "markdownlint-cli" / "markdownlint.js")
    if _has_reparse_component(entrypoint, workspace) or not os.path.isfile(entrypoint):
        raise ValueError("pinned CI markdownlint entrypoint is unavailable or link-routed")
    expected_entrypoint = str(params.get("trusted_entrypoint_sha256", "")).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_entrypoint):
        raise ValueError("trusted markdownlint entrypoint hash is missing or malformed")
    if _sha256_file(entrypoint) != expected_entrypoint:
        raise ValueError("trusted markdownlint entrypoint hash mismatch")

    package_file = Path(entrypoint).parent / "package.json"
    if not package_file.is_file():
        raise ValueError("trusted markdownlint package metadata is missing")
    try:
        package = json.loads(package_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("trusted markdownlint package metadata is unreadable") from exc
    if package.get("version") != params.get("trusted_package_version"):
        raise ValueError("trusted markdownlint package version mismatch")
    # npm ci validates each installed archive against the checked-in lockfile's
    # integrity value. Validate every installed dependency for links too; a
    # single portable tree digest is unsuitable for runner-installed packages.
    _trusted_directory_files(str(install_root / "node_modules"))
    return [node_path, entrypoint]


def read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def detect_git_root(start_dir: str) -> str:
    start_dir = _real_path(start_dir)
    try:
        result = subprocess.run(
            ["git", "-C", start_dir, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=True,
        )
        root = result.stdout.strip()
        if root:
            return _real_path(root)
    except Exception:
        pass
    return _real_path(start_dir)


def resolve_repo_root(repo_root_arg: str | None, default_root: str) -> str:
    if not repo_root_arg:
        return os.path.normpath(default_root)
    candidate = repo_root_arg
    if not os.path.isabs(candidate):
        # Relative to the caller's directory, so a governed repo's hook can pass
        # `--repo-root .` to this engine while the engine lives in ai_ops.
        candidate = os.path.join(os.getcwd(), candidate)
    return _real_path(candidate)


def split_front_matter(text: str) -> Tuple[Dict[str, str], str]:
    if not text.startswith("---"):
        return {}, ""
    end_idx = text.find("\n---", 3)
    if end_idx == -1:
        return {}, ""
    fm = text[3:end_idx].strip().splitlines()
    data: Dict[str, str] = {}
    key_re = re.compile(r"^\s*([A-Za-z0-9_]+)\s*:\s*(.*)$")
    for line in fm:
        match = key_re.match(line)
        if not match:
            continue
        key, value = match.group(1), match.group(2).strip().strip('"').strip("'")
        data[key] = value
    return data, text[end_idx + 4 :]


def count_h1(text: str) -> int:
    count = 0
    in_fence = False
    for line in text.splitlines():
        if line.startswith("```"):
            in_fence = not in_fence
        elif not in_fence and line.startswith("# "):
            count += 1
    return count


def expand_patterns(repo_root: str, patterns: List[str]) -> List[str]:
    results: List[str] = []
    for pattern in patterns:
        if os.path.isabs(pattern):
            raise ValueError(f"Configured path pattern must be relative: {pattern}")
        if pattern.startswith(("../<work_repo>", "../<governed_repo>")):
            # Cross-repo registry keys are validated by their owning rule and
            # intentionally remain symbolic; they are not local glob roots.
            continue
        full = os.path.join(repo_root, pattern)
        if not _is_within(full, repo_root):
            raise ValueError(f"Configured path pattern escapes repo root: {pattern}")
        matches = glob.glob(full, recursive=True)
        for match in matches:
            resolved = _validate_repo_path(match, repo_root, label="configured path")
            results.append(resolved)
    return sorted(set(results))


def filter_machine_local_artifacts(paths: List[str], repo_root: str) -> List[str]:
    """Keep ignored closeout packets out of governed document validation."""
    packet_prefix = os.path.normpath(
        os.path.join("90_Sandbox", "ai_workbooks", "_closeout_packets")
    ).casefold()
    return [
        path
        for path in paths
        if not os.path.normpath(os.path.relpath(path, repo_root)).casefold().startswith(
            packet_prefix + os.sep
        )
    ]


def list_tracked_files(root: str) -> List[str]:
    """Return the Git index inventory for the versioned repository map.

    Untracked files and unstaged deletions do not change the committed tree.
    Staged additions and deletions are already reflected in the index.
    """
    result = subprocess.run(
        ["git", "-c", "core.quotepath=false", "-C", str(root), "ls-files", "--cached", "-z"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="surrogateescape",
        check=False,
    )
    if result.returncode != 0:
        if (Path(root) / ".git").exists():
            raise RuntimeError("Cannot read Git index for repository map")
        return []
    return sorted(set(path for path in result.stdout.split("\0") if path))

def _should_exclude_repo_path(parts: List[str]) -> bool:
    excludes = {
        ".git",
        ".ruff_cache",
        "__pycache__",
        ".mypy_cache",
        ".idea",
        ".vscode",
        "node_modules",
        "99_Trash",
    }
    return any(part in excludes for part in parts)


def build_repo_tree_from_paths(paths: List[str]) -> str:
    lines = ["."]
    root: Dict[str, Any] = {"dirs": {}, "files": set()}

    for rel_path in paths:
        normalized = rel_path.replace("\\", "/").strip("/")
        if not normalized:
            continue
        parts = normalized.split("/")
        if _should_exclude_repo_path(parts):
            continue

        node = root
        for part in parts[:-1]:
            dirs = node["dirs"]
            if part not in dirs:
                dirs[part] = {"dirs": {}, "files": set()}
            node = dirs[part]
        node["files"].add(parts[-1])

    def walk(node: Dict[str, Any], prefix: str = "") -> None:
        entries: List[Tuple[str, bool, Dict[str, Any] | None]] = []
        for name, child in node["dirs"].items():
            entries.append((name, True, child))
        for name in node["files"]:
            entries.append((name, False, None))

        entries.sort(key=lambda item: item[0])
        count = len(entries)
        for idx, (name, is_dir, child) in enumerate(entries):
            last = idx == count - 1
            connector = "+-- " if last else "|-- "
            lines.append(f"{prefix}{connector}{name}{'/' if is_dir else ''}")
            if is_dir and child is not None:
                extension = "    " if last else "|   "
                walk(child, prefix + extension)

    walk(root)
    return "\n".join(lines)


def build_repo_tree(root: str) -> str:
    tracked = list_tracked_files(root)
    if tracked or (Path(root) / ".git").exists():
        return build_repo_tree_from_paths(tracked)

    excludes = {
        ".git",
        ".ruff_cache",
        "__pycache__",
        ".mypy_cache",
        ".idea",
        ".vscode",
        "node_modules",
        "99_Trash",
    }
    lines = ["."]

    def walk(path: str, prefix: str = "") -> None:
        entries = []
        for name in sorted(os.listdir(path)):
            if name in excludes:
                continue
            full = os.path.join(path, name)
            entries.append((name, os.path.isdir(full)))
        count = len(entries)
        for idx, (name, is_dir) in enumerate(entries):
            last = idx == count - 1
            connector = "+-- " if last else "|-- "
            lines.append(f"{prefix}{connector}{name}{'/' if is_dir else ''}")
            if is_dir:
                extension = "    " if last else "|   "
                walk(os.path.join(path, name), prefix + extension)

    walk(root)
    return "\n".join(lines)


def check_markdownlint(
    paths: List[str],
    errors: List[str],
    params: Dict[str, Any],
    repo_root: str,
) -> None:
    try:
        cmd_parts = _resolve_trusted_markdownlint(params)
    except ValueError as exc:
        errors.append(f"VS015: {exc}")
        return
    if not paths:
        errors.append("VS015: no paths configured for markdownlint")
        return

    base_command = [*cmd_parts, *_MARKDOWNLINT_FIXED_ARGS]

    def is_cmd_too_long(message: str) -> bool:
        return "command line is too long" in message.lower()

    def run_markdownlint(selected_paths: List[str]) -> subprocess.CompletedProcess[str] | None:
        env = os.environ.copy()
        env["npm_config_offline"] = "true"
        try:
            return subprocess.run(
                [*base_command, *selected_paths],
                capture_output=True,
                text=True,
                check=False,
                env=env,
                cwd=repo_root,
            )
        except OSError as exc:
            if getattr(exc, "winerror", None) == 206 or is_cmd_too_long(str(exc)):
                return subprocess.CompletedProcess(
                    args=[*base_command, *selected_paths],
                    returncode=1,
                    stdout="",
                    stderr="command line is too long",
                )
            errors.append(f"VS015: failed to execute {cmd_parts[0]}: {exc}")
            return None

    result = run_markdownlint(paths)
    if result is None:
        return
    if result.returncode != 0:
        detail = result.stdout.strip() or result.stderr.strip()
        if detail and is_cmd_too_long(detail):
            max_cmd_len = 7000
            base_len = sum(len(part) + 1 for part in base_command)
            chunk: List[str] = []
            chunk_len = base_len
            for path in paths:
                path_len = len(path) + 1
                if chunk and (chunk_len + path_len > max_cmd_len):
                    chunk_result = run_markdownlint(chunk)
                    if chunk_result is None:
                        return
                    if chunk_result.returncode != 0:
                        chunk_detail = chunk_result.stdout.strip() or chunk_result.stderr.strip()
                        message = chunk_detail if chunk_detail else "markdownlint returned non-zero exit code"
                        errors.append(f"VS015: markdownlint failed: {message}")
                        return
                    chunk = [path]
                    chunk_len = base_len + path_len
                else:
                    chunk.append(path)
                    chunk_len += path_len
            if chunk:
                chunk_result = run_markdownlint(chunk)
                if chunk_result is None:
                    return
                if chunk_result.returncode != 0:
                    chunk_detail = chunk_result.stdout.strip() or chunk_result.stderr.strip()
                    message = chunk_detail if chunk_detail else "markdownlint returned non-zero exit code"
                    errors.append(f"VS015: markdownlint failed: {message}")
                    return
            return
        message = detail if detail else "markdownlint returned non-zero exit code"
        errors.append(f"VS015: markdownlint failed: {message}")


def check_repo_structure_consistency(structure_root: str, map_paths: List[str], errors: List[str]) -> None:
    expected = build_repo_tree(structure_root).replace("\r\n", "\n")
    for path in map_paths:
        if not os.path.exists(path):
            errors.append(f"VS016: map file missing {path}")
            continue
        canonical = Path(structure_root).resolve() / "repo_structure.txt"
        if Path(path).resolve() == canonical and (Path(structure_root) / ".git").exists():
            indexed = subprocess.run(
                ["git", "-C", structure_root, "show", ":repo_structure.txt"],
                capture_output=True, check=False,
            )
            if indexed.returncode != 0:
                errors.append(f"VS016: cannot read indexed repo structure map: {path}")
                continue
            actual = indexed.stdout.decode("utf-8").replace("\r\n", "\n")
        else:
            actual = read_text(path).replace("\r\n", "\n")
        if actual != expected:
            errors.append(f"VS016: repo structure map out of date: {path}")


def resolve_repo_structure_paths(repo_root: str, configured_paths: List[str]) -> List[str]:
    """Resolve repo map paths for monorepo and split-repo modes.

    Canonical target is <repo_root>/repo_structure.txt.
    Compatibility target for older monorepo layouts is <repo_root>/../repo_structure.txt.
    When canonical exists, prefer it exclusively to avoid validating stale fallback maps.
    """
    resolved: List[str] = []
    seen: set[str] = set()
    base_paths = configured_paths or ["repo_structure.txt"]

    for rel in base_paths:
        joined = os.path.normpath(os.path.join(repo_root, rel))
        candidates = [joined]

        if os.path.basename(rel) == "repo_structure.txt":
            canonical = os.path.normpath(os.path.join(repo_root, "repo_structure.txt"))
            fallback = os.path.normpath(os.path.join(repo_root, "..", "repo_structure.txt"))
            candidates = [canonical] if os.path.exists(canonical) else [canonical, fallback]

        for path in candidates:
            if path not in seen:
                resolved.append(path)
                seen.add(path)
    return resolved


def check_ambiguous_terms(
    files: List[str],
    patterns: List[str],
    errors: List[str],
    warnings: List[str],
    severity: str,
    rule_id: str,
) -> None:
    compiled = [re.compile(pat, flags=re.IGNORECASE) for pat in patterns]
    for path in files:
        text = read_text(path)
        for pattern in compiled:
            if pattern.search(text):
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"{rule_id}: {path} contains ambiguous term '{pattern.pattern}'",
                )


def check_forbidden_patterns(
    files: List[str],
    patterns: List[str],
    errors: List[str],
    warnings: List[str],
    severity: str,
    rule_id: str,
) -> None:
    compiled = [re.compile(pat, flags=re.IGNORECASE) for pat in patterns]
    for path in files:
        text = read_text(path)
        for pattern in compiled:
            if pattern.search(text):
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"{rule_id}: forbidden pattern '{pattern.pattern}' found in {path}",
                )


def read_local_work_repo_names(repo_root: str) -> List[str]:
    config_path = os.path.join(repo_root, ".ai_ops", "local", "config.yaml")
    if not os.path.exists(config_path):
        return []

    names: set[str] = set()
    text = read_text(config_path)
    for match in re.finditer(r"^\s*-\s*path:\s*([^\s#]+)", text, flags=re.MULTILINE):
        raw = match.group(1).strip().strip('"').strip("'")
        raw = raw.rstrip("/\\")
        candidate = os.path.basename(raw)
        if candidate:
            names.add(candidate)
    return sorted(names)


def record_issue(errors: List[str], warnings: List[str], severity: str, message: str) -> None:
    if severity == "warning":
        warnings.append(message)
    else:
        errors.append(message)


def parse_config(path: str) -> Dict[str, Any]:
    """
    Minimal parser for validator_config.yaml. Supports top-level keys, lists, and
    nested dicts with two-space indentation.
    """
    lines = read_text(path).splitlines()
    data: Dict[str, Any] = {}
    current_rule: Dict[str, Any] | None = None
    current_param_key: str | None = None
    in_rules = False
    in_paths = False
    in_params = False
    in_include_paths = False

    def add_rule():
        nonlocal current_rule
        if current_rule is not None:
            data.setdefault("rules", []).append(current_rule)
        current_rule = {}

    for raw in lines:
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        if raw.startswith("version:"):
            data["version"] = raw.split(":", 1)[1].strip()
            continue
        if raw.startswith("validator_id:"):
            data["validator_id"] = raw.split(":", 1)[1].strip()
            continue
        if raw.startswith("description:"):
            data["description"] = raw.split(":", 1)[1].strip()
            continue
        if raw.startswith("inputs:"):
            data["inputs"] = {}
            continue
        if raw.strip().startswith("repo_root:"):
            data.setdefault("inputs", {})["repo_root"] = raw.split(":", 1)[1].strip()
            continue
        if raw.strip().startswith("include_paths:"):
            in_include_paths = True
            data.setdefault("inputs", {})["include_paths"] = []
            continue
        if in_include_paths and raw.strip().startswith("- "):
            data["inputs"]["include_paths"].append(raw.strip()[2:].strip())
            continue
        if raw.startswith("rules:"):
            in_include_paths = False
            in_rules = True
            data["rules"] = []
            continue

        if in_rules and raw.strip().startswith("- id:"):
            add_rule()
            current_rule["id"] = raw.split(":", 1)[1].strip()
            in_paths = False
            in_params = False
            continue

        if current_rule is None:
            continue

        if raw.strip().startswith("enabled:"):
            enabled_value = raw.split(":", 1)[1].strip().strip("'").strip('"')
            if enabled_value.lower() in {"true", "false"}:
                current_rule["enabled"] = enabled_value.lower() == "true"
            else:
                # Preserve invalid values so the envelope validator can fail
                # closed instead of silently converting them to false.
                current_rule["enabled"] = enabled_value
            continue
        if raw.strip().startswith("paths:"):
            in_paths = True
            in_params = False
            current_rule["paths"] = []
            continue
        if in_paths and raw.strip().startswith("- "):
            current_rule["paths"].append(raw.strip()[2:].strip())
            continue
        if raw.strip().startswith("params:"):
            in_params = True
            in_paths = False
            current_rule["params"] = {}
            current_param_key = None
            continue
        if in_params and raw.strip().startswith("- ") and current_param_key:
            item = raw.strip()[2:].strip().strip("'").strip('"')
            current_rule["params"].setdefault(current_param_key, []).append(item)
            continue
        if in_params and ":" in raw:
            key, val = raw.strip().split(":", 1)
            val = val.strip().strip("'").strip('"')
            if val == "":
                current_rule["params"][key] = []
                current_param_key = key
            else:
                current_rule["params"][key] = val
                current_param_key = None
            continue

    add_rule()
    return data


def validate_config_envelope(config: Dict[str, Any], config_path: str, repo_root: str) -> List[str]:
    """Validate the small config language before any configured check runs.

    The validator is intentionally fail-closed here: a malformed or path-escaping
    rule must not silently reduce the set of checks or make the process execute
    against an attacker-selected checkout.
    """
    errors: List[str] = []
    if config.get("validator_id") != "validator_v1":
        errors.append(f"VS-CONFIG: unsupported validator_id in {config_path}")
    if str(config.get("version", "")) not in SUPPORTED_CONFIG_VERSIONS:
        errors.append(f"VS-CONFIG: unsupported config version in {config_path}")
    rules = config.get("rules")
    if not isinstance(rules, list) or not rules:
        errors.append("VS-CONFIG: rules must be a non-empty list")
        return errors
    seen: set[str] = set()
    for index, rule in enumerate(rules, start=1):
        if not isinstance(rule, dict):
            errors.append(f"VS-CONFIG: rule {index} is not a mapping")
            continue
        rule_id = rule.get("id")
        if not isinstance(rule_id, str) or not re.fullmatch(r"VS\d{3}", rule_id):
            errors.append(f"VS-CONFIG: rule {index} has invalid id {rule_id!r}")
            continue
        if rule_id not in IMPLEMENTED_RULE_IDS:
            errors.append(f"VS-CONFIG: {rule_id} is not an implemented validator rule")
        if rule_id in seen:
            errors.append(f"VS-CONFIG: duplicate rule id {rule_id}")
        seen.add(rule_id)
        if "enabled" not in rule:
            errors.append(f"VS-CONFIG: {rule_id} must declare enabled: true or false")
        elif not isinstance(rule["enabled"], bool):
            errors.append(f"VS-CONFIG: {rule_id} enabled must be boolean")
        paths = rule.get("paths", [])
        if not isinstance(paths, list):
            errors.append(f"VS-CONFIG: {rule_id} paths must be a list")
            continue
        for raw_path in paths:
            if not isinstance(raw_path, str) or not raw_path.strip():
                errors.append(f"VS-CONFIG: {rule_id} contains an empty path")
                continue
            symbolic_cross_repo = raw_path.startswith(("../<work_repo>", "../<governed_repo>"))
            if os.path.isabs(raw_path) or (
                not symbolic_cross_repo
                and not _is_within(os.path.join(repo_root, raw_path), repo_root)
            ):
                errors.append(f"VS-CONFIG: {rule_id} path escapes repo root: {raw_path}")
        baseline = (rule.get("params") or {}).get("baseline_exclude", [])
        if not isinstance(baseline, list) or any(
            not isinstance(item, str)
            or not item.strip()
            or os.path.isabs(item)
            or ".." in item.replace("\\", "/").split("/")
            for item in baseline
        ):
            errors.append(f"VS-CONFIG: {rule_id} baseline_exclude must be a list of repo-relative globs")
        elif any(re.fullmatch(r"[*?/\\\[\]]*", item.strip()) for item in baseline):
            errors.append(f"VS-CONFIG: {rule_id} baseline_exclude needs a literal path segment, not only wildcards")
        if rule_id == "VS040" and not re.fullmatch(
            r"[0-4]", str((rule.get("params") or {}).get("min_authority_level", "3")).strip()
        ):
            errors.append("VS-CONFIG: VS040 min_authority_level must be a single digit from 0 to 4")
        if rule_id == "VS041" and not re.fullmatch(
            r"\d{1,4}", str((rule.get("params") or {}).get("default_file_budget", "15")).strip()
        ):
            errors.append("VS-CONFIG: VS041 default_file_budget must be a whole number")
        if rule_id in ("VS042", "VS043") and _iso_date((rule.get("params") or {}).get("created_after")) is None:
            errors.append(f"VS-CONFIG: {rule_id} created_after must be a YYYY-MM-DD date")
        if rule_id == "VS036":
            vs036 = rule.get("params") or {}
            exempt = vs036.get("containment_exempt") or []
            if vs036.get("containment_severity", "warning") not in ("warning", "error") or not isinstance(
                exempt, list
            ) or any(not isinstance(item, str) or not _CONTAINMENT_EXEMPT_ID.fullmatch(item) for item in exempt):
                errors.append(
                    "VS-CONFIG: VS036 containment_severity must be warning or error "
                    "and containment_exempt a list of artifact ids"
                )
    return errors


def check_front_matter(files: List[str], errors: List[str]) -> None:
    for path in files:
        text = read_text(path)
        if not text.startswith("---"):
            errors.append(f"VS001: {path} missing front matter delimiter")
            continue
        if "\n---" not in text[3:]:
            errors.append(f"VS001: {path} front matter not closed")


def check_single_h1(files: List[str], errors: List[str]) -> None:
    for path in files:
        text = read_text(path)
        h1_count = count_h1(text)
        if h1_count != 1:
            errors.append(f"VS002: {path} has {h1_count} H1 headings")


def check_status_values(files: List[str], errors: List[str]) -> None:
    for path in files:
        text = read_text(path)
        fm, _ = split_front_matter(text)
        status = fm.get("status")
        if not status:
            errors.append(f"VS003: {path} missing status in front matter")
            continue
        if status not in ALLOWED_STATUS:
            errors.append(f"VS003: {path} has invalid status '{status}'")


def check_required_fields(files: List[str], required: List[str], errors: List[str], rule_id: str) -> None:
    for path in files:
        text = read_text(path)
        fm, _ = split_front_matter(text)
        for key in required:
            if key not in fm:
                errors.append(f"{rule_id}: {path} missing front matter key '{key}'")


def check_required_fields_warn(
    files: List[str],
    required: List[str],
    errors: List[str],
    warnings: List[str],
    rule_id: str,
    severity: str = "warning",
    new_only: bool = False,
    repo_root: str = "",
) -> None:
    """Check required frontmatter fields with configurable severity."""
    candidates = list(files)
    if new_only and repo_root:
        new_paths = set(_list_new_git_paths(repo_root))
        candidates = [p for p in candidates if p in new_paths]
    for path in candidates:
        text = read_text(path)
        fm, _ = split_front_matter(text)
        for key in required:
            if key not in fm:
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"{rule_id}: {path} missing front matter key '{key}'",
                )


def check_status_field_values(
    files: List[str],
    allowed: set,
    errors: List[str],
    rule_id: str,
) -> None:
    """VS030: Check that status field value is in the allowed set. Emit error if invalid."""
    allowed_sorted = sorted(allowed)
    for path in files:
        text = read_text(path)
        fm, _ = split_front_matter(text)
        status = fm.get("status")
        if status is None:
            continue  # Missing status is caught by VS006/VS003; not this rule's concern
        if status not in allowed:
            errors.append(
                f"{rule_id}: {path} has invalid status '{status}'."
                f" Allowed values: {allowed_sorted}"
            )


def _open_checklist_items(body: str) -> List[str]:
    """Return text after '- [ ] ' for each open checkbox outside fenced code blocks."""
    items: List[str] = []
    in_fence = False
    for line in body.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        stripped = line.strip()
        if stripped.startswith("- [ ] "):
            items.append(stripped[6:].strip())
    return items


def _parse_checklist_allowance(fm_text: str) -> Dict[str, Any] | None:
    """Parse a 'checklist_allowance:' mapping from raw front-matter text (R-6).

    Returns None when absent; otherwise kind/target_artifact/rationale (str|None)
    and open_items (list). Minimal two-space-indented block parser.
    """
    lines = fm_text.splitlines()
    start = None
    for idx, line in enumerate(lines):
        if line.startswith("checklist_allowance:"):
            start = idx
            break
    if start is None:
        return None
    result: Dict[str, Any] = {"kind": None, "target_artifact": None, "rationale": None, "open_items": []}
    in_open = False
    for line in lines[start + 1:]:
        if line.strip() == "":
            continue
        if len(line) - len(line.lstrip()) == 0:
            break  # next top-level key ends the block
        stripped = line.strip()
        if in_open and stripped.startswith("- "):
            result["open_items"].append(stripped[2:].strip().strip('"').strip("'"))
            continue
        in_open = False
        if stripped.startswith("kind:"):
            result["kind"] = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("target_artifact:"):
            result["target_artifact"] = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("rationale:"):
            result["rationale"] = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("open_items:"):
            in_open = True
    return result


def _front_matter_block(text: str) -> Optional[str]:
    """Return raw front matter without changing the legacy flat parser."""
    if not text.startswith("---"):
        return None
    end_idx = text.find("\n---", 3)
    return None if end_idx == -1 else text[3:end_idx]


def _exact_front_matter_parts(text: str) -> Optional[Tuple[str, str]]:
    """Split exact YAML front-matter delimiter lines for active-gate documents."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        return None
    for index in range(1, len(lines)):
        line = lines[index].rstrip("\r\n")
        if line == "---":
            return "".join(lines[1:index]), "".join(lines[index + 1:])
        if line.lstrip().startswith("---"):
            return None
    return None


def _field_declared(fields: List[Tuple[int, int, str, str]], key: str) -> bool:
    return any(name == key for _, _, name, _ in fields)


def _flat_front_matter_fields(block: str) -> List[Tuple[int, int, str, str]]:
    """Return simple front-matter key/value lines with their line and indent."""
    pattern = re.compile(r"^([ \t]*)(?:\"([^\"]*)\"|'([^']*)'|([A-Za-z0-9_]+))\s*:\s*(.*?)\s*$")
    fields = []
    for index, line in enumerate(block.splitlines()):
        match = pattern.match(line)
        if match:
            name = match.group(2) or match.group(3) or match.group(4)
            fields.append((index, len(match.group(1)), name, match.group(5)))
    return fields


def _unsupported_yaml_key_syntax(block: str) -> bool:
    """Reject YAML features that the deliberately flat metadata reader cannot resolve."""
    return bool(
        re.search(r"^\s*<<\s*:", block, re.MULTILINE)
        or re.search(r"^\s*\?\s+", block, re.MULTILINE)
        or re.search(r'^\s*"[^"\n]*\\[^"\n]*"\s*:', block, re.MULTILINE)
        or re.search(r"^\s*[&*!]\S*\s+[^\n]*:", block, re.MULTILINE)
    )


def _scalar_content(raw: str) -> Tuple[str, bool, Optional[str]]:
    """Read one flat YAML scalar and strip only a real inline comment."""
    value, quote, escaped = raw.strip(), None, False
    if value.startswith("#"):
        value = ""
    else:
        for index, char in enumerate(value):
            if escaped:
                escaped = False
            elif quote == '"' and char == "\\":
                escaped = True
            elif quote and char == quote:
                quote = None
            elif not quote and index == 0 and char in {"'", '"'}:
                quote = char
            elif not quote and char == "#" and index and value[index - 1].isspace():
                value = value[:index].rstrip()
                break
    if quote:
        return "", False, "has an unterminated quoted scalar"
    quoted = value[:1] in {"'", '"'}
    if quoted:
        if len(value) < 2 or value[-1] != value[0]:
            return "", False, "has a malformed quoted scalar"
        value = value[1:-1]
    elif value[:1] in {"|", ">", "[", "{", "&", "*", "!"}:
        return "", False, "uses unsupported non-flat YAML syntax"
    return value, quoted, None


def _unique_top_level_scalar(
    fields: List[Tuple[int, int, str, str]], key: str
) -> Tuple[Optional[str], bool, Optional[str]]:
    """Read one unambiguous flat scalar; quoted duplicate keys count as duplicates."""
    named = [field for field in fields if field[2] == key]
    values = [field for field in named if field[1] == 0]
    if len(values) != 1 or len(values) != len(named):
        return None, False, f"requires exactly one top-level '{key}' field"
    value, quoted, error = _scalar_content(values[0][3])
    return (None, False, f"'{key}' {error}") if error else (value, quoted, None)


def _parse_active_gate_block(
    block: str, parsed: List[Tuple[int, int, str, str]]
) -> Tuple[Optional[Dict[str, str]], List[str]]:
    """Read the two scalar fields in one active_gate block without parsing full YAML."""
    lines = block.splitlines()
    gate_fields = [field for field in parsed if field[2] == "active_gate"]
    top = [field for field in gate_fields if field[1] == 0]
    if len(top) != 1 or len(top) != len(gate_fields):
        return None, ["requires one top-level active_gate block"]
    start, _, _, raw_header = top[0]
    header_value, _, header_error = _scalar_content(raw_header)
    errors = ["active_gate must be a two-field block"] if header_error or header_value else []
    fields: Dict[str, str] = {}
    allowed = {"gate_id", "evidence_ref"}
    by_line = {field[0]: field[1:] for field in parsed}
    for index, line in enumerate(lines[start + 1:], start + 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            break
        field = by_line.get(index)
        if not field or field[0] != 2 or line.startswith("\t"):
            errors.append("active_gate fields must be simple scalars indented two spaces")
            continue
        _, name, raw_value = field
        if name not in allowed:
            errors.append(f"unsupported active_gate field '{name}'")
            continue
        if name in fields:
            errors.append(f"duplicate active_gate field '{name}'")
            continue
        value, quoted, error = _scalar_content(raw_value)
        if error or not value or value.casefold() in {"null", "~"}:
            errors.append(f"active_gate field '{name}' is empty or malformed")
        elif name == "gate_id" and not quoted:
            errors.append("active_gate gate_id must be a quoted string")
        else:
            fields[name] = value
    for name in sorted(allowed - fields.keys()):
        errors.append(f"missing active_gate field '{name}'")
    return (None, errors) if errors else (fields, [])


def _is_named_identity(value: Optional[str]) -> bool:
    """Reject blank, placeholder, boolean and numeric metadata where an actor name is required."""
    if not value:
        return False
    text = value.strip()
    lowered = text.casefold()
    placeholders = {"pending", "tbd", "todo", "unknown", "unassigned", "reviewer", "independent reviewer",
                    "n/a", "na", "none", "null", "true", "false", "yes", "no", "on", "off", "~",
                    ".inf", "-.inf", "+.inf", ".nan", "placeholder", "your name", "tba", "name here", "agent_name"}
    return (
        lowered not in placeholders
        and not re.fullmatch(r"[+-]?(?:(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)", text)
        and "<" not in text and ">" not in text
        and not re.search(
            r"\b(?:pending|tbd|todo|unassigned|placeholder|name here|agent_name|"
            r"reviewer\s*\d+)\b",
            text,
            re.IGNORECASE,
        )
        and any(character.isalpha() for character in text)
    )


def _normalized_identity(value: Optional[str]) -> str:
    return " ".join((value or "").split()).casefold()


def _contains_unsupported_raw_markup(lines: List[str]) -> bool:
    """Reject raw block/visibility markup while ignoring Markdown code spans."""
    pattern = re.compile(
        r"</?(?:a|article|aside|blockquote|body|br|button|caption|center|code|dd|del|details|"
        r"dialog|div|dl|dt|em|fieldset|figcaption|figure|footer|form|h[1-6]|head|header|hr|iframe|li|"
        r"main|menu|nav|noembed|noframes|noscript|ol|option|p|pre|script|section|select|small|"
        r"span|strong|style|summary|svg|table|tbody|td|template|textarea|tfoot|th|thead|tr|ul|"
        r"xmp|plaintext|math)\b(?=[\s/>]|$)|"
        r"<!\[CDATA\[|<\?|<![A-Za-z]|"
        r"<[A-Za-z][A-Za-z0-9-]*[^>]*\shidden(?:\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s/>]+))?(?=[\s/>]|$)|"
        r"<[A-Za-z][A-Za-z0-9-]*[^>]*\baria-hidden\s*=\s*['\"]?true\b|"
        r"<[A-Za-z][A-Za-z0-9-]*[^>]*\bstyle\s*=\s*['\"][^'\"]*display\s*:\s*none",
        re.IGNORECASE,
    )
    return bool(pattern.search(_mask_inline_code_spans("\n".join(lines))))


def _mask_inline_code_spans(text: str) -> str:
    """Mask same-line Markdown code spans without crossing Markdown block boundaries."""
    def mask_line(line: str) -> str:
        masked = list(line)
        index = 0
        while index < len(line):
            if line[index] != chr(96):
                index += 1
                continue
            end = index + 1
            while end < len(line) and line[end] == chr(96):
                end += 1
            delimiter = line[index:end]
            search = end
            closing = None
            while True:
                found = line.find(delimiter, search)
                if found < 0:
                    break
                after = found + len(delimiter)
                if (found == 0 or line[found - 1] != chr(96)) and (
                    after == len(line) or line[after] != chr(96)
                ):
                    closing = after
                    break
                search = found + 1
            if closing is None:
                index = end
                continue
            for position in range(index, closing):
                masked[position] = " "
            index = closing
        return "".join(masked)

    return "".join(mask_line(line) for line in text.splitlines(keepends=True))

def _markdown_lines_outside_fences(
    body: str, *, skip_indented_code: bool = True, include_blank_lines: bool = False
):
    """Yield visible lines outside fences/comments, optionally preserving block boundaries."""
    fence = None
    in_comment = False
    for line in body.splitlines():
        if fence:
            closer = rf"^ {{0,3}}{re.escape(fence[0])}{{{len(fence)},}}[ \t]*$"
            if re.fullmatch(closer, line):
                fence = None
                if include_blank_lines:
                    yield ""
            continue
        while True:
            if in_comment:
                end = line.find("-->")
                if end < 0:
                    line = ""
                    break
                consumed = end + 3
                line = " " * consumed + line[consumed:]
                in_comment = False
            comment_scan_line = _mask_inline_code_spans(line)
            start = comment_scan_line.find("<!--")
            if start < 0:
                break
            end = line.find("-->", start + 4)
            if end < 0:
                line = line[:start] + " " * (len(line) - start)
                in_comment = True
                break
            after = end + 3
            line = line[:start] + " " * (after - start) + line[after:]
        if not line.strip():
            if include_blank_lines:
                yield ""
            continue
        marker = re.match(
            r"^ {0,3}(" + re.escape(chr(96)) + r"{3,}|~{3,})(.*)$", line
        )
        if marker:
            if marker.group(1)[0] != chr(96) or chr(96) not in marker.group(2):
                fence = marker.group(1)
                if include_blank_lines:
                    yield ""
                continue
        if skip_indented_code and (line.startswith("\t") or line.startswith("    ")):
            continue
        yield line

def _ordered_queue_checkboxes(body: str) -> Tuple[List[Dict[str, Any]], int, bool, bool]:
    """Return queue tasks, section count, indented-fence and raw-markup flags."""
    rows: List[Dict[str, Any]] = []
    queue_count = 0
    in_queue = False
    indented_fence = False
    visible_lines = list(_markdown_lines_outside_fences(body, skip_indented_code=False, include_blank_lines=True))
    raw_markup = _contains_unsupported_raw_markup(visible_lines)
    # Indented Markdown task lists are valid queue rows. Preserve them here so an
    # unfinished nested task cannot disappear as an indented-code block.
    for line in visible_lines:
        if re.fullmatch(r" {0,3}## Ordered Execution Queue[ \t]*", line):
            queue_count += 1
            in_queue = True
            continue
        if in_queue and re.match(r"^ {0,3}#{1,2}(?:\s|$)", line):
            in_queue = False
        if not in_queue:
            continue
        if (line.startswith("\t") or line.startswith("    ")) and re.match(
            r"^(?:`{3,}|~{3,})", line.lstrip(" \t")
        ):
            indented_fence = True
        checkbox = re.match(r"^([ \t]*)(?:[-+*]|\d+[.)])\s+\[([ xX])\](?:\s+(.*?))?\s*$", line)
        if not checkbox:
            continue
        indent = checkbox.group(1)
        item = checkbox.group(3) or ""
        item_id = re.match(r"^(\d+(?:\.\d+)+)(?=\s|$|[:)])", item)
        if not item_id:
            item_id = re.match(r"^(\d+(?:\.\d+)+)\.(?=\s|$)", item)
        rows.append({
            "checked": checkbox.group(2).casefold() == "x",
            "id": item_id.group(1) if item_id else None,
            "top_level": indent == "",
        })
    return rows, queue_count, indented_fence, raw_markup


def _check_active_gate_queue(
    body: str, gate_id: str, errors: List[str], rule_id: str, path: str
) -> None:
    if not re.fullmatch(r"\d+(?:\.\d+)+", gate_id):
        errors.append(f"{rule_id}: {path}: active_gate gate_id must be a dotted numeric queue ID")
        return
    rows, queue_count, indented_fence, raw_markup = _ordered_queue_checkboxes(body)
    if queue_count != 1:
        errors.append(f"{rule_id}: {path}: requires one Ordered Execution Queue section")
        return
    if indented_fence:
        errors.append(f"{rule_id}: {path}: active-gate queue cannot contain ambiguous indented code fences")
    if raw_markup:
        errors.append(f"{rule_id}: {path}: active-gate workbook body cannot use raw HTML/XML markup")
    seen, duplicates = set(), set()
    for row in rows:
        if row["id"] is not None:
            if row["id"] in seen:
                duplicates.add(row["id"])
            else:
                seen.add(row["id"])
    if duplicates:
        errors.append(f"{rule_id}: {path}: duplicate ordered-queue IDs {duplicates}")
    matches = [idx for idx, row in enumerate(rows) if row["id"] == gate_id]
    if len(matches) != 1:
        errors.append(f"{rule_id}: {path}: active_gate must identify exactly one queue item '{gate_id}'")
        return
    gate_index = matches[0]
    if not rows[gate_index]["top_level"]:
        errors.append(f"{rule_id}: {path}: active_gate must identify an unambiguous top-level queue task")
    if rows[gate_index]["checked"]:
        errors.append(f"{rule_id}: {path}: active_gate queue item '{gate_id}' is already checked")
    gate_tuple = tuple(int(part) for part in gate_id.split("."))
    previous_tuple: Optional[Tuple[int, ...]] = None
    for row in rows[:gate_index]:
        if row["id"] is None:
            errors.append(f"{rule_id}: {path}: earlier queue item lacks a stable dotted numeric ID")
        else:
            item_tuple = tuple(int(part) for part in row["id"].split("."))
            if item_tuple >= gate_tuple:
                errors.append(f"{rule_id}: {path}: ordered queue IDs are not increasing before '{gate_id}'")
            if previous_tuple is not None and item_tuple <= previous_tuple:
                errors.append(f"{rule_id}: {path}: queue item IDs are not strictly increasing before '{gate_id}'")
            previous_tuple = item_tuple
        if not row["checked"]:
            errors.append(f"{rule_id}: {path}: earlier executable queue item remains open before '{gate_id}'")
    for row in rows[gate_index + 1:]:
        if row["id"] is not None and tuple(int(part) for part in row["id"].split(".")) <= gate_tuple:
            errors.append(f"{rule_id}: {path}: queue item after '{gate_id}' has a non-later ID")


def _check_active_gate_evidence(
    workbook_path: str,
    repo_root: Optional[str],
    evidence_ref: str,
    gate_id: Optional[str],
    workbook_owner: str,
    errors: List[str],
    rule_id: str,
) -> None:
    """Check a report bound to this workbook.

    With a gate_id this is the active_gate blocking report. Without one it is the completion
    review named by review_ref, which needs a passing verdict.
    """
    label, ref_name = ("active_gate", "evidence_ref") if gate_id is not None else ("completion", "review_ref")
    if not repo_root:
        errors.append(f"{rule_id}: {workbook_path}: active_gate requires the configured repo root")
        return
    if (
        evidence_ref.startswith(("/", "\\"))
        or re.match(r"^[A-Za-z]:", evidence_ref)
        or "\\" in evidence_ref
        or ":" in evidence_ref
    ):
        errors.append(f"{rule_id}: {workbook_path}: {ref_name} must be repo-relative with forward slashes")
        return
    parts = evidence_ref.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        errors.append(f"{rule_id}: {workbook_path}: {ref_name} contains an unsafe path segment")
        return
    if not evidence_ref.startswith("90_Sandbox/ai_workbooks/") or not evidence_ref.lower().endswith(".md"):
        errors.append(f"{rule_id}: {workbook_path}: {ref_name} must target a sandbox workbook Markdown report")
        return
    try:
        evidence_candidate = os.path.join(repo_root, *parts)
        evidence_path = _validate_repo_path(evidence_candidate, repo_root, label=f"{label} evidence")
        if not os.path.isfile(evidence_path):
            raise ValueError("is missing or not a regular file")
        report_text = read_text(evidence_path)
    except (OSError, UnicodeError, ValueError) as exc:
        errors.append(f"{rule_id}: {workbook_path}: invalid {label} {ref_name}: {exc}")
        return
    report_parts = _exact_front_matter_parts(report_text)
    if report_parts is None:
        errors.append(f"{rule_id}: {workbook_path}: evidence report lacks front matter")
        return
    report_block, report_body = report_parts
    if _unsupported_yaml_key_syntax(report_block):
        errors.append(f"{rule_id}: {workbook_path}: evidence report uses unsupported YAML key syntax")
        return
    report_fields: Dict[str, Optional[str]] = {}
    parsed_report_fields = _flat_front_matter_fields(report_block)
    keys = ["status", "reviewer", "provenance", "workbook_ref"]
    if gate_id is not None:
        keys.append("reviewed_gate_id")
    for key in keys:
        value, quoted, field_error = _unique_top_level_scalar(parsed_report_fields, key)
        if field_error:
            errors.append(f"{rule_id}: {workbook_path}: evidence report {field_error}")
        elif key == "reviewed_gate_id" and not quoted:
            errors.append(f"{rule_id}: {workbook_path}: reviewed_gate_id must be a quoted string")
        report_fields[key] = value
    if report_fields["status"] != "completed":
        errors.append(f"{rule_id}: {workbook_path}: evidence report must have status completed")
    reviewer = report_fields["reviewer"]
    if (
        not _is_named_identity(reviewer)
        or _normalized_identity(reviewer) == _normalized_identity(workbook_owner)
    ):
        errors.append(f"{rule_id}: {workbook_path}: evidence reviewer must be named and distinct from workbook owner")
    if report_fields["provenance"] != "reviewer_authored":
        errors.append(f"{rule_id}: {workbook_path}: evidence provenance must be reviewer_authored")
    root_real = os.path.realpath(repo_root)
    workbook_real = os.path.realpath(workbook_path)
    try:
        workbook_ref = os.path.relpath(workbook_real, root_real).replace("\\", "/")
    except ValueError:
        workbook_ref = ""
    if not workbook_ref or report_fields["workbook_ref"] != workbook_ref:
        errors.append(f"{rule_id}: {workbook_path}: evidence report must reference this exact workbook")
    visible_report_lines = list(
        _markdown_lines_outside_fences(report_body, include_blank_lines=True)
    )
    if _contains_unsupported_raw_markup(visible_report_lines):
        errors.append(f"{rule_id}: {workbook_path}: evidence report cannot use raw HTML/XML markup")
    verdict_lines = _mask_inline_code_spans("\n".join(visible_report_lines)).splitlines()
    verdicts: List[str] = []
    standalone_verdicts: List[str] = []
    for index, line in enumerate(verdict_lines):
        if not line.strip() or line != line.lstrip(" \t"):
            continue
        normalized = re.sub(r"[*_]", "", line.strip()).strip()
        match = re.match(r"^Verdict\s*:\s*(.*?)\s*$", normalized, flags=re.IGNORECASE)
        if not match:
            continue
        verdicts.append(match.group(1))
        before_is_blank = index == 0 or not verdict_lines[index - 1].strip()
        after_is_blank = index + 1 == len(verdict_lines) or not verdict_lines[index + 1].strip()
        if before_is_blank and after_is_blank:
            standalone_verdicts.append(match.group(1))
    if gate_id is not None:
        kind, allowed = "blocking", ("Needs revision", "Awaiting owner approval")
    else:
        kind, allowed = "passing", ("Pass", "Acceptable with notes")
    if (
        len(verdicts) != 1
        or verdicts[0] not in allowed
        or len(standalone_verdicts) != 1
        or verdicts[0] != standalone_verdicts[0]
    ):
        errors.append(
            f"{rule_id}: {workbook_path}: evidence must contain one canonical {kind} verdict: "
            + " or ".join(allowed)
        )
    if gate_id is not None and report_fields["reviewed_gate_id"] != gate_id:
        errors.append(f"{rule_id}: {workbook_path}: evidence report must bind reviewed_gate_id to '{gate_id}'")


def check_status_vs_checklist(
    files: List[str], errors: List[str], rule_id: str, repo_root: Optional[str] = None
) -> None:
    """VS035: enforce completed checklists and validate declared active gates and handoffs."""
    enforced = {"completed", "active"}
    nonterminal_execution_states = {"ready", "executing", "paused"}
    for path in files:
        text = read_text(path)
        exact_parts = _exact_front_matter_parts(text)
        if exact_parts is not None:
            exact_block, exact_body = exact_parts
            parsed_fields = _flat_front_matter_fields(exact_block)
            fm_block, body = exact_block, exact_body
            active_fields = parsed_fields
        else:
            malformed_candidate = _front_matter_block(text)
            candidate_fields = (
                _flat_front_matter_fields(malformed_candidate)
                if malformed_candidate is not None else []
            )
            if _field_declared(candidate_fields, "active_gate"):
                errors.append(
                    f"{rule_id}: {path}: invalid active_gate: requires exact front-matter delimiter lines"
                )
                continue
            fm, body = split_front_matter(text)
            fm_block = _front_matter_block(text)
            parsed_fields = []
            active_fields = []
        if fm_block is not None and _field_declared(active_fields, "active_gate"):
            branch_errors: List[str] = []
            if _unsupported_yaml_key_syntax(fm_block):
                branch_errors.append("active_gate front matter cannot use YAML merge, explicit or escaped-key syntax")
            gate, gate_errors = _parse_active_gate_block(fm_block, parsed_fields)
            branch_errors.extend(gate_errors)
            status, _, status_error = _unique_top_level_scalar(parsed_fields, "status")
            workbook_id, _, id_error = _unique_top_level_scalar(parsed_fields, "id")
            workbook_owner, _, owner_error = _unique_top_level_scalar(parsed_fields, "owner")
            for message in (status_error, id_error, owner_error):
                if message:
                    branch_errors.append(message)
            if status != "active":
                branch_errors.append("active_gate is permitted only with status active")
            if not re.fullmatch(r"[A-Za-z0-9_]+", workbook_id or ""):
                branch_errors.append("active-gate workbook id is empty")
            if not _is_named_identity(workbook_owner):
                branch_errors.append("active-gate workbook owner is empty")
            if _field_declared(parsed_fields, "checklist_allowance"):
                branch_errors.append("active_gate cannot be combined with checklist_allowance")
            for key in ("execution_status", "completion_state", "receipt_status"):
                if _field_declared(parsed_fields, key):
                    value, quoted, field_error = _unique_top_level_scalar(parsed_fields, key)
                    if field_error:
                        branch_errors.append(field_error)
                    elif key == "execution_status" and (
                        value is None or value.casefold() not in nonterminal_execution_states
                    ):
                        branch_errors.append(f"active_gate cannot accompany unknown or terminal {key} '{value}'")
                    elif key != "execution_status" and (quoted or value not in {"null", "~"}):
                        branch_errors.append(f"active_gate cannot accompany non-null {key} '{value}'")
            if branch_errors:
                for message in branch_errors:
                    errors.append(f"{rule_id}: {path}: invalid active_gate: {message}")
                continue
            assert gate is not None and status == "active" and workbook_id and workbook_owner
            _check_active_gate_queue(body, gate["gate_id"], errors, rule_id, path)
            _check_active_gate_evidence(
                path, repo_root, gate["evidence_ref"], gate["gate_id"], workbook_owner, errors, rule_id,
            )
            continue

        if exact_parts is not None:
            fm, body = split_front_matter(text)
            fm_block = _front_matter_block(text)
        fields = [field for field in _flat_front_matter_fields(fm_block or "") if field[1] == 0]
        claims: Dict[str, Optional[str]] = {}
        claim_errors: List[str] = []
        if _unsupported_yaml_key_syntax(fm_block or ""):
            claim_errors.append("unsupported YAML key syntax in completion metadata")
        for key in ("status", "execution_status", "completion_state"):
            if not _field_declared(fields, key):
                continue
            value, quoted, error = _unique_top_level_scalar(fields, key)
            if error or (quoted and value is not None and "\\" in value) or value == "":
                claim_errors.append(error or f"'{key}' is not a readable scalar")
            else:
                claims[key] = value
        if claim_errors:
            for message in claim_errors:
                errors.append(f"{rule_id}: {path}: invalid completion metadata: {message}")
            continue
        status = claims.get("status")
        completion_claim = (
            status == "completed"
            or claims.get("execution_status") == "completed"
            or claims.get("completion_state") == "ready_for_receipt"
        )
        if status not in enforced and not completion_claim:
            continue
        open_items = _open_checklist_items(body)
        fm_text = fm_block or ""
        if open_items:
            allowance = _parse_checklist_allowance(fm_text)
            exempt: set = set()
            if allowance is not None:
                a_errs: List[str] = []
                wb_id = fm.get("id")
                if allowance["kind"] != "forward_handoff":
                    a_errs.append(f"unsupported kind '{allowance['kind']}'")
                if not allowance["target_artifact"]:
                    a_errs.append("missing target_artifact")
                elif wb_id and allowance["target_artifact"] != wb_id:
                    a_errs.append(f"unknown target_artifact '{allowance['target_artifact']}'")
                if not allowance["rationale"]:
                    a_errs.append("empty rationale")
                oi = allowance["open_items"]
                if len(oi) != len(set(oi)):
                    a_errs.append("duplicate open_items entries")
                for item in oi:
                    if item not in open_items:
                        a_errs.append(f"listed allowance item is not an open checkbox: '{item}'")
                if a_errs:
                    for ae in a_errs:
                        errors.append(f"{rule_id}: {path}: invalid checklist_allowance: {ae}")
                else:
                    exempt = set(oi)
            unexplained = [item for item in open_items if item not in exempt]
            if unexplained and completion_claim:
                sample = "; ".join(unexplained[:3])
                errors.append(
                    f"{rule_id}: {path}: completion claim with {len(unexplained)} "
                    f"unexplained open checklist item(s): {sample}"
                )

_SCRIPT_SUFFIXES = (".py", ".ps1", ".sh", ".bat", ".cmd", ".js", ".mjs", ".ts")


def _iso_date(value: Any) -> Optional[datetime.date]:
    try:
        return datetime.date.fromisoformat(str(value).strip())
    except ValueError:
        return None


_CLAIM_KEYS = ("status", "execution_status", "completion_state")


def _workbook_record(path: str) -> Tuple[Dict[str, Optional[str]], str, set]:
    """Top-level front matter scalars (None when absent or ambiguous), body and declared keys."""
    text = read_text(path).lstrip("\ufeff")
    block = _front_matter_block(text) or ""
    fields = [field for field in _flat_front_matter_fields(block) if field[1] == 0]
    keys = ("id", "owner", "status", "created", "execution_status", "completion_state", "review_ref")
    values = {key: _unique_top_level_scalar(fields, key)[0] for key in keys}
    return values, split_front_matter(text)[1], {field[2] for field in fields}


def _completion_subject(
    path: str, created_after: Optional[str], require_claim: bool
) -> Optional[Tuple[Dict[str, Optional[str]], str, List[str]]]:
    """The workbook's record and unreadable claim keys when a completion rule applies, else None.

    A missing or unreadable created date is in scope, so dropping the field does not skip a rule.
    """
    values, body, declared = _workbook_record(path)
    unreadable = [key for key in _CLAIM_KEYS if key in declared and not values[key]]
    claimed = (
        values["status"] == "completed"
        or values["execution_status"] == "completed"
        or values["completion_state"] == "ready_for_receipt"
    )
    if require_claim and not claimed and not unreadable:
        return None
    created, cutoff = _iso_date(values["created"]), _iso_date(created_after)
    if cutoff and created and created <= cutoff:
        return None
    return values, body, unreadable


def _section_tables(body: str, heading: str) -> List[List[Dict[str, str]]]:
    """Visible Markdown tables under one level-2 heading, as rows keyed by lower-case column."""
    tables: List[List[Dict[str, str]]] = []
    header: Optional[List[str]] = None
    inside = False
    for line in _markdown_lines_outside_fences(body, include_blank_lines=True):
        if re.match(r"^#{1,2}\s", line):
            inside = line.rstrip() == f"## {heading}"
        if not inside or not line.startswith("|"):
            header = None
            continue
        cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        if header is None:
            header = [cell.casefold() for cell in cells]
            tables.append([])
        elif not all(re.fullmatch(r":?-+:?", cell) for cell in cells):
            tables[-1].append({name: cells[i] if i < len(cells) else "" for i, name in enumerate(header)})
    return tables


def _is_stated(value: str) -> bool:
    """False for an empty cell or a placeholder left from the template."""
    text = value.strip().strip("`*_ ").casefold()
    return text not in {"", "-", "--", "tbd", "todo", "pending", "none", "n/a", "na", "unknown"} and not (
        text.startswith("<") and text.endswith(">")
    )


def _bundle_files(folder: str) -> List[str]:
    """Bundle-relative paths of every file under a folder, without caches or reparse points."""
    found: List[str] = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = [
            name for name in dirs
            if name != "__pycache__" and not _is_reparse_point(os.path.join(root, name))
        ]
        found.extend(os.path.relpath(os.path.join(root, name), folder).replace("\\", "/") for name in files)
    return sorted(found)


def _dispositions(body: str) -> Dict[str, str]:
    return {
        row.get("item", "").strip("` "): row.get("disposition", "").strip("` ")
        for table in _section_tables(body, "Draft and Script Dispositions")
        for row in table
    }


def _unaccounted_items(folder: str, items: List[str], recorded: Dict[str, str]) -> List[str]:
    problems: List[str] = []
    for item in items:
        disposition = recorded.get(item, "")
        if not _is_stated(disposition):
            problems.append(f"'{item}' has no disposition")
        elif disposition.casefold().startswith("placed"):
            match = re.fullmatch(r"placed:\s*`?[^\s`]+`?\s+`?sha256:([0-9a-fA-F]{64})`?", disposition)
            if not match:
                problems.append(f"'{item}' needs 'placed: <path> sha256:<hash>'")
            elif match.group(1).lower() != _sha256_file(os.path.join(folder, item)).lower():
                problems.append(f"'{item}' no longer matches its recorded sha256")
    return problems


def check_workbook_completeness(
    files: List[str],
    repo_root: str,
    errors: List[str],
    rule_id: str = "VS042",
    created_after: Optional[str] = None,
    require_claim: bool = True,
) -> None:
    """VS042: a completed workbook names a consumer per output and accounts for drafts and scripts.

    Each row of the "## Outputs and Target Files" tables that have a Path or Consumer column
    needs a Consumer. A workbook owns the files under <bundle>/drafts/<workbook id>/. Other drafts
    and scripts in the bundle are checked once every workbook in the bundle (a wb_*.md with a
    status, or an id and an execution queue) is completed. A workbook directly in ai_workbooks has
    no bundle and owns only its drafts folder. Each item needs a row in
    "## Draft and Script Dispositions":
    "placed: <path> sha256:<draft hash>" or a reason. The target is never re-read.
    Pass require_claim=False to check a workbook before it is marked completed.

    Limits: a workbook archived before the validator runs is never checked, so run it after
    status: completed is set and before the bundle is archived. A draft or script outside an owner
    folder is never checked while any workbook in the bundle, a deferred one included, stays open.
    Only files in the bundle are seen, and sandbox workbooks are git-ignored, so the check runs only
    where validation runs locally.
    """
    for path in files:
        path = os.path.abspath(path)
        folder = os.path.dirname(path)
        if "drafts" in os.path.relpath(path, repo_root).replace("\\", "/").split("/"):
            continue  # a drafted workbook is a draft, not a workbook
        subject = _completion_subject(path, created_after, require_claim)
        if subject is None:
            continue
        values, body, unreadable = subject
        prefix = f"{rule_id}: {path}:"
        if unreadable:
            errors.append(f"{prefix} unreadable or repeated front matter: {', '.join(unreadable)}")
            continue

        # Tables with a Path or Consumer column list outputs; other tables in the section are not checked.
        tables = [
            table for table in _section_tables(body, "Outputs and Target Files")
            if table and {"path", "consumer"} & table[0].keys()
        ]
        if not tables:
            errors.append(
                f"{prefix} needs a table with a Path or Consumer column and rows under '## Outputs and Target Files'"
            )
        for row in (row for table in tables for row in table):
            if not _is_stated(row.get("consumer", "")):
                errors.append(f"{prefix} output '{next(iter(row.values()), '')}' names no consumer")

        own = f"drafts/{values['id'] or Path(path).stem}/"
        recorded = _dispositions(body)
        errors.extend(
            f"{prefix} '{item}' is recorded as placed but the draft is missing"
            for item, disposition in recorded.items()
            if disposition.casefold().startswith("placed") and not os.path.isfile(os.path.join(folder, item))
        )
        if os.path.basename(folder) == "ai_workbooks":
            items = [own + name for name in _bundle_files(os.path.join(folder, own))]
        else:
            bundle = _bundle_files(folder)
            siblings = [
                os.path.join(folder, name) for name in bundle
                if fnmatch.fnmatch(name.rsplit("/", 1)[-1], "wb_*.md") and "drafts" not in name.split("/")[:-1]
            ]
            # A workbook has a status, or an id and an execution queue; rows stay relative to its own folder.
            records = []
            for sibling in siblings:
                other, other_body, declared = _workbook_record(sibling)
                if "status" in declared or ("id" in declared and "## Ordered Execution Queue" in other_body):
                    base = os.path.relpath(os.path.dirname(sibling), folder).replace("\\", "/")
                    base = "" if base == "." else f"{base}/"
                    records.append((base, other["id"] or Path(sibling).stem, other["status"], other_body))
            items = [name for name in bundle if name.startswith(own)]
            if all(status == "completed" for _, _, status, _ in records):
                owned = tuple(f"{base}drafts/{workbook_id}/" for base, workbook_id, _, _ in records)
                items += [
                    name for name in bundle
                    if not name.startswith(owned + (own,))
                    and (name.startswith("drafts/") or name.lower().endswith(_SCRIPT_SUFFIXES))
                ]
                shared: Dict[str, str] = {}
                for base, _, _, other_body in records:
                    shared.update({base + item: value for item, value in _dispositions(other_body).items()})
                recorded = {**shared, **recorded}
        errors.extend(f"{prefix} {problem}" for problem in _unaccounted_items(folder, items, recorded))


def check_workbook_review(
    files: List[str],
    repo_root: str,
    errors: List[str],
    rule_id: str = "VS043",
    created_after: Optional[str] = None,
    require_claim: bool = True,
) -> None:
    """VS043: a completed authority_level 3+ workbook names a passing independent review in review_ref.

    An unreadable authority_level counts as 3. The report must have status completed, a named
    reviewer other than the workbook owner, reviewer_authored provenance, this workbook's
    repo-relative workbook_ref and one standalone "Verdict: Pass" or "Verdict: Acceptable with notes".
    Only the verdict line is checked; the report's Status line is not compared with it.

    Limits: a report can be forged, so a pass means "declared and bound to this workbook", not
    "proven independent". A workbook archived before the validator runs is never checked, so run it
    after status: completed is set and before the bundle is archived. Sandbox workbooks are
    git-ignored, so the check runs only where validation runs locally.
    """
    for path in files:
        path = os.path.abspath(path)
        if "drafts" in os.path.relpath(path, repo_root).replace("\\", "/").split("/"):
            continue
        subject = _completion_subject(path, created_after, require_claim)
        if subject is None:
            continue
        values, _, unreadable = subject
        if unreadable:
            errors.append(f"{rule_id}: {path}: unreadable or repeated front matter: {', '.join(unreadable)}")
            continue
        _, level = _declared_authority_level(read_text(path))
        if level is not None and level < 3:
            continue
        review_ref, owner = values["review_ref"], values["owner"]
        if not review_ref or review_ref.casefold() in {"null", "~"}:
            errors.append(f"{rule_id}: {path}: completed Level 3+ workbook names no review_ref")
        elif not owner:
            errors.append(f"{rule_id}: {path}: needs an owner to tell the reviewer apart from")
        else:
            _check_active_gate_evidence(path, repo_root, review_ref, None, owner, errors, rule_id)


def check_workflow_routing_contract(
    files: List[str],
    errors: List[str],
    warnings: List[str],
    severity: str,
    rule_id: str,
    required_sections: List[str],
    required_content: List[str],
) -> None:
    """VS031: Check that workflow files contain required routing contract section and wording."""
    all_required = required_sections + required_content
    for path in files:
        text = read_text(path)
        for item in all_required:
            if item not in text:
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"{rule_id}: {path} missing required routing contract string: '{item}'",
                )


def check_active_status_has_purpose(
    files: List[str],
    errors: List[str],
    warnings: List[str],
    severity: str,
    rule_id: str,
) -> None:
    """VS032: Flag status:active files that are missing a Purpose heading."""
    purpose_re = re.compile(r"^##\s+(?:\d+\.\s+)?Purpose\b", re.MULTILINE)
    for path in files:
        text = read_text(path)
        fm, body = split_front_matter(text)
        status = fm.get("status")
        if status != "active":
            continue
        if not purpose_re.search(body):
            record_issue(
                errors,
                warnings,
                severity,
                f"{rule_id}: {path} has status:active but is missing a Purpose heading"
            )


def check_workbook_related_refs(
    files: List[str],
    errors: List[str],
    warnings: List[str],
    rule_id: str,
    allow_repo_names: List[str],
    work_repo_names: List[str],
    severity: str,
) -> None:
    """VS033: Flag related_refs entries that use absolute paths or bare sibling-repo names
    without a ../ prefix. Accepted patterns: repo-relative paths and ../anything/..."""
    abs_drive_re = re.compile(r"^[A-Za-z]:[/\\]")  # e.g. C:\ or D:/
    abs_unix_re = re.compile(r"^/")                  # starts with /
    # Known ai_ops top-level directories; repo-relative refs starting with these are valid
    ai_ops_roots = {
        "00_Admin", "01_Resources", "02_Modules",
        "90_Sandbox", "99_Trash", ".ai_ops", ".",
    }
    work_repo_set = set(work_repo_names)

    for path in files:
        text = read_text(path)
        if not text.startswith("---"):
            continue
        end_idx = text.find("\n---", 3)
        if end_idx == -1:
            continue
        fm_block = text[3:end_idx]

        # Extract related_refs list from raw frontmatter text
        refs: List[str] = []
        in_related_refs = False
        for line in fm_block.splitlines():
            if re.match(r"^related_refs\s*:", line):
                in_related_refs = True
                continue
            if in_related_refs:
                list_match = re.match(r"^\s+-\s+(.+)$", line)
                if list_match:
                    entry = list_match.group(1).strip().strip('"').strip("'")
                    refs.append(entry)
                elif line.strip() and not line.startswith(" ") and not line.startswith("\t"):
                    in_related_refs = False

        for ref in refs:
            # Rule (b): absolute paths are forbidden
            if abs_drive_re.match(ref) or abs_unix_re.match(ref):
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"{rule_id}: {path} related_refs entry uses absolute path: '{ref}'"
                )
                continue
            # Entries with ../ prefix are always valid (cross-repo correct form)
            if ref.startswith("../"):
                continue
            # Repo-relative refs anchored in known ai_ops root dirs are valid
            first_component = ref.replace("\\", "/").split("/")[0]
            if first_component in ai_ops_roots or first_component in allow_repo_names:
                continue
            # Flag entries whose first component matches a known work-repo name
            if first_component in work_repo_set:
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"{rule_id}: {path} related_refs entry references sibling repo"
                    f" '{first_component}' without ../ prefix: '{ref}'"
                )


def check_prefix_in_dir(
    dir_path: str,
    prefix: str,
    errors: List[str],
    warnings: List[str],
    severity: str,
    rule_id: str,
) -> None:
    if not os.path.isdir(dir_path):
        record_issue(errors, warnings, severity, f"{rule_id}: directory missing {dir_path}")
        return
    for entry in os.listdir(dir_path):
        if entry.lower() == "README.md".lower():
            continue
        if entry.startswith("."):
            continue
        full = os.path.join(dir_path, entry)
        if os.path.isdir(full):
            continue
        if entry.endswith(".md") and not entry.startswith(prefix):
            record_issue(
                errors,
                warnings,
                severity,
                f"{rule_id}: {entry} does not use prefix '{prefix}'",
            )


def check_workbook_prefix(
    base_dir: str,
    errors: List[str],
    warnings: List[str],
    severity: str,
    rule_id: str,
) -> None:
    for root, dirs, files in os.walk(base_dir):
        if "_closeout_packets" in {part.casefold() for part in Path(root).parts}:
            dirs[:] = []
            continue
        if (
            "wp_" in os.path.basename(root)
            or "wb_" in os.path.basename(root)
            or "templates" in root
            or "backlog" in root
            or "outputs" in root
        ):
            dirs[:] = []
            continue
        for name in files:
            if not name.endswith(".md"):
                continue
            if name.lower() == "README.md".lower():
                continue
            if not name.startswith("wb_"):
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"{rule_id}: {os.path.join(root, name)} missing wb_ prefix",
                )


def check_module_yaml_id(paths: List[str], errors: List[str]) -> None:
    for path in paths:
        text = read_text(path)
        module_dir = os.path.basename(os.path.dirname(os.path.dirname(path)))
        match = re.search(r"^\s*id:\s*([A-Za-z0-9_]+)\s*$", text, flags=re.MULTILINE)
        if not match:
            errors.append(f"VS009: {path} missing id")
        elif match.group(1) != module_dir:
            errors.append(f"VS009: {path} id '{match.group(1)}' does not match folder '{module_dir}'")


def check_module_yaml_status(paths: List[str], errors: List[str]) -> None:
    for path in paths:
        text = read_text(path)
        statuses = re.findall(r"^\s*status:\s*([A-Za-z0-9_]+)\s*$", text, flags=re.MULTILINE)
        for status in statuses:
            if status not in ALLOWED_STATUS:
                errors.append(f"VS010: {path} has invalid status '{status}'")


def check_required_paths(paths: List[str], issues: List[str], rule_id: str) -> None:
    for path in paths:
        if not os.path.exists(path):
            issues.append(f"{rule_id}: missing required path {path}")


def check_future_work_registry(
    path: str,
    errors: List[str],
    warnings: List[str],
    severity: str,
    rule_id: str,
) -> None:
    if not os.path.exists(path):
        record_issue(errors, warnings, severity, f"{rule_id}: future_work_registry.yaml missing")
        return
    text = read_text(path)
    entries = re.split(r"^\s*-\s+id:\s*", text, flags=re.MULTILINE)
    for entry in entries[1:]:
        block = "id: " + entry
        for key in [
            "source_workbook",
            "completion_workbook",
            "scope",
            "priority",
            "created",
        ]:
            if re.search(rf"^\s*{key}\s*:", block, flags=re.MULTILINE) is None:
                record_issue(errors, warnings, severity, f"{rule_id}: entry missing '{key}'")
                break
    log_path = os.path.join(os.path.dirname(path), "..", "logs", "log_workbook_run.md")
    log_path = os.path.normpath(log_path)
    if os.path.exists(log_path):
        log_text = read_text(log_path)
        for entry in entries[1:]:
            match = re.search(
                r"^\s*completion_workbook\s*:\s*(\S+)\s*$",
                entry,
                flags=re.MULTILINE,
            )
            if match is None:
                continue
            completion_workbook = match.group(1).strip("'\"")
            if completion_workbook.lower() in {"null", "~"}:
                continue
            marker = re.compile(
                r"###\s+Future-work completion receipt:\s+[^\n]+\n\n```yaml\n"
                r"future_work_completion:\n(?P<body>.*?)\n```",
                flags=re.MULTILINE | re.DOTALL,
            )
            completed_markers = [match.group("body") for match in marker.finditer(log_text)]
            if any(
                re.search(
                    rf"^\s*registry_id:\s*{re.escape(entry.splitlines()[0].split(':', 1)[-1].strip())}\s*$",
                    body,
                    re.MULTILINE,
                )
                and re.search(r"^\s*status:\s*success\s*$", body, re.MULTILINE)
                and re.search(rf"^\s*completion_workbook:\s*{re.escape(completion_workbook)}\s*$", body, re.MULTILINE)
                for body in completed_markers
            ):
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"{rule_id}: success completion receipt found in run log: "
                    f"{completion_workbook}"
                )


def check_required_contract_content(
    contract_markers: List[str],
    errors: List[str],
    warnings: List[str],
    severity: str,
    rule_id: str,
    repo_root: str,
) -> None:
    issues = errors if severity == "error" else warnings
    if not contract_markers:
        issues.append(f"{rule_id}: no contract markers configured")
        return
    for contract_marker in contract_markers:
        rel_path, separator, marker = str(contract_marker).partition("::")
        rel_path = rel_path.strip()
        marker = marker.strip()
        if not separator or not rel_path or not marker:
            issues.append(
                f"{rule_id}: invalid contract marker (expected path::marker): "
                f"{contract_marker}"
            )
            continue
        path = os.path.join(repo_root, rel_path)
        if not os.path.exists(path):
            issues.append(f"{rule_id}: missing contract path {rel_path}")
            continue
        text = read_text(path)
        if marker not in text:
            issues.append(
                f"{rule_id}: {rel_path} missing required contract content: {marker}"
            )


def check_registry_paths(
    paths: List[str],
    path_keys: List[str],
    errors: List[str],
    warnings: List[str],
    severity: str,
    repo_root: str,
) -> None:
    key_pattern = "|".join(re.escape(key) for key in path_keys)
    path_re = re.compile(rf"^\s*({key_pattern})\s*:\s*(\S+)\s*$", flags=re.MULTILINE)
    for path in paths:
        text = read_text(path)
        for match in path_re.findall(text):
            entry_path = match[1]
            if entry_path.startswith("http"):
                continue
            full_path = os.path.normpath(os.path.join(repo_root, entry_path))
            if not os.path.exists(full_path):
                record_issue(errors, warnings, severity, f"VS018: registry path missing: {entry_path} ({path})")


def check_program_completeness(
    workprogram_glob: str,
    runprogram_globs: List[str],
    required_workprogram_files: List[str],
    required_runprogram_files: List[str],
    errors: List[str],
    warnings: List[str],
    severity: str,
    repo_root: str,
    runbundle_globs: List[str] | None = None,
    required_runbundle_files: List[str] | None = None,
) -> None:
    workprogram_pattern = (
        workprogram_glob if os.path.isabs(workprogram_glob) else os.path.join(repo_root, workprogram_glob)
    )
    workprograms = glob.glob(workprogram_pattern)
    for program in workprograms:
        for pattern in required_workprogram_files:
            matches = glob.glob(os.path.join(program, pattern))
            if not matches:
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"VS019: workprogram missing {pattern} in {program}",
                )

    for run_glob in runprogram_globs:
        run_pattern = run_glob if os.path.isabs(run_glob) else os.path.join(repo_root, run_glob)
        for program in glob.glob(run_pattern):
            for pattern in required_runprogram_files:
                matches = glob.glob(os.path.join(program, pattern))
                if not matches:
                    record_issue(
                        errors,
                        warnings,
                        severity,
                        f"VS019: runprogram missing {pattern} in {program}",
                    )

    for bundle_glob in runbundle_globs or []:
        bundle_pattern = bundle_glob if os.path.isabs(bundle_glob) else os.path.join(repo_root, bundle_glob)
        for bundle in glob.glob(bundle_pattern):
            if not os.path.isdir(bundle):
                continue
            for pattern in required_runbundle_files or []:
                if not glob.glob(os.path.join(bundle, pattern)):
                    record_issue(errors, warnings, severity, f"VS019: runbundle missing {pattern} in {bundle}")


def check_guide_index(
    guide_index: str,
    guide_glob: str,
    errors: List[str],
    warnings: List[str],
    severity: str,
    repo_root: str,
) -> None:
    index_path = guide_index if os.path.isabs(guide_index) else os.path.join(repo_root, guide_index)
    glob_pattern = guide_glob if os.path.isabs(guide_glob) else os.path.join(repo_root, guide_glob)
    if not os.path.exists(index_path):
        record_issue(errors, warnings, severity, f"VS020: guide index missing {guide_index}")
        return
    index_text = read_text(index_path)
    for path in glob.glob(glob_pattern, recursive=True):
        if os.path.basename(path).lower() == "README.md".lower():
            continue
        fm, _ = split_front_matter(read_text(path))
        if fm.get("status") == "deprecated":
            continue
        if os.path.basename(path) not in index_text:
            record_issue(errors, warnings, severity, f"VS020: guide not indexed: {path}")


def check_log_marker(path: str, marker: str, errors: List[str], warnings: List[str], severity: str) -> None:
    if not os.path.exists(path):
        record_issue(errors, warnings, severity, f"VS021: log missing {path}")
        return
    text = read_text(path)
    if marker not in text:
        record_issue(errors, warnings, severity, f"VS021: log missing marker '{marker}' ({path})")


def check_ascii_only(paths: List[str], errors: List[str], warnings: List[str], severity: str) -> None:
    for path in paths:
        text = read_text(path)
        if re.search(r"[^\x00-\x7F]", text):
            record_issue(errors, warnings, severity, f"VS022: non-ASCII content detected: {path}")


def _extract_yaml_list(text: str, key: str) -> List[str]:
    values: List[str] = []
    lines = text.splitlines()
    in_block = False
    block_indent = 0

    for line in lines:
        if not in_block:
            match = re.match(rf"^(\s*){re.escape(key)}\s*:\s*$", line)
            if match:
                in_block = True
                block_indent = len(match.group(1))
            continue

        if not line.strip():
            continue
        line_indent = len(line) - len(line.lstrip(" "))
        if line_indent <= block_indent and not line.lstrip().startswith("- "):
            break

        item_match = re.match(r"^\s*-\s+(.+?)\s*$", line)
        if item_match:
            value = item_match.group(1).strip().strip('"').strip("'")
            values.append(value)

    return values


def _resolve_ref_path(source_file: str, ref: str, repo_root: str) -> str:
    if os.path.isabs(ref):
        return os.path.normpath(ref)
    if ref.startswith("./"):
        return os.path.normpath(os.path.join(os.path.dirname(source_file), ref))
    if ref.startswith("../"):
        # "../<name>/..." is written identically by every file in this repo
        # regardless of the file's own nesting depth, to mean "the sibling
        # repo <name> in this workspace" (e.g. "../<sibling-repo>/AGENTS.md")
        # -- not "one directory above this file". Recognize that shorthand
        # generically (no repo name hardcoded, so this keeps working for any
        # current or future sibling repo in the workspace, not just the
        # repo this validator happens to ship with) by checking whether the
        # named segment is a real sibling of this repo's own root; otherwise
        # fall back to the original file-relative resolution, so a genuine
        # same-repo "../foo.md" reference (relative to the file) is
        # unaffected.
        first_segment = ref[len("../"):].split("/", 1)[0]
        workspace_root = os.path.dirname(os.path.normpath(repo_root))
        sibling_candidate = os.path.join(workspace_root, first_segment)
        # A multi-level chain like "../../../foo" starts with "../" too, but
        # stripping just the first "../" leaves "../../foo" -- whose first
        # segment is literally "..", which always resolves to *some* real
        # directory and would otherwise be misread as a sibling-repo name.
        # Guard against that: only single-hop "../<name>/..." qualifies.
        if (
            first_segment
            and first_segment not in (".", "..")
            and os.path.isdir(sibling_candidate)
        ):
            return os.path.normpath(os.path.join(workspace_root, ref[len("../"):]))
        return os.path.normpath(os.path.join(os.path.dirname(source_file), ref))
    return os.path.normpath(os.path.join(repo_root, ref))


def _is_skippable_ref(ref: str) -> bool:
    if not ref:
        return True
    if any(token in ref for token in ("<", ">")):
        return True
    if ref.startswith(("http://", "https://", "mailto:", "#")):
        return True
    if ref.startswith("`") and ref.endswith("`"):
        return True
    return False


def check_reference_paths_exist(
    paths: List[str],
    errors: List[str],
    warnings: List[str],
    severity: str,
    check_markdown_links: bool,
    check_related_lists: bool,
    repo_root: str,
) -> None:
    markdown_link_re = re.compile(r"\[[^\]]+\]\(([^)]+)\)")

    for path in paths:
        text = read_text(path)
        refs: List[Tuple[str, str]] = []

        if check_related_lists:
            for key in ("related", "related_refs"):
                for ref in _extract_yaml_list(text, key):
                    refs.append((key, ref))

        if check_markdown_links:
            for link in markdown_link_re.findall(text):
                refs.append(("markdown_link", link))

        for ref_type, ref in refs:
            normalized_ref = ref.split("#", 1)[0].strip()
            if _is_skippable_ref(normalized_ref):
                continue
            resolved = _resolve_ref_path(path, normalized_ref, repo_root)
            if not os.path.exists(resolved):
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"VS023: missing {ref_type} reference '{normalized_ref}' in {path}",
                )


def check_required_sections(
    paths: List[str],
    required_sections: List[str],
    errors: List[str],
    warnings: List[str],
    severity: str,
    rule_id: str,
) -> None:
    for path in paths:
        text = read_text(path)
        for section in required_sections:
            if section not in text:
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"{rule_id}: required section '{section}' missing in {path}",
                )


def _declared_int(text: str, key: str) -> Tuple[bool, int | None]:
    """Read a top-level integer key from the leading front matter block.

    Returns (declared, value); value is None when the key is present but holds no number.
    Indented keys (nested under another field) are ignored, and a leading BOM is skipped.
    """
    text = text.lstrip("\ufeff")
    end = text.find("\n---", 3) if text.startswith("---") else -1
    if end == -1:
        return False, None
    match = re.search(rf"^{re.escape(key)}[ \t]*:[ \t]*(.*)$", text[3:end], flags=re.MULTILINE)
    if not match:
        return False, None
    digits = re.search(r"\d+", match.group(1).split("#", 1)[0])
    return True, int(digits.group()) if digits else None


def _declared_authority_level(text: str) -> Tuple[bool, int | None]:
    return _declared_int(text, "authority_level")


_DEFAULT_CONTAINER_GLOBS = (
    "90_Sandbox/ai_workbooks/wb_*",
    "90_Sandbox/ai_workbooks/wp_*",
    "90_Sandbox/ai_workbooks/work_program_*",
)
_DEFAULT_README_GLOBS = ("90_Sandbox/ai_workbooks/**/README.md",)


def _matches_baseline(relative_path: str, patterns: List[str]) -> bool:
    """True when a repo-relative path matches a rule's baseline_exclude globs."""
    return any(fnmatch.fnmatch(relative_path, pattern.replace("\\", "/")) for pattern in patterns)


def _has_workbook(folder: str, workbook_glob: str) -> bool:
    for root, dirs, files in os.walk(folder):
        dirs[:] = [name for name in dirs if not _is_reparse_point(os.path.join(root, name))]
        if any(fnmatch.fnmatch(name, workbook_glob) for name in files):
            return True
    return False


def check_workbook_presence(
    repo_root: str,
    container_globs: List[str],
    min_level: int,
    workbook_glob: str,
    baseline_exclude: List[str],
    errors: List[str],
    warnings: List[str],
    severity: str,
    rule_id: str,
    readme_globs: List[str] | None = None,
) -> None:
    """VS040: every bundle or program folder has a README and, at authority_level >= min_level, a workbook.

    VS024 validates workbooks that exist and cannot notice an absent one; this is the
    enforcement half of the Level 3 rule in AGENTS.md. A folder is a bundle or program when
    it matches container_globs (folders only, relative to the repo root). Its README must
    exist. A README with no readable authority_level counts as level 3 or higher, so dropping
    the field cannot avoid the workbook; a level below min_level needs none. Any other README
    matching readme_globs (a differently named folder, a nested sub-bundle) that declares
    min_level or higher needs a workbook in its own folder tree.
    """
    seen: set[str] = set()
    for pattern in container_globs:
        for folder in sorted(glob.glob(os.path.join(repo_root, pattern))):
            relative = os.path.relpath(folder, repo_root).replace("\\", "/")
            if relative in seen or not os.path.isdir(folder) or _is_reparse_point(folder):
                continue
            seen.add(relative)
            if _matches_baseline(relative, baseline_exclude):
                continue
            readme = os.path.join(folder, "README.md")
            if not os.path.isfile(readme):
                record_issue(errors, warnings, severity, f"{rule_id}: {relative}: no README.md")
                continue
            _, level = _declared_authority_level(read_text(readme))
            if level is not None and level < min_level:
                continue
            if not _has_workbook(folder, workbook_glob):
                declared = "no readable authority_level (counted as 3)" if level is None else f"authority_level {level}"
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"{rule_id}: {relative}: {declared} needs at least one {workbook_glob} in this folder",
                )
    for pattern in _DEFAULT_README_GLOBS if readme_globs is None else readme_globs:
        for readme in sorted(glob.glob(os.path.join(repo_root, pattern), recursive=True)):
            folder = os.path.dirname(readme)
            relative = os.path.relpath(folder, repo_root).replace("\\", "/")
            if relative in seen or _is_reparse_point(folder) or _matches_baseline(relative, baseline_exclude):
                continue
            seen.add(relative)
            _, level = _declared_authority_level(read_text(readme))
            if level is None or level < min_level or _has_workbook(folder, workbook_glob):
                continue
            record_issue(
                errors,
                warnings,
                severity,
                f"{rule_id}: {relative}: authority_level {level} needs at least one {workbook_glob} in this folder",
            )


_DEFAULT_BUNDLE_GLOBS = (
    "90_Sandbox/ai_workbooks/wb_*",
    "90_Sandbox/ai_workbooks/wp_*",
)


def check_bundle_file_budget(
    repo_root: str,
    bundle_globs: List[str],
    default_budget: int,
    baseline_exclude: List[str],
    errors: List[str],
    warnings: List[str],
    severity: str,
    rule_id: str,
) -> None:
    """VS041: a bundle folder holds at most file_budget files.

    The budget is the README front matter key file_budget, else default_budget. It makes file
    growth visible at warning severity; raise the budget in the README with a reason, or fold
    records into the workbook.
    """
    seen: set[str] = set()
    for pattern in bundle_globs:
        for folder in sorted(glob.glob(os.path.join(repo_root, pattern))):
            relative = os.path.relpath(folder, repo_root).replace("\\", "/")
            if relative in seen or not os.path.isdir(folder) or _is_reparse_point(folder):
                continue
            seen.add(relative)
            if _matches_baseline(relative, baseline_exclude):
                continue
            budget = default_budget
            readme = os.path.join(folder, "README.md")
            if os.path.isfile(readme):
                declared, value = _declared_int(read_text(readme), "file_budget")
                if declared and value is not None:
                    budget = value
            count = 0
            for root, dirs, files in os.walk(folder):
                dirs[:] = [
                    name for name in dirs
                    if name != "__pycache__" and not _is_reparse_point(os.path.join(root, name))
                ]
                count += len(files)
            if count > budget:
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"{rule_id}: {relative}: {count} files exceed file_budget {budget}; "
                    "raise file_budget in the README with a reason, or fold records into the workbook",
                )


def check_workbook_topology_contract(
    paths: List[str],
    errors: List[str],
    warnings: List[str],
    severity: str,
    rule_id: str,
) -> None:
    """Validate the workbook frontmatter routing vocabulary used at cold start."""

    try:
        import yaml  # local import: VS024 only needs full YAML parsing here
    except ImportError as exc:
        record_issue(errors, warnings, severity, f"{rule_id}: PyYAML is required for topology validation: {exc}")
        return

    frontmatter_re = re.compile(r"\A---\s*\n(.*?)\n---(?:\s*\n|\Z)", flags=re.DOTALL)
    for path in paths:
        text = read_text(path)
        match = frontmatter_re.match(text)
        if not match:
            record_issue(errors, warnings, severity, f"{rule_id}: {path}: frontmatter is missing or not closed")
            continue
        try:
            frontmatter = yaml.safe_load(match.group(1)) or {}
        except yaml.YAMLError as exc:
            record_issue(errors, warnings, severity, f"{rule_id}: {path}: frontmatter YAML is invalid: {exc}")
            continue
        if not isinstance(frontmatter, dict):
            record_issue(errors, warnings, severity, f"{rule_id}: {path}: frontmatter must be a mapping")
            continue

        model_profile = frontmatter.get("model_profile")
        if not isinstance(model_profile, str) or not model_profile.strip():
            record_issue(errors, warnings, severity, f"{rule_id}: {path}: model_profile must be a non-empty string")
        else:
            profile_parts = [part.strip() for part in model_profile.split("|")]
            profile_valid = all(
                part in _WORKBOOK_MODEL_PROFILE_LEVELS
                or (
                    ":" in part
                    and part.rsplit(":", 1)[1].strip() in _WORKBOOK_MODEL_PROFILE_LEVELS
                    and bool(part.rsplit(":", 1)[0].strip())
                )
                for part in profile_parts
            )
            if not profile_parts or not profile_valid:
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"{rule_id}: {path}: model_profile must be a tier or model:tier expression",
                )

        ai_role = frontmatter.get("ai_role")
        if not isinstance(ai_role, str) or not ai_role.strip():
            record_issue(errors, warnings, severity, f"{rule_id}: {path}: ai_role must be a non-empty string")

        topology = frontmatter.get("execution_topology")
        if not isinstance(topology, str) or topology not in _WORKBOOK_TOPOLOGIES:
            record_issue(
                errors,
                warnings,
                severity,
                f"{rule_id}: {path}: execution_topology must be one of {sorted(_WORKBOOK_TOPOLOGIES)}",
            )

        lanes = frontmatter.get("activated_lanes")
        if not isinstance(lanes, list) or not lanes:
            record_issue(errors, warnings, severity, f"{rule_id}: {path}: activated_lanes must be a non-empty list")
        else:
            invalid_lanes = sorted(
                {
                    repr(lane)
                    for lane in lanes
                    if not isinstance(lane, str) or lane not in _WORKBOOK_LANES
                }
            )
            duplicate_lanes = sorted(
                {lane for lane in lanes if isinstance(lane, str) and lanes.count(lane) > 1}
            )
            if invalid_lanes:
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"{rule_id}: {path}: activated_lanes contains non-canonical lanes {invalid_lanes}",
                )
            if duplicate_lanes:
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"{rule_id}: {path}: activated_lanes contains duplicates {duplicate_lanes}",
                )

        delegation_policy = frontmatter.get("delegation_policy")
        if not isinstance(delegation_policy, str) or delegation_policy not in _WORKBOOK_DELEGATION_POLICIES:
            record_issue(
                errors,
                warnings,
                severity,
                f"{rule_id}: {path}: delegation_policy must be one of {sorted(_WORKBOOK_DELEGATION_POLICIES)}",
            )

        convergence_profile = frontmatter.get("convergence_profile")
        if not isinstance(convergence_profile, str) or convergence_profile not in _WORKBOOK_CONVERGENCE_PROFILES:
            record_issue(
                errors,
                warnings,
                severity,
                f"{rule_id}: {path}: convergence_profile must be one of {sorted(_WORKBOOK_CONVERGENCE_PROFILES)}",
            )

        role_assignments = frontmatter.get("role_assignments")
        if role_assignments is not None:
            if not isinstance(role_assignments, dict):
                record_issue(errors, warnings, severity, f"{rule_id}: {path}: role_assignments must be a mapping")
            else:
                invalid_levels = sorted(
                    {
                        repr(value)
                        for value in role_assignments.values()
                        if not isinstance(value, str) or value not in _WORKBOOK_MODEL_LEVELS
                    }
                )
                if invalid_levels:
                    record_issue(
                        errors,
                        warnings,
                        severity,
                        f"{rule_id}: {path}: role_assignments contains invalid model levels {invalid_levels}",
                    )


def check_workbook_command_path_base_consistency(
    paths: List[str],
    errors: List[str],
    warnings: List[str],
    severity: str,
) -> None:
    # Guard against mixing repo-prefixed and repo-root-relative paths in one command block.
    command_langs = {"", "powershell", "pwsh", "shell", "bash", "sh", "cmd"}
    repo_prefixed_re = re.compile(
        r"(^|[\s\"'])([A-Za-z0-9][A-Za-z0-9_.-]*)/(?:00_Admin|01_Resources|02_Modules|03_Modules|90_Sandbox|99_Trash|\.ai_ops|\.agent)/"
    )
    root_relative_re = re.compile(
        r"(^|[\s\"'])((?:00_Admin|01_Resources|02_Modules|03_Modules|90_Sandbox|99_Trash|\.ai_ops|\.agent)/)"
    )
    block_re = re.compile(r"```([^\n`]*)\n(.*?)\n```", flags=re.DOTALL)

    for path in paths:
        text = read_text(path)
        for block_idx, match in enumerate(block_re.finditer(text), start=1):
            info = match.group(1).strip().lower()
            if info not in command_langs:
                continue

            block = match.group(2)
            has_prefixed = False
            has_relative = False

            for raw_line in block.splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if repo_prefixed_re.search(line):
                    has_prefixed = True
                if root_relative_re.search(line):
                    has_relative = True

            if has_prefixed and has_relative:
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"VS026: mixed command path bases in fenced block {block_idx} ({path})",
                )


def _list_new_git_paths(repo_root: str) -> List[str]:
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return []

    if result.returncode != 0:
        return []

    new_paths: List[str] = []
    for raw_line in result.stdout.splitlines():
        line = raw_line.rstrip()
        if len(line) < 4:
            continue
        status = line[:2]
        rel_path = line[3:]
        if "->" in rel_path:
            rel_path = rel_path.split("->", 1)[1].strip()

        is_untracked = status == "??"
        is_added = status.startswith("A") or status.endswith("A")
        if not (is_untracked or is_added):
            continue

        full_path = os.path.normpath(os.path.join(repo_root, rel_path))
        new_paths.append(full_path)

    return sorted(set(new_paths))


def check_unreferenced_new_artifacts(
    paths: List[str],
    reference_globs: List[str],
    exclude_globs: List[str],
    new_only: bool,
    errors: List[str],
    warnings: List[str],
    severity: str,
    repo_root: str,
) -> None:
    if not paths:
        return

    candidates = sorted(set(paths))
    if new_only:
        new_paths = set(_list_new_git_paths(repo_root))
        candidates = [path for path in candidates if path in new_paths]
        if not candidates:
            return

    excluded: set[str] = set()
    for pattern in exclude_globs:
        excluded.update(expand_patterns(repo_root, [pattern]))

    filtered_candidates = [path for path in candidates if path not in excluded and os.path.isfile(path)]
    if not filtered_candidates:
        return

    reference_paths = expand_patterns(repo_root, reference_globs)
    reference_paths = [path for path in reference_paths if os.path.isfile(path)]
    if not reference_paths:
        return

    reference_texts: Dict[str, str] = {}
    for ref_path in reference_paths:
        try:
            reference_texts[ref_path] = read_text(ref_path)
        except OSError:
            continue

    for candidate in filtered_candidates:
        rel_candidate = os.path.relpath(candidate, repo_root).replace("\\", "/")
        name_candidate = os.path.basename(candidate)
        found = False

        for ref_path, text in reference_texts.items():
            if ref_path == candidate:
                continue
            if rel_candidate in text or name_candidate in text:
                found = True
                break

        if not found:
            record_issue(
                errors,
                warnings,
                severity,
                f"VS025: new artifact is not referenced by docs/indexes: {rel_candidate}",
            )


def check_related_paths(
    files: List[str],
    errors: List[str],
    warnings: List[str],
    severity: str,
    rule_id: str,
) -> None:
    for path in files:
        text = read_text(path)
        if "related:" not in text:
            continue
        fm, _ = split_front_matter(text)
        if not fm:
            continue
        related_lines = []
        in_related = False
        for line in text.splitlines():
            if re.match(r"^\s*related\s*:", line):
                in_related = True
                continue
            if in_related:
                if re.match(r"^\s*-\s+", line):
                    related_lines.append(line.strip()[2:].strip())
                elif line.strip() and not line.startswith(" "):
                    break
        for rel in related_lines:
            if (
                "/" in rel
                or rel.startswith("./")
                or rel.startswith("../")
                or rel.startswith("00_Admin")
                or rel.startswith("01_Resources")
            ):
                continue
            record_issue(
                errors,
                warnings,
                severity,
                f"{rule_id}: {path} related path not repo-relative: {rel}",
            )


_CONTAINMENT_EXEMPT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def check_run_family_graph_contract(
    params: Dict[str, Any],
    repo_root: str,
    errors: List[str],
    warnings: Optional[List[str]] = None,
) -> None:
    """VS036: run only fixed helper identities from this validator's ai_ops tree.

    ``params`` remains in the signature for compatibility with older configs, but
    config supplied by the target checkout must never choose executable code.
    Two data-only params switch on the containment check (a runprogram consumes
    a runbundle, a runbundle a runbook): ``containment_severity`` (``warning`` or
    ``error``) and ``containment_exempt`` (a dated baseline of artifact ids).
    """
    helper_names = (
        "validate_run_family_graph.py",
        "generate_run_family_views.py",
    )
    trusted_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    trusted_scripts = os.path.abspath(os.path.join(os.path.dirname(__file__)))
    helper_paths: List[str] = []
    try:
        for helper_name in helper_names:
            helper_paths.append(
                _validate_repo_path(
                    os.path.join(trusted_scripts, helper_name),
                    trusted_root,
                    label=f"trusted VS036 helper {helper_name}",
                )
            )
    except (OSError, ValueError) as exc:
        errors.append(f"VS036: trusted helper could not be validated: {exc}")
        return

    validator_script, generator_script = helper_paths
    try:
        registry = _validate_repo_path(
            os.path.join(
                repo_root,
                params.get("registry", "00_Admin/runbooks/run_family_registry.yaml"),
            ),
            repo_root,
            label="VS036 registry",
            must_exist=False,
        )
        runbooks_readme = _validate_repo_path(
            os.path.join(
                repo_root,
                params.get("runbooks_readme", "00_Admin/runbooks/README.md"),
            ),
            repo_root,
            label="VS036 runbooks README",
            must_exist=False,
        )
    except (OSError, TypeError, ValueError) as exc:
        errors.append(f"VS036: configured input path could not be validated: {exc}")
        return
    enable_rules = params.get("enable_rules") or []
    if not isinstance(enable_rules, list) or any(
        item not in tuple(f"R{number}" for number in range(1, 8)) for item in enable_rules
    ):
        errors.append("VS036: enable_rules must be a list drawn from R1 through R7")
        return
    order_rule_args = [f"--enable-rules={','.join(enable_rules)}"] if enable_rules else []
    registry_owner = params.get("registry_owner", "shared")
    if registry_owner not in ("shared", "local"):
        errors.append("VS036: registry_owner must be shared or local")
        return
    order_rule_args.append(f"--registry-owner={registry_owner}")
    containment_args: List[str] = []
    containment_severity = params.get("containment_severity")
    if containment_severity is None and params.get("containment_exempt"):
        containment_severity = "warning"  # an exemption list alone switches the check on at its default severity
    if containment_severity is not None:
        exempt = params.get("containment_exempt") or []
        if containment_severity not in ("warning", "error") or not isinstance(exempt, list) or any(
            not isinstance(item, str) or not _CONTAINMENT_EXEMPT_ID.fullmatch(item) for item in exempt
        ):
            errors.append(
                "VS036: containment_severity must be warning or error "
                "and containment_exempt a list of artifact ids"
            )
            return
        containment_args = [
            "--check-containment",
            f"--containment-severity={containment_severity}",
            *[f"--containment-exempt={item}" for item in exempt],
        ]
    commands = (
        [
            sys.executable,
            validator_script,
            "--discover",
            "--repo-root",
            repo_root,
            "--check-files",
            "--registry",
            registry,
            "--runbooks-readme",
            runbooks_readme,
            *containment_args,
            *order_rule_args,
        ],
        [
            sys.executable,
            generator_script,
            "--repo-root",
            repo_root,
            "--check",
            *(["--skip-registry"] if registry_owner == "local" else []),
        ],
    )
    labels = ("contract", "derived-view drift")
    for label, command in zip(labels, commands, strict=True):
        try:
            result = subprocess.run(
                command,
                cwd=repo_root,
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            errors.append(f"VS036: {label} check could not run: {exc}")
            continue
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "no output").strip()
            errors.append(f"VS036: {label} check failed: {detail}")
        elif containment_args and warnings is not None and label == "contract":
            try:
                reported = json.loads(result.stdout).get("warnings") or []
            except (ValueError, AttributeError):
                reported = []
            warnings.extend(f"VS036: containment: {item}" for item in reported)


def check_classification_invocation_consistency(
    params: Dict[str, Any], repo_root: str, errors: List[str], rule_id: str
) -> None:
    """VS037: cross-check guide_skills_commands_classification.md's
    Command/Skill/Both classification against each workflow's actual
    claude.disable-model-invocation value. Parses the guide's own table as
    the single source of truth rather than duplicating the mapping in code
    -- Command requires true; Skill/Both require false."""
    guide_path = os.path.join(
        repo_root,
        params.get(
            "guide_path",
            "00_Admin/guides/ai_operations/guide_skills_commands_classification.md",
        ),
    )
    workflows_glob = params.get("workflows_glob", ".ai_ops/workflows/*.md")

    try:
        guide_text = read_text(guide_path)
    except OSError as exc:
        errors.append(f"{rule_id}: could not read {guide_path}: {exc}")
        return

    row_pattern = re.compile(r"^\|\s*`/(\w+)`\s*\|\s*(Command|Skill|Both)\b", re.MULTILINE)
    classifications: Dict[str, str] = {}
    for match in row_pattern.finditer(guide_text):
        name, classification = match.group(1), match.group(2)
        classifications.setdefault(name, classification)

    if not classifications:
        errors.append(
            f"{rule_id}: no `/name | Classification` rows found in {guide_path}; "
            "table format may have changed"
        )
        return

    try:
        import yaml  # local import: only this rule needs full YAML parsing
    except ImportError as exc:
        errors.append(f"{rule_id}: PyYAML is required for this check: {exc}")
        return

    for path in sorted(glob.glob(os.path.join(repo_root, workflows_glob))):
        name = os.path.splitext(os.path.basename(path))[0]
        classification = classifications.get(name)
        if classification is None:
            continue
        try:
            text = read_text(path)
        except OSError as exc:
            errors.append(f"{rule_id}: could not read {path}: {exc}")
            continue
        fm_match = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", text, flags=re.DOTALL)
        if not fm_match:
            continue
        try:
            fm = yaml.safe_load(fm_match.group(1)) or {}
        except yaml.YAMLError as exc:
            errors.append(f"{rule_id}: {path}: could not parse frontmatter YAML: {exc}")
            continue
        claude_meta = fm.get("claude") if isinstance(fm, dict) else None
        if not isinstance(claude_meta, dict):
            continue
        actual = claude_meta.get("disable-model-invocation")
        expected = classification == "Command"
        if actual is not None and actual != expected:
            errors.append(
                f"{rule_id}: {path}: guide classifies `/{name}` as '{classification}' "
                f"(requires disable-model-invocation: {expected}) but frontmatter has "
                f"disable-model-invocation: {actual}"
            )


def _engine_head(engine_root: str) -> str:
    """Return the short git HEAD of the ai_ops checkout running this engine (read from .git, no subprocess)."""
    git_dir = Path(engine_root, ".git")
    try:
        head = Path(git_dir, "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref: "):
            return head[:7]
        ref = head[5:]
        ref_file = Path(git_dir, *ref.split("/"))
        if ref_file.is_file():
            return ref_file.read_text(encoding="utf-8").strip()[:7]
        for line in Path(git_dir, "packed-refs").read_text(encoding="utf-8").splitlines():
            if line.endswith(" " + ref):
                return line.split(" ", 1)[0][:7]
    except OSError:
        pass
    return "unknown"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--config",
        default=None,
        help=(
            "Validator config path. Relative paths resolve against --repo-root. "
            "If omitted, uses 00_Admin/configs/validator/validator_config.yaml "
            "relative to this script."
        ),
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help=(
            "Repo root used to resolve configured paths; a relative path resolves "
            "against the current directory. Defaults to the ai_ops repo root "
            "inferred from this script location (with git-root fallback)."
        ),
    )
    parser.add_argument(
        "--structure-root",
        default=None,
        help="Root path used for repo structure map validation (VS016). Defaults to git root.",
    )
    args = parser.parse_args()

    cwd = os.getcwd()
    script_dir = os.path.dirname(os.path.abspath(__file__))
    default_repo_root = os.path.normpath(os.path.join(script_dir, "..", ".."))
    default_config_probe = os.path.join(
        default_repo_root,
        "00_Admin",
        "configs",
        "validator",
        "validator_config.yaml",
    )
    if not os.path.exists(default_config_probe):
        default_repo_root = detect_git_root(script_dir)
    repo_root = resolve_repo_root(args.repo_root, default_repo_root)
    print(f"ai_ops engine {_engine_head(default_repo_root)}; checking {os.path.basename(repo_root)}", file=sys.stderr)
    if args.config:
        if os.path.isabs(args.config):
            config_path = args.config
        else:
            config_from_cwd = os.path.normpath(os.path.join(cwd, args.config))
            config_from_repo = os.path.normpath(os.path.join(repo_root, args.config))
            config_path = config_from_cwd if os.path.exists(config_from_cwd) else config_from_repo
    else:
        config_path = os.path.normpath(
            os.path.join(script_dir, "..", "configs", "validator", "validator_config.yaml")
        )
    try:
        config_path = _validate_repo_path(config_path, repo_root, label="validator config")
        repo_root = _validate_repo_path(repo_root, repo_root, label="repo root")
    except ValueError:
        print("Config trust failure")
        return 1
    if not os.path.exists(config_path):
        print("Config not found")
        return 1

    try:
        config = parse_config(config_path)
    except (OSError, ValueError):
        print("Config parse failure")
        return 1
    config_errors = validate_config_envelope(config, config_path, repo_root)
    if config_errors:
        print(f"Validator configuration errors: {len(config_errors)}")
        for issue in config_errors:
            print(f"  {_safe_issue_summary(issue, 'validation failure')}")
        return 1
    rules = config.get("rules", [])
    if not rules:
        print("Validator config parse failure: no rules parsed")
        return 1

    errors: List[str] = []
    warnings: List[str] = []
    structure_root = (
        os.path.normpath(args.structure_root)
        if args.structure_root
        else detect_git_root(repo_root)
    )
    try:
        structure_root = _validate_repo_path(structure_root, repo_root, label="structure root")
    except ValueError:
        print("Structure-root trust failure")
        return 1

    for rule in rules:
        if not rule.get("enabled", True):
            continue
        rule_id = rule.get("id")
        try:
            paths = filter_machine_local_artifacts(
                expand_patterns(repo_root, rule.get("paths", [])), repo_root
            )
        except ValueError as exc:
            errors.append(f"{rule_id}: {exc}")
            continue
        baseline_exclude = list((rule.get("params") or {}).get("baseline_exclude") or [])
        if baseline_exclude:
            paths = [
                path
                for path in paths
                if not _matches_baseline(os.path.relpath(path, repo_root).replace("\\", "/"), baseline_exclude)
            ]

        if rule_id == "VS001":
            check_front_matter(paths, errors)
        elif rule_id == "VS002":
            check_single_h1(paths, errors)
        elif rule_id == "VS003":
            check_status_values(paths, errors)
        elif rule_id == "VS004":
            check_required_fields(paths, rule.get("params", {}).get("required_fields", []), errors, rule_id)
        elif rule_id == "VS005":
            check_required_fields(paths, rule.get("params", {}).get("required_fields", []), errors, rule_id)
        elif rule_id == "VS006":
            check_required_fields(paths, rule.get("params", {}).get("required_fields", []), errors, rule_id)
        elif rule_id == "VS007":
            params = rule.get("params", {})
            severity = params.get("severity", "warning")
            check_prefix_in_dir(
                os.path.join(repo_root, "00_Admin/runbooks"),
                "rb_",
                errors,
                warnings,
                severity,
                rule_id,
            )
        elif rule_id == "VS008":
            params = rule.get("params", {})
            severity = params.get("severity", "warning")
            check_workbook_prefix(
                os.path.join(repo_root, "90_Sandbox/ai_workbooks"),
                errors,
                warnings,
                severity,
                rule_id,
            )
        elif rule_id == "VS009":
            check_module_yaml_id(paths, errors)
        elif rule_id == "VS010":
            check_module_yaml_status(paths, errors)
        elif rule_id == "VS011":
            check_required_paths(paths, errors, rule_id)
        elif rule_id == "VS012":
            params = rule.get("params", {})
            severity = params.get("severity", "warning")
            check_future_work_registry(
                paths[0] if paths else "", errors, warnings, severity, rule_id
            )
        elif rule_id == "VS013":
            params = rule.get("params", {})
            severity = params.get("severity", "warning")
            repo_map_paths = resolve_repo_structure_paths(repo_root, rule.get("paths", []))
            existing = [path for path in repo_map_paths if os.path.exists(path)]
            if not existing:
                record_issue(
                    errors,
                    warnings,
                    severity,
                    f"VS013: missing required path (checked any-of): {', '.join(repo_map_paths)}"
                )
        elif rule_id == "VS014":
            params = rule.get("params", {})
            severity = params.get("severity", "warning")
            check_related_paths(paths, errors, warnings, severity, rule_id)
        elif rule_id == "VS015":
            params = rule.get("params", {})
            check_markdownlint(paths, errors, params, repo_root)
        elif rule_id == "VS016":
            repo_map_paths = resolve_repo_structure_paths(repo_root, rule.get("paths", []))
            existing = [path for path in repo_map_paths if os.path.exists(path)]
            if not existing:
                errors.append(
                    f"VS016: map file missing (checked any-of): {', '.join(repo_map_paths)}"
                )
            else:
                check_repo_structure_consistency(structure_root, existing, errors)
        elif rule_id == "VS017":
            params = rule.get("params", {})
            severity = params.get("severity", "warning")
            patterns = params.get("forbidden_terms", [])
            if patterns:
                check_ambiguous_terms(paths, patterns, errors, warnings, severity, rule_id)
        elif rule_id == "VS018":
            severity = rule.get("params", {}).get("severity", "error")
            path_keys = rule.get("params", {}).get("path_keys", [])
            if path_keys:
                check_registry_paths(paths, path_keys, errors, warnings, severity, repo_root)
        elif rule_id == "VS019":
            severity = rule.get("params", {}).get("severity", "error")
            workprogram_glob = rule.get("params", {}).get("workprogram_glob", "")
            runprogram_globs = rule.get("params", {}).get("runprogram_globs", [])
            required_workprogram_files = rule.get("params", {}).get("required_workprogram_files", [])
            required_runprogram_files = rule.get("params", {}).get("required_runprogram_files", [])
            runbundle_globs = rule.get("params", {}).get("runbundle_globs", [])
            required_runbundle_files = rule.get("params", {}).get("required_runbundle_files", [])
            if workprogram_glob:
                check_program_completeness(
                    workprogram_glob,
                    runprogram_globs,
                    required_workprogram_files,
                    required_runprogram_files,
                    errors,
                    warnings,
                    severity,
                    repo_root,
                    runbundle_globs=runbundle_globs,
                    required_runbundle_files=required_runbundle_files,
                )
        elif rule_id == "VS020":
            severity = rule.get("params", {}).get("severity", "error")
            guide_index = rule.get("params", {}).get("guide_index", "")
            guide_glob = rule.get("params", {}).get("guide_glob", "")
            if guide_index and guide_glob:
                check_guide_index(guide_index, guide_glob, errors, warnings, severity, repo_root)
        elif rule_id == "VS021":
            severity = rule.get("params", {}).get("severity", "error")
            marker = rule.get("params", {}).get("required_marker", "")
            if marker and paths:
                check_log_marker(paths[0], marker, errors, warnings, severity)
        elif rule_id == "VS022":
            severity = rule.get("params", {}).get("severity", "error")
            check_ascii_only(paths, errors, warnings, severity)
        elif rule_id == "VS023":
            params = rule.get("params", {})
            severity = params.get("severity", "error")
            check_markdown_links = str(params.get("check_markdown_links", "true")).lower() == "true"
            check_related_lists = str(params.get("check_related_lists", "true")).lower() == "true"
            check_reference_paths_exist(
                paths,
                errors,
                warnings,
                severity,
                check_markdown_links,
                check_related_lists,
                repo_root,
            )
        elif rule_id == "VS024":
            params = rule.get("params", {})
            severity = params.get("severity", "error")
            required_sections = params.get("required_sections", [])
            if required_sections:
                check_required_sections(paths, required_sections, errors, warnings, severity, rule_id)
            if str(params.get("check_topology", "false")).lower() == "true":
                check_workbook_topology_contract(paths, errors, warnings, severity, rule_id)
        elif rule_id == "VS027":
            params = rule.get("params", {})
            severity = params.get("severity", "error")
            required_sections = params.get("required_sections", [])
            if required_sections:
                check_required_sections(paths, required_sections, errors, warnings, severity, rule_id)
        elif rule_id == "VS025":
            params = rule.get("params", {})
            severity = params.get("severity", "warning")
            reference_paths = params.get("reference_paths", [])
            exclude_globs = params.get("exclude_globs", [])
            new_only = str(params.get("new_only", "true")).lower() == "true"
            if reference_paths:
                check_unreferenced_new_artifacts(
                    paths,
                    reference_paths,
                    exclude_globs,
                    new_only,
                    errors,
                    warnings,
                    severity,
                    repo_root,
                )
        elif rule_id == "VS026":
            params = rule.get("params", {})
            severity = params.get("severity", "warning")
            check_workbook_command_path_base_consistency(paths, errors, warnings, severity)
        elif rule_id == "VS029":
            params = rule.get("params", {})
            severity = params.get("severity", "warning")
            new_only = str(params.get("new_only", "true")).lower() == "true"
            required_fields = params.get("required_fields", [])
            if required_fields:
                check_required_fields_warn(
                    paths,
                    required_fields,
                    errors,
                    warnings,
                    rule_id,
                    severity,
                    new_only,
                    repo_root,
                )
        elif rule_id == "VS030":
            params = rule.get("params", {})
            allowed = set(params.get("allowed_status", list(ALLOWED_STATUS)))
            check_status_field_values(paths, allowed, errors, rule_id)
        elif rule_id == "VS031":
            params = rule.get("params", {})
            severity = params.get("severity", "error")
            req_sections = params.get("required_sections", [])
            req_content = params.get("required_content", [])
            check_workflow_routing_contract(
                paths, errors, warnings, severity, rule_id, req_sections, req_content
            )
        elif rule_id == "VS034":
            params = rule.get("params", {})
            severity = params.get("severity", "error")
            contract_markers = params.get("contract_markers", [])
            check_required_contract_content(
                contract_markers, errors, warnings, severity, rule_id, repo_root
            )
        elif rule_id == "VS028":
            params = rule.get("params", {})
            severity = params.get("severity", "error")
            patterns = list(params.get("forbidden_patterns", []))
            allow_repo_names = set(params.get("allow_repo_names", ["ai_ops"]))
            # Compute workspace root dynamically so absolute-path patterns work
            # for any user's machine, not just the repo author's workspace.
            _ws_norm = os.path.normpath(os.path.dirname(os.path.normpath(repo_root)))
            _ws_fwd = _ws_norm.replace("\\", "/")
            _ws_fwd_esc = re.escape(_ws_fwd)
            _ws_bwd_esc = re.escape(_ws_norm)  # normpath uses os.sep; re.escape handles backslashes
            for repo_name in read_local_work_repo_names(repo_root):
                if repo_name in allow_repo_names:
                    continue
                escaped = re.escape(repo_name)
                patterns.extend(
                    [
                        rf"\b{escaped}\b",
                        rf"\.\./{escaped}\b",
                        rf"\.\.\\{escaped}\b",
                        rf"{_ws_fwd_esc}/{escaped}\b",
                        rf"{_ws_bwd_esc}{re.escape(os.sep)}{escaped}\b",
                    ]
                )
            patterns = list(dict.fromkeys(patterns))
            if patterns:
                check_forbidden_patterns(paths, patterns, errors, warnings, severity, rule_id)
        elif rule_id == "VS032":
            params = rule.get("params", {})
            severity = params.get("severity", "warning")
            check_active_status_has_purpose(paths, errors, warnings, severity, rule_id)
        elif rule_id == "VS033":
            params = rule.get("params", {})
            severity = params.get("severity", "warning")
            _allow = list(params.get("allow_repo_names", ["ai_ops"]))
            _work_repos = read_local_work_repo_names(repo_root)
            check_workbook_related_refs(
                paths, errors, warnings, rule_id, _allow, _work_repos, severity
            )
        elif rule_id == "VS035":
            check_status_vs_checklist(paths, errors, rule_id, repo_root)
        elif rule_id in ("VS042", "VS043"):
            check = check_workbook_completeness if rule_id == "VS042" else check_workbook_review
            check(paths, repo_root, errors, rule_id, (rule.get("params") or {}).get("created_after"))
        elif rule_id == "VS036":
            check_run_family_graph_contract(rule.get("params", {}), repo_root, errors, warnings)
        elif rule_id == "VS037":
            check_classification_invocation_consistency(
                rule.get("params", {}), repo_root, errors, rule_id
            )
        elif rule_id == "VS040":
            params = rule.get("params", {})
            check_workbook_presence(
                repo_root,
                list(params.get("container_globs", _DEFAULT_CONTAINER_GLOBS)),
                int(params.get("min_authority_level", 3)),
                str(params.get("workbook_glob", "wb_*.md")),
                list(params.get("baseline_exclude") or []),
                errors,
                warnings,
                params.get("severity", "error"),
                rule_id,
                list(params.get("readme_globs", _DEFAULT_README_GLOBS)),
            )

        elif rule_id == "VS041":
            params = rule.get("params", {})
            check_bundle_file_budget(
                repo_root,
                list(params.get("bundle_globs", _DEFAULT_BUNDLE_GLOBS)),
                int(params.get("default_file_budget", 15)),
                list(params.get("baseline_exclude") or []),
                errors,
                warnings,
                params.get("severity", "warning"),
                rule_id,
            )

    if errors:
        print(f"Validator errors: {len(errors)}")
        for issue in errors:
            print(f"  {_safe_issue_summary(issue, 'validation failure')}")
    if warnings:
        print(f"Validator warnings: {len(warnings)}")
        for issue in warnings:
            print(f"  {_safe_issue_summary(issue, 'validation warning')}")

    if errors:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
