# Contributing to FitSend

Install from a checkout using the [README](README.md), then run:

```sh
python -m unittest discover -s tests -v
python -I -m fitsend --help
```

Reinstall with `python -m pip install --no-deps .` before testing installed commands or the shortcut after changing code. Use generated fixtures, never real family photos, invoices, or identifying file paths in a pull request.

## Windows manual release checks

1. Install in a new virtual environment in a path containing a space. Verify the shortcut appears in `shell:sendto` and a second install refuses to overwrite it.
2. Select a PNG and two PDFs with spaces, accents and an ampersand in their names. Use **Send to → FitSend**. Confirm that all three appear across the output groups, the originals did not change, and the clipboard did not change.
3. Try a limit that makes the two PDFs fit individually but not together. Check the sum of actual file sizes in each folder, then disable splitting and confirm the helpful failure.
4. Only with a disposable clipboard, choose one group, click **Copy files to clipboard**, and paste in an empty Explorer folder. Verify it contains just that group's copies. Check your email client separately without sending mail.
5. Remove the shortcut. Confirm other Send To entries and earlier prepared folders were untouched.

For security issues, use GitHub's private vulnerability reporting if available. Do not post private files or sensitive reproductions in public issues.
