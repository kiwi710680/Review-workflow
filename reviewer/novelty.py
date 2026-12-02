"""2.1 新穎性檢索（PubMed）。

來源：同事 nstc-proposal-review/scripts/pubmed_search.py 的分層檢索與「是否已被引用」比對，改成：
- PECO 概念由結構萃取步驟的模型產生（不必手寫 YAML，也可用 --concepts 手動給）；
- 只用 Python 標準函式庫連 NCBI（不需 requests）；修正 `k in "PECOD"` 的字串比對；
- 單一檢索層失敗不影響其他層；網路完全失敗時回傳 error，不中斷審查。
只送關鍵字到 PubMed，不送計畫書全文。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
TOOL = "nstc-proposal-review"
ASIA = '(Taiwan[tiab] OR Asia*[tiab] OR Japan*[tiab] OR Korea*[tiab] OR China[tiab] OR Chinese[tiab] OR "Hong Kong"[tiab])'
REVIEW = '(systematic[sb] OR meta-analysis[pt] OR review[pt])'
KEYS = ("P", "E", "C", "O", "D")


def _get(endpoint: str, params: dict) -> bytes:
    params = {**params, "tool": TOOL}
    if os.environ.get("NCBI_API_KEY"):
        params["api_key"] = os.environ["NCBI_API_KEY"]
    url = BASE + endpoint + "?" + urllib.parse.urlencode(params)
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                data = r.read()
            time.sleep(0.12 if os.environ.get("NCBI_API_KEY") else 0.4)
            return data
        except Exception as e:  # 429／暫時性錯誤：重試
            last = e
            time.sleep(2 * (attempt + 1))
    raise last


def block(terms: list[str]) -> str:
    parts = []
    for t in terms:
        t = t.strip()
        if not t:
            continue
        if t.lower().endswith("[mesh]"):
            parts.append(f'"{t[:-6].strip()}"[MeSH Terms]')
        else:
            parts.append(f'"{t}"[tiab]' if " " in t else f"{t}[tiab]")
    return "(" + " OR ".join(parts) + ")" if parts else ""


def build_queries(c: dict) -> dict[str, str]:
    b = {k: block(c.get(k) or []) for k in KEYS}
    b = {k: v for k, v in b.items() if v}
    q: dict[str, str] = {}
    if all(k in b for k in "PEOD"):
        q["嚴格 P+E+O+D"] = " AND ".join([b["P"], b["E"], b["O"], b["D"]])
    if all(k in b for k in "PEO"):
        q["中等 P+E+O"] = " AND ".join([b["P"], b["E"], b["O"]])
    if all(k in b for k in "EO"):
        q["寬鬆 E+O"] = " AND ".join([b["E"], b["O"]])
    if "C" in b and all(k in b for k in "EO"):
        q["含對照 E+C+O"] = " AND ".join([b["E"], b["C"], b["O"]])
    base = q.get("中等 P+E+O") or q.get("寬鬆 E+O")
    if base:
        q["回顧與統合分析"] = f"{base} AND {REVIEW}"
        q["亞洲族群"] = f"{base} AND {ASIA}"
    return q


def esearch(term: str, n: int) -> tuple[int, list[str]]:
    j = json.loads(_get("esearch.fcgi", {"db": "pubmed", "term": term, "retmax": n,
                                         "sort": "relevance", "retmode": "json"}))["esearchresult"]
    return int(j.get("count", 0) or 0), j.get("idlist", [])


def efetch(pmids: list[str]) -> dict[str, dict]:
    if not pmids:
        return {}
    root = ET.fromstring(_get("efetch.fcgi", {"db": "pubmed", "id": ",".join(pmids), "retmode": "xml"}))
    out = {}
    for art in root.findall(".//PubmedArticle"):
        pmid = art.findtext(".//PMID")
        t = art.find(".//ArticleTitle")
        title = "".join(t.itertext()) if t is not None else ""
        abst = " ".join("".join(a.itertext()) for a in art.findall(".//Abstract/AbstractText"))
        year = art.findtext(".//JournalIssue/PubDate/Year") or (art.findtext(".//JournalIssue/PubDate/MedlineDate") or "")[:4]
        journal = art.findtext(".//Journal/ISOAbbreviation") or art.findtext(".//Journal/Title") or ""
        a1 = art.find(".//AuthorList/Author")
        first = (a1.findtext("LastName") or a1.findtext("CollectiveName") or "") if a1 is not None else ""
        doi = next((a.text or "" for a in art.findall(".//ArticleIdList/ArticleId") if a.get("IdType") == "doi"), "")
        out[pmid] = {"pmid": pmid, "title": title, "year": year, "journal": journal, "first_author": first,
                     "doi": doi, "pub_types": [p.text for p in art.findall(".//PublicationType")],
                     "abstract": abst, "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"}
    return out


def is_cited(rec: dict, refs_lower: str) -> bool:
    if rec["doi"] and rec["doi"].lower() in refs_lower:
        return True
    if rec["pmid"] and rec["pmid"] in refs_lower:
        return True
    a, y = rec["first_author"].lower(), rec["year"]
    if a and y:
        return bool(re.search(re.escape(a) + r".{0,250}" + re.escape(y), refs_lower, re.S))
    return False


def search(concepts: dict, references_text: str, n: int = 20, log=print) -> dict:
    """回傳 {concepts, tiers[{tier, query, count, pmids, error}], records{pmid: …}, missing_key, error}。"""
    queries = build_queries(concepts)
    if not queries:
        return {"concepts": concepts, "tiers": [], "records": {}, "missing_key": [],
                "error": "PECO 概念不足（至少需要 E 與 O），無法組成檢索式。"}
    tiers, all_ids = [], []

    def one(item):
        name, q = item
        try:
            count, ids = esearch(q, n)
            return {"tier": name, "query": q, "count": count, "pmids": ids}
        except Exception as e:
            return {"tier": name, "query": q, "count": None, "pmids": [], "error": str(e)}

    # 有 NCBI_API_KEY（每秒 10 次）才同時查 3 層；沒有金鑰（每秒 3 次）維持逐層查。結果順序不變。
    if os.environ.get("NCBI_API_KEY"):
        with ThreadPoolExecutor(max_workers=3) as ex:
            tiers = list(ex.map(one, queries.items()))
    else:
        tiers = [one(it) for it in queries.items()]
    for t in tiers:
        all_ids += [i for i in t["pmids"] if i not in all_ids]
    if all(t.get("error") for t in tiers):
        log("  PubMed 連線失敗")
        return {"concepts": concepts, "tiers": tiers, "records": {}, "missing_key": [],
                "error": "PubMed 連線失敗：" + tiers[0]["error"]}
    recs: dict[str, dict] = {}
    for k in range(0, len(all_ids), 100):
        try:
            recs.update(efetch(all_ids[k:k + 100]))
        except Exception as e:
            log(f"  PubMed 摘要下載部分失敗：{e}")
    refs = (references_text or "").lower()
    for r in recs.values():
        r["cited_in_proposal"] = is_cited(r, refs) if refs else None
    top = []
    for t in tiers[:2]:  # 嚴格與中等層前 5 篇
        top += [p for p in t["pmids"][:5] if p not in top]
    missing = [p for p in top if p in recs and recs[p].get("cited_in_proposal") is False]
    log(f"  PubMed：{len(tiers)} 層檢索，" + "、".join(f"{t['tier']} {t['count']}" for t in tiers))
    return {"concepts": concepts, "tiers": tiers, "records": recs, "missing_key": missing, "error": None}


def closest_for_model(result: dict, k: int = 12, abstract_chars: int = 1500) -> str:
    """嚴格與中等層的前幾篇（含摘要），給模型做新穎性矩陣。"""
    order = []
    for t in result.get("tiers", [])[:3]:
        order += [p for p in t["pmids"][:6] if p not in order]
    recs = result.get("records", {})
    lines = []
    for i, p in enumerate([p for p in order if p in recs][:k], 1):
        r = recs[p]
        cited = {True: "計畫書已引用", False: "計畫書未引用", None: "未比對"}[r.get("cited_in_proposal")]
        ab = r["abstract"][:abstract_chars] + ("…" if len(r["abstract"]) > abstract_chars else "")
        lines.append(f"[{i}] PMID {p}｜{r['first_author']} {r['year']}｜{r['journal']}｜{cited}\n"
                     f"    標題：{r['title']}\n    摘要：{ab or '（無摘要）'}")
    return "\n".join(lines)
