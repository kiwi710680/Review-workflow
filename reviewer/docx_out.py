"""小型 Word 輸出：標題、段落、條列、表格。甘特圖段落草稿與機器人稿件對照共用。"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

FONT = "Microsoft JhengHei"
NEED_COLOR = RGBColor(0xB4, 0x23, 0x18)


def new(title: str, note: str = "") -> Document:
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = FONT
    st.font.size = Pt(11)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
    for name in ("Heading 1", "Heading 2", "Heading 3", "Title"):
        s = doc.styles[name]
        s.font.name = FONT
        s.font.color.rgb = RGBColor(0x1A, 0x21, 0x30)
        s.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT)
    doc.add_heading(title, level=0)
    if note:
        p = doc.add_paragraph()
        r = p.add_run(note)
        r.font.size = Pt(9)
        r.font.color.rgb = RGBColor(0x5C, 0x65, 0x77)
    return doc


def para(doc: Document, text: str, style: str | None = None, size: int | None = None, bold: bool = False):
    """[需作者補…] 標成紅字，方便作者一眼找到要補的地方。"""
    p = doc.add_paragraph(style=style)
    _runs(p, text or "", size, bold)
    return p


def _runs(p, text: str, size: int | None = None, bold: bool = False, color: RGBColor | None = None):
    import re
    for part in re.split(r"([\[［]需作者補[^\]］]*[\]］]|[\[［]需填[^\]］]*[\]］])", text):
        if not part:
            continue
        r = p.add_run(part)
        r.bold = bold
        if size:
            r.font.size = Pt(size)
        if color is not None:
            r.font.color.rgb = color
        if part[:2] in ("[需", "［需"):
            r.font.color.rgb = NEED_COLOR
            r.bold = True


def bullet(doc: Document, text: str):
    return para(doc, text, style="List Bullet")


def heading(doc: Document, text: str, level: int = 1):
    return doc.add_heading(text, level=level)


def table(doc: Document, header: list[str], rows: list[list], widths: list[float] | None = None, size: int = 9):
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Table Grid"
    for j, h in enumerate(header):
        c = t.rows[0].cells[j]
        c.text = ""
        _runs(c.paragraphs[0], str(h), size, bold=True)
    for row in rows:
        cells = t.add_row().cells
        for j, v in enumerate(row):
            cells[j].text = ""
            _runs(cells[j].paragraphs[0], "" if v is None else str(v), size)
    if widths:
        from docx.shared import Cm
        for row in t.rows:
            for j, w in enumerate(widths):
                row.cells[j].width = Cm(w)
    doc.add_paragraph()
    return t


def small(doc: Document, text: str):
    p = doc.add_paragraph()
    _runs(p, text or "", size=None, color=RGBColor(0x5C, 0x65, 0x77))  # 灰字，但 [需作者補…] 一樣標紅
    for r in p.runs:
        r.font.size = Pt(8.5)
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    return p


def save(doc: Document, path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path
