"""Focused closeout pre-pass rendering tests."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "closeout_security_prepass", ROOT / "00_Admin/scripts/closeout_security_prepass.py"
)
assert SPEC is not None and SPEC.loader is not None
PREPASS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PREPASS)


class ReviewerGuidanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = {
            "tiers": {
                "T0": {
                    "path_prefixes": ["90_Sandbox/"],
                    "allowed_extensions": [".md"],
                    "reviewer_model": "tier0-model",
                    "reviewer_runtime": "tier0-runtime",
                    "reviewer_guidance": "Read the record for completeness.",
                },
                "T1": {
                    "path_prefixes": [""],
                    "reviewer_model": "tier1-model",
                    "reviewer_runtime": "tier1-runtime",
                    "reviewer_guidance": "Inspect the source and validate its behavior.",
                },
            },
            "forced_t2_files": [],
            "forced_t2_prefixes": [],
        }

    def test_t0_candidate_uses_final_t1_guidance(self) -> None:
        assignment = PREPASS._reviewer_assignment(
            "90_Sandbox/candidate.md", "candidate", self.config
        )

        self.assertEqual("T1", assignment["tier"])
        self.assertEqual("tier1-model", assignment["reviewer_model"])
        self.assertEqual("tier1-runtime", assignment["reviewer_runtime"])
        self.assertEqual(
            "Inspect the source and validate its behavior.",
            assignment["reviewer_guidance"],
        )

    def test_mixed_tier_packet_keeps_guidance_with_its_own_row(self) -> None:
        low = PREPASS._reviewer_assignment("90_Sandbox/note.md", "clean", self.config)
        high = PREPASS._reviewer_assignment("00_Admin/tool.py", "clean", self.config)
        rows = [
            {
                "path": "90_Sandbox/note.md",
                "sha256": "a" * 64,
                "revision_basis": "staged",
                "tier": low["tier"],
                "file_kind": "text",
                "prepass_status": "clean",
                "finding_refs": [],
                "content": "low-tier note",
                "_reviewer_guidance": low["reviewer_guidance"],
            },
            {
                "path": "00_Admin/tool.py",
                "sha256": "b" * 64,
                "revision_basis": "staged",
                "tier": high["tier"],
                "file_kind": "text",
                "prepass_status": "clean",
                "finding_refs": [],
                "content": "high-tier source",
                "_reviewer_guidance": high["reviewer_guidance"],
            },
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            packet_path = Path(temp_dir) / "review.md"
            PREPASS.build_packet(rows, packet_path, 20000)
            packet = packet_path.read_text(encoding="utf-8")

        low_start = packet.index("## `90_Sandbox/note.md`")
        high_start = packet.index("## `00_Admin/tool.py`")
        low_section = packet[low_start:high_start]
        high_section = packet[high_start:]
        self.assertIn("- tier: `T0`", low_section)
        self.assertIn("reviewer_guidance: Read the record for completeness.", low_section)
        self.assertNotIn("Inspect the source and validate its behavior.", low_section)
        self.assertIn("- tier: `T1`", high_section)
        self.assertIn("reviewer_guidance: Inspect the source and validate its behavior.", high_section)
        self.assertNotIn("Read the record for completeness.", high_section)


if __name__ == "__main__":
    unittest.main()
