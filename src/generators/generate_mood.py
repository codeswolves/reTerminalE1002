"""
generate_mood.py
生成每日心情页面 (HTML) -> output/tasks/mood.html。

设计:
    - 一天一条: 心情档位(meta.MOOD_ORDER) + 可选的一句话记录, 存 data/mood.json
    - 点一下心情 emoji 即保存, 不设必填的一句话、不打分、不做趋势诊断
    - 月历回看 + 最近记录; 点任意一天可补记/改记/删除
    - 接口挂在 /mood_api/ (不是 /api/), 与灵感胶囊同样不进公网反代

用法:
    python src/generators/generate_mood.py
    python src/generators/generate_mood.py --open
"""

import argparse
import os
import sys
import webbrowser

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT_DIR = os.path.join(BASE_DIR, "output", "tasks")
os.makedirs(OUT_DIR, exist_ok=True)
OUT_HTML = os.path.join(OUT_DIR, "mood.html")

GEN_DIR = os.path.join(BASE_DIR, "src", "generators")
if GEN_DIR not in sys.path:
    sys.path.insert(0, GEN_DIR)
from meta import MOOD_FALLBACK, MOOD_META, MOOD_ORDER, js  # noqa: E402
from mood_store import read_moods  # noqa: E402

TPL = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>每日心情</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: #f5f6f8; color: #1f2733; min-height: 100vh; padding: 28px 20px 48px;
    font-family: -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", system-ui, sans-serif;
  }
  .wrap { max-width: 860px; margin: 0 auto; }
  .header { display: flex; align-items: flex-end; justify-content: space-between; gap: 14px; flex-wrap: wrap; margin-bottom: 18px; }
  .title { font-size: 26px; font-weight: 700; letter-spacing: 1px; }
  .subtitle { font-size: 13px; color: #5a6577; margin-top: 6px; }
  .nav { display: flex; flex-wrap: wrap; gap: 8px; }
  .nav a {
    background: #fff; color: #3b6fb0; border: 1px solid #c8d8ee; border-radius: 20px;
    padding: 7px 14px; font-size: 12.5px; font-weight: 600; text-decoration: none;
  }
  .nav a:hover { background: #e8eef8; border-color: #3b6fb0; }
  .panel {
    background: #fff; border: 1px solid #e3e8f0; border-radius: 12px;
    padding: 18px 20px; margin-bottom: 16px;
  }
  .panel h2 { font-size: 15px; font-weight: 700; margin-bottom: 4px; }
  .panel .hint { font-size: 12px; color: #8893a7; margin-bottom: 14px; }
  .day-label { font-size: 12px; color: #5a6577; margin-bottom: 10px; }
  .day-label b { color: #1f2733; }
  .mood-row { display: flex; flex-wrap: wrap; gap: 10px; }
  .mood-btn {
    background: #fafbfd; border: 1.5px solid #e3e8f0; border-radius: 12px;
    padding: 10px 14px; min-width: 96px; text-align: center; cursor: pointer;
    transition: all .15s; font-family: inherit;
  }
  .mood-btn:hover { border-color: #9db9e2; transform: translateY(-1px); }
  .mood-btn .em { display: block; font-size: 26px; line-height: 1.2; }
  .mood-btn .lb { display: block; font-size: 12px; color: #5a6577; margin-top: 3px; }
  .mood-btn.on { border-width: 2px; background: #f5f9ff; }
  .note-row { display: flex; gap: 10px; margin-top: 14px; }
  .note-row input {
    flex: 1; padding: 8px 12px; border: 1px solid #d8dee9; border-radius: 8px;
    font-size: 13px; font-family: inherit;
  }
  .btn {
    border: 1px solid #d8dee9; background: #fff; color: #3a4456; border-radius: 8px;
    padding: 8px 15px; font-size: 12.5px; cursor: pointer; white-space: nowrap; font-family: inherit;
  }
  .btn.primary { background: #3b6fb0; color: #fff; border-color: #3b6fb0; font-weight: 600; }
  .btn.primary:hover { background: #2d5a94; }
  .btn.danger:hover { color: #d6453d; border-color: #d6453d; }
  /* 月历 */
  .cal-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }
  .cal-title { font-size: 15px; font-weight: 700; }
  .cal-grid { display: grid; grid-template-columns: repeat(7, 1fr); gap: 6px; }
  .cal-wd { text-align: center; font-size: 11px; color: #8893a7; padding-bottom: 4px; }
  .cal-cell {
    min-height: 62px; border: 1px solid #e8edf5; border-radius: 9px; padding: 5px 6px;
    background: #fcfdff; cursor: pointer; transition: all .15s; text-align: left; font-family: inherit;
  }
  .cal-cell:hover { border-color: #9db9e2; }
  .cal-cell.blank { background: transparent; border-color: transparent; cursor: default; }
  .cal-cell.today { box-shadow: inset 0 0 0 1.5px #3b6fb0; }
  .cal-cell.sel { box-shadow: inset 0 0 0 2px #d29922; }
  .cal-cell .d { font-size: 11px; color: #8893a7; }
  .cal-cell .em { font-size: 20px; line-height: 1.3; margin-top: 2px; }
  /* 最近记录 */
  .rec { display: flex; align-items: center; gap: 12px; padding: 10px 0; border-bottom: 1px solid #eef1f6; }
  .rec:last-child { border-bottom: none; }
  .rec .em { font-size: 22px; flex: none; }
  .rec .dt { font-size: 12px; color: #8893a7; font-weight: 600; width: 88px; flex: none; }
  .rec .lb { font-size: 12px; font-weight: 600; width: 54px; flex: none; }
  .rec .tx { flex: 1; font-size: 13px; color: #3a4456; word-break: break-word; }
  .rec .del { border: none; background: none; cursor: pointer; opacity: .3; font-size: 13px; }
  .rec .del:hover { opacity: 1; color: #d6453d; }
  .empty { color: #8893a7; font-size: 13px; padding: 22px 0; text-align: center; }
  #toast {
    position: fixed; left: 50%; bottom: 34px; transform: translateX(-50%) translateY(14px);
    background: rgba(31,39,51,.93); color: #fff; font-size: 13px; padding: 10px 18px;
    border-radius: 10px; opacity: 0; pointer-events: none; transition: all .22s; z-index: 2000;
  }
  #toast.on { opacity: 1; transform: translateX(-50%) translateY(0); }
  #toast.ok { background: rgba(46,158,91,.95); }
  #toast.err { background: rgba(214,69,61,.95); }
  @media (max-width: 640px) {
    body { padding: 18px 14px 40px; }
    .title { font-size: 22px; }
    .panel { padding: 14px; }
    .mood-btn { flex: 1 1 28%; min-width: 0; padding: 8px 4px; }
    .cal-cell { min-height: 52px; }
    .note-row { flex-direction: column; }
    .rec .dt { width: 78px; }
  }
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <div>
      <div class="title">📔 每日心情</div>
      <div class="subtitle" id="subtitle"></div>
    </div>
    <div class="nav">
      <a href="tasks_view.html">任务清单</a>
      <a href="quadrant.html">四象限</a>
      <a href="task_flow.html">流程跟踪</a>
      <a href="project_index.html">项目管理</a>
      <a href="ideas.html">💡 灵感胶囊</a>
    </div>
  </div>

  <div class="panel">
    <h2 id="entry-title">今天</h2>
    <div class="hint">点一下心情即保存；一句话可随时补，不打分、不分析</div>
    <div class="day-label" id="entry-day"></div>
    <div class="mood-row" id="mood-btns"></div>
    <div class="note-row">
      <input type="text" id="note-input" maxlength="500" placeholder="一句话记录（可选，回车保存）">
      <button class="btn primary" onclick="saveNote()">保存记录</button>
    </div>
  </div>

  <div class="panel">
    <div class="cal-head">
      <div class="cal-title" id="cal-title"></div>
      <div style="display:flex;gap:8px">
        <button class="btn" onclick="shiftMonth(-1)">← 上个月</button>
        <button class="btn" onclick="shiftMonth(0)">本月</button>
        <button class="btn" onclick="shiftMonth(1)">下个月 →</button>
      </div>
    </div>
    <div class="cal-grid" id="cal-grid"></div>
  </div>

  <div class="panel">
    <h2>最近记录</h2>
    <div class="hint">按日期倒序，最多显示 14 条</div>
    <div id="records"></div>
  </div>
</div>

<div id="toast"></div>

<script>
const MOOD_ORDER = __MOOD_ORDER__;
const MOOD_META = __MOOD_META__;
const MOOD_FALLBACK = __MOOD_FALLBACK__;
const EMBEDDED_DAYS = __EMBEDDED_DAYS__;
let DAYS = EMBEDDED_DAYS;
let selDay = todayStr();
let calYear = new Date().getFullYear();
let calMonth = new Date().getMonth();

function pad(n) { return String(n).padStart(2, '0'); }
function todayStr() {
  const d = new Date();
  return d.getFullYear() + '/' + pad(d.getMonth() + 1) + '/' + pad(d.getDate());
}
function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}
function meta(m) { return MOOD_META[m] || MOOD_FALLBACK; }
let toastTimer = null;
function toast(msg, type) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.className = 'on' + (type ? ' ' + type : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = ''; }, 2600);
}

function loadData() {
  fetch('/mood_api/list').then(r => r.json()).then(d => {
    DAYS = (d && d.days) || {};
    render();
  }).catch(() => { DAYS = EMBEDDED_DAYS; render(); });
}

function post(path, payload, onOk) {
  fetch(path, {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload)
  }).then(r => r.json()).then(d => {
    if (d.ok) { onOk(d); } else { toast(d.error || '保存失败', 'err'); }
  }).catch(() => toast('连接服务器失败，请确认已启动 serve_task_flow.py', 'err'));
}

function render() {
  const keys = Object.keys(DAYS).sort();
  document.getElementById('subtitle').textContent =
    '已记录 ' + keys.length + ' 天' + (keys.length ? ' · 最近 ' + keys[keys.length - 1] : '');
  renderEntry();
  renderCalendar();
  renderRecords();
}

function renderEntry() {
  const cur = DAYS[selDay] || {};
  const isToday = selDay === todayStr();
  document.getElementById('entry-title').textContent = isToday ? '今天' : '补记 / 修改';
  document.getElementById('entry-day').innerHTML = '日期：<b>' + esc(selDay) + '</b>'
    + (isToday ? '' : ' <button class="btn" style="padding:3px 9px" onclick="selectDay(todayStr())">回到今天</button>');
  document.getElementById('note-input').value = cur.note || '';
  document.getElementById('mood-btns').innerHTML = MOOD_ORDER.map(m => {
    const mm = MOOD_META[m];
    const on = cur.mood === m;
    return '<button class="mood-btn' + (on ? ' on' : '') + '" style="'
      + (on ? 'border-color:' + mm.color + ';' : '') + '" onclick="pickMood(\'' + m + '\')">'
      + '<span class="em">' + mm.icon + '</span><span class="lb">' + m + '</span></button>';
  }).join('');
}

function pickMood(m) {
  const note = document.getElementById('note-input').value.trim();
  post('/mood_api/set', {day: selDay, mood: m, note: note}, () => {
    DAYS[selDay] = {mood: m, note: note};
    toast((selDay === todayStr() ? '今天' : selDay) + ' 已记为「' + m + '」', 'ok');
    render();
  });
}

function saveNote() {
  const cur = DAYS[selDay] || {};
  if (!cur.mood) { toast('请先点一个心情', 'err'); return; }
  const note = document.getElementById('note-input').value.trim();
  post('/mood_api/set', {day: selDay, mood: cur.mood, note: note}, () => {
    DAYS[selDay] = {mood: cur.mood, note: note};
    toast('记录已保存', 'ok');
    render();
  });
}

function selectDay(day) {
  selDay = day;
  const [y, m] = day.split('/').map(Number);
  calYear = y; calMonth = m - 1;
  render();
}

function shiftMonth(delta) {
  if (delta === 0) {
    const now = new Date();
    calYear = now.getFullYear(); calMonth = now.getMonth();
  } else {
    const d = new Date(calYear, calMonth + delta, 1);
    calYear = d.getFullYear(); calMonth = d.getMonth();
  }
  renderCalendar();
}

function renderCalendar() {
  document.getElementById('cal-title').textContent = calYear + ' 年 ' + (calMonth + 1) + ' 月';
  const first = new Date(calYear, calMonth, 1).getDay();
  const total = new Date(calYear, calMonth + 1, 0).getDate();
  const t = todayStr();
  let html = ['日','一','二','三','四','五','六'].map(w => '<div class="cal-wd">' + w + '</div>').join('');
  for (let i = 0; i < first; i++) html += '<div class="cal-cell blank"></div>';
  for (let d = 1; d <= total; d++) {
    const key = calYear + '/' + pad(calMonth + 1) + '/' + pad(d);
    const rec = DAYS[key];
    const mm = rec ? meta(rec.mood) : null;
    const cls = 'cal-cell' + (key === t ? ' today' : '') + (key === selDay ? ' sel' : '');
    const style = mm ? 'background:' + mm.color + '18;border-color:' + mm.color + '55;' : '';
    html += '<button class="' + cls + '" style="' + style + '" onclick="selectDay(\'' + key + '\')"'
      + (rec ? ' title="' + esc(rec.mood) + (rec.note ? ' · ' + esc(rec.note) : '') + '"' : '')
      + '><div class="d">' + d + '</div>'
      + (mm ? '<div class="em">' + mm.icon + '</div>' : '') + '</button>';
  }
  document.getElementById('cal-grid').innerHTML = html;
}

function renderRecords() {
  const keys = Object.keys(DAYS).sort().reverse().slice(0, 14);
  if (!keys.length) {
    document.getElementById('records').innerHTML = '<div class="empty">还没有记录，点一下上面的心情开始吧</div>';
    return;
  }
  document.getElementById('records').innerHTML = keys.map(k => {
    const r = DAYS[k];
    const mm = meta(r.mood);
    return '<div class="rec">'
      + '<span class="em">' + mm.icon + '</span>'
      + '<span class="dt">' + esc(k) + '</span>'
      + '<span class="lb" style="color:' + mm.color + '">' + esc(r.mood) + '</span>'
      + '<span class="tx">' + (r.note ? esc(r.note) : '<span style="color:#b0b8c6">—</span>') + '</span>'
      + '<button class="del" title="删除" onclick="delDay(\'' + k + '\')">🗑️</button>'
      + '</div>';
  }).join('');
}

function delDay(day) {
  post('/mood_api/delete', {day: day}, () => {
    delete DAYS[day];
    toast('已删除 ' + day, 'ok');
    render();
  });
}

render();
loadData();
</script>
</body>
</html>
"""


def build_html(days):
    return (TPL
            .replace("__MOOD_ORDER__", js(MOOD_ORDER))
            .replace("__MOOD_META__", js(MOOD_META))
            .replace("__MOOD_FALLBACK__", js(MOOD_FALLBACK))
            .replace("__EMBEDDED_DAYS__", js(days)))


def main():
    parser = argparse.ArgumentParser(description="生成每日心情页面")
    parser.add_argument("--open", action="store_true", help="生成后打开浏览器")
    args = parser.parse_args()
    days = read_moods()
    with open(OUT_HTML, "w", encoding="utf-8") as f:
        f.write(build_html(days))
    print(f"[完成] 已生成: {OUT_HTML}\n       已记录 {len(days)} 天")
    if args.open:
        webbrowser.open("file:///" + OUT_HTML.replace("\\", "/"))


if __name__ == "__main__":
    main()
