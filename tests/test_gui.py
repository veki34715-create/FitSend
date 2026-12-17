"""Real Tk controls and background jobs, disposable fixtures, no clipboard writes."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image


@unittest.skipUnless(os.environ.get("DISPLAY") or sys.platform == "win32", "requires Tk display")
class ResultsWindow(unittest.TestCase):
    def setUp(self):
        import tkinter as tk

        from fitsend.gui import ResultsWindow

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        parent = Path(temp.name)
        self.files = [parent / "One.pdf", parent / "Two.pdf"]
        for file in self.files:
            Image.new("RGB", (32, 32), "olive").save(file, "PDF")
        self.root = tk.Tk()
        self.root.withdraw()
        self.win = ResultsWindow(self.root, self.files, parent / "copies")
        self.addCleanup(self.win.close)
        self.win.limit.set(f"{max(f.stat().st_size for f in self.files) / 1_000_000:.6f}")

    def wait_ready(self):
        deadline = time.monotonic() + 10
        while self.win.busy:
            self.assertLess(time.monotonic(), deadline, "window did not complete operation")
            self.root.update()
            time.sleep(0.01)
        self.root.update()

    def test_select_and_copy_only_one_group_on_request(self):
        with patch("fitsend.windows.copy_files") as copy:
            self.win.prepare()
            self.assertTrue(self.win.copy.instate(["disabled"]))
            self.wait_ready()
            self.assertEqual(len(self.win.tree.get_children()), 2, self.win.status.get())
            self.win.tree.selection_set("1")
            self.win.show_details()
            self.root.update()
            copy.assert_not_called()
            self.win.copy.invoke()
            self.wait_ready()
            copied = self.win.batch.groups[1].files[0].path
            copy.assert_called_once_with([copied])
            self.assertIn("Part 02", self.win.status.get())
            self.assertNotIn(copied, self.files)

    def test_errors_leave_controls_usable(self):
        self.win.limit.set("0")
        self.win.prepare()
        self.assertFalse(self.win.busy)
        self.win.limit.set("0.00001")
        self.win.prepare()
        self.wait_ready()
        self.assertIn("PDF", self.win.status.get())
        self.assertTrue(self.win.copy.instate(["disabled"]))
        self.assertTrue(self.win.again.instate(["!disabled"]))
        self.win.limit.set("25")
        self.win.again.invoke()
        self.wait_ready()
        self.assertEqual(len(self.win.tree.get_children()), 1)
