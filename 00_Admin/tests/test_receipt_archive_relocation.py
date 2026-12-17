"""Receipt-bound archive resolution tests."""
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import complete_future_work as completion


class ReceiptArchiveRelocationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = "90_Sandbox/ai_workbooks/wb_bundle/review.md"
        self.destination = "99_Trash/wb_bundle/review.md"
        self.digest = hashlib.sha256(b"review evidence").hexdigest()
        self.target = self.root / self.destination
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b"review evidence")
        self.manifest = self.target.parent / "receipt_relocation.yaml"
        self.row = {"source": self.source, "destination": self.destination, "sha256": self.digest}
        self.write_manifest([self.row])

    def write_manifest(self, rows):
        self.manifest.write_text(yaml.safe_dump({"version": "1.0.0", "entries": rows}), encoding="utf8")

    def resolve(self):
        return completion._receipt_evidence_path(self.root, self.source, self.digest)

    def test_resolves_verified_archive(self):
        self.assertEqual(self.resolve(), self.target.resolve())

    def test_original_takes_precedence_and_cannot_be_tampered(self):
        original = self.root / self.source
        original.parent.mkdir(parents=True)
        original.write_bytes(b"tampered")
        with self.assertRaises(completion.CompletionError):
            self.resolve()
        original.write_bytes(b"review evidence")
        self.assertEqual(self.resolve(), original.resolve())

    def test_rejects_changed_archive_or_missing_manifest(self):
        self.target.write_bytes(b"tampered")
        with self.assertRaises(completion.CompletionError):
            self.resolve()
        self.manifest.unlink()
        with self.assertRaises(completion.CompletionError):
            self.resolve()

    def test_rejects_duplicate_or_mismatched_bindings(self):
        for rows in ([self.row, self.row], [dict(self.row, sha256="0" * 64)]):
            self.write_manifest(rows)
            with self.assertRaises(completion.CompletionError):
                self.resolve()

    def test_rejects_destination_outside_group(self):
        outside = self.root / "99_Trash/other/review.md"
        outside.parent.mkdir()
        outside.write_bytes(b"review evidence")
        self.write_manifest([dict(self.row, destination="99_Trash/other/review.md")])
        with self.assertRaises(completion.CompletionError):
            self.resolve()
        self.write_manifest([dict(self.row, destination="../review.md")])
        with self.assertRaises(completion.CompletionError):
            self.resolve()

    def test_standalone_workbook_group(self):
        source = "90_Sandbox/ai_workbooks/wb_single.md"
        folder = self.root / "99_Trash/wb_single"
        folder.mkdir()
        (folder / "wb_single.md").write_bytes(b"review evidence")
        (folder / "receipt_relocation.yaml").write_text(yaml.safe_dump({
            "version": "1.0.0",
            "entries": [{"source": source, "destination": "99_Trash/wb_single/wb_single.md",
                         "sha256": self.digest}],
        }), encoding="utf8")
        self.assertEqual(completion._receipt_evidence_path(self.root, source, self.digest),
                         (folder / "wb_single.md").resolve())


if __name__ == "__main__":
    unittest.main()
