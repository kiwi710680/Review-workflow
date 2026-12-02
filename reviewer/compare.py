"""比較兩次以上的審查結果（review.json），量化改動有沒有讓審查變差。

用法：python -m reviewer compare 基準1/review.json 基準2/review.json 新版/review.json
- 只給兩份：列出兩份的差異（例如改稿前後）。
- 給三份以上：前面是基準、最後一份是新版。先算基準彼此的差異（重跑本來就有的變動），
  再看新版跟每份基準的差異有沒有超出這個範圍，逐項判定「通過／注意」。

指標（全部由程式計算，不呼叫模型）：
1. 細項判定一致率：四位委員 × 全部細項，兩次判定相同的比例。
2. 共識一致率：四位平均後的共識狀態相同的比例。
3. ★ 致命缺口：兩次的組合與 Jaccard 相似度。
4. 分數：四位平均總分差、各重點平均分差的最大值。
5. 引用逐字核對通過率（委員引用找得到原文的比例）。
6. 修改建議：沒涵蓋的需修改細項數、建議條數。
7. 新穎性：判定是否相同、最相近研究 PMID 的 Jaccard。
"""
from __future__ import annotations

import json
import statistics
from itertools import combinations
from pathlib import Path


def load(path: str | Path) -> dict:
    p = Path(path)
    if p.is_dir():
        p = p / "review.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(d, dict) or not {"panel", "reviews", "revision", "novelty"} <= set(d):
        raise ValueError(f"{p} 不是審查結果（review.json）")
    d["_name"] = p.parent.name
    return d


def _jaccard(a: set, b: set) -> float:
    return 1.0 if not a and not b else len(a & b) / len(a | b)


def stats(r: dict) -> dict:
    """單份結果的摘要數字。"""
    quotes = [it.get("quote_verified") for rv in r["reviews"].values() for it in rv["items"].values()]
    checked = [q for q in quotes if q is not None]
    usage = r.get("usage") or []
    return {
        "total": r["panel"]["total"],
        "fatal": sorted(r["panel"]["fatal_gaps"]),
        "prediction": r["revision"].get("prediction"),
        "quote_ok": round(sum(checked) / len(checked), 3) if checked else None,
        "uncovered": len(r["revision"].get("uncovered_items") or []),
        "n_revisions": len(r["revision"].get("revisions") or []),
        "novelty": r["novelty"].get("verdict"),
        "not_recommend": sum(1 for v in r["reviews"].values() if v.get("recommend") == "不推薦"),
        "recommend": "／".join(v.get("recommend") or "—" for v in r["reviews"].values()),
        "elapsed": r.get("elapsed_seconds"),
        "output_tokens": sum(u.get("output_tokens") or 0 for u in usage),
    }


def pair(a: dict, b: dict) -> dict:
    """兩份結果的差異。"""
    same = n = 0
    for k in set(a["reviews"]) & set(b["reviews"]):
        ia, ib = a["reviews"][k]["items"], b["reviews"][k]["items"]
        for iid in set(ia) & set(ib):
            n += 1
            same += ia[iid]["status"] == ib[iid]["status"]
    ca, cb = a["panel"]["consensus"], b["panel"]["consensus"]
    common = set(ca) & set(cb)
    cons = sum(ca[i]["status"] == cb[i]["status"] for i in common) / len(common) if common else None
    pa, pb = a["panel"]["point_avg"], b["panel"]["point_avg"]
    pdiff = [abs(pa[k] - pb[k]) for k in set(pa) & set(pb) if pa[k] is not None and pb[k] is not None]
    na = {c.get("pmid") for c in a["novelty"].get("closest") or [] if isinstance(c, dict) and c.get("pmid")}
    nb = {c.get("pmid") for c in b["novelty"].get("closest") or [] if isinstance(c, dict) and c.get("pmid")}
    return {
        "item_agree": round(same / n, 3) if n else None,
        "consensus_agree": round(cons, 3) if cons is not None else None,
        "fatal_jaccard": round(_jaccard(set(a["panel"]["fatal_gaps"]), set(b["panel"]["fatal_gaps"])), 3),
        "total_diff": round(abs((a["panel"]["total"] or 0) - (b["panel"]["total"] or 0)), 1),
        "max_point_diff": round(max(pdiff), 1) if pdiff else None,
        "novelty_same": a["novelty"].get("verdict") == b["novelty"].get("verdict"),
        "closest_jaccard": round(_jaccard(na, nb), 3) if (na or nb) else None,
    }


def judge(bases: list[dict], cand: dict) -> list[dict]:
    """新版跟基準比較。容許範圍＝基準彼此的差異再放寬一點（基準只有兩三份，變動估計很粗）。"""
    noise = [pair(x, y) for x, y in combinations(bases, 2)]
    vs = [pair(b, cand) for b in bases]
    sb = [stats(b) for b in bases]
    sc = stats(cand)

    def mean(rows, k):
        v = [r[k] for r in rows if r[k] is not None]
        return round(statistics.mean(v), 3) if v else None

    out = []

    def add(name, base_v, cand_v, ok, rule):
        out.append({"metric": name, "baseline": base_v, "candidate": cand_v, "pass": ok, "rule": rule})

    for k, label in (("item_agree", "細項判定一致率"), ("consensus_agree", "共識一致率")):
        nb, nc = mean(noise, k), mean(vs, k)
        add(label, nb, nc, nb is None or nc is None or nc >= nb - 0.10, "新版對基準 ≥ 基準彼此 − 10 個百分點")
    nb, nc = mean(noise, "total_diff"), mean(vs, "total_diff")
    add("總分差（分）", nb, nc, nc <= max(1.5 * nb, 3.0), "新版對基準 ≤ max(1.5 × 基準彼此, 3 分)")
    nb, nc = mean(noise, "max_point_diff"), mean(vs, "max_point_diff")
    add("單一重點最大差（分）", nb, nc, nb is None or nc is None or nc <= max(1.5 * nb, 1.5),
        "新版對基準 ≤ max(1.5 × 基準彼此, 1.5 分)")
    stable = set.intersection(*(set(b["panel"]["fatal_gaps"]) for b in bases))
    lost = sorted(stable - set(cand["panel"]["fatal_gaps"]))
    add("★ 致命缺口", "、".join(sorted(stable)) or "無（基準共同）", "、".join(sc["fatal"]) or "無",
        not lost, "基準每次都抓到的致命缺口，新版不能漏" + (f"（漏了 {'、'.join(lost)}）" if lost else ""))
    qb = [s["quote_ok"] for s in sb if s["quote_ok"] is not None]
    add("引用核對通過率", min(qb) if qb else None, sc["quote_ok"],
        not qb or sc["quote_ok"] is None or sc["quote_ok"] >= min(qb) - 0.05, "≥ 基準最低值 − 5 個百分點")
    ub = max(s["uncovered"] for s in sb)
    add("修改建議沒涵蓋的細項數", ub, sc["uncovered"], sc["uncovered"] <= ub + 1, "≤ 基準最多值 + 1")
    nr = [s["not_recommend"] for s in sb]
    add("委員「不推薦」人數", "～".join(map(str, sorted({min(nr), max(nr)}))), sc["not_recommend"],
        min(nr) - 1 <= sc["not_recommend"] <= max(nr) + 1, "在基準範圍 ±1 人內（委員整體建議沒有一致偏移）")
    preds = {s["prediction"] for s in sb}
    add("預測", "、".join(sorted(p for p in preds if p)), sc["prediction"], sc["prediction"] in preds,
        "與任一份基準相同")
    nb, nc = mean(noise, "closest_jaccard"), mean(vs, "closest_jaccard")
    add("新穎性最相近研究重疊", nb, nc, nb is None or nc is None or nc >= nb - 0.25,
        "新版對基準 ≥ 基準彼此 − 0.25")
    return out


def report(paths: list[str]) -> tuple[str, bool]:
    if len(paths) < 2:
        raise ValueError("至少要兩份結果")
    runs = [load(p) for p in paths]
    lines = ["## 各次結果"]
    lines.append("| 結果 | 總分 | ★ 致命 | 預測 | 委員建議 | 引用通過 | 未涵蓋 | 建議數 | 新穎性 | 秒數 | 輸出 token |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in runs:
        s = stats(r)
        lines.append(f"| {r['_name']} | {s['total']} | {'、'.join(s['fatal']) or '無'} | {s['prediction']} | "
                     f"{s['recommend']} | {s['quote_ok']} | {s['uncovered']} | {s['n_revisions']} | {s['novelty']} | {s['elapsed']} | "
                     f"{s['output_tokens']} |")
    lines += ["", "## 兩兩比較", "| A | B | 細項一致 | 共識一致 | 致命 Jaccard | 總分差 | 重點最大差 | 新穎性同 | 文獻重疊 |",
              "|---|---|---|---|---|---|---|---|---|"]
    for x, y in combinations(runs, 2):
        p = pair(x, y)
        lines.append(f"| {x['_name']} | {y['_name']} | {p['item_agree']} | {p['consensus_agree']} | "
                     f"{p['fatal_jaccard']} | {p['total_diff']} | {p['max_point_diff']} | "
                     f"{'是' if p['novelty_same'] else '否'} | {p['closest_jaccard']} |")
    ok = True
    if len(runs) >= 3:
        rows = judge(runs[:-1], runs[-1])
        ok = all(r["pass"] for r in rows)
        lines += ["", f"## 判定：新版 {runs[-1]['_name']} 對基準 {'、'.join(r['_name'] for r in runs[:-1])}",
                  "| 指標 | 基準 | 新版 | 結果 | 規則 |", "|---|---|---|---|---|"]
        for r in rows:
            lines.append(f"| {r['metric']} | {r['baseline']} | {r['candidate']} | {'通過' if r['pass'] else '注意'} | "
                         f"{r['rule']} |")
        lines.append("")
        lines.append("全部通過" if ok else "有指標超出基準變動範圍，請人工檢查該項。")
    return "\n".join(lines), ok
