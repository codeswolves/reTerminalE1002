"""
generate_kid_study.py
生成「小猫学习打卡」页面 (HTML) -> output/tasks/lmm.html。

给四岁小朋友用: 粉色卡通小猫基调、大按钮、点一下就记上、不打分不排名。
    - 陪伴角色与学习任务解耦: 点任意小动物/小狗/公主, 右侧就显示它陪着
    - 每天学了啥: 12 个预设活动点选(多选, 即时保存)
    - 贴纸: 小朋友自己给今天挑一个贴纸
    - 家长备注: 一句话补充说明
    - 打卡小日历 + 最近记录: 看得到自己每天的点滴

接口挂在 /kid_api/ (不是 /api/, 不进公网反代), 与心情页同样保护隐私。

用法:
    python src/generators/generate_kid_study.py
    python src/generators/generate_kid_study.py --open
"""

import argparse
import base64
import io
import os
import sys
import webbrowser

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT_DIR = os.path.join(BASE_DIR, "output", "tasks")
os.makedirs(OUT_DIR, exist_ok=True)
OUT_HTML = os.path.join(OUT_DIR, "lmm.html")
CUTE_FONT = os.path.join(BASE_DIR, "assets", "fonts", "ZCOOLKuaiLe-Regular.ttf")
PUP_IMG_DIR = os.path.join(BASE_DIR, "assets", "kid_pups", "ready")
AVATAR_IMG_FILE = {
    "阿奇": "pup-chase.webp",
    "毛毛": "pup-marshall.webp",
    "天天": "pup-skye.webp",
    "小砾": "pup-rubble.webp",
    "灰灰": "pup-rocky.webp",
    "路马": "pup-zuma.webp",
    "小克": "pup-tracker.webp",
    "珠珠": "pup-everest.webp",
    "艾莎": "princess-elsa.webp",
    "安娜": "princess-anna.webp",
    "白雪公主": "princess-snow.webp",
    "灰姑娘": "princess-cinderella.webp",
    "爱丽儿": "princess-ariel.webp",
    "贝儿": "princess-belle.webp",
    "茉莉公主": "princess-jasmine.webp",
    "长发公主": "princess-rapunzel.webp",
}
_PUP_IMG_CACHE = {}

GEN_DIR = os.path.join(BASE_DIR, "src", "generators")
if GEN_DIR not in sys.path:
    sys.path.insert(0, GEN_DIR)
from meta import (  # noqa: E402
    KID_ANIMALS,
    KID_PRINCESSES,
    KID_PUPS,
    KID_STICKERS,
    KID_STICKER_META,
    KID_STUDY_ITEMS,
    KID_WEEK_ANIMALS,
    KID_WEEK_NAMES,
    js,
)
from kid_study_store import read_kid_study  # noqa: E402


def cute_font_face():
    """把站酷快乐体按气泡实际用到的字子集化后内嵌, 离线双击也能用。

    字体文件缺失或环境没有 fontTools 时返回空串, 页面回退到系统圆体。
    """
    if not os.path.exists(CUTE_FONT):
        return ""
    try:
        from fontTools import subset
        from fontTools.ttLib import TTFont

        chars = set("0123456789喵～！？，。、：· 项卡已打今天学啥呀陪你")
        for a in KID_ANIMALS:
            chars.update(a["say"] + a["animal"])
        for it in KID_STUDY_ITEMS:
            chars.update(it["label"])
        for p in KID_PUPS + KID_PRINCESSES:
            chars.update(p["say"] + p["name"])
        font = TTFont(CUTE_FONT)
        opt = subset.Options()
        opt.flavor = "woff2"
        sub = subset.Subsetter(options=opt)
        sub.populate(text="".join(chars))
        sub.subset(font)
        buf = io.BytesIO()
        font.save(buf)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return ('@font-face { font-family: "KidCute"; font-style: normal; font-weight: 400; '
                'src: url(data:font/woff2;base64,' + b64 + ') format("woff2"); }')
    except Exception:  # noqa: BLE001 — 字体是装饰, 绝不能挡住页面生成
        return ""


def avatar_src(p):
    """把抠好背景的 3D 卡通头像以 data URI 内嵌, 离线也能显示。"""
    name = p["name"]
    if name not in _PUP_IMG_CACHE:
        fname = AVATAR_IMG_FILE.get(name, "")
        path = os.path.join(PUP_IMG_DIR, fname)
        if fname and os.path.exists(path):
            with open(path, "rb") as f:
                _PUP_IMG_CACHE[name] = "data:image/webp;base64," + base64.b64encode(f.read()).decode("ascii")
        else:
            _PUP_IMG_CACHE[name] = ""
    return _PUP_IMG_CACHE[name]


def avatar_img(p):
    src = avatar_src(p)
    return '<img class="pup-img" src="' + src + '" alt="" aria-hidden="true">' if src else ''


# 全部可点选的陪伴角色: 8 只小动物 + 8 只汪汪队小狗 + 8 位公主
CHARACTERS = (
    [{"name": a["animal"], "emoji": a["icon"], "say": a["say"]} for a in KID_ANIMALS]
    + [{"name": p["name"], "src": avatar_src(p), "say": p["say"]} for p in KID_PUPS + KID_PRINCESSES]
)


def _char_btn(p, cls, media, color=""):
    style = ' style="--bg:' + color + '"' if color else ''
    return ('<button class="' + cls + '" data-char="' + p["name"] + '"'
            + ' onclick="pickCharacter(\'' + p["name"] + '\', \'' + p["say"] + '\')"'
            + ' title="' + p["say"] + '"' + style + '>'
            + media
            + '<span class="nm">' + p["name"] + '</span></button>')


def build_animals_html():
    return "".join(
        _char_btn({"name": a["animal"], "say": a["say"]}, "animal",
                  '<span class="em">' + a["icon"] + '</span>', a["color"])
        for a in KID_ANIMALS
    )


def build_pups_html():
    return "".join(
        _char_btn(p, "pup", avatar_img(p))
        for p in KID_PUPS
    )


def build_princesses_html():
    return "".join(
        _char_btn(p, "pup", avatar_img(p))
        for p in KID_PRINCESSES
    )


TPL = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<link rel="icon" href="data:,">
<title>🐱 小猫学习打卡</title>
<style>
  __FONT_FACE__
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: #fff4f8; color: #5a3b4a; min-height: 100vh; padding: 26px 18px 56px;
    font-size: 15px; line-height: 1.5;
    font-family: -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", system-ui, sans-serif;
  }
  .wrap {
    max-width: 1000px; margin: 0 auto; display: grid;
    grid-template-columns: minmax(0, 1fr) 152px; column-gap: 16px; align-items: start;
  }
  .main { grid-column: 1; grid-row: 1; min-width: 0; }
  .side-cat {
    grid-column: 2; grid-row: 1; position: sticky; top: 24px;
    display: flex; flex-direction: column; align-items: center; gap: 16px; padding-top: 4px;
  }
  .cat { flex: none; }
  .day-animal { display: flex; flex-direction: column; align-items: center; gap: 8px; }
  .day-animal .da-em {
    display: flex; align-items: center; justify-content: center;
    font-size: 96px; line-height: 1.1;
  }
  .day-animal .da-img { width: 132px; height: 132px; object-fit: contain; }
  .day-animal .da-lb {
    font-family: "KidCute", "YouYuan", "幼圆", sans-serif;
    font-size: 16px; color: #d95b92; font-weight: 400;
  }
  .bubble {
    background: #fff; border: 2px solid #ffc9dd;
    border-radius: 20px; padding: 12px 10px; width: 116px; height: auto;
    font-family: "KidCute", "YouYuan", "幼圆", "STHuPo", "华文琥珀", "Comic Sans MS", sans-serif;
    font-size: 17px; line-height: 1.45; letter-spacing: 1px;
    color: #c25a8c; font-weight: 400; text-align: center;
    box-shadow: 0 3px 0 #ffe0ec; max-width: 100%;
  }
  /* 小动物陪学团 */
  .animal-panel { padding: 16px 18px 18px; }
  .animals { display: grid; grid-template-columns: repeat(4, 1fr); gap: 9px; }
  .animal {
    border: 2px solid #ffe0ec; border-radius: 16px; padding: 10px 4px 8px;
    text-align: center; cursor: pointer; font-family: inherit; transition: all .15s;
    background: #fffafd;
  }
  .animal:hover { transform: translateY(-3px); border-color: #f472a8; }
  .animal.on { border-color: #f472a8; box-shadow: 0 3px 0 #ffc2da; }
  .animal .em {
    display: flex; align-items: center; justify-content: center; width: 64px; height: 64px;
    margin: 0 auto 5px; border-radius: 50%; font-size: 40px; background: var(--bg);
  }
  .animal .nm { font-size: 12px; font-weight: 800; color: #5a3b4a; }
  .animal.on .nm, .pup.on .nm { color: #d95b92; }
  /* 汪汪队小狗 / 童话公主 */
  .pups, .princesses {
    display: grid; grid-template-columns: repeat(4, 1fr); gap: 9px;
    margin-top: 16px; padding-top: 14px; border-top: 1px dashed #ffe0ec;
  }
  .pup {
    border: 2px solid #ffe0ec; border-radius: 16px; padding: 8px 4px 7px;
    text-align: center; cursor: pointer; font-family: inherit; transition: all .15s;
    background: #fffafd;
  }
  .pup:hover { transform: translateY(-3px); border-color: #f472a8; }
  .pup.on { background: #ffe6f0; border-color: #f472a8; box-shadow: 0 3px 0 #ffc2da; }
  .pup .pup-img { display: block; width: 82px; height: 82px; margin: 0 auto 4px; object-fit: contain; }
  .pup .nm { font-size: 13px; font-weight: 800; color: #5a3b4a; }
  .panel {
    background: #fff; border: 2px solid #ffd9e6; border-radius: 22px;
    padding: 20px 22px; margin-bottom: 18px; box-shadow: 0 4px 0 #ffe8f0;
  }
  .panel h2 { font-size: 19px; font-weight: 800; color: #d95b92; }
  .panel .hint { font-size: 14px; color: #a67b8f; margin: 4px 0 16px; }
  .day-bar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 14px; }
  .day-big { font-size: 22px; font-weight: 800; color: #5a3b4a; }
  .btn {
    border: 2px solid #ffd0e2; background: #fff; color: #c8568a; border-radius: 14px;
    padding: 8px 14px; font-size: 14px; font-weight: 700; cursor: pointer;
    font-family: inherit; transition: all .15s;
  }
  .btn:hover { background: #fff0f6; }
  .btn.primary { background: #f472a8; color: #fff; border-color: #f472a8; }
  .btn.primary:hover { background: #e85d97; }
  .items { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }
  .item {
    background: #fff8fb; border: 2.5px solid #ffe0ec; border-radius: 18px;
    padding: 12px 6px 10px; text-align: center; cursor: pointer;
    transition: transform .15s, border-color .15s, background .15s; font-family: inherit;
  }
  .item:hover { transform: translateY(-2px); border-color: #ffb3d0; }
  .item .em { display: inline-block; font-size: 64px; line-height: 1.15; }
  .item .lb { display: block; font-size: 14px; font-weight: 800; color: #5a3b4a; margin-top: 6px; }
  .item.on { background: #ffe6f0; border-color: #f472a8; box-shadow: 0 3px 0 #ffc2da; }
  .item.on .lb { color: #d95b92; }
  .item .paw { display: none; font-size: 11px; color: #d95b92; font-weight: 700; margin-top: 2px; }
  .item.on .paw { display: block; }
  .sub-title { font-size: 16px; font-weight: 800; color: #8c5470; margin: 20px 0 10px; }
  .stickers { display: flex; flex-wrap: wrap; gap: 10px; }
  .sticker {
    min-width: 82px; padding: 9px 8px 8px; border-radius: 15px;
    border: 2px solid #ffe0ec; background: #fff8fb; cursor: pointer; transition: all .15s;
    display: flex; flex-direction: column; align-items: center; gap: 4px; font-family: inherit;
  }
  .sticker:hover { transform: translateY(-2px); border-color: #ffb3d0; }
  .sticker.on { background: #ffe6f0; border-color: #f472a8; box-shadow: 0 3px 0 #ffc2da; }
  .sticker .em { font-size: 34px; line-height: 1.1; }
  .sticker .lb { font-size: 11px; font-weight: 700; color: #8c5470; }
  .sticker.on .lb { color: #d95b92; }
  .note-row { display: flex; gap: 10px; margin-top: 12px; }
  .note-row input {
    flex: 1; padding: 10px 14px; border: 2px solid #ffe0ec; border-radius: 14px;
    font-size: 14px; font-family: inherit; color: #5a3b4a;
  }
  .cheer-row { display: flex; justify-content: center; margin-top: 20px; }
  .cheer {
    background: linear-gradient(135deg, #ff9ec2, #f472a8); color: #fff;
    border: none; border-radius: 22px; padding: 13px 34px; font-size: 18px; font-weight: 800;
    cursor: pointer; box-shadow: 0 5px 0 #d9538c; transition: transform .12s; font-family: inherit;
  }
  .cheer:active { transform: translateY(3px); box-shadow: 0 2px 0 #d9538c; }
  /* 月历 */
  .cal-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; flex-wrap: wrap; gap: 8px; }
  .cal-title { font-size: 18px; font-weight: 800; }
  .cal-grid { display: grid; grid-template-columns: repeat(7, 1fr); gap: 6px; }
  .cal-wd { text-align: center; font-size: 13px; color: #a67b8f; font-weight: 700; padding-bottom: 4px; }
  .cal-cell {
    min-height: 72px; border: 2px solid #ffe8f0; border-radius: 13px; padding: 5px 3px;
    background: #fffafd; cursor: pointer; text-align: center; font-family: inherit; transition: all .15s;
  }
  .cal-cell:hover { border-color: #ffb3d0; }
  .cal-cell.blank { background: transparent; border-color: transparent; cursor: default; }
  .cal-cell.today { box-shadow: inset 0 0 0 2px #f472a8; }
  .cal-cell.sel { box-shadow: inset 0 0 0 2.5px #d29922; }
  .cal-cell.has { background: #ffe8f2; border-color: #ffc2da; }
  .cal-top { display: flex; align-items: center; justify-content: center; gap: 3px; }
  .cal-cell .d { font-size: 18px; font-weight: 800; color: #a67b8f; line-height: 1.2; }
  .cal-cell .st { font-size: 15px; line-height: 1; }
  .cal-cell .dots {
    display: flex; flex-wrap: wrap; justify-content: center; gap: 0 1px;
    font-size: 17px; line-height: 1.15; margin-top: 4px;
  }
  .cal-cell .ic { display: inline-block; }
  /* 最近记录 */
  .rec { display: flex; align-items: center; gap: 10px; padding: 10px 0; border-bottom: 1px dashed #ffe0ec; flex-wrap: wrap; }
  .rec:last-child { border-bottom: none; }
  .rec .st { font-size: 24px; flex: none; }
  .rec .dt { font-size: 13px; color: #a67b8f; font-weight: 700; width: 92px; flex: none; }
  .rec .icons { font-size: 20px; letter-spacing: 2px; }
  .rec .tx { flex: 1; font-size: 14px; color: #8c5470; min-width: 100px; }
  .rec .del { border: none; background: none; cursor: pointer; opacity: .35; font-size: 15px; }
  .rec .del:hover { opacity: 1; }
  .empty { color: #a67b8f; font-size: 14px; padding: 20px 0; text-align: center; }
  #toast {
    position: fixed; left: 50%; bottom: 34px; transform: translateX(-50%) translateY(14px);
    background: #e85d97; color: #fff; font-size: 16px; font-weight: 700; padding: 12px 22px;
    border-radius: 22px; opacity: 0; pointer-events: none; transition: all .22s; z-index: 2000;
    box-shadow: 0 6px 20px rgba(232,93,151,.35);
  }
  #toast.on { opacity: 1; transform: translateX(-50%) translateY(0); }
  #confetti { position: fixed; inset: 0; pointer-events: none; z-index: 1500; overflow: hidden; }
  .cf { position: absolute; font-size: 26px; animation: fall 1.6s ease-out forwards; }
  @keyframes fall {
    from { transform: translateY(-40px) rotate(0); opacity: 1; }
    to { transform: translateY(105vh) rotate(320deg); opacity: 0; }
  }
  @media (max-width: 820px) {
    .wrap { grid-template-columns: 1fr; }
    .main { grid-column: 1; grid-row: 2; }
    .side-cat { grid-column: 1; grid-row: 1; position: static; padding-top: 0; margin-bottom: 16px; }
  }
  @media (max-width: 640px) {
    body { padding: 16px 12px 40px; }
    .day-animal .da-em { font-size: 80px; }
    .day-animal .da-img { width: 112px; height: 112px; }
    .animals { grid-template-columns: repeat(4, 1fr); }
    .pups, .princesses { grid-template-columns: repeat(2, 1fr); }
    .panel { padding: 15px; border-radius: 18px; }
    .items { grid-template-columns: repeat(2, 1fr); gap: 10px; }
    .item .em { font-size: 48px; }
    .item .lb { font-size: 13px; }
    .cal-cell { min-height: 54px; }
    .note-row { flex-direction: column; }
  }
</style>
</head>
<body>
<div class="wrap">
  <aside class="side-cat">
    <div class="day-animal" id="day-animal">
      <div class="da-em" id="da-em">🐱</div>
      <div class="da-lb" id="da-lb">周一</div>
    </div>
    <div class="bubble" id="bubble">今天学啥呀？</div>
  </aside>

  <div class="main">
  <div class="panel animal-panel">
    <h2>🐾 小动物和卡通朋友</h2>
    <div class="hint">点一个你最喜欢的朋友，它就会来右边陪你 ～</div>
    <div class="animals" id="animals">__ANIMALS__</div>
    <div class="pups" id="pups">__PUPS__</div>
    <div class="princesses" id="princesses">__PRINCESSES__</div>
  </div>

  <div class="panel">
    <h2>今天学了啥？</h2>
    <div class="hint">点一下就打上卡，想点几个点几个 ～</div>
    <div class="day-bar">
      <span class="day-big" id="day-big"></span>
      <button class="btn" id="back-today" style="display:none" onclick="selectDay(todayStr())">回到今天</button>
    </div>
    <div class="items" id="items"></div>
    <div class="sub-title">🌸 给这一天贴个小贴纸</div>
    <div class="stickers" id="stickers"></div>
    <div class="sub-title">✏️ 爸爸妈妈记一句（可选）</div>
    <div class="note-row">
      <input type="text" id="note-input" maxlength="300" placeholder="比如：今天自己读了 2 本绘本">
      <button class="btn primary" onclick="saveNote()">保存</button>
    </div>
    <div class="cheer-row">
      <button class="cheer" onclick="cheer()">🎉 今天真棒！</button>
    </div>
  </div>

  <div class="panel">
    <div class="cal-head">
      <div class="cal-title" id="cal-title"></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn" onclick="shiftMonth(-1)">← 上个月</button>
        <button class="btn" onclick="shiftMonth(0)">本月</button>
        <button class="btn" onclick="shiftMonth(1)">下个月 →</button>
      </div>
    </div>
    <div class="cal-grid" id="cal-grid"></div>
  </div>

  <div class="panel">
    <h2>最近的打卡</h2>
    <div class="hint" id="recent-hint"></div>
    <div id="records"></div>
  </div>
  </div>
</div>

<div id="toast"></div>
<div id="confetti"></div>

<script>
const CHARACTERS = __CHARACTERS__;
const WEEK_ANIMALS = __WEEK_ANIMALS__;
const WEEK_NAMES = __WEEK_NAMES__;
const ITEMS = __ITEMS__;
const STICKERS = __STICKERS__;
const STICKER_META = __STICKER_META__;
const EMBEDDED_DAYS = __EMBEDDED_DAYS__;
const CHEERS = ['太棒啦！🐾', '小伙伴给你点赞啦 ✨', '又学会一样啦 🎉', '好厉害呀～🌸'];
let DAYS = EMBEDDED_DAYS;
let bubbleMsg = '';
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
function icons(items) { return (items || []).map(k => {
  const it = ITEMS.find(x => x.key === k);
  return it ? it.icon : '';
}).join(''); }
let toastTimer = null;
function toast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.className = 'on';
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = ''; }, 2400);
}
function post(path, payload, onOk) {
  fetch(path, {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload)
  }).then(r => r.json()).then(d => {
    if (d.ok) onOk(d); else toast('哎呀，没存上：' + (d.error || '请稍后再试'));
  }).catch(() => toast('连接不上小猫，请确认本地服务已启动'));
}
function loadData() {
  fetch('/kid_api/list').then(r => r.json()).then(d => {
    DAYS = (d && d.days) || {};
    render();
  }).catch(() => { DAYS = EMBEDDED_DAYS; render(); });
}

let selChar = '';
try { selChar = localStorage.getItem('kid_companion_' + todayStr()) || ''; } catch (e) {}

function render() {
  renderCompanion();
  renderEntry();
  renderCalendar();
  renderRecords();
  document.querySelectorAll('.animal[data-char], .pup[data-char]').forEach(el =>
    el.classList.toggle('on', el.dataset.char === selChar));
}
const WEEK_LABELS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
function weekIdx(day) {
  const [y, m, d] = day.split('/').map(Number);
  return (new Date(y, m - 1, d).getDay() + 6) % 7; // 周一 = 0
}
function weekAnimal(day) { return WEEK_ANIMALS[weekIdx(day)]; }
function chosenChar() { return CHARACTERS.find(x => x.name === selChar) || null; }
function companionName() {
  const c = chosenChar();
  return c ? c.name : WEEK_NAMES[weekIdx(selDay)];
}
function renderCompanion() {
  const c = chosenChar();
  const em = c ? c.emoji : weekAnimal(selDay);
  const name = c ? c.name : WEEK_LABELS[weekIdx(selDay)];
  const box = document.getElementById('da-em');
  if (c && c.src) box.innerHTML = '<img class="da-img" src="' + c.src + '" alt="">';
  else box.textContent = em;
  document.getElementById('da-lb').textContent = c ? c.name
    : WEEK_LABELS[weekIdx(selDay)] + ' · ' + WEEK_NAMES[weekIdx(selDay)];
}
function companionIcon(day, px) {
  const c = (day === todayStr() && chosenChar()) || null;
  return c && c.src
    ? '<img src="' + c.src + '" style="width:' + px + 'px;height:' + px + 'px;object-fit:contain;vertical-align:middle">'
    : c ? c.emoji : weekAnimal(day);
}
function pickCharacter(name, say) {
  selChar = name;
  try { localStorage.setItem('kid_companion_' + todayStr(), name); } catch (e) {}
  bubbleMsg = say;
  document.getElementById('bubble').textContent = say;
  toast(say);
  render();
}
function renderEntry() {
  const cur = DAYS[selDay] || {};
  const items = cur.items || [];
  const curSticker = (cur.sticker && cur.sticker !== '🐾') ? cur.sticker : '';
  const isToday = selDay === todayStr();
  document.getElementById('day-big').textContent = selDay.replace(/\//g, ' 年 ') + (isToday ? ' · 今天' : '');
  document.getElementById('back-today').style.display = isToday ? 'none' : '';
  document.getElementById('note-input').value = cur.note || '';
  document.getElementById('bubble').textContent = bubbleMsg || (items.length
    ? companionName() + '：已打 ' + items.length + ' 项卡！'
    : companionName() + '：今天学啥呀？');
  document.getElementById('items').innerHTML = ITEMS.map(it => {
    const on = items.includes(it.key);
    return '<button class="item' + (on ? ' on' : '') + '"'
      + ' onclick="toggleItem(\'' + it.key + '\')">'
      + '<span class="em">' + it.icon + '</span>'
      + '<span class="lb">' + it.label + '</span>'
      + '<span class="paw">🐾 已打卡</span></button>';
  }).join('');
  document.getElementById('stickers').innerHTML = STICKERS.map(s => {
    const isDefault = s === '🐾';                       // 今日打卡 = 显示当天陪伴角色
    const on = isDefault ? !curSticker : curSticker === s;
    const em = isDefault ? companionIcon(selDay, 34) : s;
    return '<button class="sticker' + (on ? ' on' : '') + '"'
      + ' onclick="pickSticker(\'' + s + '\')">'
      + '<span class="em">' + em + '</span>'
      + '<span class="lb">' + (STICKER_META[s] || '') + '</span></button>';
  }).join('');
}
function toggleItem(key) {
  post('/kid_api/toggle', {day: selDay, key: key}, d => {
    if (d.entry) DAYS[selDay] = d.entry; else delete DAYS[selDay];
    bubbleMsg = '';
    toast(CHEERS[Math.floor(Math.random() * CHEERS.length)]);
    render();
  });
}
function pickSticker(s) {
  const cur = DAYS[selDay] || {};
  const curSticker = (cur.sticker && cur.sticker !== '🐾') ? cur.sticker : '';
  const next = (s === '🐾') ? '' : (curSticker === s ? '' : s);
  post('/kid_api/set_sticker', {day: selDay, sticker: next}, d => {
    if (d.entry) DAYS[selDay] = d.entry; else delete DAYS[selDay];
    toast(next ? '贴好啦 ' + next : (s === '🐾' ? '好呀，今天用小伙伴当打卡图标～' : '贴纸收起来了'));
    render();
  });
}
function saveNote() {
  post('/kid_api/set_note', {day: selDay, note: document.getElementById('note-input').value.trim()}, () => {
    const cur = DAYS[selDay] || {items: [], note: '', sticker: ''};
    cur.note = document.getElementById('note-input').value.trim();
    DAYS[selDay] = cur;
    toast('记下来啦 ✏️');
    render();
  });
}
function selectDay(day) {
  selDay = day;
  bubbleMsg = '';
  const [y, m] = day.split('/').map(Number);
  calYear = y; calMonth = m - 1;
  render();
}
function shiftMonth(delta) {
  if (delta === 0) {
    const now = new Date(); calYear = now.getFullYear(); calMonth = now.getMonth();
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
    const cls = 'cal-cell' + (key === t ? ' today' : '') + (key === selDay ? ' sel' : '') + (rec ? ' has' : '');
    html += '<button class="' + cls + '" onclick="selectDay(\'' + key + '\')">'
      + '<div class="cal-top"><span class="d">' + d + '</span>'
      + (rec ? '<span class="st" title="' + esc(STICKER_META[rec.sticker] || '今日打卡') + '">'
        + ((rec.sticker && rec.sticker !== '🐾') ? rec.sticker : companionIcon(key, 22)) + '</span>' : '')
      + '</div>'
      + (rec ? '<div class="dots">'
        + (rec.items || []).map(k => '<span class="ic">' + icons([k]) + '</span>').join('') + '</div>' : '')
      + '</button>';
  }
  document.getElementById('cal-grid').innerHTML = html;
}
function renderRecords() {
  const keys = Object.keys(DAYS).sort().reverse().slice(0, 10);
  document.getElementById('recent-hint').textContent =
    '一共打卡 ' + Object.keys(DAYS).length + ' 天';
  if (!keys.length) {
    document.getElementById('records').innerHTML = '<div class="empty">还没有打卡，快点一下上面的小猫按钮吧 🐾</div>';
    return;
  }
  document.getElementById('records').innerHTML = keys.map(k => {
    const r = DAYS[k];
    return '<div class="rec">'
      + '<span class="st" title="' + esc(STICKER_META[r.sticker] || '今日打卡') + '">'
      + ((r.sticker && r.sticker !== '🐾') ? r.sticker : companionIcon(k, 28)) + '</span>'
      + '<span class="dt">' + esc(k) + '</span>'
      + '<span class="icons">' + icons(r.items) + '</span>'
      + '<span class="tx">' + (r.note ? esc(r.note) : '') + '</span>'
      + '<button class="del" title="删除这一天" onclick="delDay(\'' + k + '\')">🗑️</button>'
      + '</div>';
  }).join('');
}
function delDay(day) {
  post('/kid_api/delete', {day: day}, () => {
    delete DAYS[day];
    toast('已清空 ' + day);
    render();
  });
}
function cheer() {
  const box = document.getElementById('confetti');
  const ems = ['🌸','⭐','🐾','🎀','🍓','✨','🎉'];
  for (let i = 0; i < 22; i++) {
    const el = document.createElement('span');
    el.className = 'cf';
    el.textContent = ems[Math.floor(Math.random() * ems.length)];
    el.style.left = (Math.random() * 96) + '%';
    el.style.animationDelay = (Math.random() * .45) + 's';
    box.appendChild(el);
    setTimeout(() => el.remove(), 2200);
  }
  toast('喵～小朋友今天真棒！🎉');
}

render();
loadData();
</script>
</body>
</html>
"""


def build_html(days):
    return (TPL
            .replace("__ANIMALS__", build_animals_html())
            .replace("__PUPS__", build_pups_html())
            .replace("__PRINCESSES__", build_princesses_html())
            .replace("__FONT_FACE__", cute_font_face())
            .replace("__CHARACTERS__", js(CHARACTERS))
            .replace("__WEEK_ANIMALS__", js(KID_WEEK_ANIMALS))
            .replace("__WEEK_NAMES__", js(KID_WEEK_NAMES))
            .replace("__ITEMS__", js(KID_STUDY_ITEMS))
            .replace("__STICKERS__", js(KID_STICKERS))
            .replace("__STICKER_META__", js(KID_STICKER_META))
            .replace("__EMBEDDED_DAYS__", js(days)))


def main():
    parser = argparse.ArgumentParser(description="生成小猫学习打卡页面")
    parser.add_argument("--open", action="store_true", help="生成后打开浏览器")
    args = parser.parse_args()
    days = read_kid_study()
    with open(OUT_HTML, "w", encoding="utf-8") as f:
        f.write(build_html(days))
    print(f"[完成] 已生成: {OUT_HTML}\n       已打卡 {len(days)} 天")
    if args.open:
        webbrowser.open("file:///" + OUT_HTML.replace("\\", "/"))


if __name__ == "__main__":
    main()
