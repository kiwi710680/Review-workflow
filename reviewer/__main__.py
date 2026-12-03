r"""命令列入口。

  python -m reviewer review 計畫內容.pdf 中英文摘要.pdf --start-year 2027 --open
  python -m reviewer review 計畫內容.pdf --backend offline        # 不送模型，測流程
  python -m reviewer render reviews\<資料夾>\review.json           # 重產報告
  python -m reviewer wizard                                        # 互動精靈（開始審查.bat）
  python -m reviewer run 計畫.pdf --do gantt,drafts                 # 甘特圖與經費、機器人稿件對照
  python -m reviewer gantt 填寫表.xlsx / figures figure.yaml       # 改完重產（不呼叫模型）
"""
from __future__ import annotations

import argparse
import sys
import webbrowser
from datetime import datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
BACKENDS = ["claude-cli", "codex-cli", "gemini-cli", "gemini-api", "claude", "offline"]


def make_backend(name: str, model: str | None = None, effort: str | None = None):
    from . import backends_alt as alt

    if name == "offline":
        from .offline import OfflineBackend
        return OfflineBackend()
    if name == "claude":
        from .llm import ClaudeBackend
        kw = {k: v for k, v in {"model": model, "effort": effort}.items() if v}
        return ClaudeBackend(**kw)
    classes = {"claude-cli": alt.ClaudeCLIBackend, "codex-cli": alt.CodexCLIBackend,
               "gemini-cli": alt.GeminiCLIBackend, "gemini-api": alt.GeminiAPIBackend}
    if name in classes:
        return classes[name](model=model, effort=effort)
    raise SystemExit(f"未知的後端：{name}")


def _pos_year(v: str) -> int:
    y = int(v)
    if not 2000 <= y <= 2100:
        raise argparse.ArgumentTypeError("請輸入西元年，例如 2027")
    return y


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="reviewer", description="國科會計畫審查機器人（合併版）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("file", nargs="+", help="計畫內容（CM03）PDF/DOCX，可再加中英文摘要（CM02）")
    common.add_argument("--backend", default="claude-cli", choices=BACKENDS)
    common.add_argument("--model", default=None)
    common.add_argument("--effort", default=None, choices=["low", "medium", "high", "xhigh", "max"])
    common.add_argument("--start-year", type=_pos_year, default=None, help="計畫第一年的西元年（日期一致檢查用；計畫書沒寫起始年月時，甘特圖以這一年的 8 月起算）")
    common.add_argument("--page-limit", type=int, default=25)
    common.add_argument("--no-pubmed", action="store_true", help="不做 PubMed 新穎性檢索")
    common.add_argument("--serial", action="store_true", help="不同時執行（委員逐一、審查與產圖依序）")
    common.add_argument("--out", default=None)
    common.add_argument("--open", action="store_true", help="完成後打開報告")
    common.add_argument("--no-cache", action="store_true", help="不沿用先前的架構對應矩陣，重新分析")
    common.add_argument("--resume", action="store_true",
                        help="中斷後續跑：搭配 --out 指定上次的輸出資料夾，只補跑沒完成的步驟")

    r = sub.add_parser("review", parents=[common], help="只做審查報告")
    r.add_argument("--concepts", default=None, help="手動提供 PECO 概念 YAML（格式同同事 concepts_HTK.yaml）")
    r.add_argument("--log-prediction", metavar="計畫簡稱", default=None,
                   help="把預測寫進 reviews/prediction_log.csv（前瞻驗證用）")

    rn = sub.add_parser("run", parents=[common], help="選擇要做的工作：審查報告、架構圖、甘特圖與經費、機器人稿件對照（共用一次分析）")
    rn.add_argument("--do", default="review,figures",
                    help="逗號分隔：review、figures、gantt、drafts，或 all；預設 review,figures")
    rn.add_argument("--drafts", default="all",
                    help="機器人稿件對照：all，或逗號分隔 skeleton（骨架）、gap（研究缺口）、risk（風險備案）、"
                         "outcomes（預期成果）、abstract（中英文摘要）")
    rn.add_argument("--figures", default="all",
                    help="架構圖：all＝4 種（推薦排第一）、recommended＝只產推薦、或版型字母如 AC")
    rn.add_argument("--log-prediction", metavar="計畫簡稱", default=None)

    rr = sub.add_parser("render", help="從 review.json 重新產生報告")
    rr.add_argument("json", nargs="+")
    sub.add_parser("wizard", help="互動精靈")
    g = sub.add_parser("gantt", help="依填寫表.xlsx（或同事格式的 plan.yaml）重產甘特圖與檢查，不呼叫模型")
    g.add_argument("plan")
    g.add_argument("--out", default=None, help="輸出資料夾；預設：xlsx 與填寫表同資料夾，yaml 另開資料夾")
    fgr = sub.add_parser("figures", help="依 figure.yaml 重畫架構圖（同資料夾的 architecture.pptx 與 PNG）")
    fgr.add_argument("figure")
    fgr.add_argument("--styles", default="ABCD", help="要畫的版型與順序，例如 CA")
    fgr.add_argument("--out", default=None, help="輸出 pptx 路徑，預設與 figure.yaml 同資料夾")
    cp = sub.add_parser("compare", help="比較審查結果：前面是基準，最後一份是新版（或改稿前後兩份）")
    cp.add_argument("results", nargs="+", help="review.json 或其資料夾，至少兩份")
    cp.add_argument("--save", default=None, help="把比較表另存成 Markdown 檔")

    a = ap.parse_args(argv)
    if a.cmd == "wizard":
        from .wizard import run_safe
        return run_safe()
    if a.cmd == "render":
        from .report import rerender
        for j in a.json:
            print(f"已更新：{rerender(Path(j))}")
        return 0
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if a.cmd == "gantt":
        from .planning import from_file
        try:
            res = from_file(Path(a.plan), Path(a.out) if a.out else None)
        except (ValueError, FileNotFoundError, OSError, KeyError) as e:
            print(f"無法產生甘特圖：{e}", file=sys.stderr)
            return 1
        print(f"輸出：{res['out_dir']}（{'、'.join(res['files'].values())}）")
        for f in res["findings"]:
            print(f"  {'⚠️' if f['level'] == 'warn' else 'ℹ️'} [{f['area']}] {f['text']}")
        return 0
    if a.cmd == "compare":
        from .compare import report as compare_report
        try:
            text, ok = compare_report(a.results)
        except (OSError, ValueError, KeyError, TypeError) as e:
            print(f"無法比較：{e}", file=sys.stderr)
            return 1
        print(text)
        if a.save:
            Path(a.save).write_text(text + "\n", encoding="utf-8")
        return 0 if ok else 3
    if a.cmd == "figures":
        from .figures import redraw
        try:
            res = redraw(Path(a.figure), Path(a.out) if a.out else None, a.styles)
        except (ValueError, FileNotFoundError, OSError) as e:
            print(f"無法重畫：{e}", file=sys.stderr)
            return 1
        print(f"已畫出 {''.join(res['drawn'])}：{res['pptx']}" + (f"（PNG {len(res['pngs'])} 張）" if res["pngs"] else ""))
        return 0

    if a.resume and not a.out:
        print("無法續跑：--resume 要搭配 --out 指定上次的輸出資料夾", file=sys.stderr)
        return 1
    srcs = [Path(f) for f in a.file]
    missing = [str(s) for s in srcs if not s.exists()]
    if missing:
        print(f"無法審查：找不到檔案 {'、'.join(missing)}", file=sys.stderr)
        return 1
    if a.log_prediction and a.backend == "offline":
        print("無法審查：離線測試的結果是隨機的，不能搭配 --log-prediction。", file=sys.stderr)
        return 1
    stem = next((s.stem for s in srcs if "摘要" not in s.stem), srcs[0].stem)
    out = Path(a.out) if a.out else ROOT / "reviews" / f"{stem}-{stamp}"
    backend = make_backend(a.backend, a.model, a.effort)
    try:
        if a.cmd == "run":
            from .tasks import run_tasks
            from .tasks import TASKS
            tasks = {t.strip() for t in a.do.split(",") if t.strip()}
            if tasks == {"all"}:
                tasks = set(TASKS)
            bad = sorted(tasks - set(TASKS))
            if bad or not tasks:
                print(f"無法執行：--do 只能是 {'、'.join(TASKS)}（收到 {a.do}）", file=sys.stderr)
                return 1
            summary = run_tasks(srcs, tasks, backend, out, figure_choice=a.figures, start_year=a.start_year,
                                page_limit=a.page_limit, pubmed=not a.no_pubmed, parallel=not a.serial,
                                use_cache=not a.no_cache or a.resume, resume=a.resume, draft_choice=a.drafts)
            res, html = summary.get("_review_result"), summary["_overview"]
        else:
            from .pipeline import run
            concepts = yaml.safe_load(Path(a.concepts).read_text(encoding="utf-8")) if a.concepts else None
            from .pipeline import prepare, review
            an = prepare(srcs, backend, out, start_year=a.start_year, page_limit=a.page_limit,
                         use_cache=not a.no_cache or a.resume)
            res = review(an, pubmed=not a.no_pubmed, concepts=concepts, parallel=not a.serial,
                         resume=a.resume)
            html = res["_paths"]["html"]
    except (ValueError, FileNotFoundError, RuntimeError) as e:
        print(f"無法{'執行' if a.cmd == 'run' else '審查'}：{e}", file=sys.stderr)
        return 1
    if a.log_prediction and res:
        from .predlog import append
        p = append(res, ROOT / "reviews" / "prediction_log.csv", a.log_prediction)
        print(f"預測已寫入：{p}")
    if a.open:
        webbrowser.open(Path(html).resolve().as_uri())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
