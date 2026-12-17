"""Never edit the user's Send To directory or clipboard from a test."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fitsend import cli, windows


class ShellBoundary(unittest.TestCase):
    def test_explorer_paths_stay_separate(self):
        files = ["a folder/Šuma $.webp", "a & b.png", "--remove-sendto", "c (2).pdf"]
        args = cli._parser().parse_args(["--explorer", "--", *files])
        self.assertTrue(args.explorer)
        self.assertFalse(args.remove_sendto)
        self.assertEqual(args.files, [Path(file) for file in files])

    def test_paths_are_data_never_shell_code(self):
        with tempfile.TemporaryDirectory() as temp:
            paths = [Path(temp) / name for name in ("siječanj & %.pdf", "x'$(0).jpg")]
            for path in paths:
                path.touch()
            with (
                patch.object(sys, "platform", "win32"),
                patch.dict(os.environ, {"SystemRoot": "Windows"}),
                patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True),
                patch.object(subprocess, "run") as run,
            ):
                run.return_value.returncode = 0
                windows.copy_files(paths)
            run.assert_called_once()
            args = run.call_args.args[0]
            options = run.call_args.kwargs
            self.assertEqual(args[-1], windows._COPY_FILES)
            self.assertIn("-STA", args)
            self.assertFalse(options.get("shell"))
            self.assertTrue(options["input"].isascii())
            self.assertEqual(json.loads(options["input"])["files"], list(map(str, paths)))
            for path in paths:
                self.assertNotIn(path.name, " ".join(args))

    def test_clipboard_failure_does_not_remove_files(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "report.pdf"
            with patch.object(windows, "_powershell", return_value=1) as invoke:
                with self.assertRaises(windows.ShellError):
                    windows.copy_files([path])
                invoke.assert_not_called()
                path.write_bytes(b"test")
                with self.assertRaises(windows.ShellError):
                    windows.copy_files([path])
                self.assertEqual(path.read_bytes(), b"test")

    def test_not_windows_leaves_shell_untouched(self):
        with patch.object(sys, "platform", "linux"), patch.object(subprocess, "run") as run:
            with self.assertRaises(windows.ShellError):
                windows.shortcut(remove=False)
            run.assert_not_called()


@unittest.skipUnless(sys.platform == "win32", "requires native Windows shell")
class WindowsIntegration(unittest.TestCase):
    def test_shortcut_roundtrip_preserves_existing_file(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "Šuma & $ [safe]"
            folder.mkdir()
            path = folder / "FitSend.lnk"
            windows.shortcut(remove=False, test_folder=folder)
            self.assertGreater(path.stat().st_size, 0)
            original = path.read_bytes()
            with self.assertRaises(windows.ShellError):
                windows.shortcut(remove=False, test_folder=folder)
            self.assertEqual(path.read_bytes(), original)
            windows.shortcut(remove=True, test_folder=folder)
            self.assertEqual(list(folder.iterdir()), [])
            path.write_bytes(b"not a FitSend shortcut")
            with self.assertRaises(windows.ShellError):
                windows.shortcut(remove=True, test_folder=folder)
            self.assertEqual(path.read_bytes(), b"not a FitSend shortcut")
