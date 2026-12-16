#!/usr/bin/env python3
"""Resolve ai_ops control arguments consistently across governed repositories.

The workflow scripts are launched from different working directories.  A
relative governed-repository names should therefore be
resolved against the workspace root when they are not present in the caller's
current directory, while paths inside the selected repository remain
repository-relative at the validation boundary.
"""

from __future__ import annotations

import os
from pathlib import Path


def default_workspace_root(script_file: str | Path) -> Path:
    """Return the workspace containing the ai_ops repository."""

    resolved = Path(script_file).resolve()
    try:
        return resolved.parents[3]
    except IndexError as exc:
        raise ValueError(
            f"cannot derive workspace root from script path {resolved}; "
            "the path must have at least four parent levels"
        ) from exc


def _candidate_paths(value: str | Path, workspace_root: Path, cwd: Path | None) -> list[Path]:
    raw = Path(value)
    if raw.is_absolute():
        return [raw]
    current = (cwd or Path.cwd()).resolve()
    workspace = workspace_root.resolve()
    return [current / raw, workspace / raw]


def resolve_repo_root(
    value: str | Path,
    *,
    workspace_root: Path | None = None,
    cwd: Path | None = None,
) -> Path:
    """Resolve a repository argument from the caller or workspace root."""

    raw = Path(value)
    if raw.is_absolute():
        candidates = [raw]
    else:
        workspace = (workspace_root or default_workspace_root(__file__)).resolve()
        candidates = _candidate_paths(raw, workspace, cwd)
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved.is_dir() and (resolved / ".git").exists():
            return resolved
    rendered = ", ".join(str(candidate) for candidate in candidates)
    raise ValueError(f"repository root was not found at any accepted location: {rendered}")


def resolve_input_path(
    value: str | Path,
    *,
    workspace_root: Path | None = None,
    cwd: Path | None = None,
    must_exist: bool = True,
) -> Path:
    """Resolve a control input from the caller or workspace root."""

    raw = Path(value)
    if raw.is_absolute():
        candidates = [raw]
    else:
        workspace = (workspace_root or default_workspace_root(__file__)).resolve()
        candidates = _candidate_paths(raw, workspace, cwd)
    if must_exist:
        for candidate in candidates:
            resolved = candidate.resolve()
            if resolved.exists():
                return resolved
    else:
        for candidate in candidates:
            if candidate.parent.exists():
                return candidate.resolve()
    return candidates[0].resolve()


def resolve_repo_output(
    value: str | Path,
    repo_root: Path,
    *,
    workspace_root: Path | None = None,
    cwd: Path | None = None,
) -> Path:
    """Resolve an output as repo-relative unless an existing workspace path wins."""

    raw = Path(value)
    if raw.is_absolute():
        return raw.resolve()
    workspace = (workspace_root or default_workspace_root(__file__)).resolve()
    candidates = _candidate_paths(raw, workspace, cwd)
    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    return (repo_root.resolve() / raw).resolve()


def resolve_repo_input(
    value: str | Path,
    repo_root: Path,
    *,
    workspace_root: Path | None = None,
    cwd: Path | None = None,
) -> Path:
    """Resolve a target-repository input before falling back to its repo path."""

    raw = Path(value)
    if raw.is_absolute():
        return raw.resolve()
    repo_candidate = (repo_root.resolve() / raw).resolve()
    if repo_candidate.exists():
        return repo_candidate
    workspace = (workspace_root or default_workspace_root(__file__)).resolve()
    for candidate in _candidate_paths(raw, workspace, cwd):
        resolved = candidate.resolve()
        if resolved.exists():
            return resolved
    return repo_candidate


def is_within(path: Path, root: Path) -> bool:
    """Return whether path is lexically contained by root."""

    try:
        Path(os.path.abspath(path)).relative_to(Path(os.path.abspath(root)))
    except ValueError:
        return False
    return True

def normalize_git_path(path: str) -> str:
    """Validate Git's slash-separated path spelling without aliasing names."""

    if "\\" in path:
        raise ValueError("literal backslash in Git path is ambiguous and is not supported")
    return path


def protection_key(path: str) -> str:
    """Return the conservative case-insensitive key used for protection rules."""

    return normalize_git_path(path).casefold()


def path_is_protected(path: str, files: set[str] | frozenset[str], prefixes: tuple[str, ...]) -> bool:
    key = protection_key(path)
    return key in {protection_key(value) for value in files} or any(
        key.startswith(protection_key(prefix)) for prefix in prefixes
    )


def ensure_no_case_collisions(paths: list[str] | tuple[str, ...]) -> None:
    """Reject staged paths that alias under case-insensitive filesystems."""

    seen: dict[str, str] = {}
    for path in paths:
        normalized = normalize_git_path(path)
        key = normalized.casefold()
        previous = seen.get(key)
        if previous is not None and previous != normalized:
            raise ValueError(f"case-colliding Git paths are ambiguous: {previous!r} and {normalized!r}")
        seen[key] = normalized


def parse_name_only_z(payload: bytes) -> list[str]:
    """Parse Git's NUL-delimited --name-only -z output without quote decoding."""

    values = payload.split(b"\0")
    if values and values[-1] == b"":
        values.pop()
    paths = [value.decode("utf-8", errors="surrogateescape") for value in values]
    if any(not path for path in paths):
        raise ValueError("Git returned an empty path in NUL-delimited name output")
    ensure_no_case_collisions(paths)
    return [normalize_git_path(path) for path in paths]


def parse_name_status_z(payload: bytes) -> dict[str, str]:
    """Parse NUL-delimited --name-status -z output with renames disabled."""

    values = payload.split(b"\0")
    if values and values[-1] == b"":
        values.pop()
    if len(values) % 2:
        raise ValueError("Git returned malformed NUL-delimited name-status output")
    records: dict[str, str] = {}
    for index in range(0, len(values), 2):
        status_bytes, path_bytes = values[index], values[index + 1]
        status = status_bytes.decode("ascii", errors="strict")
        if len(status) != 1 or status in {"R", "C"}:
            raise ValueError(f"unexpected Git name-status token with renames disabled: {status!r}")
        path = normalize_git_path(path_bytes.decode("utf-8", errors="surrogateescape"))
        if not path:
            raise ValueError("Git returned an empty path in NUL-delimited name-status output")
        records[path] = status
    ensure_no_case_collisions(list(records))
    return records
