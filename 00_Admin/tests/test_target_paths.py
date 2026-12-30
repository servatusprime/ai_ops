"""Contract tests for safe workspace-root derivation."""

from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "target_paths", ROOT / "00_Admin/scripts/target_paths.py"
)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class TargetPathsTests(unittest.TestCase):
    def test_absolute_repo_root_does_not_require_workspace_inference(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            repo = Path(temp_dir)
            (repo / ".git").mkdir()
            with mock.patch.object(MODULE, "default_workspace_root", side_effect=AssertionError):
                self.assertEqual(repo.resolve(), MODULE.resolve_repo_root(repo))

    def test_absolute_input_paths_do_not_require_workspace_inference(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            existing = root / "input.yaml"
            existing.write_text("value: true\n", encoding="utf-8")
            missing = root / "future.yaml"
            with mock.patch.object(MODULE, "default_workspace_root", side_effect=AssertionError):
                self.assertEqual(existing.resolve(), MODULE.resolve_input_path(existing))
                self.assertEqual(missing.resolve(), MODULE.resolve_input_path(missing, must_exist=False))

    def test_shallow_script_path_fails_closed_with_context(self) -> None:
        with self.assertRaisesRegex(ValueError, "cannot derive workspace root"):
            shallow = Path("/") / "script.py"
            if os.name == "nt":
                shallow = Path("C:/script.py")
            MODULE.default_workspace_root(shallow)


    def test_name_only_parser_preserves_non_ascii_tabs_and_newlines(self) -> None:
        path = "00_Admin/policies/ñ\tname\n.md"
        self.assertEqual([path], MODULE.parse_name_only_z(path.encode("utf-8") + b"\0"))

    def test_name_status_parser_preserves_exact_path_and_status(self) -> None:
        payload = b"M\0" + "dir/ñ\tfile.md".encode("utf-8") + b"\0D\0old\nname.md\0"
        self.assertEqual(
            {"dir/ñ\tfile.md": "M", "old\nname.md": "D"},
            MODULE.parse_name_status_z(payload),
        )

    def test_casefold_collision_is_rejected(self) -> None:
        payload = b"00_Admin/policies/Rule.md\0" + b"00_admin/policies/rule.md\0"
        with self.assertRaisesRegex(ValueError, "case-colliding"):
            MODULE.parse_name_only_z(payload)

    def test_literal_backslash_is_rejected_before_path_identity_can_collapse(self) -> None:
        with self.assertRaisesRegex(ValueError, "literal backslash"):
            MODULE.parse_name_only_z(b"00_Admin\\policies\\rule.md\0")

        with self.assertRaisesRegex(ValueError, "literal backslash"):
            MODULE.parse_name_status_z(b"M\00000_Admin\\policies\\rule.md\0")

    def test_protected_prefix_matching_is_case_insensitive_and_unicode_safe(self) -> None:
        self.assertTrue(MODULE.path_is_protected("00_admin/POLICIES/ñ.md", set(), ("00_Admin/policies/",)))
        self.assertTrue(MODULE.path_is_protected(".GITHOOKS/pre-commit", set(), (".githooks/",)))
        self.assertFalse(MODULE.path_is_protected("src/unrelated.py", set(), ("00_Admin/policies/",)))


if __name__ == "__main__":
    unittest.main()
