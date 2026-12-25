"""
mood_store.py
每日心情的数据层: 读写 data/mood.json。

结构:
    {
      "meta": {"updated": "2026/09/29"},
      "days": {
        "2026/09/29": {"mood": "不错", "note": "写完一版心情页"}
      }
    }

约定:
    - 以日期 `YYYY/MM/DD` 为键, 一天一条; 重复保存同一天是覆盖(允许事后改心情/补一句话)
    - 必填只有 `mood`, 取值域是 meta.MOOD_ORDER; `note` 可留空、之后补
    - 读时不丢数据: 文件缺失或损坏按"没有记录"处理, 不抛异常打挂接口
    - 与 ideas_store / week_plan 一样用文件锁: 服务端多线程, 每个端点都是
      "读整个 JSON → 改一个字段 → 整文件写回", 并发写会互相覆盖
    - 日期一律本地日期 `YYYY/MM/DD`
"""

import json
import os
import re
import threading
from datetime import date

from meta import is_mood

_FILE_LOCK = threading.Lock()

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.path.join(BASE_DIR, "data")
MOOD_JSON = os.path.join(DATA_DIR, "mood.json")

MAX_NOTE = 500


def _today():
    return date.today().strftime("%Y/%m/%d")


def _valid_day(day):
    """日期必须是 YYYY/MM/DD 且真实存在。"""
    s = str(day or "").strip()
    m = re.fullmatch(r"(\d{4})/(\d{1,2})/(\d{1,2})", s)
    if not m:
        return ""
    try:
        date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return ""
    return f"{int(m.group(1)):04d}/{int(m.group(2)):02d}/{int(m.group(3)):02d}"


def read_moods():
    """读全部心情记录 -> {'YYYY/MM/DD': {'mood': ..., 'note': ...}}。

    文件缺失/损坏时返回空 dict; 单条记录格式不对就跳过那一条, 不影响其他天。
    """
    if not os.path.exists(MOOD_JSON):
        return {}
    try:
        with open(MOOD_JSON, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    days = raw.get("days") if isinstance(raw, dict) else None
    if not isinstance(days, dict):
        return {}
    out = {}
    for k, v in days.items():
        day = _valid_day(k)
        if not day or not isinstance(v, dict):
            continue
        mood = str(v.get("mood") or "").strip()
        if not mood:
            continue
        out[day] = {"mood": mood, "note": str(v.get("note") or "")}
    return out


def _write_raw(days):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(MOOD_JSON, "w", encoding="utf-8") as f:
        json.dump(
            {"meta": {"updated": _today()}, "days": days},
            f, ensure_ascii=False, indent=2, allow_nan=False,
        )


def set_mood(day, mood, note=""):
    """保存某一天的心情 -> (ok, result)。成功时 result 是当天记录。"""
    day = _valid_day(day)
    if not day:
        return False, "日期格式不对（应为 YYYY/MM/DD）"
    mood = str(mood or "").strip()
    if not is_mood(mood):
        return False, "请先选一个心情档位"
    note = str(note or "").strip()
    if len(note) > MAX_NOTE:
        return False, f"一句话记录最多 {MAX_NOTE} 字"

    entry = {"mood": mood, "note": note}
    with _FILE_LOCK:
        days = read_moods()
        days[day] = entry
        _write_raw(days)
    return True, {"day": day, **entry}


def delete_mood(day):
    """删除某一天的记录 -> (ok, result)。"""
    day = _valid_day(day)
    if not day:
        return False, "日期格式不对（应为 YYYY/MM/DD）"
    with _FILE_LOCK:
        days = read_moods()
        if day not in days:
            return False, "这一天没有记录"
        del days[day]
        _write_raw(days)
    return True, {"day": day}
