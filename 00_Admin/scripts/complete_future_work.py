#!/usr/bin/env python3
"""Record a future-work outcome and safely complete registry items.

Only a ``success`` invocation with a completed or explicitly receipt-ready
workbook, artifact hashes, a run-log marker, and generated scorecard parity may
delete a registry entry. Failed, pending, and stale outcomes preserve the entry
and emit evidence for the next operator.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import build_closeout_packet as packet_builder
import generate_future_work_scorecard as scorecard
import validate_repo_rules as repo_rules
import yaml

RECEIPT_VERSION = "0.4.0"
RECEIPT_READY_STATE = "ready_for_receipt"
PACKET_ROOT = Path("90_Sandbox/ai_workbooks/_closeout_packets")
RECEIPT_SCHEMA_PATH = (
    Path(__file__).resolve().parents[1]
    / "configs"
    / "validator"
    / "schema_future_work_completion_receipt.yaml"
)


class CompletionError(RuntimeError):
    """The completion evidence is insufficient or unsafe."""


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256(path.read_bytes())


def _safe_relative(value: str) -> str:
    normalized = value.replace("\\", "/").strip()
    candidate = Path(normalized)
    if (
        not normalized
        or normalized.startswith("/")
        or ":" in normalized.split("/", 1)[0]
        or ".." in candidate.parts
    ):
        raise CompletionError(f"unsafe repository-relative path: {value!r}")
    return normalized


def _has_reparse_component(path: Path, root: Path) -> bool:
    candidate = Path(os.path.abspath(path))
    trusted = Path(os.path.abspath(root))
    try:
        relative = candidate.relative_to(trusted)
    except ValueError:
        candidate_real = Path(os.path.normcase(os.path.realpath(str(candidate))))
        trusted_real = Path(os.path.normcase(os.path.realpath(str(trusted))))
        try:
            relative = candidate_real.relative_to(trusted_real)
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


def _contained_path(repo: Path, value: Path, label: str) -> Path:
    candidate = value if value.is_absolute() else repo / value
    lexical = Path(os.path.abspath(candidate))
    trusted = Path(os.path.abspath(repo))
    lexical_real = Path(os.path.normcase(os.path.realpath(str(lexical))))
    trusted_real = Path(os.path.normcase(os.path.realpath(str(trusted))))
    try:
        lexical_real.relative_to(trusted_real)
    except ValueError as exc:
        raise CompletionError(f"{label} escapes repository: {value}") from exc
    if _has_reparse_component(lexical, trusted):
        raise CompletionError(f"{label} crosses a symlink/reparse point: {value}")
    return Path(os.path.realpath(str(lexical)))


def _load_mapping(path: Path) -> dict[str, Any]:
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise CompletionError(f"cannot read YAML mapping: {path}") from exc
    if not isinstance(value, dict):
        raise CompletionError(f"YAML root must be a mapping: {path}")
    return value


def _read_registry(path: Path) -> dict[str, Any]:
    data = _load_mapping(path)
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise CompletionError("registry entries must be a list")
    return data


def _entry_for(registry: dict[str, Any], registry_id: str) -> dict[str, Any]:
    for entry in registry["entries"]:
        if isinstance(entry, dict) and entry.get("id") == registry_id:
            return entry
    raise CompletionError(f"registry entry not found: {registry_id}")


def _repo_path(repo: Path, relative: str) -> Path:
    return _contained_path(repo, Path(_safe_relative(relative)), "artifact path")


def _receipt_evidence_path(repo: Path, relative: str, expected_sha256: str) -> Path:
    """Resolve receipt-bound evidence from its original path or a verified archive manifest."""
    relative = _safe_relative(relative)
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise CompletionError(f"invalid receipt evidence digest: {relative}")
    original = _repo_path(repo, relative)
    if original.is_file():
        if _sha256_file(original) != expected_sha256:
            raise CompletionError(f"hash-bound completion evidence bytes changed: {relative}")
        return original
    parts = Path(relative).parts
    if len(parts) < 3 or parts[:2] != ("90_Sandbox", "ai_workbooks"):
        raise CompletionError(f"hash-bound completion evidence is missing: {relative}")
    group = Path(parts[2]).stem if len(parts) == 3 else parts[2]
    archive = _contained_path(repo, Path("99_Trash") / group, "archive directory")
    manifest_path = _contained_path(repo, archive / "receipt_relocation.yaml", "relocation manifest")
    if not manifest_path.is_file():
        raise CompletionError(f"hash-bound completion evidence is missing: {relative}")
    manifest = _load_mapping(manifest_path)
    rows = manifest.get("entries")
    if manifest.get("version") != "1.0.0" or not isinstance(rows, list):
        raise CompletionError(f"invalid receipt relocation manifest: {relative}")
    matches = [row for row in rows if isinstance(row, dict) and row.get("source") == relative]
    if len(matches) != 1 or matches[0].get("sha256") != expected_sha256:
        raise CompletionError(f"receipt relocation does not uniquely bind evidence: {relative}")
    destination = matches[0].get("destination")
    if not isinstance(destination, str):
        raise CompletionError(f"invalid receipt relocation destination: {relative}")
    target = _repo_path(repo, destination)
    try:
        target.relative_to(archive)
    except ValueError as exc:
        raise CompletionError(f"receipt relocation escapes its archive: {relative}") from exc
    if not target.is_file() or _sha256_file(target) != expected_sha256:
        raise CompletionError(f"archived completion evidence is missing or changed: {relative}")
    return target


def _workbook_frontmatter(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    frontmatter = yaml.safe_load(text[3:end]) or {}
    return frontmatter if isinstance(frontmatter, dict) else {}


def _workbook_receipt_state(path: Path, entry: dict[str, Any], relative: str) -> str | None:
    frontmatter = _workbook_frontmatter(path)
    if not str(frontmatter.get("id", "")).strip():
        return None
    proposed = entry.get("proposed_workbook")
    if not isinstance(proposed, str) or proposed != relative:
        return None
    if frontmatter.get("status") == "completed":
        return "completed"
    if (
        frontmatter.get("status") == "active"
        and frontmatter.get("execution_status") == "completed"
        and frontmatter.get("completion_state") == RECEIPT_READY_STATE
    ):
        return RECEIPT_READY_STATE
    return None


def _head_registry_entry(repo: Path, registry_path: Path, registry_id: str) -> dict[str, Any]:
    try:
        relative = registry_path.relative_to(repo).as_posix()
        raw = packet_builder._git(repo, "show", f"HEAD:{relative}")
    except (ValueError, packet_builder.PacketError) as exc:
        raise CompletionError("completion requires a readable HEAD registry binding") from exc
    try:
        head_registry = yaml.safe_load(raw) or {}
    except yaml.YAMLError as exc:
        raise CompletionError("HEAD registry is not valid YAML") from exc
    if not isinstance(head_registry, dict) or not isinstance(head_registry.get("entries"), list):
        raise CompletionError("HEAD registry entries must be a list")
    return _entry_for(head_registry, registry_id)


def _visible_markdown_lines(text: str) -> list[tuple[int, str]]:
    """Return visible Markdown lines, excluding fences, comments, and indented code."""

    visible: list[tuple[int, str]] = []
    fence_char: str | None = None
    fence_length = 0
    fence_opened_at: int | None = None
    in_comment = False

    for line_number, original_line in enumerate(text.splitlines(), start=1):
        line = original_line
        if fence_char is not None:
            closer = rf"^ {{0,3}}{re.escape(fence_char)}{{{fence_length},}}[ \t]*$"
            if re.fullmatch(closer, line):
                fence_char = None
                fence_length = 0
                fence_opened_at = None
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
            comment_scan = repo_rules._mask_inline_code_spans(line)
            start = comment_scan.find("<!--")
            if start < 0:
                break
            end = line.find("-->", start + 4)
            if end < 0:
                line = line[:start] + " " * (len(line) - start)
                in_comment = True
                break
            consumed = end + 3
            line = line[:start] + " " * (consumed - start) + line[consumed:]

        if not line.strip():
            continue
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if marker and (marker.group(1)[0] != "`" or "`" not in marker.group(2)):
            fence_char = marker.group(1)[0]
            fence_length = len(marker.group(1))
            fence_opened_at = line_number
            continue
        if line.startswith("\t") or line.startswith("    "):
            continue
        visible.append((line_number, line))

    if fence_char is not None:
        raise CompletionError(f"unclosed code fence starting on line {fence_opened_at}")
    return visible



def _visible_completion_lines(text: str) -> list[tuple[int, str]]:
    visible_lines = _visible_markdown_lines(text)
    if repo_rules._contains_unsupported_raw_markup([line for _, line in visible_lines]):
        raise CompletionError("completion review contains unsupported raw HTML markup")
    return visible_lines


def _legacy_review_verdicts(text: str) -> list[str]:
    """Reproduce the pre-canonical-verdict parser only for byte-verified historical artifacts."""

    verdicts: list[str] = []
    for _line_number, line in _visible_completion_lines(text):
        stripped = line.strip()
        stripped = stripped.lstrip("*").strip()
        match = re.match(r"^verdict\s*:\s*(.+)$", stripped, flags=re.IGNORECASE)
        if not match:
            continue
        value = match.group(1).strip()
        value = re.sub(r"[*_`]+", " ", value)
        value = re.sub(r"\s*\([^)]*\)\s*$", "", value)
        value = re.sub(r"\s+", " ", value).strip().lower()
        if value in {"pass", "acceptable with notes"}:
            verdicts.append(value)
        else:
            raise CompletionError("unsupported legacy completion verdict")
    return verdicts


def _review_verdicts(text: str, *, allow_legacy: bool = False) -> list[str]:
    """Read one canonical visible verdict; legacy syntax requires a verified receipt hash."""

    if allow_legacy:
        return _legacy_review_verdicts(text)

    visible_lines = _visible_completion_lines(text)
    verdicts: list[str] = []
    for line_number, line in visible_lines:
        stripped = line.strip()
        content = stripped
        prefixed = False
        prefix = re.match(r"^(?:#{1,6}\s+|>+\s+|[-+*•]\s+|\d+[.)]\s+)(.*)$", content)
        if prefix:
            content = prefix.group(1).strip()
            prefixed = True

        canonical_content = content
        if content.startswith("**Verdict:**"):
            canonical_content = "Verdict:" + content[len("**Verdict:**"):]
        elif content.startswith("__Verdict:__"):
            canonical_content = "Verdict:" + content[len("__Verdict:__"):]
        elif content.startswith("**") and content.endswith("**"):
            canonical_content = content[2:-2].strip()
        elif content.startswith("__") and content.endswith("__"):
            canonical_content = content[2:-2].strip()

        verdict_like = re.sub(r"^(?:[*_`]+)", "", content)
        if not re.match(r"^verdict\s*:", verdict_like, flags=re.IGNORECASE):
            continue
        if prefixed:
            raise CompletionError(
                f"verdict-like heading or list item is not canonical on line {line_number}: {line.strip()}"
            )

        match = re.fullmatch(
            r"verdict\s*:\s*(pass|acceptable with notes)",
            canonical_content,
            flags=re.IGNORECASE,
        )
        if not match:
            raise CompletionError(
                f"unsupported or noncanonical completion verdict on line {line_number}: {line.strip()}"
            )
        value = re.sub(r"\s+", " ", match.group(1)).strip().lower()
        verdicts.append(value)

    if len(verdicts) > 1:
        raise CompletionError("completion review must contain exactly one canonical verdict")
    return verdicts


def _snapshot_bound_review_is_valid(
    snapshot_path: Path,
    expected_workbook: str,
    expected_verdict: str,
    actor: str,
) -> bool:
    """Require a typed completion snapshot bound to the same workbook/verdict."""

    try:
        snapshot = _load_mapping(snapshot_path)
        workbook = _safe_relative(str(snapshot.get("workbook_ref", "")))
    except CompletionError:
        return False
    reviewer_value = snapshot.get("reviewer")
    if not isinstance(reviewer_value, str):
        return False
    reviewer = reviewer_value.strip()
    verdict = str(snapshot.get("verdict", "")).strip().lower()
    return (
        snapshot.get("snapshot_version") == "1.0.0"
        and snapshot.get("review_type") == "completion"
        and workbook == expected_workbook
        and reviewer.lower() not in {"", "pending", "<agent_name>"}
        and reviewer.casefold() != actor.casefold()
        and verdict == expected_verdict
    )


def _retained_nonblocking_reviews(
    repo: Path,
    refs: list[str],
    completion_workbook: str,
    review_provenance: str | None,
    actor: str,
    *,
    legacy_verdict_refs: set[str] | None = None,
    artifact_hashes: dict[str, str] | None = None,
) -> list[str]:
    matches: list[str] = []
    expected_workbook = _safe_relative(completion_workbook)
    for relative in refs:
        lowered = relative.lower()
        if "crosscheck" not in lowered and "review" not in lowered:
            continue
        expected_hash = (artifact_hashes or {}).get(relative)
        path = _receipt_evidence_path(repo, relative, expected_hash) if expected_hash else _repo_path(repo, relative)
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        frontmatter = _workbook_frontmatter(path)
        if frontmatter.get("status") != "completed":
            continue
        if frontmatter.get("review_type") != "completion":
            continue
        provenance = str(frontmatter.get("provenance", "")).strip().lower()
        if review_provenance is None:
            pass
        elif review_provenance == "independent":
            reviewer_value = frontmatter.get("reviewer")
            if not isinstance(reviewer_value, str):
                continue
            reviewer = reviewer_value.strip()
            if provenance == "reviewer_authored":
                if reviewer.lower() in {"", "pending", "<agent_name>"} or reviewer.casefold() == actor.casefold():
                    continue
            elif provenance == "snapshot_bound":
                try:
                    snapshot_ref = _safe_relative(str(frontmatter.get("snapshot_ref", "")))
                    snapshot_sha256 = str(frontmatter.get("snapshot_sha256", ""))
                    snapshot_path = _receipt_evidence_path(repo, snapshot_ref, snapshot_sha256)
                    reviewer = str(frontmatter.get("reviewer", "")).strip()
                    verdicts = _review_verdicts(text, allow_legacy=relative in (legacy_verdict_refs or set()))
                    if (
                        not re.fullmatch(r"[0-9a-f]{64}", snapshot_sha256)
                        or not snapshot_path.is_file()
                        or _sha256_file(snapshot_path) != snapshot_sha256
                        or reviewer.lower() in {"", "pending", "<agent_name>"}
                        or reviewer.casefold() == actor.casefold()
                        or not verdicts
                        or not _snapshot_bound_review_is_valid(
                            snapshot_path, expected_workbook, verdicts[0], actor
                        )
                    ):
                        continue
                except (CompletionError, OSError):
                    continue
            else:
                continue
        elif review_provenance == "relay" and provenance != "relay":
            continue
        elif review_provenance not in {"independent", "relay"}:
            continue
        try:
            review_workbook = _safe_relative(str(frontmatter.get("workbook_ref", "")))
        except CompletionError:
            continue
        if review_workbook != expected_workbook:
            continue
        verdicts = _review_verdicts(text, allow_legacy=relative in (legacy_verdict_refs or set()))
        if not verdicts:
            continue
        normalized = [value.lower() for value in verdicts]
        if normalized[0] not in {"pass", "acceptable with notes"}:
            continue
        if any(value.startswith("blocking") for value in normalized):
            continue
        if all(value == "pass" or value.startswith("acceptable with ") for value in normalized):
            matches.append(relative)
    return sorted(set(matches))


def _artifact_manifest(repo: Path, paths: list[str]) -> list[dict[str, Any]]:
    manifest: list[dict[str, Any]] = []
    for relative in paths:
        path = _repo_path(repo, relative)
        if not path.is_file():
            raise CompletionError(f"completion artifact is missing: {relative}")
        manifest.append({"path": _safe_relative(relative), "sha256": _sha256_file(path)})
    return manifest


def _hash_bound_review_refs(repo: Path, manifest: list[dict[str, Any]], review_refs: list[str]) -> set[str]:
    """Return legacy-parse refs only when their current bytes match the receipt manifest."""

    by_path: dict[str, str] = {}
    for item in manifest:
        if not isinstance(item, dict):
            raise CompletionError("completion artifact manifest contains an invalid entry")
        path_value = item.get("path")
        digest = item.get("sha256")
        if not isinstance(path_value, str) or not isinstance(digest, str):
            raise CompletionError("completion artifact manifest entry lacks path or sha256")
        path = _safe_relative(path_value)
        if path in by_path:
            raise CompletionError(f"completion artifact manifest repeats path: {path}")
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise CompletionError(f"completion artifact manifest has an invalid digest: {path}")
        by_path[path] = digest

    legacy_refs: set[str] = set()
    for value in review_refs:
        relative = _safe_relative(str(value))
        expected = by_path.get(relative)
        if expected is None:
            continue
        _receipt_evidence_path(repo, relative, expected)
        legacy_refs.add(relative)
    return legacy_refs


def _normalized_scorecard(text: str) -> str:
    lines = [line for line in text.replace("\r\n", "\n").splitlines() if not line.startswith("updated:")]
    return "\n".join(lines).rstrip() + "\n"


def _scorecard_text(registry_path: Path, registry: dict[str, Any], repo: Path) -> str:
    rows = scorecard._build_rows(registry.get("entries", []))
    rendered = scorecard._render_markdown(registry_path, rows, repo)
    # Markdownlint MD047 requires one final newline.  Keep generated scorecards
    # stable even when the renderer returns a non-terminated string.
    return rendered.rstrip("\r\n") + "\n"


def _remove_registry_entry_text(text: str, registry_id: str) -> str:
    """Remove one two-space registry row without reserializing the registry."""
    lines = text.replace("\r\n", "\n").splitlines(keepends=True)
    marker = f"  - id: {registry_id}"
    start = next((index for index, line in enumerate(lines) if line.rstrip("\n") == marker), None)
    if start is None:
        raise CompletionError(f"registry entry not found in source text: {registry_id}")
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if lines[index].startswith("  - id: ") or (
            lines[index].strip() and not lines[index].startswith((" ", "#"))
        ):
            end = index
            break
    while end > start and not lines[end - 1].strip():
        end -= 1
    replacement = lines[:start] + lines[end:]
    return "".join(replacement)


def _marker(
    *,
    registry_id: str,
    run_id: str,
    status: str,
    exit_code: int,
    scope_sha256: str,
    artifact_sha256: str | None,
    completion_workbook: str | None,
    completion_state: str | None,
    actor: str,
    scorecard_source_sha256: str,
    provenance_refs: list[str],
    review_refs: list[str],
    review_provenance: str,
) -> str:
    payload = {
        "future_work_completion": {
            "registry_id": registry_id,
            "run_id": run_id,
            "status": status,
            "exit_code": exit_code,
            "scope_sha256": scope_sha256,
            "completion_artifact_sha256": artifact_sha256,
            "completion_workbook": completion_workbook,
            "completion_state": completion_state,
            "actor": actor,
            "scorecard_source_sha256": scorecard_source_sha256,
            "evidence_refs": provenance_refs,
            "review_refs": review_refs,
            "review_provenance": review_provenance,
        }
    }
    body = yaml.safe_dump(payload, sort_keys=False, allow_unicode=False)
    return (
        f"\n\n### Future-work completion receipt: {run_id}\n\n"
        "```yaml\n"
        f"{body}"
        "```\n"
    )


def _receipt_digest(receipt: dict[str, Any]) -> str:
    payload = dict(receipt)
    payload.pop("receipt_sha256", None)
    return _sha256(_canonical(payload))


def _validate_receipt_contract(receipt: dict[str, Any]) -> None:
    try:
        packet_builder.validate_contract(receipt, RECEIPT_SCHEMA_PATH, "receipt")
    except packet_builder.PacketError as exc:
        raise CompletionError(str(exc)) from exc


def _write(path: Path, text: str) -> None:
    _atomic_write(path, text.encode("utf-8"))


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _write_exclusive(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())


def _restore_target(path: Path, existed: bool, data: bytes) -> None:
    if existed:
        _atomic_write(path, data)
    elif path.exists():
        path.unlink()


def _cleanup_transaction(receipt_dir: Path) -> None:
    for name in ("transaction_journal.yaml", "registry.before", "run_log.before", "scorecard.before"):
        candidate = receipt_dir / name
        if candidate.exists():
            candidate.unlink()


def _configured_packet_root(repo: Path) -> Path:
    routing_path = repo / "00_Admin" / "configs" / "context_routing.yaml"
    if not routing_path.is_file():
        raise CompletionError("context_routing.yaml is required when packet_root is omitted")
    routing = _load_mapping(routing_path)
    contract = routing.get("closeout_packet")
    if not isinstance(contract, dict) or not isinstance(contract.get("packet_root"), str):
        raise CompletionError("context_routing.yaml is missing closeout_packet.packet_root")
    return _contained_path(repo, Path(contract["packet_root"]), "configured packet root")


def _existing_journals(packet_root: Path, repo: Path) -> list[Path]:
    if not packet_root.exists():
        return []
    journals: list[Path] = []
    for candidate in packet_root.rglob("transaction_journal.yaml"):
        if candidate.is_file():
            journals.append(_contained_path(repo, candidate, "transaction journal"))
    return sorted(journals)


def recover_journal(
    repo: Path,
    journal_path: Path,
    *,
    registry_path: Path,
    run_log_path: Path,
    scorecard_path: Path,
    packet_root: Path,
) -> None:
    """Restore only the explicitly selected transaction targets after full validation."""
    repo = repo.resolve()
    journal = _contained_path(repo, journal_path, "transaction journal")
    data = _load_mapping(journal)
    run_id = data.get("run_id")
    try:
        parsed_id = uuid.UUID(str(run_id))
    except ValueError as exc:
        raise CompletionError("invalid journal run_id") from exc
    if not isinstance(run_id, str) or str(parsed_id) != run_id.lower() or parsed_id.version != 4:
        raise CompletionError("journal run_id must be a canonical UUIDv4")
    root = _contained_path(repo, packet_root, "packet root")
    expected_dir = root / repo.name / run_id
    if journal != expected_dir / "transaction_journal.yaml":
        raise CompletionError("journal is outside the selected transaction directory")
    if data.get("version") != "0.2.0" or data.get("phase") != "prepared":
        raise CompletionError("unsupported transaction journal")
    if (journal.parent / "future_work_completion.yaml").exists():
        raise CompletionError(
            "transaction journal has a completion receipt; preserve both for manual evidence reconciliation"
        )
    expected = {
        name: _contained_path(repo, path, name)
        for name, path in (
            ("registry", registry_path),
            ("run_log", run_log_path),
            ("scorecard", scorecard_path),
        )
    }
    if len(set(expected.values())) != len(expected):
        raise CompletionError("transaction targets must be distinct")
    if any(path.is_relative_to(journal.parent) for path in expected.values()):
        raise CompletionError("transaction targets cannot be inside the journal directory")
    targets = data.get("targets")
    if not isinstance(targets, list) or len(targets) != len(expected):
        raise CompletionError("transaction journal must contain all three targets")
    restores: list[tuple[Path, bool, bytes]] = []
    seen: set[str] = set()
    for target in targets:
        if not isinstance(target, dict):
            raise CompletionError("transaction journal target must be a mapping")
        name = target.get("name")
        if not isinstance(name, str) or name not in expected or name in seen:
            raise CompletionError("unknown or duplicate journal target")
        seen.add(name)
        if not isinstance(target.get("path"), str) or not isinstance(target.get("backup"), str):
            raise CompletionError("journal target paths must be strings")
        destination = _contained_path(repo, Path(target["path"]), "journal target")
        backup = _contained_path(repo, Path(target["backup"]), "journal backup")
        if destination != expected[name] or backup != journal.parent / f"{name}.before":
            raise CompletionError("journal target or backup does not match the selected transaction")
        existed = target.get("existed")
        if not isinstance(existed, bool):
            raise CompletionError("journal target existed flag must be boolean")
        original = b""
        if existed:
            if not backup.is_file():
                raise CompletionError(f"journal backup is missing: {backup}")
            original = backup.read_bytes()
            if _sha256(original) != target.get("sha256"):
                raise CompletionError(f"journal backup is hash-mismatched: {backup}")
        elif target.get("sha256") is not None:
            raise CompletionError("absent journal target must not have a backup digest")
        after = target.get("after_sha256")
        if "after_sha256" not in target or (
            after is not None and (not isinstance(after, str) or not re.fullmatch(r"[0-9a-f]{64}", after))
        ):
            raise CompletionError("journal target lacks a valid expected result digest")
        if destination.exists() and not destination.is_file():
            raise CompletionError(f"journal target is not a regular file: {destination}")
        current = _sha256(destination.read_bytes()) if destination.exists() else None
        before = target.get("sha256") if existed else None
        if current not in {before, after}:
            raise CompletionError(f"journal target changed after the transaction: {destination}")
        restores.append((destination, existed, original))
    for destination, existed, original in restores:
        _restore_target(destination, existed, original)
    _cleanup_transaction(journal.parent)
    journal.parent.rmdir()

def _prepare_transaction(
    receipt_dir: Path,
    targets: list[tuple[str, Path, bool, bytes]],
    run_id: str,
    after: dict[str, str | None],
) -> Path:
    if set(after) != {name for name, _path, _existed, _data in targets}:
        raise CompletionError("expected result digests must cover every transaction target")
    receipt_dir.mkdir(parents=True, exist_ok=False)
    backups: list[dict[str, Any]] = []
    for name, path, existed, data in targets:
        backup = receipt_dir / f"{name}.before"
        if existed:
            _atomic_write(backup, data)
        backups.append(
            {
                "name": name,
                "path": str(path),
                "existed": existed,
                "sha256": _sha256(data) if existed else None,
                "after_sha256": after[name],
                "backup": str(backup),
            }
        )
    journal = receipt_dir / "transaction_journal.yaml"
    _atomic_write(
        journal,
        yaml.safe_dump(
            {"version": "0.2.0", "run_id": run_id, "phase": "prepared", "targets": backups},
            sort_keys=False,
            allow_unicode=False,
        ).encode("utf-8"),
    )
    return journal


def complete(
    *,
    repo: Path,
    registry_path: Path,
    run_log_path: Path,
    scorecard_path: Path,
    registry_id: str,
    completion_workbook: str,
    artifacts: list[str],
    status: str,
    exit_code: int,
    actor: str,
    run_id: str | None = None,
    provenance_refs: list[str] | None = None,
    review_provenance: str = "independent",
    packet_root: Path | None = None,
) -> Path:
    if status not in {"success", "failed", "pending", "stale"}:
        raise CompletionError(f"unsupported status: {status}")
    if review_provenance not in {"independent", "relay"}:
        raise CompletionError("review_provenance must be independent or relay")
    run_id = run_id or str(uuid.uuid4())
    try:
        parsed_run_id = uuid.UUID(run_id)
    except ValueError as exc:
        raise CompletionError("run_id must be UUIDv4-compatible") from exc
    if str(parsed_run_id) != run_id.lower() or parsed_run_id.version != 4:
        raise CompletionError("run_id must be a canonical UUIDv4")
    if not actor.strip() or "\n" in actor or "\r" in actor:
        raise CompletionError("actor must be a non-empty single-line value")
    repo = repo.resolve()
    registry_path = _contained_path(repo, registry_path, "registry")
    run_log_path = _contained_path(repo, run_log_path, "run log")
    scorecard_path = _contained_path(repo, scorecard_path, "scorecard")
    effective_packet_root = (
        _contained_path(repo, packet_root, "packet root")
        if packet_root
        else _configured_packet_root(repo)
    )
    journals = _existing_journals(effective_packet_root, repo)
    if journals:
        raise CompletionError(f"unfinished completion journal requires recovery: {journals[0]}")
    registry = _read_registry(registry_path)
    entry = _entry_for(registry, registry_id)
    completion_workbook = _safe_relative(completion_workbook)
    artifacts = sorted({_safe_relative(path) for path in (artifacts or [completion_workbook])})
    refs = sorted(set(provenance_refs or []))
    scope_sha256 = _sha256(_canonical(entry))
    workbook_path = _repo_path(repo, completion_workbook)
    artifact_manifest: list[dict[str, Any]] = []
    completion_state: str | None = None
    if status == "success":
        head_entry = _head_registry_entry(repo, registry_path, registry_id)
        head_proposed = head_entry.get("proposed_workbook")
        if not isinstance(head_proposed, str) or head_proposed != completion_workbook:
            raise CompletionError(
                "success requires the HEAD registry entry to bind proposed_workbook to the completion workbook"
            )
    review_refs = (
        _retained_nonblocking_reviews(repo, refs, completion_workbook, review_provenance, actor)
        if status == "success"
        else []
    )
    if status == "success":
        if exit_code != 0:
            raise CompletionError("success requires exit_code 0")
        if not review_refs:
            raise CompletionError("success requires a retained non-blocking crosscheck or review reference")
        completion_state = _workbook_receipt_state(workbook_path, entry, completion_workbook)
        if completion_state is None:
            raise CompletionError(
                "success requires a completion workbook with status: completed, or "
                "status: active plus execution_status: completed and "
                f"completion_state: {RECEIPT_READY_STATE}"
            )
        artifact_manifest = _artifact_manifest(repo, artifacts)
        if completion_workbook not in {item["path"] for item in artifact_manifest}:
            raise CompletionError("success artifact manifest must include the completion workbook")
    else:
        for relative in artifacts:
            candidate = _repo_path(repo, relative)
            if candidate.is_file():
                artifact_manifest.append({"path": relative, "sha256": _sha256_file(candidate)})
    artifact_sha256 = _sha256(_canonical(artifact_manifest)) if artifact_manifest else None
    started_at = datetime.now(timezone.utc)
    original_registry = registry_path.read_bytes()
    original_registry_text = original_registry.decode("utf-8")
    original_log_exists = run_log_path.exists()
    original_log = run_log_path.read_bytes() if original_log_exists else b""
    original_scorecard_exists = scorecard_path.exists()
    original_scorecard = scorecard_path.read_bytes() if original_scorecard_exists else b""
    original_scorecard_text = original_scorecard.decode("utf-8")
    if status == "success":
        next_registry_text = _remove_registry_entry_text(original_registry_text, registry_id)
        next_registry = yaml.safe_load(next_registry_text) or {}
        if not isinstance(next_registry, dict):
            raise CompletionError("registry after deletion is not a mapping")
        if next_registry.get("entries") is None:
            next_registry["entries"] = []
            next_registry_text = next_registry_text.replace("entries:\n", "entries: []\n", 1)
        next_scorecard = _scorecard_text(registry_path, next_registry, repo)
    else:
        next_registry_text = original_registry_text
        next_registry = registry
        next_scorecard = original_scorecard_text
    scorecard_source_sha256 = _sha256(_normalized_scorecard(next_scorecard).encode("utf-8"))
    marker = _marker(
        registry_id=registry_id,
        run_id=run_id,
        status=status,
        exit_code=exit_code,
        scope_sha256=scope_sha256,
        artifact_sha256=artifact_sha256,
        completion_workbook=completion_workbook,
        completion_state=completion_state,
        actor=actor,
        scorecard_source_sha256=scorecard_source_sha256,
        provenance_refs=refs,
        review_refs=review_refs,
        review_provenance=review_provenance,
    )
    marker_sha256 = _sha256(marker.replace("\r\n", "\n").encode("utf-8"))
    next_log = original_log.decode("utf-8").rstrip("\n") + marker
    run_log_id = f"future-work-completion:{run_id}"
    run_log_sha256 = _sha256(next_log.replace("\r\n", "\n").encode("utf-8"))
    completed_at = datetime.now(timezone.utc)
    receipt: dict[str, Any] = {
        "receipt_version": RECEIPT_VERSION,
        "registry_id": registry_id,
        "run_id": run_id,
        "status": status,
        "exit_code": exit_code,
        "scope_sha256": scope_sha256,
        "completion_artifact_sha256": artifact_sha256,
        "actor": actor,
        "started_at": started_at.isoformat(),
        "completed_at": completed_at.isoformat(),
        "completion_workbook": completion_workbook,
        "completion_state": completion_state,
        "run_log_id": run_log_id,
        "run_log_sha256": run_log_sha256,
        "run_log_marker_sha256": marker_sha256,
        "scorecard_source_sha256": scorecard_source_sha256,
        "provenance_refs": refs,
        "review_refs": review_refs,
        "review_provenance": review_provenance,
        "artifact_manifest": artifact_manifest,
        "registry_entry_sha256": scope_sha256,
        "registry_deleted": status == "success",
        "result": {
            "registry_entries_before": len(registry["entries"]),
            "registry_entries_after": len(next_registry["entries"]),
        },
    }
    receipt["receipt_sha256"] = _receipt_digest(receipt)
    receipt_dir = effective_packet_root / repo.name / run_id
    receipt_path = receipt_dir / "future_work_completion.yaml"
    journal_path = receipt_dir / "transaction_journal.yaml"
    if _has_reparse_component(receipt_dir, repo):
        raise CompletionError(f"receipt directory crosses a symlink/reparse point: {receipt_dir}")
    if receipt_path.exists():
        raise CompletionError(f"receipt already exists: {receipt_path}")
    if journal_path.exists():
        raise CompletionError(f"unfinished completion journal requires recovery: {journal_path}")
    if receipt_dir.exists():
        raise CompletionError(f"receipt directory already exists and requires recovery: {receipt_dir}")
    targets = [
        ("registry", registry_path, True, original_registry),
        ("run_log", run_log_path, original_log_exists, original_log),
        ("scorecard", scorecard_path, original_scorecard_exists, original_scorecard),
    ]
    transaction_owned = False
    try:
        after = {
            "registry": _sha256(next_registry_text.encode("utf-8")),
            "run_log": _sha256(next_log.encode("utf-8")),
            "scorecard": (
                _sha256(next_scorecard.encode("utf-8"))
                if status == "success" or original_scorecard_exists else None
            ),
        }
        _prepare_transaction(receipt_dir, targets, run_id, after)
        transaction_owned = True
        if status == "success":
            _write(registry_path, next_registry_text)
            _write(scorecard_path, next_scorecard)
        _write(run_log_path, next_log)
        actual_log = run_log_path.read_bytes()
        if status == "success":
            actual_registry = _load_mapping(registry_path)
            actual_scorecard = scorecard_path.read_text(encoding="utf-8")
            remaining_ids = {
                candidate.get("id")
                for candidate in actual_registry.get("entries", [])
                if isinstance(candidate, dict)
            }
            if registry_id in remaining_ids:
                raise CompletionError("registry entry survived successful completion")
            before_ids = {
                candidate.get("id")
                for candidate in registry.get("entries", [])
                if isinstance(candidate, dict)
            }
            if remaining_ids != before_ids - {registry_id}:
                raise CompletionError("successful completion changed an unrelated registry entry")
            persisted_registry = _read_registry(registry_path)
            independently_rendered = _scorecard_text(registry_path, persisted_registry, repo)
            if _normalized_scorecard(actual_scorecard) != _normalized_scorecard(independently_rendered):
                raise CompletionError("generated scorecard parity check failed")
        receipt["run_log_sha256"] = _sha256(actual_log)
        receipt["receipt_sha256"] = _receipt_digest(receipt)
        _validate_receipt_contract(receipt)
        _write_exclusive(receipt_path, yaml.safe_dump(receipt, sort_keys=False, allow_unicode=False))
    except Exception:
        if not transaction_owned:
            raise
        try:
            _restore_target(registry_path, True, original_registry)
            _restore_target(run_log_path, original_log_exists, original_log)
            _restore_target(scorecard_path, original_scorecard_exists, original_scorecard)
            if receipt_path.exists():
                receipt_path.unlink()
            _cleanup_transaction(receipt_dir)
            receipt_dir.rmdir()
        except OSError:
            # Preserve the journal when recovery itself fails; the next run
            # will park rather than mutate through an unknown partial state.
            raise
        raise
    _cleanup_transaction(receipt_dir)
    return receipt_path


def verify_receipt(
    *, repo: Path, receipt_path: Path, run_log_path: Path, registry_path: Path
) -> None:
    repo = repo.resolve()
    receipt_path = _contained_path(repo, receipt_path, "receipt")
    run_log_path = _contained_path(repo, run_log_path, "run log")
    registry_path = _contained_path(repo, registry_path, "registry")
    receipt = _load_mapping(receipt_path)
    _validate_receipt_contract(receipt)
    if _receipt_digest(receipt) != receipt.get("receipt_sha256"):
        raise CompletionError("receipt digest does not match its persisted content")
    log_text = run_log_path.read_text(encoding="utf-8")
    heading = f"### Future-work completion receipt: {receipt['run_id']}"
    start = log_text.find(f"\n\n{heading}\n")
    if start < 0:
        raise CompletionError("receipt marker is missing from the run log")
    fence_start = log_text.find("```yaml\n", start)
    fence_end = log_text.find("\n```\n", fence_start)
    if fence_start < 0 or fence_end < 0:
        raise CompletionError("receipt marker YAML fence is malformed")
    marker_end = fence_end + len("\n```\n")
    marker = log_text[start:marker_end]
    if _sha256(marker.replace("\r\n", "\n").encode("utf-8")) != receipt["run_log_marker_sha256"]:
        raise CompletionError("run-log marker hash does not match the receipt")
    marker_data = yaml.safe_load(log_text[fence_start + len("```yaml\n") : fence_end]) or {}
    marker_payload = marker_data.get("future_work_completion") if isinstance(marker_data, dict) else None
    if not isinstance(marker_payload, dict):
        raise CompletionError("run-log marker payload is not a mapping")
    for key in (
        "registry_id",
        "run_id",
        "status",
        "exit_code",
        "scope_sha256",
        "completion_artifact_sha256",
        "completion_workbook",
        "completion_state",
        "actor",
        "scorecard_source_sha256",
        "review_refs",
        "review_provenance",
    ):
        if marker_payload.get(key) != receipt.get(key):
            raise CompletionError(f"run-log marker does not bind receipt field: {key}")
    review_refs = receipt.get("review_refs", [])
    legacy_verdict_refs: set[str] = set()
    if receipt["status"] == "success":
        manifest = receipt.get("artifact_manifest")
        expected_artifact_hash = _sha256(_canonical(manifest)) if isinstance(manifest, list) else None
        if not manifest or expected_artifact_hash != receipt.get("completion_artifact_sha256"):
            raise CompletionError("successful receipt artifact manifest is incomplete or unbound")
        workbook = receipt.get("completion_workbook")
        manifest_paths = {item.get("path") for item in manifest if isinstance(item, dict)}
        if workbook not in manifest_paths:
            raise CompletionError("successful receipt artifact manifest omits the completion workbook")
        artifact_hashes = {item["path"]: item["sha256"] for item in manifest}
        # Archived artifacts must still match their original receipt binding.
        for relative, digest in artifact_hashes.items():
            if not _repo_path(repo, relative).is_file():
                _receipt_evidence_path(repo, relative, digest)
        legacy_verdict_refs = _hash_bound_review_refs(repo, manifest, review_refs)
        if _retained_nonblocking_reviews(
            repo,
            review_refs,
            workbook,
            receipt.get("review_provenance"),
            str(receipt.get("actor", "")),
            legacy_verdict_refs=legacy_verdict_refs,
            artifact_hashes=artifact_hashes,
        ) != sorted(set(review_refs)):
            raise CompletionError("successful receipt review evidence is missing or no longer non-blocking")
    registry = _read_registry(registry_path)
    ids = {entry.get("id") for entry in registry.get("entries", []) if isinstance(entry, dict)}
    if receipt["status"] == "success":
        if receipt["registry_id"] in ids:
            raise CompletionError("successful receipt does not match registry deletion")
    print(f"verified {receipt_path}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Record a future-work completion outcome.")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--recover", action="store_true")
    parser.add_argument("--receipt", default=None)
    parser.add_argument("--journal", default=None)
    parser.add_argument("--repo-root", default=".")
    parser.add_argument("--registry", default="00_Admin/backlog/future_work_registry.yaml")
    parser.add_argument("--run-log", default="00_Admin/logs/log_workbook_run.md")
    parser.add_argument("--scorecard", default="00_Admin/backlog/future_work_scorecard.md")
    parser.add_argument("--registry-id", default=None)
    parser.add_argument("--completion-workbook", default=None)
    parser.add_argument("--artifact", action="append", default=[])
    parser.add_argument("--status", choices=["success", "failed", "pending", "stale"], default=None)
    parser.add_argument("--exit-code", type=int, default=0)
    parser.add_argument("--actor", default=None)
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--provenance-ref", action="append", default=[])
    parser.add_argument("--review-provenance", choices=["independent", "relay"], default="independent")
    parser.add_argument("--packet-root", default=None)
    args = parser.parse_args()
    try:
        if args.recover:
            repo = Path(args.repo_root).resolve()
            packet_root = (
                _contained_path(repo, Path(args.packet_root), "packet root")
                if args.packet_root
                else _configured_packet_root(repo)
            )
            journals = _existing_journals(packet_root, repo)
            if args.journal:
                journals = [_contained_path(repo, Path(args.journal), "transaction journal")]
            if len(journals) != 1:
                raise CompletionError("--recover requires exactly one transaction journal or --journal")
            recover_journal(
                repo, journals[0],
                registry_path=Path(args.registry),
                run_log_path=Path(args.run_log),
                scorecard_path=Path(args.scorecard),
                packet_root=packet_root,
            )
            print(f"recovered {journals[0]}")
            return 0
        if args.verify:
            if not args.receipt:
                raise CompletionError("--verify requires --receipt")
            verify_receipt(
                repo=Path(args.repo_root),
                receipt_path=Path(args.receipt),
                run_log_path=Path(args.run_log),
                registry_path=Path(args.registry),
            )
            return 0
        if not args.registry_id or not args.completion_workbook or not args.status or not args.actor:
            raise CompletionError("completion requires registry id, workbook, status, and actor")
        receipt = complete(
            repo=Path(args.repo_root),
            registry_path=Path(args.registry),
            run_log_path=Path(args.run_log),
            scorecard_path=Path(args.scorecard),
            registry_id=args.registry_id,
            completion_workbook=args.completion_workbook,
            artifacts=args.artifact,
            status=args.status,
            exit_code=args.exit_code,
            actor=args.actor,
            run_id=args.run_id,
            provenance_refs=args.provenance_ref,
            review_provenance=args.review_provenance,
            packet_root=Path(args.packet_root) if args.packet_root else None,
        )
    except (OSError, CompletionError, ValueError, yaml.YAMLError) as exc:
        print(f"future-work-completion: {exc}", file=sys.stderr)
        return 2
    print(receipt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
