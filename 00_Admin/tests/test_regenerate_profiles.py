"""Tests for agent-file generation and drift checks in regenerate_profiles.py."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "00_Admin/scripts/regenerate_profiles.py"
BASE = Path("02_Modules/01_agent_profiles/base")
SPEC = importlib.util.spec_from_file_location("regenerate_profiles_under_test", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


class RegenerateProfilesTests(unittest.TestCase):
    """End-to-end runs against a disposable workspace/ai_ops copy."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name).resolve() / "workspace"
        self.repo = self.workspace / "ai_ops"
        (self.repo / "00_Admin/scripts").mkdir(parents=True)
        shutil.copy(SCRIPT, self.repo / "00_Admin/scripts")
        shutil.copytree(ROOT / BASE, self.repo / BASE)
        (self.repo / "plugins/ai-ops-governance/agents").mkdir(parents=True)
        self.installed = self.workspace / ".claude/agents"
        result = self.run_script()
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def run_script(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(self.repo / "00_Admin/scripts/regenerate_profiles.py"), *args],
            text=True, capture_output=True, check=False,
        )

    def install(self) -> None:
        shutil.copytree(self.repo / ".claude/agents", self.installed)

    def agent(self, name: str, native: bool = True) -> tuple[dict, str]:
        folder = ".claude/agents" if native else "plugins/ai-ops-governance/agents"
        text = (self.repo / folder / f"{name}.md").read_text(encoding="utf-8")
        return MODULE.yaml.safe_load(text.split("---")[1]), text

    def test_generation_never_writes_outside_the_repo(self) -> None:
        self.assertEqual(["ai_ops"], [path.name for path in self.workspace.iterdir()])

    def test_absent_workspace_copies_are_skipped(self) -> None:
        self.assertEqual(0, self.run_script("--check").returncode)

    def test_current_workspace_copies_pass(self) -> None:
        self.install()
        self.assertEqual(0, self.run_script("--check").returncode)

    def test_stale_workspace_copy_fails_check_and_is_left_untouched(self) -> None:
        self.install()
        stale = self.installed / "ai-ops-reviewer.md"
        stale.write_text("old\n", encoding="utf-8")
        result = self.run_script("--check")
        self.assertEqual(1, result.returncode)
        self.assertIn(str(stale), result.stdout)
        self.assertEqual("old\n", stale.read_text(encoding="utf-8"))
        self.assertEqual(0, self.run_script("--check", "--tracked-only").returncode)
        self.assertEqual(0, self.run_script().returncode)
        self.assertEqual("old\n", stale.read_text(encoding="utf-8"))

    def test_stale_repo_copies_fail_check(self) -> None:
        for folder in (".claude/agents", "plugins/ai-ops-governance/agents"):
            with self.subTest(folder=folder):
                target = self.repo / folder / "ai-ops-linter.md"
                original = target.read_bytes()
                target.write_text("old\n", encoding="utf-8")
                self.assertEqual(1, self.run_script("--check").returncode)
                target.write_bytes(original)

    def test_only_the_native_reviewer_can_write(self) -> None:
        native, text = self.agent("ai-ops-reviewer")
        self.assertIn("Write", native["tools"])
        self.assertNotIn("Edit", native["tools"])
        self.assertEqual("default", native["permissionMode"])
        self.assertIn("write the review report under the sandbox only; change nothing else", text)
        self.assertNotIn("No file writes permitted", text)
        self.assertIn("PreToolUse", native["hooks"])
        plugin, _ = self.agent("ai-ops-reviewer", native=False)
        self.assertNotIn("Write", plugin["tools"])
        self.assertEqual("plan", plugin["permissionMode"])

    def test_native_reviewer_without_the_guard_stays_read_only(self) -> None:
        text = MODULE.render_native_agent_file(
            "ai-ops-reviewer", MODULE.ROLE_SPECS["ai-ops-reviewer"], "h", "t", 20, slot_hooks=None
        )
        frontmatter = MODULE.yaml.safe_load(text.split("---")[1])
        self.assertNotIn("Write", frontmatter["tools"])
        self.assertEqual("plan", frontmatter["permissionMode"])

    @unittest.skipUnless(shutil.which("bash"), "the frontmatter guard runs under bash")
    def test_reviewer_guard_allows_report_areas_in_either_path_style(self) -> None:
        command = MODULE.HOOK_COMMANDS["reviewer_write_guard_v1"]
        cases = {
            "C:\\repo\\.ai_ops\\local\\r.md": 0,
            "C:\\repo\\90_Sandbox\\r.md": 0,
            "/repo/.ai_ops/local/r.md": 0,
            "C:\\repo\\00_Admin\\r.md": 2,
            "C:\\repo\\.ai_ops\\workflows\\r.md": 2,
            "C:\\repo\\90_Sandbox\\..\\00_Admin\\r.md": 2,
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                result = subprocess.run(
                    [shutil.which("bash"), "-c", command],
                    input=json.dumps({"tool_input": {"file_path": path}}),
                    text=True, capture_output=True, check=False,
                )
                self.assertEqual(expected, result.returncode, result.stderr)

    def test_researcher_is_read_only(self) -> None:
        for native in (True, False):
            frontmatter, _ = self.agent("ai-ops-researcher", native)
            self.assertEqual(["Read", "Grep", "Glob", "LS"], frontmatter["tools"])

    def test_native_files_carry_the_return_format_and_default_wording(self) -> None:
        for role in MODULE.ROLE_SPECS:
            with self.subTest(role=role):
                _, text = self.agent(role)
                self.assertIn("## How You Report to the Lead Agent", text)
                self.assertIn("Disposition: completed | blocked | partial | failed", text)
                self.assertIn("not enforcement", text)

    def test_no_role_preloads_a_skill_that_cannot_preload(self) -> None:
        blocked = {
            path.stem
            for path in (ROOT / ".ai_ops/workflows").glob("*.md")
            if re.search(r"^\s+disable-model-invocation: true", path.read_text(encoding="utf-8"), re.MULTILINE)
        }
        self.assertIn("lint", blocked)
        for role, spec in MODULE.ROLE_SPECS.items():
            with self.subTest(role=role):
                self.assertEqual(set(), blocked & set(spec.skills))


if __name__ == "__main__":
    unittest.main()
