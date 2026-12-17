"""Plan and write local attachment groups without ever changing an input file."""

from __future__ import annotations

import io
import os
import shutil
import stat
import tempfile
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import BinaryIO

from PIL import Image, ImageOps

DEFAULT_LIMIT_BYTES = 25_000_000
MIN_LIMIT_BYTES = 1
MAX_LIMIT_BYTES = 1_000_000_000
MAX_FILES = 100
MAX_IMAGE_BYTES = 100_000_000
MAX_INPUT_BYTES = 2_000_000_000
MAX_IMAGE_PIXELS = 40_000_000
MAX_TOTAL_PIXELS = 500_000_000
MIN_QUALITY = 72
MIN_EDGE = 1280
_FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}


class FitSendError(Exception):
    """An input, budget or output issue that the caller can show to a user."""


@dataclass(frozen=True, slots=True)
class Prepared:
    source: Path
    path: Path
    original_bytes: int
    size_bytes: int
    quality: int | None
    width: int | None
    height: int | None


@dataclass(frozen=True, slots=True)
class Group:
    folder: Path
    files: tuple[Prepared, ...]

    @property
    def total_bytes(self) -> int:
        return sum(item.size_bytes for item in self.files)


@dataclass(frozen=True, slots=True)
class Batch:
    folder: Path
    groups: tuple[Group, ...]
    limit_bytes: int

    @property
    def original_bytes(self) -> int:
        return sum(item.original_bytes for group in self.groups for item in group.files)

    @property
    def total_bytes(self) -> int:
        return sum(group.total_bytes for group in self.groups)


@dataclass(frozen=True, slots=True)
class _Input:
    path: Path
    index: int
    snapshot: os.stat_result
    minimum: int
    width: int | None = None
    height: int | None = None

    @property
    def size(self) -> int:
        return self.snapshot.st_size


def _inspect(path: Path, index: int, limit: int) -> _Input:
    # Control characters can corrupt terminal output or conceal a filename's
    # extension. A colon in a Windows basename denotes an NTFS data stream.
    if any(
        unicodedata.category(char) in {"Cc", "Cs"} or char in "\u202a\u202b\u202c\u202d\u202e"
        for char in path.name
    ) or (os.name == "nt" and ":" in path.name):
        raise FitSendError("Rename the file without hidden control characters or data streams.")
    try:
        info = path.lstat()
    except (OSError, ValueError) as exc:
        raise FitSendError(f"Cannot access {path.name}. Check the path and permissions.") from exc
    if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
        raise FitSendError(f"Select a non-empty, regular file instead of {path.name}.")
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        if info.st_size > limit:
            raise FitSendError(
                f"{path.name} is {info.st_size:,} bytes. PDFs are never changed. "
                "Raise the limit or provide a smaller PDF."
            )
    elif suffix not in _FORMATS:
        raise FitSendError(f"Unsupported file: {path.name}. Choose JPEG, PNG, WebP or PDF.")
    elif info.st_size > MAX_IMAGE_BYTES:
        raise FitSendError(f"{path.name} exceeds 100 MB. Select a smaller photo.")
    return _Input(path, index, info, info.st_size)


@contextmanager
def _open(item: _Input) -> Iterator[BinaryIO]:
    """Fail closed if a file changes between planning and writing."""

    def check(file: BinaryIO) -> None:
        now = os.fstat(file.fileno())
        old = item.snapshot
        if not os.path.samestat(old, now) or (old.st_size, old.st_mtime_ns) != (
            now.st_size,
            now.st_mtime_ns,
        ):
            raise FitSendError(f"{item.path.name} changed while preparing it. Try again.")

    with item.path.open("rb") as file:
        check(file)
        yield file
        check(file)


@contextmanager
def _photo(item: _Input) -> Iterator[Image.Image]:
    fmt = _FORMATS[item.path.suffix.lower()]
    with _open(item) as file:
        try:
            with Image.open(file, formats=[fmt]) as image:
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise FitSendError(f"{item.path.name} exceeds 40 megapixels. Resize it first.")
                if getattr(image, "n_frames", 1) != 1:
                    raise FitSendError(
                        f"{item.path.name} has multiple frames. Select a still photo."
                    )
                image.load()
                ImageOps.exif_transpose(image, in_place=True)
                yield image
        except FitSendError:
            raise
        except (
            OSError,
            ValueError,
            SyntaxError,
            OverflowError,
            Image.DecompressionBombError,
        ) as exc:
            raise FitSendError(
                f"Cannot decode {item.path.name}. Choose a valid, supported still photo."
            ) from exc


def _rgb(image: Image.Image) -> Image.Image:
    # Newly encoded copies carry only pixels. Unchanged copies keep *all* metadata.
    if image.has_transparency_data:
        rgba = image.convert("RGBA")
        rgb = Image.new("RGB", image.size, "white")
        rgb.paste(rgba, mask=rgba.getchannel("A"))
    elif image.mode == "RGB":
        rgb = image
    else:
        rgb = image.convert("RGB")
    rgb.info.clear()
    return rgb


@dataclass(frozen=True, slots=True)
class _JPEG:
    data: bytes
    quality: int
    width: int
    height: int


def _encode(image: Image.Image, step: int) -> _JPEG:
    """A bounded ladder: restore resolution first, then raise JPEG quality."""
    original = max(image.size)
    ceiling = min(original, 65_500)  # libjpeg's dimension limit
    floor = min(original, MIN_EDGE)
    edge = floor + (ceiling - floor) * min(step, 80) // 80
    quality = MIN_QUALITY + max(0, step - 80)
    if edge < original:
        size = tuple(max(1, round(length * edge / original)) for length in image.size)
        image = image.resize(size, Image.Resampling.LANCZOS, reducing_gap=3)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=quality, subsampling=2)
    return _JPEG(buffer.getvalue(), quality, image.width, image.height)


def _fit(image: Image.Image, target: int) -> _JPEG:
    # JPEG size is not strictly monotone. Keep a measured feasible answer at
    # every step, rather than trusting interpolation or an estimated ratio.
    # First try to preserve every pixel. Don't resample a photo if dialing
    # the JPEG setting down a few points is enough.
    best = _encode(image, 80)
    if len(best.data) <= target:
        low, high = 81, 100
    else:
        best = _encode(image, 0)
        if len(best.data) > target:
            raise FitSendError("The photo no longer fits. Try again with a larger limit.")
        low, high = 1, 79
    while low <= high:
        step = (low + high) // 2
        candidate = _encode(image, step)
        if len(candidate.data) <= target:
            best, low = candidate, step + 1
        else:
            high = step - 1
    return best


def _measure(inputs: list[_Input], limit: int) -> list[_Input]:
    need_options = sum(item.size for item in inputs) > limit
    measured = []
    pixels = 0
    for item in inputs:
        if item.path.suffix.lower() == ".pdf":
            with _open(item) as file:
                if file.read(5) != b"%PDF-":
                    raise FitSendError(f"{item.path.name} has no PDF header. Check the file.")
            measured.append(item)
            continue
        with _photo(item) as image:
            pixels += image.width * image.height
            if pixels > MAX_TOTAL_PIXELS:
                raise FitSendError("Over 500 megapixels in one batch. Select fewer photos.")
            minimum = item.size
            if need_options:
                minimum = min(minimum, len(_encode(_rgb(image), 0).data))
            if minimum > limit:
                raise FitSendError(
                    f"{item.path.name} cannot fit without going below the quality floor. "
                    "Raise the limit or select a smaller photo."
                )
            measured.append(replace(item, width=image.width, height=image.height, minimum=minimum))
    return measured


def _pack(inputs: list[_Input], limit: int, *, originals: bool) -> list[list[_Input]]:
    """Best-fit decreasing; a useful heuristic, not a proof of optimality."""

    def cost(item: _Input) -> int:
        return min(limit, item.size) if originals else item.minimum

    parts: list[list[_Input]] = []
    free: list[int] = []
    for item in sorted(inputs, key=cost, reverse=True):
        size = cost(item)
        options = [n for n, space in enumerate(free) if space >= size]
        if options:
            index = min(options, key=free.__getitem__)
            parts[index].append(item)
            free[index] -= size
        else:
            parts.append([item])
            free.append(limit - size)
    for part in parts:
        part.sort(key=lambda i: i.index)
    return sorted(parts, key=lambda part: part[0].index)


def _plan(items: list[_Input], limit: int, allow_split: bool) -> list[list[_Input]]:
    if sum(item.minimum for item in items) <= limit:
        return [items]
    if not allow_split:
        raise FitSendError("One group cannot fit. Allow splitting or raise the attachment limit.")
    parts = _pack(items, limit, originals=False)
    direct = _pack(items, limit, originals=True)
    # Prefer untouched copies if they don't require another message.
    return direct if len(direct) <= len(parts) else parts


def _targets(items: list[_Input], limit: int) -> dict[int, int]:
    """Spread savings across photos, sparing small files when only one change is needed."""
    targets = {item.index: item.size for item in items}
    excess = sum(targets.values()) - limit
    if excess <= 0:
        return targets
    largest = max(items, key=lambda item: item.size - item.minimum)
    if excess * 2 <= largest.size - largest.minimum:
        targets[largest.index] -= excess
        return targets
    spare = limit - sum(item.minimum for item in items)
    available = spare + excess
    for item in items:
        targets[item.index] = item.minimum + (item.size - item.minimum) * spare // available
    return targets


def _name(item: _Input, convert: bool, names: set[str]) -> str:
    suffix = ".jpg" if convert else item.path.suffix
    stem = item.path.stem
    n = 1
    while True:
        tail = (f" ({n})" if n > 1 else "") + suffix
        while len((stem + tail).encode("utf-8")) > 255:
            stem = stem[:-1]
        name = stem + tail
        key = unicodedata.normalize("NFC", name).casefold()
        if key not in names:
            names.add(key)
            return name
        n += 1


def _write_group(items: list[_Input], folder: Path, limit: int) -> Group:
    folder.mkdir(mode=0o700)
    names: set[str] = set()
    targets = _targets(items, limit)
    saved = 0
    results = []
    for item in items:
        allowance = min(item.size, targets[item.index] + saved)
        convert = allowance < item.size
        path = folder / _name(item, convert, names)
        width, height, quality = item.width, item.height, None
        with path.open("xb") as output:
            if convert:
                with _photo(item) as image:
                    jpg = _fit(_rgb(image), allowance)
                output.write(jpg.data)
                width, height, quality = jpg.width, jpg.height, jpg.quality
            else:
                with _open(item) as source:
                    remaining = item.size
                    while remaining:
                        chunk = source.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            raise FitSendError(f"{item.path.name} was truncated. Try again.")
                        output.write(chunk)
                        remaining -= len(chunk)
        actual = path.stat().st_size
        if actual > allowance or (not convert and actual != item.size):
            raise FitSendError("Output size check failed. Choose another destination and retry.")
        saved += targets[item.index] - actual
        results.append(Prepared(item.path, path, item.size, actual, quality, width, height))
    group = Group(folder, tuple(results))
    if group.total_bytes > limit:
        raise FitSendError("The saved files exceeded the limit. Try a larger budget.")
    return group


def prepare(
    files: Sequence[str | Path],
    destination: str | Path,
    *,
    limit_bytes: int = DEFAULT_LIMIT_BYTES,
    allow_split: bool = True,
) -> Batch:
    """Create one new batch under destination; do not overwrite existing files."""
    if type(limit_bytes) is not int or not MIN_LIMIT_BYTES <= limit_bytes <= MAX_LIMIT_BYTES:
        raise FitSendError("Choose an attachment limit from 1 to 1,000,000,000 bytes.")
    if not isinstance(allow_split, bool):
        raise FitSendError("Set allow_split to True or False.")
    if not files or len(files) > MAX_FILES or isinstance(files, (str, bytes)):
        raise FitSendError(f"Select between 1 and {MAX_FILES} photos and PDFs.")
    try:
        paths = [Path(file).absolute() for file in files]
        if len(set(paths)) != len(paths):
            raise FitSendError("A file was selected twice. Select each file once.")
        inputs = [_inspect(path, i, limit_bytes) for i, path in enumerate(paths)]
        if sum(item.size for item in inputs) > MAX_INPUT_BYTES:
            raise FitSendError("More than 2 GB of inputs. Select fewer files.")
        parts = _plan(_measure(inputs, limit_bytes), limit_bytes, allow_split)
        parent = Path(destination).absolute()
        parent.mkdir(parents=True, exist_ok=True)
        batch = Path(tempfile.mkdtemp(prefix="FitSend-", dir=parent))
        try:
            groups = tuple(
                _write_group(part, batch / f"Part {i:02d}", limit_bytes)
                for i, part in enumerate(parts, 1)
            )
            return Batch(batch, groups, limit_bytes)
        except BaseException:
            # Remove only this fresh, private batch, never its parent.
            shutil.rmtree(batch)
            raise
    except OSError as exc:
        raise FitSendError(
            "Cannot read or write files. Check paths, permissions and available space."
        ) from exc
