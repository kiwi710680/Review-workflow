# nstc-review：國科會計畫審查機器人（合併版）

**一般使用者請看 [使用說明.md](使用說明.md)**（雙擊 `開始審查.bat`）。本檔給維護者。

合併兩個版本：
- 流程骨架來自 `C:\Codex\Grade agent`：固定流程的 Python 程式、多模型後端、引用逐字核對、評語分數一致性、
  互動精靈、離線測試。
- 審查內容來自同事的整合規格 v1（`C:\Codex\Grading workflow\國科會計畫審查機器人`）：十大重點細項、
  架構對應矩陣、四位委員、修改建議格式、語氣對照表；收編同事的 hard_checks、pubmed_search、gantt、figure_templates。

規劃與比較見 `..\plan\合併版規劃.html`。

## 流程（`reviewer/pipeline.py`）

| 步驟 | 方式 | 模組 |
|---|---|---|
| 1 硬性檢查 | 程式 | `hard_checks.py`（同事版＋年期篇幅；近五年起算年 = 今年 − 5） |
| 2 結構萃取：架構對應矩陣＋PECO | 模型 ×1 | `stages.EXTRACT_*` |
| 3 新穎性：分層 PubMed＋引用比對＋新穎性矩陣 | 程式＋模型 ×1 | `novelty.py`、`stages.NOVELTY_*` |
| 4 四位委員（同時） | 模型 ×4 | `stages.reviewer_*` |
| 5 彙整：細項換算、分歧（分）、共識、★ 致命、一致性、引用核對 | 程式 | `aggregate.py` |
| 6 修改建議、總評、保留優點、需作者補、預測 | 模型 ×1 | `stages.REVISION_*` |
| 7 修改建議後處理、機器人語氣自檢 | 程式 | `aggregate.finalize_revisions` |
| 8 報告、review.json、預測紀錄 | 程式 | `report.py`、`predlog.py` |

分數：細項 met／partial／unmet／na → 1／0.5／0／不計；每點 = 加權達成率 × 10；委員總分 = 非空各點平均 × 10；
總分 = 四位平均。分歧：四位總分最高減最低 > 5 分。

## 與同事腳本的差異（已修）

- 分歧以「分」計（同事 render_report.py 用百分比）；全部無資料的點為空值，不會除以零。
- 近五年文獻起算年用今年 − 5（規格表 2021），不再是今年 − 4。
- PubMed：`k in "PECOD"` 改為明確鍵；改用標準函式庫；單層失敗不影響其他層。
- 參考文獻段落止於下一個（二）（三）大段，不再吃到文件結尾。

## 測試

```powershell
$env:PYTHONUTF8 = "1"
```

```powershell
python tests/smoke_test.py
```

離線、不連網；涵蓋分數換算、分歧、共識、致命升級、語氣自檢、PubMed（假網路）、端到端、甘特圖與架構圖。

## 版本與凍結

`config/bot_version.yaml`。送件前 `frozen: true`，之後 `config/` 不可修改；改規則就把版本號加一。
