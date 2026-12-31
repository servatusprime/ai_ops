"""Contract tests for the tree-bound closeout packet lane."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

BUILDER_SPEC = importlib.util.spec_from_file_location("build_closeout_packet", SCRIPTS / "build_closeout_packet.py")
assert BUILDER_SPEC is not None and BUILDER_SPEC.loader is not None
BUILDER = importlib.util.module_from_spec(BUILDER_SPEC)
BUILDER_SPEC.loader.exec_module(BUILDER)
sys.modules["build_closeout_packet"] = BUILDER
APPLIER_SPEC = importlib.util.spec_from_file_location("apply_closeout_packet", SCRIPTS / "apply_closeout_packet.py")
assert APPLIER_SPEC is not None and APPLIER_SPEC.loader is not None
APPLIER = importlib.util.module_from_spec(APPLIER_SPEC)
APPLIER_SPEC.loader.exec_module(APPLIER)


class HookGitConfigTransportTests(unittest.TestCase):
    def test_windows_preserves_order_empty_values_and_quotes(self) -> None:
        env = dict(os.environ)
        env.update({
            "GIT_CONFIG_COUNT": "3",
            "GIT_CONFIG_KEY_0": "credential.helper",
            "GIT_CONFIG_VALUE_0": "",
            "GIT_CONFIG_KEY_1": "credential.helper",
            "GIT_CONFIG_VALUE_1": "helper's value",
            "GIT_CONFIG_KEY_2": "core.autocrlf",
            "GIT_CONFIG_VALUE_2": "false",
        })
        repo = Path(__file__).resolve().parents[2]
        with mock.patch.object(APPLIER.os, "name", "nt"):
            converted = APPLIER._hook_git_env(repo, env)
        self.assertNotIn("GIT_CONFIG_COUNT", converted)
        self.assertIn("GIT_CONFIG_PARAMETERS", converted)
        self.assertEqual(env["GIT_CONFIG_VALUE_0"], "")

    def test_incomplete_indexed_config_fails_closed(self) -> None:
        with self.assertRaises(BUILDER.PacketError):
            APPLIER._hook_git_env(Path.cwd(), {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.test"})


class RoutingContractTests(unittest.TestCase):
    def test_shared_fallback_and_target_override(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared, target = root / "ai_ops", root / "target"
            relative = Path("00_Admin/configs/context_routing.yaml")
            config = {"closeout_packet": {"version": "test", "limits": dict(BUILDER.DEFAULT_LIMITS)}}
            for repo in (shared, target):
                (repo / relative).parent.mkdir(parents=True)
            (shared / relative).write_text(yaml.safe_dump(config), encoding="utf-8")
            with mock.patch.object(BUILDER, "AI_OPS_ROOT", shared):
                fallback = BUILDER.routing_snapshot(target)
                self.assertEqual("ai_ops_context_routing", fallback["source"])
                (target / relative).write_text(yaml.safe_dump(config), encoding="utf-8")
                override = BUILDER.routing_snapshot(target)
                self.assertEqual("context_routing", override["source"])
                (target / relative).write_text("closeout_packet: null\n", encoding="utf-8")
                with self.assertRaises(BUILDER.PacketError):
                    BUILDER.routing_snapshot(target)
                (target / relative).unlink()
                (shared / relative).unlink()
                with self.assertRaises(BUILDER.PacketError):
                    BUILDER.routing_snapshot(target)


class CloseoutPacketContractTests(unittest.TestCase):
    def setUp(self) -> None:
        clean_env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        clean_env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})
        git_env = mock.patch.dict(os.environ, clean_env, clear=True)
        git_env.start()
        self.addCleanup(git_env.stop)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp_dir.name) / "repo"
        self.repo.mkdir()
        self._git("init", "-b", "main")
        self._git("config", "user.email", "tests@example.invalid")
        self._git("config", "user.name", "Packet Tests")
        (self.repo / "existing.txt").write_text("base\n", encoding="utf-8")
        policy = self.repo / "00_Admin" / "configs" / "closeout_security_tiers.yaml"
        policy.parent.mkdir(parents=True)
        policy.write_text("version: 1.0.0\n", encoding="utf-8")
        self._git("add", "--", "existing.txt", "00_Admin/configs/closeout_security_tiers.yaml")
        self._git("commit", "-m", "baseline")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _git(self, *args: str, check: bool = True) -> str:
        completed = subprocess.run(
            ["git", "-C", str(self.repo), *args],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if check and completed.returncode:
            raise AssertionError(completed.stderr)
        return completed.stdout.strip()

    def test_batched_blob_hashes_match_individual_git_filters(self) -> None:
        (self.repo / ".gitattributes").write_text("*.txt text eol=lf\n", encoding="utf-8")
        (self.repo / "with space.txt").write_bytes(b"one\r\ntwo\r\n")
        (self.repo / "other.bin").write_bytes(b"\x00\r\n")
        paths = ["with space.txt", "other.bin"]
        actual = BUILDER._worktree_blob_hashes(self.repo, paths)
        expected = {
            path: BUILDER._git(self.repo, "hash-object", f"--path={path}", str(self.repo / path))
            for path in paths
        }
        self.assertEqual(expected, actual)

    def _approval(self, packet_path: Path) -> Path:
        packet = yaml.safe_load(packet_path.read_text(encoding="utf-8"))
        approval = packet_path.parent / "approval.yaml"
        approval.write_text(
            yaml.safe_dump(
                {
                    "decision": "approve",
                    "run_id": packet["run_id"],
                    "packet_sha256": packet["prepared_packet_sha256"],
                    "head": packet["head"],
                    "branch": packet["branch"],
                    "projected_tree_sha256": packet["projected_tree_sha256"],
                    "include_set_sha256": packet["include_set_sha256"],
                    "mutation_plan_sha256": packet["mutation_plan_sha256"],
                    "approved_by": "test-operator",
                    "approved_at": "2026-10-23T00:00:00+00:00",
                    "approval_ref": "test-approval",
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        return approval

    def _write_archive_gate(self, tracked_deletions: list[str] | None = None) -> Path:
        tracked_deletions = tracked_deletions or []
        destination = self.repo / "99_Trash" / "archived.txt"
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text("archived\n", encoding="utf-8")
        digest = BUILDER.sha256_file(destination)
        entries = [
            {
                "source": "90_Sandbox/completed.txt",
                "destination": "99_Trash/archived.txt",
                "source_sha256": digest,
                "destination_sha256": digest,
            }
        ]
        manifest = {
            "entries": entries,
            "tracked_deletions": sorted(tracked_deletions),
        }
        receipt = self.repo / "archive-gate.yaml"
        receipt.write_text(
            yaml.safe_dump(
                {
                    "status": "passed",
                    "source_absent": True,
                    "collision_free": True,
                    "manifest_sha256": BUILDER.sha256_bytes(BUILDER._canonical_bytes(manifest)),
                    "tracked_deletions": sorted(tracked_deletions),
                    "entries": entries,
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        return receipt

    def test_builder_defaults_archive_gate_not_applicable_without_archive_scope(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        packet = BUILDER.build_packet(
            self.repo,
            ["existing.txt"],
            "archive gate default",
            self.repo / "packets",
            allow_fixture_defaults=True,
        )
        packet_data = yaml.safe_load(packet.read_text(encoding="utf-8"))
        self.assertEqual("not_applicable", packet_data["archive_gate"]["status"])
        self.assertEqual("verified", packet_data["publication_preflight"]["hook_runtime"]["status"])

    def test_builder_requires_publication_preflight_outside_fixture_mode(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        with self.assertRaisesRegex(BUILDER.PacketError, "publication preflight evidence is required"):
            BUILDER.build_packet(
                self.repo,
                ["existing.txt"],
                "publication evidence required",
                self.repo / "packets",
            )

    def test_builder_rejects_unverified_hook_runtime(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        evidence = self.repo / "publication-preflight.yaml"
        evidence.write_text(
            yaml.safe_dump(
                {
                    **BUILDER._fixture_publication_preflight("main"),
                    "hook_runtime": {
                        "status": "blocked",
                        "pre_commit": "verified",
                        "commit_msg": "verified",
                        "evidence": "launcher failed",
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(BUILDER.PacketError, "hook_runtime"):
            BUILDER.build_packet(
                self.repo,
                ["existing.txt"],
                "verified hook required",
                self.repo / "packets",
                publication_preflight_path=evidence,
            )

    def test_builder_preserves_and_validates_provider_evidence(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        evidence = self.repo / "publication-preflight.yaml"
        preflight = BUILDER._fixture_publication_preflight("main")
        preflight["provider_evidence"] = {
            "repository": "owner/repo",
            "source": "authenticated connector",
            "observed_at": "2026-12-16T00:00:00+00:00",
            "snapshot_sha256": "a" * 64,
        }
        evidence.write_text(yaml.safe_dump(preflight), encoding="utf-8")
        packet = BUILDER.build_packet(
            self.repo, ["existing.txt"], "provider evidence", self.repo / "packets",
            publication_preflight_path=evidence,
        )
        data = yaml.safe_load(packet.read_text(encoding="utf-8"))
        self.assertEqual(data["publication_preflight"]["provider_evidence"], preflight["provider_evidence"])
        preflight["provider_evidence"]["snapshot_sha256"] = "invalid"
        evidence.write_text(yaml.safe_dump(preflight), encoding="utf-8")
        with self.assertRaisesRegex(BUILDER.PacketError, "snapshot_sha256"):
            BUILDER.build_packet(
                self.repo, ["existing.txt"], "invalid provider evidence", self.repo / "packets",
                publication_preflight_path=evidence,
            )

    def test_builder_rejects_mistyped_closeout_security_trailer(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        receipt_dir = self.repo / ".ai_ops" / "local" / "closeout_security"
        receipt_dir.mkdir(parents=True)
        (receipt_dir / "latest.yaml").write_text(
            yaml.safe_dump({"receipt_sha256": "b" * 64}, sort_keys=False),
            encoding="utf-8",
        )
        message = (
            "security trailer binding\n\n"
            "Closeout-Security: pass "
            + "a" * 64
            + " "
            + "b" * 64
        )
        with self.assertRaisesRegex(BUILDER.PacketError, "trailer does not match"):
            BUILDER.build_packet(
                self.repo,
                ["existing.txt"],
                message,
                self.repo / "packets",
                allow_fixture_defaults=True,
            )

    def test_builder_requires_archive_receipt_for_sandbox_deletion(self) -> None:
        source = self.repo / "90_Sandbox" / "completed.txt"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("completed\n", encoding="utf-8")
        self._git("add", "90_Sandbox/completed.txt")
        self._git("commit", "-m", "add completed sandbox artifact")
        source.unlink()
        with self.assertRaises(BUILDER.PacketError) as context:
            BUILDER.build_packet(
                self.repo,
                ["90_Sandbox/completed.txt"],
                "archive gate required",
                self.repo / "packets",
                allow_fixture_defaults=True,
            )
        self.assertIn("archive gate receipt is required", str(context.exception))

    def test_passed_archive_gate_is_bound_and_rechecked(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        receipt = self._write_archive_gate()
        packet = BUILDER.build_packet(
            self.repo,
            ["existing.txt"],
            "archive gate test",
            self.repo / "packets",
            allow_fixture_defaults=True,
            archive_gate_path=receipt,
        )
        packet_data = yaml.safe_load(packet.read_text(encoding="utf-8"))
        self.assertEqual("passed", packet_data["archive_gate"]["status"])
        commit_sha = APPLIER.apply_packet(packet, self._approval(packet))
        self.assertEqual(40, len(commit_sha))

    def test_changed_archive_bytes_are_rejected_before_staging(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        receipt = self._write_archive_gate()
        packet = BUILDER.build_packet(
            self.repo,
            ["existing.txt"],
            "archive gate tamper test",
            self.repo / "packets",
            allow_fixture_defaults=True,
            archive_gate_path=receipt,
        )
        (self.repo / "99_Trash" / "archived.txt").write_text("tampered\n", encoding="utf-8")
        with self.assertRaises(BUILDER.PacketError) as context:
            APPLIER.apply_packet(packet, self._approval(packet))
        self.assertIn("archive destination hash mismatch", str(context.exception))
        self.assertEqual("baseline", self._git("log", "-1", "--pretty=%s"))
        self.assertEqual("", self._git("diff", "--cached", "--name-only"))

    def test_archive_gate_binds_tracked_sandbox_deletion(self) -> None:
        source = self.repo / "90_Sandbox" / "completed.txt"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("completed\n", encoding="utf-8")
        self._git("add", "90_Sandbox/completed.txt")
        self._git("commit", "-m", "add completed sandbox artifact")
        source.unlink()
        receipt = self._write_archive_gate(["90_Sandbox/completed.txt"])
        packet = BUILDER.build_packet(
            self.repo,
            ["90_Sandbox/completed.txt"],
            "archive sandbox deletion",
            self.repo / "packets",
            allow_fixture_defaults=True,
            archive_gate_path=receipt,
        )
        packet_data = yaml.safe_load(packet.read_text(encoding="utf-8"))
        self.assertEqual(["90_Sandbox/completed.txt"], packet_data["archive_gate"]["tracked_deletions"])

    def test_run_hook_uses_repository_working_directory_and_preserves_empty_streams(self) -> None:
        completed = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(APPLIER.subprocess, "run", return_value=completed) as run:
            result = APPLIER._run_hook(self.repo, "pre-commit", {"GIT_INDEX_FILE": "isolated"})

        self.assertEqual((0, "", ""), result)
        self.assertEqual(self.repo, run.call_args.kwargs["cwd"])
        hook_env = run.call_args.kwargs["env"]
        self.assertEqual("isolated", hook_env["GIT_INDEX_FILE"])
        self.assertTrue(hook_env["PRE_COMMIT_HOME"].endswith(".ai_ops\\local\\pre-commit"))

    def test_first_landing_gate_executes_validator_from_head(self) -> None:
        receipt = self.repo / "first-landing.yaml"
        receipt.write_text("receipt\n", encoding="utf-8")
        observed: list[list[str]] = []

        def git_show(_repo: Path, *args: str, text: bool = True) -> bytes:
            self.assertFalse(text)
            observed.append(list(args))
            return b"# trusted HEAD fixture\n"

        completed = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(APPLIER.builder, "_git", side_effect=git_show):
            with mock.patch.object(APPLIER.subprocess, "run", return_value=completed) as run:
                APPLIER._run_first_landing_gate(self.repo, ["existing.txt"], receipt)

        self.assertEqual(
            [
                ["show", "HEAD:00_Admin/scripts/validate_closeout_security_receipt.py"],
                ["show", "HEAD:00_Admin/scripts/target_paths.py"],
            ],
            observed,
        )
        command = run.call_args.args[0]
        self.assertIn("--first-landing", command)
        self.assertTrue(Path(command[1]).name == "validate_closeout_security_receipt.py")

    def test_windows_msys_pre_commit_launcher_failure_uses_native_runner(self) -> None:
        failed = mock.Mock(returncode=1, stdout="", stderr="NtCreateDirectoryObject: access denied")
        with mock.patch.object(APPLIER.os, "name", "nt"):
            with mock.patch.object(APPLIER.subprocess, "run", return_value=failed):
                with (
                    mock.patch.object(APPLIER.builder, "hook_snapshot", return_value={"files": []}),
                    mock.patch.object(APPLIER, "_run_native_pre_commit", return_value=(0, "native", "")) as native,
                ):
                    result = APPLIER._run_hook(self.repo, "pre-commit", {"GIT_INDEX_FILE": "isolated"})

        self.assertEqual((0, "native", ""), result)
        native.assert_called_once_with(self.repo, {"GIT_INDEX_FILE": "isolated"})

    @mock.patch.object(APPLIER, "_hook_git_env", new=lambda repo, env: env)
    @mock.patch.object(APPLIER.builder, "hook_snapshot", return_value={"files": []})
    def test_windows_msys_commit_launcher_failure_uses_native_commit_msg_and_no_verify_flag(self, _hooks) -> None:
        failed = mock.Mock(returncode=1, stdout="", stderr="NtCreateDirectoryObject: access denied")
        committed = mock.Mock(returncode=0, stdout="[main abc1234] test\n", stderr="")
        with mock.patch.object(APPLIER.os, "name", "nt"):
            with mock.patch.object(APPLIER.subprocess, "run", side_effect=[failed, committed]) as run:
                with mock.patch.object(
                    APPLIER, "_run_native_pre_commit", return_value=(0, "pre-commit checked", "")
                ) as pre_commit:
                    with mock.patch.object(
                        APPLIER, "_run_native_commit_msg_hook", return_value=(0, "commit-msg checked", "")
                    ) as commit_msg:
                        with mock.patch.object(APPLIER.builder, "index_snapshot", return_value={"paths": []}):
                            with mock.patch.object(APPLIER.builder, "projection", return_value=([], [], {})):
                                result = APPLIER._run_commit(self.repo, "test", ["existing.txt"])

        self.assertEqual(0, result[0])
        self.assertIn("native pre-commit/commit-msg fallback", result[1])
        pre_commit.assert_called_once()
        commit_msg.assert_called_once()
        commit_env = run.call_args.kwargs["env"]
        self.assertIs(pre_commit.call_args.args[1], commit_env)
        self.assertIs(commit_msg.call_args.args[2], commit_env)
        self.assertNotIn("--no-verify", run.call_args.args[0])

    @mock.patch.object(APPLIER, "_hook_git_env", new=lambda repo, env: env)
    @mock.patch.object(APPLIER.builder, "hook_snapshot", return_value={"files": []})
    def test_windows_fallback_rejects_native_hook_index_mutation(self, _hooks) -> None:
        failed = mock.Mock(returncode=1, stdout="", stderr="NtCreateDirectoryObject: access denied")
        with mock.patch.object(APPLIER.os, "name", "nt"):
            with mock.patch.object(APPLIER.subprocess, "run", return_value=failed) as run:
                with mock.patch.object(APPLIER, "_run_native_pre_commit", return_value=(0, "checked", "")):
                    with mock.patch.object(
                        APPLIER, "_run_native_commit_msg_hook", return_value=(0, "unused", "")
                    ) as commit_msg:
                        with mock.patch.object(
                            APPLIER.builder,
                            "index_snapshot",
                            side_effect=[{"paths": []}, {"paths": ["changed.txt"]}],
                        ):
                            with mock.patch.object(APPLIER.builder, "projection", return_value=([], [], {})):
                                result = APPLIER._run_commit(self.repo, "test", ["existing.txt"])

        self.assertEqual(1, result[0])
        self.assertIn("changed the index", result[2])
        self.assertEqual(1, run.call_count)
        commit_msg.assert_not_called()

    def test_windows_fallback_refuses_other_installed_commit_hooks(self) -> None:
        failed = mock.Mock(returncode=1, stdout="", stderr="NtCreateDirectoryObject")
        with mock.patch.object(APPLIER.os, "name", "nt"):
            with mock.patch.object(APPLIER, "_hook_git_env", new=lambda repo, env: env):
                with mock.patch.object(APPLIER.subprocess, "run", return_value=failed):
                    with mock.patch.object(APPLIER.builder, "hook_snapshot", return_value={
                        "files": [{"path": "post-commit"}, {"path": "prepare-commit-msg"}]
                    }):
                        with mock.patch.object(APPLIER, "_run_native_pre_commit") as native:
                            result = APPLIER._run_commit(self.repo, "test", ["existing.txt"])
        self.assertEqual(1, result[0])
        self.assertIn("post-commit", result[2])
        self.assertIn("prepare-commit-msg", result[2])
        native.assert_not_called()

    def test_native_hook_wrapper_rejects_custom_and_changed_scripts(self) -> None:
        hooks = self.repo / "test-hooks"
        hooks.mkdir()
        content = b"#!/bin/sh\ncustom security check\n"
        (hooks / "pre-commit").write_bytes(content)
        snapshot = {
            "hooks_path": str(hooks),
            "files": [{"path": "pre-commit", "sha256": BUILDER.sha256_bytes(content)}],
        }
        self.assertEqual("unsupported", APPLIER._native_hook_kind(snapshot, "pre-commit"))
        self.assertIsNotNone(APPLIER._check_native_hook_wrappers(snapshot, ("pre-commit",)))
        snapshot["files"][0]["sha256"] = "wrong"
        self.assertEqual("unsupported", APPLIER._native_hook_kind(snapshot, "pre-commit"))

    def test_native_security_hook_binds_current_head_over_inherited_value(self) -> None:
        head = "a" * 40
        gate = mock.Mock(returncode=1, stdout="", stderr="gate rejected")
        with (
            mock.patch.object(APPLIER, "_pre_commit_env", return_value={"AI_OPS_TRUSTED_HEAD": "b" * 40}),
            mock.patch.object(APPLIER.builder, "hook_snapshot", return_value={}),
            mock.patch.object(APPLIER, "_native_hook_kind", return_value="ai_ops_security"),
            mock.patch.object(APPLIER.builder, "_git", side_effect=[head, b"# HEAD validator\n"]) as git,
            mock.patch.object(APPLIER.subprocess, "run", return_value=gate) as run,
        ):
            result = APPLIER._run_native_pre_commit(self.repo, {"GIT_INDEX_FILE": "isolated"})
        self.assertEqual((1, "", "gate rejected"), result)
        self.assertEqual(head, run.call_args.kwargs["env"]["AI_OPS_TRUSTED_HEAD"])
        self.assertEqual(["show", f"{head}:00_Admin/scripts/hooks/validate_closeout_security_head.py"],
                         list(git.call_args.args[1:]))

    def test_native_hook_wrapper_recognizes_generated_pre_commit(self) -> None:
        import shlex
        import sys

        from pre_commit.util import resource_text

        hooks = self.repo / "test-hooks"
        hooks.mkdir()
        before, rest = resource_text("hook-tmpl").replace("\r\n", "\n").split("# start templated\n")
        _, after = rest.split("# end templated\n")
        content = (
            "#!/bin/sh\n" + before + "# start templated\n"
            + f"INSTALL_PYTHON={shlex.quote(sys.executable)}\n"
            + "ARGS=(hook-impl --config=.pre-commit-config.yaml --hook-type=pre-commit)\n"
            + "# end templated\n" + after
        ).encode()
        (hooks / "pre-commit").write_bytes(content)
        snapshot = {
            "hooks_path": str(hooks),
            "files": [{"path": "pre-commit", "sha256": BUILDER.sha256_bytes(content)}],
        }
        self.assertEqual("pre_commit", APPLIER._native_hook_kind(snapshot, "pre-commit"))
        snapshot["files"].append({"path": "pre-commit.legacy", "sha256": "anything"})
        self.assertEqual("unsupported", APPLIER._native_hook_kind(snapshot, "pre-commit"))

    def test_windows_fallback_runs_lfs_post_commit_and_blocks_on_failure(self) -> None:
        failed = mock.Mock(returncode=1, stdout="", stderr="NtCreateDirectoryObject")
        ok = mock.Mock(returncode=0, stdout="ok", stderr="")
        lfs_failed = mock.Mock(returncode=1, stdout="", stderr="lfs failed")
        for lfs_result in (ok, lfs_failed):
            with (
                mock.patch.object(APPLIER.os, "name", "nt"),
                mock.patch.object(APPLIER, "_hook_git_env", new=lambda repo, env: env),
                mock.patch.object(APPLIER.builder, "hook_snapshot", return_value={"files": [{"path": "post-commit"}]}),
                mock.patch.object(APPLIER, "_standard_lfs_post_commit", return_value=True),
                mock.patch.object(APPLIER.builder, "index_snapshot", return_value={}),
                mock.patch.object(APPLIER.builder, "projection", return_value=([], [], {})),
                mock.patch.object(APPLIER, "_run_native_pre_commit", return_value=(0, "", "")),
                mock.patch.object(APPLIER, "_run_native_commit_msg_hook", return_value=(0, "", "")),
                mock.patch.object(APPLIER.subprocess, "run", side_effect=[failed, ok, ok, lfs_result]) as run,
            ):
                result = APPLIER._run_commit(self.repo, "test", ["existing.txt"])
            self.assertEqual(0, result[0])  # The commit has already succeeded.
            self.assertEqual(["lfs", "post-commit"], run.call_args.args[0][-2:])
            if lfs_result.returncode:
                self.assertTrue(result[2].startswith(APPLIER.LFS_POST_COMMIT_FAILURE))
            else:
                self.assertNotIn(APPLIER.LFS_POST_COMMIT_FAILURE, result[2])

    def test_lfs_hook_recognition_rejects_modified_content(self) -> None:
        hooks = self.repo / "test-hooks"
        hooks.mkdir()
        content = b"#!/bin/sh\nexit 0\n"
        (hooks / "post-commit").write_bytes(content)
        snapshot = {
            "hooks_path": str(hooks),
            "files": [{"path": "post-commit", "sha256": BUILDER.sha256_bytes(content)}],
        }
        self.assertFalse(APPLIER._standard_lfs_post_commit(snapshot))

    def test_hook_failure_detail_keeps_stdout_and_stderr(self) -> None:
        self.assertEqual(
            "stdout: hook output\nstderr: launcher output",
            APPLIER._hook_failure_detail("hook output\n", "launcher output\n"),
        )
        self.assertEqual("no hook diagnostics captured", APPLIER._hook_failure_detail("", ""))

    def test_builder_and_applier_bind_exact_tree_and_preserve_unrelated_stage(self) -> None:
        (self.repo / "unrelated.txt").write_text("unrelated\n", encoding="utf-8")
        self._git("add", "--", "unrelated.txt")
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        (self.repo / "new.txt").write_text("new\n", encoding="utf-8")
        packet = BUILDER.build_packet(
            self.repo,
            ["existing.txt", "new.txt"],
            "apply packet test",
            self.repo / "packets",
            allow_fixture_defaults=True,
        )
        commit_sha = APPLIER.apply_packet(packet, self._approval(packet))
        self.assertEqual(40, len(commit_sha))
        committed = self._git("diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD").splitlines()
        self.assertEqual(["existing.txt", "new.txt"], committed)
        self.assertEqual(["unrelated.txt"], self._git("diff", "--cached", "--name-only").splitlines())
        packet_data = yaml.safe_load(packet.read_text(encoding="utf-8"))
        self.assertEqual("APPLIED", packet_data["state"])
        self.assertTrue(packet_data["result"]["index_match"])
        self.assertTrue(packet_data["result"]["push_allowed"])
        self.assertEqual(commit_sha, APPLIER.verify_push_ready(packet))

    def test_multiline_commit_message_normalizes_body_trailer_and_crlf(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        message = "  subject  \r\n\r\nBody line  \r\nCo-Authored-By: Test <test@example.invalid>\r\n"
        expected = "  subject\n\nBody line\nCo-Authored-By: Test <test@example.invalid>"
        self.assertEqual(expected, BUILDER.normalize_commit_message(message))
        packet = BUILDER.build_packet(
            self.repo, ["existing.txt"], message, self.repo / "packets", allow_fixture_defaults=True
        )
        packet_data = yaml.safe_load(packet.read_text(encoding="utf-8"))
        self.assertEqual(expected, packet_data["commit_message"])
        commit_sha = APPLIER.apply_packet(packet, self._approval(packet))
        self.assertEqual(commit_sha, self._git("rev-parse", "HEAD"))
        self.assertEqual(expected, BUILDER.normalize_commit_message(APPLIER._read_commit_message(self.repo)))

    def test_builder_preserves_nonignored_untracked_path_outside_include(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        (self.repo / "stray.txt").write_text("not approved\n", encoding="utf-8")
        packet = BUILDER.build_packet(
            self.repo, ["existing.txt"], "stray file test", self.repo / "packets", allow_fixture_defaults=True
        )
        packet_data = yaml.safe_load(packet.read_text(encoding="utf-8"))
        self.assertEqual(["stray.txt"], packet_data["exclude"])
        self.assertEqual("baseline", self._git("log", "-1", "--pretty=%s"))
        self.assertEqual("", self._git("diff", "--cached", "--name-only"))

    def test_packet_tamper_is_rejected_before_repository_mutation(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        packet = BUILDER.build_packet(
            self.repo, ["existing.txt"], "tamper test", self.repo / "packets", allow_fixture_defaults=True
        )
        approval = self._approval(packet)
        packet_data = yaml.safe_load(packet.read_text(encoding="utf-8"))
        packet_data["commit_message"] = "tampered"
        packet.write_text(yaml.safe_dump(packet_data, sort_keys=False), encoding="utf-8")
        with self.assertRaises(BUILDER.PacketError):
            APPLIER.apply_packet(packet, approval)
        self.assertEqual("baseline", self._git("log", "-1", "--pretty=%s"))
        self.assertEqual("", self._git("diff", "--cached", "--name-only"))

    def test_projection_drift_invalidates_before_staging(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        packet = BUILDER.build_packet(
            self.repo, ["existing.txt"], "drift test", self.repo / "packets", allow_fixture_defaults=True
        )
        (self.repo / "existing.txt").write_text("drifted\n", encoding="utf-8")
        with self.assertRaises(BUILDER.PacketError):
            APPLIER.apply_packet(packet, self._approval(packet))
        packet_data = yaml.safe_load(packet.read_text(encoding="utf-8"))
        self.assertEqual("INVALIDATED", packet_data["state"])
        self.assertEqual("", self._git("diff", "--cached", "--name-only"))

    def test_builder_rejects_symlink_include(self) -> None:
        target = self.repo / "existing.txt"
        link = self.repo / "link.txt"
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are unavailable in this test environment")
        with self.assertRaises(BUILDER.PacketError):
            BUILDER.build_packet(
                self.repo, ["link.txt"], "symlink test", self.repo / "packets", allow_fixture_defaults=True
            )

    def test_hook_mutation_invalidates_before_commit(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        hook = self.repo / ".git" / "hooks" / "pre-commit"
        hook.write_text(
            "#!/usr/bin/env python\nimport sys\nsys.exit(0)\n",
            encoding="utf-8",
        )
        if os.name != "nt":
            hook.chmod(0o755)
        packet = BUILDER.build_packet(
            self.repo, ["existing.txt"], "hook test", self.repo / "packets", allow_fixture_defaults=True
        )
        hook.write_text("#!/bin/sh\nprintf 'mutated hook\\n' >> existing.txt\nexit 0\n", encoding="utf-8")
        with self.assertRaises(BUILDER.PacketError):
            APPLIER.apply_packet(packet, self._approval(packet))
        packet_data = yaml.safe_load(packet.read_text(encoding="utf-8"))
        self.assertEqual("INVALIDATED", packet_data["state"])

    def test_policy_snapshot_binds_head_bytes(self) -> None:
        snapshot = BUILDER.policy_snapshot(self.repo)
        self.assertEqual("target_HEAD", snapshot["source"])
        self.assertEqual(
            BUILDER.sha256_bytes(
                bytes(
                    BUILDER._git(
                        self.repo,
                        "show",
                        "HEAD:00_Admin/configs/closeout_security_tiers.yaml",
                        text=False,
                    )
                )
            ),
            snapshot["sha256"],
        )

    def test_workflow_packet_requires_generated_manifest(self) -> None:
        (self.repo / ".ai_ops" / "workflows").mkdir(parents=True)
        workflow = self.repo / ".ai_ops" / "workflows" / "closeout.md"
        workflow.write_text("changed\n", encoding="utf-8")
        with self.assertRaises(BUILDER.PacketError):
            BUILDER.build_packet(
                self.repo,
                [".ai_ops/workflows/closeout.md"],
                "coupling test",
                self.repo / "packets",
                allow_fixture_defaults=True,
            )

    def test_approval_base_binding_is_required(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        packet = BUILDER.build_packet(
            self.repo, ["existing.txt"], "approval binding", self.repo / "packets", allow_fixture_defaults=True
        )
        approval = yaml.safe_load(self._approval(packet).read_text(encoding="utf-8"))
        approval.pop("head")
        approval_path = packet.parent / "approval-bad.yaml"
        approval_path.write_text(yaml.safe_dump(approval, sort_keys=False), encoding="utf-8")
        with self.assertRaises(BUILDER.PacketError):
            APPLIER.apply_packet(packet, approval_path)

    def test_applier_recomputes_cost_limits_from_observed_projection(self) -> None:
        packet = {
            "routing_contract": {
                "limits": {
                    "repositories": 1,
                    "roots_per_repository": 1,
                    "files": 1,
                    "bytes_searched": 10,
                    "elapsed_seconds": 120,
                }
            }
        }
        observed = {
            "repositories": 1,
            "roots_per_repository": 1,
            "files": 2,
            "bytes_searched": 10,
            "elapsed_seconds": 0,
        }
        exceeded = APPLIER._recomputed_exceeded(packet, observed, APPLIER.datetime.now(APPLIER.timezone.utc))
        self.assertEqual({"files": {"limit": 1, "observed": 2}}, exceeded)

    def test_cost_mismatch_preserves_parked_state(self) -> None:
        routing = self.repo / "00_Admin" / "configs" / "context_routing.yaml"
        routing.write_text(
            yaml.safe_dump(
                {
                    "version": "test",
                    "closeout_packet": {
                        "version": "test",
                        "packet_root": "packets",
                        "limits": {
                            "repositories": 1,
                            "roots_per_repository": 8,
                            "files": 1,
                            "bytes_searched": 100000,
                            "elapsed_seconds": 120,
                        },
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        (self.repo / "second.txt").write_text("second\n", encoding="utf-8")
        packet = BUILDER.build_packet(
            self.repo,
            ["00_Admin/configs/context_routing.yaml", "existing.txt", "second.txt"],
            "park test",
            self.repo / "packets",
            allow_fixture_defaults=True,
        )
        packet_data = yaml.safe_load(packet.read_text(encoding="utf-8"))
        packet_data["state"] = "PENDING"
        packet_data["approval_contract"]["packet_state"] = "PENDING"
        packet_data["cost_profile"]["exceeded"]["files"]["observed"] = 3
        digest = BUILDER.packet_digest(packet_data)
        packet_data["packet_sha256"] = digest
        packet_data["prepared_packet_sha256"] = digest
        packet.write_text(yaml.safe_dump(packet_data, sort_keys=False), encoding="utf-8")
        with self.assertRaises(BUILDER.PacketError):
            APPLIER.apply_packet(packet, self._approval(packet))
        self.assertEqual("PARKED", yaml.safe_load(packet.read_text(encoding="utf-8"))["state"])

    def test_post_commit_worktree_drift_blocks_push(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        packet = BUILDER.build_packet(
            self.repo,
            ["existing.txt"],
            "post commit drift",
            self.repo / "packets",
            allow_fixture_defaults=True,
        )
        original_commit = APPLIER._run_commit

        def commit_then_drift(
            repo: Path, message: str, paths: list[str], hooks_path: Path | None = None
        ) -> tuple[int, str, str]:
            result = original_commit(repo, message, paths, hooks_path)
            (repo / "existing.txt").write_text("post-commit drift\n", encoding="utf-8")
            return result

        APPLIER._run_commit = commit_then_drift
        try:
            with self.assertRaises(BUILDER.PacketError):
                APPLIER.apply_packet(packet, self._approval(packet))
        finally:
            APPLIER._run_commit = original_commit
        packet_data = yaml.safe_load(packet.read_text(encoding="utf-8"))
        self.assertEqual("FAILED", packet_data["state"])
        self.assertNotIn("push_allowed", packet_data["result"])
        self.assertIn("do not push until verify-push succeeds", packet_data["result"]["recovery"])

    def test_executed_pre_commit_hook_mutation_is_rejected_before_commit(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        hook = self.repo / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        packet = BUILDER.build_packet(
            self.repo,
            ["existing.txt"],
            "executed hook test",
            self.repo / "packets",
            allow_fixture_defaults=True,
        )
        def mutate(repo: Path, _hook_name: str, env: dict[str, str] | None = None) -> tuple[int, str, str]:
            (repo / "existing.txt").write_text("hook mutation\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "--", "existing.txt"], env=env, check=True)
            return 0, "", ""

        with mock.patch.object(APPLIER, "_run_hook", side_effect=mutate):
            with self.assertRaises(BUILDER.PacketError):
                APPLIER.apply_packet(packet, self._approval(packet))
        self.assertEqual("baseline", self._git("log", "-1", "--pretty=%s"))
        self.assertEqual("", self._git("diff", "--cached", "--name-only"))

    def test_rejecting_commit_msg_hook_blocks_commit(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        hook = self.repo / ".git" / "hooks" / "commit-msg"
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        if os.name != "nt":
            hook.chmod(0o755)
        packet = BUILDER.build_packet(
            self.repo,
            ["existing.txt"],
            "rejecting commit message hook",
            self.repo / "packets",
            allow_fixture_defaults=True,
        )
        with self.assertRaises(BUILDER.PacketError):
            APPLIER.apply_packet(packet, self._approval(packet))
        self.assertEqual("baseline", self._git("log", "-1", "--pretty=%s"))
        self.assertEqual("", self._git("diff", "--cached", "--name-only"))

    def test_native_second_pre_commit_mutation_is_rejected_before_commit(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        hook = self.repo / ".git" / "hooks" / "pre-commit"
        hook.write_text("hook placeholder\n", encoding="utf-8")
        packet = BUILDER.build_packet(
            self.repo,
            ["existing.txt"],
            "native hook guard",
            self.repo / "packets",
            allow_fixture_defaults=True,
        )
        calls = 0

        def mutate_on_second(
            repo: Path, _hook_name: str, env: dict[str, str] | None = None
        ) -> tuple[int, str, str]:
            nonlocal calls
            calls += 1
            if calls == 2:
                (repo / "existing.txt").write_text("native mutation\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(repo), "add", "--", "existing.txt"], env=env, check=True)
            return 0, "", ""

        with mock.patch.object(APPLIER, "_run_hook", side_effect=mutate_on_second):
            with self.assertRaises(BUILDER.PacketError) as context:
                APPLIER.apply_packet(packet, self._approval(packet))
        self.assertIn("pre-commit hook changed the real index before commit", str(context.exception))
        self.assertEqual(2, calls)
        self.assertEqual("baseline", self._git("log", "-1", "--pretty=%s"))
        self.assertEqual("", self._git("diff", "--cached", "--name-only"))

    def test_harmless_pre_commit_hook_allows_approved_commit(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        hook = self.repo / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        packet = BUILDER.build_packet(
            self.repo,
            ["existing.txt"],
            "harmless hook",
            self.repo / "packets",
            allow_fixture_defaults=True,
        )
        original_commit = APPLIER._run_commit

        def commit_without_sandbox_shell(
            repo: Path, message: str, paths: list[str], hooks_path: Path | None = None
        ) -> tuple[int, str, str]:
            self.assertIsNone(hooks_path)
            hook.unlink()
            try:
                return original_commit(repo, message, paths, hooks_path)
            finally:
                hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

        with mock.patch.object(APPLIER, "_run_hook", return_value=(0, "", "")) as run_hook:
            with mock.patch.object(APPLIER, "_run_commit", side_effect=commit_without_sandbox_shell):
                commit_sha = APPLIER.apply_packet(packet, self._approval(packet))
        self.assertEqual(commit_sha, self._git("rev-parse", "HEAD"))
        self.assertEqual("harmless hook", self._git("log", "-1", "--pretty=%s"))
        self.assertEqual(2, run_hook.call_count)

    def test_copied_commit_msg_hook_rejection_blocks_commit(self) -> None:
        (self.repo / "existing.txt").write_text("changed\n", encoding="utf-8")
        pre_commit = self.repo / ".git" / "hooks" / "pre-commit"
        pre_commit.write_text("hook placeholder\n", encoding="utf-8")
        commit_msg = self.repo / ".git" / "hooks" / "commit-msg"
        commit_msg.write_text("#!/bin/sh\nprintf 'commit-msg rejected\\n' >&2\nexit 1\n", encoding="utf-8")
        packet = BUILDER.build_packet(
            self.repo,
            ["existing.txt"],
            "copied commit message rejection",
            self.repo / "packets",
            allow_fixture_defaults=True,
        )
        def reject_commit(
            _repo: Path, _message: str, _paths: list[str], hooks_path: Path | None = None
        ) -> tuple[int, str, str]:
            self.assertIsNone(hooks_path)
            return 1, "", "commit-msg rejected"

        with mock.patch.object(APPLIER, "_run_hook", return_value=(0, "", "")):
            with mock.patch.object(APPLIER, "_run_commit", side_effect=reject_commit):
                with self.assertRaises(BUILDER.PacketError) as context:
                    APPLIER.apply_packet(packet, self._approval(packet))
        self.assertIn("commit-msg rejected", str(context.exception))
        self.assertEqual("baseline", self._git("log", "-1", "--pretty=%s"))
        self.assertEqual("", self._git("diff", "--cached", "--name-only"))


if __name__ == "__main__":
    unittest.main()
