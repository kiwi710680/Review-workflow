"""一個入口、一次分析、多種產出。

run_tasks()：共用分析（prepare）只做一次；審查報告與架構圖同時執行；最後寫「成果總覽.html」。
甘特圖與經費、架構圖、審查同時執行；機器人稿件對照也同時開始，只有「研究缺口」「風險表」「預期成果表」
會等同一次的審查或甘特圖完成，拿它們的結果當依據（沒選就各自處理）。
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from jinja2 import Environment

from . import drafts as dr
from . import figures as fig
from . import planning
from .pipeline import prepare, review

TASKS = {"review": "審查報告", "figures": "架構圖", "gantt": "甘特圖與經費", "drafts": "機器人稿件對照"}
ORDER = ["review", "figures", "gantt", "drafts"]
AVAILABLE = set(TASKS)
PRESETS = [  # 精靈第 2 步
    ("1", {"review"}, "審查報告"),
    ("2", {"figures"}, "架構圖（4 種版型＋推薦）"),
    ("3", {"review", "figures"}, "審查報告＋架構圖"),
    ("4", {"gantt"}, "甘特圖與經費（評估計畫書的時程與經費，產出可編輯甘特圖）"),
    ("5", {"drafts"}, "機器人稿件對照（骨架、研究缺口、風險備案、預期成果、中英文摘要）"),
    ("6", {"review", "figures", "gantt", "drafts"}, "全部"),
]


def run_tasks(paths: list, tasks: set[str], backend, out_dir: Path, figure_choice: str = "all",
              start_year: int | None = None, page_limit: int = 25, pubmed: bool = True,
              parallel: bool = True, log=print, use_cache: bool = True, resume: bool = False,
              draft_choice: str = "all") -> dict:
    tasks = set(tasks)
    unknown = sorted(tasks - set(TASKS))
    if unknown:
        raise ValueError(f"不認得的功能：{'、'.join(unknown)}（可用 {'、'.join(TASKS)}）")
    if not tasks:
        raise ValueError("至少要選一項功能")
    figure_choice = fig.parse_choice(figure_choice) if "figures" in tasks else figure_choice
    draft_kinds = dr.parse_choice(draft_choice) if "drafts" in tasks else []
    pending: list[str] = []
    out_dir = Path(out_dir)
    an = prepare(paths, backend, out_dir, start_year=start_year, page_limit=page_limit, log=log, use_cache=use_cache)
    results: dict = {}
    errors: dict = {}

    def do_review():
        return review(an, pubmed=pubmed, parallel=parallel, log=log, resume=resume)

    def do_figures():
        return fig.make(an, an.call, out_dir / "架構圖", choice=figure_choice, log=log)

    def do_gantt():
        return planning.make(an, out_dir / "甘特與經費", log=log)

    futs: dict = {}

    def waiter(name):  # 草稿要用同一次的審查或甘特圖結果：等它完成（沒選就沒有）
        if name not in tasks:
            return None
        if name in futs:
            return futs[name].result()
        return results.get(name)

    def do_drafts():
        return dr.make(an, out_dir / "機器人稿件對照", choice=draft_kinds, pubmed=pubmed, parallel=parallel, log=log,
                       deps={"review": lambda: waiter("review"), "gantt": lambda: waiter("gantt")})

    jobs = {"review": do_review, "figures": do_figures, "gantt": do_gantt, "drafts": do_drafts}
    chosen = [t for t in ORDER if t in tasks]

    def safe(t):  # 一項失敗不影響其他項；錯誤寫進總覽
        try:
            return jobs[t]()
        except Exception as e:
            log(f"{TASKS[t]}失敗：{type(e).__name__}：{e}")
            errors[t] = f"{type(e).__name__}：{e}"
            return None

    if parallel and len(chosen) > 1:
        with ThreadPoolExecutor(max_workers=len(chosen)) as ex:
            for t in chosen:  # drafts 排最後送出，前面的 future 都已建立
                futs[t] = ex.submit(safe, t)
            for t, f in futs.items():
                results[t] = f.result()
    else:
        for t in chosen:
            results[t] = safe(t)
    if all(results.get(t) is None for t in chosen):
        raise RuntimeError("所有選擇的功能都失敗了：" + "；".join(f"{TASKS[t]}：{e}" for t, e in errors.items()))

    summary = {"files": [p.name for p in an.paths], "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
               "bot_version": an.cfg["version"]["version"], "backend": backend.name,
               "model": getattr(backend, "model", None), "matrix_cached": an.cached, "tasks": chosen,
               "pending": pending, "errors": {TASKS[t]: e for t, e in errors.items()}, "figures": results.get("figures"),
               "gantt": {k: v for k, v in (results.get("gantt") or {}).items() if k != "_full"} or None,
               "drafts": results.get("drafts"),
               "review": _review_brief(results.get("review")),
               "elapsed_seconds": round(__import__("time").time() - an.t_start)}
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    html = write_overview(summary, out_dir)
    summary["_overview"] = str(html)
    summary["_review_result"] = results.get("review")
    log(f"成果總覽：{html}")
    return summary


def _review_brief(r: dict | None) -> dict | None:
    if not r:
        return None
    rev = r["revision"]
    return {"total": r["panel"]["total"], "prediction": rev.get("prediction"),
            "prediction_reason": rev.get("prediction_reason", ""),
            "n_revisions": len(rev.get("revisions", [])),
            "n_fatal": sum(1 for x in rev.get("revisions", []) if x["priority"] == "致命"),
            "need_from_author": rev.get("need_from_author", []), "report": "審查報告.html"}


OVERVIEW = r"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>成果總覽｜{{ title }}</title>
<style>
:root{--bg:#f4f5f7;--card:#fff;--fg:#1a2130;--muted:#5c6577;--line:#dde1e8;--soft:#eef1f5;--ink:#1e3a8a;--ink-soft:#e8eefc;
--ok:#1f7a4d;--ok-soft:#e3f4ea;--warn:#8a5a00;--warn-soft:#fdf3dc;--bad:#b42318;--bad-soft:#fdecea;
--sans:"Noto Sans TC","Microsoft JhengHei","PingFang TC",system-ui,sans-serif}
@media (prefers-color-scheme:dark){:root{--bg:#10141b;--card:#181e28;--fg:#e6e9ef;--muted:#9aa3b3;--line:#2b3340;--soft:#1f2632;
--ink:#a9c1ff;--ink-soft:#1c2740;--ok:#7fd3a6;--ok-soft:#14301f;--warn:#f0c46a;--warn-soft:#352a14;--bad:#ff8a7a;--bad-soft:#3a1d1a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.7 var(--sans);padding:0 16px}
.wrap{max-width:66rem;margin:0 auto;padding:1.6rem 0 3rem;display:flex;flex-direction:column;gap:1.1rem}
h1{font-size:1.5rem;margin:0}h2{font-size:1.15rem;margin:0}h3{font-size:.98rem;margin:0}p{margin:0}a{color:var(--ink)}
.muted{color:var(--muted);font-size:.86rem}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:1rem 1.2rem;display:flex;flex-direction:column;gap:.7rem}
.row{display:flex;gap:.6rem;align-items:baseline;flex-wrap:wrap}
.pill{display:inline-block;font-size:.76rem;padding:0 .55rem;border-radius:999px;line-height:1.8;background:var(--soft);color:var(--muted)}
.ok{background:var(--ok-soft);color:var(--ok)}.warn{background:var(--warn-soft);color:var(--warn)}.bad{background:var(--bad-soft);color:var(--bad)}
.big{font-size:2rem;font-weight:800;color:var(--ink);line-height:1}
.figs{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(19rem,100%),1fr));gap:.8rem}
.fig{border:1px solid var(--line);border-radius:8px;padding:.6rem;display:flex;flex-direction:column;gap:.4rem}
.fig img{width:100%;height:auto;border:1px solid var(--line);background:#fff}
.fig.rec{border-color:var(--ink);box-shadow:0 0 0 1px var(--ink)}
ul{margin:0;padding-left:1.1rem}
.note{font-size:.85rem;padding:.45rem .8rem;border-radius:8px;background:var(--warn-soft)}
details.fold>summary{cursor:pointer;padding:.2rem 0}details.fold.sub{margin:.2rem 0 .2rem 1rem}details.fold ul{margin:.2rem 0}
</style></head><body><div class="wrap">
<header><div class="muted">國科會計畫審查機器人 v{{ s.bot_version }} · {{ s.generated }} · 模型 {{ s.backend }}{% if s.model %}（{{ s.model }}）{% endif %} · 耗時 {{ s.elapsed_seconds // 60 }} 分 {{ s.elapsed_seconds % 60 }} 秒</div>
<h1>成果總覽：{{ title }}</h1><div class="muted">檔案：{{ s.files|join('、') }}{% if s.matrix_cached %} · 架構對應矩陣沿用先前的分析{% endif %}</div></header>
<div class="note">本工具未經正式驗證；只用於團隊自己的草稿，擔任委員時收到的他人計畫不可使用。</div>
{% if s.pending %}<div class="note">選擇的「{{ pending|join('、') }}」還在開發中，這次沒有產出。</div>{% endif %}
{% for t, e in (s.errors or {}).items() %}<div class="note">{{ t }}失敗：{{ e }}</div>{% endfor %}

{% if s.review %}<section class="card"><div class="row"><h2>審查報告</h2><a href="{{ s.review.report }}">打開審查報告</a></div>
  <div class="row"><span class="big">{{ s.review.total if s.review.total is not none else '—' }}</span><span class="muted">四位平均</span>
    <span class="pill {{ {'通過':'ok','邊緣':'warn','不通過':'bad'}.get(s.review.prediction,'') }}">預測 {{ s.review.prediction }}</span>
    <span class="pill">{{ s.review.n_revisions }} 條修改建議，其中致命 {{ s.review.n_fatal }}</span></div>
  <p class="muted">{{ s.review.prediction_reason }}</p>
  {% if s.review.need_from_author %}<div><h3>需作者補充</h3><ul>{% for n in s.review.need_from_author %}<li>{{ n }}</li>{% endfor %}</ul></div>{% endif %}
</section>{% endif %}

{% if s.figures %}{% set f = s.figures %}<section class="card"><div class="row"><h2>架構圖</h2>
  <a href="架構圖/{{ f.pptx }}">architecture.pptx（可改字）</a><a href="架構圖/{{ f.yaml }}">figure.yaml</a></div>
  <p>推薦 <b>{{ f.recommended }}</b>{% if f.reasons[f.recommended] %}：{{ f.reasons[f.recommended]|join('、') }}{% endif %}。{% if f.first == f.recommended %}推薦版型在 pptx 第 1 頁。{% else %}你選的版型不含推薦版型，pptx 第 1 頁是 {{ f.first }}。{% endif %}{% if f.need_author %}共有 {{ f.need_author }} 個框寫著「[需作者補]」，請在 PowerPoint 裡補上。{% endif %}</p>
  <div class="figs">{% for k in f.drawn %}{% set nm = f.names[loop.index0] %}
    <div class="fig {{ 'rec' if k == f.recommended else '' }}"><div class="row"><h3>{{ nm }}</h3>{% if k == f.recommended %}<span class="pill ok">推薦</span>{% endif %}</div>
      {% if (nm ~ '.png') in f.pngs %}<a href="架構圖/{{ nm }}.png"><img src="架構圖/{{ nm }}.png" alt="{{ nm }} 預覽"></a>{% else %}<p class="muted">沒有 PNG 預覽（這台電腦沒有 PowerPoint 或轉檔失敗），請直接打開 pptx。</p>{% endif %}
      <p class="muted">{{ f.reasons[k]|join('、') if f.reasons[k] else '' }}</p>
      <a href="架構圖/prompt_{{ nm }}.md">四段式 prompt</a></div>{% endfor %}</div>
  {% for n in f.notes or [] %}<p class="muted">{{ n }}</p>{% endfor %}
  {% if f.skipped %}<p class="muted">沒有產出：{% for k, why in f.skipped.items() %}{{ k }}（{{ why }}）{% endfor %}</p>{% endif %}
  <p class="muted">改字：直接編輯 pptx；或改 figure.yaml 後執行 <code>python -m reviewer figures 架構圖\figure.yaml</code> 重畫。</p>
</section>{% endif %}

{% if s.gantt %}{% set g = s.gantt %}<section class="card"><div class="row"><h2>甘特圖與經費</h2>
  <a href="{{ g.dir }}/填寫表.xlsx">填寫表.xlsx（可改）</a>{% if g.files.xlsx %}<a href="{{ g.dir }}/gantt.xlsx">gantt.xlsx</a>{% endif %}
  <a href="{{ g.dir }}/工作項目段落.docx">工作項目段落.docx</a><a href="{{ g.dir }}/檢查結果.md">檢查結果.md</a></div>
  <div class="row"><span class="pill {{ 'ok' if g.has_gantt else 'warn' }}">計畫書{{ '有' if g.has_gantt else '沒有' }}甘特圖{% if g.gantt_pages %}（第 {{ g.gantt_pages|join('、') }} 頁）{% endif %}</span>
    <span class="pill {{ '' if g.budget_attached else 'warn' }}">經費表{{ '有附' if g.budget_attached else '沒附，不審經費' }}</span>
    <span class="pill">{{ g.n_tasks }} 項工作已排時程{% if g.n_unscheduled %}、{{ g.n_unscheduled }} 項沒寫時程{% endif %}</span>
    <span class="pill {{ 'bad' if g.n_warn else 'ok' }}">{{ g.n_warn }} 個要改的地方</span></div>
  {% for n in g.notes %}<p class="muted">{{ n }}</p>{% endfor %}
  {% if g.files.png %}<a href="{{ g.dir }}/gantt.png"><img src="{{ g.dir }}/gantt.png" alt="甘特圖預覽" style="width:100%;border:1px solid var(--line);background:#fff"></a>{% endif %}
  {% set warns = g.findings|selectattr('level','equalto','warn')|list %}{% set infos = g.findings|selectattr('level','equalto','info')|list %}
  {% if warns %}<details class="fold"><summary><b>要改 {{ warns|length }} 項</b><span class="muted">：{% for grp in warns|groupby('area') %}{{ grp.grouper }} {{ grp.list|length }}{% if not loop.last %}、{% endif %}{% endfor %}（點開看）</span></summary>
    {% for grp in warns|groupby('area') %}<details class="fold sub"{% if warns|length <= 6 %} open{% endif %}><summary>{{ grp.grouper }}（{{ grp.list|length }}）</summary><ul>{% for f in grp.list %}<li>{{ f.text }}{% if f.page %}（第 {{ f.page }} 頁）{% endif %}</li>{% endfor %}</ul></details>{% endfor %}
  </details>{% endif %}
  {% if infos %}<details><summary class="muted">提醒 {{ infos|length }} 項</summary><ul>{% for f in infos %}<li>［{{ f.area }}］{{ f.text }}</li>{% endfor %}</ul></details>{% endif %}
  <p class="muted">改填寫表後重跑（不呼叫模型）：<code>python -m reviewer gantt {{ g.dir }}\填寫表.xlsx</code>。時長沒寫的工作不會畫進甘特圖。</p>
</section>{% endif %}

{% if s.drafts %}{% set d = s.drafts %}<section class="card"><div class="row"><h2>機器人稿件對照</h2><span class="muted">Word 檔，紅字 [需作者補…] 是要補的資料；請逐句核對後再用</span></div>
  <ul>{% for it in d["items"] %}<li><a href="{{ d.dir }}/{{ it.file }}">{{ it.name }}</a>{% if it.need_author %}　<span class="pill warn">{{ it.need_author }} 處需作者補</span>{% endif %}
    {% for b in it.basis %}<div class="muted">{{ b }}</div>{% endfor %}
    {% for w in it.warnings %}<div class="muted">⚠️ {{ w }}</div>{% endfor %}</li>{% endfor %}</ul>
  {% for k, e in (d.errors or {}).items() %}<p class="note">{{ k }}失敗：{{ e }}</p>{% endfor %}
</section>{% endif %}
</div></body></html>"""


def write_overview(summary: dict, out_dir: Path) -> Path:
    title = next((f for f in summary["files"] if "摘要" not in f), summary["files"][0])
    html = Environment(autoescape=True).from_string(OVERVIEW).render(
        s=summary, title=title, pending=[TASKS[t] for t in summary["pending"]])
    path = Path(out_dir) / "成果總覽.html"
    path.write_text(html, encoding="utf-8")
    return path
