#!/usr/bin/env python
"""Run the HEAD copy of the closeout receipt validator from pre-commit."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

VALIDATOR = "00_Admin/scripts/validate_closeout_security_receipt.py"
POLICY = "00_Admin/configs/closeout_security_tiers.yaml"
TARGET_PATHS = "00_Admin/scripts/target_paths.py"
MIN_FORCED_T2_PREFIXES = (
    ".ai_ops/workflows/",
    "00_Admin/configs/",
    "00_Admin/policies/",
    "00_Admin/specs/",
    "01_Resources/templates/config/",
    ".githooks/",
)
FORCED_FILES = {"AGENTS.md", "CLAUDE.md", ".pre-commit-config.yaml", "SECURITY.md"}
SECURITY_FILES = {
    "00_Admin/scripts/closeout_security_prepass.py",
    "00_Admin/scripts/validate_closeout_security_receipt.py",
    "00_Admin/scripts/target_paths.py",
    "00_Admin/scripts/check_outside_writes.py",
    "00_Admin/scripts/hooks/guard_workspace_writes.py",
    "00_Admin/scripts/hooks/validate_closeout_security_head.py",
    "00_Admin/scripts/record_closeout_security_review.py",
    "00_Admin/scripts/emit_closeout_security_snapshot.py",
    "00_Admin/scripts/closeout_applicability.py",
    "00_Admin/scripts/validate_work_savepoint_receipt.py",
    "00_Admin/scripts/hooks/install_closeout_security_launcher.py",
    "00_Admin/scripts/hooks/trusted_closeout_security_launcher.py",
    "00_Admin/configs/closeout_security_tiers.yaml",
}


def head_text(repo: Path, path: str, revision: str | None = None) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), "show", f"{revision or os.environ.get('AI_OPS_TRUSTED_HEAD', 'HEAD')}:{path}"],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode:
        raise SystemExit(result.stderr.decode(errors="replace").strip())
    return result.stdout.decode("utf-8")


def head_bytes(repo: Path, path: str, revision: str | None = None) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(repo), "show", f"{revision or os.environ.get('AI_OPS_TRUSTED_HEAD', 'HEAD')}:{path}"],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode:
        raise SystemExit(result.stderr.decode(errors="replace").strip())
    return result.stdout


def head_target_path_tools(repo: Path, revision: str) -> dict:
    """Load path helpers only from the captured HEAD, including shim-only callers."""

    source = head_bytes(repo, TARGET_PATHS, revision)
    with tempfile.TemporaryDirectory(prefix="aiops-closeout-paths-") as directory:
        module_path = Path(directory) / "target_paths.py"
        module_path.write_bytes(source)
        try:
            return runpy.run_path(str(module_path))
        except (ImportError, OSError, SyntaxError, ValueError) as exc:
            raise SystemExit(f"closeout-security-hook: cannot load captured HEAD path helpers: {exc}") from exc


def receipt_header(path: Path) -> tuple[str, str] | None:
    text = path.read_text(encoding="utf-8")
    repo = re.search(r"^repo_root:\s*(.+)$", text, re.MULTILINE)
    head = re.search(r"^base_head:\s*([0-9a-f]{40})$", text, re.MULTILINE)
    return (repo.group(1).strip().strip('"\''), head.group(1)) if repo and head else None


def staged_paths(repo: Path, path_tools: dict) -> set[str]:
    result = subprocess.run(
        ["git", "-C", str(repo), "diff", "--cached", "--name-only", "-z", "--no-renames", "--"],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode:
        raise SystemExit(
            result.stderr.decode(errors="replace").strip() or "closeout-security-hook: cannot inspect staged paths"
        )
    try:
        parser = path_tools["parse_name_only_z"]
        return set(parser(result.stdout))
    except (KeyError, TypeError, ValueError) as exc:
        raise SystemExit(f"closeout-security-hook: invalid staged path listing or captured path helper: {exc}") from exc


def head_forced_t2(repo: Path, revision: str) -> tuple[set[str], tuple[str, ...]]:
    try:
        policy = yaml.load(head_text(repo, POLICY, revision), Loader=_UniqueKeyLoader) or {}
    except (SystemExit, ValueError, yaml.YAMLError) as exc:
        raise SystemExit(f"closeout-security-hook: cannot read captured HEAD policy: {exc}") from exc
    if not isinstance(policy, dict):
        raise SystemExit("closeout-security-hook: captured HEAD policy is not a mapping")
    files = policy.get("forced_t2_files")
    prefixes = policy.get("forced_t2_prefixes")
    if not isinstance(files, list) or not all(isinstance(value, str) and value for value in files):
        raise SystemExit("closeout-security-hook: captured HEAD policy forced_t2_files is invalid")
    if not isinstance(prefixes, list) or not all(isinstance(value, str) and value for value in prefixes):
        raise SystemExit("closeout-security-hook: captured HEAD policy forced_t2_prefixes is invalid")
    return set(files), tuple(prefixes)


def security_paths(paths: set[str], repo: Path, revision: str, path_tools: dict) -> set[str]:
    policy_files, policy_prefixes = head_forced_t2(repo, revision)
    protected_files = FORCED_FILES | SECURITY_FILES | policy_files
    protected_prefixes = policy_prefixes + MIN_FORCED_T2_PREFIXES
    try:
        is_protected = path_tools["path_is_protected"]
        return {
            path
            for path in paths
            if is_protected(path, protected_files, protected_prefixes)
        }
    except (KeyError, TypeError) as exc:
        raise SystemExit(f"closeout-security-hook: captured HEAD path helper is invalid: {exc}") from exc


def trusted_validator_present(repo: Path, revision: str | None = None) -> bool:
    return subprocess.run(
        [
            "git", "-C", str(repo), "cat-file", "-e",
            f"{revision or os.environ.get('AI_OPS_TRUSTED_HEAD', 'HEAD')}:{VALIDATOR}",
        ],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ).returncode == 0


class _UniqueKeyLoader(yaml.SafeLoader):
    """Reject duplicate YAML keys instead of silently accepting the last one."""


def _construct_unique_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False) -> dict:
    mapping: dict = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ValueError(f"duplicate YAML key: {key}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


def _policy_versions(text: str) -> tuple[str, str] | None:
    try:
        policy = yaml.load(text, Loader=_UniqueKeyLoader) or {}
    except (ValueError, yaml.YAMLError):
        return None
    if not isinstance(policy, dict):
        return None
    version = policy.get("version")
    ruleset = policy.get("ruleset_version")
    if not isinstance(version, str) or not isinstance(ruleset, str):
        return None
    return version.strip(), ruleset.strip()


def _version_key(value: str) -> tuple[int, ...] | None:
    parts = value.split(".")
    if not parts or any(not part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def staged_policy_state(repo: Path, paths: set[str], revision: str | None = None) -> str:
    """Classify a staged canonical policy change against immutable HEAD bytes."""

    if POLICY not in paths:
        return "unchanged"
    staged_result = subprocess.run(
        ["git", "-C", str(repo), "show", f":{POLICY}"],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if staged_result.returncode:
        return "invalid"
    try:
        head_raw = head_bytes(repo, POLICY, revision)
        staged_versions = _policy_versions(staged_result.stdout.decode("utf-8"))
        head_versions = _policy_versions(head_raw.decode("utf-8"))
    except SystemExit:
        return "missing-baseline"
    except UnicodeDecodeError:
        return "invalid"
    if staged_versions is None or head_versions is None:
        return "invalid"
    if staged_result.stdout == head_raw:
        return "unchanged"
    if staged_versions == head_versions:
        return "invalid"
    staged_keys = tuple(_version_key(value) for value in staged_versions)
    head_keys = tuple(_version_key(value) for value in head_versions)
    if any(value is None for value in staged_keys + head_keys):
        return "invalid"
    if any(staged_key < head_key for staged_key, head_key in zip(staged_keys, head_keys, strict=True)):
        return "downgrade"
    return "upgrade"


def _run_validator(
    repo: Path,
    receipt: Path,
    *,
    commit_msg_file: Path | None = None,
    first_landing: bool = False,
    trusted_head: str | None = None,
) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        validator = Path(tmp) / "validate_closeout_security_receipt.py"
        validator.write_text(head_text(repo, VALIDATOR, trusted_head), encoding="utf-8")
        target_paths = Path(tmp) / "target_paths.py"
        target_paths.write_text(head_text(repo, "00_Admin/scripts/target_paths.py", trusted_head), encoding="utf-8")
        command = [
            sys.executable,
            "-I",
            str(validator),
            "--repo-root",
            str(repo),
            "--receipt",
            str(receipt),
            "--gate",
            "--staged",
        ]
        if first_landing:
            command.extend(["--first-landing", "--config", str(repo / POLICY)])
        elif commit_msg_file:
            command.extend(["--commit-msg-file", str(commit_msg_file)])
        child_env = os.environ.copy()
        if trusted_head:
            child_env["AI_OPS_TRUSTED_HEAD"] = trusted_head
        return subprocess.run(command, check=False, env=child_env).returncode


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument(
        "--first-landing-receipt",
        type=Path,
        default=None,
    )
    parser.add_argument("--staged", action="store_true")
    parser.add_argument("--commit-msg-file", type=Path)
    args = parser.parse_args()
    repo = args.repo_root.resolve()
    actual_head = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    trusted_head = os.environ.get("AI_OPS_TRUSTED_HEAD")
    if trusted_head and (not re.fullmatch(r"[0-9a-f]{40}", trusted_head) or trusted_head != actual_head):
        print("closeout-security-hook: captured trusted HEAD no longer matches the repository", file=sys.stderr)
        return 1
    trusted_head = trusted_head or actual_head
    receipt = (repo / args.receipt).resolve() if not args.receipt.is_absolute() else args.receipt.resolve()
    path_tools = head_target_path_tools(repo, trusted_head)
    paths = staged_paths(repo, path_tools)
    protected = security_paths(paths, repo, trusted_head, path_tools)
    trusted = trusted_validator_present(repo, trusted_head)
    if protected and not trusted:
        print(
            "closeout-security-hook: protected paths are blocked because HEAD has no trusted validator; "
            "use the explicit trusted bootstrap installation route",
            file=sys.stderr,
        )
        return 1
    policy_state = staged_policy_state(repo, paths, trusted_head)
    if policy_state in {"invalid", "missing-baseline"}:
        print(
            "closeout-security-hook: staged canonical policy has no valid HEAD-bound version baseline",
            file=sys.stderr,
        )
        return 1
    if policy_state == "downgrade":
        print("closeout-security-hook: staged closeout-security policy downgrade is blocked", file=sys.stderr)
        return 1
    if policy_state not in {"unchanged", "upgrade"}:
        print(f"closeout-security-hook: unknown policy state is blocked: {policy_state!r}", file=sys.stderr)
        return 1
    if policy_state == "upgrade":
        if not trusted:
            print(
                "closeout-security-hook: first landing requires the HEAD validator; none is present",
                file=sys.stderr,
            )
            return 1
        cli_receipt = args.first_landing_receipt
        env_value = os.environ.get("AI_OPS_FIRST_LANDING_RECEIPT")
        env_receipt = Path(env_value) if env_value else None
        default_receipt = Path(".ai_ops/local/closeout_security/first_landing.yaml")
        cli_resolved = None
        if cli_receipt:
            cli_resolved = (cli_receipt if cli_receipt.is_absolute() else repo / cli_receipt).resolve()
        env_resolved = None
        if env_receipt:
            env_resolved = (env_receipt if env_receipt.is_absolute() else repo / env_receipt).resolve()
        if cli_resolved and env_resolved and cli_resolved != env_resolved:
            print("closeout-security-hook: CLI and environment first-landing receipts conflict", file=sys.stderr)
            return 1
        first_landing_receipt = cli_resolved or env_resolved or (repo / default_receipt).resolve()
        if first_landing_receipt.resolve() == receipt.resolve():
            print(
                "closeout-security-hook: first-landing receipt aliases the ordinary closeout receipt",
                file=sys.stderr,
            )
            return 1
        if not first_landing_receipt.exists():
            print(
                "closeout-security-hook: first-landing receipt is missing",
                file=sys.stderr,
            )
            return 1
        receipt_sha256 = hashlib.sha256(first_landing_receipt.read_bytes()).hexdigest()
        print(f"closeout-security-hook: first-landing receipt={first_landing_receipt} sha256={receipt_sha256}")
        return _run_validator(repo, first_landing_receipt, first_landing=True, trusted_head=trusted_head)
    has_trailer = False
    if args.commit_msg_file:
        message = args.commit_msg_file.read_text(encoding="utf-8")
        matches = [line.strip() for line in message.splitlines() if line.strip().startswith("Closeout-Security:")]
        if not matches:
            if protected and trusted:
                print(
                    "closeout-security-hook: staged security-governed paths require "
                    "a Closeout-Security trailer",
                    file=sys.stderr,
                )
                return 1
            print("closeout-security-hook: no trailer; ordinary commit is unchanged")
            return 0
        has_trailer = True
    if not receipt.exists():
        if has_trailer:
            print("closeout-security-hook: trailer present but receipt is missing", file=sys.stderr)
            return 1
        if protected and trusted:
            print(
                "closeout-security-hook: staged security-governed paths require a current receipt",
                file=sys.stderr,
            )
            return 1
        print("closeout-security-hook: no receipt; ordinary commit is unchanged")
        return 0
    header = receipt_header(receipt)
    current_head = trusted_head
    if not has_trailer and (not header or header != (str(repo), current_head)):
        if protected and trusted:
            print(
                "closeout-security-hook: staged security-governed paths require a current receipt",
                file=sys.stderr,
            )
            return 1
        print("closeout-security-hook: receipt is for another repo or HEAD; ordinary commit is unchanged")
        return 0
    return _run_validator(repo, receipt, commit_msg_file=args.commit_msg_file, trusted_head=trusted_head)


if __name__ == "__main__":
    raise SystemExit(main())
