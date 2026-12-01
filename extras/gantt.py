#!/usr/bin/env python3
"""
Gantt chart generator and three-way check (section 2.2 of the spec).

Input  a YAML plan (tasks, milestones, budget). See examples/plan_example.yaml.
Output
  out/gantt.xlsx            editable Gantt in Excel (one row per task, one column per month)
  out/gantt.png             grayscale-friendly figure for the proposal (300 dpi)
  out/work_items.md         draft text for 「預期完成之工作項目」 by year
  out/gantt_check.md        three-way check: tasks x budget x staff, yearly deliverables, reminders

Usage
  python gantt.py plan.yaml --out gantt_out
"""
import argparse
import os
import sys

import yaml
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

REMINDERS = {
    "IRB": ["IRB", "倫理", "人體研究"],
    "資料申請與審查": ["資料申請", "申請資料", "資料庫申請", "data access", "資料攜出"],
    "資料清理與變項定義": ["清理", "操作型定義", "codebook", "變項定義"],
    "論文撰寫與投稿": ["論文", "投稿", "manuscript"],
}
ZH_NUM = "一二三四五"


def ym(start, k):
    """start='2027-08', k=0-based month offset -> (year, month)."""
    y, m = map(int, start.split("-"))
    m0 = m - 1 + k
    return y + m0 // 12, m0 % 12 + 1


def year_span(start, yi):
    y1, m1 = ym(start, 12 * yi)
    y2, m2 = ym(start, 12 * yi + 11)
    return f"{y1}/{m1:02d}–{y2}/{m2:02d}"


def load(path):
    p = yaml.safe_load(open(path, encoding="utf-8"))
    for t in p["tasks"]:
        t.setdefault("budget", [])
        t.setdefault("staff", [])
        t.setdefault("deliverable", "")
        t["end"] = t["start"] + t["months"] - 1
    p.setdefault("milestones", [])
    p.setdefault("budget", [])
    return p


# ---------------------------------------------------------------- excel
def write_xlsx(p, path):
    wb = Workbook()
    ws = wb.active
    ws.title = "甘特圖"
    n_m = 12 * p["years"]
    fixed = ["編號", "工作項目", "對應 Aim", "負責人", "經費項目", "產出"]
    thin = Side(style="thin", color="999999")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    dark = PatternFill("solid", fgColor="404040")
    light = PatternFill("solid", fgColor="BFBFBF")
    head = PatternFill("solid", fgColor="E7E6E6")
    ws.cell(row=1, column=1, value=p["title"]).font = Font(bold=True, size=13)
    # year header row 2, month row 3
    for j, h in enumerate(fixed, 1):
        c = ws.cell(row=3, column=j, value=h)
        c.font, c.fill, c.border = Font(bold=True), head, box
        ws.merge_cells(start_row=2, start_column=j, end_row=3, end_column=j)
        ws.cell(row=2, column=j).border = box
    for yi in range(p["years"]):
        c0 = len(fixed) + 1 + 12 * yi
        ws.merge_cells(start_row=2, start_column=c0, end_row=2, end_column=c0 + 11)
        c = ws.cell(row=2, column=c0, value=f"第{ZH_NUM[yi]}年 {year_span(p['start'], yi)}")
        c.font, c.alignment, c.fill = Font(bold=True), Alignment(horizontal="center"), head
    for k in range(n_m):
        y, m = ym(p["start"], k)
        c = ws.cell(row=3, column=len(fixed) + 1 + k, value=m)
        c.alignment, c.font, c.border, c.fill = Alignment(horizontal="center"), Font(size=9), box, head
    r = 4
    for t in p["tasks"]:
        vals = [t["id"], t["name"], t.get("aim", ""), "、".join(t["staff"]), "、".join(t["budget"]), t["deliverable"]]
        for j, v in enumerate(vals, 1):
            c = ws.cell(row=r, column=j, value=v)
            c.border, c.alignment = box, Alignment(vertical="center", wrap_text=True)
        for k in range(n_m):
            c = ws.cell(row=r, column=len(fixed) + 1 + k)
            c.border = box
            if t["start"] - 1 <= k <= t["end"] - 1:
                c.fill = light if t.get("prep") else dark
        r += 1
    for ms in p["milestones"]:
        ws.cell(row=r, column=1, value="◆").border = box
        ws.cell(row=r, column=2, value=ms["name"]).border = box
        ws.cell(row=r, column=6, value=ms.get("deliverable", "")).border = box
        c = ws.cell(row=r, column=len(fixed) + ms["month"], value="◆")
        c.alignment, c.font = Alignment(horizontal="center"), Font(bold=True)
        for k in range(n_m):
            ws.cell(row=r, column=len(fixed) + 1 + k).border = box
        r += 1
    ws.cell(row=r + 1, column=2, value="深灰 = 主要工作　淺灰 = 準備或行政工作　◆ = 里程碑").font = Font(size=9, italic=True)
    widths = [6, 28, 10, 12, 14, 22]
    for j, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    for k in range(n_m):
        ws.column_dimensions[get_column_letter(len(fixed) + 1 + k)].width = 3.2
    ws.freeze_panes = ws.cell(row=4, column=len(fixed) + 1)
    # budget sheet
    if p["budget"]:
        wb2 = wb.create_sheet("經費對應")
        hdr = ["經費編號", "項目", "年度", "金額", "對應工作"]
        for j, h in enumerate(hdr, 1):
            c = wb2.cell(row=1, column=j, value=h)
            c.font, c.fill, c.border = Font(bold=True), head, box
        for i, b in enumerate(p["budget"], 2):
            used = [t["id"] for t in p["tasks"] if b["id"] in t["budget"]]
            for j, v in enumerate([b["id"], b["item"], b.get("year", ""), b.get("amount", ""), "、".join(used)], 1):
                wb2.cell(row=i, column=j, value=v).border = box
        for j, w in enumerate([10, 28, 8, 12, 20], 1):
            wb2.column_dimensions[get_column_letter(j)].width = w
    wb.save(path)


# ---------------------------------------------------------------- figure
def write_png(p, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    import re
    import warnings
    warnings.filterwarnings("ignore", message="Glyph")
    names = [x.name for x in font_manager.fontManager.ttflist]
    pick = next((f for f in ["Microsoft JhengHei", "Noto Sans CJK TC", "Noto Sans TC", "PingFang TC", "Heiti TC"]
                 if f in names), None)
    pick = pick or next((n for n in names if re.search(r"(CJK|JhengHei|Hei|Ming|Kai|Gothic)", n)), None)
    if pick:
        plt.rcParams["font.family"] = pick
    else:
        print("找不到中文字型，gantt.png 的中文會顯示為方塊。gantt.xlsx 不受影響。")
    n_m = 12 * p["years"]
    rows = p["tasks"] + [{"id": "◆", "name": m["name"], "ms": m["month"]} for m in p["milestones"]]
    h = 0.32 * len(rows) + 1.2
    fig, ax = plt.subplots(figsize=(10, h))
    for i, t in enumerate(rows):
        y = len(rows) - i - 1
        if "ms" in t:
            ax.scatter([t["ms"] - 0.5], [y], marker="D", s=40, color="black", zorder=3)
        else:
            ax.barh(y, t["months"], left=t["start"] - 1, height=0.55,
                    color="#BFBFBF" if t.get("prep") else "#404040",
                    edgecolor="black", linewidth=0.6)
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels([f"{t['id']}  {t['name']}" for t in rows][::-1], fontsize=8)
    ax.set_xlim(0, n_m)
    ax.set_xticks([k + 0.5 for k in range(n_m)])
    ax.set_xticklabels([str(ym(p["start"], k)[1]) for k in range(n_m)], fontsize=6)
    for yi in range(1, p["years"]):
        ax.axvline(12 * yi, color="black", linewidth=0.8)
    for yi in range(p["years"]):
        ax.text(12 * yi + 6, len(rows) - 0.3, f"第{ZH_NUM[yi]}年", ha="center", va="bottom", fontsize=9, fontweight="bold")
    ax.grid(axis="x", color="#DDDDDD", linewidth=0.4)
    ax.set_axisbelow(True)
    for s in ["top", "right"]:
        ax.spines[s].set_visible(False)
    ax.set_xlabel("月份", fontsize=8)
    fig.text(0.01, 0.01, "深灰 主要工作　淺灰 準備或行政工作　◆ 里程碑", fontsize=7)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path, dpi=300)
    plt.close(fig)


# ---------------------------------------------------------------- text + check
def write_text(p, path):
    L = [f"# 預期完成之工作項目（草稿）", "", f"計畫：{p['title']}", ""]
    for yi in range(p["years"]):
        lo, hi = 12 * yi + 1, 12 * yi + 12
        L.append(f"**第{ZH_NUM[yi]}年（{year_span(p['start'], yi)}）**")
        ts = [t for t in p["tasks"] if t["start"] <= hi and t["end"] >= lo]
        for t in ts:
            line = f"- {t['name']}"
            if t["deliverable"] and lo <= t["end"] <= hi:
                line += f"，預期產出「{t['deliverable']}」"
            L.append(line)
        ms = [m for m in p["milestones"] if lo <= m["month"] <= hi]
        for m in ms:
            L.append(f"- 里程碑：{m['name']}" + (f"（{m['deliverable']}）" if m.get("deliverable") else ""))
        L.append("")
    L.append("以上為依甘特圖自動產生的草稿，請作者依計畫內容改寫成段落。")
    open(path, "w", encoding="utf-8").write("\n".join(L) + "\n")


def check(p, path):
    n_m = 12 * p["years"]
    W = []
    bids = {b["id"] for b in p["budget"]}
    for t in p["tasks"]:
        if t["end"] > n_m:
            W.append(f"⚠️ {t['id']} {t['name']} 超出計畫期程（到第 {t['end']} 個月）")
        if not t["staff"]:
            W.append(f"⚠️ {t['id']} {t['name']} 沒有負責人力")
        if not t["budget"] and not t.get("no_budget_ok"):
            W.append(f"⚠️ {t['id']} {t['name']} 沒有對應經費項目")
        for b in t["budget"]:
            if bids and b not in bids:
                W.append(f"⚠️ {t['id']} 引用的經費 {b} 不在經費表中")
    for b in p["budget"]:
        if not any(b["id"] in t["budget"] for t in p["tasks"]):
            W.append(f"⚠️ 經費 {b['id']} {b['item']} 找不到對應的工作項目")
    for yi in range(p["years"]):
        lo, hi = 12 * yi + 1, 12 * yi + 12
        outs = [t for t in p["tasks"] if t["deliverable"] and lo <= t["end"] <= hi]
        outs += [m for m in p["milestones"] if m.get("deliverable") and lo <= m["month"] <= hi]
        real = [t for t in p["tasks"] if not t.get("prep") and t["start"] <= hi and t["end"] >= lo]
        if not outs:
            W.append(f"⚠️ 第{ZH_NUM[yi]}年沒有任何可驗收的產出")
        if not real:
            W.append(f"⚠️ 第{ZH_NUM[yi]}年只有準備或行政工作，沒有實質研究工作")
    names = " ".join(t["name"] for t in p["tasks"])
    R = [f"- ℹ️ 沒有找到「{k}」相關工作項目，請確認是否需要排入。時長請依團隊經驗填寫"
         for k, kws in REMINDERS.items() if not any(w.lower() in names.lower() for w in kws)]
    L = ["# 甘特圖 × 年期目標 × 經費 檢查", ""]
    L += (W or ["✅ 每個工作項目都有人力與經費，每年都有可驗收產出。"])
    L += ["", "## 常被忘記的時程"] + (R or ["- ✅ IRB、資料申請、資料清理、論文撰寫都已排入。"])
    L += ["", "## 需人工比對", "- 計畫書內文提到的時間（例如「第一年完成…」「預計於…發表」）是否與甘特圖一致，請交給審查者比對。"]
    open(path, "w", encoding="utf-8").write("\n".join(f"- {x}" if x.startswith(("⚠️", "✅")) else x for x in L) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("plan")
    ap.add_argument("--out", default="gantt_out")
    a = ap.parse_args()
    p = load(a.plan)
    os.makedirs(a.out, exist_ok=True)
    write_xlsx(p, os.path.join(a.out, "gantt.xlsx"))
    write_png(p, os.path.join(a.out, "gantt.png"))
    write_text(p, os.path.join(a.out, "work_items.md"))
    check(p, os.path.join(a.out, "gantt_check.md"))
    print(a.out)


if __name__ == "__main__":
    sys.exit(main())
