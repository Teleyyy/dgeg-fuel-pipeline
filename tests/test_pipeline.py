from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
import zipfile

from assemble_panel import assemble
from pipeline import KEY, make_bundle, normalise, verify_bundle


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "synthetic_snapshot.csv"
CAPTURE = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)


class SnapshotTests(unittest.TestCase):
    def test_build_verifies_and_keeps_stable_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dgeg-2026-01-01.zip"
            meta = make_bundle(EXAMPLE.read_bytes(), CAPTURE, path, synthetic=True)
            verified, panel = verify_bundle(path)
            self.assertEqual(verified, meta)
            self.assertEqual(meta["rows"], 8)
            self.assertEqual(meta["stations"], 2)
            self.assertFalse(panel.duplicated(KEY).any())
            self.assertEqual(len(meta["rows_by_fuel"]), 4)
            self.assertEqual(len(assemble([path], require_live=False)), 8)
            with self.assertRaisesRegex(ValueError, "live DGEG"):
                verify_bundle(path, require_live=True)

    def test_corruption_and_repeated_snapshot_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dgeg-2026-01-01.zip"
            make_bundle(EXAMPLE.read_bytes(), CAPTURE, path, synthetic=True)
            with self.assertRaisesRegex(ValueError, "more than once"):
                assemble([path, path], require_live=False)
            with zipfile.ZipFile(path) as old:
                manifest = old.read("manifest.json")
            with zipfile.ZipFile(path, "w") as corrupted:
                corrupted.writestr("manifest.json", manifest)
                corrupted.writestr("prices.parquet", b"modified")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                verify_bundle(path)

    def test_incomplete_export_and_conflicting_duplicates_are_rejected(self):
        lines = EXAMPLE.read_bytes().splitlines(keepends=True)
        with self.assertRaisesRegex(ValueError, "all four"):
            normalise(b"".join(lines[:2]), CAPTURE, EXAMPLE.name)
        contradictory = lines[1].replace(b"1,719", b"1,999")
        with self.assertRaisesRegex(ValueError, "Conflicting prices"):
            normalise(EXAMPLE.read_bytes() + contradictory, CAPTURE, EXAMPLE.name)
