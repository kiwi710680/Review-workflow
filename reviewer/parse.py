"""讀取計畫書：PDF 或 DOCX -> 逐頁文字 + 圖片。

DOCX 沒有固定頁碼，用字數切成「估計頁」（每頁約 CHARS_PER_PAGE 字），報告中會標明是估計。
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

CHARS_PER_PAGE = 1400  # DOCX 估計頁數用；中文 12pt 單行間距 A4 大約 1,200–1,600 字
MIN_FIGURE_PIXELS = 150 * 150  # 小於這個面積的圖（icon、logo）不算圖


@dataclass
class Figure:
    page: int
    image: Image.Image
    width: int
    height: int


@dataclass
class Proposal:
    path: Path
    kind: str  # "pdf" | "docx"
    pages: list[str]              # 計畫內容（CM03）的頁面；頁數檢查只看這部分
    figures: list[Figure] = field(default_factory=list)
    page_count_estimated: bool = False
    attachments: list[tuple[str, str]] = field(default_factory=list)  # (標籤, 全文)，例如中英文摘要
    content_paths: list[Path] = field(default_factory=list)          # 計畫內容檔（硬性檢查用）

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def full_text(self) -> str:
        """計畫內容全文（不含附件）。"""
        return "\n".join(self.pages)

    @property
    def all_text(self) -> str:
        """計畫內容＋附件，用來核對引用。"""
        return "\n".join([self.full_text] + [t for _, t in self.attachments])

    @property
    def abstract_text(self) -> str:
        return "\n".join(t for label, t in self.attachments if "摘要" in label)

    def text_with_page_markers(self) -> str:
        label = "估計第" if self.page_count_estimated else "第"
        body = "\n\n".join(f"[{label} {i} 頁]\n{t}" for i, t in enumerate(self.pages, 1))
        for name, text in self.attachments:
            body += f"\n\n[附件：{name}（引用此處內容時 page 填 0）]\n{text}"
        return body


def is_abstract(p: "Proposal") -> bool:
    head = p.full_text[:600]
    return "摘要" in p.path.name or "CM02" in head or ("計畫中文摘要" in p.full_text and p.page_count <= 4)


def load_many(paths: list[str | Path]) -> Proposal:
    """讀取多個檔案：中英文摘要（表 CM02）當附件，其餘合併成計畫內容。"""
    unique, seen = [], set()
    for x in paths:  # 同一個檔案選了兩次只讀一次
        key = str(Path(x).resolve()).lower()
        if key not in seen:
            seen.add(key)
            unique.append(x)
    loaded = [load(x) for x in unique]
    if len(loaded) == 1:
        loaded[0].content_paths = [loaded[0].path]
        return loaded[0]
    abstracts = [p for p in loaded if is_abstract(p)]
    contents = [p for p in loaded if p not in abstracts] or abstracts[:1]
    abstracts = [p for p in abstracts if p not in contents]
    main = contents[0]
    for extra in contents[1:]:
        main.pages += extra.pages
        main.figures += extra.figures
        main.page_count_estimated = main.page_count_estimated or extra.page_count_estimated
    main.attachments = [(("中英文摘要" if "摘要" not in a.path.stem else a.path.stem), a.full_text) for a in abstracts]
    main.content_paths = [p.path for p in contents]
    return main


def load(path: str | Path) -> Proposal:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _load_pdf(path)
    if suffix == ".docx":
        return _load_docx(path)
    raise ValueError(f"只支援 .pdf 或 .docx：{path.name}")


def _load_pdf(path: Path) -> Proposal:
    import fitz  # PyMuPDF

    pages: list[str] = []
    figures: list[Figure] = []
    with fitz.open(path) as doc:
        for pno, page in enumerate(doc, 1):
            pages.append(page.get_text("text"))
            for info in page.get_images(full=True):
                xref = info[0]
                try:
                    pix = fitz.Pixmap(doc, xref)
                    if pix.n - pix.alpha >= 4:  # CMYK -> RGB
                        pix = fitz.Pixmap(fitz.csRGB, pix)
                    img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
                except Exception:
                    continue
                if img.width * img.height >= MIN_FIGURE_PIXELS:
                    figures.append(Figure(pno, img, img.width, img.height))
    return Proposal(path, "pdf", pages, figures, page_count_estimated=False)


def _load_docx(path: Path) -> Proposal:
    import docx

    d = docx.Document(str(path))
    paragraphs: list[str] = [p.text for p in d.paragraphs]
    for table in d.tables:
        for row in table.rows:
            paragraphs.append(" | ".join(c.text.strip() for c in row.cells))

    # 依字數切估計頁
    pages: list[str] = []
    buf: list[str] = []
    count = 0
    for para in paragraphs:
        buf.append(para)
        count += len(para) + 20  # 每段加一點行尾空白
        if count >= CHARS_PER_PAGE:
            pages.append("\n".join(buf))
            buf, count = [], 0
    if buf or not pages:
        pages.append("\n".join(buf))

    figures: list[Figure] = []
    for rel in d.part.rels.values():
        if "image" not in rel.reltype:
            continue
        try:
            img = Image.open(io.BytesIO(rel.target_part.blob)).convert("RGB")
        except Exception:
            continue
        if img.width * img.height >= MIN_FIGURE_PIXELS:
            figures.append(Figure(0, img, img.width, img.height))  # DOCX 無法得知頁碼
    return Proposal(path, "docx", pages, figures, page_count_estimated=True)
