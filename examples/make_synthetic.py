"""產生兩份合成的測試計畫書（內容虛構，不是真實計畫），用來測試流程。

- synthetic_flawed.docx / .pdf：刻意放了問題（第一年只寫申請資料庫、沒有困難與解決、文獻舊、
  架構圖用紅綠藍三色但亮度相近、篇幅偏少）。
- synthetic_improved.docx：同一題目但修正上述問題。
另產生 manifest.csv 與兩份虛構的「審查意見」，用來測試 validate 指令。

執行：python examples/make_synthetic.py
"""
from __future__ import annotations

import csv
from pathlib import Path

import docx
from docx.shared import Inches
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
OUT = HERE / "synthetic"

TITLE = "SGLT2 抑制劑與高齡糖尿病患者跌倒及骨折風險：全國性資料庫之目標試驗模擬研究"

BACKGROUND = (
    "糖尿病是高齡族群常見的慢性病，而跌倒與骨折是高齡患者失能與死亡的重要原因。"
    "SGLT2 抑制劑因心腎保護效果，近年使用量快速增加，但其利尿作用可能造成體液不足與姿勢性低血壓，"
    "理論上可能增加跌倒風險。過去研究多以 60 歲以下族群為主，對 75 歲以上、合併多重用藥的高齡患者證據不足。"
)

FLAWED_YEARS = {
    1: "第一年：申請資料庫、申請 IRB、文獻回顧。",
    2: ("第二年：建立研究世代，定義暴露為新使用 SGLT2 抑制劑，對照組為新使用 DPP-4 抑制劑，"
        "以傾向分數配對控制干擾因子，主要結局為因跌倒或骨折住院，以 Cox 模型估計風險比。"
        "並進行年齡、性別、腎功能、利尿劑併用之次族群分析。另以負向對照結局檢查殘餘干擾。"
        "分析將採用 intention-to-treat 與 as-treated 兩種方式。"),
    3: ("第三年：撰寫論文並投稿國際期刊，參加國際研討會發表成果，"
        "並將結果提供臨床指引參考。"),
}

IMPROVED_YEARS = {
    1: ("第一年：完成資料串連與研究世代建立（已取得 IRB 核准與資料庫申請，見附件），"
        "以目標試驗模擬架構定義資格條件、治療策略、時間零點與追蹤期，"
        "完成主要分析：新使用 SGLT2 抑制劑相對於 DPP-4 抑制劑之跌倒或骨折住院風險，"
        "並以 overlap weighting 與負向對照結局評估殘餘干擾。第一年即可產出一篇主要結果論文。"),
    2: ("第二年：承接第一年的主要結果，探討作用機轉與高風險族群：以中介分析估計姿勢性低血壓與體液不足"
        "所占的比例，並以因果森林找出效果異質性最大的次族群（如併用利尿劑、eGFR 低於 45）。"
        "若第一年未觀察到風險增加，第二年改以劑量反應與用藥起始後 30 天內之短期風險為重點，仍可回答核心問題。"),
    3: ("第三年：將前兩年的證據轉譯為臨床決策工具，建立高齡患者處方前之跌倒風險分層表，"
        "與老年醫學科合作於兩家醫院進行可行性評估，並提供衛生主管機關用藥安全建議。"),
}

RISK = (
    "可能遭遇之困難與解決途徑：（1）跌倒事件在申報資料中可能低估，將以外傷診斷加上急診就醫的組合定義，"
    "並以病歷審閱子樣本估計敏感度與陽性預測值；（2）殘餘干擾：使用負向對照結局與 E-value 評估；"
    "（3）若資料庫釋出時程延誤，第一年將先以本院電子病歷資料完成前導分析，已有初步數據顯示可行。"
)

PRELIM = (
    "初步研究數據：本團隊以本院 2018–2023 年電子病歷進行前導分析，共納入 75 歲以上新使用者 3,412 人，"
    "初步結果顯示用藥起始後 30 天內跌倒就醫風險有上升趨勢，支持本計畫的研究假說。"
)

IMPACT = (
    "預期影響：研究結果可直接回答高齡患者是否適合使用 SGLT2 抑制劑的臨床疑問，"
    "協助醫師在心腎效益與跌倒風險之間做決策，並提供衛生主管機關修訂高齡用藥安全指引的證據，"
    "減輕高齡患者與照顧者的用藥決策負擔。"
)

OLD_REFS = [
    "1. Smith J, et al. Diabetes and falls in older adults. Diabetes Care. 2009;32:1-8.",
    "2. Lee K, et al. Hypoglycemia and fracture. JAMA. 2011;305:1-9.",
    "3. Chen Y, et al. Diuretics and falls. Age Ageing. 2008;37:1-6.",
    "4. Wang L, et al. Propensity score methods. Stat Med. 2012;31:1-10.",
    "5. Brown A, et al. Cox models in pharmacoepidemiology. Am J Epidemiol. 2010;171:1-8.",
]
NEW_REFS = OLD_REFS[:2] + [
    "3. Hernan MA, Robins JM. Using big data to emulate a target trial. Am J Epidemiol. 2016;183:758-64.",
    "4. Zhang X, et al. SGLT2 inhibitors and fractures in older adults. BMJ. 2023;380:e01.",
    "5. Lin H, et al. Overlap weighting in pharmacoepidemiology. Pharmacoepidemiol Drug Saf. 2022;31:1-9.",
    "6. Park S, et al. Volume depletion with SGLT2 inhibitors. Lancet Healthy Longev. 2024;5:1-10.",
    "7. Kuo C, et al. Falls ascertainment in claims data. Clin Epidemiol. 2021;13:1-8.",
]


def _font(size: int):
    for name in ["msjh.ttc", "msjhbd.ttc", "mingliu.ttc", "kaiu.ttf"]:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def make_figure(path: Path, safe: bool) -> None:
    """架構圖。safe=False 用亮度幾乎相同的紅綠藍（黑白列印分不出）；safe=True 用深淺不同的灰藍。"""
    img = Image.new("RGB", (1200, 600), "white")
    d = ImageDraw.Draw(img)
    f = _font(34)
    colors = ([(200, 60, 60), (40, 140, 40), (60, 90, 230)] if not safe
              else [(30, 50, 90), (110, 140, 190), (205, 215, 235)])
    labels = ["第一年 主要分析", "第二年 機轉與異質性", "第三年 臨床轉譯"]
    for i, (c, t) in enumerate(zip(colors, labels)):
        x = 60 + i * 380
        d.rectangle([x, 200, x + 320, 400], fill=c, outline="black", width=3)
        d.text((x + 20, 280), t, fill="white" if sum(c) < 400 else "black", font=f)
        if i < 2:
            d.line([x + 320, 300, x + 380, 300], fill="black", width=6)
    d.text((60, 80), "研究架構：高齡糖尿病患者使用 SGLT2 抑制劑之跌倒風險", fill="black", font=f)
    img.save(path)


def build_docx(path: Path, years: dict, refs: list[str], figure: Path, improved: bool) -> None:
    doc = docx.Document()
    doc.add_heading(TITLE, level=1)
    doc.add_heading("一、研究背景與重要性", level=2)
    doc.add_paragraph(BACKGROUND)
    if improved:
        doc.add_paragraph(
            "研究缺口：現有隨機試驗排除了大多數 75 歲以上與多重用藥患者，觀察性研究又多未處理不死亡偏差與"
            "時間零點不一致的問題；因此臨床醫師在高齡患者身上缺乏可用的安全性證據。本計畫是國內第一個以"
            "目標試驗模擬架構、專門針對 75 歲以上族群回答此問題的研究。")
        doc.add_paragraph(PRELIM)
    doc.add_heading("二、研究目的", level=2)
    doc.add_paragraph("本計畫目的在評估 SGLT2 抑制劑是否增加高齡糖尿病患者跌倒及骨折風險。")
    doc.add_heading("三、研究架構", level=2)
    doc.add_picture(str(figure), width=Inches(6))
    doc.add_heading("四、研究方法與年度工作", level=2)
    for y in sorted(years):
        doc.add_paragraph(years[y])
    if improved:
        doc.add_paragraph(RISK)
    doc.add_heading("五、預期成果", level=2)
    doc.add_paragraph(IMPACT if improved else "預期完成論文發表。")
    doc.add_heading("參考文獻", level=2)
    for r in refs:
        doc.add_paragraph(r)
    doc.save(path)


def build_pdf(path: Path, years: dict, refs: list[str], figure: Path) -> None:
    import fitz

    doc = fitz.open()
    blocks = [TITLE, "一、研究背景與重要性", BACKGROUND, "二、研究目的",
              "本計畫目的在評估 SGLT2 抑制劑是否增加高齡糖尿病患者跌倒及骨折風險。",
              "三、研究架構", "[FIGURE]", "四、研究方法與年度工作",
              *[years[y] for y in sorted(years)], "五、預期成果", "預期完成論文發表。", "參考文獻", *refs]
    page = doc.new_page()
    y = 50
    for b in blocks:
        if b == "[FIGURE]":
            if y > 500:
                page, y = doc.new_page(), 50
            page.insert_image(fitz.Rect(50, y, 545, y + 250), filename=str(figure))
            y += 260
            continue
        rect = fitz.Rect(50, y, 545, 800)
        rc = page.insert_textbox(rect, b, fontname="china-t", fontsize=11)
        if rc < 0:  # 放不下就換頁
            page, y = doc.new_page(), 50
            rc = page.insert_textbox(fitz.Rect(50, y, 545, 800), b, fontname="china-t", fontsize=11)
        used = (800 - y) - rc
        y += used + 12
    doc.save(path)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    fig_bad, fig_good = OUT / "fig_colorful.png", OUT / "fig_grayscale_safe.png"
    make_figure(fig_bad, safe=False)
    make_figure(fig_good, safe=True)
    build_docx(OUT / "synthetic_flawed.docx", FLAWED_YEARS, OLD_REFS, fig_bad, improved=False)
    build_docx(OUT / "synthetic_improved.docx", IMPROVED_YEARS, NEW_REFS, fig_good, improved=True)
    build_pdf(OUT / "synthetic_flawed.pdf", FLAWED_YEARS, OLD_REFS, fig_bad)

    (OUT / "reviews_flawed.txt").write_text(
        "（虛構的審查意見，僅供測試）第一年規劃僅為申請資料庫與 IRB，工作內容過於單薄。"
        "未說明可能遭遇的困難與因應方式。文獻多為十年前資料，未納入近年 SGLT2 抑制劑安全性研究。"
        "預期成果僅寫論文發表，對臨床與政策的影響不明確。", encoding="utf-8")
    (OUT / "reviews_improved.txt").write_text(
        "（虛構的審查意見，僅供測試）研究問題重要且具臨床意義，方法嚴謹。"
        "建議說明跌倒事件定義之驗證樣本數。第三年臨床可行性評估的合作醫院與收案方式可再具體。",
        encoding="utf-8")
    with (OUT / "manifest.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "path", "funded", "reviews", "profile", "discipline", "split"])
        w.writerow(["SYN-A", "synthetic_flawed.docx", "0", "reviews_flawed.txt", "bio_general", "藥學", "tune"])
        w.writerow(["SYN-B", "synthetic_improved.docx", "1", "reviews_improved.txt", "bio_general", "藥學", "tune"])
    print(f"已產生於 {OUT}")


if __name__ == "__main__":
    main()
