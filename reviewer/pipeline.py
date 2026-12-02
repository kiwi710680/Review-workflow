"""合併版流程。

prepare()：共用分析（讀檔、硬性檢查、架構對應矩陣），矩陣依檔案指紋快取，同一份計畫再跑其他功能時沿用。
review()：新穎性 → 四位委員 → 彙整核對 → 修改建議 → 報告。
run()：prepare＋review（舊介面）。
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import aggregate, hard_checks, novelty, parse, report, stages
from .llm import proposal_blocks

MIN_TEXT_CHARS = 500
CACHE_DIR = Path(__file__).resolve().parent.parent / "reviews" / "_cache"


@dataclass
class Analysis:
    paths: list
    prop: object
    cfg: dict
    backend: object
    out_dir: Path
    start_year: int | None
    page_limit: int
    hc: dict
    hc_text: str
    matrix: dict
    matrix_text: str
    norm_text: str
    call: object
    usage: list = field(default_factory=list)
    t_start: float = 0.0
    cached: bool = False
    fingerprint: str = ""


def fingerprint(paths: list[Path], backend, cfg: dict, start_year, page_limit) -> str:
    h = hashlib.sha256()
    for p in sorted(paths, key=lambda x: x.name):
        h.update(p.name.encode("utf-8"))
        h.update(p.read_bytes())
    # 版本、模型、思考深度、起始年、頁數上限、萃取提示與 schema 任何一個改了，都不沿用舊矩陣
    # parse.PARSE_VERSION：讀檔方式（例如補抓向量架構圖）改了，送給模型的圖就不同
    h.update(json.dumps([cfg["version"]["version"], backend.name, getattr(backend, "model", None),
                         getattr(backend, "effort", None), start_year, page_limit, stages.EXTRACT_TASK,
                         stages.EXTRACT_SCHEMA, stages.system_prompt(cfg), parse.PARSE_VERSION,
                         cfg["pipeline"]["effort"].get("extract")], ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()


def prepare(paths: list, backend, out_dir: Path, start_year: int | None = None, page_limit: int = 25,
            log=print, use_cache: bool = True) -> Analysis:
    t_start = time.time()
    cfg = stages.load_config()
    paths = [Path(p) for p in dict.fromkeys(Path(p) for p in paths)]
    log(f"讀取 {'、'.join(p.name for p in paths)} …")
    prop = parse.load_many(paths)
    if len(prop.full_text.strip()) < MIN_TEXT_CHARS:
        raise ValueError(f"{prop.path.name} 只擷取到 {len(prop.full_text.strip())} 個字，可能是空白檔或掃描檔"
                         "（圖片 PDF）。請提供可選取文字的 PDF 或 DOCX。")
    att = f"，附件：{'、'.join(n for n, _ in prop.attachments)}" if prop.attachments else ""
    log(f"  計畫內容 {prop.page_count} 頁{'（估計）' if prop.page_count_estimated else ''}、{len(prop.figures)} 張圖{att}")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    log("1. 硬性檢查")
    hc = hard_checks.run(prop.content_paths or [prop.path], prop.full_text, prop.pages, page_limit=page_limit,
                         start_year=start_year, out_dir=out_dir)
    hc_text = "自動硬性檢查（程式判定，可能誤判）：\n" + "\n".join(
        f"- [{i['status']}] 第 {i['point']} 點相關｜{i['title']}：{i['detail']}" for i in hc["items"])

    system = stages.system_prompt(cfg)
    shared = proposal_blocks(prop, None)
    shared_text = proposal_blocks(prop, None, include_images=False)
    opts = cfg["pipeline"]
    norm_text = aggregate.norm(prop.all_text)
    sentences = [s.strip() for s in re.split(r"[。！？\n]", prop.full_text) if 15 <= len(s.strip()) <= 80][:40]
    usage: list[dict] = []

    def call(stage: str, task: str, schema: dict, context: str = "", persona: str = "") -> dict:
        t0 = time.time()
        base = shared if opts["images"].get(stage, True) else shared_text  # 只在要判圖的步驟送圖
        content = base + [{"type": "text", "text": (context + "\n\n" if context else "") + task}]
        meta = {"stage": stage, "persona": persona, "proposal_id": prop.path.name, "sentences": sentences}
        if opts["effort"].get(stage):
            meta["effort"] = opts["effort"][stage]
        data, u = backend.complete_json(system, content, schema, meta=meta)
        usage.append({"step": stage + (f"-{persona}" if persona else ""), "seconds": round(time.time() - t0), **u})
        return data

    fp = fingerprint(paths, backend, cfg, start_year, page_limit)
    cache = CACHE_DIR / fp[:20] / "matrix.json"
    cached = False
    matrix = None
    if use_cache and backend.name != "offline" and cache.exists():
        try:
            matrix = json.loads(cache.read_text(encoding="utf-8"))
            cached = isinstance(matrix, dict) and "aims" in matrix
        except (OSError, ValueError):
            cached = False
        if cached:
            log("2. 架構對應矩陣：沿用先前的分析（同一份檔案、同一版本與模型；--no-cache 可重做）")
    if not cached:
        log("2. 結構萃取：架構對應矩陣")
        matrix = call("extract", stages.EXTRACT_TASK, stages.EXTRACT_SCHEMA, context=hc_text)
        for a in matrix.get("aims", []):
            for c in a["cells"].values():
                c["quote_verified"] = aggregate.verify_quote(c.get("quote", ""), norm_text)
        if backend.name != "offline":
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(matrix, ensure_ascii=False), encoding="utf-8")
    (out_dir / "analysis.json").write_text(json.dumps(
        {"files": [p.name for p in paths], "fingerprint": fp, "bot_version": cfg["version"]["version"],
         "backend": backend.name, "matrix_cached": cached, "hard_checks": hc, "matrix": matrix},
        ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return Analysis(paths=paths, prop=prop, cfg=cfg, backend=backend, out_dir=out_dir, start_year=start_year,
                    page_limit=page_limit, hc=hc, hc_text=hc_text, matrix=matrix, matrix_text=matrix_summary(matrix),
                    norm_text=norm_text, call=call, usage=usage, t_start=t_start, cached=cached, fingerprint=fp)


def run(paths: list, backend, out_dir: Path, start_year: int | None = None, page_limit: int = 25,
        pubmed: bool = True, concepts: dict | None = None, parallel: bool = True, log=print) -> dict:
    an = prepare(paths, backend, out_dir, start_year=start_year, page_limit=page_limit, log=log)
    return review(an, pubmed=pubmed, concepts=concepts, parallel=parallel, log=log)


def review(an: Analysis, pubmed: bool = True, concepts: dict | None = None, parallel: bool = True,
           log=print, resume: bool = False) -> dict:
    paths, prop, cfg, backend, out_dir = an.paths, an.prop, an.cfg, an.backend, an.out_dir
    start_year, page_limit, hc, hc_text = an.start_year, an.page_limit, an.hc, an.hc_text
    matrix, matrix_text, norm_text, call, usage, t_start = (an.matrix, an.matrix_text, an.norm_text, an.call,
                                                            an.usage, an.t_start)

    # 斷點：每一步完成就存檔；resume=True 時沿用同一份檔案、同一設定下已完成的步驟
    ck_dir = out_dir / "checkpoints"
    # 斷點鍵：檔案指紋＋設定＋各步驟的提示；任何一個改了，舊斷點都不沿用
    brief = cfg["pipeline"]["reviewer_brief_notes"]
    ck_key = json.dumps([an.fingerprint, cfg["pipeline"], pubmed, concepts, cfg["reviewers"], cfg["items"],
                         [stages.reviewer_task(rv, brief) for rv in cfg["reviewers"]], stages.NOVELTY_TASK,
                         stages.REVISION_TASK, stages.REVISION_SCHEMA], ensure_ascii=False, sort_keys=True,
                        default=str)
    resumed: list[str] = []

    def ck_load(name):
        if not resume:
            return None
        try:
            d = json.loads((ck_dir / f"{name}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if d.get("key") != ck_key:
            return None
        log(f"  {name}：沿用中斷前已完成的結果")
        resumed.append(name)
        return d["data"]

    def ck_save(name, data):
        ck_dir.mkdir(parents=True, exist_ok=True)
        tmp = ck_dir / f"{name}.json.tmp"
        tmp.write_text(json.dumps({"key": ck_key, "data": data}, ensure_ascii=False, default=str), encoding="utf-8")
        tmp.replace(ck_dir / f"{name}.json")

    log("3. 新穎性檢索")
    nov_search = {"tiers": [], "records": {}, "missing_key": [], "error": "未搜尋（使用者選擇不搜尋）"}
    nov = {"verdict": "unknown", "verdict_reason": "沒有做 PubMed 檢索。", "closest": [], "missing_key_refs": [],
           "suggestion": ""}
    peco = concepts or matrix.get("peco") or {}
    if pubmed and backend.name == "offline" and not concepts:  # 離線模式的概念是假的，不送 NCBI
        pubmed = False
        nov_search["error"] = "離線模式不做 PubMed 檢索（可用 --concepts 手動提供概念）。"
    saved = ck_load("novelty")
    if saved:
        nov, nov_search = saved["nov"], saved["nov_search"]
    elif pubmed:
        span = hard_checks.ref_span(prop.full_text)
        refs = prop.full_text[span[0]:span[1]] if span else prop.full_text
        nov_search = novelty.search(peco, refs, log=log)
        listing = novelty.closest_for_model(nov_search)
        if listing:
            nov = call("novelty", stages.NOVELTY_TASK, stages.NOVELTY_SCHEMA,
                       context="PubMed 最相近研究：\n" + listing + "\n\n" + matrix_text)
            nov = aggregate.novelty_check(nov, nov_search)
        else:
            nov["verdict_reason"] = nov_search.get("error") or "PubMed 沒有找到相近研究（請確認不是關鍵字太窄）。"
    if not saved and not (pubmed and nov_search.get("error")):  # PubMed 失敗不存，續跑時會重查
        ck_save("novelty", {"nov": nov, "nov_search": nov_search})
    nov_text = novelty_summary(nov, nov_search)

    log("4. 四位委員評分")
    item_ids = list(cfg["items"])
    context = "\n\n".join([matrix_text, nov_text, hc_text])

    def one(rv):
        saved_rv = ck_load(f"reviewer_{rv['id']}")
        if saved_rv:  # JSON 會把重點編號變成字串，還原成整數
            for k in ("points", "point_comments"):
                saved_rv[k] = {int(n): v for n, v in (saved_rv.get(k) or {}).items()}
            return rv["id"], saved_rv
        t0 = time.time()
        log(f"  - {rv['name']} 開始")
        brief = cfg["pipeline"]["reviewer_brief_notes"]
        data = call("reviewer", stages.reviewer_task(rv, brief), stages.reviewer_schema(item_ids), context,
                    persona=rv["id"])
        got = {i["id"] for i in data.get("items", [])}
        if len(set(item_ids) - got) > len(item_ids) * 0.3:  # 漏判太多：重試一次
            log(f"  - {rv['id']} 漏判 {len(set(item_ids) - got)} 個細項，重試")
            data = call("reviewer", stages.reviewer_task(rv, brief) + "\n注意：items 必須包含全部細項 id："
                        + "、".join(item_ids), stages.reviewer_schema(item_ids), context, persona=rv["id"] + "-retry")
        res = aggregate.score_reviewer(data, cfg, norm_text)
        log(f"  - {rv['name']} 完成（{time.time() - t0:.0f} 秒），{res['total']} 分")
        out = {**res, "name": rv["name"], "background": rv["background"]}
        ck_save(f"reviewer_{rv['id']}", out)
        return rv["id"], out

    if parallel:
        with ThreadPoolExecutor(max_workers=4) as ex:
            reviews = dict(ex.map(one, cfg["reviewers"]))
    else:
        reviews = dict(one(rv) for rv in cfg["reviewers"])

    log("5. 彙整與核對")
    panel = aggregate.combine(reviews, cfg)

    log("6. 修改建議")
    rev = ck_load("revision")
    if not rev:
        rev = call("revision", stages.REVISION_TASK, stages.REVISION_SCHEMA,
                   context=revision_context(reviews, panel, cfg, matrix_text, nov_text, hc_text))
        rev = aggregate.finalize_revisions(rev, panel, cfg, norm_text)
        ck_save("revision", rev)

    ver = cfg["version"]
    result = {
        "files": [p.name for p in dict.fromkeys(paths)],
        "attachments": [n for n, _ in prop.attachments],
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "bot_version": ver["version"], "bot_frozen": bool(ver.get("frozen")), "spec": ver["spec"],
        "backend": backend.name, "model": getattr(backend, "model", None),
        "start_year": start_year, "page_limit": page_limit, "pipeline": cfg["pipeline"],
        "hard_checks": hc, "matrix": matrix, "novelty": nov, "novelty_search": nov_search,
        "reviews": reviews, "panel": panel, "revision": rev,
        "usage": sorted(usage, key=lambda u: (["extract", "novelty", "reviewer", "revision"].index(u["step"].split("-")[0])
                                              if u["step"].split("-")[0] in ("extract", "novelty", "reviewer", "revision")
                                              else 9, u["step"])),
        "elapsed_seconds": round(time.time() - t_start),
        "resumed_steps": sorted(resumed),  # 續跑時沿用的步驟：秒數與 token 只算這次實際執行的
    }
    (out_dir / "review.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str),
                                         encoding="utf-8")
    html = report.write(result, cfg, out_dir)
    result["_paths"] = {"json": str(out_dir / "review.json"), "html": str(html)}
    log(f"完成：四位平均 {panel['total']}，預測「{rev.get('prediction')}」，共 {result['elapsed_seconds'] // 60} 分 "
        f"{result['elapsed_seconds'] % 60} 秒")
    log(f"  報告：{html}")
    return result


# ---------------------------------------------------------------- 給模型的摘要文字
def matrix_summary(m: dict) -> str:
    mq = m.get("main_question", {})
    lines = ["架構對應矩陣（共用）：",
             f"C0 主問題［{mq.get('status')}］題目：{mq.get('title_sentence')}｜摘要：{mq.get('abstract_sentence')}"
             f"｜目的：{mq.get('aim_sentence')}｜{mq.get('note')}"]
    for a in m.get("aims", []):
        cells = "；".join(f"{k} {stages.CELL_LABEL[k]}［{v['status']}］{v['text']}（第 {v['page']} 頁）"
                         for k, v in a["cells"].items())
        lines.append(f"- {a['label']}（第 {a['page']} 頁）：{cells}")
    if m.get("orphans"):
        lines.append("孤兒段落：" + "；".join(f"第 {o['page']} 頁 {o['note']}" for o in m["orphans"]))
    lines.append(f"年期壓力測試：{m.get('stress_test', '')}")
    lines.append(f"用詞對仗：［{m.get('wording_parallel', {}).get('status')}］{m.get('wording_parallel', {}).get('note')}")
    lines.append(f"架構圖與內文：［{m.get('figure_text_check', {}).get('status')}］{m.get('figure_text_check', {}).get('note')}")
    lines.append(f"附經費表：{'有' if m.get('has_budget') else '沒有'}；附甘特圖或時程表：{'有' if m.get('has_gantt') else '沒有'}")
    return "\n".join(lines)


def novelty_summary(nov: dict, search: dict) -> str:
    label = {"red": "🔴 已有相同研究", "yellow": "🟡 部分相同，需寫差異", "green": "🟢 未見相同", "unknown": "無法判斷"}
    lines = [f"新穎性判定：{label.get(nov.get('verdict'), '—')}。{nov.get('verdict_reason', '')}"]
    for c in nov.get("closest", []):
        r = c.get("record", {})
        lines.append(f"- PMID {c['pmid']}（{r.get('first_author', '')} {r.get('year', '')}，"
                     f"{'已引用' if r.get('cited_in_proposal') else '計畫書未引用'}）相同：{'、'.join(c['same'])}；"
                     f"不同：{'、'.join(c['different'])}")
    if search.get("error"):
        lines.append(f"（檢索問題：{search['error']}）")
    return "\n".join(lines)


def revision_context(reviews: dict, panel: dict, cfg: dict, matrix_text: str, nov_text: str, hc_text: str) -> str:
    lines = [f"四位委員總分：{panel['reviewer_totals']}，平均 {panel['total']}。"]
    if panel["divergence"]:
        lines.append(f"意見分歧：差 {panel['divergence']['spread']} 分，分歧點 "
                     + "、".join(f"第 {p['no']} 點" for p in panel["divergence"]["points"]))
    lines.append("★ 致命缺口（共識未達）：" + ("、".join(panel["fatal_gaps"]) or "無"))
    lines.append("需要修改的細項（共識 partial／unmet）與各委員說明：")
    for iid, c in panel["consensus"].items():
        if c["status"] in ("partial", "unmet") or c["fatal_gap"]:
            meta = cfg["items"][iid]
            notes = "｜".join(f"{k}［{reviews[k]['items'][iid]['status']}］第 {reviews[k]['items'][iid]['page']} 頁："
                             f"{reviews[k]['items'][iid]['note']}" for k in reviews)
            lines.append(f"- {iid}（第 {meta['point']} 點 {meta['point_name']}／{meta['text']}"
                         f"{'，★致命' if meta['fatal'] else ''}）共識 {c['status']}：{notes}")
    for k, r in reviews.items():
        lines.append(f"{r['name']}（{r['recommend']}）優點：{'；'.join(r['strengths'])}｜缺點：{'；'.join(r['weaknesses'])}")
    return "\n".join(lines + ["", matrix_text, "", nov_text, "", hc_text])
