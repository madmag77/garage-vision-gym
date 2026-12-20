import re

import cv2
import numpy as np
import pytest

from gymvision.calib.board import (
    CAPTION_MIN_MM,
    PAGE_MARGIN_MM,
    UNPRINTED_MM,
    BoardSpec,
    render_board,
    render_page,
    render_tiled_pages,
    save_board,
    save_tiled_board,
)
from gymvision.cli import main


def test_default_board_is_the_a4_one():
    spec = BoardSpec()
    assert spec == BoardSpec.for_paper("A4")
    assert (spec.squares_x, spec.squares_y, spec.square_mm, spec.marker_mm) == (4, 6, 40.0, 30.0)
    assert spec.n_corners == 15
    corners = spec.board().getChessboardCorners()
    assert corners.shape == (15, 3)
    assert np.ptp(corners[:, 0]) == pytest.approx(0.08)  # 4 squares across: 3 inner corners, 2 squares apart
    assert BoardSpec.from_dict(spec.to_dict()) == spec


def test_larger_papers_and_a_measured_square():
    a3 = BoardSpec.for_paper("A3")
    assert (a3.squares_x, a3.squares_y, a3.square_mm) == (5, 7, 50.0)
    assert np.ptp(a3.board().getChessboardCorners()[:, 0]) == pytest.approx(0.15)  # 4 corners, 3 squares apart
    assert BoardSpec.for_paper("A2").square_mm == 70.0
    measured = BoardSpec.for_paper("A4", square_mm=39.6)  # the printer shrank it a little
    assert measured.square_mm == 39.6 and measured.marker_mm == pytest.approx(29.7)
    with pytest.raises(ValueError, match="paper"):
        BoardSpec.for_paper("letter")


@pytest.mark.parametrize("paper", ["A4", "A3", "A2"])
def test_the_printed_page_shows_the_whole_board(paper):
    spec = BoardSpec.for_paper(paper)
    _, ids, _, _ = cv2.aruco.CharucoDetector(spec.board()).detectBoard(render_page(spec, paper, px_per_square=150))
    assert ids is not None and len(ids) == spec.n_corners


def test_rendered_board_is_detected_with_every_corner():
    spec = BoardSpec()
    corners, ids, _, _ = cv2.aruco.CharucoDetector(spec.board()).detectBoard(render_board(spec, px_per_square=120))
    assert ids is not None and len(ids) == spec.n_corners


def test_pdf_page_is_exactly_a4_with_a_100_mm_ruler(tmp_path):
    pdf, png, (w_mm, h_mm) = save_board(BoardSpec(), tmp_path / "board.pdf", px_per_square=200)
    assert (w_mm, h_mm) == pytest.approx((210.0, 297.0))
    box = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]", pdf.read_bytes())
    assert float(box.group(1)) / 72 * 25.4 == pytest.approx(210.0, abs=0.2)
    assert float(box.group(2)) / 72 * 25.4 == pytest.approx(297.0, abs=0.2)
    page = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
    assert page.shape == (1485, 1050)  # 5 px per mm
    rows = np.flatnonzero((page < 128).sum(axis=1) >= 0.9 * 100 * 5)  # the ruler: one dark line 100 mm long
    ruler = page[rows[-1]] < 128
    assert np.flatnonzero(ruler)[-1] - np.flatnonzero(ruler)[0] == pytest.approx(500, abs=3)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"marker_mm": 50.0}, "marker"),
        ({"dictionary": "DICT_NOPE"}, "dictionary"),
        ({"squares_x": 11, "squares_y": 11}, "markers"),
    ],
)
def test_bad_boards_are_rejected(kwargs, message):
    with pytest.raises(ValueError, match=message):
        BoardSpec(**kwargs)


def test_a_board_too_big_for_the_paper_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="does not fit A4"):
        save_board(BoardSpec.for_paper("A3"), tmp_path / "board.pdf", paper="A4", px_per_square=50)


def test_board_command(tmp_path, capsys):
    assert main(["board", "-o", str(tmp_path / "a4" / "board.pdf")]) == 0
    out = capsys.readouterr().out
    assert "A4 page 210.0 x 297.0 mm" in out and "4x6 squares of 40 mm" in out and "100%" in out
    assert (tmp_path / "a4" / "board.png").exists()
    assert main(["board", "-o", str(tmp_path / "a3" / "board.pdf"), "--paper", "A3"]) == 0
    assert "A3 page 297.0 x 420.0 mm" in capsys.readouterr().out


TILED = BoardSpec(6, 6, 85.0, 63.75)  # the 600 mm box: 6x6 squares of 85 mm
TILED_PX = 100  # px per square: small, so the tests are quick
MARKS_PX_MM = 1.2  # enough px per mm that a pixel of rounding is far smaller than the marks


SHORT = BoardSpec(5, 5, 85.0, 63.75)  # 2 x 3 squares per sheet: the last column and row hold fewer
WIDE = BoardSpec(4, 3, 140.0, 105.0)  # only landscape A4 holds a 140 mm square next to another (2 x 1 per sheet)
NARROW = BoardSpec(5, 6, 85.66, 64.245)  # last column one square wide, last row three squares: tallest blocks
CASES = [
    pytest.param(TILED, id="6x6-85"),
    pytest.param(SHORT, id="5x5-85-short-edges"),
    pytest.param(WIDE, id="4x3-140"),
    pytest.param(NARROW, id="5x6-85.66-one-wide"),
]


def _block_box(spec, page, layout, c, r, px=TILED_PX):
    """(x0, y0, x1, y1) in pixels of the block of sheet (row r, column c): top margin, centred."""
    px_mm = px / spec.square_mm
    w = min(layout.per_sheet_x, spec.squares_x - c * layout.per_sheet_x) * px
    h = min(layout.per_sheet_y, spec.squares_y - r * layout.per_sheet_y) * px
    x0, y0 = round((page.shape[1] - w) / 2), round(PAGE_MARGIN_MM * px_mm)
    return x0, y0, x0 + w, y0 + h


def test_the_600_mm_box_board_tiles_into_six_portrait_a4_sheets():
    pages, layout = render_tiled_pages(TILED, "A4", TILED_PX)
    assert len(pages) == 6
    assert (layout.sheets_x, layout.sheets_y) == (3, 2)
    assert (layout.per_sheet_x, layout.per_sheet_y) == (2, 3)
    assert layout.orientation == "portrait"
    assert (layout.width_mm, layout.height_mm) == pytest.approx((510.0, 510.0))
    px_mm = TILED_PX / TILED.square_mm
    assert all(p.dtype == np.uint8 and p.shape == (round(297 * px_mm), round(210 * px_mm)) for p in pages)


def test_a_wide_board_picks_the_orientation_with_fewer_sheets():
    spec = BoardSpec(6, 4, 85.0, 63.75)  # portrait: 3 x 2 sheets; landscape: 2 x 2
    pages, layout = render_tiled_pages(spec, "A4", 50)
    assert layout.orientation == "landscape" and (layout.sheets_x, layout.sheets_y) == (2, 2)
    assert (layout.per_sheet_x, layout.per_sheet_y) == (3, 2)
    assert pages[0].shape[1] > pages[0].shape[0]


def test_the_last_sheets_may_hold_fewer_squares():
    spec = BoardSpec(5, 5, 85.0, 63.75)  # 2 across and 3 down per sheet: 3 x 2 sheets, the last column has 1 square
    pages, layout = render_tiled_pages(spec, "A4", 50)
    assert (layout.sheets_x, layout.sheets_y, len(pages)) == (3, 2, 6)
    assert (layout.width_mm, layout.height_mm) == pytest.approx((425.0, 425.0))


@pytest.mark.parametrize("spec", CASES)
def test_blocks_are_the_whole_board_cut_on_square_edges(spec):
    pages, layout = render_tiled_pages(spec, "A4", TILED_PX)
    assert len(pages) == layout.sheets_x * layout.sheets_y
    whole = spec.board().generateImage(
        (spec.squares_x * TILED_PX, spec.squares_y * TILED_PX), marginSize=0, borderBits=1
    )
    stitched = np.full_like(whole, 7)
    for r in range(layout.sheets_y):
        for c in range(layout.sheets_x):
            page = pages[r * layout.sheets_x + c]
            x0, y0, x1, y1 = _block_box(spec, page, layout, c, r)
            gx, gy = c * layout.per_sheet_x * TILED_PX, r * layout.per_sheet_y * TILED_PX
            expected = whole[gy : gy + y1 - y0, gx : gx + x1 - x0]
            assert np.array_equal(page[y0:y1, x0:x1], expected)
            stitched[gy : gy + y1 - y0, gx : gx + x1 - x0] = page[y0:y1, x0:x1]
    assert np.array_equal(stitched, whole)
    padded = cv2.copyMakeBorder(stitched, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255)
    _, ids, _, _ = cv2.aruco.CharucoDetector(spec.board()).detectBoard(padded)
    assert ids is not None and len(ids) == spec.n_corners


@pytest.mark.parametrize("spec", CASES)
def test_cut_marks_are_on_inner_edges_only_and_never_over_squares(spec):
    px = round(MARKS_PX_MM * spec.square_mm)
    pages, layout = render_tiled_pages(spec, "A4", px)
    px_mm = px / spec.square_mm
    edge = round(UNPRINTED_MM * px_mm) - 1
    for r in range(layout.sheets_y):
        for c in range(layout.sheets_x):
            page = pages[r * layout.sheets_x + c]
            x0, y0, x1, y1 = _block_box(spec, page, layout, c, r, px)
            dark = page < 128
            dark[y0:y1, x0:x1] = False  # the squares themselves
            last_c, last_r = layout.sheets_x - 1, layout.sheets_y - 1
            # vertical marks above the block: one per inner side edge, at that edge's column
            assert dark[:y0, x0 - 1 : x0 + 1].any() == (c > 0) and dark[:y0, x1 - 2 : x1 + 1].any() == (c < last_c)
            # horizontal marks beside the block: at the top edge's row if a sheet is above, at the bottom's if below
            beside = np.zeros_like(dark)
            beside[:, :x0] = dark[:, :x0]
            beside[:, x1:] = dark[:, x1:]
            assert beside[y0 - 1 : y0 + 1].any() == (r > 0) and beside[y1 - 2 : y1 + 1].any() == (r < last_r)
            # the marks stay out of the ~5 mm the printer leaves blank
            assert not dark[:edge].any() and not beside[:, :edge].any() and not beside[:, -edge:].any()
            # the caption is as wide as the block but at least CAPTION_MIN_MM, inside the sheet, and starts at the
            # block's left edge (further left on a narrow sheet, which a cut may then trim)
            page_w = page.shape[1] / px_mm
            width = min(max((x1 - x0) / px_mm, CAPTION_MIN_MM), page_w - 2 * PAGE_MARGIN_MM)
            left = min(x0 / px_mm, page_w - PAGE_MARGIN_MM - width)
            caption = dark[y1 + round(12 * px_mm) :]
            cols = np.flatnonzero(caption.any(axis=0))
            assert cols[0] >= round(left * px_mm) - 1 and cols[-1] <= round((left + width) * px_mm) + 1
            assert not dark[-edge:].any()  # nothing in the unprinted strip at the bottom


def test_each_sheet_carries_the_ruler_and_says_which_sheet_it_is():
    pages, layout = render_tiled_pages(TILED, "A4", 200)
    px_mm = 200 / TILED.square_mm
    page = pages[4]
    below = page[round((PAGE_MARGIN_MM + layout.per_sheet_y * TILED.square_mm) * px_mm) :]
    rows = np.flatnonzero((below < 128).sum(axis=1) >= 0.9 * 100 * px_mm)
    ruler = below[rows[0]] < 128
    assert np.flatnonzero(ruler)[-1] - np.flatnonzero(ruler)[0] == pytest.approx(100 * px_mm, abs=4)
    ink = np.flatnonzero((page < 128).any(axis=0)), np.flatnonzero((page < 128).any(axis=1))
    assert ink[0][0] >= 3 * px_mm and ink[0][-1] <= page.shape[1] - 3 * px_mm  # nothing runs off the sheet
    assert ink[1][-1] <= page.shape[0] - 3 * px_mm
    assert pages[0].shape == page.shape and not np.array_equal(pages[0], page)  # captions differ per sheet


def test_a_square_too_big_for_the_paper_is_rejected():
    big = BoardSpec(2, 2, 200.0, 150.0)  # 194 x 257 mm usable (portrait): no 200 mm square fits either way
    with pytest.raises(ValueError, match="square"):
        render_tiled_pages(big, "A4", 20)


def test_tiled_pdf_has_one_a4_page_per_sheet_and_a_png_each(tmp_path):
    pdf, pngs, layout = save_tiled_board(TILED, tmp_path / "board.pdf", px_per_square=200)
    data = pdf.read_bytes()
    assert len(re.findall(rb"/Type\s*/Page\b", data)) == 6
    boxes = re.findall(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]", data)
    assert len(boxes) == 6
    for w, h in boxes:
        assert float(w) / 72 * 25.4 == pytest.approx(210.0, abs=0.3)
        assert float(h) / 72 * 25.4 == pytest.approx(297.0, abs=0.3)
    assert [p.name for p in pngs] == [f"board-sheet{n}.png" for n in range(1, 7)]
    assert all(p.exists() for p in pngs) and layout.sheets_x == 3


def test_board_tile_command(tmp_path, capsys):
    out_pdf = tmp_path / "t" / "board.pdf"
    assert main(["board", "--tile", "--squares", "6x6", "--square-mm", "85", "-o", str(out_pdf)]) == 0
    out = capsys.readouterr().out
    assert "6 A4 sheets, 3 across x 2 down; 6x6 squares of 85 mm, assembled 510 x 510 mm" in out
    assert str(out_pdf) in out and "board-sheet6.png" in out
    assert "100%" in out and "diagonals" in out and "--square-mm" in out
    assert (tmp_path / "t" / "board-sheet1.png").exists()


@pytest.mark.parametrize("extra", [[], ["--squares", "6x6"], ["--square-mm", "85"]])
def test_board_tile_needs_squares_and_square_mm(tmp_path, capsys, extra):
    assert main(["board", "--tile", *extra, "-o", str(tmp_path / "board.pdf")]) == 2
    err = capsys.readouterr().err
    assert "--squares" in err and "--square-mm" in err
