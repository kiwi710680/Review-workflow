"""甘特圖與經費（整合規格 v1 §2.2、§2.4）。

流程：模型從計畫書整理「填寫表」（工作項目、里程碑、內文時程敘述、經費、人力、資料來源，每列附頁碼與原文）
→ 程式檢查（甘特圖、時程一致性、經費）→ 產出可編輯甘特圖（xlsx、png）、工作項目段落草稿（docx）、檢查結果。

原則
- 時長、月份只用計畫書寫的；沒寫的留空（標 [需填]），不由模型猜。沒有時程的工作不畫進甘特圖。
- 計畫書沒附經費表就不審經費（國科會經費多半在系統另填，不在計畫內容檔）；之後可在填寫表的「經費」分頁補上再重跑。
- 資料庫費用估算要等團隊把衛福部最新費率填好，本版只做不需費率的檢查。
- 審查報告的輸入不變：這裡的結果不送給四位委員（要併入第 10 點需另外做品質比對）。

改填寫表後重跑（不呼叫模型）：python -m reviewer gantt 甘特與經費\\填寫表.xlsx
"""
from __future__ import annotations

import importlib.util
import json
import math
import re
from datetime import date
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

from . import aggregate, docx_out

ROOT = Path(__file__).resolve().parent.parent
NEED = "[需填]"
SOURCE = ["甘特圖", "內文", "兩者"]
PRECISION = ["月", "年度"]
MATCH = ["一致", "不一致", "甘特圖沒有", "無法判斷"]
DATA_KIND = ["健保資料庫", "衛福部其他資料", "串聯檔", "院內資料", "病歷審閱", "收案或檢驗", "商用平台", "公開資料", "其他"]
BUDGET_CAT = ["人事費", "業務費", "研究設備費", "國外差旅費", "管理費", "其他"]
# 常被漏掉的費用（規格 §2.4）：用到這類資料，經費卻找不到對應項目時提醒
OFTEN_MISSED = {"串聯檔": "串聯檔申請與處理費", "院內資料": "院內資料申請費", "病歷審閱": "病歷審閱人力",
                "商用平台": "商用平台授權費", "健保資料庫": "健保資料處理費與設備使用費",
                "衛福部其他資料": "衛福部資料處理費與設備使用費"}


def _gantt_lib():
    spec = importlib.util.spec_from_file_location("nstc_extras_gantt", ROOT / "extras" / "gantt.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _s():
    return {"type": "string"}


def _obj(props: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}


def _arr(item: dict) -> dict:
    return {"type": "array", "items": item}


GANTT_SCHEMA = _obj({
    "has_gantt": {"type": "boolean"},
    "gantt_pages": _arr({"type": "integer"}),
    "start_month": _s(),
    "years": {"type": "integer"},
    "tasks": _arr(_obj({"id": _s(), "name": _s(), "aim": _s(), "start": {"type": "integer"},
                        "months": {"type": "integer"}, "prep": {"type": "boolean"}, "staff": _arr(_s()),
                        "budget": _arr(_s()), "deliverable": _s(), "source": {"type": "string", "enum": SOURCE},
                        "precision": {"type": "string", "enum": PRECISION},
                        "page": {"type": "integer"}, "quote": _s()})),
    "milestones": _arr(_obj({"name": _s(), "month": {"type": "integer"}, "deliverable": _s(),
                             "page": {"type": "integer"}, "quote": _s()})),
    "text_timeline": _arr(_obj({"statement": _s(), "month_from": {"type": "integer"},
                                "month_to": {"type": "integer"}, "match": {"type": "string", "enum": MATCH},
                                "note": _s(), "page": {"type": "integer"}, "quote": _s()})),
    "budget": _obj({"attached": {"type": "boolean"}, "pages": _arr({"type": "integer"}),
                    "items": _arr(_obj({"id": _s(), "item": _s(), "category": {"type": "string", "enum": BUDGET_CAT},
                                        "year": _s(), "amount": _s(), "page": {"type": "integer"}, "quote": _s()})),
                    "staff": _arr(_obj({"role": _s(), "months_per_year": {"type": "number"},
                                        "page": {"type": "integer"}, "quote": _s()}))}),
    "data_sources": _arr(_obj({"name": _s(), "kind": {"type": "string", "enum": DATA_KIND},
                               "budget_ids": _arr(_s()), "page": {"type": "integer"}, "quote": _s()})),
    "intl_collab": _obj({"present": {"type": "boolean"}, "note": _s(), "page": {"type": "integer"}}),
})

GANTT_TASK = """任務：整理甘特圖與經費「填寫表」（整合規格 v1 §2.2、§2.4）。只整理計畫書寫了什麼，不替作者補內容。
1. has_gantt、gantt_pages：計畫書有沒有甘特圖或時程表（圖或表都算），在第幾頁。
2. start_month：計畫起始年月，格式 YYYY-MM；計畫書沒寫就留空。years：計畫年數（沒寫填 0）。
3. tasks：每個工作項目一列。有甘特圖就以甘特圖為主，再補內文提到、甘特圖沒有的工作（source 註明）。
   - id 用計畫書的編號，沒有就依 Aim 編（例如 A1、A2、B1）；aim 寫所屬 Aim 或子計畫名稱。
   - start：從計畫第 1 個月起算的第幾個月；months：持續幾個月。計畫書沒寫時程就填 0，不要猜。
     precision：計畫書寫到月份（或甘特圖畫到月）填「月」；只寫「第一年做…」填「年度」，此時 start、months 用整年（例如第二年＝13、12）。
   - prep：IRB、資料申請、行政、採購等準備工作為 true。
   - staff：負責的人力類別（例如 研究助理、博士後研究員、統計師）；沒寫就空陣列。
   - budget：對應的經費項目 id（下面第 5 點的 id）；對不到就空陣列。
   - deliverable：這項工作完成時可驗收的產出（論文、資料庫、報告、收案數）；沒寫就留空。
   - page、quote：逐字引用計畫書（甘特圖上的文字也可），找不到就留空。
4. milestones：計畫書寫的里程碑與月份（第幾個月；沒寫填 0）。
   text_timeline：內文所有時程敘述（例如「第一年完成資料申請」「第二年中期開始收案」），換算成第幾個月到第幾個月，
   再跟甘特圖比對：一致、不一致（note 寫差在哪）、甘特圖沒有、無法判斷。
5. budget：attached 是計畫書內有沒有經費表或經費說明（只有一句「經費另附」不算）。
   有附才填 items（每個經費項目一列，id 用 B1、B2…，amount 照抄含單位，年度照抄）與 staff（各人力類別每年幾個人月；
   沒寫填 0）。沒附就 attached=false、items 與 staff 空陣列。
6. data_sources：計畫用到的每個資料來源（健保資料庫、癌登、死因、串聯檔、院內資料、病歷審閱、收案、商用平台…），
   budget_ids 填經費表中對應的項目 id，找不到就空陣列。
7. intl_collab：有沒有實質的國際合作（具體對象與工作），note 一句話說明。"""


# ---------------------------------------------------------------- 填寫表 → 計畫
def _int(x, default=0) -> int:
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return default


def _list(x) -> list[str]:
    if isinstance(x, list):
        return [str(v).strip() for v in x if str(v).strip()]
    return [v.strip() for v in re.split(r"[、,，;；]", str(x or "")) if v.strip()]


def to_plan(data: dict, title: str, start_year: int | None = None) -> dict:
    """模型（或填寫表）的資料 → extras/gantt.py 能用的計畫；沒有時程的工作另列。"""
    notes = []
    raw_start = data.get("start_month")
    start = parse_start(raw_start)
    if not start:
        y = start_year or date.today().year + 1
        start = f"{y}-08"
        said = str(raw_start or "").strip()
        notes.append((f"看不懂起始年月「{said}」" if said else "計畫書沒寫起始年月")
                     + f"，暫用 {start}（國科會專題計畫多從 8 月開始）；請在填寫表「基本資料」改正（格式 YYYY-MM）。")
    tasks, unscheduled = [], []
    for i, t in enumerate(data.get("tasks") or [], 1):
        row = {"id": str(t.get("id") or f"T{i}").strip(), "name": str(t.get("name") or "").strip() or NEED,
               "aim": str(t.get("aim") or "").strip(), "start": _int(t.get("start")), "months": _int(t.get("months")),
               "prep": bool(t.get("prep")), "staff": _list(t.get("staff")), "budget": _list(t.get("budget")),
               "no_budget_ok": bool(t.get("no_budget_ok")),
               "deliverable": str(t.get("deliverable") or "").strip(), "source": t.get("source") or "",
               "precision": t.get("precision") if t.get("precision") in PRECISION else "月",
               "page": _int(t.get("page")) or None, "quote": str(t.get("quote") or "").strip()}
        if row["precision"] == "年度" and not (row["start"] % 12 == 1 and row["months"] % 12 == 0):
            row["precision"] = "月"  # 使用者已在填寫表改成實際月份
        if row["start"] >= 1 and row["months"] >= 1:
            row["end"] = row["start"] + row["months"] - 1
            tasks.append(row)
        else:
            unscheduled.append(row)
    years = _int(data.get("years"))
    if years < 1:
        last = max([t["end"] for t in tasks] + [12])
        years = max(1, min(5, math.ceil(last / 12)))
        notes.append(f"計畫書沒寫年數，依工作項目暫定 {years} 年。")
    if years > 5:
        notes.append(f"計畫寫 {years} 年，甘特圖只畫前 5 年（第 61 個月以後的工作會標「超出」）；請確認年數。")
        years = 5
    ms, ms_unsched = [], []
    for x in data.get("milestones") or []:
        row = {"name": str(x.get("name") or "").strip(), "month": _int(x.get("month")),
               "deliverable": str(x.get("deliverable") or "").strip(), "page": _int(x.get("page")) or None,
               "quote": str(x.get("quote") or "").strip()}
        (ms if 1 <= row["month"] <= 12 * years else ms_unsched).append(row)
    intl = data.get("intl_collab") or {"present": None, "note": "", "page": 0}
    b = data.get("budget") or {}
    budget = [{"id": str(x.get("id") or f"B{i}").strip(), "item": str(x.get("item") or "").strip(),
               "category": x.get("category") or "", "year": str(x.get("year") or ""),
               "amount": str(x.get("amount") or "") or NEED, "page": _int(x.get("page")) or None,
               "quote": str(x.get("quote") or "").strip()}
              for i, x in enumerate(b.get("items") or [], 1)]
    staff = [{"role": str(x.get("role") or "").strip(), "months_per_year": _float(x.get("months_per_year")),
              "page": _int(x.get("page")) or None, "quote": str(x.get("quote") or "").strip()}
             for x in b.get("staff") or [] if str(x.get("role") or "").strip()]
    attached = bool(b.get("attached")) or bool(budget)
    if not attached:  # 沒附經費：工作不必對應經費，三方比對只看人力與產出
        for t in tasks + unscheduled:
            t["no_budget_ok"] = True
    return {"title": title, "start": start, "years": years, "tasks": tasks, "unscheduled": unscheduled,
            "milestones": ms, "milestones_unscheduled": ms_unsched, "budget": budget, "staff": staff,
            "budget_attached": attached, "budget_pages": b.get("pages") or [],
            "has_gantt": bool(data.get("has_gantt")), "gantt_pages": data.get("gantt_pages") or [],
            "text_timeline": data.get("text_timeline") or [], "data_sources": data.get("data_sources") or [],
            "intl_collab": intl, "notes": notes}


def parse_start(x) -> str:
    """起始年月 → 'YYYY-MM'；接受 datetime（Excel 自動轉的）、2027-08、2027/8、2027-08-01、2027年8月、民國 116-08。看不懂回空字串。"""
    if isinstance(x, (date,)):
        return f"{x.year}-{x.month:02d}"
    s = str(x or "").strip()
    m = re.match(r"^(?:民國)?\s*(\d{3,4})\s*(?:年|[-/.])\s*(\d{1,2})\s*(?:月|[-/.]\d{1,2}(?:\s.*)?)?\s*$", s)
    if not m:
        return ""
    y, mo = int(m.group(1)), int(m.group(2))
    if y < 1911:  # 民國年
        y += 1911
    return f"{y}-{mo:02d}" if 1 <= mo <= 12 and 2000 <= y <= 2100 else ""


def _round(x) -> int:
    """月份四捨五入（4.5 個月 → 5）；空白或看不懂回 0。"""
    try:
        return int(float(x) + 0.5)
    except (TypeError, ValueError):
        return 0


def _float(x) -> float:
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


# ---------------------------------------------------------------- 檢查
def _f(level: str, area: str, text: str, page=None, quote: str = "") -> dict:
    return {"level": level, "area": area, "text": text, "page": page or None, "quote": quote or ""}


def _months_by_year(tasks: list[dict], years: int) -> list[set]:
    out = [set() for _ in range(years)]
    for t in tasks:
        for k in range(t["start"], t["end"] + 1):
            yi = (k - 1) // 12
            if 0 <= yi < years:
                out[yi].add(k)
    return out


ROLE_PREFIX = ("專任", "兼任", "全職", "部分工時", "臨時")


def _same_role(a: str, b: str) -> bool:
    """同一類人力：完全相同，或只差「專任／兼任」等前綴（研究員 ≠ 博士後研究員）。"""
    a, b = re.sub(r"\s", "", a), re.sub(r"\s", "", b)
    if not a or not b:
        return False
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    return long_.endswith(short) and long_[: len(long_) - len(short)] in ROLE_PREFIX


def _is_travel(b: dict) -> bool:
    return b["category"] == "國外差旅費" or bool(re.search(r"國外差旅|出國|國際(會議|研討會)", b["item"]))


INTL_TASK = re.compile(r"國際(會議|研討會|合作|交流)|出國|海外|國外(合作|研習|參訪|會議)|"
                       r"international (conference|meeting|collaborat)", re.I)


def check(plan: dict, from_model: bool = True) -> list[dict]:
    """回傳檢查清單（level：warn 要改、info 提醒）。from_model=False（手改填寫表重跑）時略過需要原文的項目。"""
    lib = _gantt_lib()
    F: list[dict] = []
    years, n_m = plan["years"], 12 * plan["years"]
    Z = lib.ZH_NUM
    # 甘特圖本身
    if from_model and not plan["has_gantt"]:
        F.append(_f("warn", "甘特圖", "計畫書沒有甘特圖或時程表。委員 D 與第 ⑩ 點會看工作、經費與時程是否對得上；"
                    "本次依內文整理的甘特圖可以當起點。"))
    if not plan["tasks"]:
        F.append(_f("warn", "甘特圖", "沒有任何寫了起訖月份的工作項目，畫不出甘特圖；請在填寫表補上開始月與月數。"))
    for t in plan["unscheduled"]:
        F.append(_f("warn", "甘特圖", f"{t['id']} {t['name']}：計畫書沒寫開始月或持續月數，沒有畫進甘特圖 {NEED}",
                    t["page"], t["quote"]))
    yearly = [t for t in plan["tasks"] if t.get("precision") == "年度"]
    if yearly:
        F.append(_f("warn", "甘特圖", f"{len(yearly)} 項工作計畫書只寫到「第幾年」，沒寫月份，甘特圖暫時畫成整年"
                    f"（{'、'.join(t['id'] for t in yearly[:8])}{'…' if len(yearly) > 8 else ''}）；"
                    "請在填寫表改成實際的開始月與月數，委員會看申請、清理、分析各要多久。"))
    all_tasks = plan["tasks"] + plan["unscheduled"]
    no_staff = [t for t in plan["tasks"] if not t["staff"]]
    if all_tasks and len(no_staff) == len(plan["tasks"]) and not any(t["staff"] for t in all_tasks):
        F.append(_f("warn", "人力", "計畫書沒有寫任何工作由誰負責（研究助理、統計師、博士後…）；第 ② 點與第 ⑩ 點會看人力是否具體"))
        no_staff = []
    for t in plan["tasks"]:
        if t["end"] > n_m:
            F.append(_f("warn", "甘特圖", f"{t['id']} {t['name']} 超出計畫期程（到第 {t['end']} 個月，計畫共 {n_m} 個月）",
                        t["page"], t["quote"]))
        if t in no_staff:
            F.append(_f("warn", "人力", f"{t['id']} {t['name']} 沒有寫負責人力", t["page"], t["quote"]))
        if plan["budget_attached"] and not t["budget"] and not t.get("no_budget_ok"):
            F.append(_f("warn", "經費", f"{t['id']} {t['name']} 找不到對應的經費項目", t["page"], t["quote"]))
    bids = {b["id"] for b in plan["budget"]}
    for t in plan["tasks"]:
        for b in t["budget"]:
            if bids and b not in bids:
                F.append(_f("warn", "經費", f"{t['id']} 對應的經費 {b} 不在經費表中"))
    for b in plan["budget"]:
        if b["category"] == "管理費" or "管理費" in b["item"]:  # 管理費依規定比例編列，不對應工作
            continue
        if not any(b["id"] in t["budget"] for t in plan["tasks"] + plan["unscheduled"]) and \
                not any(b["id"] in (d.get("budget_ids") or []) for d in plan["data_sources"]):
            F.append(_f("warn", "經費", f"經費 {b['id']} {b['item']} 找不到對應的工作項目或資料來源", b["page"], b["quote"]))
    # 每年的產出
    for yi in range(years):
        lo, hi = 12 * yi + 1, 12 * yi + 12
        outs = [t for t in plan["tasks"] if t["deliverable"] and lo <= t["end"] <= hi]
        outs += [m for m in plan["milestones"] if lo <= m["month"] <= hi]
        real = [t for t in plan["tasks"] if not t["prep"] and t["start"] <= hi and t["end"] >= lo]
        if plan["tasks"] and not outs:
            F.append(_f("warn", "年度產出", f"第{Z[yi]}年沒有可驗收的產出（工作在這年結束且有產出，或里程碑）"))
        if plan["tasks"] and not real:
            F.append(_f("warn", "年度產出", f"第{Z[yi]}年只有準備或行政工作，沒有實質研究工作"))
    # 常被忘記的時程
    names = " ".join(t["name"] for t in plan["tasks"] + plan["unscheduled"]).lower()
    for k, kws in lib.REMINDERS.items():
        if not any(w.lower() in names for w in kws):
            F.append(_f("info", "常被忘記的時程", f"沒有找到「{k}」相關的工作項目；需要的話請排入，時長依團隊經驗填寫。"))
    # 內文時程 vs 甘特圖
    # 計畫書沒有甘特圖時，「甘特圖沒有」是必然的，已在上面標一次，不逐條重複
    show = ("不一致", "甘特圖沒有") if plan["has_gantt"] else ("不一致",)
    for x in plan["text_timeline"]:
        if x.get("match") in show:
            F.append(_f("warn", "時程一致性", f"內文「{x.get('statement', '')}」{x['match']}"
                        + (f"：{x['note']}" if x.get("note") else ""), _int(x.get("page")) or None, x.get("quote", "")))
    for m in plan["milestones_unscheduled"]:
        if m["month"] > n_m:
            F.append(_f("warn", "時程一致性", f"里程碑「{m['name']}」在第 {m['month']} 個月，超出計畫期程（共 {n_m} 個月）",
                        m["page"], m["quote"]))
        else:
            F.append(_f("info", "時程一致性", f"里程碑「{m['name']}」沒寫在第幾個月 {NEED}", m["page"], m["quote"]))
    F += check_budget(plan, from_model)
    return F


def check_budget(plan: dict, from_model: bool = True) -> list[dict]:
    if not plan["budget_attached"]:
        return [_f("info", "經費", "計畫書沒附經費表，本次不審經費。要檢查的話，在填寫表的「經費」分頁填入經費項目後重跑："
                   "python -m reviewer gantt 填寫表.xlsx")]
    F = []
    items = plan["budget"]
    text = " ".join(b["item"] for b in items)
    for d in plan["data_sources"]:
        if d.get("kind") == "公開資料":  # 免費公開資料不需要編費用
            continue
        ids = [i for i in d.get("budget_ids") or [] if i in {b["id"] for b in items}]
        if not ids:
            need = OFTEN_MISSED.get(d.get("kind"), "相關費用")
            F.append(_f("warn", "經費", f"用到「{d.get('name', '')}」（{d.get('kind', '')}），經費表找不到對應項目（{need}）",
                        _int(d.get("page")) or None, d.get("quote", "")))
    travel = [b for b in items if _is_travel(b)]
    ic = plan["intl_collab"] or {}
    linked = {i for t in plan["tasks"] + plan["unscheduled"] if INTL_TASK.search(t["name"]) for i in t["budget"]}
    intl_task = any(INTL_TASK.search(t["name"]) for t in plan["tasks"] + plan["unscheduled"])
    orphan_travel = [b for b in travel if b["id"] not in linked]
    # None＝不知道（例如同事格式的 yaml 沒有這一欄）；有國際會議或國際合作的工作項目就不算沒有對應
    if orphan_travel and ic.get("present") is False and not intl_task:
        F.append(_f("warn", "經費", "編了國外差旅（" + "、".join(b["item"] for b in orphan_travel)
                    + "），計畫書找不到對應的國際合作或國際會議工作", orphan_travel[0]["page"], orphan_travel[0]["quote"]))
    # 人月 vs 甘特圖工作量（人月可能是多人合計，所以超出時只提醒）
    for s in plan["staff"]:
        mine = [t for t in plan["tasks"] if any(_same_role(s["role"], r) for r in t["staff"])]
        cover = _months_by_year(mine, plan["years"])
        most = max((len(c) for c in cover), default=0)
        if s["months_per_year"] and not mine:
            F.append(_f("warn", "人力", f"編了「{s['role']}」每年 {s['months_per_year']:g} 人月，甘特圖沒有任何工作由這類人力負責",
                        s["page"], s["quote"]))
        elif s["months_per_year"] and most and s["months_per_year"] > most + 3:
            F.append(_f("info", "人力", f"「{s['role']}」每年 {s['months_per_year']:g} 人月，但甘特圖上這類人力最忙的一年只有 "
                        f"{most} 個月有工作；若是多人合計可忽略，否則請補上這類人力負責的工作",
                        s["page"], s["quote"]))
    roles = {r for t in plan["tasks"] for r in t["staff"]}
    for r in sorted(roles):
        if plan["staff"] and not any(_same_role(r, s["role"]) for s in plan["staff"]):
            F.append(_f("info", "人力", f"甘特圖有「{r}」負責的工作，經費表的人事費找不到這類人力（若由主持人或既有人員負責可忽略）"))
    # 工作項目裡有病歷審閱、串聯、授權平台，經費卻沒有相關字眼（資料來源沒列到時的補充提醒）
    tnames = " ".join(t["name"] for t in plan["tasks"] + plan["unscheduled"])
    for pat, need in (("病歷", "病歷審閱人力"), ("串聯", "串聯檔申請與處理費"), ("授權|平台", "商用平台授權費")):
        if re.search(pat, tnames) and not re.search(pat if pat != "病歷" else "病歷|審閱", text):
            F.append(_f("info", "常被漏掉的費用", f"工作項目提到「{pat.split('|')[0]}」，經費表沒看到「{need}」，請確認"))
    F.append(_f("info", "經費", "資料庫費用估算（低於估算 80% 標低估）要等團隊填入衛福部最新費率，本版不估算金額。"))
    return F


# ---------------------------------------------------------------- 填寫表（xlsx）
FORM_SHEETS = {
    "工作項目": ["編號", "工作項目", "對應 Aim", "開始月", "月數", "準備工作", "負責人力", "經費編號", "產出", "來源", "頁碼", "原文",
             "時程精度", "不需經費"],
    "里程碑": ["里程碑", "第幾個月", "產出", "頁碼", "原文"],
    "經費": ["經費編號", "項目", "類別", "年度", "金額", "頁碼", "原文"],
    "人力": ["人力類別", "每年人月", "頁碼", "原文"],
    "資料來源": ["名稱", "類別", "經費編號", "頁碼", "原文"],
}


def write_form(plan: dict, path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "基本資料"
    head = PatternFill("solid", fgColor="E7E6E6")
    need = PatternFill("solid", fgColor="FDECEA")
    rows = [("計畫名稱", plan["title"]), ("起始年月（YYYY-MM）", plan["start"]), ("年數", plan["years"]),
            ("計畫書附經費表", "是" if plan["budget_attached"] else "否"),
            ("有實質國際合作", {True: "是", False: "否"}.get((plan["intl_collab"] or {}).get("present"), "")),
            ("國際合作說明", (plan["intl_collab"] or {}).get("note", "")),
            ("計畫書有甘特圖", "是" if plan["has_gantt"] else "否"),
            ("", ""), ("說明", "改完存檔後執行：python -m reviewer gantt 填寫表.xlsx（不呼叫模型）。"
                       "開始月、月數以計畫第 1 個月起算；0 或空白＝沒寫，不畫進甘特圖。粉紅底是要補的欄位。"
                       "時程精度「年度」＝計畫書只寫第幾年，改成實際月份後會自動當成月份。")]
    for r, (k, v) in enumerate(rows, 1):
        ws.cell(row=r, column=1, value=k).font = Font(bold=True)
        c = ws.cell(row=r, column=2, value=v)
        c.number_format = "@"  # 文字格式：避免 Excel 把 2027-08 轉成日期
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 22, 80
    data = {
        "工作項目": [[t["id"], t["name"], t["aim"], t["start"] or None, t["months"] or None, "是" if t["prep"] else "",
                   "、".join(t["staff"]), "、".join(t["budget"]), t["deliverable"], t.get("source", ""), t["page"], t["quote"],
                   t.get("precision", "月"), "是" if t.get("no_budget_ok") and plan["budget_attached"] else ""]
                  for t in plan["tasks"] + plan["unscheduled"]],
        "里程碑": [[m["name"], m["month"] or None, m["deliverable"], m["page"], m["quote"]]
                for m in plan["milestones"] + plan["milestones_unscheduled"]],
        "經費": [[b["id"], b["item"], b["category"], b["year"], b["amount"], b["page"], b["quote"]] for b in plan["budget"]],
        "人力": [[s["role"], s["months_per_year"] or None, s["page"], s["quote"]] for s in plan["staff"]],
        "資料來源": [[d.get("name", ""), d.get("kind", ""), "、".join(d.get("budget_ids") or []), _int(d.get("page")) or None,
                  d.get("quote", "")] for d in plan["data_sources"]],
    }
    for name, hdr in FORM_SHEETS.items():
        s = wb.create_sheet(name)
        for j, h in enumerate(hdr, 1):
            c = s.cell(row=1, column=j, value=h)
            c.font, c.fill = Font(bold=True), head
        for i, row in enumerate(data[name], 2):
            for j, v in enumerate(row, 1):
                c = s.cell(row=i, column=j, value=v)
                c.alignment = Alignment(vertical="top", wrap_text=hdr[j - 1] == "原文")
                if name == "工作項目" and j in (4, 5) and not v:
                    c.fill = need
        for j, h in enumerate(hdr, 1):
            s.column_dimensions[chr(64 + j)].width = 50 if h == "原文" else (26 if h in ("工作項目", "項目", "名稱", "里程碑", "產出") else 11)
        s.freeze_panes = "A2"
    wb.save(path)
    return Path(path)


def read_form(path: Path) -> dict:
    """填寫表 → 跟模型輸出同格式的資料（再交給 to_plan）。"""
    wb = load_workbook(path, data_only=True)

    def rows(name):
        if name not in wb.sheetnames:
            return []
        out = []
        for r in wb[name].iter_rows(min_row=2, values_only=True):
            if r and any(v not in (None, "") for v in r):
                out.append(["" if v is None else v for v in r] + [""] * 12)
        return out

    base = {}
    if "基本資料" in wb.sheetnames:
        for r in wb["基本資料"].iter_rows(values_only=True):
            if r and r[0]:
                base[str(r[0])] = r[1]
    yes = lambda v: str(v).strip() in ("是", "y", "Y", "yes", "true", "True", "1")
    budget_rows = rows("經費")
    data = {
        "has_gantt": yes(base.get("計畫書有甘特圖", "是")), "gantt_pages": [],
        "start_month": base.get("起始年月（YYYY-MM）") or "", "years": _int(base.get("年數")),
        "tasks": [{"id": r[0], "name": r[1], "aim": r[2], "start": _round(r[3]), "months": _round(r[4]), "prep": yes(r[5]),
                   "staff": _list(r[6]), "budget": _list(r[7]), "deliverable": r[8], "source": r[9], "page": _int(r[10]),
                   "quote": r[11], "precision": str(r[12]).strip() or "月", "no_budget_ok": yes(r[13])}
                  for r in rows("工作項目")],
        "milestones": [{"name": r[0], "month": _round(r[1]), "deliverable": r[2], "page": _int(r[3]), "quote": r[4]}
                       for r in rows("里程碑")],
        "text_timeline": [],
        "budget": {"attached": yes(base.get("計畫書附經費表", "")) or bool(budget_rows), "pages": [],
                   "items": [{"id": r[0], "item": r[1], "category": r[2], "year": r[3], "amount": r[4], "page": _int(r[5]),
                              "quote": r[6]} for r in budget_rows],
                   "staff": [{"role": r[0], "months_per_year": _float(r[1]),
                              "page": _int(r[2]), "quote": r[3]} for r in rows("人力")]},
        "data_sources": [{"name": r[0], "kind": r[1], "budget_ids": _list(r[2]), "page": _int(r[3]), "quote": r[4]}
                         for r in rows("資料來源")],
        "intl_collab": {"present": {"是": True, "否": False}.get(str(base.get("有實質國際合作") or "").strip()),
                        "note": str(base.get("國際合作說明") or ""), "page": 0},
    }
    return {"data": data, "title": str(base.get("計畫名稱") or Path(path).stem)}


# ---------------------------------------------------------------- 產出
LEVEL = {"warn": "⚠️", "info": "ℹ️"}


def write_outputs(plan: dict, findings: list[dict], out_dir: Path, log=print) -> dict:
    lib = _gantt_lib()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    if plan["tasks"] or plan["milestones"]:
        lib.write_xlsx(plan, out_dir / "gantt.xlsx")
        files["xlsx"] = "gantt.xlsx"
        try:
            lib.write_png(plan, out_dir / "gantt.png")
            files["png"] = "gantt.png"
        except Exception as e:  # 沒有 matplotlib 或字型時，xlsx 照常產出
            log(f"  gantt.png 產生失敗：{type(e).__name__}：{e}")
    files["docx"] = write_work_items(plan, out_dir / "工作項目段落.docx").name
    files["md"] = write_findings_md(plan, findings, out_dir / "檢查結果.md").name
    return files


def write_work_items(plan: dict, path: Path) -> Path:
    lib = _gantt_lib()
    doc = docx_out.new("預期完成之工作項目（草稿）",
                       f"依甘特圖整理，請改寫成段落。計畫：{plan['title']}；起始 {plan['start']}，共 {plan['years']} 年。")
    for yi in range(plan["years"]):
        lo, hi = 12 * yi + 1, 12 * yi + 12
        docx_out.heading(doc, f"第{lib.ZH_NUM[yi]}年（{lib.year_span(plan['start'], yi)}）", 2)
        ts = [t for t in plan["tasks"] if t["start"] <= hi and t["end"] >= lo]
        for t in ts:
            line = f"{t['name']}（第 {max(t['start'], lo) - lo + 1}–{min(t['end'], hi) - lo + 1} 個月）"
            if t["deliverable"] and lo <= t["end"] <= hi:
                line += f"，預期產出「{t['deliverable']}」"
            docx_out.bullet(doc, line)
        for m in [m for m in plan["milestones"] if lo <= m["month"] <= hi]:
            docx_out.bullet(doc, f"里程碑：{m['name']}" + (f"（{m['deliverable']}）" if m["deliverable"] else ""))
        if not ts:
            docx_out.para(doc, f"這一年沒有排工作 {NEED}")
    if plan["unscheduled"]:
        docx_out.heading(doc, "尚未排時程的工作", 2)
        for t in plan["unscheduled"]:
            docx_out.bullet(doc, f"{t['name']} {NEED}：開始月與月數")
    return docx_out.save(doc, path)


def write_findings_md(plan: dict, findings: list[dict], path: Path) -> Path:
    L = [f"# 甘特圖與經費檢查：{plan['title']}", ""]
    L += [f"- {n}" for n in plan["notes"]]
    L += ["", f"甘特圖：{'計畫書有（第 ' + '、'.join(map(str, plan['gantt_pages'])) + ' 頁）' if plan['has_gantt'] and plan['gantt_pages'] else ('計畫書有' if plan['has_gantt'] else '計畫書沒有')}；"
          f"經費表：{'有附' if plan['budget_attached'] else '沒附（不審經費）'}；"
          f"已排時程的工作 {len(plan['tasks'])} 項、沒寫時程 {len(plan['unscheduled'])} 項。", ""]
    areas = []
    for f in findings:
        if f["area"] not in areas:
            areas.append(f["area"])
    for a in areas:
        L.append(f"## {a}")
        for f in findings:
            if f["area"] == a:
                where = f"（第 {f['page']} 頁）" if f["page"] else ""
                L.append(f"- {LEVEL[f['level']]} {f['text']}{where}" + (f"\n  > {f['quote']}" if f["quote"] else ""))
        L.append("")
    if not any(f["level"] == "warn" for f in findings):
        L.append("沒有需要修改的項目。")
    Path(path).write_text("\n".join(L) + "\n", encoding="utf-8")
    return Path(path)


def summarize(plan: dict, findings: list[dict], files: dict, out_name: str) -> dict:
    return {"dir": out_name, "files": files, "has_gantt": plan["has_gantt"], "gantt_pages": plan["gantt_pages"],
            "budget_attached": plan["budget_attached"], "n_tasks": len(plan["tasks"]),
            "n_unscheduled": len(plan["unscheduled"]), "start": plan["start"], "years": plan["years"],
            "notes": plan["notes"], "n_warn": sum(f["level"] == "warn" for f in findings),
            "findings": findings}


def make(an, out_dir: Path, log=print) -> dict:
    """an：pipeline.Analysis。模型整理填寫表 1 次，其餘由程式完成。"""
    from .pipeline import matrix_summary
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    log("甘特圖與經費：整理填寫表")
    data = an.call("gantt", GANTT_TASK, GANTT_SCHEMA, context=matrix_summary(an.matrix))
    if an.matrix.get("has_budget") and not (data.get("budget") or {}).get("attached"):
        log("  結構萃取判定有經費表，但這一步沒整理到經費項目；以這一步為準，請在填寫表確認。")
    plan = to_plan(data, an.prop.path.stem, an.start_year)
    for group in (plan["tasks"], plan["unscheduled"], plan["milestones"], plan["budget"]):
        for x in group:
            x["quote_verified"] = aggregate.verify_quote(x.get("quote", ""), an.norm_text)
    findings = check(plan)
    write_form(plan, out_dir / "填寫表.xlsx")
    files = {"form": "填寫表.xlsx", **write_outputs(plan, findings, out_dir, log)}
    (out_dir / "gantt.json").write_text(json.dumps({"model": data, "plan": plan, "findings": findings},
                                                   ensure_ascii=False, indent=1), encoding="utf-8")
    n = sum(f["level"] == "warn" for f in findings)
    log(f"甘特圖與經費：{len(plan['tasks'])} 項工作、{n} 個要改的地方")
    res = summarize(plan, findings, files, out_dir.name)
    res["_full"] = {"plan": plan}  # 給同一次的「預期成果表」草稿用；不寫進 summary.json
    return res


def from_file(path: Path, out_dir: Path | None = None, log=print) -> dict:
    """填寫表.xlsx 或同事格式的 plan.yaml → 重產甘特圖與檢查（不呼叫模型）。"""
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        got = read_form(path)
        plan = to_plan(got["data"], got["title"])
        out_dir = Path(out_dir) if out_dir else path.parent
    else:
        import yaml
        y = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        data = {"start_month": y.get("start", ""), "years": y.get("years", 0), "tasks": y.get("tasks") or [],
                "milestones": y.get("milestones") or [], "has_gantt": True,
                "budget": {"attached": bool(y.get("budget")), "items": y.get("budget") or [], "staff": []}}
        for t in data["tasks"]:
            t.setdefault("prep", False)
        plan = to_plan(data, str(y.get("title") or path.stem))
        for t in plan["tasks"]:
            src = next((x for x in y.get("tasks") or [] if str(x.get("id")) == t["id"]), {})
            t["no_budget_ok"] = bool(src.get("no_budget_ok")) or not plan["budget_attached"]
        out_dir = Path(out_dir) if out_dir else path.parent / f"{path.stem}_甘特圖"
    findings = check(plan, from_model=False)
    files = write_outputs(plan, findings, out_dir, log)
    if path.suffix.lower() not in (".xlsx", ".xlsm"):  # yaml 也給一份填寫表，之後改 Excel 就好（不覆蓋使用者的填寫表）
        files["form"] = write_form(plan, Path(out_dir) / "填寫表.xlsx").name
    return summarize(plan, findings, files, Path(out_dir).name) | {"out_dir": str(out_dir)}
