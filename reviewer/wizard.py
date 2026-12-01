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


def run() -> int:
    from .__main__ import make_backend
    from .pipeline import run as run_pipeline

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
    menu = [(k, lab + ("" if available(k) else "（這台電腦找不到，請先安裝並登入）")) for k, lab in MENU]
    default = next((i for i, (k, _) in enumerate(MENU, 1) if available(k)), len(MENU))
    while True:
        backend = choose("第 2 步：用哪個模型審查？", menu, default)
        if available(backend):
            break
        print("  這台電腦找不到這個模型的程式，請選其他項目。")
    raw = input("\n第 3 步：計畫第一年的西元年（例如 2027；不知道直接按 Enter）：").strip()
    start_year = int(raw) if raw.isdigit() and 2000 <= int(raw) <= 2100 else None
    print("\n第 4 步：PubMed 新穎性檢索（只把研究主題的英文關鍵字送到 NCBI，不含計畫全文）")
    pubmed = input("要檢索嗎？（Y/n）：").strip().lower() != "n"
    short = ""
    if backend != "offline":
        short = input("\n第 5 步：要記入前瞻驗證預測紀錄嗎？輸入計畫簡稱即記錄，直接 Enter 跳過：").strip()

    stem = next((Path(f).stem for f in files if "摘要" not in Path(f).stem), Path(files[0]).stem)
    out = ROOT / "reviews" / f"{stem}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    print("\n開始審查，約需 10–20 分鐘，請不要關閉這個視窗。\n")
    try:
        res = run_pipeline(files, make_backend(backend), out, start_year=start_year, pubmed=pubmed)
    except SystemExit as e:
        print(f"\n無法開始：{e}")
        return 1
    except Exception as e:
        print(f"\n審查失敗：{type(e).__name__}：{e}")
        return 1
    if short:
        from .predlog import append
        print(f"預測已寫入：{append(res, ROOT / 'reviews' / 'prediction_log.csv', short)}")
    html = Path(res["_paths"]["html"]).resolve()
    print(f"\n報告：{html}")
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
