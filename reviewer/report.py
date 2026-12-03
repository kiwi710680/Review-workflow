"""HTML 審查報告。章節順序（使用者 2026-12-03 指定）：四位委員 → 修改建議 → 十大重點 → 架構對應矩陣
（機器人稿件對照的依據）→ 新穎性 → 硬性檢查 → 需作者補充；最後是用量。
每節開頭有一個預設收合的「總結」，不另外做一個彙總所有步驟的區塊。修改建議依順序編號（建議 1、2…，錨點 #rv-N）。
一致性與引用提醒（委員 flags、建議沒涵蓋的細項、機器人自己的用詞、找不到原文的矩陣引用）不放進報告，
只留在 review.json 給 AI 自己核對（reviews.*.flags、revision.uncovered_items、revision.self_tone、matrix 各格 quote_verified）。
可從 review.json 重新產生（python -m reviewer render review.json）。"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from jinja2 import Environment

from .backends_alt import DATA_NOTES

ICON = {"ok": "✅", "partial": "⚠️", "miss": "❌"}
ST = {"met": "達成", "partial": "部分", "unmet": "未達", "na": "無資料"}
JUDGE = {"strong": "強項", "adequate": "尚可", "weak": "弱項", "na": "無資料"}
VERDICT = {"red": ("🔴 已有相同研究", "bad"), "yellow": ("🟡 部分相同，需寫出差異", "warn"),
           "green": ("🟢 未見相同（請確認不是搜太窄）", "ok"), "unknown": ("無法判斷", "info")}
HC = {"ok": "通過", "warn": "提醒", "fail": "有問題", "info": "資訊"}
# 連動修改總表：依修改建議的 linked 欄位，按要同步修改的部位分組（程式彙整，不呼叫模型）
LINK_GROUPS = [("中英文摘要", ("摘要", "abstract")), ("題目與 Aim", ("題目", "計畫名稱", "aim", "子題", "目的")),
               ("架構圖", ("架構圖", "流程圖", "研究架構", "示意圖", "figure")), ("甘特圖與時程", ("甘特", "時程", "進度", "里程碑")),
               ("經費與人力", ("經費", "預算", "人事", "人力", "助理")),
               ("研究方法", ("方法", "分析", "樣本", "統計", "設計")), ("預期成果", ("預期成果", "產出", "成果"))]


def linked_groups(revisions: list[dict]) -> list[dict]:
    groups = []
    for name, words in LINK_GROUPS:
        rows = [x for x in revisions if x.get("linked") and any(w in x["linked"].lower() for w in words)]
        if rows:
            groups.append({"name": name, "rows": rows})
    return groups

TEMPLATE = r"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>審查報告｜{{ title }}</title>
<style>
:root{--bg:#f4f5f7;--card:#fff;--fg:#1a2130;--muted:#5c6577;--line:#dde1e8;--soft:#eef1f5;--ink:#1e3a8a;--ink-soft:#e8eefc;
--bad:#b42318;--bad-soft:#fdecea;--warn:#8a5a00;--warn-soft:#fdf3dc;--ok:#1f7a4d;--ok-soft:#e3f4ea;
--sans:"Noto Sans TC","Microsoft JhengHei","PingFang TC",system-ui,sans-serif;--mono:ui-monospace,Consolas,monospace}
@media (prefers-color-scheme:dark){:root{--bg:#10141b;--card:#181e28;--fg:#e6e9ef;--muted:#9aa3b3;--line:#2b3340;--soft:#1f2632;
--ink:#a9c1ff;--ink-soft:#1c2740;--bad:#ff8a7a;--bad-soft:#3a1d1a;--warn:#f0c46a;--warn-soft:#352a14;--ok:#7fd3a6;--ok-soft:#14301f}}
*{box-sizing:border-box}[hidden]{display:none!important}html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.7 var(--sans);padding:0 16px}
.wrap{max-width:70rem;margin:0 auto;padding:1.5rem 0 4rem;display:flex;flex-direction:column;gap:1.2rem}
h1{font-size:1.55rem;margin:.1rem 0;line-height:1.35}h2{font-size:1.18rem;margin:0}h3{font-size:.98rem;margin:0}p{margin:0}
a{color:var(--ink)}.muted{color:var(--muted);font-size:.85rem}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:1.05rem 1.2rem;display:flex;flex-direction:column;gap:.75rem;min-width:0}
.card>header{display:flex;justify-content:space-between;align-items:baseline;gap:1rem;flex-wrap:wrap}
nav.toc{position:sticky;top:0;z-index:5;background:var(--bg);padding:.45rem 0;display:flex;gap:.35rem;flex-wrap:wrap;border-bottom:1px solid var(--line)}
nav.toc a{font-size:.8rem;text-decoration:none;color:var(--muted);padding:.1rem .6rem;border-radius:999px;border:1px solid var(--line);background:var(--card)}
.note{font-size:.85rem;padding:.45rem .8rem;border-radius:8px;background:var(--ink-soft)}.note.w{background:var(--warn-soft)}
.pred{font-size:1.6rem;font-weight:800}.pred.通過{color:var(--ok)}.pred.邊緣{color:var(--warn)}.pred.不通過{color:var(--bad)}
.pill{display:inline-block;font-size:.74rem;padding:0 .5rem;border-radius:999px;line-height:1.75;white-space:nowrap;background:var(--soft);color:var(--muted)}
.p-bad,.致命,.unmet,.fail,.miss{background:var(--bad-soft);color:var(--bad)}.p-warn,.重要,.partial,.warn{background:var(--warn-soft);color:var(--warn)}
.p-ok,.小修,.met,.ok{background:var(--ok-soft);color:var(--ok)}.p-info,.na,.info{background:var(--ink-soft);color:var(--ink)}
.rev{border:1px solid var(--line);border-left:4px solid var(--ok);border-radius:8px;padding:.75rem .9rem;display:flex;flex-direction:column;gap:.35rem}
.rev.致命{border-left-color:var(--bad);background:var(--card)}.rev.重要{border-left-color:var(--warn);background:var(--card)}.rev.小修{background:var(--card)}
.meta{display:flex;gap:.4rem;flex-wrap:wrap;align-items:center;font-size:.8rem;color:var(--muted)}
blockquote{margin:0;padding:.3rem .7rem;border-left:3px solid var(--line);color:var(--muted);font-size:.86rem;background:var(--soft);border-radius:0 6px 6px 0}
.ex{white-space:pre-wrap;background:var(--ok-soft);padding:.4rem .7rem;border-radius:6px;font-size:.9rem}
.list{display:flex;flex-direction:column;gap:.6rem}
.grid2{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(20rem,100%),1fr));gap:.7rem}
.filters{display:flex;gap:.35rem;flex-wrap:wrap}
.chip{font:inherit;font-size:.8rem;border:1px solid var(--line);background:var(--card);color:var(--fg);padding:.12rem .7rem;border-radius:999px;cursor:pointer}
.chip[aria-pressed="true"]{background:var(--ink);color:var(--card);border-color:var(--ink)}
.tbl{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:.86rem}
th,td{border-bottom:1px solid var(--line);padding:.4rem .55rem;text-align:left;vertical-align:top}
th{color:var(--muted);font-weight:600;font-size:.77rem;background:var(--soft)}td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.mx td{min-width:9rem}.mx td:first-child{min-width:8rem;font-weight:600}
details{border:1px solid var(--line);border-radius:8px;padding:.5rem .8rem}summary{cursor:pointer;font-weight:600}
.tabs{display:flex;gap:.35rem;flex-wrap:wrap}.tab{font:inherit;font-size:.85rem;border:1px solid var(--line);background:var(--card);color:var(--fg);padding:.25rem .8rem;border-radius:8px;cursor:pointer}
.tab[aria-selected="true"]{border-color:var(--ink);color:var(--ink);font-weight:700}
.flag{color:var(--bad);font-size:.9rem}.gray{display:flex;gap:.5rem;flex-wrap:wrap}.gray img{max-width:220px;border:1px solid var(--line)}
footer{font-size:.8rem;color:var(--muted)}
details.sum{background:var(--ink-soft);border-color:transparent;display:flex;flex-direction:column;gap:.5rem}
details.sum>summary{color:var(--ink)}details.sum>summary .muted{font-weight:400;margin-left:.4rem}
details.sum[open]>summary{margin-bottom:.4rem}details.sum ul{margin:.2rem 0 0;padding-left:1.1rem}
.no{font-weight:800;color:var(--ink);font-variant-numeric:tabular-nums}.rev{scroll-margin-top:5.5rem}
.strip{display:flex;gap:.4rem 1.2rem;flex-wrap:wrap;align-items:baseline;margin-top:.3rem}.strip .pred{font-size:1.15rem}
button:focus-visible,a:focus-visible{outline:2px solid var(--ink);outline-offset:2px}
@media print{nav.toc,.filters,.tabs{display:none}.panel[hidden]{display:block!important}body{background:#fff}}
</style></head><body><div class="wrap">

<header>
  <div class="muted">國科會計畫審查機器人 v{{ r.bot_version }}{% if r.bot_frozen %}（凍結版本）{% endif %} · {{ r.spec }} · {{ r.generated }}</div>
  <h1>審查報告：{{ title }}</h1>
  <div class="muted">檔案：{{ r.files|join('、') }} · 模型：{{ r.backend }}{% if r.model %}（{{ r.model }}）{% endif %} · 耗時 {{ r.elapsed_seconds // 60 }} 分 {{ r.elapsed_seconds % 60 }} 秒{% if r.start_year %} · 計畫起始 {{ r.start_year }}{% endif %}</div>
  <div class="strip"><span class="pred {{ rev.prediction }}">預測：{{ rev.prediction }}</span><span>四位委員平均 <b>{{ panel.total if panel.total is not none else '—' }}</b> 分</span><span class="muted">預測只供 demo 對照，主持人表現未納入；理由在「修改建議」的總結</span></div>
</header>
<nav class="toc"><a href="#cm">四位委員</a><a href="#rv">修改建議</a><a href="#pt">十大重點</a><a href="#mx">架構矩陣</a><a href="#nv">新穎性</a><a href="#hc">硬性檢查</a><a href="#na">需作者補充</a></nav>

<div class="note w"><b>本工具未經正式驗證。</b>分數只用來排出最需要修改的地方，重點是評語與架構。只用於團隊自己的草稿；國科會規定不可將計畫書上傳 AI 工具，擔任委員時收到的他人計畫不可使用。</div>
{% if r.backend == 'offline' %}<div class="note w"><b>離線測試模式：</b>委員評分、矩陣與建議是隨機產生的，只用來看流程；硬性檢查是真的，PubMed 沒有檢索。</div>{% endif %}
{% if data_note %}<div class="note"><b>資料去向：</b>{{ data_note }}{% if r.novelty_search.tiers %} PubMed 檢索只送出英文關鍵字到 NCBI。{% endif %}</div>{% endif %}

<section class="card" id="cm">
  <header><h2>四位委員意見</h2><span class="muted">平均 {{ panel.total if panel.total is not none else '—' }} 分</span></header>
  <details class="sum"><summary>總結<span class="muted">{% for k, v in reviews.items() %}{{ k }} {{ v.total if v.total is not none else '—' }}（{{ v.recommend }}）{% if not loop.last %} · {% endif %}{% endfor %}{% if panel.divergence %} · 意見分歧{% endif %}</span></summary>
    <div class="tbl"><table><thead><tr><th>委員</th><th>總分</th><th>建議</th><th>最主要的優點</th><th>最主要的缺點</th></tr></thead><tbody>
    {% for k, v in reviews.items() %}<tr><td>{{ v.name }}</td><td class="n">{{ v.total if v.total is not none else '—' }}</td><td>{{ v.recommend }}</td><td>{{ v.strengths[0] if v.strengths else '—' }}</td><td>{{ v.weaknesses[0] if v.weaknesses else '—' }}</td></tr>{% endfor %}
    </tbody></table></div>
    {% if panel.excluded %}<p class="flag">委員 {{ panel.excluded|join('、') }} 沒有可計分的細項，平均只含 {{ reviews|length - panel.excluded|length }} 位。</p>{% endif %}
    {% if panel.divergence %}<p class="flag">意見分歧：最高與最低差 {{ panel.divergence.spread }} 分{% if panel.divergence.points %}，分歧在{% for p in panel.divergence.points %} 第 {{ p.no }} 點 {{ p.name }}（{{ p.min }}–{{ p.max }}）{% endfor %}{% endif %}。</p>{% endif %}
  </details>
  <div class="tabs" role="tablist">{% for k, v in reviews.items() %}<button class="tab" role="tab" data-tab="{{ k }}" aria-selected="{{ 'true' if loop.first else 'false' }}">{{ v.name }} · {{ v.total if v.total is not none else '—' }} · {{ v.recommend }}</button>{% endfor %}</div>
  {% for k, v in reviews.items() %}<div class="panel" data-panel="{{ k }}" {% if not loop.first %}hidden{% endif %}>
    <p class="muted">背景：{{ v.background }}</p>
    <div class="grid2"><div><h3>優點</h3><ul style="margin:0;padding-left:1.1rem">{% for s in v.strengths %}<li>{{ s }}</li>{% endfor %}</ul></div>
      <div><h3>缺點</h3><ul style="margin:0;padding-left:1.1rem">{% for s in v.weaknesses %}<li>{{ s }}</li>{% endfor %}</ul></div></div>
    <div class="tbl"><table><thead><tr><th>重點</th><th>分數</th><th>評價</th><th>評語</th></tr></thead><tbody>
    {% for p in points %}{% set pc = v.point_comments.get(p.no) or v.point_comments.get(p.no|string) or {} %}<tr><td>{{ p.no }}. {{ p.name }}</td><td class="n">{{ v.points[p.no] if v.points[p.no] is not none else '—' }}</td><td>{{ judge.get(pc.judgement, '—') }}</td><td>{{ pc.comment }}</td></tr>{% endfor %}
    </tbody></table></div>
  </div>{% endfor %}
</section>

{% set revs = rev.revisions or [] %}{% set fat = revs|selectattr('priority','equalto','致命')|list %}
<section class="card" id="rv">
  <header><h2>修改建議</h2><span class="muted" id="rv-count"></span></header>
  <details class="sum"><summary>總結<span class="muted">共 {{ revs|length }} 條{% for p in ['致命','重要','小修'] %} · {{ p }} {{ revs|selectattr('priority','equalto',p)|list|length }}{% endfor %}</span></summary>
    <p><b>總評：</b>{{ rev.summary }}</p>
    <p class="muted"><b>預測「{{ rev.prediction }}」的理由：</b>{{ rev.prediction_reason }}</p>
    {% if fat %}<div><h3>先改這幾條（致命）</h3><ul>{% for x in fat %}<li><a href="#rv-{{ x.no }}">建議 {{ x.no }}</a>：{{ x.item_label }}{% if x.page and x.page > 0 %}（第 {{ x.page }} 頁）{% endif %}</li>{% endfor %}</ul></div>{% endif %}
    {% if rev.keep %}<div><h3>建議保留的優點</h3><ul>{% for k in rev.keep %}<li>{{ k.text }}{% if k.page %}（第 {{ k.page }} 頁）{% endif %}</li>{% endfor %}</ul></div>{% endif %}
  </details>
  <div class="filters"><button class="chip" data-v="all" aria-pressed="true">全部</button>{% for p in ['致命','重要','小修'] %}<button class="chip" data-v="{{ p }}" aria-pressed="false">{{ p }}（{{ revs|selectattr('priority','equalto',p)|list|length }}）</button>{% endfor %}</div>
  <div class="list" id="rv-list">{% for x in revs %}
    <article class="rev {{ x.priority }}" data-p="{{ x.priority }}" id="rv-{{ x.no }}">
      <div class="meta"><span class="no">建議 {{ x.no }}</span><span class="pill {{ x.priority }}">{{ x.priority }}</span><b>{{ x.item_label }}</b><span>·</span>
        <span>{% if x.page and x.page > 0 %}第 {{ x.page }} 頁{% elif x.page == 0 and r.attachments and x.quote %}摘要{% else %}未標頁{% endif %}</span><span>·</span><span>{{ x.action }}</span><span>·</span><span>工作量 {{ x.effort }}</span>
        {% if x.item_ids %}<span>·</span><span>{{ x.item_ids|join('、') }}</span>{% endif %}</div>
      {% if x.quote %}<blockquote>{{ x.quote }}</blockquote>{% endif %}
      <p><b>問題：</b>{{ x.problem }}</p>
      {% if x.example %}<div><b>改寫範例：</b><div class="ex">{{ x.example }}</div></div>{% endif %}
      {% if x.linked %}<p class="muted"><b>連動修改：</b>{{ x.linked }}</p>{% endif %}
      {% if x.priority_note %}<p class="muted">{{ x.priority_note }}</p>{% endif %}
    </article>{% else %}<p>沒有修改建議。</p>{% endfor %}</div>
  {% if link_groups %}<details class="linked"><summary><b>連動修改總表</b>（改完上面的建議後，逐項確認這些部位也同步改了）</summary>
  <div class="tbl"><table><thead><tr><th>要同步的部位</th><th>來自哪條建議</th><th>要同步改什麼</th></tr></thead><tbody>
  {% for g in link_groups %}{% for x in g.rows %}<tr>{% if loop.first %}<td rowspan="{{ g.rows|length }}"><b>{{ g.name }}</b></td>{% endif %}<td><a href="#rv-{{ x.no }}">建議 {{ x.no }}</a> <span class="pill {{ x.priority }}">{{ x.priority }}</span> {{ x.item_label }}{% if x.page and x.page > 0 %}（第 {{ x.page }} 頁）{% endif %}</td><td>{{ x.linked }}</td></tr>{% endfor %}{% endfor %}
  </tbody></table></div></details>{% endif %}
</section>

<section class="card" id="pt">
  <header><h2>十大重點評分</h2><span class="muted">每點 10 分；細項達成全拿、部分拿一半、未達 0；無資料不計入</span></header>
  <details class="sum"><summary>總結<span class="muted">{% if low_points %}最低：{% for p in low_points %}第 {{ p.no }} 點 {{ p.name }}（{{ panel.point_avg[p.no] }}）{% if not loop.last %}、{% endif %}{% endfor %}{% else %}沒有可計分的重點{% endif %}{% if panel.fatal_gaps %} · ★ 致命缺口 {{ panel.fatal_gaps|length }} 項{% endif %}</span></summary>
    {% if low_points %}<div><h3>平均最低的重點</h3><ul>{% for p in low_points %}<li>第 {{ p.no }} 點 {{ p.name }}：平均 {{ panel.point_avg[p.no] }} 分</li>{% endfor %}</ul></div>{% endif %}
    <div><h3>★ 致命缺口</h3>{% if panel.fatal_gaps %}<ul>{% for i in panel.fatal_gaps %}<li>{{ items[i].point }}. {{ items[i].point_name }}：{{ items[i].text }}</li>{% endfor %}</ul>{% else %}<p class="muted">沒有共識未達的致命細項。</p>{% endif %}</div>
  </details>
  <div class="tbl"><table><thead><tr><th>重點</th>{% for k in reviews %}<th>{{ k }}</th>{% endfor %}<th>平均</th></tr></thead><tbody>
  {% for p in points %}<tr><td>{{ p.no }}. {{ p.name }}</td>{% for k, v in reviews.items() %}<td class="n">{{ v.points[p.no] if v.points[p.no] is not none else '—' }}</td>{% endfor %}<td class="n"><b>{{ panel.point_avg[p.no] if panel.point_avg[p.no] is not none else '—' }}</b></td></tr>{% endfor %}
  <tr><td><b>總分</b></td>{% for k, v in reviews.items() %}<td class="n"><b>{{ v.total if v.total is not none else '—' }}</b></td>{% endfor %}<td class="n"><b>{{ panel.total if panel.total is not none else '—' }}</b></td></tr>
  </tbody></table></div>
  {% for p in points %}<details><summary>{{ p.no }}. {{ p.name }}　平均 {{ panel.point_avg[p.no] if panel.point_avg[p.no] is not none else '—' }}</summary>
    <div class="tbl"><table><thead><tr><th>細項（權重）</th><th>共識</th>{% for k in reviews %}<th>{{ k }}</th>{% endfor %}</tr></thead><tbody>
    {% for it in p['items'] %}{% set c = panel.consensus[it.id] %}<tr><td>{{ it.id }} {{ it.text }}（{{ it.weight }}）{% if it.fatal %} <span class="pill p-bad">★ 致命</span>{% endif %}</td>
      <td><span class="pill {{ c.status }}">{{ st[c.status] }}</span></td>
      {% for k, v in reviews.items() %}{% set x = v['items'][it.id] %}<td><span class="pill {{ x.status }}" title="{{ x.note }}">{{ st[x.status] }}</span>{% if x.page %} <span class="muted">p.{{ x.page }}</span>{% endif %}<div class="muted">{{ x.note }}</div></td>{% endfor %}</tr>{% endfor %}
    </tbody></table></div></details>{% endfor %}
</section>

<section class="card" id="mx">
  <header><h2>架構對應矩陣</h2><span class="muted">機器人稿件對照的依據 · ✅ 清楚 · ⚠️ 模糊 · ❌ 找不到</span></header>
  {% set mq = matrix.main_question %}
  <details class="sum"><summary>總結<span class="muted">C0 主問題 {{ icon.get(mq.status, '—') }} · {{ aim_counts|length }} 個子問題 · ✅ {{ mx_count.get('ok', 0) }} ⚠️ {{ mx_count.get('partial', 0) }} ❌ {{ mx_count.get('miss', 0) }}</span></summary>
    {% if aim_counts %}<div class="tbl"><table><thead><tr><th>子問題／Aim</th><th>✅ 清楚</th><th>⚠️ 模糊</th><th>❌ 找不到</th></tr></thead><tbody>
    {% for a in aim_counts %}<tr><td>{{ a.label }}</td><td class="n">{{ a.c.get('ok', 0) }}</td><td class="n">{{ a.c.get('partial', 0) }}</td><td class="n">{{ a.c.get('miss', 0) }}</td></tr>{% endfor %}
    </tbody></table></div>{% endif %}
    {% if matrix.orphans %}<p>孤兒段落 {{ matrix.orphans|length }} 處（下方有頁碼）。</p>{% endif %}
  </details>
  <p><b>C0 主問題 {{ icon.get(mq.status, '') }}</b>　題目：{{ mq.title_sentence }}｜摘要：{{ mq.abstract_sentence }}｜目的：{{ mq.aim_sentence }}</p>
  {% if mq.note %}<p class="muted">{{ mq.note }}</p>{% endif %}
  <div class="tbl"><table class="mx"><thead><tr><th>C1 子問題／Aim</th>{% for c in cells %}<th>{{ c }} {{ cell_label[c] }}</th>{% endfor %}</tr></thead><tbody>
  {% for a in matrix.aims %}<tr><td>{{ a.label }}{% if a.page %}<div class="muted">第 {{ a.page }} 頁</div>{% endif %}</td>
    {% for c in cells %}{% set v = a.cells[c] %}<td>{{ icon.get(v.status, '') }} {{ v.text }}{% if v.page %} <span class="muted">（p.{{ v.page }}）</span>{% endif %}</td>{% endfor %}</tr>{% else %}<tr><td colspan="8">沒有抽出子問題。</td></tr>{% endfor %}
  </tbody></table></div>
  <div class="grid2">
    <div><h3>年期壓力測試</h3><p>{{ matrix.stress_test }}</p></div>
    <div><h3>孤兒段落</h3>{% if matrix.orphans %}<ul style="margin:0;padding-left:1.1rem">{% for o in matrix.orphans %}<li>第 {{ o.page }} 頁：{{ o.note }}</li>{% endfor %}</ul>{% else %}<p class="muted">沒有。</p>{% endif %}</div>
    <div><h3>用詞對仗 {{ icon.get(matrix.wording_parallel.status, '') }}</h3><p>{{ matrix.wording_parallel.note }}</p></div>
    <div><h3>架構圖與內文 {{ icon.get(matrix.figure_text_check.status, '') }}</h3><p>{{ matrix.figure_text_check.note }}</p></div>
  </div>
</section>

<section class="card" id="nv">
  <header><h2>新穎性檢索（PubMed）</h2><span class="pill {{ verdict[1] }}">{{ verdict[0] }}</span></header>
  {% set cited = (nov.closest or [])|selectattr('record.cited_in_proposal')|list|length %}
  <details class="sum"><summary>總結<span class="muted">{{ verdict[0] }} · 最相近 {{ (nov.closest or [])|length }} 篇（已引用 {{ cited }}）· 可能遺漏 {{ (nov.missing_key_refs or [])|length }} 篇</span></summary>
    <p>{{ nov.verdict_reason }}</p>
    {% if nov.suggestion %}<p><b>建議：</b>{{ nov.suggestion }}</p>{% endif %}
  </details>
  {% if nov.closest %}<div class="tbl"><table><thead><tr><th>最相近研究</th><th>已引用</th><th>相同</th><th>本計畫不同</th></tr></thead><tbody>
  {% for c in nov.closest %}<tr><td><a href="{{ c.record.url }}" target="_blank" rel="noopener">{{ c.record.title }}</a><div class="muted">{{ c.record.first_author }} {{ c.record.year }} · {{ c.record.journal }} · PMID {{ c.pmid }}</div></td>
    <td>{{ '✅' if c.record.cited_in_proposal else '❌' }}</td><td>{{ c.same|join('、') }}</td><td>{{ c.different|join('、') }}</td></tr>{% endfor %}</tbody></table></div>{% endif %}
  {% if nov.missing_key_refs %}<div><h3>可能遺漏的關鍵文獻</h3><ul style="margin:0;padding-left:1.1rem">{% for m in nov.missing_key_refs %}<li><a href="{{ m.record.url }}" target="_blank" rel="noopener">{{ m.record.first_author }} {{ m.record.year }}. {{ m.record.title }}</a>：{{ m.why }}</li>{% endfor %}</ul></div>{% endif %}
  <details><summary>檢索式與所有結果（{{ ns.records|length }} 篇）</summary>
    {% if ns.concepts %}<p class="muted">概念：{% for k in ['P','E','C','O','D'] %}{% if ns.concepts.get(k) %}{{ k }}＝{{ ns.concepts[k]|join('、') }}　{% endif %}{% endfor %}</p>{% endif %}
    <div class="tbl"><table><thead><tr><th>層級</th><th>筆數</th><th>檢索式</th></tr></thead><tbody>{% for t in ns.tiers %}<tr><td>{{ t.tier }}</td><td class="n">{{ t.count if t.count is not none else '失敗' }}</td><td style="font-family:var(--mono);font-size:.75rem;word-break:break-all">{{ t.query }}</td></tr>{% endfor %}</tbody></table></div>
    <ul style="padding-left:1.1rem">{% for p, rec in ns.records.items() %}<li><a href="{{ rec.url }}" target="_blank" rel="noopener">{{ rec.title }}</a> <span class="muted">{{ rec.first_author }} {{ rec.year }} · {{ rec.journal }}{% if rec.cited_in_proposal %} · 已引用{% endif %}</span></li>{% endfor %}</ul>
  </details>
  {% if ns.error %}<p class="muted">{{ ns.error }}</p>{% endif %}
</section>

<section class="card" id="hc">
  <header><h2>自動硬性檢查</h2><span class="muted">程式判定，每次相同；可能誤判</span></header>
  <details class="sum"><summary>總結<span class="muted">{% for s in ['fail','warn','ok','info'] %}{{ hcl[s] }} {{ hc_count.get(s, 0) }}{% if not loop.last %} · {% endif %}{% endfor %}</span></summary>
    {% set probs = hc['items']|selectattr('status','in',['fail','warn'])|list %}
    {% if probs %}<ul>{% for i in probs %}<li><span class="pill {{ i.status }}">{{ hcl[i.status] }}</span> {{ i.title }}（第 {{ i.point }} 點）</li>{% endfor %}</ul>{% else %}<p>沒有「有問題」或「提醒」的項目。</p>{% endif %}
  </details>
  <div class="tbl"><table><thead><tr><th>結果</th><th>項目</th><th>相關重點</th><th>說明</th></tr></thead><tbody>
  {% for i in hc['items'] %}<tr><td><span class="pill {{ i.status }}">{{ hcl[i.status] }}</span></td><td>{{ i.title }}</td><td>第 {{ i.point }} 點</td><td>{{ i.detail }}</td></tr>{% endfor %}</tbody></table></div>
  {% if gray %}<details><summary>灰階預覽（{{ gray|length }} 頁）</summary><div class="gray">{% for g in gray %}<img src="gray_pages/{{ g }}" alt="灰階預覽 {{ g }}">{% endfor %}</div></details>{% endif %}
</section>

<section class="card" id="na"><header><h2>需作者補充的資料</h2><span class="muted">共 {{ (rev.need_from_author or [])|length }} 項</span></header>
  {% if rev.need_from_author %}<ul style="margin:0;padding-left:1.1rem">{% for n in rev.need_from_author %}<li>{{ n }}</li>{% endfor %}</ul>{% else %}<p class="muted">沒有。</p>{% endif %}
</section>

<section class="card"><header><h2>用量</h2></header><div class="tbl"><table><thead><tr><th>步驟</th><th>秒數</th><th>輸入</th><th>輸出</th></tr></thead><tbody>
{% for u in r.usage %}<tr><td>{{ u.step }}</td><td class="n">{{ u.seconds }}</td><td class="n">{{ u.input_tokens if u.input_tokens is defined else '—' }}</td><td class="n">{{ u.output_tokens if u.output_tokens is defined else '—' }}</td></tr>{% endfor %}
</tbody></table></div></section>

<footer>依據：整合規格 v1（十大重點、架構對應矩陣、四位委員、修改建議格式、語氣對照表；config/references）。程式：Grade agent 流程＋同事 hard_checks／pubmed_search 腳本。</footer>
</div>
<script>
(function(){var items=[].slice.call(document.querySelectorAll('#rv-list .rev'));var cnt=document.getElementById('rv-count');
function apply(v){var n=0;items.forEach(function(e){var ok=v==='all'||e.dataset.p===v;e.hidden=!ok;if(ok)n++;});cnt.textContent='顯示 '+n+' / '+items.length+' 條';}
document.querySelectorAll('.chip').forEach(function(b){b.addEventListener('click',function(){document.querySelectorAll('.chip').forEach(function(x){x.setAttribute('aria-pressed',x===b?'true':'false')});apply(b.dataset.v);});});
document.querySelectorAll('.tab').forEach(function(t){t.addEventListener('click',function(){document.querySelectorAll('.tab').forEach(function(x){x.setAttribute('aria-selected',x===t?'true':'false')});
document.querySelectorAll('.panel').forEach(function(p){p.hidden=p.dataset.panel!==t.dataset.tab;});});});document.querySelectorAll('a[href^="#rv-"]').forEach(function(a){a.addEventListener('click',function(){var all=document.querySelector('.chip[data-v="all"]');if(all)all.click();});});
apply('all');})();
</script></body></html>"""


def render(r: dict, cfg: dict, out_dir: Path) -> str:
    from .stages import CELL_LABEL, CELLS

    points = cfg["checklist"]["points"]
    reviews = r["reviews"]
    for v in reviews.values():  # JSON 讀回時 key 會變字串
        v["points"] = {int(k): s for k, s in v["points"].items()}
        v["point_comments"] = {int(k): s for k, s in (v.get("point_comments") or {}).items()}
    panel = r["panel"]
    panel["point_avg"] = {int(k): s for k, s in panel["point_avg"].items()}
    gray_dir = Path(out_dir) / "gray_pages"
    gray = sorted(p.name for p in gray_dir.glob("*.png")) if gray_dir.exists() else []
    title = next((f for f in r["files"] if "摘要" not in f), r["files"][0])
    revisions = r["revision"].get("revisions") or []
    for i, x in enumerate(revisions, 1):  # 固定編號：建議 N，篩選時不變
        x["no"] = i
    # 各節「總結」用的數字（程式計算，不呼叫模型）
    avg = panel["point_avg"]
    low_points = sorted((p for p in points if avg.get(p["no"]) is not None), key=lambda p: avg[p["no"]])[:3]
    aims = r["matrix"].get("aims") or []
    aim_counts = [{"label": a["label"], "c": Counter(c.get("status") for c in a["cells"].values())} for a in aims]
    mx_count = sum((x["c"] for x in aim_counts), Counter())
    hc_count = Counter(i["status"] for i in r["hard_checks"].get("items", []))
    return Environment(autoescape=True).from_string(TEMPLATE).render(
        r=r, title=title, rev=r["revision"], panel=panel, reviews=reviews, matrix=r["matrix"], nov=r["novelty"],
        ns=r["novelty_search"], hc=r["hard_checks"], points=points, items=cfg["items"], cells=CELLS,
        cell_label=CELL_LABEL, icon=ICON, st=ST, judge=JUDGE, hcl=HC, gray=gray,
        verdict=VERDICT.get(r["novelty"].get("verdict"), VERDICT["unknown"]), data_note=DATA_NOTES.get(r["backend"]),
        link_groups=linked_groups(revisions), low_points=low_points, aim_counts=aim_counts, mx_count=mx_count,
        hc_count=hc_count)


def write(r: dict, cfg: dict, out_dir: Path) -> Path:
    path = Path(out_dir) / "審查報告.html"
    path.write_text(render(r, cfg, out_dir), encoding="utf-8")
    return path


def rerender(json_path: Path) -> Path:
    from .stages import load_config

    r = json.loads(Path(json_path).read_text(encoding="utf-8"))
    return write(r, load_config(), Path(json_path).parent)
