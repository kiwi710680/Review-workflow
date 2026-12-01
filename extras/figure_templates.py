#!/usr/bin/env python3
"""
Draw one proposal's content as 4 framework-figure templates in native PowerPoint
shapes (section 2.3 of the spec). Every box and arrow stays editable.

  A matrix      rows = sub-questions, columns = research logic
  B swimlane    rows = research tracks, columns = years
  C convergence several tracks converge into one evidence box
  D pathway     mechanism chain with measurement and intervention point

Usage
  python figure_templates.py figure.yaml --out figures.pptx [--font "Microsoft JhengHei"]

Style rules (never list): no gradients, no rounded card walls, no icons, no 3D.
Two tracks are told apart by line style (solid vs dashed) and grey level, so the
figure still reads in black-and-white print.
"""
import argparse
import sys

import yaml
from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

INK = RGBColor(0x22, 0x22, 0x22)
HEAD = RGBColor(0x3A, 0x3F, 0x44)      # dark header, white text
TRACK_FILL = {"solid": RGBColor(0xD9, 0xDD, 0xE1), "dashed": RGBColor(0xF5, 0xF2, 0xEA)}
ACCENT = RGBColor(0x9C, 0x6B, 0x30)    # single warm accent for the integration box
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
FONT = "Microsoft JhengHei"


def box(sl, x, y, w, h, text, fill=None, line=INK, dash=False, size=11, bold=False,
        color=INK, align=PP_ALIGN.CENTER, lw=1.0, anchor=MSO_ANCHOR.MIDDLE):
    s = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
    st = s._element.find(qn("p:style"))
    if st is not None:
        s._element.remove(st)
    if fill is None:
        s.fill.background()
    else:
        s.fill.solid()
        s.fill.fore_color.rgb = fill
    if line is None:
        s.line.fill.background()
    else:
        s.line.color.rgb = line
        s.line.width = Pt(lw)
        if dash:
            s.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    tf = s.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    for m in ("margin_left", "margin_right"):
        setattr(tf, m, Inches(0.06))
    for m in ("margin_top", "margin_bottom"):
        setattr(tf, m, Inches(0.03))
    lines = text if isinstance(text, list) else [text]
    for i, t in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        r = p.add_run()
        r.text = str(t)
        r.font.size = Pt(size)
        r.font.bold = bold if i == 0 or not isinstance(text, list) else False
        r.font.color.rgb = color
        r.font.name = FONT
        rPr = r._r.get_or_add_rPr()
        ea = rPr.find(qn("a:ea"))
        if ea is None:
            ea = etree.SubElement(rPr, qn("a:ea"))
        ea.set("typeface", FONT)
    return s


def label(sl, x, y, w, h, text, size=10, bold=False, align=PP_ALIGN.LEFT, color=INK):
    return box(sl, x, y, w, h, text, fill=None, line=None, size=size, bold=bold, align=align, color=color)


def arrow(sl, x1, y1, x2, y2, dash=False, lw=1.25):
    c = sl.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    st = c._element.find(qn("p:style"))
    if st is not None:
        c._element.remove(st)
    c.line.color.rgb = INK
    c.line.width = Pt(lw)
    if dash:
        c.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    ln = c.line._get_or_add_ln()
    tail = etree.SubElement(ln, qn("a:tailEnd"))
    tail.set("type", "triangle")
    tail.set("w", "med")
    tail.set("len", "med")
    return c


def title(sl, d, name):
    label(sl, 0.4, 0.2, 10.5, 0.45, d["title"], size=18, bold=True)
    label(sl, 0.4, 0.62, 10.5, 0.35, "主問題　" + d["main_question"], size=11)
    label(sl, 10.6, 0.25, 2.4, 0.35, name, size=9, align=PP_ALIGN.RIGHT, color=RGBColor(0x77, 0x77, 0x77))


def footnote(sl, d, extra=""):
    t = d.get("footnote", "")
    tr = d.get("tracks", {})
    leg = "　".join(f"{'實線框' if v['style']=='solid' else '虛線框'} = {v['name']}" for v in tr.values())
    label(sl, 0.4, 7.05, 12.5, 0.3, "　".join(x for x in [leg, extra, t] if x), size=9,
          color=RGBColor(0x55, 0x55, 0x55))


def tstyle(d, key):
    st = d["tracks"][key]["style"]
    return TRACK_FILL[st], st == "dashed"


# ---------------------------------------------------------------- A matrix
def draw_matrix(prs, d):
    sl = prs.slides.add_slide(prs.slide_layouts[6])
    title(sl, d, "A 矩陣表格型")
    m = d["matrix"]
    x0, y0, lw_, gap = 0.4, 1.15, 1.75, 0.06
    cw = (12.55 - lw_ - gap * len(m["columns"])) / len(m["columns"])
    box(sl, x0, y0, lw_, 0.42, "子問題", fill=HEAD, line=None, color=WHITE, bold=True, size=11)
    for j, c in enumerate(m["columns"]):
        box(sl, x0 + lw_ + gap + j * (cw + gap), y0, cw, 0.42, c, fill=HEAD, line=None, color=WHITE, bold=True, size=11)
    rh, y = 0.95, y0 + 0.52
    for r in m["rows"]:
        fill, dash = tstyle(d, r["track"])
        box(sl, x0, y, lw_, rh, r["label"], fill=fill, dash=dash, bold=True, size=11)
        for j, c in enumerate(r["cells"]):
            box(sl, x0 + lw_ + gap + j * (cw + gap), y, cw, rh, c, fill=WHITE, dash=dash, size=10)
        y += rh + 0.1
    iy = y + 0.25
    xm = x0 + lw_ + gap + 3 * (cw + gap) + cw / 2      # under "可回答的問題"
    arrow(sl, xm, y - 0.08, xm, iy)
    box(sl, xm - 2.3, iy, 4.6, 0.55, m["integration"], fill=None, line=ACCENT, lw=2.0, bold=True, size=12)
    box(sl, x0, iy + 0.05, 3.8, 0.45, "回饋　" + m["feedback"], fill=None, dash=True, size=9)
    footnote(sl, d)


# ---------------------------------------------------------------- B swimlane
def draw_swimlane(prs, d):
    sl = prs.slides.add_slide(prs.slide_layouts[6])
    title(sl, d, "B 年期泳道型")
    s = d["swimlane"]
    n = len(s["years"])
    x0, y0, lw_ = 0.4, 1.2, 1.8
    gapx = 0.55
    cw = (12.55 - lw_ - gapx * n) / n
    for j, yname in enumerate(s["years"]):
        box(sl, x0 + lw_ + gapx + j * (cw + gapx), y0, cw, 0.42, yname, fill=HEAD, line=None, color=WHITE, bold=True, size=12)
    rh, y = 1.5, y0 + 0.62
    for lane in s["lanes"]:
        fill, dash = tstyle(d, lane["track"])
        box(sl, x0, y, lw_, rh, d["tracks"][lane["track"]]["name"], fill=fill, dash=dash, bold=True, size=12)
        for j, c in enumerate(lane["cells"]):
            cx = x0 + lw_ + gapx + j * (cw + gapx)
            box(sl, cx, y, cw, rh, c, fill=WHITE, dash=dash, size=11)
            if j < n - 1:
                ax = cx + cw
                arrow(sl, ax + 0.03, y + rh / 2, ax + gapx - 0.03, y + rh / 2)
                label(sl, ax - 0.05, y + rh / 2 - 0.36, gapx + 0.1, 0.28, lane["links"][j], size=9, align=PP_ALIGN.CENTER)
        y += rh + 0.3
    box(sl, x0, y, lw_, 0.75, "每年產出", fill=None, line=ACCENT, lw=2.0, bold=True, size=12)
    for j, o in enumerate(s["outputs"]):
        cx = x0 + lw_ + gapx + j * (cw + gapx)
        box(sl, cx, y, cw, 0.75, o, fill=None, line=ACCENT, lw=2.0, size=11)
    footnote(sl, d, "承接 = 下一年使用上一年結果　補強 = 下一年修正上一年問題")


# ---------------------------------------------------------------- C convergence
def draw_convergence(prs, d):
    sl = prs.slides.add_slide(prs.slide_layouts[6])
    title(sl, d, "C 匯流決策型")
    c = d["convergence"]
    n = len(c["inputs"])
    x0, w, h, gap, y0 = 0.6, 3.6, 1.45, 0.3, 1.3
    total = n * h + (n - 1) * gap
    mids = []
    for i, inp in enumerate(c["inputs"]):
        fill, dash = tstyle(d, inp["track"])
        y = y0 + i * (h + gap)
        box(sl, x0, y, w, 0.38, inp["title"], fill=HEAD, line=None, color=WHITE, bold=True, size=11)
        box(sl, x0, y + 0.38, w, h - 0.38, inp["lines"], fill=fill, dash=dash, size=10, bold=False)
        mids.append(y + h / 2)
    qx, qw, qh = 5.25, 3.3, 1.5
    qy = y0 + total / 2 - qh / 2
    box(sl, qx, qy, qw, qh, ["主問題", d["main_question"]], fill=WHITE, lw=1.5, size=11, bold=True)
    for m in mids:
        arrow(sl, x0 + w + 0.05, m, qx - 0.05, qy + qh / 2 + (m - (y0 + total / 2)) * 0.25)
    ox, ow = 9.45, 3.4
    box(sl, ox, qy, ow, qh, [c["output_title"]] + c["output_lines"], fill=None, line=ACCENT, lw=2.0, size=11, bold=True)
    arrow(sl, qx + qw + 0.05, qy + qh / 2, ox - 0.05, qy + qh / 2)
    fy = y0 + total + 0.35
    arrow(sl, ox + ow / 2, qy + qh + 0.05, ox + ow / 2, fy + 0.2, dash=True)
    box(sl, x0, fy, ox + ow / 2 - x0 - 0.05, 0.4, "回饋　" + c["feedback"], fill=None, dash=True, size=9)
    footnote(sl, d)


# ---------------------------------------------------------------- D pathway
def draw_pathway(prs, d):
    sl = prs.slides.add_slide(prs.slide_layouts[6])
    title(sl, d, "D 機制路徑型")
    pw = d["pathway"]
    st = pw["steps"]
    n = len(st)
    x0, gap = 0.4, 0.45
    w = (12.55 - gap * (n - 1)) / n
    y_lvl, y_box, y_mea = 2.75, 3.15, 4.85
    label(sl, x0, y_lvl - 0.45, 3, 0.3, "層次", size=9, color=RGBColor(0x66, 0x66, 0x66))
    for i, s in enumerate(st):
        x = x0 + i * (w + gap)
        box(sl, x, y_lvl, w, 0.32, s["level"], fill=HEAD, line=None, color=WHITE, bold=True, size=10)
        box(sl, x, y_box, w, 1.1, s["text"], fill=TRACK_FILL["solid"], size=11, bold=True)
        if i < n - 1:
            arrow(sl, x + w + 0.03, y_box + 0.55, x + w + gap - 0.03, y_box + 0.55)
        arrow(sl, x + w / 2, y_mea - 0.02, x + w / 2, y_box + 1.13, dash=True, lw=1.0)
        box(sl, x, y_mea, w, 0.7, ["如何量測", s["measure"]], fill=WHITE, dash=True, size=10)
    iv = pw["intervention"]
    k = iv["at"]
    xa = x0 + (k - 1) * (w + gap) + w + gap / 2
    box(sl, xa - 1.5, 1.45, 3.0, 0.5, iv["text"], fill=None, line=ACCENT, lw=2.0, bold=True, size=11)
    arrow(sl, xa, 1.97, xa, y_box + 0.5, lw=1.75)
    label(sl, xa + 0.08, 2.1, 1.4, 0.3, "介入點", size=9, color=ACCENT)
    footnote(sl, d, "實線箭頭 = 假說路徑　虛線 = 量測方式")


def main():
    global FONT
    ap = argparse.ArgumentParser()
    ap.add_argument("content")
    ap.add_argument("--out", default="figures.pptx")
    ap.add_argument("--font", default=FONT)
    a = ap.parse_args()
    FONT = a.font
    d = yaml.safe_load(open(a.content, encoding="utf-8"))
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    for fn, key in [(draw_matrix, "matrix"), (draw_swimlane, "swimlane"),
                    (draw_convergence, "convergence"), (draw_pathway, "pathway")]:
        if key in d:
            fn(prs, d)
    prs.save(a.out)
    print(a.out)


if __name__ == "__main__":
    sys.exit(main())
