#!/usr/bin/env python3
"""Center PDF pages on US Letter sheets without scaling their contents."""

from __future__ import annotations

import argparse
import sys
from decimal import Decimal
from pathlib import Path

try:
    import pikepdf
except ModuleNotFoundError:
    sys.exit(
        "This program requires pikepdf.\n"
        "Install it with: python3 -m pip install --user pikepdf"
    )


LETTER_WIDTH = Decimal(612)  # 8.5 inches * 72 points/inch
LETTER_HEIGHT = Decimal(792)  # 11 inches * 72 points/inch
POINTS_PER_MM = Decimal(72) / Decimal("25.4")
EPSILON = Decimal("0.001")


def page_box(page: pikepdf.Page) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """Return the box pikepdf uses when converting a page to a Form XObject."""
    # add_overlay() uses TrimBox, then CropBox, then MediaBox. Pikepdf's
    # properties supply the inherited/fallback value when a box is absent.
    box = page.trimbox
    return tuple(Decimal(str(value)) for value in box)  # type: ignore[return-value]


def mm(points: Decimal) -> Decimal:
    return points / POINTS_PER_MM


def pad_to_letter(input_path: Path, output_path: Path) -> None:
    if input_path.resolve() == output_path.resolve():
        raise ValueError("Input and output paths must be different")

    with pikepdf.Pdf.open(input_path) as source:
        if len(source.pages) == 0:
            raise ValueError("The input PDF has no pages")

        output = pikepdf.Pdf.new()
        placements: list[tuple[int, Decimal, Decimal, Decimal, Decimal]] = []
        annotation_pages: list[int] = []

        for page_number, source_page in enumerate(source.pages, start=1):
            left, bottom, right, top = page_box(source_page)
            width = right - left
            height = top - bottom

            if width <= 0 or height <= 0:
                raise ValueError(f"Page {page_number} has an invalid page box")
            if width > LETTER_WIDTH + EPSILON or height > LETTER_HEIGHT + EPSILON:
                raise ValueError(
                    f"Page {page_number} is {mm(width):.2f} x {mm(height):.2f} mm "
                    "and does not fit on US Letter at 100%"
                )

            # The destination rectangle has exactly the source dimensions.
            # Disabling shrink and expand makes scaling impossible.
            x = (LETTER_WIDTH - width) / 2
            y = (LETTER_HEIGHT - height) / 2
            destination = output.add_blank_page(page_size=(LETTER_WIDTH, LETTER_HEIGHT))
            destination.add_overlay(
                source_page,
                pikepdf.Rectangle(x, y, x + width, y + height),
                shrink=False,
                expand=False,
            )

            if "/Annots" in source_page.obj:
                annotation_pages.append(page_number)
            placements.append((page_number, width, height, x, y))

        output.save(output_path)
        output.close()

    # Reopen the saved file and verify its structural page geometry.
    with pikepdf.Pdf.open(output_path) as check:
        if len(check.pages) != len(placements):
            raise RuntimeError("Verification failed: output page count changed")
        for page_number, page in enumerate(check.pages, start=1):
            left, bottom, right, top = (Decimal(str(value)) for value in page.mediabox)
            if (
                abs(left) > EPSILON
                or abs(bottom) > EPSILON
                or abs(right - LETTER_WIDTH) > EPSILON
                or abs(top - LETTER_HEIGHT) > EPSILON
            ):
                raise RuntimeError(
                    f"Verification failed: page {page_number} is not US Letter"
                )

    first = placements[0]
    uniform = all(
        all(
            abs(actual - expected) <= EPSILON
            for actual, expected in zip(item[1:], first[1:])
        )
        for item in placements[1:]
    )
    print(f"Wrote: {output_path}")
    print(f"Pages: {len(placements)}")
    print("Output page size: 612 x 792 pt (8.5 x 11 in, US Letter)")
    if uniform:
        _, width, height, x, y = first
        print(f"Source page size: {width} x {height} pt")
        print(f"Placement translation: x={x} pt, y={y} pt")
    else:
        print("Source pages have varying sizes; each page was centered separately")
    print("Scale: 100% (shrink=False, expand=False)")
    print("Verification: page count and all output MediaBoxes passed")

    if annotation_pages:
        pages = ", ".join(str(number) for number in annotation_pages)
        print(
            f"Warning: page annotations are not copied by overlay composition "
            f"(source pages: {pages})",
            file=sys.stderr,
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Center every page of a PDF on US Letter without scaling. "
            "Pages larger than Letter are rejected."
        )
    )
    parser.add_argument("input", type=Path, help="input PDF")
    parser.add_argument("output", type=Path, help="output PDF")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        pad_to_letter(args.input, args.output)
    except (OSError, ValueError, RuntimeError, pikepdf.PdfError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
