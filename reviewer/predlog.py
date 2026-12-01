"""前瞻驗證紀錄（整合規格 v1 §4.1）：送件前用最終版本跑一次，把預測寫進 prediction_log.csv。
欄位沿用同事 examples/prediction_log.csv；結果公布後由人工填「實際結果」等欄。"""
from __future__ import annotations

import csv
from pathlib import Path

HEADER = ["計畫簡稱", "主持人", "送件日期", "機器人版本", "四位委員平均", "委員A", "委員B", "委員C", "委員D",
          "預測", "前五個缺點", "實際結果", "委員意見摘要", "機器人抓到的委員意見數", "委員意見總數", "備註"]


def append(result: dict, path: Path, short_name: str, submit_date: str = "") -> Path:
    if result.get("backend") == "offline":
        raise ValueError("離線測試的結果是隨機的，不能寫進前瞻驗證紀錄。")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    rev = result["revision"]
    # 用「 ｜ 」分隔：模型的項目名稱裡常有「；」
    top5 = " ｜ ".join(str(x.get("item_label", "")).replace("｜", "/") for x in rev.get("revisions", [])[:5])
    tot = result["panel"]["reviewer_totals"]
    row = [short_name, "（遮蔽）", submit_date,
           f"v{result['bot_version']}" + ("（凍結）" if result.get("bot_frozen") else "（未凍結）"),
           result["panel"]["total"], tot.get("A"), tot.get("B"), tot.get("C"), tot.get("D"),
           rev.get("prediction"), top5, "", "", "", "",
           f"{result['backend']} {result.get('model') or ''} {result['generated']}".strip()]
    with path.open("a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(HEADER)
        w.writerow(row)
    return path
