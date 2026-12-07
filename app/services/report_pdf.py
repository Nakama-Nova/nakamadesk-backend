"""Lists and statements as A4 PDFs on the letterhead, each ending with signature lines.

Every printout of the timber depot and of demolition goes through here, so they look alike:
a title, a few facts, one or more tables, and at the end who checked it and who printed it.
"""

import io
from types import SimpleNamespace
from typing import List, Optional, Sequence, Tuple

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import (
    Image,
    KeepTogether,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.services.letter_pdf_service import P, _grid, _kv, _page, day

W = 174 * mm  # the text width: A4 less two 18 mm margins
LINE = "_" * 34
BOX_W, BOX_H = 55 * mm, 18 * mm
MAX_ROWS = 3000  # a printout is for reading: past this the filters should be narrower

# (heading, column titles, rows, column weights, indexes of right-aligned columns)
Section = Tuple[
    str, Sequence[str], Sequence[Sequence[str]], Sequence[float], Sequence[int]
]


def word(text) -> str:
    return str(text or "").replace("_", " ")


def heading(title, body) -> list:
    head = P(title, "bold")
    head.keepWithNext = True  # never a heading alone at the foot of a page
    return [Spacer(1, 10), head, Spacer(1, 3), body]


def table(columns, rows, weights, right=()) -> Table:
    scale = W / sum(weights)
    return _grid(
        list(columns),
        [list(r) for r in rows],
        [w * scale for w in weights],
        right_cols=right,
    )


def facts(rows) -> Table:
    return _kv([(k, v) for k, v in rows])


def _picture(data):
    """The signature at a size that fits its box, or an empty space to sign in."""
    if data:
        img = Image(io.BytesIO(data))
        scale = min(BOX_W / img.imageWidth, BOX_H / img.imageHeight)
        img.drawWidth, img.drawHeight, img.hAlign = (
            img.imageWidth * scale,
            img.imageHeight * scale,
            "LEFT",
        )
        return img
    return Spacer(1, BOX_H)


def signatures(left_lines, printed_by, signature, printed_on) -> list:
    """Two lines to sign: the person who checks it (by hand) and whoever prints it, whose own
    uploaded signature picture is placed when they have one."""
    cells = [
        [Spacer(1, BOX_H), _picture(signature)],
        [P(LINE), P(LINE)],
        [
            P("<br/>".join(left_lines), "small"),
            P(
                f"Prepared by {printed_by or '-'}<br/>Printed on {day(printed_on)}",
                "small",
            ),
        ],
    ]
    t = Table(cells, colWidths=[83 * mm, 83 * mm], hAlign="LEFT")
    t.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
                ("VALIGN", (0, -1), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    return [P("Signatures", "bold"), Spacer(1, 4), t]


def build(story: list, title: str, ref: str, letterhead: dict) -> bytes:
    """Lay a finished story out on the letterhead. The first item is the page title."""
    page = _page(
        SimpleNamespace(
            payload={"letterhead": letterhead},
            status="issued",
            number=ref,
            foot="Printed from the system; the signatures below make it a record.",
        )
    )
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=48 * mm,
        bottomMargin=24 * mm,
        title=f"{ref} {title}",
        author=letterhead.get("name") or "",
    )
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return buf.getvalue()


def render(
    title: str,
    ref: str,
    about: Sequence[Tuple[str, str]],
    sections: List[Section],
    letterhead: dict,
    printed_by: Optional[str],
    signature: Optional[bytes],
    printed_on,
    left_lines: Sequence[str] = ("Checked by",),
) -> bytes:
    """One list: the title, a few facts, each section as a table, then the signature lines."""
    story: list = [P(title.upper(), "title"), Spacer(1, 6)]
    if about:
        story.append(facts(about))
    for name, columns, rows, weights, right in sections:
        if rows:
            story += heading(name, table(columns, rows, weights, right))
        else:
            story += heading(name, P("Nothing to show.", "small"))
    story += [
        Spacer(1, 16),
        KeepTogether(signatures(left_lines, printed_by, signature, printed_on)),
    ]
    return build(story, title, ref, letterhead)
