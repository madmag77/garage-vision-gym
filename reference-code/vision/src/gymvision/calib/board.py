"""The ChArUco calibration board and its printable page (PDF + PNG at exact size, with a scale-check ruler)."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

PAPER_MM = {"A4": (210.0, 297.0), "A3": (297.0, 420.0), "A2": (420.0, 594.0)}
# squares across, squares down, square side: the largest squares that fit the sheet with the ruler and the caption
PAPER_BOARDS = {"A4": (4, 6, 40.0), "A3": (5, 7, 50.0), "A2": (5, 7, 70.0)}
MARKER_RATIO = 0.75  # marker side / square side
PAGE_MARGIN_MM = 8.0  # white space at the sheet's edges (printers do not print the outer ~5 mm)
RULER_MM = 100.0
FOOTER_MM = 24.0  # ruler, its labels and two lines of caption under the board


@dataclass(frozen=True)
class BoardSpec:
    squares_x: int = 4
    squares_y: int = 6
    square_mm: float = 40.0  # as printed: measure it, and pass the measured size if the printer scaled it
    marker_mm: float = 30.0
    dictionary: str = "DICT_4X4_50"

    def __post_init__(self) -> None:
        if not 0 < self.marker_mm < self.square_mm:
            raise ValueError(f"marker_mm ({self.marker_mm}) must be between 0 and square_mm ({self.square_mm})")
        if not hasattr(cv2.aruco, self.dictionary):
            raise ValueError(f"unknown ArUco dictionary {self.dictionary!r}")
        available = self._dict().bytesList.shape[0]
        needed = self.squares_x * self.squares_y // 2
        if needed > available:
            raise ValueError(
                f"{self.squares_x}x{self.squares_y} needs {needed} markers; {self.dictionary} has {available}"
            )

    @classmethod
    def for_paper(cls, paper: str = "A4", square_mm: float | None = None) -> BoardSpec:
        """The board printed on `paper`. square_mm: the printed square as measured (the markers scale with it)."""
        if paper not in PAPER_BOARDS:
            raise ValueError(f"unknown paper {paper!r}; expected one of {', '.join(PAPER_BOARDS)}")
        x, y, mm = PAPER_BOARDS[paper]
        mm = mm if square_mm is None else square_mm
        return cls(x, y, mm, mm * MARKER_RATIO)

    def _dict(self):
        return cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, self.dictionary))

    def board(self) -> cv2.aruco.CharucoBoard:
        return cv2.aruco.CharucoBoard(
            (self.squares_x, self.squares_y), self.square_mm / 1000.0, self.marker_mm / 1000.0, self._dict()
        )

    @property
    def n_corners(self) -> int:
        return (self.squares_x - 1) * (self.squares_y - 1)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> BoardSpec:
        return cls(**d)


def render_board(spec: BoardSpec, px_per_square: int = 600, margin_squares: float = 0.25) -> np.ndarray:
    """Grayscale image of the board: exactly px_per_square pixels per square, plus a white margin."""
    margin = round(margin_squares * px_per_square)
    size = (spec.squares_x * px_per_square + 2 * margin, spec.squares_y * px_per_square + 2 * margin)
    return spec.board().generateImage(size, marginSize=margin, borderBits=1)


def _draw_footer(
    page: np.ndarray,
    px_mm: float,
    page_w: float,
    top: float,
    lines: list[str],
    size_mm: float = 2.5,
    first_mm: float = 15.0,
    pitch_mm: float = 5.0,
    wrap: bool = False,
    text_left_mm: float = PAGE_MARGIN_MM,
    text_width_mm: float | None = None,
) -> None:
    """The 100 mm ruler (its line `top` mm from the sheet's top) with its labels, and caption lines under it.
    first_mm, pitch_mm: the first caption line's baseline below the ruler line, and the line spacing.
    wrap: break lines wider than text_width_mm (default: the sheet inside its margins) that start at text_left_mm."""

    def mm(v: float) -> int:
        return round(v * px_mm)

    left = (page_w - RULER_MM) / 2
    line = max(1, mm(0.3))
    cv2.line(page, (mm(left), mm(top)), (mm(left + RULER_MM), mm(top)), 0, line)
    for i in range(11):
        x = mm(left + 10.0 * i)
        cv2.line(page, (x, mm(top)), (x, mm(top + (5.0 if i % 5 == 0 else 3.0))), 0, line)
    font, scale = cv2.FONT_HERSHEY_SIMPLEX, mm(size_mm) / 22.0  # about size_mm high capitals
    thick = max(1, mm(0.25))

    def text(s: str, x_mm: float, y_mm: float) -> None:
        cv2.putText(page, s, (mm(x_mm), mm(y_mm)), font, scale, 0, thick, cv2.LINE_AA)

    max_w = page_w - 2 * PAGE_MARGIN_MM if text_width_mm is None else text_width_mm

    def fits(s: str) -> bool:
        return cv2.getTextSize(s, font, scale, thick)[0][0] <= mm(max_w)

    text("0", left - 1.0, top + 9.0)
    text(f"{RULER_MM:g} mm", left + RULER_MM - 4.0, top + 9.0)
    rows: list[str] = []
    for caption in lines:
        row = ""
        for word in caption.split(" ") if wrap else [caption]:
            if row and not fits(f"{row} {word}"):
                rows.append(row)
                row = word
            else:
                row = f"{row} {word}" if row else word
        rows.append(row)
    for i, row in enumerate(rows):
        text(row, text_left_mm, top + first_mm + pitch_mm * i)


def render_page(spec: BoardSpec, paper: str = "A4", px_per_square: int = 600) -> np.ndarray:
    """Grayscale image of the whole sheet at px_per_square / square_mm pixels per mm: the board at the top, then a
    100 mm ruler to check the print scale and the printing instructions."""
    if paper not in PAPER_MM:
        raise ValueError(f"unknown paper {paper!r}; expected one of {', '.join(PAPER_MM)}")
    px_mm = px_per_square / spec.square_mm
    page_w, page_h = PAPER_MM[paper]
    board = render_board(spec, px_per_square, margin_squares=0.15)
    board_w, board_h = board.shape[1] / px_mm, board.shape[0] / px_mm
    if board_w + 2 * PAGE_MARGIN_MM > page_w or board_h + FOOTER_MM + 2 * PAGE_MARGIN_MM > page_h:
        raise ValueError(
            f"a {spec.squares_x}x{spec.squares_y} board of {spec.square_mm:g} mm squares ({board_w:.0f} x "
            f"{board_h:.0f} mm) with its ruler does not fit {paper} ({page_w:g} x {page_h:g} mm); "
            f"use a larger --paper or smaller squares"
        )
    page = np.full((round(page_h * px_mm), round(page_w * px_mm)), 255, np.uint8)
    x0, y0 = round((page.shape[1] - board.shape[1]) / 2), round(PAGE_MARGIN_MM * px_mm)
    page[y0 : y0 + board.shape[0], x0 : x0 + board.shape[1]] = board

    _draw_footer(
        page,
        px_mm,
        page_w,
        PAGE_MARGIN_MM + board_h + 3.0,
        [
            "PRINT AT 100% (ACTUAL SIZE, NO FIT TO PAGE). GLUE FLAT ON RIGID BOARD.",
            f"CHECK: THE RULER IS {RULER_MM:g} MM, ONE SQUARE {spec.square_mm:g} MM. {spec.squares_x}X{spec.squares_y} "
            f"{spec.dictionary}, {paper}",
        ],
    )
    return page


def save_board(
    spec: BoardSpec, pdf_path: str | Path, paper: str = "A4", px_per_square: int = 600
) -> tuple[Path, Path, tuple[float, float]]:
    """Write the sheet as a PDF whose page is exactly `paper` (print at 100%) and as a PNG next to it.

    Returns (pdf, png, (width_mm, height_mm)) of the page."""
    from PIL import Image

    pdf = Path(pdf_path)
    png = pdf.with_suffix(".png")
    page = render_page(spec, paper, px_per_square)
    cv2.imwrite(str(png), page)
    dpi = px_per_square * 25.4 / spec.square_mm
    Image.fromarray(page).save(pdf, "PDF", resolution=dpi)
    h, w = page.shape
    return pdf, png, (w * spec.square_mm / px_per_square, h * spec.square_mm / px_per_square)


@dataclass(frozen=True)
class TileLayout:
    """How a board is cut into sheets: sheets across x down, whole squares per sheet (the last column or row of
    sheets may hold fewer), the orientation of every sheet, and the assembled board's size."""

    sheets_x: int
    sheets_y: int
    per_sheet_x: int
    per_sheet_y: int
    orientation: str
    width_mm: float
    height_mm: float

    @property
    def sheets(self) -> int:
        return self.sheets_x * self.sheets_y


CAPTION_MIN_MM = 150.0  # the caption wraps at least this wide, so it stays short on sheets one square wide
MARK_GAP_MM = 0.5  # cut marks start this far outside the block
UNPRINTED_MM = 5.0  # printers leave the outer ~5 mm of the sheet blank: the marks end inside it
MARK_LEN_MM = PAGE_MARGIN_MM - UNPRINTED_MM - MARK_GAP_MM
MARK_LEN_BELOW_MM = 2.0  # under the block the ruler starts 3 mm down


def _tile_layout(spec: BoardSpec, paper: str) -> TileLayout:
    if paper not in PAPER_MM:
        raise ValueError(f"unknown paper {paper!r}; expected one of {', '.join(PAPER_MM)}")
    best = None
    for orientation, (w, h) in (("portrait", PAPER_MM[paper]), ("landscape", PAPER_MM[paper][::-1])):
        fit_x = int((w - 2 * PAGE_MARGIN_MM) / spec.square_mm + 1e-9)
        fit_y = int((h - 2 * PAGE_MARGIN_MM - FOOTER_MM) / spec.square_mm + 1e-9)
        if fit_x < 1 or fit_y < 1:
            continue
        per_x, per_y = min(fit_x, spec.squares_x), min(fit_y, spec.squares_y)
        sheets_x, sheets_y = math.ceil(spec.squares_x / per_x), math.ceil(spec.squares_y / per_y)
        if best is None or sheets_x * sheets_y < best.sheets:  # portrait wins a tie
            best = TileLayout(
                sheets_x,
                sheets_y,
                per_x,
                per_y,
                orientation,
                spec.squares_x * spec.square_mm,
                spec.squares_y * spec.square_mm,
            )
    if best is None:
        raise ValueError(
            f"one square of {spec.square_mm:g} mm does not fit a {paper} sheet with {PAGE_MARGIN_MM:g} mm margins "
            f"and {FOOTER_MM:g} mm for the ruler and caption; use smaller squares or a larger --paper"
        )
    return best


def render_tiled_pages(
    spec: BoardSpec, paper: str = "A4", px_per_square: int = 600
) -> tuple[list[np.ndarray], TileLayout]:
    """The board cut into blocks of whole squares, one grayscale page per block (row by row from the top left).

    Each page is the whole sheet at px_per_square / square_mm pixels per mm: its block at the top margin, centred,
    cut marks in the margin on every block edge that meets another sheet, then the ruler and the caption."""
    layout = _tile_layout(spec, paper)
    page_w, page_h = PAPER_MM[paper] if layout.orientation == "portrait" else PAPER_MM[paper][::-1]
    px_mm = px_per_square / spec.square_mm
    whole = spec.board().generateImage(
        (spec.squares_x * px_per_square, spec.squares_y * px_per_square), marginSize=0, borderBits=1
    )
    size = f"{spec.squares_x}X{spec.squares_y} SQUARES OF {spec.square_mm:g} MM"
    gap = max(1, round(MARK_GAP_MM * px_mm))  # never touching the block
    long_, short = round(MARK_LEN_MM * px_mm), round(MARK_LEN_BELOW_MM * px_mm)
    pages = []
    for r in range(layout.sheets_y):
        for c in range(layout.sheets_x):
            gx, gy = c * layout.per_sheet_x, r * layout.per_sheet_y
            block = whole[
                gy * px_per_square : (gy + layout.per_sheet_y) * px_per_square,
                gx * px_per_square : (gx + layout.per_sheet_x) * px_per_square,
            ]
            page = np.full((round(page_h * px_mm), round(page_w * px_mm)), 255, np.uint8)
            bh, bw = block.shape
            x0, y0 = round((page.shape[1] - bw) / 2), round(PAGE_MARGIN_MM * px_mm)
            x1, y1 = x0 + bw, y0 + bh
            page[y0:y1, x0:x1] = block
            if c > 0:  # a neighbour on the left: the edge's line continues above and below the block
                cv2.line(page, (x0, y0 - gap), (x0, y0 - gap - long_), 0, 1)
                cv2.line(page, (x0, y1 + gap), (x0, y1 + gap + short), 0, 1)
            if c < layout.sheets_x - 1:
                cv2.line(page, (x1 - 1, y0 - gap), (x1 - 1, y0 - gap - long_), 0, 1)
                cv2.line(page, (x1 - 1, y1 + gap), (x1 - 1, y1 + gap + short), 0, 1)
            if r > 0:  # a neighbour above: the edge's line continues left and right of the block
                cv2.line(page, (x0 - gap, y0), (x0 - gap - long_, y0), 0, 1)
                cv2.line(page, (x1 + gap, y0), (x1 + gap + long_, y0), 0, 1)
            if r < layout.sheets_y - 1:
                cv2.line(page, (x0 - gap, y1 - 1), (x0 - gap - long_, y1 - 1), 0, 1)
                cv2.line(page, (x1 + gap, y1 - 1), (x1 + gap + long_, y1 - 1), 0, 1)
            # as wide as the block, but not narrower than CAPTION_MIN_MM (a narrow sheet's caption may lose its start
            # when it is cut) and inside the sheet
            caption_w = min(max(bw / px_mm, CAPTION_MIN_MM), page_w - 2 * PAGE_MARGIN_MM)
            _draw_footer(
                page,
                px_mm,
                page_w,
                PAGE_MARGIN_MM + bh / px_mm + 3.0,
                [
                    f"SHEET {r * layout.sheets_x + c + 1}/{layout.sheets}: ROW {r + 1}, COLUMN {c + 1} "
                    f"(ROWS FROM THE TOP)",
                    "PRINT AT 100% (ACTUAL SIZE, NO FIT TO PAGE). CUT ALONG THE MARKS AND BUTT THE SHEETS "
                    "TOGETHER, KEEPING THE OUTER WHITE BORDER. GLUE FLAT ON A RIGID BOARD.",
                    f"{size} = {layout.width_mm:g} X {layout.height_mm:g} MM; MEASURE ACROSS THE WHOLE BOARD. "
                    f"{spec.dictionary}, {paper}",
                ],
                size_mm=2.0,
                first_mm=12.0,
                pitch_mm=3.6,
                wrap=True,
                text_left_mm=min(x0 / px_mm, page_w - PAGE_MARGIN_MM - caption_w),
                text_width_mm=caption_w,
            )
            pages.append(page)
    return pages, layout


def save_tiled_board(
    spec: BoardSpec, pdf_path: str | Path, paper: str = "A4", px_per_square: int = 600
) -> tuple[Path, list[Path], TileLayout]:
    """Write the sheets as one multi-page PDF (every page exactly `paper`, print at 100%) and one PNG per sheet
    next to it, `<stem>-sheet<n>.png`. Returns (pdf, pngs, layout)."""
    from PIL import Image

    pdf = Path(pdf_path)
    pages, layout = render_tiled_pages(spec, paper, px_per_square)
    pngs = []
    for n, page in enumerate(pages, 1):
        pngs.append(pdf.with_name(f"{pdf.stem}-sheet{n}.png"))
        cv2.imwrite(str(pngs[-1]), page)
    images = [Image.fromarray(p) for p in pages]
    images[0].save(
        pdf, "PDF", resolution=px_per_square * 25.4 / spec.square_mm, save_all=True, append_images=images[1:]
    )
    return pdf, pngs, layout
