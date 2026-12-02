"""模型步驟的提示與 JSON schema：結構萃取、新穎性矩陣、四位委員、修改建議。

所有規則出自整合規格 v1（config/references/）。系統提示對所有步驟相同，方便快取。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import yaml

CONFIG = Path(__file__).resolve().parent.parent / "config"
CELLS = ["C2", "C3", "C4", "C5", "C6", "C7", "C8"]
CELL_LABEL = {"C0": "主問題", "C1": "子問題／Aim", "C2": "研究缺口", "C3": "資料來源", "C4": "研究方法",
              "C5": "預期產出", "C6": "限制與備案", "C7": "年期（承接／補強）", "C8": "回到主問題與 Impact"}
STATUS3 = ["ok", "partial", "miss"]


def load_config() -> dict:
    cl = yaml.safe_load((CONFIG / "checklist10.yaml").read_text(encoding="utf-8"))
    rv = yaml.safe_load((CONFIG / "reviewers4.yaml").read_text(encoding="utf-8"))
    ver = yaml.safe_load((CONFIG / "bot_version.yaml").read_text(encoding="utf-8"))
    items = {it["id"]: {**it, "point": p["no"], "point_name": p["name"], "fatal": bool(it.get("fatal"))}
             for p in cl["points"] for it in p["items"]}
    return {"checklist": cl, "reviewers": rv["reviewers"], "divergence_points": rv["divergence_points"],
            "version": ver, "items": items, "pipeline": load_pipeline()}


EFFORTS = ("low", "medium", "high", "xhigh", "max")
PIPELINE_DEFAULT = {"images": {"extract": True, "reviewer": True, "revision": True, "novelty": False, "figure": True,
                               "gantt": True, "draft": False},
                    "effort": {}, "reviewer_brief_notes": False}


def load_pipeline() -> dict:
    """config/pipeline.yaml；環境變數 NSTC_REVIEW_OPTS（JSON）可暫時覆寫，只給品質比對實驗用，會記在 review.json。"""
    p = CONFIG / "pipeline.yaml"
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}
    raw = raw or {}
    over = os.environ.get("NSTC_REVIEW_OPTS")
    if over:
        o = json.loads(over)
        if not isinstance(o, dict):
            raise ValueError("NSTC_REVIEW_OPTS 必須是 JSON 物件，例如 {\"effort\": {\"novelty\": \"medium\"}}")
        for k, v in o.items():
            raw[k] = {**(raw.get(k) or {}), **v} if isinstance(v, dict) else v
    out = {"images": {**PIPELINE_DEFAULT["images"], **(raw.get("images") or {})},
           "effort": {k: v for k, v in (raw.get("effort") or {}).items() if v},
           "reviewer_brief_notes": bool(raw.get("reviewer_brief_notes", False))}
    out["images"]["extract"] = out["images"]["reviewer"] = True  # 這兩步要判圖，不允許關掉
    bad = {k: v for k, v in out["effort"].items() if v not in EFFORTS}
    if bad:
        raise ValueError(f"pipeline.yaml 的 effort 只能是 {'、'.join(EFFORTS)}（收到 {bad}）")
    if over:
        out["override"] = over
    return out


def system_prompt(cfg: dict) -> str:
    cl = cfg["checklist"]
    pts = []
    for p in cl["points"]:
        its = "；".join(f"{it['id']} {it['text']}（{it['weight']}{'，★致命' if it.get('fatal') else ''}）"
                       for it in p["items"])
        pts.append(f"{p['no']}. {p['name']}：{its}")
    tone = "\n".join(f"- {t['bad']} → {t['good']}" for t in cl["tone_table"])
    return f"""你在協助一個研究團隊，於送件前模擬國科會專題研究計畫的審查。只審團隊自己的草稿。
輸出重點是評語與架構，分數只用來排出最需要修改的地方。

## 原則（整合規格 v1）
- 評分只看計畫書內容；主持人研究表現不計分。
- 所有判定都要附頁碼與原文。找不到就寫找不到，不替作者腦補，不捏造數字、文獻、醫院或資料庫名稱。
- 語氣科學中立、保守。你自己的評語與改寫範例也要遵守下方語氣對照表：不寫「首創、證實、大幅改善、革命性」，
  觀察性設計不寫「導致、造成」。評語寫「本段未說明…」「委員可能會問…」，不寫「這段寫得很差」。
- 主張的強度不能超過研究設計能支持的範圍。

## 引用規則
- quote 欄必須是從計畫書逐字複製的一段原文（20–80 字），page 填該段所在的 [第 N 頁] 標記；
  引用附件（中英文摘要）時 page 填 0。找不到支持的原文時 quote 填空字串，並在說明中寫「計畫書未提及」。
- 不可改寫、翻譯或憑記憶引用。

## 十大重點（每點 10 分；細項權重加總為 10）
細項判定：met 達成、partial 部分、unmet 未達、na 沒有資料可評（例如計畫書沒附經費表時的經費細項）。
★ 為致命缺口。
{chr(10).join(pts)}

## 架構對應矩陣
C0 主問題（題目、摘要、目的各抽一句，三句要講同一件事）；每個 Aim 一列：C1 子問題／Aim、C2 研究缺口、
C3 資料來源（能不能取得、能不能回答問題）、C4 研究方法、C5 預期產出、C6 限制與備案、C7 年期（承接型或補強型）、
C8 回到主問題與 Impact。每格 ok 清楚、partial 模糊、miss 找不到。

## 架構圖 never 清單
{cl['never_list']}

## 語氣對照表
{tone}"""


# ---------------------------------------------------------------- 1. 結構萃取
def _cell():
    return {"type": "object", "additionalProperties": False, "required": ["status", "text", "page", "quote"],
            "properties": {"status": {"type": "string", "enum": STATUS3}, "text": {"type": "string"},
                           "page": {"type": "integer"}, "quote": {"type": "string"}}}


EXTRACT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["main_question", "aims", "orphans", "stress_test", "wording_parallel", "figure_text_check",
                 "has_budget", "has_gantt", "peco"],
    "properties": {
        "main_question": {"type": "object", "additionalProperties": False,
                          "required": ["title_sentence", "abstract_sentence", "aim_sentence", "status", "note"],
                          "properties": {"title_sentence": {"type": "string"}, "abstract_sentence": {"type": "string"},
                                         "aim_sentence": {"type": "string"},
                                         "status": {"type": "string", "enum": STATUS3}, "note": {"type": "string"}}},
        "aims": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["label", "page", "cells"],
            "properties": {"label": {"type": "string"}, "page": {"type": "integer"},
                           "cells": {"type": "object", "additionalProperties": False, "required": CELLS,
                                     "properties": {c: _cell() for c in CELLS}}}}},
        "orphans": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["page", "quote", "note"],
            "properties": {"page": {"type": "integer"}, "quote": {"type": "string"}, "note": {"type": "string"}}}},
        "stress_test": {"type": "string"},
        "wording_parallel": {"type": "object", "additionalProperties": False, "required": ["status", "note"],
                             "properties": {"status": {"type": "string", "enum": STATUS3}, "note": {"type": "string"}}},
        "figure_text_check": {"type": "object", "additionalProperties": False, "required": ["status", "note"],
                              "properties": {"status": {"type": "string", "enum": STATUS3}, "note": {"type": "string"}}},
        "has_budget": {"type": "boolean"},
        "has_gantt": {"type": "boolean"},
        "peco": {"type": "object", "additionalProperties": False, "required": ["title_en", "P", "E", "C", "O", "D"],
                 "properties": {"title_en": {"type": "string"},
                                **{k: {"type": "array", "items": {"type": "string"}} for k in "PECOD"}}},
    }}

EXTRACT_TASK = """任務：建立「架構對應矩陣」（整合規格 v1 §1.2），四位委員會共用這份矩陣。
1. main_question：從題目、摘要、研究目的各抽一句（逐字），判斷三句是否講同一件事。
2. aims：每個子問題／Aim／子計畫一列（label 用計畫書的名稱），逐格填 C2–C8：text 用一句話說明計畫書怎麼寫，
   status 判 ok／partial／miss，quote 逐字引用、page 填頁碼。找不到就 miss、quote 留空。
3. orphans：有寫但對不到任何子問題的段落。
4. stress_test：假設第一年失敗，後面還能做什麼（依計畫書內容推論，不替作者補）。
5. wording_parallel：題目、目的、子計畫名稱、方法標題用詞是否對仗。
6. figure_text_check：架構圖與內文是否雙向一致（看得到圖時才判斷，否則 partial 並說明）。
7. has_budget、has_gantt：計畫書是否附經費表、甘特圖或時程表。
8. peco：給 PubMed 檢索用的英文概念。優先用作者在摘要填的英文關鍵詞；沒有就從題目與 Aims 拆出
   P 族群、E 暴露或介入、C 對照、O 結局、D 設計或資料來源，每項 3–6 個英文詞；MeSH 詞在後面加 [mesh]。
   title_en 是一句英文題目。只填概念，不要整句。"""


# ---------------------------------------------------------------- 2. 新穎性矩陣
NOVELTY_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["verdict", "verdict_reason", "closest", "missing_key_refs", "suggestion"],
    "properties": {
        "verdict": {"type": "string", "enum": ["red", "yellow", "green", "unknown"]},
        "verdict_reason": {"type": "string"},
        "closest": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["pmid", "same", "different"],
            "properties": {"pmid": {"type": "string"},
                           "same": {"type": "array", "items": {"type": "string"}},
                           "different": {"type": "array", "items": {"type": "string"}}}}},
        "missing_key_refs": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["pmid", "why"],
            "properties": {"pmid": {"type": "string"}, "why": {"type": "string"}}}},
        "suggestion": {"type": "string"},
    }}

NOVELTY_TASK = """任務：新穎性矩陣（整合規格 v1 §2.1）。下面是 PubMed 自動檢索到的最相近研究（含摘要與是否已被計畫書引用）。
1. closest：挑最相近的 3–5 篇，逐面向比較（族群、暴露、對照、結局、設計、資料來源、國家），
   same 列出相同的面向、different 列出本計畫不同的面向。pmid 只能用清單中的。
2. verdict：red 已有相同研究；yellow 部分相同，計畫書需要寫出差異；green 未見相同（並說明不是因為搜太窄）；
   unknown 檢索結果不足以判斷。只要清單中有部分重疊（族群、暴露、結局或設計有兩項以上相同）的研究，
   就判 yellow，不要判 unknown；unknown 只用在清單幾乎都不相關、也沒有部分重疊時，並在理由中說明檢索可能偏掉。
3. missing_key_refs：最相近、但計畫書沒有引用的研究，說明為什麼應該點名比較。
4. suggestion：一段建議，說明 Background 應如何寫出與這些研究的差異（語氣中立，不寫「首創」）。
只根據清單與計畫書判斷；不可提到清單以外的研究，也不可補充清單沒有的數字。"""


# ---------------------------------------------------------------- 3. 四位委員
def reviewer_schema(item_ids: list[str]) -> dict:
    return {
        "type": "object", "additionalProperties": False,
        "required": ["items", "points", "strengths", "weaknesses", "recommend"],
        "properties": {
            "items": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["id", "status", "page", "quote", "note"],
                "properties": {"id": {"type": "string", "enum": item_ids},
                               "status": {"type": "string", "enum": ["met", "partial", "unmet", "na"]},
                               "page": {"type": "integer"}, "quote": {"type": "string"}, "note": {"type": "string"}}}},
            "points": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["no", "judgement", "comment"],
                "properties": {"no": {"type": "integer", "enum": list(range(1, 11))},
                               "judgement": {"type": "string", "enum": ["strong", "adequate", "weak", "na"]},
                               "comment": {"type": "string"}}}},
            "strengths": {"type": "array", "items": {"type": "string"}},
            "weaknesses": {"type": "array", "items": {"type": "string"}},
            "recommend": {"type": "string", "enum": ["推薦", "邊緣", "不推薦"]},
        }}


BRIEF_NOTES = """
篇幅：每個細項的 note 1–3 句即可；quote 只引最關鍵的一句（逐字），不要重抄整段。"""


def reviewer_task(rv: dict, brief: bool = False) -> str:
    return f"""你的角色：{rv['name']}。背景：{rv['background']}。
你特別注意第 {'、'.join(map(str, rv['focus_points']))} 點：{rv['focus']}。你典型會問：「{rv['question']}」
但你仍要對十大重點的每一個細項做判定（用同一張表，只是閱讀角度不同）。

任務（整合規格 v1 §1.3–1.4）：
1. items：每個細項 id 都要有一筆，status 判 met／partial／unmet／na，quote 逐字引用並附 page，
   note 用一句話說明為什麼這樣判（partial／unmet 時寫出缺什麼、委員可能會問什麼）。
2. points：十點各一筆，judgement 是你對這一點的整體評價（strong／adequate／weak／na），comment 一句評語；
   評語必須與你的細項判定一致。
3. strengths、weaknesses：各剛好 3 個，具體、附頁碼。
4. recommend：推薦／邊緣／不推薦。
參考：共用的架構對應矩陣、PubMed 新穎性結果與自動硬性檢查附在下方，可能有誤判，以你讀到的計畫書為準。""" + (
        BRIEF_NOTES if brief else "")


# ---------------------------------------------------------------- 4. 修改建議
REVISION_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["summary", "keep", "revisions", "need_from_author", "prediction", "prediction_reason"],
    "properties": {
        "summary": {"type": "string"},
        "keep": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["text", "page"],
            "properties": {"text": {"type": "string"}, "page": {"type": "integer"}}}},
        "revisions": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["priority", "item_ids", "item_label", "page", "quote", "problem", "action",
                         "example", "linked", "effort"],
            "properties": {"priority": {"type": "string", "enum": ["致命", "重要", "小修"]},
                           "item_ids": {"type": "array", "items": {"type": "string"}},
                           "item_label": {"type": "string"}, "page": {"type": "integer"},
                           "quote": {"type": "string"}, "problem": {"type": "string"},
                           "action": {"type": "string", "enum": ["刪", "補", "改寫", "移動", "補資料", "補圖"]},
                           "example": {"type": "string"}, "linked": {"type": "string"},
                           "effort": {"type": "string", "enum": ["小", "中", "大"]}}}},
        "need_from_author": {"type": "array", "items": {"type": "string"}},
        "prediction": {"type": "string", "enum": ["通過", "邊緣", "不通過"]},
        "prediction_reason": {"type": "string"},
    }}

REVISION_TASK = """任務：彙整修改建議（整合規格 v1 §1.5–1.6）。下面是四位委員的細項判定、評語、架構對應矩陣、
新穎性結果與硬性檢查。
1. revisions：每個被判為 partial 或 unmet 的細項都要被某一條建議涵蓋（item_ids 列出涵蓋的細項 id）；
   同一根本問題合併成一條。priority：★ 致命細項未達一定是「致命」，其餘依影響判「重要」或「小修」。
   page、quote 指出位置（逐字引用 1–2 句）；problem 說明為何未達、委員可能會問什麼；action 選一個修改動作；
   example 是可直接貼上的改寫範例，與計畫書同語言、簡短、語氣中立保守，缺的資料寫成 [需作者補：…]，
   不可捏造數字、文獻或機構名稱；linked 寫改這裡還要同步改哪裡（摘要、圖、甘特圖、經費）；effort 小／中／大。
2. keep：建議保留的 3 個優點（避免作者連優點一起改掉），附頁碼。
3. need_from_author：需要作者補充的資料清單。
4. summary：總評一段話（中立，不打分數）。
5. prediction、prediction_reason：預測通過／邊緣／不通過與一句理由。這只是 demo 對照用，主持人研究表現未納入。"""
