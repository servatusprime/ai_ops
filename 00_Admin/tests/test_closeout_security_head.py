"""Scratch-repository tests for the HEAD-bound closeout hook."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[2]
HOOK_SOURCE = ROOT / "00_Admin/scripts/hooks/validate_closeout_security_head.py"
POLICY_SOURCE = ROOT / "00_Admin/configs/closeout_security_tiers.yaml"
PREPASS_SOURCE = ROOT / "00_Admin/scripts/closeout_security_prepass.py"
VALIDATOR_SOURCE = ROOT / "00_Admin/scripts/validate_closeout_security_receipt.py"
TARGET_PATHS_SOURCE = ROOT / "00_Admin/scripts/target_paths.py"


class CloseoutSecurityHeadTests(unittest.TestCase):
    def _git(self, repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            check=check,
            capture_output=True,
            text=True,
        )

    def _fixture(self) -> tuple[tempfile.TemporaryDirectory[str], Path, Path, Path]:
        temp_dir = tempfile.TemporaryDirectory()
        repo = Path(temp_dir.name)
        policy = repo / "00_Admin/configs/closeout_security_tiers.yaml"
        validator = repo / "00_Admin/scripts/validate_closeout_security_receipt.py"
        target_paths = repo / "00_Admin/scripts/target_paths.py"
        hook = repo / "00_Admin/scripts/hooks/validate_closeout_security_head.py"
        policy.parent.mkdir(parents=True)
        validator.parent.mkdir(parents=True)
        hook.parent.mkdir(parents=True)
        shutil.copyfile(TARGET_PATHS_SOURCE, target_paths)
        policy.write_text(
            'version: "1.0.0"\nruleset_version: "1.0.0"\n'
            'forced_t2_prefixes:\n  - "custom-head-prefix/"\n'
            'forced_t2_files:\n  - "00_Admin/scripts/target_paths.py"\n'
            '  - "custom-head-only.txt"\n',
            encoding="utf-8",
        )
        validator.write_text(
            """from pathlib import Path
import sys
import yaml
args = sys.argv[1:]
if '--first-landing' not in args:
    raise SystemExit(2)
receipt = Path(args[args.index('--receipt') + 1])
config = Path(args[args.index('--config') + 1])
try:
    data = yaml.safe_load(config.read_text(encoding='utf-8')) or {}
    receipt_data = yaml.safe_load(receipt.read_text(encoding='utf-8')) or {}
except Exception:
    raise SystemExit(1)
valid = (
    receipt.is_file()
    and config.is_file()
    and '00_Admin/scripts/target_paths.py' in data.get('forced_t2_files', [])
    and receipt_data.get('first_landing') is True
    and receipt_data.get('repo_root') == str(Path(args[args.index('--repo-root') + 1]).resolve())
)
raise SystemExit(0 if valid else 1)
""",
            encoding="utf-8",
        )
        shutil.copyfile(HOOK_SOURCE, hook)
        self._git(repo, "init", "--quiet")
        self._git(repo, "config", "user.name", "Closeout Hook Tests")
        self._git(repo, "config", "user.email", "tests@example.invalid")
        self._git(repo, "add", ".")
        self._git(repo, "commit", "--quiet", "-m", "baseline")
        return temp_dir, repo, policy, hook

    def _stage_policy(self, repo: Path, policy: Path, version: str, ruleset_version: str | None = None) -> None:
        ruleset_version = ruleset_version or version
        policy.write_text(
            f'version: "{version}"\nruleset_version: "{ruleset_version}"\n'
            'forced_t2_prefixes:\n  - "custom-head-prefix/"\n'
            'forced_t2_files:\n  - "00_Admin/scripts/target_paths.py"\n',
            encoding="utf-8",
        )
        gate_file = repo / "00_Admin/scripts/closeout_security_prepass.py"
        gate_file.parent.mkdir(parents=True, exist_ok=True)
        gate_file.write_text("changed gate code\n", encoding="utf-8")
        self._git(repo, "add", "--", str(policy.relative_to(repo)), str(gate_file.relative_to(repo)))

    def _real_fixture(self) -> tuple[tempfile.TemporaryDirectory[str], Path, Path, Path]:
        temp_dir = tempfile.TemporaryDirectory()
        repo = Path(temp_dir.name)
        for relative, source in (
            ("00_Admin/configs/closeout_security_tiers.yaml", POLICY_SOURCE),
            ("00_Admin/scripts/closeout_security_prepass.py", PREPASS_SOURCE),
            ("00_Admin/scripts/validate_closeout_security_receipt.py", VALIDATOR_SOURCE),
            ("00_Admin/scripts/target_paths.py", TARGET_PATHS_SOURCE),
            ("00_Admin/scripts/hooks/validate_closeout_security_head.py", HOOK_SOURCE),
        ):
            destination = repo / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
        policy_path = repo / "00_Admin/configs/closeout_security_tiers.yaml"
        policy_lines = policy_path.read_text(encoding="utf-8").splitlines()
        policy_lines = [
            'version: "0.8.0"' if line.startswith("version:") else
            'ruleset_version: "0.8.0"' if line.startswith("ruleset_version:") else line
            for line in policy_lines
        ]
        policy_path.write_text("\n".join(policy_lines) + "\n", encoding="utf-8")
        (repo / "changed.txt").write_text("baseline\n", encoding="utf-8")
        self._git(repo, "init", "--quiet")
        self._git(repo, "config", "user.name", "Closeout Hook Tests")
        self._git(repo, "config", "user.email", "tests@example.invalid")
        self._git(repo, "add", ".")
        self._git(repo, "commit", "--quiet", "-m", "baseline")
        return (
            temp_dir,
            repo,
            repo / "00_Admin/configs/closeout_security_tiers.yaml",
            repo / "00_Admin/scripts/hooks/validate_closeout_security_head.py",
        )

    def _run_hook(
        self,
        repo: Path,
        receipt: Path,
        first_landing_receipt: Path,
        *,
        env: dict[str, str] | None = None,
        include_cli_receipt: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        command = [
            sys.executable,
            str(repo / "00_Admin/scripts/hooks/validate_closeout_security_head.py"),
            "--repo-root",
            str(repo),
            "--receipt",
            str(receipt),
        ]
        if include_cli_receipt:
            command.extend(["--first-landing-receipt", str(first_landing_receipt)])
        command.append("--staged")
        child_env = os.environ.copy()
        child_env.pop("AI_OPS_FIRST_LANDING_RECEIPT", None)
        if env:
            child_env.update(env)
        return subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            env=child_env,
        )

    def test_one_file_head_shim_ignores_untrusted_hook_environment_flags(self) -> None:
        temp_dir, repo, _policy, _hook = self._fixture()
        try:
            protected = repo / "custom-head-only.txt"
            protected.write_text("protected staged path\n", encoding="utf-8")
            self._git(repo, "add", "custom-head-only.txt")
            shim_dir = repo / "shim"
            shim_dir.mkdir()
            shim = shim_dir / "validate_closeout_security_head.py"
            shutil.copyfile(HOOK_SOURCE, shim)
            env = os.environ.copy()
            for key in ("AI_OPS_CLOSEOUT_HOOK_ACTIVE", "AI_OPS_TRUSTED_HOOK", "AI_OPS_TRUSTED_HEAD"):
                env.pop(key, None)
            env["AI_OPS_CLOSEOUT_HOOK_ACTIVE"] = "1"
            env["AI_OPS_TRUSTED_HOOK"] = "1"

            result = subprocess.run(
                [
                    sys.executable, "-I", str(shim),
                    "--repo-root", str(repo),
                    "--receipt", str(repo / ".ai_ops/local/closeout_security/latest.yaml"),
                    "--staged",
                ],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )

            self.assertNotEqual(0, result.returncode)
            self.assertIn("staged security-governed paths require a current receipt", result.stderr)
            self.assertNotIn("No module named 'target_paths'", result.stderr)
        finally:
            temp_dir.cleanup()

    def _prepare_unreviewed_real_first_landing(
        self, repo: Path, policy: Path
    ) -> Path:
        candidate = yaml.safe_load(policy.read_text(encoding="utf-8"))
        candidate["version"] = "0.9.0"
        candidate["ruleset_version"] = "0.9.0"
        policy.write_text(yaml.safe_dump(candidate, sort_keys=False), encoding="utf-8")
        changed = repo / "changed.txt"
        changed.write_text("changed for first landing\n", encoding="utf-8")
        self._git(repo, "add", "00_Admin/configs/closeout_security_tiers.yaml", "changed.txt")
        receipt = repo / ".ai_ops/local/closeout_security/first_landing.yaml"
        packet = repo / ".ai_ops/local/closeout_security/first_landing_packet.md"
        result = subprocess.run(
            [
                sys.executable,
                str(repo / "00_Admin/scripts/closeout_security_prepass.py"),
                "--repo-root", str(repo), "--source", "staged", "--first-landing",
                "--receipt-path", str(receipt), "--packet-path", str(packet),
                "00_Admin/configs/closeout_security_tiers.yaml", "changed.txt",
            ],
            check=False, capture_output=True, text=True,
        )
        if result.returncode:
            raise AssertionError(result.stderr or result.stdout)
        return receipt

    def _run_real_validator(
        self, repo: Path, receipt: Path, policy: Path
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                str(repo / "00_Admin/scripts/validate_closeout_security_receipt.py"),
                "--repo-root", str(repo), "--receipt", str(receipt),
                "--gate", "--staged", "--first-landing", "--config", str(policy),
            ],
            check=False, capture_output=True, text=True,
        )

    def test_policy_bump_with_gate_edit_and_no_receipt_is_blocked(self) -> None:
        temp_dir, repo, policy, _hook = self._fixture()
        try:
            self._stage_policy(repo, policy, "1.1.0")
            result = self._run_hook(
                repo,
                repo / ".ai_ops/local/closeout_security/latest.yaml",
                repo / ".ai_ops/local/closeout_security/first_landing.yaml",
            )
            self.assertNotEqual(0, result.returncode)
            self.assertIn("first-landing receipt", result.stderr)
        finally:
            temp_dir.cleanup()

    def test_unknown_policy_state_fails_closed(self) -> None:
        temp_dir, repo, _policy, _hook = self._fixture()
        try:
            spec = importlib.util.spec_from_file_location("closeout_head_test", HOOK_SOURCE)
            self.assertIsNotNone(spec)
            self.assertIsNotNone(spec.loader)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            stderr = io.StringIO()
            with (
                mock.patch.object(module, "staged_policy_state", return_value="unexpected"),
                mock.patch.object(sys, "argv", ["hook", "--repo-root", str(repo), "--receipt", "missing.yaml"]),
                redirect_stderr(stderr),
            ):
                self.assertEqual(1, module.main())
            self.assertIn("unknown policy state", stderr.getvalue())
        finally:
            temp_dir.cleanup()

    def test_captured_head_policy_forced_file_and_prefix_require_receipt(self) -> None:
        temp_dir, repo, policy, _hook = self._fixture()
        try:
            policy.write_text(
                'version: "1.0.0"\nruleset_version: "1.0.0"\n'
                'forced_t2_prefixes: []\n'
                'forced_t2_files:\n  - "00_Admin/scripts/target_paths.py"\n',
                encoding="utf-8",
            )
            (repo / "custom-head-only.txt").write_text("declared file\n", encoding="utf-8")
            (repo / "custom-head-prefix/item.txt").parent.mkdir(parents=True)
            (repo / "custom-head-prefix/item.txt").write_text("declared prefix\n", encoding="utf-8")
            self._git(repo, "add", "custom-head-only.txt", "custom-head-prefix/item.txt")

            result = self._run_hook(
                repo,
                repo / ".ai_ops/local/closeout_security/latest.yaml",
                repo / ".ai_ops/local/closeout_security/first_landing.yaml",
            )

            self.assertNotEqual(0, result.returncode)
            self.assertIn("staged security-governed paths require a current receipt", result.stderr)
        finally:
            temp_dir.cleanup()

    def test_first_landing_cli_receipt_cannot_alias_latest_receipt(self) -> None:
        temp_dir, repo, policy, _hook = self._fixture()
        try:
            self._stage_policy(repo, policy, "1.1.0")
            latest = repo / ".ai_ops/local/closeout_security/latest.yaml"
            result = self._run_hook(repo, latest, latest)

            self.assertNotEqual(0, result.returncode)
            self.assertIn("aliases the ordinary closeout receipt", result.stderr)
        finally:
            temp_dir.cleanup()

    def test_first_landing_environment_receipt_cannot_alias_latest_receipt(self) -> None:
        temp_dir, repo, policy, _hook = self._fixture()
        try:
            self._stage_policy(repo, policy, "1.1.0")
            latest = repo / ".ai_ops/local/closeout_security/latest.yaml"
            result = self._run_hook(
                repo,
                latest,
                repo / ".ai_ops/local/closeout_security/first_landing.yaml",
                env={"AI_OPS_FIRST_LANDING_RECEIPT": str(latest)},
                include_cli_receipt=False,
            )

            self.assertNotEqual(0, result.returncode)
            self.assertIn("aliases the ordinary closeout receipt", result.stderr)
        finally:
            temp_dir.cleanup()

    def test_valid_first_landing_receipt_passes(self) -> None:
        temp_dir, repo, policy, _hook = self._fixture()
        try:
            self._stage_policy(repo, policy, "1.1.0")
            receipt = repo / ".ai_ops/local/closeout_security/first_landing.yaml"
            receipt.parent.mkdir(parents=True)
            receipt.write_text(
                yaml.safe_dump(
                    {"first_landing": True, "repo_root": str(repo.resolve())}, sort_keys=False
                ),
                encoding="utf-8",
            )
            result = self._run_hook(repo, repo / "missing.yaml", receipt)
            self.assertEqual(0, result.returncode, result.stderr)
        finally:
            temp_dir.cleanup()

    def test_cli_and_environment_first_landing_receipt_conflict_is_rejected(self) -> None:
        temp_dir, repo, policy, _hook = self._fixture()
        try:
            self._stage_policy(repo, policy, "1.1.0")
            cli_receipt = repo / "cli-receipt.yaml"
            env_receipt = repo / "env-receipt.yaml"
            receipt_data = {"first_landing": True, "repo_root": str(repo.resolve())}
            cli_receipt.write_text(yaml.safe_dump(receipt_data), encoding="utf-8")
            env_receipt.write_text(yaml.safe_dump(receipt_data), encoding="utf-8")
            result = self._run_hook(
                repo, repo / "missing.yaml", cli_receipt,
                env={"AI_OPS_FIRST_LANDING_RECEIPT": str(env_receipt)},
            )
            self.assertNotEqual(0, result.returncode)
            self.assertIn("CLI and environment first-landing receipts conflict", result.stderr)
        finally:
            temp_dir.cleanup()

    def test_environment_first_landing_receipt_is_used_without_cli_value(self) -> None:
        temp_dir, repo, policy, _hook = self._fixture()
        try:
            self._stage_policy(repo, policy, "1.1.0")
            receipt = repo / "alternate-receipt.yaml"
            receipt.write_text(
                yaml.safe_dump({"first_landing": True, "repo_root": str(repo.resolve())}),
                encoding="utf-8",
            )
            result = self._run_hook(
                repo, repo / "missing.yaml", receipt,
                env={"AI_OPS_FIRST_LANDING_RECEIPT": str(receipt)},
                include_cli_receipt=False,
            )
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn(str(receipt.resolve()), result.stdout)
            self.assertIn("sha256=", result.stdout)
        finally:
            temp_dir.cleanup()

    def test_policy_downgrade_is_blocked(self) -> None:
        temp_dir, repo, policy, _hook = self._fixture()
        try:
            self._stage_policy(repo, policy, "0.9.0")
            receipt = repo / ".ai_ops/local/closeout_security/first_landing.yaml"
            receipt.parent.mkdir(parents=True)
            receipt.write_text(
                yaml.safe_dump(
                    {"first_landing": True, "repo_root": str(repo.resolve())}, sort_keys=False
                ),
                encoding="utf-8",
            )
            result = self._run_hook(repo, repo / "missing.yaml", receipt)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("downgrade", result.stderr)
        finally:
            temp_dir.cleanup()

    def test_ruleset_downgrade_is_blocked_when_policy_version_increases(self) -> None:
        temp_dir, repo, policy, _hook = self._fixture()
        try:
            self._stage_policy(repo, policy, "1.1.0", "0.9.0")
            receipt = repo / ".ai_ops/local/closeout_security/first_landing.yaml"
            receipt.parent.mkdir(parents=True)
            receipt.write_text("valid first landing\n", encoding="utf-8")
            result = self._run_hook(repo, repo / "missing.yaml", receipt)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("downgrade", result.stderr)
        finally:
            temp_dir.cleanup()

    def test_duplicate_policy_keys_are_blocked(self) -> None:
        temp_dir, repo, policy, _hook = self._fixture()
        try:
            policy.write_text(
                'version: "1.1.0"\nversion: "0.1.0"\n'
                'ruleset_version: "1.1.0"\n'
                'forced_t2_files:\n  - "00_Admin/scripts/target_paths.py"\n',
                encoding="utf-8",
            )
            gate_file = repo / "00_Admin/scripts/closeout_security_prepass.py"
            gate_file.write_text("changed gate code\n", encoding="utf-8")
            self._git(repo, "add", "00_Admin/configs/closeout_security_tiers.yaml", str(gate_file.relative_to(repo)))
            receipt = repo / ".ai_ops/local/closeout_security/first_landing.yaml"
            receipt.parent.mkdir(parents=True)
            receipt.write_text("valid first landing\n", encoding="utf-8")
            result = self._run_hook(repo, repo / "missing.yaml", receipt)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("valid HEAD-bound version baseline", result.stderr)
        finally:
            temp_dir.cleanup()

    def test_non_ascii_and_case_alias_protected_paths_are_routed_to_gate(self) -> None:
        temp_dir, repo, _policy, _hook = self._fixture()
        try:
            paths = ["00_Admin/policies/ñ.md", ".GITHOOKS/pre-commit"]
            for relative in paths:
                path = repo / Path(relative)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("protected path probe\n", encoding="utf-8")
            self._git(repo, "add", "--", *paths)
            result = self._run_hook(
                repo, repo / ".ai_ops/local/closeout_security/latest.yaml",
                repo / ".ai_ops/local/closeout_security/first_landing.yaml",
            )
            self.assertNotEqual(0, result.returncode)
            self.assertIn("security-governed paths", result.stderr)
        finally:
            temp_dir.cleanup()

    def test_protected_paths_fail_closed_when_head_has_no_validator(self) -> None:
        temp_dir, repo, _policy, _hook = self._fixture()
        try:
            validator = repo / "00_Admin/scripts/validate_closeout_security_receipt.py"
            self._git(repo, "rm", "--cached", "--", "00_Admin/scripts/validate_closeout_security_receipt.py")
            validator.unlink()
            self._git(repo, "commit", "--quiet", "-m", "remove validator")
            target_paths = repo / "00_Admin/scripts/target_paths.py"
            target_paths.write_text(
                TARGET_PATHS_SOURCE.read_text(encoding="utf-8") + "\n# changed security surface\n",
                encoding="utf-8",
            )
            self._git(repo, "add", "--", "00_Admin/scripts/target_paths.py")
            result = self._run_hook(
                repo, repo / ".ai_ops/local/closeout_security/latest.yaml",
                repo / ".ai_ops/local/closeout_security/first_landing.yaml",
            )
            self.assertNotEqual(0, result.returncode)
            self.assertIn("HEAD has no trusted validator", result.stderr)
        finally:
            temp_dir.cleanup()

    def test_first_landing_prepass_uses_head_policy_for_tripwires_and_file_kind(self) -> None:
        temp_dir, repo, policy, _hook = self._real_fixture()
        try:
            candidate = yaml.safe_load(policy.read_text(encoding="utf-8"))
            candidate["version"] = "0.9.0"
            candidate["ruleset_version"] = "0.9.0"
            candidate["binary_extensions"] = [".md"]
            candidate["generated_prefixes"] = [""]
            candidate["additional_tripwires"] = []
            policy.write_text(yaml.safe_dump(candidate, sort_keys=False), encoding="utf-8")
            danger = repo / "danger.md"
            danger.write_text('subprocess.run(["echo"], shell=True)\n', encoding="utf-8")
            self._git(repo, "add", "00_Admin/configs/closeout_security_tiers.yaml", "danger.md")
            receipt = repo / ".ai_ops/local/closeout_security/first_landing.yaml"
            packet = repo / ".ai_ops/local/closeout_security/first_landing_packet.md"
            prepass = subprocess.run(
                [
                    sys.executable, str(repo / "00_Admin/scripts/closeout_security_prepass.py"),
                    "--repo-root", str(repo), "--source", "staged", "--first-landing",
                    "--receipt-path", str(receipt), "--packet-path", str(packet),
                    "00_Admin/configs/closeout_security_tiers.yaml", "danger.md",
                ],
                check=False, capture_output=True, text=True,
            )
            self.assertEqual(0, prepass.returncode, prepass.stderr)
            data = yaml.safe_load(receipt.read_text(encoding="utf-8"))
            rows = {row["path"]: row for row in data["rows"]}
            self.assertEqual("0.8.0", data["tiers_config_version"])
            self.assertEqual("text", rows["danger.md"]["file_kind"])
            self.assertEqual("candidate", rows["danger.md"]["prepass_status"])
            self.assertEqual(
                hashlib.sha256(policy.read_bytes()).hexdigest(),
                rows["00_Admin/configs/closeout_security_tiers.yaml"]["sha256"],
            )
        finally:
            temp_dir.cleanup()

    def test_real_validator_rejects_wrong_head_first_landing_receipt(self) -> None:
        temp_dir, repo, policy, _hook = self._real_fixture()
        try:
            receipt = self._prepare_unreviewed_real_first_landing(repo, policy)
            data = yaml.safe_load(receipt.read_text(encoding="utf-8"))
            data["base_head"] = "0" * 40
            data.pop("receipt_sha256", None)
            data["receipt_sha256"] = hashlib.sha256(
                yaml.safe_dump(data, sort_keys=True).encode("utf-8")
            ).hexdigest()
            receipt.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
            result = self._run_real_validator(repo, receipt, policy)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("receipt base_head does not match current HEAD", result.stderr)
        finally:
            temp_dir.cleanup()

    def test_real_validator_rejects_reused_first_landing_receipt_after_index_change(self) -> None:
        temp_dir, repo, policy, _hook = self._real_fixture()
        try:
            receipt = self._prepare_unreviewed_real_first_landing(repo, policy)
            extra = repo / "late-staged.md"
            extra.write_text("added after receipt creation\n", encoding="utf-8")
            self._git(repo, "add", "--", "late-staged.md")
            result = self._run_real_validator(repo, receipt, policy)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("scope_statuses do not match the live source status", result.stderr)
        finally:
            temp_dir.cleanup()

    def test_real_reviewer_read_receipt_passes_first_landing_gate(self) -> None:
        temp_dir, repo, policy, hook = self._real_fixture()
        try:
            policy_text = policy.read_text(encoding="utf-8")
            policy.write_text(
                policy_text.replace('version: "0.8.0"', 'version: "0.9.0"', 1).replace(
                    'ruleset_version: "0.8.0"', 'ruleset_version: "0.9.0"', 1
                ),
                encoding="utf-8",
            )
            (repo / "changed.txt").write_text("changed\n", encoding="utf-8")
            self._git(repo, "add", "00_Admin/configs/closeout_security_tiers.yaml", "changed.txt")
            receipt = repo / ".ai_ops/local/closeout_security/first_landing.yaml"
            packet = repo / ".ai_ops/local/closeout_security/first_landing_packet.md"
            prepass = subprocess.run(
                [
                    sys.executable,
                    str(repo / "00_Admin/scripts/closeout_security_prepass.py"),
                    "--repo-root", str(repo), "--source", "staged", "--first-landing",
                    "--receipt-path", str(receipt), "--packet-path", str(packet),
                    "00_Admin/configs/closeout_security_tiers.yaml", "changed.txt",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(0, prepass.returncode, prepass.stderr)
            data = yaml.safe_load(receipt.read_text(encoding="utf-8"))
            snapshot_rows = []
            candidate_dispositions = []
            for row in data["rows"]:
                row.update(
                    {
                        "coverage": "fully_reviewed",
                        "reviewer": "Primary",
                        "reviewer_model": "maximum",
                        "reviewer_runtime": "test",
                        "review_method": "full-file-plus-diff",
                        "disposition": "pass",
                    }
                )
                if row["prepass_status"] == "candidate":
                    row["finding_refs"] = row.get("finding_refs") or ["TEST-CANDIDATE"]
                    row["coverage_notes"] = (
                        str(row.get("coverage_notes", "")) + "; candidate_resolution=resolved"
                    ).lstrip("; ")
                    candidate_dispositions.append(
                        {
                            "path": row["path"],
                            "sha256": row["sha256"],
                            "resolution": "resolved",
                            "rationale": (
                                "The synthetic candidate was examined and the fixture "
                                "keeps the protected scan in force."
                            ),
                        }
                    )
                if row["tier"] == "T2":
                    row.update({"independent_pass": True, "independent_reviewer": "Sol"})
                    snapshot_rows.append(
                        {
                            "path": row["path"],
                            "sha256": row["sha256"],
                            "mode": row["mode"],
                            "reviewer": "Sol",
                            "disposition": "pass",
                        }
                    )
            snapshot = repo / ".ai_ops/local/closeout_security/first_landing_snapshot.yaml"
            snapshot.write_text(
                yaml.safe_dump(
                    {
                        "snapshot_version": "1.0.0",
                        "repo_root": str(repo.resolve()),
                        "base_head": data["base_head"],
                        "scope_lock_sha256": data["scope_lock_sha256"],
                        "independent_reviewer": "Sol",
                        "rows": snapshot_rows,
                    },
                    sort_keys=False,
                ),
                encoding="utf-8",
            )
            snapshot_hash = hashlib.sha256(snapshot.read_bytes()).hexdigest()
            for row in data["rows"]:
                if row["tier"] == "T2":
                    row["independent_evidence"] = (
                        f"snapshot={snapshot.relative_to(repo).as_posix()}; evidence_sha256={snapshot_hash}"
                    )
            if candidate_dispositions:
                approval = {
                    "scope_lock_sha256": data["scope_lock_sha256"],
                    "decision": "approve",
                    "approved_by": "Test Owner",
                    "approved_at": "2026-12-15T00:00:00Z",
                    "candidate_dispositions": candidate_dispositions,
                }
                evidence = {"candidate_approval_version": "1.0.0", **approval}
                evidence_path = repo / "owner-approval.yaml"
                evidence_path.write_text(yaml.safe_dump(evidence, sort_keys=False), encoding="utf-8")
                evidence_sha256 = hashlib.sha256(evidence_path.read_bytes()).hexdigest()
                data["review_approval"] = {
                    **approval,
                    "evidence_ref": f"owner-approval.yaml@{evidence_sha256}",
                }
            data.pop("receipt_sha256", None)
            data["receipt_sha256"] = hashlib.sha256(
                yaml.safe_dump(data, sort_keys=True).encode("utf-8")
            ).hexdigest()
            receipt.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
            result = subprocess.run(
                [
                    sys.executable,
                    str(hook),
                    "--repo-root", str(repo),
                    "--receipt", str(repo / "missing.yaml"),
                    "--first-landing-receipt", str(receipt),
                    "--staged",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(0, result.returncode, result.stderr)
        finally:
            temp_dir.cleanup()


if __name__ == "__main__":
    unittest.main()
