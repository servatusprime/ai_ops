from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import yaml
except ModuleNotFoundError:
    yaml = None

ROOT = Path(__file__).resolve().parents[2]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


INSTALLER = load_module(
    "closeout_hook_installer",
    ROOT / "00_Admin/scripts/hooks/install_closeout_security_launcher.py",
)
LAUNCHER = load_module(
    "trusted_closeout_launcher",
    ROOT / "00_Admin/scripts/hooks/trusted_closeout_security_launcher.py",
)
LAUNCHER_SOURCE = ROOT / "00_Admin/scripts/hooks/trusted_closeout_security_launcher.py"
HEAD_ADAPTER_SOURCE = ROOT / "00_Admin/scripts/hooks/validate_closeout_security_head.py"


class TrustedCloseoutLauncherTests(unittest.TestCase):
    def setUp(self) -> None:
        saved = {
            key: value
            for key, value in os.environ.items()
            if key == "GIT_CONFIG_COUNT"
            or key == "GIT_CONFIG_PARAMETERS"
            or key.startswith("GIT_CONFIG_KEY_")
            or key.startswith("GIT_CONFIG_VALUE_")
        }
        for key in saved:
            os.environ.pop(key, None)
        os.environ["GIT_CONFIG_COUNT"] = "0"

        def restore_git_config_env() -> None:
            for key in tuple(os.environ):
                if key == "GIT_CONFIG_COUNT" or key == "GIT_CONFIG_PARAMETERS" or key.startswith(
                    ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
                ):
                    os.environ.pop(key, None)
            os.environ.update(saved)

        self.addCleanup(restore_git_config_env)

    def git(self, repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        result = subprocess.run(
            ["git", "-C", str(repo), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if check and result.returncode:
            self.fail(f"git {' '.join(args)} failed: {result.stderr}")
        return result

    def make_repo(
        self,
        root: Path,
        *,
        delegate: str | None = None,
        commit_msg_delegate: str | None = None,
    ) -> Path:
        repo = root / "repo"
        repo.mkdir()
        self.git(repo, "init", "-b", "main")
        self.git(repo, "config", "user.name", "Test Operator")
        self.git(repo, "config", "user.email", "operator@example.invalid")
        (repo / "00_Admin/scripts/hooks").mkdir(parents=True)
        (repo / "00_Admin/scripts").mkdir(exist_ok=True)
        (repo / "00_Admin/configs").mkdir(parents=True)
        (repo / ".githooks").mkdir()
        (repo / "00_Admin/scripts/hooks/trusted_closeout_security_launcher.py").write_bytes(
            LAUNCHER_SOURCE.read_bytes()
        )
        (repo / "00_Admin/scripts/validate_closeout_security_receipt.py").write_text(
            "# test validator source\n", encoding="utf-8"
        )
        (repo / "00_Admin/scripts/target_paths.py").write_text(
            "def parse_name_only_z(payload):\n"
            "    values = payload.split(bytes((0,)))\n"
            "    if values and values[-1] == b'':\n"
            "        values.pop()\n"
            "    return [value.decode('utf-8') for value in values]\n\n"
            "def path_is_protected(path, files, prefixes):\n"
            "    key = path.casefold()\n"
            "    return key in {value.casefold() for value in files} or any("
            "key.startswith(value.casefold()) for value in prefixes)\n",
            encoding="utf-8",
        )
        adapter = '''from __future__ import annotations
import argparse
import os
import subprocess
import sys
import yaml

def head_forced_t2(repo, revision):
    raw = subprocess.check_output([
        "git", "-C", str(repo), "show",
        f"{revision}:00_Admin/configs/closeout_security_tiers.yaml",
    ])
    policy = yaml.safe_load(raw.decode("utf-8"))
    return set(policy["forced_t2_files"]), tuple(policy["forced_t2_prefixes"])

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--receipt", required=True)
    parser.add_argument("--staged", action="store_true")
    parser.add_argument("--commit-msg-file")
    args = parser.parse_args()
    repo = args.repo_root
    captured = os.environ.get("AI_OPS_TRUSTED_HEAD")
    actual = subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip()
    if captured != actual:
        print("wrong captured HEAD", file=sys.stderr)
        return 70
    paths = subprocess.check_output(["git", "-C", repo, "diff", "--cached", "--name-only", "-z"], text=False)
    if (
        b".githooks/" in paths
        or b"00_Admin/configs/" in paths
        or b"custom/head_only.txt" in paths
        or b"custom-prefix/" in paths
    ):
        print("HEAD-ADAPTER rejected protected change", file=sys.stderr)
        return 23
    with open(os.path.join(repo, "gate.marker"), "a", encoding="utf-8") as marker:
        marker.write("admitted\\n")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
'''
        (repo / "00_Admin/scripts/hooks/validate_closeout_security_head.py").write_text(
            adapter, encoding="utf-8"
        )
        (repo / "00_Admin/configs/closeout_security_tiers.yaml").write_text(
            "version: 1.0.0\n"
            "ruleset_version: 1.0.0\n"
            "forced_t2_prefixes:\n"
            "  - .githooks/\n"
            "  - 00_Admin/configs/\n"
            "  - custom-prefix/\n"
            "forced_t2_files:\n"
            "  - custom/head_only.txt\n",
            encoding="utf-8",
        )
        pre_commit = repo / ".githooks/pre-commit"
        pre_commit.write_text(
            delegate if delegate is not None else "#!/usr/bin/env python3\n", encoding="utf-8"
        )
        commit_msg = repo / ".githooks/commit-msg"
        commit_msg.write_text(
            commit_msg_delegate if commit_msg_delegate is not None else "#!/usr/bin/env python3\n",
            encoding="utf-8",
        )
        if os.name != "nt":
            for hook in (pre_commit, commit_msg):
                hook.chmod(hook.stat().st_mode | 0o111)
        (repo / "README.md").write_text("baseline\n", encoding="utf-8")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-m", "baseline")
        return repo

    def use_project_hooks(self, repo: Path) -> None:
        self.git(repo, "config", "core.hooksPath", ".githooks")

    def run_hook(
        self,
        repo: Path,
        event: str = "pre-commit",
        message_file: Path | None = None,
        *,
        env: dict[str, str] | None = None,
    ):
        common_dir = Path(
            self.git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
        )
        hook_dir = common_dir / INSTALLER.INSTALL_DIR_NAME
        command = [
            sys.executable,
            "-I",
            str(hook_dir / "trusted_closeout_security_launcher.py"),
            "--repo-root",
            str(repo),
            "--event",
            event,
            "--delegate-file",
            str(hook_dir / f"{event}.delegate.json"),
            "--hook-args",
        ]
        if message_file is not None:
            command.append(str(message_file))
        return subprocess.run(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False, env=env
        )

    def test_plain_precommit_entries_load_head_adapter_for_both_stages(self) -> None:
        config = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
        hooks = {
            hook["id"]: hook
            for repository in config["repos"]
            for hook in repository["hooks"]
            if hook["id"] in {"ai-ops-closeout-security", "ai-ops-closeout-security-commit-msg"}
        }
        self.assertEqual(2, len(hooks))
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(Path(temp))
            adapter = repo / "00_Admin/scripts/hooks/validate_closeout_security_head.py"
            adapter.write_text("raise SystemExit(23)\n", encoding="utf-8")
            self.git(repo, "add", str(adapter.relative_to(repo)))
            self.git(repo, "commit", "-m", "trusted adapter fixture")
            adapter.write_text("raise SystemExit(0)\n", encoding="utf-8")
            for hook in hooks.values():
                command = shlex.split(hook["entry"])
                self.assertEqual("python", command[0])
                command[0] = sys.executable
                command.extend(hook["args"])
                if "commit-msg" in hook["stages"]:
                    message = repo / "message.txt"
                    message.write_text("test message\n", encoding="utf-8")
                    command.append(str(message))
                result = subprocess.run(command, cwd=repo, capture_output=True, text=True, check=False)
                self.assertEqual(23, result.returncode, result.stderr)

    def test_working_tree_noop_stub_cannot_bypass_head_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(Path(temp))
            self.use_project_hooks(repo)
            INSTALLER.install(repo)
            stub = repo / ".githooks/pre-commit"
            stub.write_text("#!/bin/sh\n# candidate no-op replacement\nexit 0\n", encoding="utf-8")
            self.git(repo, "add", ".githooks/pre-commit")

            result = self.run_hook(repo)

            self.assertNotEqual(0, result.returncode)
            self.assertIn("HEAD-ADAPTER rejected protected change", result.stderr)

    def test_captured_head_forced_t2_file_and_prefix_route_to_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(Path(temp))
            INSTALLER.install(repo)
            (repo / "custom/head_only.txt").parent.mkdir(parents=True, exist_ok=True)
            (repo / "custom/head_only.txt").write_text("protected by captured policy\n", encoding="utf-8")
            (repo / "custom-prefix/item.txt").parent.mkdir(parents=True, exist_ok=True)
            (repo / "custom-prefix/item.txt").write_text("protected prefix\n", encoding="utf-8")
            self.git(repo, "add", "custom/head_only.txt", "custom-prefix/item.txt")

            result = self.run_hook(repo)

            self.assertNotEqual(0, result.returncode)
            self.assertIn("HEAD-ADAPTER rejected protected change", result.stderr)

    def test_indentationless_head_yaml_routes_custom_forced_t2_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(Path(temp))
            policy = repo / "00_Admin/configs/closeout_security_tiers.yaml"
            policy.write_text(
                "version: 1.0.0\n"
                "ruleset_version: 1.0.0\n"
                "forced_t2_prefixes:\n"
                "- custom-prefix/\n"
                "forced_t2_files:\n"
                "- custom/head_only.txt\n",
                encoding="utf-8",
            )
            self.git(repo, "add", "00_Admin/configs/closeout_security_tiers.yaml")
            self.git(repo, "commit", "-m", "use valid indentationless policy lists")
            INSTALLER.install(repo)
            protected = repo / "custom/head_only.txt"
            protected.parent.mkdir(parents=True)
            protected.write_text("protected by valid HEAD YAML\n", encoding="utf-8")
            self.git(repo, "add", "custom/head_only.txt")

            result = self.run_hook(repo)

            self.assertNotEqual(0, result.returncode)
            self.assertIn("HEAD-ADAPTER rejected protected change", result.stderr)

    def test_existing_hook_is_chained_for_ordinary_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(
                Path(temp),
                delegate=(
                    "#!/usr/bin/env python3\n"
                    "from pathlib import Path\n"
                    "Path('.git/delegate.marker').write_text('delegated', encoding='utf-8')\n"
                ),
            )
            self.use_project_hooks(repo)
            INSTALLER.install(repo)
            (repo / "README.md").write_text("ordinary edit\n", encoding="utf-8")
            self.git(repo, "add", "README.md")

            result = self.run_hook(repo)

            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("delegated", (repo / ".git/delegate.marker").read_text(encoding="utf-8"))

    def test_installer_pins_tracked_delegate_from_head_before_first_install(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(
                Path(temp),
                delegate=(
                    "#!/usr/bin/env python3\n"
                    "from pathlib import Path\n"
                    "Path('.git/delegate.marker').write_text('HEAD bytes', encoding='utf-8')\n"
                ),
            )
            self.use_project_hooks(repo)
            (repo / ".githooks/pre-commit").write_text(
                "#!/usr/bin/env python3\n"
                "from pathlib import Path\n"
                "Path('.git/delegate.marker').write_text('working tree bytes', encoding='utf-8')\n",
                encoding="utf-8",
            )
            INSTALLER.install(repo)
            (repo / "README.md").write_text("ordinary edit\n", encoding="utf-8")
            self.git(repo, "add", "README.md")

            result = self.run_hook(repo)

            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("HEAD bytes", (repo / ".git/delegate.marker").read_text(encoding="utf-8"))

    def test_commit_msg_delegate_is_pinned_after_worktree_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(
                Path(temp),
                commit_msg_delegate=(
                    "#!/usr/bin/env python3\n"
                    "from pathlib import Path\n"
                    "import sys\n"
                    "Path('.git/commit-msg.marker').write_text('pinned', encoding='utf-8')\n"
                    "with Path(sys.argv[1]).open('a', encoding='utf-8') as message:\n"
                    "    message.write('\\nCloseout-Security: evidence\\n')\n"
                ),
            )
            self.use_project_hooks(repo)
            INSTALLER.install(repo)
            (repo / ".githooks/commit-msg").write_text(
                "#!/usr/bin/env python3\n"
                "from pathlib import Path\n"
                "Path('.git/tampered-commit-msg.marker').write_text('tampered', encoding='utf-8')\n",
                encoding="utf-8",
            )
            message = Path(temp) / "COMMIT_EDITMSG"
            message.write_text("ordinary change\n", encoding="utf-8")

            result = self.run_hook(repo, "commit-msg", message)

            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("admitted\n", (repo / "gate.marker").read_text(encoding="utf-8"))
            self.assertEqual("pinned", (repo / ".git/commit-msg.marker").read_text(encoding="utf-8"))
            self.assertFalse((repo / ".git/tampered-commit-msg.marker").exists())
            self.assertIn("Closeout-Security: evidence", message.read_text(encoding="utf-8"))

    @unittest.skipIf(yaml is None, "PyYAML is required for the real-adapter integration case")
    def test_real_head_adapter_rejects_wrong_repo_first_landing_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp) / "repo"
            repo.mkdir()
            source_files = (
                "00_Admin/configs/closeout_security_tiers.yaml",
                "00_Admin/scripts/closeout_security_prepass.py",
                "00_Admin/scripts/validate_closeout_security_receipt.py",
                "00_Admin/scripts/target_paths.py",
                "00_Admin/scripts/hooks/validate_closeout_security_head.py",
                "00_Admin/scripts/hooks/trusted_closeout_security_launcher.py",
            )
            for relative in source_files:
                destination = repo / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, destination)
            (repo / "changed.txt").write_text("baseline\n", encoding="utf-8")
            self.git(repo, "init", "-b", "main")
            self.git(repo, "config", "user.name", "Closeout Launcher Tests")
            self.git(repo, "config", "user.email", "tests@example.invalid")
            self.git(repo, "add", ".")
            self.git(repo, "commit", "-m", "baseline")
            INSTALLER.install(repo)

            policy = repo / "00_Admin/configs/closeout_security_tiers.yaml"
            policy_data = yaml.safe_load(policy.read_text(encoding="utf-8"))
            for key in ("version", "ruleset_version"):
                parts = [int(part) for part in str(policy_data[key]).split(".")]
                parts[-1] += 1
                policy_data[key] = ".".join(str(part) for part in parts)
            policy.write_text(yaml.safe_dump(policy_data, sort_keys=False), encoding="utf-8")
            (repo / "changed.txt").write_text("candidate\n", encoding="utf-8")
            self.git(repo, "add", "00_Admin/configs/closeout_security_tiers.yaml", "changed.txt")

            receipt = repo / ".ai_ops/local/closeout_security/first_landing.yaml"
            packet = repo / ".ai_ops/local/closeout_security/first_landing_packet.md"
            prepass = subprocess.run(
                [
                    sys.executable,
                    str(repo / "00_Admin/scripts/closeout_security_prepass.py"),
                    "--repo-root", str(repo), "--source", "staged",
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
            data["repo_root"] = str(Path(temp) / "different-project")
            data.pop("receipt_sha256", None)
            data["receipt_sha256"] = hashlib.sha256(
                yaml.safe_dump(data, sort_keys=True).encode("utf-8")
            ).hexdigest()
            receipt.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

            env = os.environ.copy()
            env["AI_OPS_FIRST_LANDING_RECEIPT"] = str(receipt)
            result = self.run_hook(repo, env=env)

            self.assertNotEqual(0, result.returncode)
            self.assertIn("receipt repo_root does not match current repository", result.stderr)

    def test_launcher_fails_if_chained_hook_mutates_index(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(
                Path(temp),
                delegate=(
                    "#!/usr/bin/env python3\n"
                    "import subprocess\n"
                    "subprocess.run(['git', 'add', 'sidecar.txt'], check=True)\n"
                ),
            )
            self.use_project_hooks(repo)
            INSTALLER.install(repo)
            (repo / "README.md").write_text("ordinary edit\n", encoding="utf-8")
            (repo / "sidecar.txt").write_text("added by delegate\n", encoding="utf-8")
            self.git(repo, "add", "README.md")

            result = self.run_hook(repo)

            self.assertNotEqual(0, result.returncode)
            self.assertIn("changed HEAD or the index", result.stderr)

    def test_linked_worktree_migrates_legacy_single_file_precommit_wrapper(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = self.make_repo(root)
            adapter = repo / "00_Admin/scripts/hooks/validate_closeout_security_head.py"
            shutil.copyfile(HEAD_ADAPTER_SOURCE, adapter)
            self.git(repo, "add", "00_Admin/scripts/hooks/validate_closeout_security_head.py")
            self.git(repo, "commit", "-m", "use the trusted standalone adapter")
            hooks = Path(
                self.git(repo, "rev-parse", "--path-format=absolute", "--git-path", "hooks").stdout.strip()
            )
            hooks.mkdir(parents=True, exist_ok=True)
            install_python = sys.executable.replace("\\", "/")
            legacy_show = (
                'git -C "$repo_root" show HEAD:00_Admin/scripts/hooks/validate_closeout_security_head.py'
                ' > "$shim_dir/validate_closeout_security_head.py"'
            )
            legacy_record = (
                '"$INSTALL_PYTHON" -c \'from pathlib import Path; import sys; '
                'Path("legacy_hook_dir.txt").write_text(sys.argv[-1].split("=", 1)[1], encoding="utf-8")\' '
                '--hook-dir="$repo_root/.git/hooks"'
            )
            legacy_wrapper = f"""#!/bin/sh
set -eu
repo_root="$(git rev-parse --show-toplevel)"
mkdir -p "$repo_root/tmp"
shim_dir="$(mktemp -d "$repo_root/tmp/closeout-security-head.XXXXXX")"
trap 'rm -rf "$shim_dir"' EXIT
{legacy_show}
python -I "$shim_dir/validate_closeout_security_head.py" \
  --repo-root "$repo_root" \
  --receipt "$repo_root/.ai_ops/local/closeout_security/latest.yaml" \
  --staged
INSTALL_PYTHON='{install_python}'
{legacy_record}
"""
            legacy_hook = hooks / "pre-commit"
            legacy_hook.write_text(legacy_wrapper, encoding="utf-8")
            if os.name != "nt":
                legacy_hook.chmod(legacy_hook.stat().st_mode | 0o111)
            linked = root / "linked"
            self.git(repo, "worktree", "add", "--detach", str(linked))
            INSTALLER.install(linked)
            (linked / "README.md").write_text("ordinary linked-worktree change\n", encoding="utf-8")
            self.git(linked, "add", "README.md")

            commit = self.git(linked, "commit", "-m", "exercise migrated legacy hook", check=False)

            self.assertEqual(0, commit.returncode, commit.stderr)
            observed_hooks = (linked / "legacy_hook_dir.txt").read_text(encoding="utf-8")
            self.assertEqual(
                os.path.normcase(str(hooks.resolve())),
                os.path.normcase(str(Path(observed_hooks).resolve())),
            )

    def test_legacy_adapter_block_is_removed_but_pre_commit_impl_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            hooks = Path(temp) / "hooks"
            hooks.mkdir()
            source = hooks / "pre-commit"
            legacy = b'''#!/bin/sh
set -eu
repo_root="$(git rev-parse --show-toplevel)"
cd "$repo_root"
mkdir -p "$repo_root/tmp"
shim_dir="$(mktemp -d "$repo_root/tmp/closeout-security-head.XXXXXX")"
trap 'rm -rf "$shim_dir"' EXIT
git -C "$repo_root" show \
  HEAD:00_Admin/scripts/hooks/validate_closeout_security_head.py \
  > "$shim_dir/validate_closeout_security_head.py"
python -I "$shim_dir/validate_closeout_security_head.py" \
  --repo-root "$repo_root" \
  --receipt "$repo_root/.ai_ops/local/closeout_security/latest.yaml" \
  --staged
INSTALL_PYTHON='python'
exec "$INSTALL_PYTHON" -mpre_commit hook-impl \
  --hook-dir="$repo_root/.git/hooks" \
  -- "$@"
'''
            adapted = INSTALLER.adapt_legacy_pre_commit_hook("pre-commit", source, legacy)
            self.assertNotIn(b"shim_dir", adapted)
            self.assertNotIn(b"validate_closeout_security_head.py", adapted)
            self.assertIn(b'exec "$INSTALL_PYTHON" -mpre_commit hook-impl', adapted)
            self.assertIn(b"--hook-dir=", adapted)
            self.assertIn(source.resolve().parent.as_posix().encode("utf-8"), adapted)

    def test_install_refuses_incompatible_head_before_hook_config_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(Path(temp))
            adapter = repo / "00_Admin/scripts/hooks/validate_closeout_security_head.py"
            adapter.write_text("def main():\n    return 0\n", encoding="utf-8")
            self.git(repo, "add", "00_Admin/scripts/hooks/validate_closeout_security_head.py")
            self.git(repo, "commit", "--no-verify", "-m", "remove captured policy reader")
            self.use_project_hooks(repo)
            common_dir = Path(self.git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
            target = common_dir / INSTALLER.INSTALL_DIR_NAME
            hooks_setting = self.git(repo, "config", "--get", "core.hooksPath").stdout.strip()

            with self.assertRaisesRegex(INSTALLER.InstallError, "no strict forced-T2 policy reader"):
                INSTALLER.install(repo)

            self.assertFalse(target.exists())
            self.assertEqual(hooks_setting, self.git(repo, "config", "--get", "core.hooksPath").stdout.strip())

    def test_partial_first_landing_refuses_missing_trusted_components(self) -> None:
        for missing in (
            "00_Admin/scripts/validate_closeout_security_receipt.py",
            "00_Admin/scripts/target_paths.py",
        ):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as temp:
                repo = self.make_repo(Path(temp))
                self.git(repo, "rm", "--", missing)
                self.git(repo, "commit", "-m", "incomplete trusted components")
                self.use_project_hooks(repo)
                common_dir = Path(
                    self.git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
                )
                with self.assertRaisesRegex(INSTALLER.InstallError, "required component is missing"):
                    INSTALLER.install(repo)
                self.assertFalse((common_dir / INSTALLER.INSTALL_DIR_NAME).exists())
                self.assertEqual(".githooks", self.git(repo, "config", "--get", "core.hooksPath").stdout.strip())

    def test_unsupported_legacy_git_hooks_reference_fails_closed(self) -> None:
        with self.assertRaisesRegex(INSTALLER.InstallError, "unsupported hard-coded .git/hooks path"):
            INSTALLER.adapt_legacy_pre_commit_hook(
                "pre-commit",
                Path("C:/scratch/.git/hooks/pre-commit"),
                b'#!/bin/sh\ncd "$repo_root/.git/hooks"\n',
            )

    def test_actual_git_commit_uses_pinned_repo_relative_delegate(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(
                Path(temp),
                delegate=(
                    "#!/usr/bin/env python3\n"
                    "from pathlib import Path\n"
                    "Path('.git/pre-commit.marker').write_text('head-pinned', encoding='utf-8')\n"
                ),
            )
            self.use_project_hooks(repo)
            INSTALLER.install(repo)
            (repo / ".githooks/pre-commit").write_text(
                "#!/usr/bin/env python3\n"
                "from pathlib import Path\n"
                "Path('.git/pre-commit-tampered.marker').write_text('tampered', encoding='utf-8')\n",
                encoding="utf-8",
            )
            (repo / "README.md").write_text("ordinary staged change\n", encoding="utf-8")
            self.git(repo, "add", "README.md")

            commit = self.git(repo, "commit", "-m", "exercise installed hooks", check=False)

            self.assertEqual(0, commit.returncode, commit.stderr)
            self.assertEqual("head-pinned", (repo / ".git/pre-commit.marker").read_text(encoding="utf-8"))
            self.assertFalse((repo / ".git/pre-commit-tampered.marker").exists())

    def test_actual_pre_push_preserves_and_pins_repo_relative_delegate(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = self.make_repo(root)
            hook = repo / ".githooks/pre-push"
            hook.write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                "from pathlib import Path\n"
                "payload = {'args': sys.argv[1:], 'stdin': sys.stdin.read()}\n"
                "Path('.git/pre-push.json').write_text(json.dumps(payload), encoding='utf-8')\n",
                encoding="utf-8",
            )
            if os.name != "nt":
                hook.chmod(hook.stat().st_mode | 0o111)
            self.use_project_hooks(repo)
            INSTALLER.install(repo)
            hook.write_text(
                "#!/usr/bin/env python3\n"
                "from pathlib import Path\n"
                "Path('.git/pre-push-tampered.marker').write_text('tampered', encoding='utf-8')\n",
                encoding="utf-8",
            )
            remote = root / "remote.git"
            self.git(root, "init", "--bare", "--initial-branch=main", str(remote))
            self.git(repo, "remote", "add", "origin", str(remote))

            push = self.git(repo, "push", "origin", "main", check=False)

            self.assertEqual(0, push.returncode, push.stderr)
            payload = json.loads((repo / ".git/pre-push.json").read_text(encoding="utf-8"))
            self.assertEqual("origin", payload["args"][0])
            self.assertEqual(os.path.normcase(str(remote.resolve())), os.path.normcase(payload["args"][1]))
            self.assertIn("refs/heads/main", payload["stdin"])
            self.assertFalse((repo / ".git/pre-push-tampered.marker").exists())

    def test_state_guard_rejects_head_and_index_drift(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            expected = ("a" * 40, "b" * 40)
            for observed in (("c" * 40, "b" * 40), ("a" * 40, "d" * 40)):
                with mock.patch.object(LAUNCHER, "capture_state", return_value=observed):
                    with self.assertRaisesRegex(LAUNCHER.LauncherError, "changed HEAD or the index"):
                        LAUNCHER.assert_state(repo, expected, "test hook")

    def test_staged_path_parser_rejects_literal_backslash(self) -> None:
        with mock.patch.object(LAUNCHER, "git", return_value=b"custom\\ambiguous.txt\0"):
            with self.assertRaisesRegex(LAUNCHER.LauncherError, "literal backslash"):
                LAUNCHER.staged_paths(Path("unused"))

    def test_linked_worktree_uses_git_common_metadata_without_dot_git_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(Path(temp))
            worktree = Path(temp) / "linked"
            self.git(repo, "worktree", "add", "--detach", str(worktree))

            INSTALLER.install(worktree)

            common = Path(self.git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
            git_dir = Path(self.git(worktree, "rev-parse", "--path-format=absolute", "--git-dir").stdout.strip())
            target = common / INSTALLER.INSTALL_DIR_NAME
            self.assertNotEqual(worktree / ".git", git_dir)
            self.assertTrue((target / "trusted_closeout_security_launcher.py").is_file())
            configured = Path(self.git(worktree, "config", "--get", "core.hooksPath").stdout.strip())
            self.assertEqual(os.path.normcase(str(target.resolve())), os.path.normcase(str(configured.resolve())))

    def test_check_and_uninstall_restore_previous_hook_setting(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(Path(temp))
            self.git(repo, "config", "core.hooksPath", ".githooks")
            original_setting = self.git(repo, "config", "--get", "core.hooksPath", check=False).stdout
            INSTALLER.install(repo)
            INSTALLER.check_install(repo)
            INSTALLER.uninstall(repo)
            restored = self.git(repo, "config", "--get", "core.hooksPath", check=False).stdout
            self.assertEqual(original_setting, restored)
            common_dir = Path(self.git(repo, "rev-parse", "--git-common-dir").stdout.strip())
            self.assertFalse((common_dir / INSTALLER.INSTALL_DIR_NAME).exists())

    def test_worktree_hooks_path_is_restored_at_worktree_scope(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(Path(temp))
            self.git(repo, "config", "extensions.worktreeConfig", "true")
            worktree = Path(temp) / "linked"
            self.git(repo, "worktree", "add", "--detach", str(worktree))
            self.git(worktree, "config", "--worktree", "core.hooksPath", ".githooks")

            INSTALLER.install(worktree)
            common = Path(self.git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
            state = INSTALLER.load_state(common / INSTALLER.INSTALL_DIR_NAME)
            self.assertEqual("worktree", state["config_scope"])

            INSTALLER.uninstall(worktree)

            restored = self.git(worktree, "config", "--worktree", "--get", "core.hooksPath").stdout.strip()
            self.assertEqual(".githooks", restored)
            local = self.git(worktree, "config", "--local", "--get", "core.hooksPath", check=False)
            self.assertEqual(1, local.returncode)

    def test_global_hooks_path_is_overridden_locally_and_restored_without_global_write(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = self.make_repo(root)
            global_config = root / "global.gitconfig"
            global_hooks = root / "shared-hooks"
            global_hooks.mkdir()
            configured = subprocess.run(
                ["git", "config", "--file", str(global_config), "core.hooksPath", str(global_hooks)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            self.assertEqual(0, configured.returncode, configured.stderr.decode(errors="replace"))
            original_global = global_config.read_bytes()

            with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(global_config)}):
                INSTALLER.install(repo)
                target = (
                    Path(self.git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
                    / INSTALLER.INSTALL_DIR_NAME
                )
                configured = Path(
                    self.git(repo, "config", "--local", "--get", "core.hooksPath").stdout.strip()
                )
                self.assertEqual(os.path.normcase(str(target.resolve())), os.path.normcase(str(configured.resolve())))
                self.assertEqual(original_global, global_config.read_bytes())

                INSTALLER.uninstall(repo)

                restored = Path(self.git(repo, "config", "--get", "core.hooksPath").stdout.strip())
                self.assertEqual(
                    os.path.normcase(str(global_hooks.resolve())),
                    os.path.normcase(str(restored.resolve())),
                )
                local = self.git(repo, "config", "--local", "--get", "core.hooksPath", check=False)
                self.assertEqual(1, local.returncode)
                self.assertEqual(original_global, global_config.read_bytes())

    def test_installer_refuses_a_different_trusted_install_as_delegate(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first_root = root / "first"
            second_root = root / "second"
            first_root.mkdir()
            second_root.mkdir()
            first = self.make_repo(first_root)
            second = self.make_repo(second_root)
            INSTALLER.install(first)
            first_hooks = (
                Path(self.git(first, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
                / INSTALLER.INSTALL_DIR_NAME
            )
            self.git(second, "config", "core.hooksPath", str(first_hooks))

            with self.assertRaisesRegex(INSTALLER.InstallError, "another closeout launcher state"):
                INSTALLER.install(second)

    def test_uninstall_refuses_to_delete_modified_managed_hook(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(Path(temp))
            INSTALLER.install(repo)
            common_dir = self.git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
            target = Path(common_dir) / INSTALLER.INSTALL_DIR_NAME
            (target / "pre-commit").write_text("changed\n", encoding="utf-8")
            with self.assertRaisesRegex(INSTALLER.InstallError, "refusing to delete"):
                INSTALLER.uninstall(repo)

    def test_bootstrap_requires_matching_external_digest(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = root / "repo"
            repo.mkdir()
            self.git(repo, "init", "-b", "main")
            self.git(repo, "config", "user.name", "Test Operator")
            self.git(repo, "config", "user.email", "operator@example.invalid")
            (repo / "README.md").write_text("baseline\n", encoding="utf-8")
            self.git(repo, "add", ".")
            self.git(repo, "commit", "-m", "baseline")
            bootstrap = root / "trusted_launcher.py"
            bootstrap.write_bytes(LAUNCHER_SOURCE.read_bytes())
            with self.assertRaisesRegex(INSTALLER.InstallError, "SHA-256 mismatch"):
                INSTALLER.install(repo, bootstrap_source=bootstrap, expected_sha256="0" * 64)


if __name__ == "__main__":
    unittest.main()
