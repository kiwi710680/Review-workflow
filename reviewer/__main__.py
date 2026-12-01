r"""命令列入口。

  python -m reviewer review 計畫內容.pdf 中英文摘要.pdf --start-year 2027 --open
  python -m reviewer review 計畫內容.pdf --backend offline        # 不送模型，測流程
  python -m reviewer render reviews\<資料夾>\review.json           # 重產報告
  python -m reviewer wizard                                        # 互動精靈（開始審查.bat）
  python -m reviewer gantt plan.yaml / figures figure.yaml         # 額外功能
"""
from __future__ import annotations

import argparse
import subprocess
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

    r = sub.add_parser("review", help="審查一份計畫書")
    r.add_argument("file", nargs="+", help="計畫內容（CM03）PDF/DOCX，可再加中英文摘要（CM02）")
    r.add_argument("--backend", default="claude-cli", choices=BACKENDS)
    r.add_argument("--model", default=None)
    r.add_argument("--effort", default=None, choices=["low", "medium", "high", "xhigh", "max"])
    r.add_argument("--start-year", type=_pos_year, default=None, help="計畫第一年的西元年（日期一致檢查用）")
    r.add_argument("--page-limit", type=int, default=25)
    r.add_argument("--no-pubmed", action="store_true", help="不做 PubMed 新穎性檢索")
    r.add_argument("--concepts", default=None, help="手動提供 PECO 概念 YAML（格式同同事 concepts_HTK.yaml）")
    r.add_argument("--serial", action="store_true", help="四位委員逐一執行")
    r.add_argument("--log-prediction", metavar="計畫簡稱", default=None,
                   help="把預測寫進 reviews/prediction_log.csv（前瞻驗證用）")
    r.add_argument("--out", default=None)
    r.add_argument("--open", action="store_true", help="完成後打開報告")

    rr = sub.add_parser("render", help="從 review.json 重新產生報告")
    rr.add_argument("json", nargs="+")
    sub.add_parser("wizard", help="互動精靈")
    g = sub.add_parser("gantt", help="甘特圖與三方比對（同事 gantt.py）")
    g.add_argument("plan")
    g.add_argument("--out", default=None)
    fgr = sub.add_parser("figures", help="4 種架構圖版型 PowerPoint（同事 figure_templates.py）")
    fgr.add_argument("figure")
    fgr.add_argument("--out", default=None)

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
        out = a.out or str(ROOT / "outputs" / f"gantt-{stamp}")
        return subprocess.call([sys.executable, str(ROOT / "extras" / "gantt.py"), a.plan, "--out", out])
    if a.cmd == "figures":
        out = a.out or str(ROOT / "outputs" / f"figures-{stamp}.pptx")
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        return subprocess.call([sys.executable, str(ROOT / "extras" / "figure_templates.py"), a.figure, "--out", out])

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
    concepts = yaml.safe_load(Path(a.concepts).read_text(encoding="utf-8")) if a.concepts else None
    from .pipeline import run
    try:
        res = run(srcs, make_backend(a.backend, a.model, a.effort), out, start_year=a.start_year,
                  page_limit=a.page_limit, pubmed=not a.no_pubmed, concepts=concepts, parallel=not a.serial)
    except (ValueError, FileNotFoundError) as e:
        print(f"無法審查：{e}", file=sys.stderr)
        return 1
    if a.log_prediction:
        from .predlog import append
        p = append(res, ROOT / "reviews" / "prediction_log.csv", a.log_prediction)
        print(f"預測已寫入：{p}")
    if a.open:
        webbrowser.open(Path(res["_paths"]["html"]).resolve().as_uri())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
