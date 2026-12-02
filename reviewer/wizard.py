"""互動精靈：雙擊「開始審查.bat」執行。選檔 → 選模型 → 起始年 → PubMed → 審查 → 自動打開報告。"""
from __future__ import annotations

import os
import shutil
import sys
import webbrowser
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MENU = [
    ("claude-cli", "Claude 訂閱（Claude Code）— 建議"),
    ("codex-cli", "ChatGPT 訂閱（Codex）— 較慢，可當第二意見"),
    ("gemini-cli", "Gemini CLI（Google 帳號）— 偏寬鬆，只建議用合成檔測試"),
    ("offline", "離線測試 — 計畫不送模型，結果是隨機的，只看流程"),
]


def available(k: str) -> bool:
    from .backends_alt import find_codex

    if k == "claude-cli":
        return bool(os.environ.get("GRADER_CLAUDE_PATH") or shutil.which("claude"))
    if k == "codex-cli":
        return bool(find_codex())
    if k == "gemini-cli":
        return bool(os.environ.get("GRADER_GEMINI_PATH") or shutil.which("gemini"))
    return True


def choose(title, options, default):
    print(f"\n{title}")
    for i, (_, label) in enumerate(options, 1):
        print(f"  {i}. {label}{'  ← 預設' if i == default else ''}")
    while True:
        raw = input(f"請輸入編號（Enter = {default}）：").strip()
        if not raw:
            return options[default - 1][0]
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return options[int(raw) - 1][0]
        print("  請輸入清單中的數字。")


def pick_files() -> list[str]:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        files = filedialog.askopenfilenames(title="選擇計畫書（可多選：計畫內容 CM03＋中英文摘要 CM02）",
                                            filetypes=[("計畫書", "*.pdf *.docx"), ("所有檔案", "*.*")])
        root.destroy()
        return list(files)
    except Exception:
        raw = input("請輸入計畫書路徑（多個用 ; 隔開）：").strip().strip('"')
        return [p.strip().strip('"') for p in raw.split(";") if p.strip()]


def choose_tasks() -> set[str]:
    from .tasks import AVAILABLE, PRESETS, TASKS

    print("\n第 2 步：要做什麼？")
    for key, _, label in PRESETS:
        print(f"  {key}. {label}{'  ← 預設' if key == '3' else ''}")
    print("  7. 自選（可複選，例如 1,2）：1 審查報告　2 架構圖　4 甘特圖與經費　5 草稿")
    single = {"1": "review", "2": "figures", "4": "gantt", "5": "drafts"}
    while True:
        raw = input("請輸入編號（Enter = 3）：").strip() or "3"
        if raw == "7":
            raw = input("  請輸入要做的項目編號（例如 1,2）：").strip()
            picked = {single[x.strip()] for x in raw.replace("，", ",").split(",") if x.strip() in single}
        else:
            picked = next((t for k, t, _ in PRESETS if k == raw), None) or set()
        if not picked:
            print("  請輸入清單中的數字。")
            continue
        return picked & AVAILABLE


def choose_drafts() -> str:
    from .drafts import KINDS
    keys = list(KINDS)
    print("\n要產哪些草稿？（Word 檔）")
    print("  " + "　".join(f"{i} {v}" for i, v in enumerate(KINDS.values(), 1)))
    while True:
        raw = input("請輸入編號，可複選（例如 2,3；Enter = 全部）：").strip()
        if not raw:
            return "all"
        picked = [keys[int(x) - 1] for x in raw.replace("，", ",").split(",")
                  if x.strip().isdigit() and 1 <= int(x) <= len(keys)]
        if picked:
            return ",".join(picked)
        print("  請輸入清單中的數字。")


def choose_figures() -> str:
    print("\n第 3 步：架構圖要產哪幾種？")
    print("  1. 4 種全部，推薦版型排第一  ← 預設")
    print("  2. 只產推薦版型")
    print("  3. 自選（A 矩陣、B 泳道、C 匯流、D 機制，例如 AC）")
    while True:
        raw = input("請輸入編號（Enter = 1）：").strip() or "1"
        if raw == "1":
            return "all"
        if raw == "2":
            return "recommended"
        if raw == "3":
            letters = "".join(ch for ch in input("  請輸入版型字母：").upper() if ch in "ABCD")
            if letters:
                return letters
        print("  請輸入清單中的數字。")


def run() -> int:
    from .__main__ import make_backend
    from .tasks import run_tasks

    print("=" * 62)
    print(" 國科會計畫審查機器人（合併版）")
    print(" 只用於團隊自己的草稿；擔任委員時收到的他人計畫不可使用。")
    print(" 本工具未經正式驗證，重點是評語與架構，分數只是輔助。")
    print("=" * 62)
    print("\n第 1 步：選擇計畫書（會跳出選檔視窗；建議用 PDF）")
    files = pick_files()
    if not files:
        print("沒有選擇檔案，結束。")
        return 1
    for f in files:
        print(f"  ・{Path(f).name}")
    tasks = choose_tasks()
    figure_choice = choose_figures() if "figures" in tasks else "all"
    draft_choice = choose_drafts() if "drafts" in tasks else "all"
    menu = [(k, lab + ("" if available(k) else "（這台電腦找不到，請先安裝並登入）")) for k, lab in MENU]
    default = next((i for i, (k, _) in enumerate(MENU, 1) if available(k)), len(MENU))
    while True:
        backend = choose("第 4 步：用哪個模型？", menu, default)
        if available(backend):
            break
        print("  這台電腦找不到這個模型的程式，請選其他項目。")
    start_year, pubmed, short = None, False, ""
    if tasks & {"review", "gantt"}:
        raw = input("\n第 5 步：計畫第一年的西元年（例如 2027；不知道直接按 Enter）：").strip()
        start_year = int(raw) if raw.isdigit() and 2000 <= int(raw) <= 2100 else None
    wants_gap = "drafts" in tasks and (draft_choice == "all" or "gap" in draft_choice.split(","))
    if "review" in tasks or wants_gap:
        print("\n第 6 步：PubMed 文獻檢索（新穎性與研究缺口段落用；只把研究主題的英文關鍵字送到 NCBI，不含計畫全文）")
        pubmed = input("要檢索嗎？（Y/n）：").strip().lower() != "n"
    if "review" in tasks:
        if backend != "offline":
            short = input("\n第 7 步：要記入前瞻驗證預測紀錄嗎？輸入計畫簡稱即記錄，直接 Enter 跳過：").strip()

    stem = next((Path(f).stem for f in files if "摘要" not in Path(f).stem), Path(files[0]).stem)
    out = ROOT / "reviews" / f"{stem}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    print("\n開始執行，審查約需 8–10 分鐘、只產圖或甘特圖約 3–5 分鐘，請不要關閉這個視窗。\n")
    try:
        summary = run_tasks(files, tasks, make_backend(backend), out, figure_choice=figure_choice,
                            start_year=start_year, pubmed=pubmed, draft_choice=draft_choice)
    except SystemExit as e:
        print(f"\n無法開始：{e}")
        return 1
    except Exception as e:
        print(f"\n執行失敗：{type(e).__name__}：{e}")
        return 1
    if short and summary.get("_review_result"):
        from .predlog import append
        print(f"預測已寫入：{append(summary['_review_result'], ROOT / 'reviews' / 'prediction_log.csv', short)}")
    html = Path(summary["_overview"]).resolve()
    print(f"\n成果總覽：{html}")
    webbrowser.open(html.as_uri())
    return 0


def run_safe() -> int:
    try:
        return run()
    except (KeyboardInterrupt, EOFError):
        print("\n已取消。")
        return 1


if __name__ == "__main__":
    sys.exit(run_safe())
