"""離線煙霧測試（不連網、不呼叫模型）。執行：python tests/smoke_test.py"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SYN = ROOT / "examples" / "synthetic"

from reviewer import aggregate as ag, hard_checks as hc, novelty as nv, parse, predlog, stages  # noqa: E402
from reviewer.offline import OfflineBackend  # noqa: E402
from reviewer.pipeline import run  # noqa: E402

fails: list[str] = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


cfg = stages.load_config()

print("1. 設定與硬性檢查")
check(len(cfg["items"]) == 30 and len(cfg["checklist"]["points"]) == 10, "十大重點 10 點、30 個細項")
check(all(sum(i["weight"] for i in p["items"]) == 10 for p in cfg["checklist"]["points"]), "每點細項權重加總為 10")
check(sorted(i for i, m in cfg["items"].items() if m["fatal"]) == ["2a", "2b", "3b", "4a", "4b"], "★ 致命細項與規格相同")
check([r["id"] for r in cfg["reviewers"]] == ["A", "B", "C", "D"] and cfg["divergence_points"] == 5, "四位委員、分歧門檻 5 分")
p = parse.load(SYN / "synthetic_flawed.pdf")
with tempfile.TemporaryDirectory() as tmp:
    r = hc.run([p.path], p.full_text, p.pages, start_year=2027, out_dir=Path(tmp))
    ids = {i["id"]: i for i in r["items"]}
    check(ids["grayscale"]["status"] == "warn" and list((Path(tmp) / "gray_pages").glob("*.png")), "黑白列印警示＋灰階預覽圖")
    check(ids["pages"]["status"] == "warn", "頁數未用滿提醒（低於 90%）")
    check(ids["references"]["status"] == "info" and "%" in ids["references"]["detail"], "近五年文獻只報告數值")
    check(ids["years"]["status"] == "warn" and "前置作業" in ids["years"]["detail"], "第一年只有前置作業")
check(len(hc.tone_hits("本研究首創此方法，將大幅改善照護。", self_filter=True)) == 2, "語氣用詞偵測（首創、大幅改善）")
check(hc.tone_hits("A 藥物導致低血糖。", self_filter=True) == [], "因果用語只抓描述本研究的句子")
pages = ["第一年（2027）完成 IRB。我們預計 2025 年發表論文成果完成。", "已設定格式: 標楷體"]
d = hc.check_dates(pages, 2027)
check(d["status"] == "warn" and any(x["year"] == 2025 for x in d["issues"]), "日期一致：成果年份早於起始年")
check(hc.check_track_changes(pages)["status"] == "warn", "追蹤修訂殘留")

print("2. 分數換算、共識、分歧")
def fake_review(status_of, judge="adequate", rec="邊緣"):
    return {"items": [{"id": i, "status": status_of(i), "page": 1, "quote": "", "note": ""} for i in cfg["items"]],
            "points": [{"no": n, "judgement": judge, "comment": ""} for n in range(1, 11)],
            "strengths": ["a", "b", "c", "d"], "weaknesses": ["x"], "recommend": rec}
norm = ag.norm(p.all_text)
allmet = ag.score_reviewer(fake_review(lambda i: "met"), cfg, norm)
check(allmet["total"] == 100.0 and allmet["points"][1] == 10.0, "全部達成 = 100 分")
half = ag.score_reviewer(fake_review(lambda i: "partial"), cfg, norm)
check(half["total"] == 50.0, "全部部分 = 50 分")
na10 = ag.score_reviewer(fake_review(lambda i: "na" if i.startswith("10") else "met"), cfg, norm)
check(na10["points"][10] is None and na10["total"] == 100.0, "經費全無資料 → 第 10 點為空、不拉低總分")
mix = ag.score_reviewer(fake_review(lambda i: {"1a": "unmet", "1b": "partial"}.get(i, "met")), cfg, norm)
check(mix["points"][1] == 5.5, "細項加權：1a 未達(3)、1b 部分(3)、1c 達成(4) = 5.5")
check(len(allmet["strengths"]) == 3, "優點最多 3 個")
strong_low = ag.score_reviewer(fake_review(lambda i: "unmet", judge="strong", rec="推薦"), cfg, norm)
check(any("強項" in f for f in strong_low["flags"]) and any("推薦" in f for f in strong_low["flags"]),
      "評語與分數不一致會標記")
reviews = {"A": allmet, "B": half, "C": mix, "D": ag.score_reviewer(fake_review(lambda i: "unmet" if i == "2a" else "met"), cfg, norm)}
panel = ag.combine(reviews, cfg)
check(panel["divergence"] and panel["divergence"]["spread"] == 50.0, "分歧以「分」計（100−50＝50 分）")
check(panel["consensus"]["1a"]["status"] == "met" or panel["consensus"]["1a"]["level"] is not None, "共識有計算")
r2 = {"A": ag.score_reviewer(fake_review(lambda i: "unmet" if i == "3b" else "met"), cfg, norm)}
r2["B"] = r2["A"]
p2 = ag.combine(r2, cfg)
check(p2["fatal_gaps"] == ["3b"] and p2["divergence"] is None, "致命缺口：3b 共識未達；分數相同無分歧")
small = {"A": allmet, "B": ag.score_reviewer(fake_review(lambda i: "partial" if i in ("1a", "2a", "5a") else "met"), cfg, norm)}
ps = ag.combine(small, cfg)
check(ps["divergence"] and ps["divergence"]["points"], "小幅分歧（各點差 < 3）仍列出分歧點")
blankrev = ag.score_reviewer({"items": [], "points": [], "recommend": None}, cfg, norm)
check(blankrev["total"] is None and blankrev["recommend"] == "未判定" and any("不計入" in f for f in blankrev["flags"]),
      "模型漏填：沒有總分、推薦標「未判定」並提醒")
check(ag.combine({"A": allmet, "B": blankrev}, cfg)["excluded"] == ["B"], "沒有總分的委員列為未計入")
from reviewer.backends_alt import conform  # noqa: E402
c = conform({}, stages.reviewer_schema(["1a"]))
check(c["recommend"] is None, "缺漏的推薦不再被補成「推薦」")
check(conform({}, stages.NOVELTY_SCHEMA)["verdict"] == "unknown", "缺漏的新穎性判定補成「無法判斷」而非 red")

print("3. 修改建議後處理與語氣自檢")
rev = {"summary": "本計畫首創此設計。", "keep": [{"text": "k", "page": 1}] * 5,
       "revisions": [{"priority": "小修", "item_ids": ["3b", "zz"], "item_label": "③", "page": 1, "quote": "",
                      "problem": "p", "action": "補", "example": "[需作者補：首創的依據]", "linked": "", "effort": "小"},
                     {"priority": "重要", "item_ids": ["1a"], "item_label": "①", "page": 1, "quote": "", "problem": "",
                      "action": "改寫", "example": "", "linked": "", "effort": "小"}],
       "need_from_author": [], "prediction": "邊緣", "prediction_reason": ""}
out = ag.finalize_revisions(rev, p2, cfg, norm)
check(out["revisions"][0]["priority"] == "致命" and "priority_note" in out["revisions"][0], "含致命細項的建議升為「致命」並排第一")
check(out["revisions"][0]["item_ids"] == ["3b"], "不存在的細項 id 被剔除")
check(len(out["keep"]) == 3, "保留優點最多 3 個")
check(any(t["where"] == "總評" and t["word"] == "首創" for t in out["self_tone"]), "機器人自己的「首創」被標記")
check(not any("需作者補" in t["context"] for t in out["self_tone"]), "[需作者補：…] 內的字不算語氣問題")
check(ag.verify_quote("第一年：申請資料庫、申請 IRB、文獻回顧", norm) is True and
      ag.verify_quote("第一年完成十萬人隨機試驗並取得專利", norm) is False, "引用逐字核對")

print("4. PubMed（假網路）")
q = nv.build_queries({"P": ["older adults"], "E": ["SGLT2 inhibitor"], "O": ["fall"], "D": ["cohort"], "C": []})
check(list(q)[:3] == ["嚴格 P+E+O+D", "中等 P+E+O", "寬鬆 E+O"] and "含對照 E+C+O" not in q, "分層檢索式")
check(nv.build_queries({"P": ["x"]}) == {}, "概念不足時不檢索")
rec = {"pmid": "1", "doi": "10.1/abc", "first_author": "Smith", "year": "2020"}
check(nv.is_cited(rec, "smith j, et al. 2020") and not nv.is_cited(rec, "lee 2020"), "是否已被計畫書引用")
orig = nv._get
def fake_get(endpoint, params):
    if endpoint.startswith("esearch"):
        return json.dumps({"esearchresult": {"idlist": ["11", "22"], "count": "2"}}).encode()
    return (b"<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>11</PMID><Article><ArticleTitle>T</ArticleTitle>"
            b"<Journal><ISOAbbreviation>J</ISOAbbreviation><JournalIssue><PubDate><Year>2024</Year></PubDate></JournalIssue>"
            b"</Journal><AuthorList><Author><LastName>Smith</LastName></Author></AuthorList></Article></MedlineCitation>"
            b"</PubmedArticle></PubmedArticleSet>")
nv._get = fake_get
res = nv.search({"P": ["a"], "E": ["b"], "O": ["c"], "D": ["d"]}, "smith 2024", log=lambda *a: None)
check(res["error"] is None and res["records"]["11"]["cited_in_proposal"] is True, "檢索＋引用比對")
def boom(*a, **k):
    raise OSError("network down")
nv._get = boom
res2 = nv.search({"E": ["b"], "O": ["c"]}, "", log=lambda *a: None)
check(res2["error"] and "失敗" in res2["error"], "網路失敗不當機，回傳錯誤")
nv._get = orig

print("5. 端到端（離線後端）")
with tempfile.TemporaryDirectory() as tmp:
    res = run([SYN / "synthetic_flawed.pdf"], OfflineBackend(), Path(tmp) / "a", start_year=2027, log=lambda *a: None)
    html = Path(res["_paths"]["html"]).read_text(encoding="utf-8")
    check("{{" not in html and "{%" not in html and "�" not in html, "報告沒有殘留模板語法或亂碼")
    for sec in ["修改建議", "架構對應矩陣", "十大重點評分", "四位委員意見", "新穎性檢索", "自動硬性檢查", "需作者補充"]:
        check(sec in html, f"報告含「{sec}」")
    check(set(res["reviews"]) == {"A", "B", "C", "D"} and res["panel"]["total"] is not None, "四位委員都有分數")
    check(res["novelty_search"]["error"] and "離線" in res["novelty_search"]["error"], "離線模式不送 NCBI")
    from reviewer.report import rerender
    check(rerender(Path(res["_paths"]["json"])).exists(), "從 review.json 重產報告")
    try:
        predlog.append(res, Path(tmp) / "x" / "prediction_log.csv", "測試")
        check(False, "離線結果不能寫進預測紀錄")
    except ValueError:
        check(True, "離線結果不能寫進預測紀錄")
    log = predlog.append({**res, "backend": "claude-cli"}, Path(tmp) / "new_dir" / "prediction_log.csv", "測試")
    rows = log.read_text(encoding="utf-8-sig").splitlines()
    check(rows[0].startswith("計畫簡稱,主持人") and "（遮蔽）" in rows[1], "預測紀錄：欄位同同事格式、主持人遮蔽、資料夾自動建立")
    res_d = run([SYN / "synthetic_improved.docx"], OfflineBackend(), Path(tmp) / "b", log=lambda *a: None)
    check(res_d["hard_checks"]["pdf_mode"] is False, "DOCX：頁面類檢查略過")
    blank = Path(tmp) / "blank.pdf"
    import fitz
    dd = fitz.open(); dd.new_page(); dd.save(blank); dd.close()
    try:
        run([blank], OfflineBackend(), Path(tmp) / "c", log=lambda *a: None)
        check(False, "空白 PDF 應被擋下")
    except ValueError:
        check(True, "空白 PDF 被擋下，不送模型")

print("6. 額外功能（同事腳本）")
import subprocess  # noqa: E402
with tempfile.TemporaryDirectory() as tmp:
    g = subprocess.run([sys.executable, "-m", "reviewer", "gantt", str(ROOT / "extras" / "plan_example.yaml"),
                        "--out", str(Path(tmp) / "g")], cwd=ROOT, capture_output=True)
    check(g.returncode == 0 and (Path(tmp) / "g" / "gantt.xlsx").exists(), "甘特圖 xlsx")
    f = subprocess.run([sys.executable, "-m", "reviewer", "figures", str(ROOT / "extras" / "figure_HTK.yaml"),
                        "--out", str(Path(tmp) / "f.pptx")], cwd=ROOT, capture_output=True)
    check(f.returncode == 0 and (Path(tmp) / "f.pptx").exists(), "架構圖 pptx")

print()
if fails:
    print(f"失敗 {len(fails)} 項")
    sys.exit(1)
print("全部通過")
