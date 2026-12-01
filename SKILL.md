---
name: nstc-proposal-review
description: 審查國科會（NSTC）研究計畫書草稿並產出 HTML 審查報告，含架構對應矩陣、十大重點、四位模擬委員評語、PubMed 新穎性與逐條修改建議；也可產生甘特圖與 4 種架構圖版型。使用者要求審查、預審、模擬委員意見、改計畫書，或要甘特圖、架構圖時使用。
---

# 國科會計畫審查機器人（合併版）

審查由本資料夾的程式以**固定流程**執行（`python -m reviewer`），規則來自整合規格 v1（`config/`）。
你（Claude Code）負責：確認前提、執行程式、讀報告、向使用者說明最需要先改的地方。
**不要自己讀計畫書重新評分**，否則結果無法與凍結版本比較（整合規格 v1 §4.1）。

## 開始前

1. 確認計畫書是團隊自己的草稿。**擔任委員時收到的他人計畫，不可使用本工具。**
2. 向使用者確認：計畫第一年的西元年（不知道可略過）、檔案位置（計畫內容 CM03，可加中英文摘要 CM02）。
3. 在本資料夾執行（Windows 先設 UTF-8）：
   ```
   PYTHONUTF8=1 python -m reviewer run "<計畫內容.pdf>" "<中英文摘要.pdf>" --do review,figures --start-year <年>
   ```
   - 只要審查：`--do review`；只要架構圖：`--do figures`（`--figures all|recommended|AC`）。
   - 完成後看 `reviews/<檔名>-<時間>/成果總覽.html`。
   - 預設模型是 `claude-cli`（Claude 訂閱）；可用 `--backend codex-cli` 等。
   - 審查約 10–20 分鐘，請用背景執行並等待完成。
   - 前瞻驗證：送件前用最終版本跑，加 `--log-prediction <計畫簡稱>`。

## 讀報告後

報告在 `reviews/<檔名>-<時間>/審查報告.html`，結構化結果在同資料夾 `review.json`。
用 3 至 5 句話告訴使用者：
- 預測與四位平均（說明分數只是輔助、未經正式驗證）；
- 最優先的 2–3 條「致命／重要」修改建議（含頁碼）；
- 「一致性與引用提醒」中有沒有引用找不到或評語分數不一致的地方，請使用者人工核對。

## 額外功能

- 甘特圖：`python -m reviewer gantt <plan.yaml>`（格式見 `extras/plan_example.yaml`）。IRB、資料申請等時長由團隊填，不要猜。
- 架構圖：`run --do figures` 自動產生；使用者改 `figure.yaml` 後用 `python -m reviewer figures <figure.yaml>` 重畫。
  向使用者說明推薦版型與理由、[需作者補] 的框數；不要另外叫 AI 畫圖。
- 經費估算：費率表尚未更新（`config/references/fee_table.md`），本版不做。

## 原則

- 分數不是重點，評語與架構才是。
- 每個判定附頁碼；報告標示「找不到原文」的引用要請使用者核對。
- 主張強度不超過研究設計能支持的範圍，你對使用者的說明也一樣。
