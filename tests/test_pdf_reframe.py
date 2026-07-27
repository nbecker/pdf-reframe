from __future__ import annotations

import argparse
import contextlib
import io
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

import pikepdf

from pdf_reframe.cli import parse_target, run


def arguments(
    input_path: Path, output_path: Path, **overrides: object
) -> argparse.Namespace:
    values: dict[str, object] = {
        "input": input_path,
        "output": output_path,
        "target": "letter",
        "allow_crop": False,
        "align": "center",
        "source_box": "media",
        "landscape": False,
        "pages": "all",
        "drop_annotations": False,
        "dry_run": False,
        "overwrite": False,
        "verbose": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def create_pdf(path: Path, width: Decimal, height: Decimal) -> None:
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(width, height))
    page.contents_add(b"0 0 m 100 100 l S\n")
    pdf.save(path)


class TargetParsingTests(unittest.TestCase):
    def test_named_letter(self) -> None:
        self.assertEqual(parse_target("letter"), (Decimal(612), Decimal(792)))

    def test_custom_mixed_units(self) -> None:
        self.assertEqual(
            parse_target("8.5inx279.4mm"),
            (Decimal(612), Decimal(792)),
        )


class ReframeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary_directory.name)

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_padding_uses_translation_only(self) -> None:
        source = self.directory / "source.pdf"
        output = self.directory / "output.pdf"
        create_pdf(source, Decimal(500), Decimal(700))

        with contextlib.redirect_stdout(io.StringIO()):
            run(arguments(source, output))

        with pikepdf.Pdf.open(output) as pdf:
            page = pdf.pages[0]
            self.assertEqual(list(page.mediabox), [0, 0, 612, 792])
            contents = page.obj["/Contents"]
            streams = (
                list(contents) if isinstance(contents, pikepdf.Array) else [contents]
            )
            decoded = b"\n".join(stream.read_bytes() for stream in streams)
            self.assertIn(b"1 0 0 1 56 46 cm", decoded)
            self.assertNotIn(b"0.9 0 0 0.9", decoded)

    def test_mixed_geometry_requires_crop_permission(self) -> None:
        source = self.directory / "a4.pdf"
        output = self.directory / "letter.pdf"
        width, height = parse_target("a4")
        create_pdf(source, width, height)

        with self.assertRaisesRegex(ValueError, "would crop"):
            run(arguments(source, output))
        self.assertFalse(output.exists())

    def test_dry_run_reports_crop_without_authorizing_it(self) -> None:
        source = self.directory / "a4.pdf"
        output = self.directory / "letter.pdf"
        width, height = parse_target("a4")
        create_pdf(source, width, height)

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            run(arguments(source, output, dry_run=True, verbose=True))

        self.assertIn("cropping:", stdout.getvalue())
        self.assertFalse(output.exists())

    def test_allow_crop_preserves_unit_scale(self) -> None:
        source = self.directory / "a4.pdf"
        output = self.directory / "letter.pdf"
        width, height = parse_target("a4")
        create_pdf(source, width, height)

        with contextlib.redirect_stdout(io.StringIO()):
            run(arguments(source, output, allow_crop=True))

        with pikepdf.Pdf.open(output) as pdf:
            self.assertEqual(list(pdf.pages[0].mediabox), [0, 0, 612, 792])
            contents = pdf.pages[0].obj["/Contents"]
            streams = (
                list(contents) if isinstance(contents, pikepdf.Array) else [contents]
            )
            decoded = b"\n".join(stream.read_bytes() for stream in streams)
            self.assertIn(b"1 0 0 1", decoded)

    def test_existing_output_requires_overwrite(self) -> None:
        source = self.directory / "source.pdf"
        output = self.directory / "output.pdf"
        create_pdf(source, Decimal(500), Decimal(700))
        output.touch()

        with self.assertRaisesRegex(ValueError, "--overwrite"):
            run(arguments(source, output))


if __name__ == "__main__":
    unittest.main()
