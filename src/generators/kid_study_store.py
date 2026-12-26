"""
kid_study_store.py
小猫学习打卡的数据层: 读写 data/kid_study.json。

结构:
    {
      "meta": {"updated": "2026/12/25"},
      "days": {
        "2026/12/25": {
          "items": ["读书", "画画"],   # 当天学过什么, meta.KID_STUDY_KEYS 的子集
          "note": "认识了 5 个字",      # 家长补的一句话(可选)
          "sticker": "🌸"             # 小朋友自己挑的贴纸(可选)
        }
      }
    }

约定:
    - 以日期 `YYYY/MM/DD` 为键, 一天一条; 点选活动即时切换(toggle), 无"提交"步骤
    - 当天所有项都取消后, 该天记录自动移除 —— 不留下空壳打卡
    - 写入时守住取值域, 读时不丢数据; 文件缺失/损坏按空处理
    - 与 mood_store / ideas_store 一样用文件锁: 服务端多线程读写同一文件
    - 接口挂在 /kid_api/, 不进公网反代(孩子的学习记录同样是私人的)
"""

import json
import os
import threading
from datetime import date

from meta import KID_STICKERS, KID_STUDY_KEYS

_FILE_LOCK = threading.Lock()

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.path.join(BASE_DIR, "data")
KID_JSON = os.path.join(DATA_DIR, "kid_study.json")

MAX_NOTE = 300


def _today():
    return date.today().strftime("%Y/%m/%d")


def _valid_day(day):
    s = str(day or "").strip()
    parts = s.split("/")
    if len(parts) != 3:
        return ""
    try:
        y, m, d = (int(p) for p in parts)
        if not (len(parts[0]) == 4 and len(parts[1]) in (1, 2) and len(parts[2]) in (1, 2)):
            return ""
        date(y, m, d)
    except ValueError:
        return ""
    return f"{y:04d}/{m:02d}/{d:02d}"


def read_kid_study():
    """读全部打卡记录 -> {'YYYY/MM/DD': {'items': [...], 'note': ..., 'sticker': ...}}。"""
    if not os.path.exists(KID_JSON):
        return {}
    try:
        with open(KID_JSON, "r", encoding="utf-8") as f:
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
        items = [x for x in (v.get("items") or [])
                 if isinstance(x, str) and x.strip() in KID_STUDY_KEYS]
        items = list(dict.fromkeys(items))
        if not items:
            continue
        out[day] = {
            "items": items,
            "note": str(v.get("note") or ""),
            "sticker": str(v.get("sticker") or ""),
        }
    return out


def _write_raw(days):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(KID_JSON, "w", encoding="utf-8") as f:
        json.dump(
            {"meta": {"updated": _today()}, "days": days},
            f, ensure_ascii=False, indent=2, allow_nan=False,
        )


def _update(day, fn):
    day = _valid_day(day)
    if not day:
        return False, "日期格式不对（应为 YYYY/MM/DD）"
    with _FILE_LOCK:
        days = read_kid_study()
        entry = dict(days.get(day) or {"items": [], "note": "", "sticker": ""})
        err = fn(entry)
        if err:
            return False, err
        if entry["items"]:
            days[day] = entry
        else:
            days.pop(day, None)
        _write_raw(days)
    return True, {"day": day, "entry": days.get(day)}


def toggle_item(day, key):
    """切换某天的一项学习活动 -> (ok, result)。result.entry 是更新后的当天记录(可能 None)。"""
    key = str(key or "").strip()
    if key not in KID_STUDY_KEYS:
        return False, "未知的学习项目"

    def _fn(entry):
        items = list(entry.get("items") or [])
        if key in items:
            items.remove(key)
        else:
            items.append(key)
        entry["items"] = items
        return None

    return _update(day, _fn)


def set_note(day, note=""):
    """更新某天的家长备注(若无任何打卡项则不会凭空建记录)。"""
    note = str(note or "").strip()
    if len(note) > MAX_NOTE:
        return False, f"备注最多 {MAX_NOTE} 字"

    def _fn(entry):
        entry["note"] = note
        return None

    return _update(day, _fn)


def set_sticker(day, sticker=""):
    """给某天挑贴纸(空字符串 = 取消)。"""
    sticker = str(sticker or "").strip()
    if sticker and sticker not in KID_STICKERS:
        return False, "贴纸不在可选列表里"

    def _fn(entry):
        entry["sticker"] = sticker
        return None

    return _update(day, _fn)


def delete_day(day):
    """清空某一天的全部记录。"""
    day = _valid_day(day)
    if not day:
        return False, "日期格式不对（应为 YYYY/MM/DD）"
    with _FILE_LOCK:
        days = read_kid_study()
        if day not in days:
            return False, "这一天没有记录"
        del days[day]
        _write_raw(days)
    return True, {"day": day}
