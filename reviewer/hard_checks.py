"""1.1 自動硬性檢查（不經模型）。

來源：同事 nstc-proposal-review/scripts/hard_checks.py（整合規格 v1 §1.1），改成可直接呼叫的函式，並：
- 近五年文獻的起算年改為設定值（規格表以 2021 年以後計，預設 = 今年 − 5）；
- 加入 Grade agent 的「年期篇幅」與「第一年只有前置作業」檢查；
- DOCX 只能做文字類檢查（頁數、圖、字級、黑白需要 PDF）。

run() 回傳 dict（與同事 hard_checks.json 相容的欄位，另加 years 與 items），
items 是給委員與報告用的扁平清單：[{id, status, title, detail, point}]，point 對應十大重點編號。
"""
from __future__ import annotations

import datetime as dt
import os
import re
from pathlib import Path

import numpy as np
from PIL import Image

try:
    import pymupdf as fitz
except ImportError:  # 舊版
    import fitz

TONE_ZH = {
    "絕對化": ["首創", "首個", "首次", "唯一", "第一個", "前所未有", "史無前例", "全球首見", "國內首見"],
    "證明類": ["證明", "證實", "確立", "毋庸置疑", "無庸置疑"],
    "保證類": ["必定", "必然", "一定能", "徹底解決", "完全解決", "大幅改善", "顯著提升"],
    "誇大形容": ["革命性", "突破性", "劃時代", "顛覆", "最頂尖", "最先進", "世界級"],
    "因果用語": ["導致", "造成", "引起", "因果效應"],
}
TONE_EN = {
    "absolute": ["first-ever", "first ever", "unprecedented", "the first study", "never been"],
    "proof": ["prove", "proves", "proven", "definitively", "conclusively", "establish that"],
    "hype": ["groundbreaking", "revolutionary", "paradigm", "game-changing", "breakthrough"],
    "causal": ["causes", "caused by", "leads to", "results in", "causal effect"],
}
SUGGEST = {
    "絕對化": "據我們所知，目前尚未有研究…", "證明類": "評估…、檢驗…是否相關",
    "保證類": "可能有助於…、預期可提供…的證據", "誇大形容": "刪除形容詞，直接寫具體貢獻",
    "因果用語": "觀察性設計改為「與…相關」", "absolute": "to our knowledge, no study has…",
    "proof": "evaluate, examine whether", "hype": "state the specific contribution",
    "causal": "is associated with (observational designs)",
}
TRACK_CHANGE = ["已設定格式", "已刪除:", "已刪除：", "已插入", "格式化:", "註解 [", "註解[",
                "Formatted:", "Deleted:", "Inserted:", "Comment [", "Commented [", "Field Code Changed"]
FIG_CAPTION = re.compile(r"(圖\s*[一二三四五六七八九十\d]+|Figure\s*\d+|Fig\.\s*\d+)", re.I)
FRAMEWORK_WORDS = re.compile(r"(架構|框架|流程|研究設計|framework|overview|schema|study design|flow)", re.I)
REF_HEAD = re.compile(r"^\s*(?:[（(]?[一二三四五六七八九十0-9]+[）)、.]\s*)?"
                      r"(參考文獻|參考資料|References?(?:\s+list)?|REFERENCES|Bibliography)"
                      r"(\s*[（(]?References?[)）]?)?\s*[:：]?\s*$", re.M | re.I)
SUBSECTION = re.compile(r"^[ \t　]*[（(][一二三四五六七八九十]+[）)]", re.M)
YEAR = re.compile(r"(?<!\d)(19[5-9]\d|20[0-4]\d)(?!\d)")
SELF = re.compile(r"(本研究|本計畫|本團隊|我們|this study|this project|our|we )", re.I)
SELF_ONLY = {"因果用語", "證明類", "causal", "proof"}

YEAR_HEAD = re.compile(r"^[ \t　]*[（(【\[]?[ \t]*(?:Milestone for\s*)?(第\s*[一二三四五1-5]\s*年|Year\s*[1-5]|"
                       r"first year|second year|third year|[1-5](?:st|nd|rd|th)\s*year)", re.I | re.M)
YEAR_ANY = re.compile(r"(第\s*[一二三四五1-5]\s*年|Year\s*[1-5]|first year|second year|third year)", re.I)
YEAR_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "first": 1, "second": 2, "third": 3,
            "1": 1, "2": 2, "3": 3, "4": 4, "5": 5}
WEAK_YEAR1 = re.compile(r"(申請資料庫|資料庫申請|申請.{0,6}資料|IRB\s*申請|申請\s*IRB|文獻回顧|文獻蒐集)")


def lum(rgb):
    r, g, b = [c / 255.0 for c in rgb]
    return 0.299 * r + 0.587 * g + 0.114 * b


# ---------------------------------------------------------------- 入口
def run(paths: list[Path], full_text: str, page_texts: list[str], page_limit: int = 25,
        start_year: int | None = None, recent_from: int | None = None,
        out_dir: Path | None = None) -> dict:
    """paths：計畫內容檔（不含摘要）；只有 PDF 才做頁面與圖的檢查。"""
    recent_from = recent_from or (dt.date.today().year - 5)
    pdfs = [p for p in paths if Path(p).suffix.lower() == ".pdf"]
    r: dict = {"generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
               "pdf_mode": bool(pdfs), "recent_from": recent_from}
    if pdfs:
        doc = fitz.open()
        for p in pdfs:
            with fitz.open(p) as d:
                doc.insert_pdf(d)
        figs = check_figures(doc)
        r["pages"] = check_pages(doc, page_limit)
        r["figures"] = figs
        gray_dir = Path(out_dir) / "gray_pages" if out_dir else None
        r["grayscale"] = check_grayscale(doc, figs["figure_pages"], gray_dir)
        r["fonts"] = check_fonts(doc)
        doc.close()
    else:
        r["pages"] = {"pdf_pages": None, "cm03_pages": None, "page_limit": page_limit,
                      "estimated_pages": len(page_texts), "status": "info", "sparse_pages": []}
    r["references"] = check_references(full_text, recent_from)
    r["track_changes"] = check_track_changes(page_texts)
    for p in paths:  # DOCX：直接讀 XML 的修訂標記與註解（純文字看不到）
        if Path(p).suffix.lower() == ".docx":
            extra = check_docx_revisions(Path(p))
            if extra:
                r["track_changes"]["hits"] += extra
                r["track_changes"]["status"] = "warn"
    r["dates"] = check_dates(page_texts, start_year)
    r["tone"] = check_tone(page_texts)
    r["years"] = check_years(full_text)
    r["items"] = summarize(r)
    return r


# ---------------------------------------------------------------- 檢查（同事版，改成吃 doc／頁面文字）
def check_pages(doc, page_limit):
    n = len(doc)
    cm03_total = None
    for p in doc:
        m = re.search(r"CM03\s*共\s*(\d+)\s*頁", p.get_text())
        if m:
            cm03_total = int(m.group(1))
            break
    sparse = [i + 1 for i, p in enumerate(doc) if len(p.get_text().strip()) < 300 and not p.get_images()]
    used = cm03_total or n
    status = "fail" if used > page_limit else ("ok" if used >= 0.9 * page_limit else "warn")
    return {"pdf_pages": n, "cm03_pages": cm03_total, "page_limit": page_limit,
            "status": status, "sparse_pages": sparse}


def check_figures(doc, min_px=150):
    figs, captions = [], []
    for i, p in enumerate(doc):
        big = sum(1 for img in p.get_images(full=True) if img[2] >= min_px and img[3] >= min_px)
        drawings = len(p.get_drawings())
        if big or drawings > 40:
            figs.append({"page": i + 1, "images": big, "vector_shapes": drawings})
        for line in p.get_text().splitlines():
            if FIG_CAPTION.match(line.strip()):
                captions.append({"page": i + 1, "caption": line.strip()[:80],
                                 "framework_like": bool(FRAMEWORK_WORDS.search(line))})
    return {"figure_pages": figs, "captions": captions,
            "has_framework_caption": any(c["framework_like"] for c in captions)}


def check_grayscale(doc, fig_pages, out_dir: Path | None, dpi=60):
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    results = []
    for fp in fig_pages:
        page = doc[fp["page"] - 1]
        pix = page.get_pixmap(dpi=dpi)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        if out_dir:
            img.convert("L").save(os.path.join(out_dir, f"page_{fp['page']:02d}_gray.png"))
        arr = np.asarray(img).reshape(-1, 3).astype(int)
        mx, mn = arr.max(1), arr.min(1)
        colourful = arr[(mx - mn > 40) & (mx < 250)]
        if len(colourful) < 500:
            continue
        q = (colourful // 32) * 32 + 16
        vals, counts = np.unique(q, axis=0, return_counts=True)
        keep = vals[counts > max(200, 0.02 * len(colourful))]
        clash = []
        for a in range(len(keep)):
            for b in range(a + 1, len(keep)):
                ca, cb = keep[a], keep[b]
                if np.abs(ca - cb).sum() < 120:
                    continue
                if abs(lum(ca) - lum(cb)) < 0.08:
                    clash.append(["#%02x%02x%02x" % tuple(ca), "#%02x%02x%02x" % tuple(cb)])
        results.append({"page": fp["page"], "n_colours": int(len(keep)),
                        "similar_grey_pairs": clash[:5], "status": "warn" if clash else "ok"})
    return results


def check_fonts(doc, small_pt=None):
    spans = []
    for i, p in enumerate(doc):
        for b in p.get_text("dict")["blocks"]:
            for ln in b.get("lines", []):
                for s in ln.get("spans", []):
                    if len(s["text"].strip()) >= 2:
                        spans.append((i + 1, s))
    sizes = [round(s["size"], 1) for _, s in spans]
    body = max(set(sizes), key=sizes.count) if sizes else None
    if small_pt is None:
        small_pt = round(max(6.0, (body or 11) * 0.75), 1)
    by_page: dict[int, int] = {}
    for pg, s in spans:
        t = s["text"].strip()
        if s["size"] < small_pt and not re.fullmatch(r"[\d,\-–\[\]\s()（）]+", t) and not (s["flags"] & 1):
            by_page[pg] = by_page.get(pg, 0) + 1
    hot = sorted([{"page": k, "n_small_spans": v} for k, v in by_page.items() if v >= 10],
                 key=lambda x: -x["n_small_spans"])
    return {"body_font_pt": body, "small_threshold_pt": small_pt, "pages_with_many_small_spans": hot[:10],
            "note": "門檻為內文字級的 75%（PDF 若有縮放，絕對字級會偏小）。只能偵測文字型字級，圖片內的字需人工確認"}


def ref_span(text: str):
    heads = list(REF_HEAD.finditer(text))
    if not heads:
        return None
    nxt = SUBSECTION.search(text, heads[-1].end())
    return heads[-1].start(), (nxt.start() if nxt else len(text))


def check_references(full_text, recent_from):
    span = ref_span(full_text)
    if not span:
        return {"found": False}
    sec = full_text[span[0]:span[1]]
    refs, cur = [], None
    for line in sec.splitlines()[1:]:
        m = re.match(r"^\s*\[?(\d{1,3})[\].]?\s+(.*)", line)
        if m and (cur is None or int(m.group(1)) == cur[0] + 1):
            cur = [int(m.group(1)), m.group(2)]
            refs.append(cur)
        elif cur is not None:
            cur[1] += " " + line
    this_year = dt.date.today().year
    if refs:
        years = []
        for _, txt in refs:
            ys = [int(y) for y in YEAR.findall(txt) if int(y) <= this_year]
            if ys:
                years.append(max(ys))
    else:  # 沒有編號的文獻清單：退回抓段落中所有年份
        years = [int(y) for y in YEAR.findall(sec) if int(y) <= this_year]
    if not years:
        return {"found": True, "n_refs": len(refs), "n_with_year": 0}
    recent = sum(y >= recent_from for y in years)
    return {"found": True, "n_refs": len(refs) or None, "n_with_year": len(years), "recent_from": recent_from,
            "recent_n": recent, "recent_pct": round(100 * recent / len(years)),
            "median_year": int(np.median(years)),
            "reference_values": "過去案例 OCEAN 通過 36%、GABA 未通過 70%、HTK 未通過 22%，此指標不單獨扣分"}


def check_track_changes(page_texts):
    hits = []
    for i, t in enumerate(page_texts):
        for w in TRACK_CHANGE:
            c = t.count(w)
            if c:
                hits.append({"page": i + 1, "text": w, "count": c})
    return {"hits": hits, "status": "warn" if hits else "ok"}


def check_docx_revisions(path: Path) -> list[dict]:
    """DOCX 的追蹤修訂（w:ins、w:del）與註解（comments.xml）。page 為 None：DOCX 沒有固定頁碼。"""
    import zipfile

    hits = []
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            doc = z.read("word/document.xml").decode("utf-8", "ignore") if "word/document.xml" in names else ""
            com = z.read("word/comments.xml").decode("utf-8", "ignore") if "word/comments.xml" in names else ""
    except (OSError, zipfile.BadZipFile, KeyError):
        return hits
    for tag, label in (("<w:ins ", "未接受的插入修訂"), ("<w:del ", "未接受的刪除修訂")):
        c = doc.count(tag)
        if c:
            hits.append({"page": None, "text": label, "count": c})
    c = com.count("<w:comment ")
    if c:
        hits.append({"page": None, "text": "註解", "count": c})
    return hits


def check_dates(page_texts, start_year):
    if not start_year:
        return {"skipped": "未提供計畫第一年的西元年"}
    issues = []
    fut = re.compile(r"(預期|預計|將於|將在|expected|anticipated|will be)[^。；]{0,20}?((?:19|20)\d\d)")
    deliver = re.compile(r"(發表|接受|完成|投稿|上線|出版|publish|submit|accept|complete)", re.I)
    for i, raw in enumerate(page_texts):
        text = re.sub(r"\s+", "", raw)
        for sent in re.split(r"[。；;!?]", text):
            if not deliver.search(sent):
                continue
            for m in fut.finditer(sent):
                y = int(m.group(2))
                if y < start_year:
                    issues.append({"page": i + 1, "year": y, "text": sent[max(0, m.start() - 20): m.end() + 30]})
        for m in re.finditer(r"第([一二三四五])年[（(]?(\d{4})", text):
            k = "一二三四五".index(m.group(1))
            if int(m.group(2)) not in (start_year + k, start_year + k - 1):
                issues.append({"page": i + 1, "year": int(m.group(2)),
                               "text": f"第{m.group(1)}年標示為 {m.group(2)}，計畫起始 {start_year}"})
    return {"start_year": start_year, "issues": issues[:20], "status": "warn" if issues else "ok"}


def check_tone(page_texts):
    hits = []
    for i, raw in enumerate(page_texts):
        text = re.sub(r"\s+", " ", raw)
        hits += tone_hits(text, page=i + 1)
    summary: dict[str, int] = {}
    for h in hits:
        summary[h["category"]] = summary.get(h["category"], 0) + 1
    return {"n_hits": len(hits), "by_category": summary, "hits": hits[:40],
            "note": "因果與證明類只列出描述本研究自身的句子。RCT 或機制實驗中使用因果用語可能合理，請依設計判斷"}


def tone_hits(text: str, page: int | None = None, self_filter: bool = True) -> list[dict]:
    """語氣用詞偵測；也用在機器人自己的評語（self_filter=False 時不要求「本研究」等字樣）。"""
    hits = []
    low = text.lower()
    for cat, words in TONE_ZH.items():
        for w in words:
            for m in re.finditer(re.escape(w), text):
                ctx = text[max(0, m.start() - 40): m.end() + 40]
                if self_filter and cat in SELF_ONLY and not SELF.search(ctx):
                    continue
                hits.append({"page": page, "category": cat, "word": w,
                             "context": text[max(0, m.start() - 15): m.end() + 15], "suggest": SUGGEST[cat]})
    for cat, words in TONE_EN.items():
        for w in words:
            for m in re.finditer(r"\b" + re.escape(w) + r"\b", low):
                ctx = text[max(0, m.start() - 60): m.end() + 60]
                if self_filter and cat in SELF_ONLY and not SELF.search(ctx):
                    continue
                hits.append({"page": page, "category": cat, "word": w,
                             "context": text[max(0, m.start() - 25): m.end() + 25], "suggest": SUGGEST[cat]})
    return hits


# ---------------------------------------------------------------- 年期（Grade agent）
def check_years(full_text: str) -> dict:
    span = ref_span(full_text)
    text = full_text[: span[0]] + full_text[span[1]:] if span else full_text

    def find(regex):
        out = []
        for m in regex.finditer(text):
            raw = m.group(1).lower()
            num = next((v for k, v in YEAR_NUM.items() if k in raw), None)
            if num:
                out.append((m.start(), num))
        return out

    marks = find(YEAR_HEAD)
    if len({n for _, n in marks}) < 2:
        inline = sorted({n for _, n in find(YEAR_ANY)})
        if len(inline) >= 2:
            return {"status": "info", "years": inline, "chars": None,
                    "note": "年期字樣夾在句子中，沒有用段落或標題分年，無法估算各年篇幅"}
        return {"status": "info", "years": inline, "chars": None, "note": "沒有偵測到分年描述"}
    chars: dict[int, int] = {}
    year1 = ""
    for i, (pos, num) in enumerate(marks):
        end = min(marks[i + 1][0] if i + 1 < len(marks) else len(text), pos + 1500)
        seg = text[pos:end]
        chars[num] = chars.get(num, 0) + len(seg)
        if num == 1:
            year1 += seg
    biggest = max(chars.values()) or 1
    thin = [y for y, c in chars.items() if c < biggest * 0.4]
    weak = [m.group(1) for m in WEAK_YEAR1.finditer(year1)
            if not re.search(r"(已取得|已完成|已通過|已核准|已申請)", year1[max(0, m.start() - 12):m.start()])]
    return {"status": "warn" if thin else "ok", "years": sorted(chars), "chars": chars, "thin_years": thin,
            "year1_prep_only": sorted(set(weak)) if weak and chars.get(1, 0) < biggest * 0.6 else []}


# ---------------------------------------------------------------- 扁平清單
def summarize(r: dict) -> list[dict]:
    items = []

    def add(i, status, title, detail, point):
        items.append({"id": i, "status": status, "title": title, "detail": detail, "point": point})

    pg = r["pages"]
    if r["pdf_mode"]:
        used = pg["cm03_pages"] or pg["pdf_pages"]
        how = "（頁尾「CM03 共 N 頁」）" if pg["cm03_pages"] else "（PDF 總頁數；若含其他表格請自行扣除）"
        title = {"fail": "超過頁數上限", "warn": "頁數未用滿", "ok": "頁數"}[pg["status"]]
        add("pages", pg["status"], title, f"研究計畫內容 {used} 頁{how}，上限 {pg['page_limit']} 頁；"
            f"低於 90% 會提醒。" + (f"文字很少且無圖的頁面：{pg['sparse_pages']}" if pg["sparse_pages"] else ""), 7)
        fg = r["figures"]
        add("figures", "ok" if fg["has_framework_caption"] else "warn",
            "總架構圖" if fg["has_framework_caption"] else "找不到總架構圖的圖說",
            f"有圖或向量圖的頁面：{[f['page'] for f in fg['figure_pages']]}；圖說 {len(fg['captions'])} 個。"
            + ("" if fg["has_framework_caption"] else "沒有含「架構、流程、framework」等字的圖說，請確認是否有總架構圖。"), 5)
        clash = [g for g in r["grayscale"] if g["status"] == "warn"]
        add("grayscale", "warn" if clash else "ok", "黑白列印可能分不出顏色" if clash else "黑白列印",
            "；".join(f"第 {g['page']} 頁：{g['similar_grey_pairs']}" for g in clash) if clash
            else "沒有偵測到灰階難以區分的色塊組合。", 6)
        ft = r["fonts"]
        hot = ft["pages_with_many_small_spans"]
        add("fonts", "warn" if hot else "ok", "小字偏多" if hot else "字級",
            f"內文約 {ft['body_font_pt']} pt，小字門檻 {ft['small_threshold_pt']} pt。"
            + ("小字集中在：" + "、".join(f"第 {x['page']} 頁（{x['n_small_spans']} 段）" for x in hot) if hot else "")
            + " 圖片內的字需人工確認。", 6)
    else:
        add("pages", "info", "DOCX：頁面類檢查略過",
            f"估計約 {pg['estimated_pages']} 頁。頁數、圖、黑白、字級需要 PDF，請另存 PDF 再跑一次。", 7)
    rf = r["references"]
    if not rf.get("found"):
        add("references", "info", "找不到參考文獻段落", "沒有偵測到「參考文獻／References」標題。", 7)
    elif rf.get("n_with_year"):
        add("references", "info", "近五年文獻比例（只報告，不單獨扣分）",
            f"{rf['n_with_year']} 筆有年份，{rf['recent_from']} 年以後 {rf['recent_n']} 筆（{rf['recent_pct']}%），"
            f"中位數 {rf['median_year']} 年。{rf['reference_values']}", 7)
    tc = r["track_changes"]
    add("track_changes", tc["status"], "追蹤修訂殘留" if tc["hits"] else "文件乾淨",
        "；".join((f"第 {h['page']} 頁" if h["page"] else "DOCX 檔內") + f"「{h['text']}」×{h['count']}"
                 for h in tc["hits"][:8]) if tc["hits"]
        else "沒有偵測到追蹤修訂或註解殘留。", 7)
    d = r["dates"]
    if "skipped" in d:
        add("dates", "info", "日期一致（略過）", d["skipped"] + "，無法比對成果日期。", 7)
    else:
        add("dates", d["status"], "日期前後矛盾" if d["issues"] else "日期一致",
            "；".join(f"第 {x['page']} 頁 {x['year']}：{x['text']}" for x in d["issues"][:6]) if d["issues"]
            else f"沒有發現成果年份早於計畫起始年 {d['start_year']}。", 7)
    tn = r["tone"]
    add("tone", "warn" if tn["n_hits"] else "ok", "語氣用詞" if tn["n_hits"] else "語氣用詞未見絕對化",
        (f"共 {tn['n_hits']} 處（{tn['by_category']}）。例：" + "；".join(
            f"第 {h['page']} 頁【{h['word']}】…{h['context']}… → {h['suggest']}" for h in tn["hits"][:6])
         + " " + tn["note"]) if tn["n_hits"] else "沒有偵測到自滿或武斷的用詞。", 7)
    y = r["years"]
    if y.get("chars"):
        detail = "、".join(f"第 {k} 年約 {v} 字" for k, v in sorted(y["chars"].items()))
        if y["thin_years"]:
            detail += f"。第 {'、'.join(map(str, y['thin_years']))} 年描述明顯較少（依年期標題位置估算）。"
        if y["year1_prep_only"]:
            detail += f" 第一年篇幅較少且出現「{'、'.join(y['year1_prep_only'])}」等前置作業。"
        add("years", y["status"] if not y["year1_prep_only"] else "warn", "年期篇幅", detail, 3)
    else:
        add("years", "info", "年期篇幅", y["note"], 3)
    return items
