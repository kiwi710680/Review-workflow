"""架構圖自動產生（整合規格 v1 §2.3）。

流程：架構對應矩陣 → 模型精簡成每框一句話（figure.yaml）→ 程式決定推薦版型 →
同事 extras/figure_templates.py 的 4 種版型畫成 PowerPoint 原生物件 → PowerPoint 轉 PNG 預覽 →
每個版型一份四段式 prompt。

AI 只整理內容，不畫圖；框內文字來自矩陣，找不到的寫 [需作者補]。
"""
from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
STYLES = {"A": ("matrix", "A 矩陣表格型"), "B": ("swimlane", "B 年期泳道型"),
          "C": ("convergence", "C 匯流決策型"), "D": ("pathway", "D 機制路徑型")}
MATRIX_COLUMNS = ["研究問題", "資料來源", "研究方法", "可回答的問題", "限制與備案"]
CELL_KEYS = ["question", "data", "method", "answer", "limitation"]
MAX_BOX = 40          # 每框最多字數，避免 PowerPoint 框內爆字
NEED = "[需作者補]"


# ---------------------------------------------------------------- 模型步驟
def _s(desc: str = "") -> dict:
    return {"type": "string"}


FIGURE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["title", "main_question", "footnote", "tracks", "matrix_rows", "integration", "feedback",
                 "swimlane", "convergence", "pathway", "data_sources", "suggested_style", "suggested_reason"],
    "properties": {
        "title": _s(), "main_question": _s(), "footnote": _s(),
        "tracks": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["key", "name"],
            "properties": {"key": {"type": "string", "enum": ["A", "B", "C"]}, "name": _s()}}},
        "matrix_rows": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["track", "label", *CELL_KEYS],
            "properties": {"track": {"type": "string", "enum": ["A", "B", "C"]}, "label": _s(),
                           **{k: _s() for k in CELL_KEYS}}}},
        "integration": _s(), "feedback": _s(),
        "swimlane": {"type": "object", "additionalProperties": False, "required": ["years", "lanes", "outputs"],
                     "properties": {
                         "years": {"type": "array", "items": _s()},
                         "lanes": {"type": "array", "items": {
                             "type": "object", "additionalProperties": False, "required": ["track", "cells", "links"],
                             "properties": {"track": {"type": "string", "enum": ["A", "B", "C"]},
                                            "cells": {"type": "array", "items": _s()},
                                            "links": {"type": "array", "items": {"type": "string",
                                                                                  "enum": ["承接", "補強"]}}}}},
                         "outputs": {"type": "array", "items": _s()}}},
        "convergence": {"type": "object", "additionalProperties": False,
                        "required": ["inputs", "output_title", "output_lines", "feedback"],
                        "properties": {
                            "inputs": {"type": "array", "items": {
                                "type": "object", "additionalProperties": False, "required": ["track", "title", "lines"],
                                "properties": {"track": {"type": "string", "enum": ["A", "B", "C"]}, "title": _s(),
                                               "lines": {"type": "array", "items": _s()}}}},
                            "output_title": _s(), "output_lines": {"type": "array", "items": _s()},
                            "feedback": _s()}},
        "pathway": {"type": "object", "additionalProperties": False,
                    "required": ["applicable", "steps", "intervention_at", "intervention_text"],
                    "properties": {
                        "applicable": {"type": "boolean"},
                        "steps": {"type": "array", "items": {
                            "type": "object", "additionalProperties": False, "required": ["level", "text", "measure"],
                            "properties": {"level": _s(), "text": _s(), "measure": _s()}}},
                        "intervention_at": {"type": "integer"}, "intervention_text": _s()}},
        "data_sources": {"type": "array", "items": _s()},
        "suggested_style": {"type": "string", "enum": ["A", "B", "C", "D"]},
        "suggested_reason": _s(),
    }}

FIGURE_TASK = f"""任務：把計畫書整理成研究架構圖的內容（整合規格 v1 §2.3）。程式會用固定版型排版，你只負責內容。
規則：
- 每個框只寫一句話，{MAX_BOX} 字以內；用計畫書自己的用詞（題目、Aim 名稱、資料庫名、方法名），讓圖與內文一致。
- 寫真實細節（資料庫名、年份、樣本數、方法名），不要寫空泛名詞；計畫書沒寫的一律寫「{NEED}」，不可捏造數字或名稱。
- tracks：研究軌（例如資料庫研究軌、RCT 軌、實驗軌），最多 3 條；只有一條就只列一條。
- matrix_rows：每個子問題／Aim 一列，label 用「Q1 …」這種短名；五欄依序是研究問題、資料來源、研究方法、可回答的問題、限制與備案。
- integration：一個整合框，回到主問題的產出；feedback：證據不足時回到哪裡補。
- swimlane：years 用「第一年」「第二年」…；每條研究軌一列，cells 數量 = 年數；links 數量 = 年數 − 1，承接（下一年用上一年結果）或補強（下一年修正上一年問題）；outputs 每年一個可計數產出。
- convergence：每條研究軌或主要分析一個輸入框（title＋最多 3 行），匯到主問題，再到整合產出。
- pathway：只有計畫是機制研究（分子、細胞、檢體、動物、生理路徑）時 applicable 才是 true；steps 3–5 層，從介入到臨床；
  intervention_at 是介入點在第幾個箭頭之後（1 起算）。不是機制研究就填 applicable=false、steps 空陣列。
- footnote：圖中用到的縮寫全名，簡短即可（200 字內）。
- data_sources：計畫實際使用的「不同」資料來源清單（同一個資料庫只列一次，例如健保資料庫、院內病歷、RCT 收案）。
- suggested_style：你建議的版型（A 矩陣、B 泳道、C 匯流、D 機制）與理由。"""


# ---------------------------------------------------------------- 推薦版型（程式規則）
# 「路徑」不列入：「臨床路徑」會誤判
MECH = re.compile(r"(機制|機轉|mechanis|biomarker|生物標記|檢體|血清|in vitro|in vivo|動物|小鼠|細胞|分子|signal(?:l)?ing)", re.I)
# 版面上限：同事版型是固定尺寸，超過會跑出 7.5 吋投影片
LIMITS = {"rows": 4, "lanes": 2, "inputs": 3, "years": 5, "steps": 5}


def _list(x) -> list:
    return x if isinstance(x, list) else []


def _dict(x) -> dict:
    return x if isinstance(x, dict) else {}


def unique_tracks(c: dict) -> list[dict]:
    seen, out = set(), []
    for t in _list(c.get("tracks")):
        t = _dict(t)
        k = t.get("key")
        if k in ("A", "B", "C") and k not in seen:
            seen.add(k)
            out.append(t)
    return out


def recommend(content: dict, matrix: dict) -> tuple[str, dict[str, list[str]]]:
    """依整合規格 v1 §2.3 的「適合」欄打分，回傳（推薦版型, 各版型理由）。
    C：2 條以上研究軌（+4）；D：機制研究（+4）；A：子問題 ≥3（+2）、資料來源 ≥2（+1）；
    B：2 年以上且各年工作不同（+2）、有承接／補強（+1）；模型建議（+1）。同分時依 D、C、A、B（越專門越優先）。"""
    aims = _list(_dict(matrix).get("aims"))
    n_aims = len(aims)
    n_tracks = len(unique_tracks(content))
    sw = _dict(content.get("swimlane"))
    years = _list(sw.get("years"))
    lanes = [_dict(x) for x in _list(sw.get("lanes"))]
    distinct = any(len({c for c in _list(ln.get("cells")) if c and NEED not in str(c)}) >= 2 for ln in lanes)
    links = [lk for ln in lanes for lk in _list(ln.get("links"))]
    sources = {str(x).strip() for x in _list(content.get("data_sources")) if str(x).strip()}
    mech_text = " ".join(str(_dict(a).get("label", "")) + str(_dict(_dict(_dict(a).get("cells")).get("C4")).get("text", ""))
                         for a in aims)
    score = {k: 0 for k in STYLES}
    why: dict[str, list[str]] = {k: [] for k in STYLES}
    if n_tracks >= 2:
        score["C"] += 4; why["C"].append(f"{n_tracks} 條研究軌需要匯流回同一個問題")
    if _dict(content.get("pathway")).get("applicable") is True and MECH.search(mech_text):
        score["D"] += 4; why["D"].append("包含機制或檢體分析")
    if n_aims >= 3:
        score["A"] += 2; why["A"].append(f"有 {n_aims} 個子問題")
    if len(sources) >= 2:
        score["A"] += 1; why["A"].append(f"有 {len(sources)} 種資料來源")
    if len(years) >= 2 and distinct:
        score["B"] += 2; why["B"].append(f"{len(years)} 年期且各年工作不同")
        if links:
            score["B"] += 1; why["B"].append("各年有承接或補強關係")
    sug = content.get("suggested_style")
    if sug in score:
        score[sug] += 1; why[sug].append("模型也建議此版型")
    if not any(score.values()):  # 沒有任何特徵：用最通用的矩陣型
        return "A", why
    best = max(["D", "C", "A", "B"], key=lambda k: score[k])
    return best, why


# ---------------------------------------------------------------- 內容整理成同事 figure.yaml 格式
def _cut(t) -> str:
    t = re.sub(r"\s+", " ", str(t if t is not None else "")).strip() or NEED
    return t if len(t) <= MAX_BOX else t[: MAX_BOX - 1] + "…"


def _footnote(t, limit: int = 220) -> str:
    """註腳太長時在分號處截斷，不切在縮寫中間。"""
    t = re.sub(r"\s+", " ", str(t or "")).strip()
    if len(t) <= limit:
        return t
    cut = max(t.rfind("；", 0, limit), t.rfind(";", 0, limit))
    return t[:cut] if cut > 0 else t[:limit]


def _int(x, default: int) -> int:
    try:
        return int(x)
    except (TypeError, ValueError):
        return default


def to_template_yaml(c: dict, title_fallback: str) -> dict:
    """把模型輸出整理成同事版型可畫的格式；任何欄位缺漏或型別錯誤都補成 [需作者補]，不會當掉。
    超過版面上限的列數只畫前幾列，並記在 _truncated。"""
    c = _dict(c)
    trs = unique_tracks(c)[:3] or [{"key": "A", "name": "研究軌"}]
    tracks = {t["key"]: {"name": _cut(t.get("name")), "style": "solid" if i == 0 else "dashed"}
              for i, t in enumerate(trs)}
    first = next(iter(tracks))
    fix = lambda k: k if k in tracks else first  # noqa: E731
    truncated = []
    d = {"title": _cut(c.get("title") or title_fallback), "main_question": _cut(c.get("main_question")),
         "footnote": _footnote(c.get("footnote")), "tracks": tracks}
    raw_rows = [_dict(r) for r in _list(c.get("matrix_rows"))]
    if len(raw_rows) > LIMITS["rows"]:
        truncated.append(f"A 矩陣只畫前 {LIMITS['rows']} 個子問題（共 {len(raw_rows)} 個）")
    rows = [{"track": fix(r.get("track")), "label": _cut(r.get("label")), "cells": [_cut(r.get(k)) for k in CELL_KEYS]}
            for r in raw_rows[:LIMITS["rows"]]]
    if rows:
        d["matrix"] = {"columns": MATRIX_COLUMNS, "rows": rows, "integration": _cut(c.get("integration")),
                       "feedback": _cut(c.get("feedback"))}
    sw = _dict(c.get("swimlane"))
    years = [_cut(y) for y in _list(sw.get("years"))][:LIMITS["years"]]
    raw_lanes = [_dict(x) for x in _list(sw.get("lanes"))]
    if years and raw_lanes:
        n = len(years)
        if len(raw_lanes) > LIMITS["lanes"]:
            truncated.append(f"B 泳道只畫前 {LIMITS['lanes']} 條研究軌（共 {len(raw_lanes)} 條）")
        lanes = []
        for ln in raw_lanes[:LIMITS["lanes"]]:
            cells = ([_cut(x) for x in _list(ln.get("cells"))] + [NEED] * n)[:n]
            links = ([x if x in ("承接", "補強") else "承接" for x in _list(ln.get("links"))] + ["承接"] * n)[: n - 1]
            lanes.append({"track": fix(ln.get("track")), "cells": cells, "links": links})
        outs = ([_cut(x) for x in _list(sw.get("outputs"))] + [NEED] * n)[:n]
        d["swimlane"] = {"years": years, "lanes": lanes, "outputs": outs}
    cv = _dict(c.get("convergence"))
    raw_inputs = [_dict(x) for x in _list(cv.get("inputs"))]
    if raw_inputs:
        if len(raw_inputs) > LIMITS["inputs"]:
            truncated.append(f"C 匯流只畫前 {LIMITS['inputs']} 個輸入（共 {len(raw_inputs)} 個）")
        d["convergence"] = {"inputs": [{"track": fix(i.get("track")), "title": _cut(i.get("title")),
                                        "lines": [_cut(x) for x in _list(i.get("lines"))[:3]] or [NEED]}
                                       for i in raw_inputs[:LIMITS["inputs"]]],
                            "output_title": _cut(cv.get("output_title")),
                            "output_lines": [_cut(x) for x in _list(cv.get("output_lines"))[:3]] or [NEED],
                            "feedback": _cut(cv.get("feedback"))}
    pw = _dict(c.get("pathway"))
    steps = [_dict(x) for x in _list(pw.get("steps"))]
    if pw.get("applicable") is True and len(steps) >= 2:
        steps = [{"level": _cut(x.get("level"))[:8], "text": _cut(x.get("text")), "measure": _cut(x.get("measure"))}
                 for x in steps[:LIMITS["steps"]]]
        at = min(max(_int(pw.get("intervention_at"), 1), 1), len(steps) - 1)
        d["pathway"] = {"steps": steps, "intervention": {"at": at, "text": _cut(pw.get("intervention_text"))}}
    if truncated:
        d["_truncated"] = truncated
    return d


def normalize_template(d: dict) -> dict:
    """手改過的 figure.yaml 重畫前先整理（年數與箭頭數、研究軌代號、版面上限）。"""
    d = _dict(d)
    tr = _dict(d.get("tracks"))
    c = {"title": d.get("title"), "main_question": d.get("main_question"), "footnote": d.get("footnote"),
         "tracks": [{"key": k, "name": _dict(v).get("name")} for k, v in tr.items()]}
    m = _dict(d.get("matrix"))
    c["matrix_rows"] = [{"track": _dict(r).get("track"), "label": _dict(r).get("label"),
                         **dict(zip(CELL_KEYS, _list(_dict(r).get("cells")) + [None] * 5))} for r in _list(m.get("rows"))]
    c["integration"], c["feedback"] = m.get("integration"), m.get("feedback")
    c["swimlane"] = _dict(d.get("swimlane"))
    c["convergence"] = _dict(d.get("convergence"))
    pw = _dict(d.get("pathway"))
    iv = _dict(pw.get("intervention"))
    c["pathway"] = {"applicable": bool(pw.get("steps")), "steps": _list(pw.get("steps")),
                    "intervention_at": iv.get("at"), "intervention_text": iv.get("text")}
    out = to_template_yaml(c, str(d.get("title") or ""))
    cols = _list(m.get("columns"))
    if "matrix" in out and len(cols) == len(MATRIX_COLUMNS) and all(isinstance(x, str) and x.strip() for x in cols):
        out["matrix"]["columns"] = [_cut(x) for x in cols]  # 保留手改的欄名
    # 手改的研究軌名稱與樣式保留
    for k, v in tr.items():
        if k in out["tracks"] and _dict(v).get("style") in ("solid", "dashed"):
            out["tracks"][k]["style"] = v["style"]
    return out


# ---------------------------------------------------------------- 繪圖（呼叫同事的版型）
def _templates():
    spec = importlib.util.spec_from_file_location("figure_templates", ROOT / "extras" / "figure_templates.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def draw(d: dict, order: list[str], out_pptx: Path) -> list[str]:
    """依 order 的順序畫出有內容的版型；回傳實際畫出的版型代號。"""
    from pptx import Presentation
    from pptx.util import Inches

    ft = _templates()
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    fns = {"A": ft.draw_matrix, "B": ft.draw_swimlane, "C": ft.draw_convergence, "D": ft.draw_pathway}
    drawn = []
    for k in order:
        if STYLES[k][0] in d:
            fns[k](prs, d)
            drawn.append(k)
    if drawn:  # 沒有任何可畫的版型就不存檔，避免留下 0 頁的 pptx
        out_pptx.parent.mkdir(parents=True, exist_ok=True)
        prs.save(str(out_pptx))
    return drawn


PS_EXPORT = r"""param([string]$In, [string]$OutDir)
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject PowerPoint.Application
try {
  $pres = $app.Presentations.Open($In, $true, $false, $false)
  $i = 1
  foreach ($s in $pres.Slides) { $s.Export((Join-Path $OutDir ("slide_" + $i + ".png")), "PNG", 1600, 900); $i++ }
  $pres.Close()
} finally { $app.Quit() }
"""


def export_png(pptx: Path, names: list[str]) -> list[Path]:
    """用電腦上的 PowerPoint 把每頁轉成 PNG；沒有 PowerPoint 或轉檔失敗時回傳空清單。"""
    if sys.platform != "win32":
        return []
    with tempfile.TemporaryDirectory() as tmp:
        ps1 = Path(tmp) / "export.ps1"
        ps1.write_text(PS_EXPORT, encoding="utf-8")
        out = Path(tmp) / "png"
        out.mkdir()
        try:
            subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1),
                            "-In", str(pptx.resolve()), "-OutDir", str(out)], capture_output=True, timeout=180, check=True)
        except Exception:
            return []
        files = []
        for i, name in enumerate(names, 1):
            src = out / f"slide_{i}.png"
            if src.exists():
                dst = pptx.parent / f"{name}.png"
                dst.write_bytes(src.read_bytes())
                files.append(dst)
        return files


# ---------------------------------------------------------------- 四段式 prompt
AESTHETIC = {
    "A": "學術計畫書架構圖，矩陣表格型：列 = 子問題，欄 = 研究邏輯（研究問題、資料來源、方法、可回答的問題、限制與備案）。",
    "B": "學術計畫書架構圖，年期泳道型：列 = 研究軌，欄 = 年度，相鄰年度以箭頭標示承接或補強，底列為每年產出。",
    "C": "學術計畫書架構圖，匯流決策型：左側多條研究軌各一框，箭頭匯流到中間的主問題，再指向右側的整合產出。",
    "D": "學術計畫書架構圖，機制路徑型：由左到右為介入、生理、細胞或分子、臨床結果，每層下方標示量測方式，並標出介入點。",
}
REFERENCE = {
    "A": "參考 Lai denosumab Q1–Q7 圖與妊娠期青光眼用藥決策架構圖（列 = 子問題，欄 = 研究邏輯）。",
    "B": "參考 OCEAN 四年平台式的年期排列：每年都有實質產出，不是骨牌。",
    "C": "參考 dry lab＋wet lab 或資料庫＋RCT 從不同角度回答同一問題的匯流圖。",
    "D": "參考由分子到病人的機制鏈圖，量測方式以虛線連到每一層。",
}


def prompt_for(style: str, d: dict, never: str) -> str:
    content = yaml.safe_dump({k: v for k, v in d.items() if k in ("title", "main_question", "tracks", STYLES[style][0],
                                                                   "footnote")},
                             allow_unicode=True, sort_keys=False)
    return f"""# 四段式 prompt：{STYLES[style][1]}

> 預設建議直接用 architecture.pptx（固定版型、可改字）。這份 prompt 給想用其他繪圖工具的人；
> 會議與指南都指出 AI 風格明顯的圖會被扣分，產出後請人工重製或微修。

## 美學
{AESTHETIC[style]}白底，低彩度 2–3 色（深灰、淺灰、一個低彩度強調色），灰階列印可辨；以實線與虛線區分研究軌，不靠顏色區分意義。統一使用微軟正黑體，最小字 9 pt。

## 參考
{REFERENCE[style]}

## 意圖
讓審查委員 10 秒內看懂：本計畫要回答「{d.get('main_question', NEED)}」，各研究軌如何回答，最後匯流到一個整合產出。

## 護欄
不要：{never}
要：每框寫真實細節（資料庫名、樣本數、方法名）、一個整合框回到主問題、統一字型、最小字約 9 pt、圖下加註腳說明縮寫、用詞與內文一致。

## 內容（由計畫書自動整理，{NEED} 處請作者補上）
```yaml
{content}```
"""


# ---------------------------------------------------------------- 主函式
def parse_choice(choice: str) -> str:
    """all／recommended／版型字母（例如 AC）。不認得的字母直接報錯。"""
    c = (choice or "all").strip()
    if c.lower() in ("all", "recommended"):
        return c.lower()
    letters = "".join(dict.fromkeys(ch for ch in c.upper() if ch.isalpha()))
    bad = [ch for ch in letters if ch not in STYLES]
    if not letters or bad:
        raise ValueError(f"架構圖版型只能是 A、B、C、D（或 all、recommended），收到「{choice}」")
    return letters


def _names(drawn: list[str]) -> list[str]:
    return [f"{k}_{STYLES[k][1].split(' ')[1]}" for k in drawn]


def _clean_stale(out_dir: Path, keep: list[str]) -> None:
    """重畫後刪掉這次沒有畫的版型留下的 PNG，避免總覽連到舊圖。"""
    for k in STYLES:
        nm = _names([k])[0]
        if nm not in keep:
            (out_dir / f"{nm}.png").unlink(missing_ok=True)


def make(an, call, out_dir: Path, choice: str = "all", log=print) -> dict:
    """an：pipeline.Analysis；call：pipeline 的模型呼叫函式；choice：all／recommended／例如 "AC"。"""
    from .pipeline import matrix_summary
    from .stages import load_config

    choice = parse_choice(choice)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    log("架構圖：整理內容")
    content = call("figure", FIGURE_TASK, FIGURE_SCHEMA, context=matrix_summary(an.matrix))
    d = to_template_yaml(content, an.prop.path.stem)
    best, why = recommend(content, an.matrix)
    available = [k for k in "ABCD" if STYLES[k][0] in d]
    if not available:
        raise ValueError("模型沒有整理出任何可畫的架構圖內容。")
    if best not in available:
        best = available[0]
    notes = list(d.pop("_truncated", []))
    if choice == "recommended":
        order = [best]
    elif choice == "all":
        order = [best] + [k for k in "ABCD" if k != best]
    else:
        order = ([best] if best in choice else []) + [k for k in choice if k != best]
    skipped = {k: ("本計畫不是機制研究" if k == "D" else "內容不足") for k in order if k not in available}
    order = [k for k in order if k in available]
    if not order:  # 自選的版型都不能畫：改產推薦版型
        notes.append(f"選擇的版型（{choice}）都沒有可畫的內容，改產推薦版型 {best}")
        order = [best]
    (out_dir / "figure.yaml").write_text(
        "# 架構圖內容（由計畫書自動整理）。改文字後執行：python -m reviewer figures figure.yaml\n"
        + yaml.safe_dump(d, allow_unicode=True, sort_keys=False), encoding="utf-8")
    pptx = out_dir / "architecture.pptx"
    drawn = draw(d, order, pptx)
    names = _names(drawn)
    log(f"架構圖：{len(drawn)} 種版型（第 1 頁 {drawn[0]}，推薦 {best}），轉 PNG 預覽中…")
    _clean_stale(out_dir, names)
    pngs = export_png(pptx, names)
    never = load_config()["checklist"]["never_list"]
    prompts = []
    for k, nm in zip(drawn, names):
        pf = out_dir / f"prompt_{nm}.md"
        pf.write_text(prompt_for(k, d, never), encoding="utf-8")
        prompts.append(pf.name)
    needs = sum(1 for v in _walk(d) if NEED in v)
    return {"recommended": best, "first": drawn[0], "reasons": why, "suggested_by_model": content.get("suggested_style"),
            "model_reason": content.get("suggested_reason", ""), "drawn": drawn, "names": names,
            "pptx": pptx.name, "pngs": [x.name for x in pngs], "prompts": prompts, "yaml": "figure.yaml",
            "skipped": skipped, "notes": notes, "need_author": needs}


def redraw(yaml_path: Path, out_pptx: Path | None = None, order: str = "ABCD") -> dict:
    """改過 figure.yaml 後重畫（同一資料夾的 architecture.pptx 與 PNG）；先整理年數、箭頭、研究軌代號。"""
    yaml_path = Path(yaml_path)
    d = normalize_template(yaml.safe_load(yaml_path.read_text(encoding="utf-8")))
    notes = d.pop("_truncated", [])
    letters = parse_choice(order)
    letters = "ABCD" if letters in ("all", "recommended") else letters
    out_pptx = Path(out_pptx) if out_pptx else yaml_path.with_name("architecture.pptx")
    drawn = draw(d, list(letters), out_pptx)
    if not drawn:
        raise ValueError(f"figure.yaml 裡沒有 {letters} 版型可畫的內容。")
    names = _names(drawn)
    if out_pptx.parent == yaml_path.parent:
        _clean_stale(out_pptx.parent, names)
    pngs = export_png(out_pptx, names) if out_pptx.suffix == ".pptx" else []
    if out_pptx.parent == yaml_path.parent:
        _refresh_outputs(yaml_path.parent, d, drawn, names, [x.name for x in pngs])
    return {"pptx": str(out_pptx), "drawn": drawn, "pngs": [str(x) for x in pngs], "notes": notes}


def _refresh_outputs(fig_dir: Path, d: dict, drawn: list[str], names: list[str], pngs: list[str]) -> None:
    """重畫後同步四段式 prompt、summary.json 與成果總覽（若這個架構圖資料夾屬於一次 run）。"""
    import json

    from .stages import load_config

    never = load_config()["checklist"]["never_list"]
    for k in STYLES:
        nm = _names([k])[0]
        pf = fig_dir / f"prompt_{nm}.md"
        if k in drawn:
            pf.write_text(prompt_for(k, d, never), encoding="utf-8")
        else:
            pf.unlink(missing_ok=True)
    summ = fig_dir.parent / "summary.json"
    if not summ.exists():
        return
    s = json.loads(summ.read_text(encoding="utf-8"))
    f = s.get("figures") or {}
    f.update({"drawn": drawn, "names": names, "pngs": pngs, "first": drawn[0],
              "prompts": [f"prompt_{n}.md" for n in names],
              "need_author": sum(1 for v in _walk(d) if NEED in v)})
    f.setdefault("notes", []).append("已依手改的 figure.yaml 重畫")
    s["figures"] = f
    summ.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    from .tasks import write_overview
    write_overview(s, fig_dir.parent)


def _walk(x):
    if isinstance(x, dict):
        for v in x.values():
            yield from _walk(v)
    elif isinstance(x, list):
        for v in x:
            yield from _walk(v)
    elif isinstance(x, str):
        yield x
