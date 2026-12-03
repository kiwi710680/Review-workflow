# nstc-review：國科會計畫審查機器人（合併版）

**一般使用者請看 [使用說明.md](使用說明.md)**（雙擊 `開始審查.bat`），或網頁版使用指南 [docs/index.html](docs/index.html)
（含流程圖、程式架構與交給自己 AI 助理執行的提示；線上版 https://kiwi710680.github.io/Review-workflow/ ）。本檔給維護者。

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

## v1.1：工作選單、共用分析、架構圖（branch extras-menu-figures）

- `pipeline.prepare()`：讀檔＋硬性檢查＋架構對應矩陣；矩陣依「檔案內容＋版本＋模型＋起始年＋頁數上限」的指紋快取在
  `reviews/_cache/`（離線後端不快取），每次輸出 `analysis.json`。`pipeline.review()` 接著做步驟 3–8；`run()` 為舊介面。
- `tasks.run_tasks()`：共用一次分析，審查與架構圖同時執行，寫 `summary.json` 與 `成果總覽.html`。
  （v1.2.0 起 gantt、drafts 也可用，見上面 v1.2.0 一節。）
- `figures.py`：模型（1 次）把矩陣精簡成同事 figure.yaml 格式 → 程式規則推薦版型 → 呼叫 `extras/figure_templates.py`
  的 draw_* 依推薦順序畫 → PowerPoint COM 轉 PNG → 每版型一份四段式 prompt。框內文字 ≤ 40 字，缺的寫 [需作者補]。
- `extras/figure_templates.py` 的 8 pt 標籤改為 9 pt（always 清單：最小字約 9 pt）。

## 與同事腳本的差異（已修）

- 分歧以「分」計（同事 render_report.py 用百分比）；全部無資料的點為空值，不會除以零。
- 近五年文獻起算年用今年 − 5（規格表 2021），不再是今年 − 4。
- PubMed：`k in "PECOD"` 改為明確鍵；改用標準函式庫；單層失敗不影響其他層。
- 參考文獻段落止於下一個（二）（三）大段，不再吃到文件結尾。

## v1.2.1：報告版面、改名、精靈簡化

- 審查報告章節順序：四位委員 → 修改建議 → 十大重點 → 架構對應矩陣（機器人稿件對照的依據）→ 新穎性 → 硬性檢查 → 需作者補充。
  原本的「總覽」區塊拆進各節：最上方一行預測與平均，每節開頭一個預設收合的「總結」。
- 修改建議有固定編號「建議 N」（錨點 `#rv-N`），篩選時不變；致命清單與連動修改總表都連到編號。
- 一致性與引用提醒不再顯示在報告裡，只留在 `review.json`（`reviews.*.flags`、`revision.uncovered_items`、`revision.self_tone`、`quote_verified`）給 AI 核對。
- 「內容草稿」改名「機器人稿件對照」，輸出資料夾也改為 `機器人稿件對照/`。
- 精靈（開始審查.bat）不再詢問是否記入前瞻驗證預測紀錄；需要時用 `--log-prediction`。
- 使用說明最前面加給 AI 助理（Claude Code、Codex、Antigravity）的三行安裝提示；第一節加安裝確認步驟。

## v1.2.0：甘特圖與經費、內容草稿（現名機器人稿件對照）

- `run --do gantt`（`reviewer/planning.py`）：模型整理填寫表（工作項目、時程、人力、經費、資料來源，每列附頁碼），
  程式檢查甘特圖、內文時程一致性與經費，產出 `甘特與經費/` 下的填寫表.xlsx、gantt.xlsx、gantt.png、工作項目段落.docx、檢查結果.md。
  沒寫的時長不猜、不畫；計畫書沒附經費表就不審經費；`python -m reviewer gantt 填寫表.xlsx` 改完重產，不呼叫模型。
- `run --do drafts [--drafts gap,risk]`（`reviewer/drafts.py`）：計畫骨架、研究缺口段落、風險與備案表、預期成果表、
  中英文摘要，各一份 Word。PMID 只能用這次 PubMed 找到的、頁碼範圍、原文逐字核對、自誇用詞由程式事後檢查。
- 兩者都不改審查流程，也不送給四位委員；要把甘特圖與經費結果併入第 ⑩ 點，需先用 `compare` 做品質比對。

## v1.1.1：加速與品質比對

- `config/pipeline.yaml`：各步驟要不要送圖、思考深度、委員評語篇幅。結構萃取與四位委員一定送圖（要判 5a–6c）；
  新穎性不送圖（實測有圖與無圖結果相同）。改這個檔會改變模型看到的內容，改完要升版本號並跑品質比對。
- 斷點：每步完成存在 `<輸出資料夾>/checkpoints/`；`--resume --out <同一資料夾>` 只補跑沒完成的步驟（檔案、版本、設定不同的斷點不沿用）。
- `parse.vector_figure()`：向量架構圖（方框、箭頭）裁切轉成圖片送給委員；表格框線、整頁外框、已是點陣圖的區域不算。
- claude-cli 用固定工作資料夾（暫存區 `nstc-review/<圖與系統提示的雜湊>`），各步驟提示前段一致。
- 報告新增「連動修改總表」（程式依 `linked` 欄位分組，不呼叫模型）；DOCX 檢查未接受的修訂與註解。

### 品質比對

任何會改變模型輸入的改動，都先用同一份計畫跑兩次基準（量出重跑本來就有的變動），再跑新版：

```powershell
python -m reviewer compare reviews\bench\base1 reviews\bench\base2 reviews\bench\new --save 比較.md
```

前面是基準、最後一份是新版；逐項判定細項一致率、共識一致率、總分差、★ 致命缺口（基準每次都抓到的不能漏）、
引用核對、修改建議涵蓋、預測、新穎性文獻重疊。全部通過時結束代碼 0，否則 3。實驗時可用環境變數
`NSTC_REVIEW_OPTS`（JSON）暫時覆寫 `pipeline.yaml`，覆寫內容會記在 review.json 的 `pipeline`。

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
