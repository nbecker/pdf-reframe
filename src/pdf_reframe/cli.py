#!/usr/bin/env python3
"""Change PDF page frames without scaling page content."""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable

try:
    import pikepdf
except ModuleNotFoundError:
    sys.exit(
        "pdf-reframe requires pikepdf.\n"
        "Install it with: python3 -m pip install --user pikepdf"
    )


PT_PER_IN = Decimal(72)
MM_PER_IN = Decimal("25.4")
EPSILON = Decimal("0.001")


def mm_size(width: str, height: str) -> tuple[Decimal, Decimal]:
    return (
        Decimal(width) * PT_PER_IN / MM_PER_IN,
        Decimal(height) * PT_PER_IN / MM_PER_IN,
    )


PAPER_SIZES: dict[str, tuple[Decimal, Decimal]] = {
    "letter": (Decimal(612), Decimal(792)),
    "legal": (Decimal(612), Decimal(1008)),
    "tabloid": (Decimal(792), Decimal(1224)),
    "ledger": (Decimal(1224), Decimal(792)),
    "executive": (Decimal(522), Decimal(756)),
    "a0": mm_size("841", "1189"),
    "a1": mm_size("594", "841"),
    "a2": mm_size("420", "594"),
    "a3": mm_size("297", "420"),
    "a4": mm_size("210", "297"),
    "a5": mm_size("148", "210"),
    "a6": mm_size("105", "148"),
}

BOX_ATTRIBUTES = {
    "media": "mediabox",
    "crop": "cropbox",
    "trim": "trimbox",
    "bleed": "bleedbox",
    "art": "artbox",
}

ALIGNMENTS = {
    "center": (Decimal("0.5"), Decimal("0.5")),
    "north": (Decimal("0.5"), Decimal(1)),
    "south": (Decimal("0.5"), Decimal(0)),
    "east": (Decimal(1), Decimal("0.5")),
    "west": (Decimal(0), Decimal("0.5")),
    "ne": (Decimal(1), Decimal(1)),
    "nw": (Decimal(0), Decimal(1)),
    "se": (Decimal(1), Decimal(0)),
    "sw": (Decimal(0), Decimal(0)),
}

DIMENSION_RE = re.compile(
    r"^\s*"
    r"(?P<width>(?:\d+(?:\.\d*)?|\.\d+))\s*(?P<unit1>pt|in|mm|cm)"
    r"\s*[x×]\s*"
    r"(?P<height>(?:\d+(?:\.\d*)?|\.\d+))\s*(?P<unit2>pt|in|mm|cm)?"
    r"\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Placement:
    page_number: int
    source_width: Decimal
    source_height: Decimal
    target_width: Decimal
    target_height: Decimal
    translate_x: Decimal
    translate_y: Decimal
    left_change: Decimal
    right_change: Decimal
    bottom_change: Decimal
    top_change: Decimal
    annotation_count: int

    @property
    def crops(self) -> bool:
        return any(
            value < -EPSILON
            for value in (
                self.left_change,
                self.right_change,
                self.bottom_change,
                self.top_change,
            )
        )


def convert_to_points(value: Decimal, unit: str) -> Decimal:
    unit = unit.lower()
    if unit == "pt":
        return value
    if unit == "in":
        return value * PT_PER_IN
    if unit == "mm":
        return value * PT_PER_IN / MM_PER_IN
    if unit == "cm":
        return value * Decimal(10) * PT_PER_IN / MM_PER_IN
    raise ValueError(f"Unsupported unit: {unit}")


def parse_target(value: str) -> tuple[Decimal, Decimal]:
    named = PAPER_SIZES.get(value.lower())
    if named:
        return named

    match = DIMENSION_RE.match(value)
    if not match:
        names = ", ".join(PAPER_SIZES)
        raise ValueError(
            "target must be a named paper size "
            f"({names}) or dimensions such as 8.5inx11in or 210mmx297mm"
        )

    try:
        width = Decimal(match.group("width"))
        height = Decimal(match.group("height"))
    except InvalidOperation as error:
        raise ValueError(f"invalid target size: {value}") from error

    unit1 = match.group("unit1").lower()
    unit2 = (match.group("unit2") or unit1).lower()
    width_pt = convert_to_points(width, unit1)
    height_pt = convert_to_points(height, unit2)
    if width_pt <= 0 or height_pt <= 0:
        raise ValueError("target dimensions must be positive")
    return width_pt, height_pt


def parse_pages(specification: str, page_count: int) -> list[int]:
    if specification.lower() == "all":
        return list(range(page_count))

    selected: set[int] = set()
    for item in specification.split(","):
        item = item.strip()
        if not item:
            raise ValueError("empty item in page selection")
        if "-" in item:
            start_text, end_text = item.split("-", 1)
            try:
                start = int(start_text) if start_text else 1
                end = int(end_text) if end_text else page_count
            except ValueError as error:
                raise ValueError(f"invalid page range: {item}") from error
            if start > end:
                raise ValueError(f"descending page range is not supported: {item}")
            numbers: Iterable[int] = range(start, end + 1)
        else:
            try:
                numbers = (int(item),)
            except ValueError as error:
                raise ValueError(f"invalid page number: {item}") from error

        for number in numbers:
            if number < 1 or number > page_count:
                raise ValueError(
                    f"page {number} is outside the document's 1-{page_count} range"
                )
            selected.add(number - 1)

    if not selected:
        raise ValueError("no pages selected")
    return sorted(selected)


def decimal_box(page: pikepdf.Page, box_name: str) -> tuple[Decimal, ...]:
    box = getattr(page, BOX_ATTRIBUTES[box_name])
    values = tuple(Decimal(str(value)) for value in box)
    if len(values) != 4:
        raise ValueError(f"invalid {box_name} box")
    return values


def annotation_count(page: pikepdf.Page) -> int:
    annotations = page.obj.get("/Annots")
    if annotations is None:
        return 0
    try:
        return len(annotations)
    except TypeError:
        return 1


def inherited_page_value(page: pikepdf.Page, key: str, default: object) -> object:
    node = page.obj
    while node is not None:
        if key in node:
            return node[key]
        node = node.get("/Parent")
    return default


def plan_placement(
    page: pikepdf.Page,
    page_number: int,
    source_box: str,
    target_width: Decimal,
    target_height: Decimal,
    alignment: str,
) -> Placement:
    rotation = int(inherited_page_value(page, "/Rotate", 0)) % 360
    if rotation:
        raise ValueError(
            f"page {page_number} has /Rotate {rotation}; rotated source pages "
            "are not yet supported"
        )

    left, bottom, right, top = decimal_box(page, source_box)
    source_width = right - left
    source_height = top - bottom
    if source_width <= 0 or source_height <= 0:
        raise ValueError(f"page {page_number} has an invalid {source_box} box")

    horizontal_factor, vertical_factor = ALIGNMENTS[alignment]
    horizontal_change = target_width - source_width
    vertical_change = target_height - source_height

    destination_left = horizontal_change * horizontal_factor
    destination_bottom = vertical_change * vertical_factor
    destination_right = destination_left + source_width
    destination_top = destination_bottom + source_height

    return Placement(
        page_number=page_number,
        source_width=source_width,
        source_height=source_height,
        target_width=target_width,
        target_height=target_height,
        translate_x=destination_left - left,
        translate_y=destination_bottom - bottom,
        left_change=destination_left,
        right_change=target_width - destination_right,
        bottom_change=destination_bottom,
        top_change=target_height - destination_top,
        annotation_count=annotation_count(page),
    )


def format_number(value: Decimal) -> str:
    if abs(value) < EPSILON:
        value = Decimal(0)
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text if text else "0"


def format_edges(placement: Placement, crop: bool) -> str:
    edges = (
        ("L", placement.left_change),
        ("R", placement.right_change),
        ("B", placement.bottom_change),
        ("T", placement.top_change),
    )
    values = []
    for label, value in edges:
        amount = -value if crop else value
        if amount > EPSILON:
            values.append(f"{label} {format_number(amount)}")
    return ", ".join(values) if values else "none"


def print_report(
    placements: list[Placement],
    target_name: str,
    source_box: str,
    verbose: bool,
    dry_run: bool,
) -> None:
    crop_pages = [item.page_number for item in placements if item.crops]
    annotation_pages = [
        item.page_number for item in placements if item.annotation_count
    ]

    print("pdf-reframe geometry report")
    print(f"  operation:   {'dry run' if dry_run else 'write'}")
    print(f"  pages:       {len(placements)}")
    print(f"  source box:  {source_box}")
    print(f"  target:      {target_name}")
    print(
        "  target size: "
        f"{format_number(placements[0].target_width)} x "
        f"{format_number(placements[0].target_height)} pt"
    )
    print("  scale:       1 x 1 (scaling is never performed)")
    print(
        "  cropping:    "
        + (f"pages {','.join(map(str, crop_pages))}" if crop_pages else "none")
    )
    print(
        "  annotations: "
        + (
            f"pages {','.join(map(str, annotation_pages))}"
            if annotation_pages
            else "none"
        )
    )

    if verbose:
        for item in placements:
            print(f"\nPage {item.page_number}")
            print(
                "  source:      "
                f"{format_number(item.source_width)} x "
                f"{format_number(item.source_height)} pt"
            )
            print(
                "  translation: "
                f"{format_number(item.translate_x)}, "
                f"{format_number(item.translate_y)} pt"
            )
            print(f"  padding:     {format_edges(item, crop=False)} pt")
            print(f"  cropping:    {format_edges(item, crop=True)} pt")
            print("  scale:       1 x 1")


def transform_page(
    page: pikepdf.Page,
    placement: Placement,
    drop_annotations: bool,
) -> None:
    tx = format_number(placement.translate_x)
    ty = format_number(placement.translate_y)

    # q/Q isolates the translation from the page's existing graphics state.
    page.contents_add(f"q\n1 0 0 1 {tx} {ty} cm\n".encode("ascii"), prepend=True)
    page.contents_add(b"\nQ\n")

    target_box = pikepdf.Array([0, 0, placement.target_width, placement.target_height])
    page.mediabox = target_box
    page.cropbox = target_box
    page.trimbox = target_box
    page.bleedbox = target_box
    page.artbox = target_box

    if drop_annotations and "/Annots" in page.obj:
        del page.obj["/Annots"]


def verify_output(
    output_path: Path,
    selected_pages: list[int],
    target_width: Decimal,
    target_height: Decimal,
) -> None:
    with pikepdf.Pdf.open(output_path) as check:
        for index in selected_pages:
            left, bottom, right, top = decimal_box(check.pages[index], "media")
            if (
                abs(left) > EPSILON
                or abs(bottom) > EPSILON
                or abs(right - target_width) > EPSILON
                or abs(top - target_height) > EPSILON
            ):
                raise RuntimeError(
                    f"verification failed: page {index + 1} has the wrong MediaBox"
                )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdf-reframe",
        description=(
            "Change PDF page dimensions without scaling content. Padding is "
            "allowed by default; cropping requires --allow-crop."
        ),
    )
    parser.add_argument("input", type=Path, help="input PDF")
    parser.add_argument("output", type=Path, help="output PDF")
    parser.add_argument(
        "--target",
        required=True,
        metavar="SIZE",
        help="named paper size or dimensions, e.g. letter, a4, or 210mmx297mm",
    )
    parser.add_argument(
        "--allow-crop",
        action="store_true",
        help="permit content outside the target page to be clipped",
    )
    parser.add_argument(
        "--align",
        choices=ALIGNMENTS,
        default="center",
        help="source placement within the target (default: center)",
    )
    parser.add_argument(
        "--source-box",
        choices=BOX_ATTRIBUTES,
        default="crop",
        help="source page box to reframe (default: crop)",
    )
    parser.add_argument(
        "--landscape",
        action="store_true",
        help="swap the target width and height",
    )
    parser.add_argument(
        "--pages",
        default="all",
        metavar="RANGE",
        help="pages such as 2,5-7 or all (default: all)",
    )
    parser.add_argument(
        "--drop-annotations",
        action="store_true",
        help="explicitly discard annotations on transformed pages",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report geometry without writing an output PDF",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="replace an existing output file",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="report geometry for every selected page",
    )
    return parser


def run(args: argparse.Namespace) -> None:
    input_path: Path = args.input
    output_path: Path = args.output
    if input_path.resolve() == output_path.resolve():
        raise ValueError("input and output paths must be different")
    if output_path.exists() and not args.overwrite and not args.dry_run:
        raise ValueError(
            f"output already exists: {output_path} (use --overwrite to replace it)"
        )

    target_width, target_height = parse_target(args.target)
    if args.landscape and target_width < target_height:
        target_width, target_height = target_height, target_width

    with pikepdf.Pdf.open(input_path) as pdf:
        selected_pages = parse_pages(args.pages, len(pdf.pages))
        placements = [
            plan_placement(
                pdf.pages[index],
                index + 1,
                args.source_box,
                target_width,
                target_height,
                args.align,
            )
            for index in selected_pages
        ]

        crop_pages = [item.page_number for item in placements if item.crops]
        if crop_pages and not args.allow_crop and not args.dry_run:
            pages = ",".join(map(str, crop_pages))
            raise ValueError(
                f"target would crop pages {pages}; inspect with --dry-run and "
                "authorize with --allow-crop"
            )

        annotated = [item.page_number for item in placements if item.annotation_count]
        if annotated and not args.drop_annotations and not args.dry_run:
            pages = ",".join(map(str, annotated))
            raise ValueError(
                f"pages {pages} contain annotations whose coordinates would no "
                "longer align; use --drop-annotations to discard them explicitly"
            )

        print_report(
            placements,
            args.target,
            args.source_box,
            args.verbose,
            args.dry_run,
        )
        if args.dry_run:
            return

        for index, placement in zip(selected_pages, placements):
            transform_page(pdf.pages[index], placement, args.drop_annotations)

        pdf.save(output_path)

    verify_output(output_path, selected_pages, target_width, target_height)
    print(f"\nWrote: {output_path}")
    print("Verification: selected MediaBoxes passed")


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    try:
        run(args)
    except (OSError, ValueError, RuntimeError, pikepdf.PdfError) as error:
        print(f"pdf-reframe: error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
