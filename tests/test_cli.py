"""Call the actual CLI with generated files, including Windows-safe unusual names."""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from fitsend import cli


class CommandLine(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "Računi & photos"
        self.root.mkdir()
        self.destination = self.root / "Sent copies"
        self.photo = self.root / "Šuma 1 & $5.png"
        self.doc = self.root / "Trip (2).pdf"
        Image.frombytes("RGB", (256, 256), random.Random(17).randbytes(256 * 256 * 3)).save(
            self.photo
        )
        Image.new("RGB", (16, 16), "navy").save(self.doc, "PDF")

    def invoke(self, *args, status=0):
        proc = subprocess.run(
            [sys.executable, "-m", "fitsend", *map(str, args)],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            check=False,
            encoding="utf-8",
            env={**os.environ, "PYTHONUTF8": "1"},
            timeout=30,
        )
        self.assertNotIn("Traceback", proc.stderr)
        self.assertEqual(proc.returncode, status, proc.stderr)
        return proc

    def test_help_version_and_usage(self):
        self.assertIn("prepare", self.invoke("--help").stdout.lower())
        self.assertIn("FitSend", self.invoke("--version").stdout)
        self.assertIn("file", self.invoke(status=2).stderr)
        self.invoke("--install-sendto", self.photo, status=2)
        self.invoke("--remove-sendto", "--json", status=2)
        self.invoke("--limit-mb", "nan", self.photo, status=2)

    def test_exact_decimal_budget(self):
        for text, expected in {
            ".000001": 1,
            "7.5": 7_500_000,
            "25": 25_000_000,
            "1000": 1_000_000_000,
        }.items():
            self.assertEqual(cli.parse_mb(text), expected)
        for text in ["1e6", "0", "infinity", "-1", "25.0000001", "1,5", "1000.000001", ""]:
            with self.assertRaises(argparse.ArgumentTypeError):
                cli.parse_mb(text)
        self.assertEqual(cli.mb(1), "0.000001 MB")
        self.assertEqual(cli.mb(25_000_000), "25 MB")

    def test_small_selection_and_repeat_runs(self):
        args = ("--output", self.destination, "--", self.photo, self.doc)
        first = self.invoke(*args).stdout
        self.assertIn("25 MB", first)
        self.assertIn("256 x 256 px", first)
        self.assertIn("Nothing sent", first)
        self.assertIn("metadata", first)
        second = self.invoke(*args).stdout
        self.assertNotEqual(first, second)
        batches = list(self.destination.iterdir())
        self.assertEqual(len(batches), 2)
        for batch in batches:
            for file in (self.photo, self.doc):
                self.assertEqual((batch / "Part 01" / file.name).read_bytes(), file.read_bytes())

    def test_constrained_json_report_matches_disk(self):
        original = self.photo.read_bytes()
        args = (
            "--limit-mb",
            "0.065",
            "--no-split",
            "--json",
            "-o",
            self.destination,
            self.photo,
            self.doc,
        )
        report = json.loads(self.invoke(*args).stdout)
        self.assertEqual(report["limit_bytes"], 65_000)
        self.assertLessEqual(report["total_bytes"], 65_000)
        self.assertEqual(len(report["groups"]), 1)
        group = report["groups"][0]
        self.assertEqual(report["total_bytes"], group["total_bytes"])
        files = group["files"]
        self.assertEqual(len(files), 2)
        for file in files:
            path = Path(file["path"])
            self.assertTrue(path.is_absolute())
            self.assertEqual(path.parent, Path(group["folder"]))
            self.assertEqual(file["size_bytes"], path.stat().st_size)
        self.assertGreaterEqual(files[0]["quality"], 72)
        with Image.open(files[0]["path"]) as saved:
            self.assertEqual(saved.format, "JPEG")
            saved.verify()
        self.assertIsNone(files[1]["quality"])
        self.assertEqual(Path(files[1]["path"]).read_bytes(), self.doc.read_bytes())
        self.assertEqual(self.photo.read_bytes(), original)

    def test_pdf_split_and_fail_without_residue(self):
        second = self.root / "another.pdf"
        second.write_bytes(self.doc.read_bytes())
        size = self.doc.stat().st_size
        args = (
            "--limit-mb",
            f"{size / 1_000_000:.6f}",
            "--output",
            self.destination,
            "--json",
            self.doc,
            second,
        )
        failure = self.invoke("--no-split", *args, status=1)
        self.assertFalse(failure.stdout)
        self.assertIn("split", failure.stderr.lower())
        self.assertFalse(self.destination.exists() and list(self.destination.iterdir()))
        result = json.loads(self.invoke(*args).stdout)
        self.assertEqual([group["total_bytes"] for group in result["groups"]], [size, size])

    def test_bad_input_reports_action(self):
        failed = self.invoke("-o", self.destination, self.root / "unknown.pdf", status=1)
        self.assertIn("FitSend:", failed.stderr)
        self.assertFalse(self.destination.exists())
