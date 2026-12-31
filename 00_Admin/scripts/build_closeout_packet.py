#!/usr/bin/env python3
"""Build a read-only, tree-bound closeout approval packet.

The builder never stages, commits, pushes, archives, or edits target-repository
content. It snapshots the requested worktree paths and records enough state for
the applier to reject scope, index, hook, policy, or approval drift.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

PACKET_VERSION = "0.3.1"
AI_OPS_ROOT = Path(__file__).resolve().parents[2]
PACKET_SCHEMA_PATH = (
    Path(__file__).resolve().parents[1]
    / "configs"
    / "validator"
    / "schema_closeout_approval_packet.yaml"
)
DEFAULT_PACKET_ROOT = Path("90_Sandbox/ai_workbooks/_closeout_packets")
DEFAULT_LIMITS = {
    "repositories": 1,
    "roots_per_repository": 8,
    "files": 25000,
    "bytes_searched": 2 * 1024 * 1024 * 1024,
    "elapsed_seconds": 120,
}
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
CLOSEOUT_TRAILER = re.compile(r"^Closeout-Security:\s+(\S+)\s+(\S+)\s+(\S+)$")
SECURITY_RECEIPT_REL = Path(".ai_ops/local/closeout_security/latest.yaml")


class PacketError(RuntimeError):
    """A packet cannot be built or revalidated safely."""


def _has_reparse_component(path: Path, root: Path) -> bool:
    """Reject symlink and Windows reparse components at a write boundary."""
    candidate = Path(os.path.abspath(path))
    trusted = Path(os.path.abspath(root))
    try:
        relative = candidate.relative_to(trusted)
    except ValueError:
        return True
    current = trusted
    for part in relative.parts:
        current = current / part
        if not os.path.lexists(current):
            continue
        info = current.lstat()
        if current.is_symlink() or bool(getattr(info, "st_file_attributes", 0) & 0x400):
            return True
    return False


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def validate_contract(instance: dict[str, Any], schema_path: Path, label: str) -> None:
    """Validate the supported JSON-schema subset without an optional dependency."""
    schema = yaml.safe_load(schema_path.read_text(encoding="utf-8")) or {}
    if not isinstance(schema, dict):
        raise PacketError(f"{label} schema root is not a mapping")

    def check(value: Any, spec: dict[str, Any], path: str) -> None:
        expected_type = spec.get("type")
        if expected_type is not None:
            types = expected_type if isinstance(expected_type, list) else [expected_type]
            valid = any(
                (kind == "null" and value is None)
                or (kind == "object" and isinstance(value, dict))
                or (kind == "array" and isinstance(value, list))
                or (kind == "string" and isinstance(value, str))
                or (kind == "integer" and isinstance(value, int) and not isinstance(value, bool))
                or (kind == "number" and isinstance(value, (int, float)) and not isinstance(value, bool))
                or (kind == "boolean" and isinstance(value, bool))
                for kind in types
            )
            if not valid:
                raise PacketError(f"{path} has invalid type")
        if "const" in spec and value != spec["const"]:
            raise PacketError(f"{path} does not match schema constant")
        if "enum" in spec and value not in spec["enum"]:
            raise PacketError(f"{path} is outside the schema enum")
        if isinstance(value, dict):
            missing = [key for key in spec.get("required", []) if key not in value]
            if missing:
                raise PacketError(f"{path} is missing schema fields: {', '.join(missing)}")
            properties = spec.get("properties") or {}
            if spec.get("additionalProperties") is False:
                unknown = sorted(set(value) - set(properties))
                if unknown:
                    raise PacketError(f"{path} has unexpected fields: {', '.join(unknown)}")
            for key, child in properties.items():
                if key in value and isinstance(child, dict):
                    check(value[key], child, f"{path}.{key}")
            minimum = spec.get("minProperties")
            if minimum is not None and len(value) < minimum:
                raise PacketError(f"{path} must contain at least {minimum} fields")
        if isinstance(value, list):
            minimum = spec.get("minItems")
            if minimum is not None and len(value) < minimum:
                raise PacketError(f"{path} must contain at least {minimum} items")
            item_spec = spec.get("items")
            if isinstance(item_spec, dict):
                for index, item in enumerate(value):
                    check(item, item_spec, f"{path}[{index}]")
        if isinstance(value, str):
            minimum = spec.get("minLength")
            if minimum is not None and len(value) < minimum:
                raise PacketError(f"{path} must not be empty")
            pattern = spec.get("pattern")
            if pattern and re.fullmatch(pattern, value) is None:
                raise PacketError(f"{path} does not match its schema pattern")
            if spec.get("format") == "uuid":
                try:
                    parsed = uuid.UUID(value)
                except ValueError as exc:
                    raise PacketError(f"{path} is not a UUID") from exc
                if str(parsed) != value.lower() or parsed.version != 4:
                    raise PacketError(f"{path} must be a canonical UUIDv4")
            elif spec.get("format") == "date-time":
                try:
                    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                except ValueError as exc:
                    raise PacketError(f"{path} is not an ISO date-time") from exc
                if parsed.tzinfo is None:
                    raise PacketError(f"{path} must include a timezone")

    check(instance, schema, label)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _archive_gate_not_applicable() -> dict[str, Any]:
    return {
        "required": False,
        "status": "not_applicable",
        "receipt_path": None,
        "receipt_sha256": None,
        "manifest_sha256": None,
        "source_absent": None,
        "collision_free": None,
        "tracked_deletions": [],
        "entries": [],
    }


def _repo_relative(repo: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(repo.resolve()).as_posix()
    except ValueError as exc:
        raise PacketError(f"archive gate receipt must be inside the repository: {path}") from exc


def _archive_manifest(entries: list[dict[str, str]], tracked_deletions: list[str]) -> dict[str, Any]:
    return {
        "entries": sorted(entries, key=lambda entry: (entry["source"], entry["destination"])),
        "tracked_deletions": sorted(tracked_deletions),
    }


def archive_gate_snapshot(repo: Path, receipt_path: Path) -> dict[str, Any]:
    """Read and verify a hash-bound, completed archive receipt."""
    relative_receipt = _repo_relative(repo, receipt_path)
    receipt = _repo_file(repo, relative_receipt)
    try:
        value = yaml.safe_load(receipt.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise PacketError(f"cannot read archive gate receipt: {relative_receipt}") from exc
    if not isinstance(value, dict):
        raise PacketError("archive gate receipt must contain a mapping")
    if value.get("status") != "passed":
        raise PacketError("archive gate receipt must have status: passed")
    if value.get("source_absent") is not True:
        raise PacketError("archive gate receipt must prove source_absent: true")
    if value.get("collision_free") is not True:
        raise PacketError("archive gate receipt must prove collision_free: true")
    entries = value.get("entries")
    tracked_deletions = value.get("tracked_deletions")
    manifest_sha256 = value.get("manifest_sha256")
    if not isinstance(entries, list) or not entries:
        raise PacketError("archive gate receipt must contain at least one archive entry")
    if not isinstance(tracked_deletions, list) or not all(isinstance(item, str) for item in tracked_deletions):
        raise PacketError("archive gate tracked_deletions must be a string list")
    normalized_entries: list[dict[str, str]] = []
    seen_sources: set[str] = set()
    seen_destinations: set[str] = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise PacketError(f"archive gate entry {index} must be a mapping")
        try:
            source = _safe_path(str(entry["source"]))
            destination = _safe_path(str(entry["destination"]))
            source_sha256 = str(entry["source_sha256"])
            destination_sha256 = str(entry["destination_sha256"])
        except (KeyError, TypeError, PacketError) as exc:
            raise PacketError(f"archive gate entry {index} is incomplete") from exc
        if not re.fullmatch(r"^[0-9a-f]{64}$", source_sha256) or not re.fullmatch(
            r"^[0-9a-f]{64}$", destination_sha256
        ):
            raise PacketError(f"archive gate entry {index} has an invalid SHA-256")
        if not source.startswith("90_Sandbox/"):
            raise PacketError(f"archive source must be under 90_Sandbox/: {source}")
        if not destination.startswith("99_Trash/"):
            raise PacketError(f"archive destination must be under 99_Trash/: {destination}")
        if source in seen_sources or destination in seen_destinations:
            raise PacketError("archive gate contains duplicate source or destination")
        seen_sources.add(source)
        seen_destinations.add(destination)
        source_path = repo / source
        if source_path.exists() or source_path.is_symlink():
            raise PacketError(f"archived source still exists: {source}")
        destination_path = _repo_file(repo, destination)
        observed_sha256 = sha256_file(destination_path)
        if observed_sha256 != destination_sha256 or source_sha256 != destination_sha256:
            raise PacketError(f"archive destination hash mismatch: {destination}")
        normalized_entries.append(
            {
                "source": source,
                "destination": destination,
                "source_sha256": source_sha256,
                "destination_sha256": destination_sha256,
            }
        )
    normalized_tracked = sorted({_safe_path(item) for item in tracked_deletions})
    entry_sources = {entry["source"] for entry in normalized_entries}
    if not set(normalized_tracked).issubset(entry_sources):
        raise PacketError("archive gate tracked_deletions must be present in archive entries")
    manifest = _archive_manifest(normalized_entries, normalized_tracked)
    if manifest_sha256 != sha256_bytes(_canonical_bytes(manifest)):
        raise PacketError("archive gate manifest hash does not match its entries")
    return {
        "required": True,
        "status": "passed",
        "receipt_path": relative_receipt,
        "receipt_sha256": sha256_file(receipt),
        "manifest_sha256": manifest_sha256,
        "source_absent": True,
        "collision_free": True,
        "tracked_deletions": normalized_tracked,
        "entries": sorted(normalized_entries, key=lambda entry: (entry["source"], entry["destination"])),
    }


def normalize_commit_message(message: str) -> str:
    """Return the exact message representation Git will be asked to commit."""
    if "\x00" in message:
        raise PacketError("commit message must not contain NUL bytes")
    normalized = message.replace("\r\n", "\n").replace("\r", "\n")
    normalized = "\n".join(line.rstrip() for line in normalized.split("\n"))
    normalized = normalized.strip("\n")
    if not normalized:
        raise PacketError("commit message must contain non-whitespace text")
    return normalized


def _validate_security_trailer_binding(repo: Path, message: str, include: list[str]) -> None:
    """Reject a packet whose security trailer disagrees with its receipt/scope."""

    trailers = [line.strip() for line in message.splitlines() if line.strip().startswith("Closeout-Security:")]
    if not trailers:
        return
    if len(trailers) != 1:
        raise PacketError("commit message must contain exactly one Closeout-Security trailer")
    match = CLOSEOUT_TRAILER.fullmatch(trailers[0])
    if not match:
        raise PacketError("Closeout-Security trailer has an invalid format")
    receipt_path = repo / SECURITY_RECEIPT_REL
    if not receipt_path.is_file():
        raise PacketError("Closeout-Security trailer requires latest.yaml security receipt")
    try:
        receipt = yaml.safe_load(receipt_path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise PacketError("cannot read latest.yaml security receipt for trailer binding") from exc
    receipt_digest = receipt.get("receipt_sha256")
    if not isinstance(receipt_digest, str) or not HEX64.fullmatch(receipt_digest):
        raise PacketError("latest.yaml security receipt has no valid receipt_sha256")
    expected_include = sha256_bytes("\n".join(sorted(include)).encode("utf-8"))
    if match.group(1) != "pass" or match.group(2) != expected_include or match.group(3) != receipt_digest:
        raise PacketError(
            "Closeout-Security trailer does not match latest.yaml and the packet include set"
        )


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    for key in (
        "GIT_DIR",
        "GIT_INDEX_FILE",
        "GIT_WORK_TREE",
        "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    ):
        env.pop(key, None)
    env["GIT_LITERAL_PATHSPECS"] = "1"
    return env


def _git(repo: Path, *args: str, text: bool = True) -> str | bytes:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=text,
        env=_git_env(),
    )
    if completed.returncode:
        stderr = completed.stderr if text else completed.stderr.decode("utf-8", "replace")
        raise PacketError(f"git {' '.join(args)} failed: {stderr.strip()}")
    if text:
        return completed.stdout.strip()
    return completed.stdout


def _git_optional_result(repo: Path, *args: str) -> tuple[int, str]:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=_git_env(),
    )
    return completed.returncode, completed.stdout.strip()


def _git_optional(repo: Path, *args: str) -> str:
    code, output = _git_optional_result(repo, *args)
    return output if code == 0 else ""


def _safe_path(value: str) -> str:
    normalized = value.replace("\\", "/").strip()
    candidate = Path(normalized)
    if (
        not normalized
        or normalized.startswith("/")
        or re.match(r"^[A-Za-z]:", normalized)
        or ".." in candidate.parts
        or normalized.endswith("/")
    ):
        raise PacketError(f"unsafe include path: {value!r}")
    return normalized


def _validate_generated_coupling(include: list[str]) -> None:
    workflow_paths = [path for path in include if path.startswith(".ai_ops/workflows/")]
    manifest = ".ai_ops/exports/manifest.yaml"
    if workflow_paths and manifest not in include:
        raise PacketError(
            "workflow changes require the generated export manifest in the same packet: "
            + ", ".join(workflow_paths)
        )


def _repo_file(repo: Path, relative: str) -> Path:
    lexical = repo / relative
    if _has_reparse_component(lexical, repo):
        raise PacketError(f"include path crosses a symlink/reparse point: {relative}")
    path = lexical.resolve(strict=False)
    try:
        path.relative_to(repo.resolve())
    except ValueError as exc:
        raise PacketError(f"path escapes repository: {relative}") from exc
    if path.exists() and (path.is_symlink() or not path.is_file()):
        raise PacketError(f"include path is not a regular file: {relative}")
    return path


def _head_tree(repo: Path) -> dict[str, dict[str, str]]:
    raw = _git(repo, "ls-tree", "-r", "-z", "--full-tree", "HEAD", text=False)
    tree: dict[str, dict[str, str]] = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        metadata, path_bytes = record.split(b"\t", 1)
        mode, entry_type, blob = metadata.decode("ascii").split(" ")
        path = path_bytes.decode("utf-8")
        if entry_type != "blob" or not HEX40.fullmatch(blob):
            raise PacketError(f"unsupported HEAD tree entry: {path}")
        tree[path] = {"mode": mode, "path": path, "blob_sha1": blob}
    return tree


def _status_paths(repo: Path) -> set[str]:
    raw = _git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", text=False)
    paths: set[str] = set()
    for record in raw.split(b"\0"):
        if not record:
            continue
        if len(record) < 4:
            raise PacketError(f"malformed git status record: {record!r}")
        status = record[:2].decode("ascii", "replace")
        if "R" in status or "C" in status:
            raise PacketError("rename/copy status requires a new packet scope")
        path = record[3:].decode("utf-8")
        paths.add(_safe_path(path))
    return paths


def index_snapshot(repo: Path, *, exclude_paths: set[str] | None = None) -> dict[str, Any]:
    excluded = exclude_paths or set()
    pathspec = ["--", ".", *[f":(exclude){path}" for path in sorted(excluded)]]
    names = _git(repo, "diff", "--cached", "--no-renames", "--name-only", "-z", "HEAD", *pathspec, text=False)
    paths = sorted(
        _safe_path(value.decode("utf-8"))
        for value in names.split(b"\0")
        if value
    )
    binary_diff = _git(repo, "diff", "--cached", "--no-renames", "--binary", "HEAD", *pathspec, text=False)
    raw_index_entries = _git(repo, "ls-files", "-s", "-z", text=False)
    index_entries = b"\0".join(
        record
        for record in raw_index_entries.split(b"\0")
        if record
        and record.split(b"\t", 1)[-1].decode("utf-8") not in excluded
    )
    return {
        "fingerprint_sha256": sha256_bytes(binary_diff + b"\0" + index_entries),
        "paths": paths,
    }


def _nonignored_untracked_paths(repo: Path) -> set[str]:
    raw = _git(repo, "ls-files", "--others", "--exclude-standard")
    return {_safe_path(line) for line in str(raw).splitlines() if line.strip()}


def hook_snapshot(repo: Path, hooks_dir_override: Path | None = None) -> dict[str, Any]:
    hooks_dir = hooks_dir_override or Path(str(_git(repo, "rev-parse", "--git-path", "hooks")))
    if not hooks_dir.is_absolute():
        hooks_dir = (repo / hooks_dir).resolve()
    files: list[dict[str, str]] = []
    if hooks_dir.is_dir():
        for path in sorted(candidate for candidate in hooks_dir.rglob("*") if candidate.is_file()):
            files.append(
                {
                    "path": str(path.relative_to(hooks_dir)).replace("\\", "/"),
                    "sha256": sha256_file(path),
                }
            )
    payload = {"hooks_path": str(hooks_dir), "files": files}
    return {**payload, "sha256": sha256_bytes(_canonical_bytes(payload))}


def policy_snapshot(repo: Path) -> dict[str, str]:
    relative = "00_Admin/configs/closeout_security_tiers.yaml"
    code, _ = _git_optional_result(repo, "cat-file", "-e", f"HEAD:{relative}")
    if code != 0:
        return {"source": "missing_target_policy", "version": "missing", "path": relative, "sha256": "missing"}
    version = "unknown"
    head_bytes = b""
    try:
        head_bytes = bytes(_git(repo, "show", f"HEAD:{relative}", text=False))
        loaded = yaml.safe_load(head_bytes.decode("utf-8")) or {}
        version = str(loaded.get("version", "unknown"))
    except (OSError, yaml.YAMLError):
        version = "unreadable"
    return {"source": "target_HEAD", "version": version, "path": relative, "sha256": sha256_bytes(head_bytes)}


def _fixture_publication_preflight(branch: str) -> dict[str, Any]:
    """Return explicit fixture evidence for isolated packet-contract tests."""

    return {
        "publication_route": "direct",
        "protected_default_branch": "main",
        "base_branch": "main",
        "head_branch": branch,
        "required_status_checks": [],
        "allowed_merge_methods": ["merge", "squash", "rebase"],
        "selected_merge_method": "merge",
        "selected_remote": "origin",
        "hook_runtime": {
            "status": "verified",
            "pre_commit": "verified",
            "commit_msg": "verified",
            "evidence": "isolated packet-contract hook fixture",
        },
    }


def publication_preflight_snapshot(
    repo: Path,
    branch: str,
    path: Path | None,
    *,
    allow_fixture_defaults: bool,
) -> dict[str, Any]:
    """Load and enforce the publication evidence bound into a packet."""

    if path is None:
        if not allow_fixture_defaults:
            raise PacketError(
                "publication preflight evidence is required; pass --publication-preflight"
            )
        value: Any = _fixture_publication_preflight(branch)
    else:
        relative = _repo_relative(repo, path)
        source = _repo_file(repo, relative)
        try:
            value = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            raise PacketError(f"cannot read publication preflight: {relative}") from exc
    if not isinstance(value, dict):
        raise PacketError("publication preflight must contain a mapping")
    required = (
        "publication_route",
        "protected_default_branch",
        "base_branch",
        "head_branch",
        "required_status_checks",
        "allowed_merge_methods",
        "selected_merge_method",
        "selected_remote",
        "hook_runtime",
    )
    missing = [key for key in required if key not in value]
    if missing:
        raise PacketError("publication preflight is missing: " + ", ".join(missing))
    if value["publication_route"] not in {"direct", "pr_required"}:
        raise PacketError("publication preflight has an invalid publication_route")
    for key in ("protected_default_branch", "base_branch", "head_branch", "selected_remote"):
        if not isinstance(value[key], str) or not value[key].strip():
            raise PacketError(f"publication preflight {key} must be non-empty")
    if value["head_branch"] != branch:
        raise PacketError("publication preflight head_branch does not match the packet branch")
    if not isinstance(value["required_status_checks"], list) or not all(
        isinstance(item, str) and item.strip() for item in value["required_status_checks"]
    ):
        raise PacketError("publication preflight required_status_checks must be a string list")
    if not isinstance(value["allowed_merge_methods"], list) or not value["allowed_merge_methods"]:
        raise PacketError("publication preflight allowed_merge_methods must be non-empty")
    if not all(
        isinstance(item, str) and item in {"merge", "squash", "rebase"}
        for item in value["allowed_merge_methods"]
    ):
        raise PacketError("publication preflight allowed_merge_methods contains an invalid method")
    if value["selected_merge_method"] not in value["allowed_merge_methods"]:
        raise PacketError("publication preflight selected_merge_method is not allowed")
    hook = value["hook_runtime"]
    if not isinstance(hook, dict) or any(
        hook.get(key) != "verified" for key in ("status", "pre_commit", "commit_msg")
    ) or not isinstance(hook.get("evidence"), str) or not hook["evidence"].strip():
        raise PacketError("publication preflight hook_runtime must contain verified evidence for both hooks")
    return value


def routing_snapshot(repo: Path, *, allow_fixture_defaults: bool = False) -> dict[str, Any]:
    """Resolve packet limits from the target override or shared ai_ops contract."""
    relative_path = Path("00_Admin") / "configs" / "context_routing.yaml"
    target_path = repo / relative_path
    if os.path.lexists(target_path):
        if not target_path.is_file() or _has_reparse_component(target_path, repo):
            raise PacketError("target context_routing.yaml exists but is not a regular non-reparse file")
        path = target_path
        source = "context_routing"
        path_label = relative_path.as_posix()
    else:
        shared_path = AI_OPS_ROOT / relative_path
        if os.path.lexists(shared_path):
            if not shared_path.is_file() or _has_reparse_component(shared_path, AI_OPS_ROOT):
                raise PacketError("shared ai_ops context_routing.yaml exists but is not a regular non-reparse file")
            path = shared_path
            source = "ai_ops_context_routing"
            path_label = relative_path.as_posix()
        else:
            if not allow_fixture_defaults:
                raise PacketError("context_routing.yaml is missing from both the target repo and shared ai_ops")
            return {
                "source": "builtin_defaults",
                "path": "",
                "version": "builtin",
                "sha256": "builtin",
                "limits": dict(DEFAULT_LIMITS),
                "packet_root": str(DEFAULT_PACKET_ROOT).replace("\\", "/"),
            }

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    contract = data.get("closeout_packet")
    if not isinstance(contract, dict) or not isinstance(contract.get("limits"), dict):
        raise PacketError("context_routing.yaml is missing closeout_packet.limits")
    limits: dict[str, int] = {}
    for key in DEFAULT_LIMITS:
        value = contract["limits"].get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise PacketError(f"closeout_packet.limits.{key} must be a positive integer")
        limits[key] = value
    packet_root = str(contract.get("packet_root", str(DEFAULT_PACKET_ROOT))).replace("\\", "/")
    _safe_path(packet_root)
    return {
        "source": source,
        "path": path_label,
        "version": str(contract.get("version", "unknown")),
        "sha256": sha256_file(path),
        "limits": limits,
        "packet_root": packet_root,
    }


def _file_mode(repo: Path, path: Path, head_mode: str | None) -> str:
    if head_mode:
        return head_mode
    if _git_optional(repo, "config", "--get", "core.filemode").lower() == "false":
        return "100644"
    return "100755" if stat.S_IXUSR & path.stat().st_mode else "100644"


def _worktree_blob_hashes(repo: Path, paths: list[str]) -> dict[str, str]:
    """Hash validated repo paths in one Git process, preserving per-path filters."""
    ordinary = [path for path in paths if not any(ord(c) < 32 or c in '"\\' for c in path)]
    unusual = set(paths) - set(ordinary)
    hashes: dict[str, str] = {}
    if ordinary:
        completed = subprocess.run(
            ["git", "-C", str(repo), "hash-object", "--stdin-paths"],
            input=("\n".join(ordinary) + "\n").encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_git_env(),
            check=False,
        )
        if completed.returncode:
            raise PacketError("git hash-object failed: " + completed.stderr.decode("utf-8", "replace").strip())
        values = completed.stdout.decode("ascii").splitlines()
        if len(values) != len(ordinary) or any(not HEX40.fullmatch(value) for value in values):
            raise PacketError("git hash-object returned an invalid batch")
        hashes.update(zip(ordinary, values, strict=True))
    for path in unusual:
        hashes[path] = str(_git(repo, "hash-object", f"--path={path}", str(repo / path)))
    return hashes


def projection(repo: Path, include: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, str]], dict[str, Any]]:
    head = _head_tree(repo)
    changed = _status_paths(repo)
    changes: list[dict[str, Any]] = []
    projected = dict(head)
    worktree_paths = {}
    for path in include:
        if path not in changed:
            raise PacketError(f"include path is not dirty in the worktree: {path}")
        worktree_paths[path] = _repo_file(repo, path)
    blob_hashes = _worktree_blob_hashes(repo, [path for path, file in worktree_paths.items() if file.exists()])
    for path in include:
        worktree_path = worktree_paths[path]
        head_entry = head.get(path)
        if worktree_path.exists():
            blob_sha1 = blob_hashes[path]
            raw_sha256 = sha256_file(worktree_path)
            mode = _file_mode(repo, worktree_path, head_entry["mode"] if head_entry else None)
            action = "add" if head_entry is None else "modify"
            if head_entry and head_entry["blob_sha1"] == blob_sha1 and head_entry["mode"] == mode:
                raise PacketError(f"include path has no projected change: {path}")
            entry = {"mode": mode, "path": path, "blob_sha1": blob_sha1}
            projected[path] = entry
            changes.append(
                {"path": path, "action": action, "mode": mode, "blob_sha1": blob_sha1, "sha256": raw_sha256}
            )
        else:
            if head_entry is None:
                raise PacketError(f"include path is missing from both HEAD and worktree: {path}")
            action = "delete"
            projected.pop(path, None)
            changes.append(
                {
                    "path": path,
                    "action": action,
                    "mode": head_entry["mode"],
                    "blob_sha1": None,
                    "sha256": None,
                }
            )
    tree_manifest = [projected[path] for path in sorted(projected)]
    observed = {
        "files": len(include),
        "bytes_searched": sum(
            int(change["sha256"] is not None and (repo / change["path"]).stat().st_size)
            for change in changes
        ),
        "repositories": 1,
        "roots_per_repository": len({path.split("/", 1)[0] for path in include}),
    }
    return changes, tree_manifest, observed


def _packet_payload(packet: dict[str, Any]) -> dict[str, Any]:
    payload = dict(packet)
    payload.pop("packet_sha256", None)
    payload.pop("prepared_packet_sha256", None)
    return payload


def packet_digest(packet: dict[str, Any]) -> str:
    return sha256_bytes(_canonical_bytes(_packet_payload(packet)))


def mutation_plan(packet: dict[str, Any]) -> dict[str, Any]:
    """Return the exact commit mutation plan bound by the packet digest."""
    return {
        "commit_only": True,
        "include": packet["include"],
        "changes": packet["changes"],
        "commit_message": packet["commit_message"],
        "remote": packet["remote"],
        "branch": packet["branch"],
        "archive_gate": packet["archive_gate"],
        "publication_preflight": packet["publication_preflight"],
        "approval_turn": "combined",
        "push_separate_approval": False,
        "merge_approval_in_same_turn": True,
    }


def write_packet(path: Path, packet: dict[str, Any], *, prepared_digest: str | None = None) -> None:
    digest = packet_digest(packet)
    packet["packet_sha256"] = digest
    packet["prepared_packet_sha256"] = prepared_digest or packet.get("prepared_packet_sha256") or digest
    path.parent.mkdir(parents=True, exist_ok=False)
    path.write_text(yaml.safe_dump(packet, sort_keys=False, allow_unicode=False), encoding="utf-8", newline="\n")


def build_packet(
    repo: Path,
    include: list[str],
    message: str,
    packet_root: Path | None = None,
    remote: str = "origin",
    *,
    allow_fixture_defaults: bool = False,
    archive_gate_path: Path | None = None,
    archive_gate_not_applicable: bool = False,
    publication_preflight_path: Path | None = None,
) -> Path:
    started = datetime.now(timezone.utc)
    repo = repo.resolve()
    message = normalize_commit_message(message)
    include = sorted({_safe_path(path) for path in include})
    if not include:
        raise PacketError("at least one include path is required")
    _validate_security_trailer_binding(repo, message, include)
    if archive_gate_path is not None and archive_gate_not_applicable:
        raise PacketError("archive gate receipt and not_applicable cannot both be selected")
    _validate_generated_coupling(include)
    index = index_snapshot(repo)
    overlap = sorted(set(include) & set(index["paths"]))
    if overlap:
        raise PacketError(f"included paths are already staged; rebuild after clearing that scope: {overlap}")
    branch = _git(repo, "branch", "--show-current")
    if not branch:
        raise PacketError("detached HEAD cannot produce a publication packet")
    publication_preflight = publication_preflight_snapshot(
        repo,
        branch,
        publication_preflight_path,
        allow_fixture_defaults=allow_fixture_defaults,
    )
    if publication_preflight["selected_remote"] != remote:
        raise PacketError("publication preflight selected_remote does not match the packet remote")
    remote_url = _git_optional(repo, "remote", "get-url", remote) or None
    changes, tree_manifest, observed = projection(repo, include)
    sandbox_deletions = {
        change["path"]
        for change in changes
        if change["action"] == "delete" and change["path"].startswith("90_Sandbox/")
    }
    if archive_gate_path is not None:
        archive_gate = archive_gate_snapshot(repo, archive_gate_path)
    elif archive_gate_not_applicable or not sandbox_deletions:
        archive_gate = _archive_gate_not_applicable()
    else:
        raise PacketError(
            "archive gate receipt is required for tracked 90_Sandbox deletions; "
            "complete the archive first or remove the deletion from this scope"
        )
    if sandbox_deletions != set(archive_gate["tracked_deletions"]):
        raise PacketError(
            "archive gate tracked_deletions must exactly bind tracked 90_Sandbox deletions"
        )
    excluded = sorted(_status_paths(repo) - set(include))
    elapsed = (datetime.now(timezone.utc) - started).total_seconds()
    observed["elapsed_seconds"] = elapsed
    routing = routing_snapshot(repo, allow_fixture_defaults=allow_fixture_defaults)
    limits = dict(routing["limits"])
    exceeded = {
        key: {"limit": limits[key], "observed": observed[key]}
        for key in ("repositories", "roots_per_repository", "files", "bytes_searched", "elapsed_seconds")
        if observed[key] > limits[key]
    }
    run_id = str(uuid.uuid4())
    configured_root = Path(str(routing.get("packet_root", str(DEFAULT_PACKET_ROOT))))
    effective_packet_root = packet_root or (repo / configured_root)
    if not effective_packet_root.is_absolute():
        effective_packet_root = repo / effective_packet_root
    effective_packet_root = effective_packet_root.resolve()
    try:
        effective_packet_root.relative_to(repo)
    except ValueError as exc:
        raise PacketError("packet root must be contained by the repository") from exc
    base = effective_packet_root / repo.name / run_id
    include_hash = sha256_bytes("\n".join(include).encode("utf-8"))
    mutation_plan = {
        "commit_only": True,
        "include": include,
        "changes": changes,
        "commit_message": message,
        "remote": remote,
        "branch": branch,
        "archive_gate": archive_gate,
        "publication_preflight": publication_preflight,
        "approval_turn": "combined",
        "push_separate_approval": False,
        "merge_approval_in_same_turn": True,
    }
    packet: dict[str, Any] = {
        "packet_version": PACKET_VERSION,
        "run_id": run_id,
        "repo_id": repo.name,
        "repo_root": str(repo),
        "head": str(_git(repo, "rev-parse", "HEAD")),
        "branch": branch,
        "remote": remote,
        "remote_url": remote_url,
        "commit_message": message,
        "include": include,
        "exclude": excluded,
        "include_set_sha256": include_hash,
        "mutation_plan_sha256": sha256_bytes(_canonical_bytes(mutation_plan)),
        "changes": changes,
        "projected_tree_manifest": tree_manifest,
        "projected_tree_sha256": sha256_bytes(_canonical_bytes(tree_manifest)),
        "archive_gate": archive_gate,
        "publication_preflight": publication_preflight,
        "pre_existing_index": index,
        "pre_existing_index_preserved": index_snapshot(repo, exclude_paths=set(include)),
        "hook_fingerprint": hook_snapshot(repo),
        "policy": policy_snapshot(repo),
        "routing_contract": routing,
        "cost_profile": {"limits": limits, "observed": observed, "exceeded": exceeded},
        "frozen_clock": {"started_at": started.isoformat(), "prepared_at": datetime.now(timezone.utc).isoformat()},
        "approval_contract": {
            "approval_state": "PENDING",
            "packet_state": "PARKED" if exceeded else "PENDING",
            "required_decision": "combined_scope_clerical_commit_push_merge",
            "approval_turn": "combined",
            "push_separate": False,
            "approved_by": None,
            "approved_at": None,
            "approval_ref": None,
        },
        "state": "PARKED" if exceeded else "PENDING",
        "result": {"stop_reason": "cost_limit_exceeded", "limits": exceeded} if exceeded else None,
    }
    base.mkdir(parents=True, exist_ok=False)
    packet_path = base / "closeout_packet.yaml"
    digest = packet_digest(packet)
    packet["packet_sha256"] = digest
    packet["prepared_packet_sha256"] = digest
    validate_contract(packet, PACKET_SCHEMA_PATH, "packet")
    packet_path.write_text(yaml.safe_dump(packet, sort_keys=False, allow_unicode=False), encoding="utf-8", newline="\n")
    return packet_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a read-only closeout approval packet.")
    parser.add_argument("--repo-root", default=".")
    parser.add_argument("--include", action="append", required=True)
    parser.add_argument("--message", required=True)
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--packet-root", default=None)
    archive_group = parser.add_mutually_exclusive_group()
    archive_group.add_argument("--archive-gate", default=None)
    archive_group.add_argument("--archive-gate-not-applicable", action="store_true")
    parser.add_argument("--publication-preflight", default=None)
    args = parser.parse_args()
    try:
        path = build_packet(
            Path(args.repo_root),
            args.include,
            args.message,
            Path(args.packet_root) if args.packet_root else None,
            args.remote,
            archive_gate_path=Path(args.archive_gate) if args.archive_gate else None,
            archive_gate_not_applicable=args.archive_gate_not_applicable,
            publication_preflight_path=(
                Path(args.publication_preflight) if args.publication_preflight else None
            ),
        )
    except (OSError, PacketError, ValueError) as exc:
        print(f"closeout-packet-builder: {exc}", file=sys.stderr)
        return 2
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
