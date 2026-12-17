"""Small Windows shell boundary. Selected paths never become shell source."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path


class ShellError(RuntimeError):
    """An actionable failure in Explorer or clipboard integration."""


# PowerShell runs only the constant script. Arguments travel as ASCII JSON on
# stdin, so quotes, ampersands, Unicode, etc. in paths are never evaluated.
_SHORTCUT = r"""
$ErrorActionPreference = 'Stop'
$request = ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
$folder = $request.folder
if (!$folder) { $folder = [Environment]::GetFolderPath('SendTo') }
if (!$folder -or ![IO.Directory]::Exists($folder)) { exit 10 }
$path = [IO.Path]::Combine($folder, 'FitSend.lnk')
$shell = New-Object -ComObject WScript.Shell
$description = 'FitSend: prepare local attachment copies'
if ($request.remove) {
    if (![IO.File]::Exists($path)) { exit 11 }
    $link = $shell.CreateShortcut($path)
    if ($link.Description -cne $description -or
        $link.TargetPath -ne $request.target -or
        $link.Arguments -cne $request.arguments) { exit 12 }
    [IO.File]::Delete($path)
    exit 0
}
if (Test-Path -LiteralPath $path) { exit 13 }
$temp = [IO.Path]::Combine($folder, ([Guid]::NewGuid().ToString() + '.lnk'))
try {
    $link = $shell.CreateShortcut($temp)
    $link.TargetPath = $request.target
    $link.Arguments = $request.arguments
    $link.Description = $description
    $link.WorkingDirectory = [IO.Path]::GetDirectoryName($request.target)
    $link.Save()
    $saved = $shell.CreateShortcut($temp)
    if ($saved.TargetPath -ne $request.target -or
        $saved.Arguments -cne $request.arguments -or
        $saved.Description -cne $description) { exit 14 }
    # Two-argument Move never overwrites an existing shortcut.
    [IO.File]::Move($temp, $path)
} finally {
    if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
}
"""

_COPY_FILES = r"""
$ErrorActionPreference = 'Stop'
$request = ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
Add-Type -AssemblyName System.Windows.Forms
$files = New-Object System.Collections.Specialized.StringCollection
foreach ($path in $request.files) {
    if (![IO.File]::Exists($path)) { exit 15 }
    [void]$files.Add($path)
}
if ($files.Count -eq 0) { exit 15 }
[System.Windows.Forms.Clipboard]::SetFileDropList($files)
"""

_SHORTCUT_ERRORS = {
    10: "Windows could not find your Send To folder. Open shell:sendto to check it.",
    11: "No FitSend shortcut was found in Send To.",
    12: "This shortcut belongs to another installation or has changed. Check shell:sendto.",
    13: "FitSend.lnk already exists. Nothing was replaced. Check shell:sendto.",
    14: "Windows could not save the shortcut correctly. Try a shorter installation path.",
}


def _powershell(script: str, payload: dict) -> int:
    if sys.platform != "win32":
        raise ShellError("Explorer integration requires Windows. Use the command line instead.")
    executable = (
        Path(os.environ["SystemRoot"])
        / "System32"
        / "WindowsPowerShell"
        / "v1.0"
        / "powershell.exe"
    )
    try:
        result = subprocess.run(
            [str(executable), "-NoProfile", "-NonInteractive", "-STA", "-Command", script],
            input=json.dumps(payload, ensure_ascii=True).encode("ascii"),
            capture_output=True,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ShellError("Cannot run Windows PowerShell. Use the CLI or open the folder.") from exc
    return result.returncode


def shortcut(*, remove: bool, test_folder: Path | None = None) -> None:
    """Install or remove this Python installation's shortcut, for this user only."""
    if sys.platform != "win32":
        raise ShellError("Send To is available on Windows only. Use fitsend FILE... here.")
    target = Path(sys.executable).with_name("pythonw.exe")
    if not remove:
        # The link must work from any folder without importing user-selected
        # files. -I ignores PYTHONPATH, the current folder and user site packages.
        try:
            check = subprocess.run(
                [sys.executable, "-I", "-c", "import tkinter, fitsend.gui, fitsend.cli"],
                capture_output=True,
                check=False,
                timeout=20,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ShellError("Could not check the FitSend installation. Try reinstalling.") from exc
        if not target.is_file() or check.returncode:
            raise ShellError(
                "Install FitSend in a virtual environment using a Windows Python with "
                "tkinter and pythonw.exe. See the README for setup."
            )
    status = _powershell(
        _SHORTCUT,
        {
            "remove": remove,
            "target": str(target),
            "folder": str(test_folder) if test_folder is not None else None,
            "arguments": "-I -m fitsend --explorer --",
        },
    )
    if status:
        raise ShellError(_SHORTCUT_ERRORS.get(status, "Cannot change Send To. Check shell:sendto."))


def copy_files(paths: Sequence[Path]) -> None:
    """Place a Windows file-drop list on the clipboard, only after a button click."""
    if not paths or any(not path.is_file() or path.is_symlink() for path in paths):
        raise ShellError("Some prepared files are missing or changed. Open the folder to check.")
    status = _powershell(_COPY_FILES, {"files": [str(path.absolute()) for path in paths]})
    if status:
        raise ShellError("Could not copy files. Open the folder and attach them manually.")
