"""Offline regression tests using only synthetic photos and PDF headers."""

import os
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from fitsend import FitSendError, core, prepare


class PrepareTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.out = self.root / "output"

    def pdf(self, name="contract.pdf", size=500):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"%PDF-1.6\n".ljust(size - 6, b" ") + b"%%EOF\n")
        self.assertEqual(path.stat().st_size, size)
        return path

    def photo(self, name="photo.png", size=(160, 120), **kwargs):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = random.Random(64).randbytes(size[0] * size[1] * 3)
        image = Image.frombytes("RGB", size, data)
        image.save(path, **kwargs)
        return path

    def test_exact_limit_copies_all_originals_without_encoding(self):
        files = [self.pdf(), self.photo("a.JPEG"), self.photo("b.PNG"), self.photo("c.webp")]
        before = {path: path.read_bytes() for path in files}
        limit = sum(map(len, before.values()))
        with patch("fitsend.core._encode", side_effect=AssertionError("unnecessary encoding")):
            batch = prepare(files, self.out, limit_bytes=limit)
        self.assertEqual(batch.original_bytes, limit)
        self.assertEqual(batch.total_bytes, limit)
        self.assertEqual(batch.limit_bytes, limit)
        self.assertEqual(len(batch.groups), 1)
        self.assertEqual(batch.groups[0].folder, batch.folder / "Part 01")
        for item in batch.groups[0].files:
            self.assertIsNone(item.quality)
            self.assertEqual(item.source.read_bytes(), before[item.source])
            self.assertEqual(item.path.read_bytes(), before[item.source])
            self.assertEqual(item.path.name, item.source.name)

    def test_mixed_batch_reduces_only_one_photo_when_sufficient(self):
        pdf = self.pdf()
        large = self.photo()
        small = self.photo("small.jpg", (50, 40))
        before = {p: p.read_bytes() for p in (pdf, large, small)}
        limit = sum(map(len, before.values())) - 100
        batch = prepare([pdf, large, small], self.out, limit_bytes=limit, allow_split=False)
        self.assertEqual(len(batch.groups), 1)
        self.assertLessEqual(batch.total_bytes, limit)
        self.assertEqual(
            batch.total_bytes, sum(f.path.stat().st_size for f in batch.groups[0].files)
        )
        copy, photo, tiny = batch.groups[0].files
        self.assertEqual(copy.path.read_bytes(), before[pdf])
        self.assertIsNone(copy.width)
        self.assertEqual(tiny.path.read_bytes(), before[small])
        self.assertIsNone(tiny.quality)
        self.assertEqual(photo.path.suffix, ".jpg")
        self.assertGreaterEqual(photo.quality, 72)
        self.assertEqual((photo.width, photo.height), (160, 120))
        for original, content in before.items():
            self.assertEqual(original.read_bytes(), content)

    def test_jpeg_and_webp_convert_within_fixed_combined_budget(self):
        sources = [self.photo(f"same.{fmt}", quality=99) for fmt in ("jpg", "webp")]
        budget = 26_000
        batch = prepare(sources, self.out, limit_bytes=budget, allow_split=False)
        self.assertEqual(len(batch.groups), 1)
        self.assertLessEqual(batch.total_bytes, budget)
        self.assertEqual([x.path.name for x in batch.groups[0].files], ["same.jpg", "same (2).jpg"])
        for item in batch.groups[0].files:
            self.assertTrue(72 <= item.quality <= 92)
            with Image.open(item.path) as encoded:
                self.assertEqual(encoded.format, "JPEG")
                self.assertEqual(encoded.size, (160, 120))
                encoded.verify()

    def test_orientation_is_applied_and_metadata_removed_only_for_conversions(self):
        exif = Image.Exif()
        exif[274] = 6  # Rotate 90 degrees clockwise
        exif[270] = "PRIVATE CAPTION"
        file = self.photo("oriented.jpg", (180, 90), quality=99, exif=exif)
        raw = file.read_bytes()
        original = prepare([file], self.out).groups[0].files[0]
        self.assertEqual(original.path.read_bytes(), raw)
        self.assertEqual((original.width, original.height), (90, 180))
        converted = prepare([file], self.out, limit_bytes=len(raw) - 1).groups[0].files[0]
        self.assertNotIn(b"PRIVATE CAPTION", converted.path.read_bytes())
        with Image.open(converted.path) as image:
            self.assertEqual(image.size, (90, 180))
            self.assertFalse(image.getexif())
        self.assertEqual(file.read_bytes(), raw)

    def test_transparency_is_flattened_on_white(self):
        path = self.root / "logo.png"
        image = Image.new("RGBA", (90, 80), (255, 0, 0, 0))
        image.save(path, compress_level=0)
        result = prepare([path], self.out, limit_bytes=2000).groups[0].files[0]
        with Image.open(result.path) as encoded:
            self.assertTrue(all(c >= 250 for c in encoded.getpixel((8, 8))))

    def test_large_photo_scales_without_crossing_minimum_edge(self):
        file = self.photo("large.jpg", (2000, 600), quality=100)
        result = prepare([file], self.out, limit_bytes=350_000).groups[0].files[0]
        self.assertLessEqual(result.size_bytes, 350_000)
        self.assertTrue(1280 <= result.width < 2000)
        self.assertLessEqual(abs(result.height - result.width * 0.3), 1)
        self.assertGreaterEqual(result.quality, 72)
        self.assertEqual(result.size_bytes, result.path.stat().st_size)

    def test_quality_adjustment_preserves_resolution_when_it_can_fit(self):
        source = self.photo("wide.jpg", (1680, 480), quality=99)
        reference = self.root / "quality-80.jpg"
        with Image.open(source) as image:
            image.save(reference, quality=80, subsampling=2)
        limit = reference.stat().st_size
        item = prepare([source], self.out, limit_bytes=limit).groups[0].files[0]
        self.assertEqual((item.width, item.height), (1680, 480))
        self.assertGreaterEqual(item.quality, 80)
        self.assertLessEqual(item.size_bytes, limit)

    def test_filename_controls_and_false_like_strings_fail_closed(self):
        for name in ("bad\nname.jpg", "x\u202egpj.pdf", "\x1b[34mtest.pdf"):
            with self.assertRaisesRegex(FitSendError, "control characters"):
                prepare([self.root / name], self.out)
        with self.assertRaises(FitSendError):
            prepare([self.pdf()], self.out, allow_split="false")
        self.assertFalse(self.out.exists())

    def test_impossible_photo_and_pdf_fail_without_claiming_success(self):
        for path, phrase in ((self.photo(), "quality floor"), (self.pdf(), "PDFs are never")):
            with self.subTest(path=path):
                data = path.read_bytes()
                with self.assertRaisesRegex(FitSendError, phrase):
                    prepare([path], self.out, limit_bytes=1)
                self.assertFalse(self.out.exists())
                self.assertEqual(path.read_bytes(), data)

    def test_deterministic_partition_respects_exact_byte_limit_and_no_split(self):
        files = [self.pdf(f"{n}.pdf", size) for n, size in enumerate([60, 55, 40, 45])]
        with self.assertRaisesRegex(FitSendError, "Allow splitting"):
            prepare(files, self.out, limit_bytes=100, allow_split=False)
        self.assertFalse(self.out.exists())
        batch = prepare(files, self.out, limit_bytes=100)
        self.assertEqual([group.total_bytes for group in batch.groups], [100, 100])
        self.assertEqual(batch.total_bytes, 200)
        for group in batch.groups:
            for item in group.files:
                self.assertEqual(item.path.read_bytes(), item.source.read_bytes())
        self.assertCountEqual([f.source for g in batch.groups for f in g.files], files)

    def test_split_without_unnecessary_conversion_even_when_floors_are_small(self):
        files = [self.pdf("one.pdf", 99_000), self.pdf("two.pdf", 40_000), self.photo()]
        batch = prepare(files, self.out, limit_bytes=100_000)
        self.assertEqual(len(batch.groups), 2)
        self.assertTrue(all(f.quality is None for group in batch.groups for f in group.files))

    def test_collisions_same_folder_as_source_and_repeat_runs(self):
        paths = [self.pdf("a/File.pdf"), self.pdf("b/file.pdf"), self.pdf("c/File (2).pdf")]
        snapshot = {p: p.read_bytes() for p in paths}
        first = prepare(paths, self.root / "a")
        second = prepare(paths, self.root / "a")
        self.assertNotEqual(first.folder, second.folder)
        for batch in (first, second):
            files = batch.groups[0].files
            self.assertEqual(len({x.path.name.casefold() for x in files}), 3)
            for x in files:
                self.assertEqual(x.path.read_bytes(), snapshot[x.source])
                self.assertEqual(x.source.read_bytes(), snapshot[x.source])

    def test_bad_limit_selection_and_duplicate_paths(self):
        path = self.pdf()
        for limit in (True, 1.5, 0, -1, 1_000_000_001, "10"):
            with self.subTest(limit=limit), self.assertRaises(FitSendError):
                prepare([path], self.out, limit_bytes=limit)
        for files in ([], [path] * 101, [path, path], str(path)):
            with self.assertRaises(FitSendError):
                prepare(files, self.out)
        self.assertFalse(self.out.exists())

    def test_invalid_missing_mislabeled_empty_and_animated_files(self):
        bad = [self.root / name for name in ("bad.pdf", "bad.png", "tool.exe", "blank.jpg")]
        for item in bad:
            item.write_bytes(b"" if item.suffix == ".jpg" else b"NOT A DOCUMENT")
        mislabeled = self.photo().rename(self.root / "mislabeled.jpg")
        animation = self.root / "animated.png"
        Image.new("RGB", (4, 4), "red").save(
            animation, save_all=True, append_images=[Image.new("RGB", (4, 4), "blue")]
        )
        for path in [*bad, animation, mislabeled, self.root, self.root / "missing.pdf"]:
            with self.subTest(path=path), self.assertRaises(FitSendError):
                prepare([path], self.out)
        self.assertFalse(self.out.exists())

    def test_bounded_file_size_and_pixel_count(self):
        file = self.photo()
        for bound in ("MAX_IMAGE_BYTES", "MAX_INPUT_BYTES", "MAX_IMAGE_PIXELS", "MAX_TOTAL_PIXELS"):
            with (
                self.subTest(bound=bound),
                patch.object(core, bound, 100),
                self.assertRaises(FitSendError),
            ):
                prepare([file], self.out)
        self.assertFalse(self.out.exists())

    @unittest.skipIf(os.name == "nt", "Creating symlinks may require Windows Developer Mode")
    def test_does_not_follow_symlinks(self):
        path = self.root / "shortcut.pdf"
        path.symlink_to(self.pdf())
        with self.assertRaises(FitSendError):
            prepare([path], self.out)

    def test_source_change_between_planning_and_writing_removes_partial_output(self):
        first, second = self.pdf("a.pdf"), self.pdf("b.pdf")
        sentinel = self.pdf("output/untouched.pdf")
        original = sentinel.read_bytes()
        writer = core._write_group

        def changed(items, folder, limit):
            second.write_bytes(b"%PDF-1.5\nshorter")
            return writer(items, folder, limit)

        with (
            patch.object(core, "_write_group", changed),
            self.assertRaisesRegex(FitSendError, "changed"),
        ):
            prepare([first, second], self.out)
        self.assertEqual(list(self.out.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), original)

    def test_random_partitions_are_lossless_and_bounded(self):
        randomizer = random.Random(95)
        files = [self.pdf(f"{i}.pdf", randomizer.randint(20, 200)) for i in range(24)]
        for limit in (200, 201, 321, 500, 999, 3000):
            with self.subTest(limit=limit):
                batch = prepare(files, self.out, limit_bytes=limit)
                self.assertTrue(all(0 < group.total_bytes <= limit for group in batch.groups))
                self.assertCountEqual([f.source for g in batch.groups for f in g.files], files)
                self.assertEqual(batch.original_bytes, batch.total_bytes)


if __name__ == "__main__":
    unittest.main()
