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

print("6. 架構圖與工作選單")
from reviewer import figures as fg, tasks as tk  # noqa: E402
content = {"title": "T", "main_question": "Q", "footnote": "", "tracks": [{"key": "A", "name": "資料庫軌"},
           {"key": "B", "name": "RCT 軌"}],
           "matrix_rows": [{"track": "A", "label": f"Q{i}", "question": "q" * 60, "data": "", "method": "m",
                            "answer": "a", "limitation": "l"} for i in range(1, 4)] + [{"track": "Z", "label": "Q9",
                            "question": "q", "data": "d", "method": "m", "answer": "a", "limitation": "l"}],
           "integration": "整合", "feedback": "回饋",
           "swimlane": {"years": ["第一年", "第二年", "第三年"], "lanes": [{"track": "A", "cells": ["x"], "links": []}],
                        "outputs": ["o1"]},
           "convergence": {"inputs": [{"track": "A", "title": "t", "lines": ["l"]}], "output_title": "o",
                           "output_lines": [], "feedback": "f"},
           "pathway": {"applicable": False, "steps": [], "intervention_at": 9, "intervention_text": ""},
           "suggested_style": "A", "suggested_reason": ""}
yd = fg.to_template_yaml(content, "fallback")
check(len(yd["matrix"]["rows"][0]["cells"][0]) <= fg.MAX_BOX, "框內文字截到上限")
check(yd["matrix"]["rows"][0]["cells"][1] == fg.NEED, "空白欄位填 [需作者補]，不捏造")
check(yd["matrix"]["rows"][3]["track"] == "A", "不存在的研究軌改用第一條")
check(len(yd["swimlane"]["lanes"][0]["cells"]) == 3 and len(yd["swimlane"]["lanes"][0]["links"]) == 2,
      "泳道補齊為年數格、年數−1 個箭頭（同事版型的前提）")
check("pathway" not in yd, "不是機制研究就不產 D")
mx2 = {"aims": [{"label": f"Aim {i}", "cells": {"C3": {"text": "同一資料庫"}, "C4": {"text": "cohort"}}} for i in range(2)]}
best, why = fg.recommend({**content, "suggested_style": "C"}, mx2)
check(best == "C" and why["C"], "兩條研究軌、2 個 Aim → 推薦匯流型，附理由")
mx4 = {"aims": [{"label": f"Aim {i}", "cells": {"C3": {"text": f"資料{i}"}, "C4": {"text": "cohort"}}} for i in range(4)]}
best1, _ = fg.recommend({**content, "tracks": content["tracks"][:1], "swimlane": {"years": []},
                         "data_sources": ["健保資料庫", "院內病歷"]}, mx4)
check(best1 == "A", "單一研究軌、4 個子問題、2 種資料 → 推薦矩陣型")
_, why1 = fg.recommend({**content, "data_sources": ["健保資料庫", "健保資料庫 "]}, mx4)
check(not any("資料來源" in w for w in why1["A"]), "同一個資料來源不重複計算")
fn = fg._footnote("A：甲；" * 60)
check(len(fn) <= 220 and fn.endswith("甲"), "註腳在分號處截斷")
with tempfile.TemporaryDirectory() as tmp:
    drawn = fg.draw(yd, ["C", "A", "B", "D"], Path(tmp) / "x.pptx")
    from pptx import Presentation
    check(drawn == ["C", "A", "B"] and len(Presentation(str(Path(tmp) / "x.pptx")).slides) == 3,
          "依推薦順序畫出有內容的版型（推薦在第 1 頁）")
    pr = fg.prompt_for("A", yd, cfg["checklist"]["never_list"])
    check(all(h in pr for h in ["## 美學", "## 參考", "## 意圖", "## 護欄"]), "四段式 prompt 四段齊全")
    s = tk.run_tasks([SYN / "synthetic_flawed.pdf"], {"review", "figures", "gantt"}, OfflineBackend(),
                     Path(tmp) / "run", log=lambda *a: None)
    ov = Path(s["_overview"]).read_text(encoding="utf-8")
    check(s["tasks"] == ["review", "figures"] and s["pending"] == ["gantt"], "選了開發中的功能會略過並註明")
    check("審查報告.html" in ov and "architecture.pptx" in ov and "{{" not in ov, "成果總覽連到審查報告與架構圖")
    check((Path(tmp) / "run" / "架構圖" / "figure.yaml").exists() and (Path(tmp) / "run" / "analysis.json").exists(),
          "產出 figure.yaml 與 analysis.json")
    try:
        tk.run_tasks([SYN / "synthetic_flawed.pdf"], {"drafts"}, OfflineBackend(), Path(tmp) / "r2", log=lambda *a: None)
        check(False, "只選開發中功能應提示")
    except ValueError:
        check(True, "只選開發中功能會提示，不執行")

print("6b. 架構圖：驗收提出的邊界情況")
typical = {"tracks": [{"key": "A", "name": "健保"}, {"key": "B", "name": "RCT"}], "data_sources": ["健保", "RCT"],
           "swimlane": {"years": ["Y1", "Y2", "Y3"], "lanes": [{"track": "A", "cells": ["申請", "分析", "整合"],
                                                               "links": ["承接", "承接"]}]}, "pathway": {}}
check(fg.recommend(typical, mx4)[0] == "C", "資料庫＋RCT、3 個子問題、3 年 → 匯流型（不再被 A 或 B 蓋過）")
mech = {**typical, "tracks": typical["tracks"][:1], "pathway": {"applicable": True}}
mxm = {"aims": [{"label": "機制", "cells": {"C4": {"text": "檢測血清 S100β"}}}]}
check(fg.recommend(mech, mxm)[0] == "D", "機制研究、3 年 → 機制型")
check(fg.recommend({"pathway": {"applicable": True}}, {"aims": [{"label": "臨床路徑", "cells": {}}]})[0] != "D",
      "「臨床路徑」不會誤判成機制研究")
check(fg.recommend({"swimlane": {"years": ["Y1", "Y2"], "lanes": [{"cells": ["同", "同"]}]}}, {"aims": []})[1]["B"] == [],
      "各年工作相同時不加泳道分數")
dup = {"tracks": [{"key": "A", "name": "甲"}, {"key": "C", "name": "乙"}, {"key": "C", "name": "丙"}]}
dd = fg.to_template_yaml(dup, "t")
check(list(dd["tracks"]) == ["A", "C"] and dd["tracks"]["A"]["style"] == "solid" and len(fg.unique_tracks(dup)) == 2,
      "重複的研究軌代號只算一次，第一條維持實線")
bad_inputs = [
    {"tracks": None, "swimlane": None, "matrix_rows": [{}], "convergence": {"inputs": [{}]},
     "pathway": {"applicable": True, "steps": [{}, {}], "intervention_at": "two"}},
    {"tracks": [{"name": "沒有 key"}], "matrix_rows": [{"label": None}] * 9,
     "swimlane": {"years": ["一", "二", "三"], "lanes": [{"cells": ["a"], "links": ["亂填"]}] * 5}},
    {},
]
ok_all = True
with tempfile.TemporaryDirectory() as tmp:
    from pptx import Presentation
    from pptx.util import Emu
    for i, bi in enumerate(bad_inputs):
        try:
            yy = fg.to_template_yaml(bi, "t")
            yy.pop("_truncated", None)
            fg.draw(yy, list("ABCD"), Path(tmp) / f"b{i}.pptx")
        except Exception as e:  # noqa: BLE001
            ok_all = False
            print("     ", i, type(e).__name__, e)
    check(ok_all, "缺欄位、None、錯誤型別、過多列的模型輸出都不會讓畫圖當掉")
    big = {"tracks": [{"key": k, "name": k} for k in "ABC"],
           "matrix_rows": [{"track": "A", "label": f"Q{i}", **{k: "x" * 40 for k in fg.CELL_KEYS}} for i in range(9)],
           "swimlane": {"years": [f"Y{i}" for i in range(5)], "lanes": [{"track": "A", "cells": ["c"] * 5}] * 3,
                        "outputs": ["o"] * 5},
           "convergence": {"inputs": [{"track": "A", "title": "t", "lines": ["l"] * 3}] * 6, "output_title": "o",
                           "output_lines": ["l"] * 3, "feedback": "f"},
           "pathway": {"applicable": True, "steps": [{"level": "L", "text": "t", "measure": "m"}] * 6}}
    yb = fg.to_template_yaml(big, "t")
    check(len(yb.pop("_truncated")) == 3, "超過版面上限會截斷並註明（矩陣、泳道、匯流）")
    fg.draw(yb, list("ABCD"), Path(tmp) / "big.pptx")
    h = Presentation(str(Path(tmp) / "big.pptx")).slide_height
    over = [sh.name for sl in Presentation(str(Path(tmp) / "big.pptx")).slides for sh in sl.shapes
            if sh.top is not None and sh.top + sh.height > h + Emu(9144)]
    check(not over, f"版面上限內的最大內容都在投影片範圍內（超出：{len(over)} 個圖形）")
    for bad in ["XYZ", "E"]:
        try:
            fg.parse_choice(bad)
            check(False, f"版型字母「{bad}」應該報錯")
        except ValueError:
            check(True, f"不認得的版型「{bad}」會報錯")
    check(fg.parse_choice("") == "all", "沒填版型時預設全部")
    check(fg.parse_choice("ca") == "CA" and fg.parse_choice("recommended") == "recommended", "版型選擇大小寫皆可")
    edited = dict(yd)
    edited["swimlane"] = {"years": ["一", "二", "三", "四"], "lanes": [{"track": "Z", "cells": ["a"], "links": []}],
                          "outputs": []}
    yp = Path(tmp) / "figure.yaml"
    import yaml as _y
    yp.write_text(_y.safe_dump(edited, allow_unicode=True), encoding="utf-8")
    try:
        rr = fg.redraw(yp, Path(tmp) / "re.pptx", "BA")
        check(rr["drawn"] == ["B", "A"], "手改 figure.yaml（多加一年、研究軌代號亂改）仍可重畫")
    except Exception as e:  # noqa: BLE001
        check(False, f"手改 figure.yaml 重畫失敗：{e}")
    try:
        tk.run_tasks([SYN / "synthetic_flawed.pdf"], {"review", "foo"}, OfflineBackend(), Path(tmp) / "r3",
                     log=lambda *a: None)
        check(False, "不認得的功能應報錯")
    except ValueError:
        check(True, "不認得的功能（--do foo）在開始前就報錯")


def _all_required(sch):  # 嚴格 schema（Codex --output-schema）要求每個物件的屬性都列在 required
    if sch.get("type") == "object":
        return set(sch.get("properties", {})) == set(sch.get("required", [])) and all(
            _all_required(v) for v in sch["properties"].values())
    if sch.get("type") == "array":
        return _all_required(sch["items"])
    return True
check(all(_all_required(s) for s in [fg.FIGURE_SCHEMA, stages.EXTRACT_SCHEMA, stages.NOVELTY_SCHEMA,
                                     stages.REVISION_SCHEMA, stages.reviewer_schema(["1a"])]),
      "所有 schema 的屬性都列在 required（嚴格模式可用）")

print("7. 額外功能（同事腳本）")
import subprocess  # noqa: E402
with tempfile.TemporaryDirectory() as tmp:
    g = subprocess.run([sys.executable, "-m", "reviewer", "gantt", str(ROOT / "extras" / "plan_example.yaml"),
                        "--out", str(Path(tmp) / "g")], cwd=ROOT, capture_output=True)
    check(g.returncode == 0 and (Path(tmp) / "g" / "gantt.xlsx").exists(), "甘特圖 xlsx")
    f = subprocess.run([sys.executable, "-m", "reviewer", "figures", str(ROOT / "extras" / "figure_HTK.yaml"),
                        "--out", str(Path(tmp) / "f.pptx")], cwd=ROOT, capture_output=True)
    check(f.returncode == 0 and (Path(tmp) / "f.pptx").exists(), "架構圖 pptx")

print("8. v1.1.1 加速與品質工具")
import fitz  # noqa: E402

from reviewer import compare as cmpmod, pipeline as pl, report as rp  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    # 向量架構圖：方框＋箭頭要抓到；表格框線不能當成圖
    d = fitz.open()
    pg = d.new_page()
    for i in range(6):
        for j in range(4):
            pg.draw_rect(fitz.Rect(60 + i * 80, 80 + j * 60, 120 + i * 80, 120 + j * 60), color=(0, 0, 0),
                         fill=(0.9, 0.9, 1))
            pg.draw_line(fitz.Point(120 + i * 80, 100 + j * 60), fitz.Point(140 + i * 80, 100 + j * 60))
    pg2 = d.new_page()
    for i in range(8):
        for j in range(8):
            pg2.draw_rect(fitz.Rect(60 + i * 55, 100 + j * 20, 115 + i * 55, 120 + j * 20), color=(0, 0, 0))
            pg2.insert_text((63 + i * 55, 115 + j * 20), f"c{i}{j}", fontsize=8)
    vp = Path(tmp) / "vec.pdf"
    d.save(vp)
    with fitz.open(vp) as dd:
        check(parse.vector_figure(dd[0]) is not None, "向量架構圖（方框＋箭頭）會轉成圖片送給委員")
        check(parse.vector_figure(dd[1]) is None, "表格框線不會被當成架構圖")
    check(parse.vector_figure(fitz.open(SYN / "synthetic_flawed.pdf")[0]) is None, "只有點陣圖的頁面不會重複抓")
    with fitz.open(vp) as dd:
        dd[0].set_rotation(90)
        check(parse.vector_figure(dd[0]) is None, "旋轉頁不抓向量圖（避免裁錯）")
    figs = [parse.Figure(1, None, 100, 100), parse.Figure(2, None, 900, 900, vector=True),
            parse.Figure(3, None, 300, 300)]
    order = sorted(figs, key=lambda f: (f.vector, -f.width * f.height))
    check([f.page for f in order] == [3, 1, 2], "送圖順序：點陣圖依面積在前，向量圖裁切在後")

    # 固定工作資料夾：同時執行不會互相覆寫或當掉
    from concurrent.futures import ThreadPoolExecutor  # noqa: E402

    from reviewer import backends_alt as ba  # noqa: E402
    import base64, uuid  # noqa: E401,E402
    sysprompt = "測試 " + uuid.uuid4().hex
    blocks = [{"type": "image", "source": {"data": base64.b64encode(b"x" * 5000).decode()}}]

    def use(_):
        with ba.stable_workdir(sysprompt, blocks) as wd:
            return ba.save_images(blocks, Path(wd))[0]
    with ThreadPoolExecutor(max_workers=8) as ex:
        outs = list(ex.map(use, range(16)))
    wd = Path(outs[0]).parent
    check(len(set(outs)) == 1 and Path(outs[0]).read_bytes() == b"x" * 5000
          and (wd / "system.txt").read_text(encoding="utf-8") == sysprompt
          and not list(wd.glob("*.tmp")), "固定工作資料夾：16 個同時呼叫不當掉、內容正確、沒有殘留暫存檔")
    import shutil  # noqa: E402
    shutil.rmtree(wd, ignore_errors=True)

    # 只在要判圖的步驟送圖、每步思考深度
    class Rec(OfflineBackend):
        seen: list = []

        def complete_json(self, system, content, schema, meta=None, max_tokens=0):
            Rec.seen.append((meta["stage"], sum(b["type"] == "image" for b in content), meta.get("effort")))
            return super().complete_json(system, content, schema, meta, max_tokens)

    import os  # noqa: E402
    os.environ["NSTC_REVIEW_OPTS"] = json.dumps({"effort": {"novelty": "medium"}})
    an = pl.prepare([SYN / "synthetic_flawed.pdf"], Rec(), Path(tmp) / "img", log=lambda *a: None)
    an.call("novelty", stages.NOVELTY_TASK, stages.NOVELTY_SCHEMA, "x")
    an.call("figure", "x", {"type": "object", "properties": {}, "required": []})
    del os.environ["NSTC_REVIEW_OPTS"]
    seen = {s: (n, e) for s, n, e in Rec.seen}
    check(seen["extract"][0] >= 1, "結構萃取有送圖")
    check(seen["novelty"][0] == 0 and seen["figure"][0] >= 1, "新穎性不送圖；架構圖整理照舊送圖")
    check(seen["novelty"][1] == "medium" and seen["extract"][1] is None, "可依步驟設定思考深度（只影響該步驟）")
    check("override" in an.cfg["pipeline"], "暫時覆寫的設定會記錄下來")

    # 斷點續跑：第二次只補跑沒完成的步驟
    out = Path(tmp) / "res"
    pl.run([SYN / "synthetic_flawed.pdf"], OfflineBackend(), out, start_year=2027, log=lambda *a: None)
    ck = sorted(p.name for p in (out / "checkpoints").glob("*.json"))
    check(ck == ["novelty.json", "reviewer_A.json", "reviewer_B.json", "reviewer_C.json", "reviewer_D.json",
                 "revision.json"], "每一步完成都存斷點")
    (out / "checkpoints" / "revision.json").unlink()
    Rec.seen = []
    an2 = pl.prepare([SYN / "synthetic_flawed.pdf"], Rec(), out, start_year=2027, log=lambda *a: None)
    an2.fingerprint = json.loads((out / "analysis.json").read_text(encoding="utf-8"))["fingerprint"]
    an2.backend = OfflineBackend()
    # 指紋相同、設定相同才沿用；改用 Rec 只為了記錄呼叫，fingerprint 依後端名稱，兩者都是 offline
    pl.review(an2, log=lambda *a: None, resume=True)
    stages_called = [s for s, _, _ in Rec.seen]
    check(stages_called.count("reviewer") == 0 and "revision" in stages_called, "續跑只補跑沒完成的步驟（修改建議）")
    bad = json.loads((out / "checkpoints" / "reviewer_A.json").read_text(encoding="utf-8"))
    bad["key"] = "other"
    (out / "checkpoints" / "reviewer_A.json").write_text(json.dumps(bad), encoding="utf-8")
    Rec.seen = []
    pl.review(an2, log=lambda *a: None, resume=True)
    check([s for s, _, _ in Rec.seen].count("reviewer") == 1, "設定或檔案不同的斷點不沿用")
    r_res = json.loads((out / "review.json").read_text(encoding="utf-8"))
    check("reviewer_B" in r_res.get("resumed_steps", []), "續跑時沿用了哪些步驟會記在結果裡")

    # PubMed 連線失敗：不存斷點，續跑會重查
    out_f = Path(tmp) / "pubfail"
    orig = nv.esearch
    nv.esearch = boom
    an3 = pl.prepare([SYN / "synthetic_flawed.pdf"], OfflineBackend(), out_f, log=lambda *a: None)
    pl.review(an3, concepts={"P": ["adults"], "E": ["statin"], "C": [], "O": ["mortality"], "D": []},
              log=lambda *a: None)
    nv.esearch = orig
    check(not (out_f / "checkpoints" / "novelty.json").exists(), "PubMed 失敗的新穎性結果不存斷點")

    # 比較工具
    r1 = json.loads((out / "review.json").read_text(encoding="utf-8"))
    p_same = cmpmod.pair(r1, r1)
    check(p_same["item_agree"] == 1.0 and p_same["total_diff"] == 0, "同一份結果比較：完全一致")
    r2 = json.loads(json.dumps(r1))
    r2["panel"]["fatal_gaps"] = []
    rows = {x["metric"]: x for x in cmpmod.judge([r1, r1], r2)}
    check(not rows["★ 致命缺口"]["pass"] or not r1["panel"]["fatal_gaps"], "新版漏掉基準每次都抓到的致命缺口會被標出")
    try:
        cmpmod.report([str(out)])
        check(False, "只給一份結果會報錯")
    except ValueError:
        check(True, "只給一份結果會報錯")

    # 連動修改總表
    g = rp.linked_groups([{"linked": "同步修改中文摘要與甘特圖", "priority": "重要", "item_label": "x"},
                          {"linked": "", "priority": "小修", "item_label": "y"}])
    check([x["name"] for x in g] == ["中英文摘要", "甘特圖與時程"], "連動修改依部位分組")

    # DOCX 追蹤修訂
    import zipfile  # noqa: E402
    dx = Path(tmp) / "tc.docx"
    with zipfile.ZipFile(dx, "w") as z:
        z.writestr("word/document.xml", '<w:document><w:ins w:id="1"/><w:del w:id="2"/><w:del w:id="3"/></w:document>')
        z.writestr("word/comments.xml", '<w:comments><w:comment w:id="0"/></w:comments>')
    hits = {h["text"]: h["count"] for h in hc.check_docx_revisions(dx)}
    check(hits == {"未接受的插入修訂": 1, "未接受的刪除修訂": 2, "註解": 1}, "DOCX 未接受的修訂與註解會被抓到")

print()
if fails:
    print(f"失敗 {len(fails)} 項")
    sys.exit(1)
print("全部通過")
