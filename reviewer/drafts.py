"""產生機器人稿件對照（原名內容草稿；整合規格 v1 §2.5）：計畫骨架、研究缺口段落、風險與備案表、預期成果表、中英文摘要。

每一項各呼叫模型一次（同時進行），產出一份 Word 檔。共同規則：
- 只用計畫書與這次提供的資料；不捏造數字、文獻、機構。缺的寫 [需作者補：…]（Word 裡是紅字）。
- 每段或每列附依據（計畫書頁碼或 PubMed PMID）。
- 程式事後檢查：PMID 必須是這次 PubMed 真的找到的（其他的刪除並列出）、頁碼在範圍內、
  原文引用逐字核對、自誇用詞掃描（同硬性檢查的語氣規則）。
依據來源：架構對應矩陣（共用分析）；研究缺口用 PubMed（同一次有審查就沿用審查的檢索，否則自己查）；
風險表會參考審查的致命缺口（有審查時）；預期成果表會參考甘特圖的里程碑（有甘特圖時）。
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import aggregate, docx_out, hard_checks, novelty

KINDS = {"skeleton": "計畫骨架", "gap": "研究缺口段落", "risk": "風險與備案表", "outcomes": "預期成果表",
         "abstract": "中英文摘要"}
ORDER = list(KINDS)
LMH = ["高", "中", "低"]


def _s():
    return {"type": "string"}


def _obj(props: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}


def _arr(item: dict) -> dict:
    return {"type": "array", "items": item}


INT = {"type": "integer"}
SCHEMAS = {
    "skeleton": _obj({
        "title_options": _arr(_obj({"title": _s(), "why": _s()})),
        "sections": _arr(_obj({"level": INT, "heading": _s(), "aim": _s(), "note": _s(), "page": INT})),
        "parallel_note": _s()}),
    "gap": _obj({
        "paragraphs": _arr(_obj({"part": {"type": "string", "enum": ["已知", "未知", "本計畫"]}, "text": _s(),
                                 "pmids": _arr(_s()), "pages": _arr(INT)})),
        "missing_refs": _arr(_obj({"pmid": _s(), "why": _s()})),
        "caution": _s()}),
    "risk": _obj({
        "aims": _arr(_obj({"aim": _s(), "risks": _arr(_obj({
            "risk": _s(), "likelihood": {"type": "string", "enum": LMH}, "impact": {"type": "string", "enum": LMH},
            "early_sign": _s(), "mitigation": _s(), "fallback": _s(), "page": INT, "quote": _s()}))})),
        "year1_failure": _obj({"scenario": _s(), "still_deliverable": _s(), "plan_b": _s()})}),
    "outcomes": _obj({
        "rows": _arr(_obj({"year": INT, "aim": _s(), "deliverable": _s(), "count": _s(), "verify_by": _s(),
                           "page": INT})),
        "note": _s()}),
    "abstract": _obj({
        "zh": _s(), "en": _s(), "overview": _s(), "keywords_zh": _arr(_s()), "keywords_en": _arr(_s()),
        "consistency_note": _s(), "pages": _arr(INT)}),
}

RULES = """共同規則（產生內容草稿，整合規格 v1 §2.5）：
- 只用計畫書與下面提供的資料。不捏造數字、樣本數、年份、文獻、機構、合作對象；缺的資料寫 [需作者補：要補什麼]（半形方括號；英文摘要也用這個中文標記）。
- 只有研究缺口段落可以寫 PMID；其他草稿不要寫任何 PMID 或文獻。
- 每段或每列附依據：計畫書頁碼；引用文獻只能用下面列出的 PubMed PMID。
- 用詞沿用計畫書自己的名詞（Aim 名稱、資料庫名稱、方法名稱）。
- 語氣（左邊不要用，改成右邊）：
{tone}
- 除了英文摘要與英文關鍵詞，一律用繁體中文。"""

TASKS = {
    "skeleton": """任務：計畫骨架。依主問題與各 Aim，提出計畫內容（CM03）的章節標題結構。
- title_options：2–3 個題目寫法，題目要能看出主問題；why 一句話說明差別。
- sections：章節與小節標題（level 1–3），研究方法下面每個 Aim 一節，標題以「要回答的問題」命名，各 Aim 用詞對仗
  （例如都用「評估…是否…」）；aim 填對應的 Aim（不對應填空）；note 寫這節要放什麼（一句話）；page 填計畫書目前對應的頁碼（沒有填 0）。
- parallel_note：目前題目、目的、Aim 名稱、方法標題哪裡用詞不對仗，怎麼改。
只改標題結構，不改寫內文。""",
    "gap": """任務：研究缺口段落，分「已知、未知、本計畫」三段（每段 1–2 個段落）。
- 已知：引用下面列出的 PubMed 文獻（pmids 填 PMID），只寫摘要裡真的有的結果。
- 未知：最相近研究還沒回答的地方，要對應到本計畫的 Aim；不要寫「目前沒有任何研究」這類絕對句。
- 本計畫：一句話說本計畫補哪個缺口，用計畫書的方法與資料（pages 填頁碼）。
- missing_refs：列出最相近、但計畫書沒引用的文獻（只能從下面清單挑），why 寫為什麼該引用。
- caution：這份草稿的限制（例如檢索只看 PubMed 摘要）。
沒有任何 PubMed 文獻時，已知段寫 [需作者補：相關文獻]，不要自己舉文獻。""",
    "risk": """任務：風險與備案表。每個 Aim 一張表，列 2–4 個風險。
- risk：具體風險（例如資料申請延遲、暴露定義 PPV 不足、收案不足、核心變項缺失），likelihood／impact 填高中低。
- early_sign：多早、看什麼指標會知道出事（例如第 6 個月收案 < 30%）。
- mitigation：預防做法；fallback：真的發生時的備案。計畫書沒寫備案時，fallback 寫建議做法並加 [需作者補：確認可行]。
- page、quote：計畫書相關原文（沒有就 0 與空字串）。
- year1_failure：假設第一年主要工作失敗（例如資料沒拿到），scenario 寫情境、still_deliverable 寫第二、三年還能產出什麼、
  plan_b 寫替代路線。""",
    "outcomes": """任務：預期成果表，每年可計數的交付物。
- rows：每列一項；year 第幾年；aim 對應的 Aim；deliverable 具體交付物（論文、資料集、驗證報告、工具、收案數、人才培育）；
  count 數量（計畫書沒寫就填 [需作者補]，不要猜）；verify_by 怎麼驗收（例如期刊投稿確認信、報告、收案紀錄）；page 依據頁碼。
- 每一年至少要有一項實質產出；如果計畫書某一年只有準備工作，在 note 指出。""",
    "abstract": """任務：中英文摘要（表 CM02）與計畫概述草稿。
- zh：中文摘要，依序交代背景與缺口、目的、資料與方法、預期成果與貢獻；字數依當年度國科會表格規定調整。
- en：英文摘要，與中文意思逐句一致（不是另寫一份）。
- overview：一段給非本領域委員看的計畫概述（約 300 字以內）。
- keywords_zh、keywords_en：各 3–6 個，順序對應。
- consistency_note：目前計畫書的題目、摘要、目的三者有沒有講同一件事；不一致的地方怎麼改。
- pages：主要依據的頁碼。
數字（樣本數、年份、期間）只能用計畫書寫的；沒有就寫 [需作者補：…]。""",
}


def parse_choice(choice: str | None) -> list[str]:
    """'all' 或逗號分隔的 skeleton,gap,… 或中文名稱。"""
    if not choice or str(choice).strip().lower() == "all":
        return list(ORDER)
    out = []
    names = {v: k for k, v in KINDS.items()}
    for part in re.split(r"[,，、\s]+", str(choice).strip()):
        k = names.get(part, part.lower())
        if k not in KINDS:
            raise ValueError(f"不認得的機器人稿件對照：{part}（可用 {'、'.join(KINDS)} 或 all）")
        if k not in out:
            out.append(k)
    return [k for k in ORDER if k in out]


def tone_text(cfg: dict) -> str:
    return "\n".join(f"  {r['bad']} → {r['good']}" for r in cfg["checklist"].get("tone_table", []))


# ---------------------------------------------------------------- 依據
def pubmed_context(review_result: dict | None, an, pubmed: bool, log=print) -> tuple[str, dict, str]:
    """回傳（給模型的文獻清單、PMID→紀錄、說明）。有審查就沿用審查的檢索；否則自己查（只送關鍵字）。"""
    search = None
    note = ""
    if review_result and review_result.get("novelty_search", {}).get("records"):
        search = review_result["novelty_search"]
        note = "沿用同一次審查的 PubMed 檢索。"
    elif pubmed and an.backend.name != "offline":
        from .hard_checks import ref_span
        peco = an.matrix.get("peco") or {}
        span = ref_span(an.prop.full_text)
        refs = an.prop.full_text[span[0]:span[1]] if span else an.prop.full_text
        log("  研究缺口：PubMed 檢索")
        try:
            search = novelty.search(peco, refs, log=log)
        except Exception as e:  # 斷線不影響其他草稿
            search = {"records": {}, "tiers": [], "error": f"{type(e).__name__}：{e}"}
        note = "PubMed 檢索：" + (search.get("error") or "完成")
    else:
        note = "這次沒有做 PubMed 檢索（離線模式或選擇不檢索），研究缺口段落不會引用文獻。"
    if not search or not search.get("records"):
        return "", {}, note + ("" if not search else f"（{search.get('error') or '沒有找到文獻'}）")
    listing = novelty.closest_for_model(search, k=15, abstract_chars=1200)
    return listing, search["records"], note


def context_for(kind: str, an, deps: dict) -> str:
    from .pipeline import matrix_summary, novelty_summary
    parts = [matrix_summary(an.matrix)]
    rv = deps.get("review")
    if kind == "gap":
        parts.append("PubMed 最相近研究（只能引用這些 PMID）：\n" + (deps["pubmed_listing"] or "（沒有）"))
        if rv:
            parts.append(novelty_summary(rv["novelty"], rv.get("novelty_search") or {}))
    if kind == "risk" and rv:
        fatal = [r for r in rv["revision"].get("revisions", []) if r.get("priority") in ("致命", "重要")]
        if fatal:
            parts.append("審查指出的致命與重要問題（風險表要涵蓋）：\n" + "\n".join(
                f"- [{r['priority']}] {r.get('problem', '')}" for r in fatal[:10]))
    if kind == "outcomes" and deps.get("gantt"):
        g = deps["gantt"]
        ms = [f"- 第 {t['end']} 個月完成：{t['name']} → {t['deliverable']}" for t in g["plan"]["tasks"] if t["deliverable"]]
        ms += [f"- 第 {m['month']} 個月里程碑：{m['name']}" + (f" → {m['deliverable']}" if m["deliverable"] else "")
               for m in g["plan"]["milestones"]]
        if ms:
            parts.append(f"甘特圖的產出與里程碑（計畫起始 {g['plan']['start']}，共 {g['plan']['years']} 年）：\n" + "\n".join(ms))
    return "\n\n".join(parts)


# ---------------------------------------------------------------- 事後檢查
def _texts(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _texts(v)
    elif isinstance(x, list):
        for v in x:
            yield from _texts(v)


def postcheck(kind: str, data: dict, an, records: dict) -> list[str]:
    """回傳警告；會就地刪除不在檢索結果裡的 PMID。"""
    W = []
    n_pages = an.prop.page_count or 0

    def page_ok(p):
        return not p or (n_pages and 1 <= p <= n_pages)

    normalize_placeholders(data)
    bad: set[str] = set()
    if kind == "gap":
        for para in data.get("paragraphs", []):
            keep = []
            for p in para.get("pmids", []):
                p = re.sub(r"\D", "", str(p))
                if p in records:
                    keep.append(p)
                elif p:
                    bad.add(p)
            para["pmids"] = keep
        refs = data.get("missing_refs", [])
        bad |= {re.sub(r"\D", "", str(m.get("pmid"))) for m in refs} - set(records) - {""}
        data["missing_refs"] = [m for m in refs if re.sub(r"\D", "", str(m.get("pmid"))) in records]
    # 每一份草稿的內文都查：寫到檢索沒找到的 PMID，改成要作者補的標記（其他草稿沒有文獻清單，任何 PMID 都不該出現）
    bad |= _scrub_pmids(data, records)
    if bad:
        W.append(f"模型寫了這次 PubMed 檢索沒找到的 PMID {'、'.join(sorted(bad))}，已刪除"
                 "（內文改成 [需作者補：文獻]）；請自己核對文獻。")
    for x in _walk_pages(data):
        if not page_ok(x):
            W.append(f"頁碼 {x} 超出計畫書範圍（共 {n_pages} 頁），請核對。")
            break
    if kind == "risk":
        for a in data.get("aims", []):
            for r in a.get("risks", []):
                r["quote_verified"] = aggregate.verify_quote(r.get("quote", ""), an.norm_text)
        n_bad = sum(1 for a in data.get("aims", []) for r in a.get("risks", []) if r.get("quote_verified") is False)
        if n_bad:
            W.append(f"{n_bad} 筆原文引用在計畫書找不到逐字對應，請核對（表中標「未核對」）。")
    hits = []
    for t in _texts(data):  # 中英文都掃（hard_checks 有中、英文兩份詞表）
        hits += [h for h in hard_checks.tone_hits(t, self_filter=False) if not TONE_OK.search(h["context"])]
    if hits:
        words = sorted({h["word"] for h in hits})
        W.append(f"草稿出現需要改的語氣用詞：{'、'.join(words)}（{hits[0]['suggest']}）。")
    return W


# 草稿裡不是自誇的常見用法（例如「投稿證明」「causes of death」），不列入語氣警告
TONE_OK = re.compile(r"投稿證明|(?:接受|錄取|完成|結案)證明|唯一(?:寫|列|提|的|一個|一項)|causes? of\b", re.I)
PLACEHOLDER = re.compile(r"[\[［【]\s*(?:需作者補|需填|AUTHOR(?:S)? TO (?:ADD|FILL|CONFIRM)|TO BE (?:ADDED|CONFIRMED)"
                         r"(?: BY (?:THE )?AUTHORS?)?|TBD)\s*[:：]?\s*([^\]］】]*)[\]］】]", re.I)
PMID_TEXT = re.compile(r"\(?\s*PMID\s*[:：#]?\s*(\d{1,9})\s*\)?", re.I)


def _map_strings(x, fn):
    if isinstance(x, dict):
        for k, v in x.items():
            if isinstance(v, str):
                x[k] = fn(v)
            else:
                _map_strings(v, fn)
    elif isinstance(x, list):
        for i, v in enumerate(x):
            if isinstance(v, str):
                x[i] = fn(v)
            else:
                _map_strings(v, fn)


def normalize_placeholders(data) -> None:
    """全形括號、英文寫法（[AUTHOR TO ADD: …]）統一成 [需作者補：…]，Word 才會標紅、總覽才算得到。"""
    _map_strings(data, lambda s: PLACEHOLDER.sub(lambda m: f"[需作者補：{m.group(1).strip()}]" if m.group(1).strip()
                                                 else "[需作者補]", s))


def _scrub_pmids(data, records: dict) -> set[str]:
    bad: set[str] = set()

    def fix(s: str) -> str:
        def one(m):
            if m.group(1) in records:
                return m.group(0)
            bad.add(m.group(1))
            return "[需作者補：文獻]"
        return PMID_TEXT.sub(one, s)

    for k, v in list(data.items()) if isinstance(data, dict) else []:
        if k in ("pmids", "missing_refs"):  # 已在上面處理（依據欄位本身不是內文）
            continue
        if isinstance(v, str):
            data[k] = fix(v)
        else:
            _map_strings(v, fix)
    return bad


def _walk_pages(x):
    if isinstance(x, dict):
        for k, v in x.items():
            if k == "page" and isinstance(v, int):
                yield v
            elif k == "pages" and isinstance(v, list):
                yield from (p for p in v if isinstance(p, int))
            else:
                yield from _walk_pages(v)
    elif isinstance(x, list):
        for v in x:
            yield from _walk_pages(v)


# ---------------------------------------------------------------- Word
NOTE = "機器人稿件對照（AI 產生）：只依計畫書與 PubMed 檢索結果產生，請逐句核對後再用。紅字 [需作者補…] 是要你補的資料。"


def _pg(p) -> str:
    return f"p.{p}" if p else ""


def write_docx(kind: str, data: dict, warnings: list[str], records: dict, path: Path, extra_note: str = "") -> Path:
    doc = docx_out.new(KINDS[kind], NOTE + (f" {extra_note}" if extra_note else ""))
    if warnings:
        docx_out.heading(doc, "請先看", 2)
        for w in warnings:
            docx_out.bullet(doc, w)
    if kind == "skeleton":
        docx_out.heading(doc, "題目寫法", 2)
        for o in data.get("title_options", []):
            docx_out.bullet(doc, f"{o.get('title', '')}　—　{o.get('why', '')}")
        docx_out.heading(doc, "章節結構", 2)
        for s in data.get("sections", []):
            lv = min(max(int(s.get("level") or 1), 1), 3)
            line = ("　" * (lv - 1)) + s.get("heading", "")
            tail = "；".join(x for x in [s.get("aim") and f"對應 {s['aim']}", s.get("note", ""), _pg(s.get("page"))] if x)
            docx_out.para(doc, line, bold=lv == 1)
            if tail:
                docx_out.small(doc, ("　" * lv) + tail)
        docx_out.heading(doc, "用詞對仗", 2)
        docx_out.para(doc, data.get("parallel_note", ""))
    elif kind == "gap":
        for part in ("已知", "未知", "本計畫"):
            paras = [p for p in data.get("paragraphs", []) if p.get("part") == part]
            if not paras:
                continue
            docx_out.heading(doc, part, 2)
            for p in paras:
                docx_out.para(doc, p.get("text", ""))
                basis = [f"PMID {x}" for x in p.get("pmids", [])] + [_pg(x) for x in p.get("pages", []) if x]
                if basis:
                    docx_out.small(doc, "依據：" + "、".join(basis))
        cited = []
        for p in data.get("paragraphs", []):
            cited += [x for x in p.get("pmids", []) if x not in cited]
        if data.get("missing_refs"):
            docx_out.heading(doc, "建議補引用（最相近但計畫書沒引用）", 2)
            for m in data["missing_refs"]:
                docx_out.bullet(doc, f"PMID {m.get('pmid')}：{m.get('why', '')}")
                pid = re.sub(r"\D", "", str(m.get("pmid")))
                if pid not in cited:
                    cited.append(pid)
        if cited:
            docx_out.heading(doc, "文獻（PubMed 實際紀錄，請核對後改成計畫書的引用格式）", 2)
            for pid in cited:
                r = records.get(pid, {})
                docx_out.bullet(doc, f"{r.get('first_author', '')} ({r.get('year', '')}). {r.get('title', '')} "
                                     f"{r.get('journal', '')}. PMID {pid}")
        if data.get("caution"):
            docx_out.small(doc, "限制：" + data["caution"])
    elif kind == "risk":
        for a in data.get("aims", []):
            docx_out.heading(doc, a.get("aim", ""), 2)
            rows = [[r.get("risk", ""), r.get("likelihood", ""), r.get("impact", ""), r.get("early_sign", ""),
                     r.get("mitigation", ""), r.get("fallback", ""),
                     (_pg(r.get("page")) + ("" if r.get("quote_verified") is not False else " 未核對")).strip()]
                    for r in a.get("risks", [])]
            docx_out.table(doc, ["風險", "可能性", "影響", "早期警訊", "預防做法", "備案", "依據"], rows,
                           widths=[3.4, 1.2, 1.2, 3, 3.2, 3.4, 1.4])
        y = data.get("year1_failure") or {}
        docx_out.heading(doc, "第一年主要工作失敗時", 2)
        docx_out.table(doc, ["情境", "第二、三年仍能產出", "替代路線"],
                       [[y.get("scenario", ""), y.get("still_deliverable", ""), y.get("plan_b", "")]], widths=[5, 6, 6])
    elif kind == "outcomes":
        rows = sorted(data.get("rows", []), key=lambda r: (r.get("year") or 0, r.get("aim", "")))
        docx_out.table(doc, ["年度", "對應 Aim", "交付物", "數量", "驗收方式", "依據"],
                       [[f"第 {r.get('year')} 年" if r.get("year") else "", r.get("aim", ""), r.get("deliverable", ""),
                         r.get("count", ""), r.get("verify_by", ""), _pg(r.get("page"))] for r in rows],
                       widths=[1.6, 3, 5, 1.6, 4, 1.4])
        if data.get("note"):
            docx_out.para(doc, data["note"])
    elif kind == "abstract":
        zh, en, ov = data.get("zh", ""), data.get("en", ""), data.get("overview", "")
        docx_out.heading(doc, "中文摘要", 2)
        docx_out.para(doc, zh)
        docx_out.small(doc, f"{_count_zh(zh)} 字（不含空白）。關鍵詞：{'、'.join(data.get('keywords_zh', []))}")
        docx_out.heading(doc, "英文摘要", 2)
        docx_out.para(doc, en)
        docx_out.small(doc, f"{len(en.split())} words. Keywords: {', '.join(data.get('keywords_en', []))}")
        docx_out.heading(doc, "計畫概述", 2)
        docx_out.para(doc, ov)
        docx_out.small(doc, f"{_count_zh(ov)} 字（不含空白）。")
        docx_out.heading(doc, "題目、摘要、目的是否一致", 2)
        docx_out.para(doc, data.get("consistency_note", ""))
        if data.get("pages"):
            docx_out.small(doc, "依據：" + "、".join(_pg(p) for p in data["pages"] if p))
        docx_out.small(doc, "字數上限請以當年度國科會表格規定為準。")
    return docx_out.save(doc, path)


def _count_zh(t: str) -> int:
    return len(re.sub(r"\s", "", t or ""))


def _need_count(data) -> int:
    return sum(len(re.findall(r"\[需作者補", t)) for t in _texts(data))


# ---------------------------------------------------------------- 主流程
def make(an, out_dir: Path, choice="all", deps: dict | None = None, pubmed: bool = True, parallel: bool = True,
         log=print) -> dict:
    """deps：{"review": 回傳審查結果的函式, "gantt": 回傳甘特圖結果的函式}（同一次有選才有；會等它們完成）。"""
    kinds = parse_choice(choice) if isinstance(choice, str) else list(choice)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    deps = deps or {}
    tone = tone_text(an.cfg)
    state: dict = {}

    def dep(name):
        fn = deps.get(name)
        if not fn:
            return None
        try:
            return fn()
        except Exception:
            return None

    def one(kind: str) -> dict:
        d = {}
        if kind == "gap":
            rv = dep("review")
            listing, records, note = pubmed_context(rv, an, pubmed, log)
            d = {"review": rv, "pubmed_listing": listing}
            state["records"], state["pubmed_note"] = records, note
        elif kind == "risk":
            d = {"review": dep("review")}
        elif kind == "outcomes":
            g = dep("gantt")
            d = {"gantt": _load_gantt(g)}
        records = state.get("records", {}) if kind == "gap" else {}
        log(f"機器人稿件對照：{KINDS[kind]}")
        data = an.call("draft", RULES.format(tone=tone) + "\n\n" + TASKS[kind], SCHEMAS[kind],
                       context=context_for(kind, an, d), persona=kind)
        warns = postcheck(kind, data, an, records)
        used = []
        if kind == "gap":
            used.append(state.get("pubmed_note", ""))
        if kind == "risk" and d.get("review"):
            used.append("已參考同一次審查的致命與重要問題。")
        if kind == "outcomes" and d.get("gantt"):
            used.append("已參考同一次整理的甘特圖產出與里程碑。")
        fname = f"{KINDS[kind]}.docx"
        write_docx(kind, data, warns, records, out_dir / fname, " ".join(x for x in used if x))
        return {"kind": kind, "name": KINDS[kind], "file": fname, "warnings": warns, "need_author": _need_count(data),
                "basis": [x for x in used if x], "data": data}

    results, errors = {}, {}

    def safe(k):
        try:
            return one(k)
        except Exception as e:
            log(f"機器人稿件對照「{KINDS[k]}」失敗：{type(e).__name__}：{e}")
            errors[k] = f"{type(e).__name__}：{e}"
            return None

    if parallel and len(kinds) > 1:
        with ThreadPoolExecutor(max_workers=min(3, len(kinds))) as ex:  # 同時最多 3 個，避免把模型服務塞滿
            for k, r in zip(kinds, ex.map(safe, kinds)):
                results[k] = r
    else:
        for k in kinds:
            results[k] = safe(k)
    ok = [results[k] for k in kinds if results.get(k)]
    if not ok:
        raise RuntimeError("機器人稿件對照全部失敗：" + "；".join(f"{KINDS[k]}：{e}" for k, e in errors.items()))
    (out_dir / "drafts.json").write_text(json.dumps({"drafts": ok, "errors": errors}, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
    log(f"機器人稿件對照：完成 {len(ok)} 份" + (f"，失敗 {len(errors)} 份" if errors else ""))
    return {"dir": out_dir.name, "items": [{k: v for k, v in r.items() if k != "data"} for r in ok],
            "errors": {KINDS[k]: e for k, e in errors.items()}}


def _load_gantt(g: dict | None) -> dict | None:
    """甘特圖結果只回摘要；里程碑等細節從 gantt.json 讀。"""
    if not g:
        return None
    return g.get("_full")
