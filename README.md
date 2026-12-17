# FitSend

Right-click a pile of photos and PDFs. Get folders small enough to attach, one folder per message. **FitSend works locally, leaves originals alone, and never sends an email.**

For example: two 14 MB PDFs will not fit in a 25 MB group. FitSend creates `Part 01` and `Part 02` instead of changing either document. With photos, it first tries to fit everything in one group by resizing or recompressing copies.

## Windows: add it to Send To

Install [Python 3.11 or newer](https://www.python.org/downloads/windows/) with the Python launcher and Tcl/Tk. [Download the ZIP](https://github.com/veki34715-create/FitSend/archive/refs/heads/main.zip), extract it somewhere you'll keep, and open PowerShell **in the folder containing `pyproject.toml`**. Run:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install --no-deps .
.\.venv\Scripts\python.exe -I -m fitsend --install-sendto
```

No administrator rights, registry edits, or PowerShell policy changes. Setup uses the internet to install Python packages. You can use FitSend offline afterward. Keep the folder in place: the shortcut points to its virtual environment.

1. In File Explorer, select the photos and PDFs together. Right-click → **Show more options** (if present) → **Send to → FitSend**.
2. FitSend starts immediately with a **25 MB combined attachment limit**. Check the sizes and group count. Need a smaller budget? Enter a number like `10` or `7.5` and choose **Prepare again**. Each run creates a fresh folder.
3. Select a row and choose **Open group folder**. Drag its files into a message, or click **Copy files to clipboard** and paste into an app that accepts files. Repeat with a new message for each group.

Windows saves copies under `%USERPROFILE%\FitSend\FitSend-…\Part 01\`. The clipboard changes **only** when you press the copy button. Some mail clients ignore pasted files; dragging the files or using the attachment picker works instead.

**Remove the shortcut** from the original installation folder:

```powershell
.\.venv\Scripts\python.exe -I -m fitsend --remove-sendto
```

You can then delete the installation directory. Prepared copies remain until you delete them. If you already moved or deleted the installation, press Win+R, type `shell:sendto`, and inspect the FitSend shortcut before removing it manually.

## Command line

The CLI works without Explorer or Tk. From a checkout on Linux or macOS:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install --no-deps .
fitsend --help
```

On Windows use `.\.venv\Scripts\fitsend.exe` instead of `fitsend` below, after following the installation steps above. Skip the shortcut command if you only want the CLI.

```sh
fitsend "class photo.jpg" itinerary.pdf
fitsend --limit-mb 10 --output ready -- trip.png invoice.pdf
fitsend --limit-mb 7.5 --no-split --json -- "map.webp" "pass.pdf"
```

- `--output` specifies the **parent** for a unique result folder, defaulting to `~/FitSend`. No existing output is replaced. Use `--` before filenames beginning with a dash.
- `--no-split` fails if the selection cannot fit in one group. FitSend never cuts a single file into pieces.
- `--json` prints absolute input/output paths, bytes, groups, image dimensions and JPEG quality (`null` for unchanged copies). Treat paths as private information.
- Exit codes: `0` success, `1` preparation or Windows integration failure, `2` invalid command line.

## What changes?

| Input | Treatment |
| --- | --- |
| JPEG, PNG, single-frame WebP | Copied byte for byte if the group fits. Otherwise selected photos become JPEG copies. |
| PDF | Copied without modification. A single PDF over budget requires a smaller source or a higher limit. |
| Animated images, other formats, folders, symbolic links | Not accepted. Select supported regular files instead. |

Converted photos respect EXIF orientation, lose embedded metadata, and flatten transparency onto white. JPEG quality stays at or above 72, and the long edge never shrinks below 1,280 pixels or its original length if smaller. **Unchanged copies can still contain GPS, author, and other metadata.** Review pictures and documents before sharing. PDF header checks are not a security scan.

A group is measured by adding the actual file sizes (1 MB = 1,000,000 bytes), not the encoded message. The 25 MB default is intended for [personal Gmail attachments](https://support.google.com/mail/answer/6584?hl=en). Your provider or recipient may impose other limits or count encoding overhead. Choose a lower budget if needed. Grouping favors fewer messages, then unchanged originals, but does not promise the smallest possible number of groups.

**Limits:** 1–100 files, up to 2 GB of input, 100 MB and 40 megapixels per photo, 500 megapixels total. Choose a per-group limit between 1 byte and 1,000 MB. Files with colliding names receive numbered suffixes. Use local, private folders if you don't want a network drive, sync service or clipboard manager to see your data.

## Troubleshooting

- **No Send To entry?** Open `shell:sendto` and check for `FitSend.lnk`. The installer refuses to overwrite an existing shortcut. If Windows PowerShell, Windows Script Host or Tk is unavailable, use the CLI.
- **Budget too small?** Allow multiple groups. If even one file is too big, raise the limit or resize that source separately.
- **Very long paths or large Explorer selections?** Windows may limit how many paths it passes. Check the file count; try shorter paths or smaller selections.
- **No output?** Check available disk space and confirm you can write to the destination. Retry with `--output` pointing to a private, writable folder.

## Development

After installation, run `python -m unittest discover -s tests -v`. The tests generate their own inputs. Windows runs an actual shortcut lifecycle in a temporary directory, not the user's Send To folder. Tk tests need a display (on Linux use `xvfb-run -a python -m unittest discover -s tests -v`). Clipboard writes are mocked. Native Explorer selection and pasting into your preferred email client still need manual verification; see [the checklist](CONTRIBUTING.md).

[MIT license](LICENSE). Pillow is distributed under [its own license](https://github.com/python-pillow/Pillow/blob/main/LICENSE).
