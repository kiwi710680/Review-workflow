"""1.5 彙整與核對（全部是程式，不經模型）。

- 細項換算：met 全拿、partial 一半、unmet 0、na 不計入；每點 0–10 分（全部 na 時為 None）；
  每位委員總分 = 非 None 各點的平均 × 10（0–100）；四位平均為總分。
- 意見分歧：四位總分最高與最低差距超過 divergence_points（規格：5 分）時標記，並列出分歧在哪幾點。
- 共識：每個細項取四位委員的平均達成度（met=1、partial=0.5、unmet=0）。
- 評語與分數一致性、引用逐字核對、★ 致命缺口、修改建議的涵蓋與排序、機器人語氣自檢。
"""
from __future__ import annotations

import re
import statistics
import unicodedata
from decimal import ROUND_HALF_UP, Decimal

from .hard_checks import tone_hits

FACTOR = {"met": 1.0, "partial": 0.5, "unmet": 0.0}
SELF_SKIP_CAT = {"因果用語", "causal"}
SELF_SKIP_WORD = {"首次", "首個"}
PRIORITY_ORDER = {"致命": 0, "重要": 1, "小修": 2}
_PUNCT = re.compile(r"[\s　，。、；：「」『』（）()\[\]【】,.;:!?！？\"'“”‘’…—\-·•]")


def r1(x: float) -> float:
    return float(Decimal(str(x)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def norm(s: str) -> str:
    return _PUNCT.sub("", unicodedata.normalize("NFKC", s or "")).lower()


def verify_quote(quote: str, norm_text: str) -> bool | None:
    """引用須整段出現在計畫書（忽略空白、標點、全形半形）；刪節號分開的每段都要逐字出現。"""
    pieces = [norm(p) for p in re.split(r"…+|\.{3,}|⋯+", quote or "")]
    pieces = [p for p in pieces if p]
    if sum(len(p) for p in pieces) < 6:
        return None
    long_ = [p for p in pieces if len(p) >= 4]
    return bool(long_) and all(p in norm_text for p in long_)


# ---------------------------------------------------------------- 單一委員
def score_reviewer(data: dict, cfg: dict, norm_text: str) -> dict:
    items_cfg = cfg["items"]
    got: dict[str, dict] = {}
    for it in data.get("items") or []:
        if not isinstance(it, dict) or it.get("status") not in ("met", "partial", "unmet", "na"):
            continue
        it.setdefault("page", 0)
        it.setdefault("note", "")
        if it.get("id") in items_cfg and it["id"] not in got:
            it["quote_verified"] = verify_quote(it.get("quote", ""), norm_text)
            got[it["id"]] = it
    missing = [i for i in items_cfg if i not in got]
    for i in missing:
        got[i] = {"id": i, "status": "na", "page": 0, "quote": "", "note": "（模型未判定此細項）",
                  "quote_verified": None}

    points = {}
    for p in cfg["checklist"]["points"]:
        num = den = 0.0
        for it in p["items"]:
            st = got[it["id"]]["status"]
            if st in FACTOR:
                num += it["weight"] * FACTOR[st]
                den += it["weight"]
        points[p["no"]] = r1(num / den * 10) if den else None
    valid = [v for v in points.values() if v is not None]
    total = r1(statistics.mean(valid) * 10) if valid else None

    pmeta = {p["no"]: p for p in data.get("points") or [] if isinstance(p, dict) and isinstance(p.get("no"), int)}
    flags = []
    if missing:
        flags.append(f"模型漏判 {len(missing)} 個細項（{', '.join(missing)}），以「無資料」處理。")
    for no, sc in points.items():
        j = (pmeta.get(no) or {}).get("judgement")
        name = next(p["name"] for p in cfg["checklist"]["points"] if p["no"] == no)
        if sc is None or j in (None, "na"):
            continue
        if j == "strong" and sc < 6:
            flags.append(f"第 {no} 點「{name}」評語評為強項，但細項換算只有 {sc} 分：評語與分數不一致。")
        if j == "weak" and sc > 7:
            flags.append(f"第 {no} 點「{name}」評語評為弱項，但細項換算有 {sc} 分：評語與分數不一致。")
    rec = data.get("recommend")
    if rec not in ("推薦", "邊緣", "不推薦"):
        flags.append("模型沒有給出「是否推薦」，以「未判定」顯示。")
        rec = "未判定"
    if total is None:
        flags.append("所有細項都是「無資料」，這位委員沒有總分，不計入四位平均。")
    if total is not None and rec == "推薦" and total < 60:
        flags.append(f"建議「推薦」但總分只有 {total}：評語與分數不一致。")
    if total is not None and rec == "不推薦" and total > 80:
        flags.append(f"建議「不推薦」但總分有 {total}：評語與分數不一致。")
    unv = [i for i in got.values() if i.get("quote_verified") is False]
    if unv:
        flags.append(f"{len(unv)} 個細項引用的原文在計畫書中找不到（{', '.join(i['id'] for i in unv[:8])}），"
                     "可能是模型改寫或捏造，請人工核對。")
    return {"items": got, "points": points, "total": total, "point_comments": pmeta,
            "strengths": (data.get("strengths") or [])[:3], "weaknesses": (data.get("weaknesses") or [])[:3],
            "recommend": rec, "flags": flags}


# ---------------------------------------------------------------- 四位彙整
def combine(reviews: dict[str, dict], cfg: dict) -> dict:
    ids = list(reviews)
    totals = {k: v["total"] for k, v in reviews.items() if v["total"] is not None}
    total = r1(statistics.mean(totals.values())) if totals else None
    point_avg = {}
    for p in cfg["checklist"]["points"]:
        vals = [reviews[k]["points"][p["no"]] for k in ids if reviews[k]["points"][p["no"]] is not None]
        point_avg[p["no"]] = r1(statistics.mean(vals)) if vals else None

    diverge = None
    if len(totals) >= 2:
        spread = r1(max(totals.values()) - min(totals.values()))
        if spread > cfg["divergence_points"]:
            gaps = []
            for p in cfg["checklist"]["points"]:
                vals = [reviews[k]["points"][p["no"]] for k in ids if reviews[k]["points"][p["no"]] is not None]
                if len(vals) >= 2 and max(vals) > min(vals):
                    gaps.append({"no": p["no"], "name": p["name"], "min": min(vals), "max": max(vals),
                                 "gap": r1(max(vals) - min(vals))})
            # 列出差距最大的點（規格：列出分歧在哪幾點）：差距 ≥ 3 分的全列，至少列前 3 點
            gaps.sort(key=lambda g: -g["gap"])
            pts = [g for g in gaps if g["gap"] >= 3] or gaps[:3]
            diverge = {"spread": spread, "points": pts}
    excluded = [k for k in ids if reviews[k]["total"] is None]

    consensus = {}
    for iid, meta in cfg["items"].items():
        sts = [reviews[k]["items"][iid]["status"] for k in ids]
        scored = [FACTOR[s] for s in sts if s in FACTOR]
        if not scored:
            status, level = "na", None
        else:
            level = sum(scored) / len(scored)
            status = "met" if level >= 0.75 else ("partial" if level >= 0.25 else "unmet")
        n_unmet = sum(1 for s in sts if s == "unmet")
        consensus[iid] = {"status": status, "level": level, "votes": dict(zip(ids, sts)),
                          "fatal_gap": meta["fatal"] and (status == "unmet" or n_unmet >= 2)}
    fatal = [i for i, c in consensus.items() if c["fatal_gap"]]
    return {"total": total, "reviewer_totals": totals, "point_avg": point_avg, "divergence": diverge,
            "consensus": consensus, "fatal_gaps": fatal, "excluded": excluded}


# ---------------------------------------------------------------- 修改建議後處理
def finalize_revisions(rev: dict, panel: dict, cfg: dict, norm_text: str) -> dict:
    items = cfg["items"]
    fatal = set(panel["fatal_gaps"])
    if rev.get("prediction") not in ("通過", "邊緣", "不通過"):
        rev["prediction"] = "未判定"
    rev["revisions"] = [r for r in rev.get("revisions") or [] if isinstance(r, dict) and r.get("priority")]
    for r in rev["revisions"]:
        for k in ("item_ids", "item_label", "quote", "problem", "action", "example", "linked", "effort"):
            r.setdefault(k, [] if k == "item_ids" else "")
        r.setdefault("page", 0)
        r["item_ids"] = [i for i in r.get("item_ids", []) if i in items]
        if fatal & set(r["item_ids"]) and r["priority"] != "致命":
            r["priority_note"] = f"含 ★ 致命缺口，由「{r['priority']}」調為「致命」"
            r["priority"] = "致命"
        r["quote_verified"] = verify_quote(r.get("quote", ""), norm_text)
    rev["revisions"] = sorted(rev.get("revisions", []), key=lambda r: PRIORITY_ORDER.get(r["priority"], 3))
    covered = {i for r in rev["revisions"] for i in r["item_ids"]}
    needing = [i for i, c in panel["consensus"].items() if c["status"] in ("partial", "unmet") or c["fatal_gap"]]
    rev["uncovered_items"] = [i for i in needing if i not in covered]
    rev["keep"] = (rev.get("keep") or [])[:3]
    # 機器人語氣自檢
    texts = [("總評", rev.get("summary", ""))] + [(f"建議 {k + 1}", " ".join([r.get("problem", ""), r.get("example", "")]))
                                                 for k, r in enumerate(rev["revisions"])]
    tone = []
    for where, t in texts:
        for h in tone_hits(t, self_filter=False):
            # 機器人自己的文字常描述偏差（「…造成的干擾」）或用「首次調劑」等術語，這些不是自誇
            if "[需作者補" in h["context"] or h["category"] in SELF_SKIP_CAT or h["word"] in SELF_SKIP_WORD:
                continue
            tone.append({"where": where, **h})
    rev["self_tone"] = tone
    return rev


def novelty_check(nov: dict, search: dict) -> dict:
    recs = search.get("records", {})
    if nov.get("verdict") not in ("red", "yellow", "green", "unknown"):
        nov["verdict"] = "unknown"
    nov["closest"] = [c for c in nov.get("closest", []) if c["pmid"] in recs]
    nov["missing_key_refs"] = [m for m in nov.get("missing_key_refs", []) if m["pmid"] in recs]
    for c in nov["closest"]:
        c["record"] = recs[c["pmid"]]
    for m in nov["missing_key_refs"]:
        m["record"] = recs[m["pmid"]]
    return nov
