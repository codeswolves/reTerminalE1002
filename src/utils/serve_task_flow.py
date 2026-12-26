"""
serve_task_flow.py
本地 HTTP 服务器，提供 task_flow.html 静态文件 + 节点增删改 API。

用法:
    python src/utils/serve_task_flow.py          # 默认端口 8080
    python src/utils/serve_task_flow.py --port 9000
"""

import argparse
import json
import math
import os
import sys
from datetime import date
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import parse_qs, unquote, urlparse

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUTPUT_DIR = os.path.join(BASE_DIR, "output", "tasks")
PROJECT_DIR = os.path.join(BASE_DIR, "output", "project")

# 项目页面文件名: 公网博客是把它们平铺在站点根目录(/project_index.html),
# 本地则放在 output/project/ 下。两种写法都支持, 页面里的相对链接才能通用。
PROJECT_PAGES = ("project_index.html", "project_tree.html")

# 导入 generate_task_flow 的数据函数
GEN_DIR = os.path.join(BASE_DIR, "src", "generators")
if GEN_DIR not in sys.path:
    sys.path.insert(0, GEN_DIR)
from generate_task_flow import (  # noqa: E402
    _to_hours,
    parse_date,
    read_tasks,
    read_tasks_raw,
    set_task_field,
    write_tasks_raw,
)
from meta import (  # noqa: E402
    DEFAULT_CATEGORY,
    DEFAULT_PRIORITY,
    DELIVERABLE_META,
    IDEA_DELIVERABLE_ORDER,
    INTERRUPT_META,
    STATUS_ORDER,
    is_priority,
    is_quadrant,
)
from ideas_store import (  # noqa: E402
    add_idea,
    add_idea_note,
    delete_idea,
    mark_promoted,
    read_ideas,
    set_idea_field,
    unlink_idea,
)
from mood_store import delete_mood, read_moods, set_mood  # noqa: E402
from kid_study_store import (  # noqa: E402
    delete_day as kid_delete_day,
    read_kid_study,
    set_note as kid_set_note,
    set_sticker as kid_set_sticker,
    toggle_item as kid_toggle_item,
)
from week_plan import (  # noqa: E402
    BREAK_END,
    BREAK_START,
    GRID_MIN,
    clean_slots,
    purge_task,
    read_week_plan,
    week_start_of,
    write_week_buffer,
    write_week_plan,
    write_week_review,
)
from generate_project import (  # noqa: E402
    build_projects,
    add_project as proj_add,
    update_project as proj_update,
    delete_project as proj_delete,
    add_node as pnode_add,
    edit_node as pnode_edit,
    delete_node as pnode_delete,
    set_done as pnode_done,
    link_node as pnode_link,
    unlink_node as pnode_unlink,
)


def undo_actual(entries):
    """把 entries 里各任务的 actual_h 扣掉指定小时数, 一次读写完成。

    用于"时段被删掉 → 通过该时段记进任务的投入一并回退"。

    为什么放在服务端: 同 log_actual —— 前端"先读当前值再写回"在多个页面同时操作时
    会丢数据(后写的用自己读到的旧值盖掉先写的)。

    夹到 >= 0: 要回退的量超过已记的投入, 说明数据已经不一致(手改过 actual_h、
    或同一时段被删了两次)。写负数只会让问题更难查, 夹到 0 并把结果回报给前端。
    """
    if not isinstance(entries, list) or not entries:
        return []
    tasks = read_tasks_raw()
    out = []
    for it in entries:
        if not isinstance(it, dict):
            continue
        no = str(it.get("no") or "").strip()
        back_h = _to_hours(it.get("hours"))
        if not no or back_h is None or back_h <= 0:
            continue
        for t in tasks:
            if str(t.get("no", "")) == no:
                cur = _to_hours(t.get("actual_h")) or 0
                t["actual_h"] = max(0, round((cur - back_h) * 60) / 60)
                out.append({"no": no, "actual_h": t["actual_h"]})
                break
    if out:
        write_tasks_raw(tasks)
    return out


def _hm(h):
    """小时(浮点) -> '11:30'。小时的分数部分在二进制里没有精确表示, 所以先归一到整分钟再拆。"""
    m = round(h * 60)
    return f"{m // 60}:{m % 60:02d}"


def parse_slot_date(data):
    """解析日期字段 → {"sel", "week", "day"} 或 {"error"}。

    day 是**周内第几天**(1..7) 而不是日期: 时段按周存放, 存的本来就是相对周一的偏移。
    """
    sel = str(data.get("date") or "").strip() or date.today().strftime("%Y/%m/%d")
    sel_d = parse_date(sel)
    if not sel_d:
        return {"error": f"日期格式不对: {sel}"}
    week = week_start_of(sel_d)
    return {"sel": sel, "week": week, "day": (sel_d - parse_date(week)).days + 1}


def parse_segment(h_from, h_to):
    """校验一段 [h_from, h_to) → {"from", "to"} 或 {"error"}。

    为什么不能只靠 clean_slots 兜底: 它会把 20:00→05:00 这种倒置区间静默"修正"成
    20:00→20:30, 也会把没对齐的时间挪到最近网格 —— 用户看到的是"保存成功、却排在了
    别的时间", 只会以为是自己记错。所以异常区间宁可明确拒绝。

    **不含午休判定**: 计划时段不许压午休(见 parse_slot_list), 但临时任务记的是**已发生
    的事实** —— 一场跨午休的会议本来就该如实记下来, 不能按"不排工作"去卡它。
    """
    try:
        h_from = float(h_from)
        h_to = float(h_to)
    except (TypeError, ValueError):
        return {"error": "时间不合法"}
    if not (math.isfinite(h_from) and math.isfinite(h_to)):
        return {"error": "时间不合法"}
    if h_to <= h_from:
        return {"error": "结束时间要晚于开始时间"}
    # 约束的是**时长**而不是起止: 起点允许任意分钟 —— 真实的事不按 :10 发生(21:25 的会
    # 就记 21:25), 这个网格的意义只是"别记成 9:07 这种精度"。用整天分钟数算, 避开小时
    # 换算的浮点噪声(21:25 = 21.416666666666668)
    mins = round((h_to - h_from) * 60)
    if mins < GRID_MIN:
        return {"error": f"时长至少 {GRID_MIN} 分钟"}
    if mins % GRID_MIN:
        return {"error": f"时长要以 {GRID_MIN} 分钟为单位（当前 {mins} 分钟）"}

    span = clean_slots([{"no": "0", "day": 1, "from": h_from, "to": h_to}])
    if not span:
        return {"error": "时间不合法"}
    return {"from": span[0]["from"], "to": span[0]["to"]}


def parse_slot_fields(data):
    """单段版: 日期 + 一个 from/to → 供「临时任务」使用。"""
    info = parse_slot_date(data)
    if info.get("error"):
        return info
    seg = parse_segment(data.get("from"), data.get("to"))
    if seg.get("error"):
        return seg
    info["slot"] = seg
    return info


def parse_slot_list(data):
    """段列表版: 日期 + 若干段 → {"sel","week","day","slots":[...]} 或 {"error"}。
    供「录入新任务」使用。

    为什么接口收的是**段列表**而不是一个 from/to: 跨午休时要把一段切成两段(午休不排工作
    是全局约定 —— 拖拽会被拒绝、自动铺开会跳过)。而"切在哪"前端为了画预览**已经算过
    一遍**, 再让服务端算第二遍, 两处规则迟早分叉(与 fillSpan 只写一份是同一条理由)。
    所以服务端只做它的本分: **逐段校验**并守住"不许压午休"这条不变量 ——
    校验不变量不是重推切法, 前端算错了这里会明确拒绝, 而不是悄悄排出个错的。
    """
    info = parse_slot_date(data)
    if info.get("error"):
        return info
    raw = data.get("slots")
    if not isinstance(raw, list) or not raw:
        return {"error": "没有要排的时段"}
    out = []
    for it in raw:
        if not isinstance(it, dict):
            return {"error": "时段格式不对"}
        seg = parse_segment(it.get("from"), it.get("to"))
        if seg.get("error"):
            return seg
        if seg["from"] < BREAK_END - 1e-9 and seg["to"] > BREAK_START + 1e-9:
            return {"error": f"时段不能压在午休 {_hm(BREAK_START)}–{_hm(BREAK_END)} 上"}
        out.append(seg)
    info["slots"] = out
    return info


# ---------------------------------------------------------------------------
# 灵感胶囊的接口辅助
# ---------------------------------------------------------------------------
def _ok_err(ok, res):
    """把 ideas_store 的 `(ok, res)` 转成接口响应体。

    store 的约定是: 成功时 res 是数据(dict), 失败时 res 是给人看的一句话。
    几个端点全是这一个形状, 各写一遍必然有一处漏掉 error —— 而漏掉的那处会静默失败。
    """
    if ok:
        out = {"ok": True}
        if isinstance(res, dict):
            out.update(res)
        return out
    return {"ok": False, "error": str(res)}


def _idea_note_text(idea):
    """转成任务时, 写进新任务"创建"节点备注的内容(§5.4 第 3 条)。

    为什么要把原文搬过去: 想法会演化, **原始表述有独立价值** —— 转出时提炼出的那个任务名
    是"整理过的版本", 而"当时到底是怎么想的"只有原文里有(写专利交底、论文相关工作
    最后都要回到它)。顺带带上编号, 以后从任务能一步找回灵感。

    只带 `text` 与 `source`: 推进记录留在灵感页, 灵感原文也不删(§5.4 第 6 条), 不做二次搬运。
    """
    text = str(idea.get("text") or "").strip()
    src = str(idea.get("source") or "").strip()
    head = f"〔灵感 {idea.get('id')}〕" if idea.get("id") else ""
    return head + text + (f"（来源：{src}）" if src else "")


class TaskFlowHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=OUTPUT_DIR, **kwargs)

    def _send_json(self, data):
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def _read_body(self):
        """读取并解析 JSON 请求体; 非法请求返回空 dict, 避免抛异常中断连接。"""
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
            if length <= 0 or length > 8 * 1024 * 1024:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    def _safe_project_path(self, rel):
        """把 /project/xxx 映射到 PROJECT_DIR 内, 阻止 ../ 目录穿越; 越界返回空串。"""
        root = os.path.realpath(PROJECT_DIR)
        target = os.path.realpath(os.path.join(root, rel))
        if target != root and not target.startswith(root + os.sep):
            return ""
        return target

    @staticmethod
    def _to_int(value, default):
        """宽松转 int: 非法或缺失时返回 default, 避免请求参数错误打断连接。"""
        try:
            return int(round(float(str(value).strip())))
        except (TypeError, ValueError):
            return default

    def _set_hours(self, data, key):
        """写入工时字段(estimate_h / actual_h)。

        空白或 <= 0 一律视为"取消填写"并删除字段 —— 不能按 0 存进去,
        否则会把"没估算"伪装成"不需要时间"(设计文档 §7.3)。
        返回 (ok, error, hours)。
        """
        task_no = str(data.get("no", "")).strip()
        if not task_no:
            return False, "缺少任务编号", None
        raw = data.get(key)
        hours = None
        if raw is not None and str(raw).strip() != "":
            try:
                hours = float(str(raw).strip())
            except (TypeError, ValueError):
                return False, f"{key} 不是合法数字", None
            hours = round(hours, 2) if hours > 0 else None
        ok, err = set_task_field(task_no, key, hours)
        return ok, err, hours

    @staticmethod
    def _clean_blockers(raw):
        """清洗卡点数组: 丢弃非 dict 或缺类型的项, 字段统一转字符串。"""
        out = []
        if isinstance(raw, list):
            for b in raw:
                if not isinstance(b, dict) or not str(b.get("type") or "").strip():
                    continue
                out.append({
                    "type": str(b.get("type")).strip(),
                    "from": str(b.get("from") or "").strip(),
                    "to": str(b.get("to") or "").strip(),
                    "note": str(b.get("note") or "").strip(),
                })
        return out

    def _send_file(self, file_path):
        """发送本地静态文件（用于 output/project 下的页面）。"""
        if not os.path.isfile(file_path):
            self.send_error(404)
            return
        ext = os.path.splitext(file_path)[1].lower()
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".png": "image/png",
        }.get(ext, "application/octet-stream")
        with open(file_path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/tasks":
            self._send_json(read_tasks())
        elif path == "/api/week_plan":
            # ?week=YYYY/MM/DD 可查指定周(页面翻看上一周/下一周); 缺省为本周
            week = (parse_qs(parsed.query).get("week") or [""])[0]
            self._send_json(read_week_plan(week))
        elif path == "/api/projects":
            self._send_json(build_projects())
        elif path == "/idea_api/list":
            # ⚠ 灵感接口**刻意挂在 /idea_api/ 而不是 /api/**(§7.4):
            # 公网 nginx 只反代 location /api/, 换个前缀就天然落在反代范围之外。
            # 专利以"未公开"为新颖性前提, 这些想法不能出现在无鉴权的公网端点上 ——
            # 这条路径名本身也在提醒后来者别把它挪回去
            self._send_json(read_ideas())
        elif path == "/mood_api/list":
            # 心情比灵感更私密, 同样**不挂 /api/**(公网 nginx 只反代 /api/)。
            self._send_json({"days": read_moods()})
        elif path == "/kid_api/list":
            # 小朋友的学习记录也只留在本地, 不进公网反代。
            self._send_json({"days": read_kid_study()})
        elif path.startswith("/project/"):
            rel = unquote(path[len("/project/"):]) or "project_index.html"
            self._send_file(self._safe_project_path(rel))
        elif path.lstrip("/") in PROJECT_PAGES:
            # 兼容博客的平铺部署路径: /project_index.html -> output/project/project_index.html
            self._send_file(self._safe_project_path(path.lstrip("/")))
        else:
            super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/add_node":
            data = self._read_body()
            task_no = data.get("no", "")
            phase = data.get("phase", "推进")
            date_val = data.get("date", "")
            progress = max(0, min(100, self._to_int(data.get("progress", 0), 0)))
            note = data.get("note", "")
            owner = data.get("owner", "")

            tasks = read_tasks_raw()
            found = False
            for item in tasks:
                if item.get("no") == task_no:
                    item["nodes"].append({
                        "phase": phase, "date": date_val,
                        "progress": progress, "note": note, "owner": owner,
                    })
                    found = True
                    break
            if not found:
                tasks.append({
                    "no": task_no, "name": "", "date": date_val,
                    "priority": "medium", "category": "个人",
                    "nodes": [{"phase": phase, "date": date_val,
                               "progress": progress, "note": note, "owner": owner}],
                })
            write_tasks_raw(tasks)
            self._send_json({"ok": True})

        elif path == "/api/edit_node":
            data = self._read_body()
            task_no = data.get("no", "")
            idx = self._to_int(data.get("index", -1), -1)
            tasks = read_tasks_raw()
            ok = False
            for item in tasks:
                if item.get("no") == task_no and 0 <= idx < len(item.get("nodes", [])):
                    node = item["nodes"][idx]
                    if "phase" in data:
                        node["phase"] = data["phase"]
                    if "date" in data:
                        node["date"] = data["date"]
                    if "progress" in data:
                        node["progress"] = max(0, min(100, self._to_int(
                            data["progress"], node.get("progress", 0))))
                    if "note" in data:
                        node["note"] = data["note"]
                    if "owner" in data:
                        node["owner"] = data["owner"]
                    ok = True
                    break
            write_tasks_raw(tasks)
            self._send_json({"ok": ok})

        elif path == "/api/delete_node":
            data = self._read_body()
            task_no = data.get("no", "")
            idx = self._to_int(data.get("index", -1), -1)
            tasks = read_tasks_raw()
            ok = False
            for item in tasks:
                if item.get("no") == task_no and 0 <= idx < len(item.get("nodes", [])):
                    item["nodes"].pop(idx)
                    ok = True
                    break
            tasks = [item for item in tasks if item.get("nodes")]
            write_tasks_raw(tasks)
            self._send_json({"ok": ok})

        elif path == "/api/add_task":
            data = self._read_body()
            task_name = data.get("name", "").strip()
            # 空值 = 用默认; 非空但不在取值域里则拒绝 —— 与下面的象限同一处理
            priority = str(data.get("priority") or DEFAULT_PRIORITY).strip().lower()
            if not is_priority(priority):
                self._send_json({"ok": False, "error": f"非法优先级: {priority}"})
                return
            category = data.get("category", DEFAULT_CATEGORY).strip()
            quadrant = str(data.get("quadrant") or "").strip().upper()
            if quadrant and not is_quadrant(quadrant):
                self._send_json({"ok": False, "error": f"非法象限: {quadrant}"})
                return
            today_prog = max(0, min(100, self._to_int(data.get("today", 0), 0)))
            note = data.get("note", "").strip()
            owner = data.get("owner", "").strip()
            # 预期成果类型(可空); 非法取值直接拒绝, 不静默丢弃用户的输入
            deliverable = str(data.get("deliverable") or "").strip()
            if deliverable and deliverable not in DELIVERABLE_META:
                self._send_json({"ok": False, "error": f"非法成果类型: {deliverable}"})
                return

            if not task_name:
                self._send_json({"ok": False, "error": "任务名不能为空"})
                return

            # 可选: 顺带排进本周的若干时段(「录入新任务」那条路径会带上;
            # 任务清单页的「添加任务」不带, 行为与从前完全一致)。
            #
            # 为什么"建任务 + 排时段"要放在同一个请求里, 而不是让前端分两步调:
            # 新任务的 no 是**服务端**分配的, 前端拿不到它就没法写时段 —— 两步之间必然多
            # 一次往返, 而且中间失败会留下"任务建了、时段没排上", 用户重试还会再建一条重复
            # 任务。一次写完则要么都成、要么前端明确知道"任务已建、时段没排上"。
            slot_info = None
            if data.get("slots") is not None:
                slot_info = parse_slot_list(data)
            elif data.get("from") is not None or data.get("to") is not None:
                # 单段写法(from/to): 旧页面缓存可能还这么发, 一并认下
                slot_info = parse_slot_fields(data)
                if "error" not in slot_info:
                    slot_info["slots"] = [slot_info.pop("slot")]
            if slot_info and slot_info.get("error"):
                self._send_json({"ok": False, "error": slot_info["error"]})
                return

            tasks = read_tasks_raw()
            max_no = 0
            for t in tasks:
                try:
                    n = int(str(t.get("no", "0")))
                    if n > max_no:
                        max_no = n
                except (ValueError, TypeError):
                    pass
            new_no = str(max_no + 1)
            today_str = date.today().strftime("%Y/%m/%d")

            new_task = {
                "no": new_no,
                "name": task_name,
                "date": today_str,
                "priority": priority,
                "category": category,
                "nodes": [{"phase": "创建", "date": today_str,
                           "progress": today_prog, "note": note, "owner": owner}],
            }
            # 未归类时不写该字段(与"取消归类 = 删除字段"保持一致)
            if quadrant:
                new_task["quadrant"] = quadrant
            # 工时: 空或 0 = 不写字段 —— "未估算"是合法状态, 不能按 0 计入统计(§7.3)
            for key in ("estimate_h", "actual_h"):
                h = _to_hours(data.get(key))
                # 排了时段而估时留空 → 按本次时长兜底。两重理由: 一是人被问"这段时间做
                # 这件事"时, 时长本来就是他的估时(与临时任务同口径); 二是留空会让这条任务
                # 在象限占比里**整个缺席**, 而它明明已经占住了时间
                if h is None and key == "estimate_h" and slot_info:
                    # 跨午休切成两段时, "本次时长"是**各段之和**(午休那部分不算工作量)
                    h = round(sum(s["to"] - s["from"] for s in slot_info["slots"]), 2)
                if h is not None:
                    new_task[key] = h
            # 预期成果: 空 = 事务性任务(无产出), 也是合法状态, 同样不写字段
            if deliverable:
                new_task["deliverable"] = deliverable
            tasks.append(new_task)
            write_tasks_raw(tasks)

            # 没带时段就到此为止(任务清单页的路径): 响应形状与从前一致
            if not slot_info:
                self._send_json({"ok": True, "no": new_no})
                return

            # 先建任务、后写时段。顺序与「临时任务」一致:
            # 反过来的话, 时段会指向一个还不存在的 no —— 那种块在页面上**看不见**
            # (slotHtml 找不到任务直接跳过), 却仍计入"未归类"工时。而这个顺序的失败是
            # 明面上的: 任务在列表里、只是没排上, 重新排一次即可
            try:
                plan = read_week_plan(slot_info["sel"])
                saved = write_week_plan(plan["week_start"], plan["slots"] + [
                    {"no": new_no, "day": slot_info["day"],
                     "from": s["from"], "to": s["to"]}
                    for s in slot_info["slots"]
                ])
            except (OSError, ValueError) as exc:
                self._send_json({"ok": False, "no": new_no,
                                 "error": f"任务已创建（No.{new_no}），"
                                          f"但写入时间表失败：{exc}"})
                return

            created = next((t for t in read_tasks()
                            if str(t.get("no")) == new_no), None)
            self._send_json({
                "ok": True, "no": new_no, "task": created,
                "week_start": saved["week_start"], "slots": saved["slots"],
                "review": saved.get("review"),
                "hours": round(sum(s["to"] - s["from"]
                                   for s in slot_info["slots"]), 2),
            })

        elif path == "/api/add_temp_task":
            """记一笔临时(突发)任务: 建任务 + 排进周表时段, 一次写完。

            为什么"建任务 + 排时段"要放在服务端一次完成, 而不是让前端先建任务再存周计划:
            新任务的 no 是**服务端**分配的, 前端拿不到它就没法写时段 —— 两步之间必然多
            一次往返, 而中间失败会留下"任务建了、时段没排上", 用户重试还会再建一条重复记录。
            两份文件各有各的锁, 这里做不到一个事务, 所以第二步失败时明确回报
            "任务已建、时段没排上", 而不是笼统说失败。
            (「录入新任务」走的是 /api/add_task 那条路, 同样的事由写在那边。)
            """
            data = self._read_body()
            name = str(data.get("name") or "").strip()
            if not name:
                self._send_json({"ok": False, "error": "请填写这件事是什么"})
                return

            # 时段校验与「录入新任务」共用一份(见 parse_slot_fields)
            info = parse_slot_fields(data)
            if info.get("error"):
                self._send_json({"ok": False, "error": info["error"]})
                return
            sel, week, day, slot = info["sel"], info["week"], info["day"], info["slot"]

            tasks = read_tasks_raw()
            max_no = 0
            for t in tasks:
                try:
                    n = int(str(t.get("no", "0")))
                    if n > max_no:
                        max_no = n
                except (ValueError, TypeError):
                    pass
            new_no = str(max_no + 1)
            today_str = date.today().strftime("%Y/%m/%d")

            # 状态: 取值必须在 meta.STATUS_ORDER 内。临时任务多半是"刚发生的事",
            # 所以默认"已完成"; 非法值也按默认走 —— 它只是附加信息, 不值得为它挡掉整条记录
            status = str(data.get("status") or "").strip()
            if status not in STATUS_ORDER:
                status = "已完成"
            # finished 是 read_tasks 从**节点进度**推出来的(最后一个节点 progress >= 100),
            # 只写 status 不够 —— 不落到节点上, 任务在任何页面上都还是"未完成"
            prog = 100 if status == "已完成" else 0

            # 预估工时: 留空则用时段时长 —— "这段时间被这件事占了"本来就是它的工作量语义
            span_h = round(float(slot["to"]) - float(slot["from"]), 2)
            est = _to_hours(data.get("estimate_h"))
            if est is None or est <= 0:
                est = span_h

            # 机动来源: 可选, 取值必须在 meta.INTERRUPT_ORDER 内。
            # **不给默认值** —— 随便选一个等于把打断静默归到某一类上, 而这类统计的
            # 全部价值就在归因准确。留空会显式显示成"未标注", 之后点周表上那个块还能补标
            interrupt = str(data.get("interrupt") or "").strip()
            if interrupt not in INTERRUPT_META:
                interrupt = ""

            new_task = {
                "no": new_no,
                "name": name,
                "date": today_str,
                "priority": DEFAULT_PRIORITY,
                "category": str(data.get("category") or DEFAULT_CATEGORY).strip(),
                # 标记: 只做时间记录, 不进待办池(不参与象限诊断与完成类统计)
                "temp": True,
                "status": status,
                "estimate_h": est,
                "nodes": [{"phase": "临时", "date": sel, "progress": prog,
                           "note": str(data.get("note") or "").strip(), "owner": ""}],
            }
            # 空值不写字段 —— 没标注就不该在文件里留个空串
            if interrupt:
                new_task["interrupt"] = interrupt
            # 已完成: 投入就是这段时长本身 —— 这不是估计, 是"这段时间确实被占掉了"的事实。
            # 未完成的留空, 等真做完时由时段弹窗的 ✅ 补上(那条路径会按 结束−开始 自动填)
            if prog == 100:
                new_task["actual_h"] = span_h
            tasks.append(new_task)
            write_tasks_raw(tasks)

            try:
                plan = read_week_plan(sel)
                saved = write_week_plan(plan["week_start"], plan["slots"] + [{
                    "no": new_no,
                    "day": day,
                    "from": slot["from"],
                    "to": slot["to"],
                }])
            except (OSError, ValueError) as exc:
                self._send_json({"ok": False, "no": new_no,
                                 "error": f"任务已创建（No.{new_no}），"
                                          f"但写入时间表失败：{exc}"})
                return

            created = next((t for t in read_tasks()
                            if str(t.get("no")) == new_no), None)
            self._send_json({
                "ok": True, "no": new_no, "task": created,
                "week_start": saved["week_start"], "slots": saved["slots"],
                "review": saved.get("review"),
                "hours": round(float(slot["to"]) - float(slot["from"]), 2),
            })

        elif path == "/api/edit_task":
            data = self._read_body()
            task_no = str(data.get("no", "")).strip()
            if not task_no:
                self._send_json({"ok": False, "error": "缺少任务编号"})
                return

            tasks = read_tasks_raw()
            target = None
            for item in tasks:
                if str(item.get("no", "")) == task_no:
                    target = item
                    break
            if target is None:
                self._send_json({"ok": False, "error": f"任务 No.{task_no} 不存在"})
                return

            if "name" in data:
                name = str(data.get("name") or "").strip()
                if not name:
                    self._send_json({"ok": False, "error": "任务名不能为空"})
                    return
                target["name"] = name
            if "priority" in data:
                pri = str(data.get("priority") or DEFAULT_PRIORITY).strip().lower()
                if not is_priority(pri):
                    self._send_json({"ok": False, "error": f"非法优先级: {pri}"})
                    return
                target["priority"] = pri
            if "category" in data:
                target["category"] = str(data.get("category") or DEFAULT_CATEGORY).strip()
            # 四象限: 传空值 = 取消归类(删除字段), 与置顶的处理方式一致
            if "quadrant" in data:
                q = str(data.get("quadrant") or "").strip().upper()
                if q and not is_quadrant(q):
                    self._send_json({"ok": False, "error": f"非法象限: {q}"})
                    return
                if q:
                    target["quadrant"] = q
                else:
                    target.pop("quadrant", None)

            # 计划周期: 传空值 = 清除该字段(未完成任务用它跟踪延期)
            for key, label in (("start", "计划开始"), ("due", "计划截止")):
                if key not in data:
                    continue
                v = str(data.get(key) or "").strip()
                if v and parse_date(v) is None:
                    self._send_json({"ok": False, "error": f"{label}日期不合法：{v}（格式 YYYY/MM/DD，或该日期不存在）"})
                    return
                if v:
                    target[key] = v
                else:
                    target.pop(key, None)
            s_d, d_d = parse_date(target.get("start", "")), parse_date(target.get("due", ""))
            if s_d and d_d and d_d < s_d:
                self._send_json({"ok": False, "error": "计划截止日期不能早于计划开始日期"})
                return

            # 估时 / 实际净投入: 传空值或 0 = 清除字段
            for key, label in (("estimate_h", "预估工时"), ("actual_h", "实际净投入")):
                if key not in data:
                    continue
                h = _to_hours(data.get(key))
                if h is None:
                    target.pop(key, None)
                else:
                    target[key] = h

            # 预期成果: 传空值 = 清除(事务性任务). 非法取值拒绝, 不静默丢弃
            if "deliverable" in data:
                dl = str(data.get("deliverable") or "").strip()
                if dl and dl not in DELIVERABLE_META:
                    self._send_json({"ok": False, "error": f"非法成果类型: {dl}"})
                    return
                if dl:
                    target["deliverable"] = dl
                else:
                    target.pop("deliverable", None)

            nodes = target.setdefault("nodes", [])
            if not nodes:
                # 兜底: 老数据可能没有节点, 补一个创建节点来承载进度
                nodes.append({"phase": "创建", "date": target.get("date", ""), "progress": 0})
            # 进度存在最后一个节点上(任务进度 = 最后节点进度, 100% 即视为完成)
            if "today" in data:
                cur = self._to_int(nodes[-1].get("progress", 0), 0)
                nodes[-1]["progress"] = max(0, min(100, self._to_int(data.get("today"), cur)))
            # 责任人 / 备注存在创建节点上(与新增任务时的落点保持一致)
            if "owner" in data:
                nodes[0]["owner"] = str(data.get("owner") or "").strip()
            if "note" in data:
                nodes[0]["note"] = str(data.get("note") or "").strip()

            write_tasks_raw(tasks)
            self._send_json({"ok": True, "no": task_no})

        elif path == "/api/pin_task":
            data = self._read_body()
            task_no = str(data.get("no", "")).strip()
            if not task_no:
                self._send_json({"ok": False, "error": "缺少任务编号"})
                return
            pinned = bool(data.get("pinned", True))

            tasks = read_tasks_raw()
            ok = False
            for item in tasks:
                if str(item.get("no", "")) == task_no:
                    if pinned:
                        item["pinned"] = True
                    else:
                        # 取消置顶时移除字段, 保持 JSON 干净
                        item.pop("pinned", None)
                    ok = True
                    break
            if not ok:
                self._send_json({"ok": False, "error": f"任务 No.{task_no} 不存在"})
                return
            write_tasks_raw(tasks)
            self._send_json({"ok": True, "no": task_no, "pinned": pinned})

        elif path == "/api/delete_task":
            data = self._read_body()
            task_no = str(data.get("no", "")).strip()
            if not task_no:
                self._send_json({"ok": False, "error": "缺少任务编号"})
                return

            # 顺序: 先清排期, 再删任务。
            # 反过来的话, 一旦清排期失败, 会留下"任务没了、周表里却还有它的时段"——
            # 那种孤儿块在页面上是**看不见的**(slotHtml 找不到任务直接跳过),
            # 但仍被计入"未归类"工时, 表现为"时间表没多东西、已排工时却对不上", 很难发现。
            # 而这个顺序下的失败是明面上的: 任务还在列表里, 只是排期空了, 重删一次即可。
            purged = purge_task(task_no)

            tasks = read_tasks_raw()
            tasks = [t for t in tasks if str(t.get("no", "")) != task_no]
            write_tasks_raw(tasks)

            self._send_json({"ok": True, "purged": purged})

        elif path == "/api/complete_task":
            data = self._read_body()
            task_no = str(data.get("no", "")).strip()
            if not task_no:
                self._send_json({"ok": False, "error": "缺少任务编号"})
                return

            tasks = read_tasks_raw()
            today_str = date.today().strftime("%Y/%m/%d")
            ok = False
            for item in tasks:
                if str(item.get("no", "")) == task_no:
                    nodes = item.setdefault("nodes", [])
                    last = nodes[-1] if nodes else None
                    if last is None or last.get("phase") != "完成":
                        # 末节点不是完成节点(无论当前进度多少), 追加一个完成节点
                        nodes.append({
                            "phase": "完成",
                            "date": today_str,
                            "progress": 100,
                            "note": "一键完成",
                        })
                    else:
                        # 已有完成节点, 确保为 100% 并刷新完成日期
                        last["progress"] = 100
                        last["date"] = today_str
                    ok = True
                    break
            write_tasks_raw(tasks)
            self._send_json({"ok": ok})

        elif path == "/api/project/add":
            data = self._read_body()
            new_id, err = proj_add(data)
            if err:
                self._send_json({"ok": False, "error": err})
            else:
                self._send_json({"ok": True, "id": new_id})

        elif path == "/api/project/edit":
            data = self._read_body()
            pid, err = proj_update(data)
            if err:
                self._send_json({"ok": False, "error": err})
            else:
                self._send_json({"ok": True, "id": pid})

        elif path == "/api/project/delete":
            data = self._read_body()
            removed, err = proj_delete(data.get("ids", []))
            if err:
                self._send_json({"ok": False, "error": err})
            else:
                self._send_json({"ok": True, "removed": removed})

        elif path == "/api/pnode/add":
            data = self._read_body()
            new_id, err = pnode_add(data.get("project"), data.get("parent"), data.get("node", {}))
            if err:
                self._send_json({"ok": False, "error": err})
            else:
                self._send_json({"ok": True, "id": new_id})

        elif path == "/api/pnode/edit":
            data = self._read_body()
            ok, err = pnode_edit(data.get("project"), data.get("id"), data.get("node", {}))
            self._send_json({"ok": True} if ok else {"ok": False, "error": err})

        elif path == "/api/pnode/delete":
            data = self._read_body()
            ok, err = pnode_delete(data.get("project"), data.get("id"))
            self._send_json({"ok": True} if ok else {"ok": False, "error": err})

        elif path == "/api/pnode/link":
            data = self._read_body()
            ok, err = pnode_link(data.get("project"), data.get("from"), data.get("to"))
            self._send_json({"ok": True} if ok else {"ok": False, "error": err})

        elif path == "/api/pnode/unlink":
            data = self._read_body()
            ok, err = pnode_unlink(data.get("project"), data.get("from"), data.get("to"))
            self._send_json({"ok": True} if ok else {"ok": False, "error": err})

        elif path == "/api/pnode/done":
            data = self._read_body()
            ok, err = pnode_done(data.get("project"), data.get("id"), bool(data.get("done", True)))
            self._send_json({"ok": True} if ok else {"ok": False, "error": err})

        # ---- 时间管理四象限 (docs/design/time-quadrant-design.md §5) ----
        elif path == "/api/set_quadrant":
            data = self._read_body()
            task_no = str(data.get("no", "")).strip()
            if not task_no:
                self._send_json({"ok": False, "error": "缺少任务编号"})
                return
            raw = str(data.get("quadrant") or "").strip().upper()
            # 空值 = 取消归类(删除字段); 非法取值必须报错, 不能悄悄写坏数据
            if raw and not is_quadrant(raw):
                self._send_json({"ok": False, "error": f"非法象限: {raw}"})
                return
            ok, err = set_task_field(task_no, "quadrant", raw or None)
            self._send_json({"ok": True, "no": task_no, "quadrant": raw} if ok
                            else {"ok": False, "error": err})

        elif path == "/api/set_estimate":
            data = self._read_body()
            ok, err, hours = self._set_hours(data, "estimate_h")
            self._send_json({"ok": True, "estimate_h": hours} if ok
                            else {"ok": False, "error": err})

        elif path == "/api/set_actual":
            data = self._read_body()
            ok, err, hours = self._set_hours(data, "actual_h")
            self._send_json({"ok": True, "actual_h": hours} if ok
                            else {"ok": False, "error": err})

        elif path == "/api/log_actual":
            """把一次实际投入**累加**到 actual_h。

            与 set_actual(覆盖)分开, 是因为语义不同: "这次做了 2 小时" 是增量事件。
            累加必须放在服务端 —— 前端"先读当前值再写回"在多页面同时记录时会丢数据
            (后写的用自己读到的旧值覆盖掉先写的)。
            """
            data = self._read_body()
            task_no = str(data.get("no", "")).strip()
            if not task_no:
                self._send_json({"ok": False, "error": "缺少任务编号"})
                return
            add_h = _to_hours(data.get("hours"))
            if add_h is None or add_h <= 0:
                self._send_json({"ok": False, "error": "实际投入要填正数"})
                return

            tasks = read_tasks_raw()
            target = None
            for item in tasks:
                if str(item.get("no", "")) == task_no:
                    target = item
                    break
            if target is None:
                self._send_json({"ok": False, "error": f"任务 No.{task_no} 不存在"})
                return

            # 累加后归一到整分钟: 否则 20 分钟会写成 0.3333333333333333
            total = (_to_hours(target.get("actual_h")) or 0) + add_h
            target["actual_h"] = round(total * 60) / 60
            write_tasks_raw(tasks)

            created = next((t for t in read_tasks()
                            if str(t.get("no")) == task_no), None)
            self._send_json({"ok": True, "task": created})

        elif path == "/api/set_blockers":
            data = self._read_body()
            task_no = str(data.get("no", "")).strip()
            if not task_no:
                self._send_json({"ok": False, "error": "缺少任务编号"})
                return
            blockers = self._clean_blockers(data.get("blockers"))
            ok, err = set_task_field(task_no, "blockers", blockers or None)
            self._send_json({"ok": True, "count": len(blockers)} if ok
                            else {"ok": False, "error": err})

        elif path == "/api/set_deliverable":
            # 四象限页卡片上的成果角标直接改这里, 不必绕到编辑弹窗
            data = self._read_body()
            task_no = str(data.get("no", "")).strip()
            dl = str(data.get("deliverable") or "").strip()
            if dl and dl not in DELIVERABLE_META:
                self._send_json({"ok": False, "error": f"非法成果类型: {dl}"})
                return
            ok, err = set_task_field(task_no, "deliverable", dl or None)
            self._send_json({"ok": ok, "deliverable": dl} if ok
                            else {"ok": False, "error": err})

        elif path == "/api/set_interrupt":
            # 时段弹窗里补标 / 改标机动来源。为什么必须有这个入口:
            # 临时任务默认"已完成", 完成后就离开待安排池 —— 少了它, 记的时候漏选一次
            # 就再也补不上, 那条时间记录会永远停在"未标注"
            data = self._read_body()
            task_no = str(data.get("no", "")).strip()
            if not task_no:
                self._send_json({"ok": False, "error": "缺少任务编号"})
                return
            iv = str(data.get("interrupt") or "").strip()
            if iv and iv not in INTERRUPT_META:
                self._send_json({"ok": False, "error": f"非法机动来源: {iv}"})
                return
            ok, err = set_task_field(task_no, "interrupt", iv or None)
            self._send_json({"ok": ok, "interrupt": iv} if ok
                            else {"ok": False, "error": err})

        elif path == "/api/week_review":
            # 周自评: 与排期同存 week_plan.json, 但分成两个端点 ——
            # 写自评不该触碰 slots, 写排期也不该触碰 review
            data = self._read_body()
            res = write_week_review(
                data.get("week_start"),
                data.get("text"),
                data.get("at"),
                {
                    "plan_h": data.get("plan_h"),
                    "slot_n": data.get("slot_n"),
                    "done_n": data.get("done_n"),
                    "done_h": data.get("done_h"),
                },
            )
            self._send_json({"ok": True, "week_start": res["week_start"],
                             "review": res["review"]})

        elif path == "/api/week_buffer":
            # 每周机动额度: 同样存 week_plan.json, 单独端点 ——
            # 改额度不该触碰 slots 与 review(同 week_review 的理由)
            data = self._read_body()
            res, err = write_week_buffer(data.get("week_start"), data.get("hours"))
            if err:
                self._send_json({"ok": False, "error": err})
            else:
                self._send_json({"ok": True, "week_start": res["week_start"],
                                 "buffer_h": res["buffer_h"]})

        elif path == "/api/week_plan":
            data = self._read_body()
            plan = write_week_plan(data.get("week_start"), data.get("slots"))
            # undo: 被移出的时段上记过的实际投入, 一并从任务的 actual_h 里回退。
            # 放在这个端点而不是另开一个, 是为了让"移出时段 + 回退投入"一次完成 ——
            # 拆成两次请求的话, 中途失败会留下"时段没了、投入还在", 正是这次要修的问题。
            # 顺序先写 slots 再回退: 反过来的话, 写 slots 一旦失败, 用户重试会**重复扣减**;
            # 而先写导致的失败是明面上的(时段已移出、投入未回退, 可去任务清单手动改)
            undone = undo_actual(data.get("undo"))
            # 把清洗后的 slots 与 review 一并带回: 前端据此更新本地状态,
            # 少带一个就会让它在下次重绘时"忘掉"这件事(自评曾因此从界面上消失)
            self._send_json({"ok": True, "count": len(plan["slots"]),
                             "week_start": plan["week_start"],
                             "slots": plan["slots"],
                             "review": plan["review"],
                             "undone": undone})

        # ---------------- 灵感胶囊 ----------------
        # 全部挂在 /idea_api/ 前缀下, **不是 /api/**(§7.4): 公网 nginx 只反代
        # location /api/, 换个前缀就天然落在反代范围之外 —— 专利想法的页面与接口
        # 都不该出现在无鉴权的公网端点上。与四象限页同一套约定:
        # 每个端点都是"读整个 JSON → 改一个字段 → 整文件写回", 所以**前端必须串行提交**
        elif path == "/idea_api/add":
            data = self._read_body()
            self._send_json(_ok_err(*add_idea(
                data.get("text"), data.get("deliverable"), data.get("tags"))))

        elif path == "/idea_api/set_field":
            data = self._read_body()
            self._send_json(_ok_err(*set_idea_field(
                data.get("id"), data.get("key"), data.get("value"))))

        elif path == "/idea_api/add_note":
            data = self._read_body()
            self._send_json(_ok_err(*add_idea_note(data.get("id"), data.get("text"))))

        elif path == "/idea_api/unlink":
            # 解除与任务的关联(§7.6)。用户在卡片上点了才会走到这里 ——
            # 系统的行为仍然是"什么都不自动做": 关联的任务被删了只显示 ⚠, 不改数据
            data = self._read_body()
            self._send_json(_ok_err(*unlink_idea(data.get("id"), data.get("status"))))

        elif path == "/idea_api/delete":
            data = self._read_body()
            self._send_json(_ok_err(*delete_idea(data.get("id"))))

        # ---------------- 每日心情 ----------------
        # 与灵感同样挂在 /mood_api/ 而非 /api/ 下, 不进公网反代。
        elif path == "/mood_api/set":
            data = self._read_body()
            self._send_json(_ok_err(*set_mood(
                data.get("day"), data.get("mood"), data.get("note"))))

        elif path == "/mood_api/delete":
            data = self._read_body()
            self._send_json(_ok_err(*delete_mood(data.get("day"))))

        # ---------------- 小猫学习打卡 ----------------
        # 与灵感、心情同样挂在独立前缀下, 不进公网反代。
        elif path == "/kid_api/toggle":
            data = self._read_body()
            self._send_json(_ok_err(*kid_toggle_item(data.get("day"), data.get("key"))))

        elif path == "/kid_api/set_note":
            data = self._read_body()
            self._send_json(_ok_err(*kid_set_note(data.get("day"), data.get("note"))))

        elif path == "/kid_api/set_sticker":
            data = self._read_body()
            self._send_json(_ok_err(*kid_set_sticker(data.get("day"), data.get("sticker"))))

        elif path == "/kid_api/delete":
            data = self._read_body()
            self._send_json(_ok_err(*kid_delete_day(data.get("day"))))

        elif path == "/idea_api/promote":
            data = self._read_body()
            idea_id = str(data.get("id") or "").strip()
            name = str(data.get("name") or "").strip()
            deliverable = str(data.get("deliverable") or "").strip()
            if not name:
                self._send_json({"ok": False, "error": "任务名不能为空"})
                return
            if deliverable and deliverable not in IDEA_DELIVERABLE_ORDER:
                self._send_json({"ok": False,
                                 "error": f"主产出只能是 {' / '.join(IDEA_DELIVERABLE_ORDER)}"})
                return
            found = [x for x in read_ideas(with_task_check=False) if x["id"] == idea_id]
            if not found:
                self._send_json({"ok": False, "error": f"灵感 {idea_id} 不存在"})
                return
            idea = found[0]

            # 顺序不能反(§7.1): **先建任务 → 再回写灵感**。
            # 反过来(先标已转出、再建任务)中途失败会留下"灵感说已转出、任务却不存在" ——
            # 灵感页看起来一切正常, 这种脏数据没人会发现。这个顺序失败则留下
            # "任务建好了、灵感还停在设计中", 是明面上的不一致, 重试或手动关联即可。
            # 两个文件各有各的锁, 做不到事务, 所以只能靠顺序 + 明确回报
            tasks = read_tasks_raw()
            max_no = 0
            for t in tasks:
                try:
                    n = int(str(t.get("no", "0")))
                    if n > max_no:
                        max_no = n
                except (ValueError, TypeError):
                    pass
            new_no = str(max_no + 1)
            today_str = date.today().strftime("%Y/%m/%d")

            new_task = {
                "no": new_no,
                "name": name,
                "date": today_str,
                # 优先级跟着带过去: 人在灵感上已经明确判断过一次, 到任务这边悄悄变回
                # "中"就是一次无声的降级。没评过才用任务的默认值(§5.4 的"不带过去"
                # 指的是象限与估时 —— 那两个是"还没到判断的时候", 优先级不是)
                "priority": idea.get("priority") or DEFAULT_PRIORITY,
                "category": DEFAULT_CATEGORY,
                "nodes": [{"phase": "创建", "date": today_str, "progress": 0,
                           "note": _idea_note_text(idea), "owner": ""}],
            }
            # 产出: 带上人在弹窗里确认过的主产出(单选)。象限与估时**不**带(§5.4 第 4 条):
            # 留空 = 未归类 / 未估算, 两处都遵守"不替人判断、未估算 ≠ 0"
            if deliverable:
                new_task["deliverable"] = deliverable
            tasks.append(new_task)
            write_tasks_raw(tasks)

            ok, res = mark_promoted(idea_id, new_no)
            if not ok:
                # 不能说笼统的"失败": 任务其实已经建出来了, 人会重试 —— 然后建出第二条
                self._send_json({"ok": False, "no": new_no,
                                 "error": f"任务已创建（No.{new_no}），"
                                          f"但灵感状态没回写成功：{res}"})
                return
            created = next((t for t in read_tasks() if str(t.get("no")) == new_no), None)
            self._send_json({"ok": True, "no": new_no, "task": created, "idea_id": idea_id})

        else:
            self.send_error(404)

    def log_message(self, format, *args):
        print(f"[serve] {args[0]}")


def main():
    parser = argparse.ArgumentParser(description="Task Flow 本地服务器")
    parser.add_argument("--port", type=int, default=8080, help="端口号 (默认 8080)")
    parser.add_argument("--host", type=str, default="0.0.0.0", help="监听地址 (默认 0.0.0.0)")
    args = parser.parse_args()

    url = f"http://localhost:{args.port}/task_flow.html"
    print(f"[serve] 启动服务器 http://{args.host}:{args.port}")
    print(f"[serve] 访问: {url}")
    print(f"[serve] Ctrl+C 停止")

    # 多线程: 避免浏览器 keep-alive 连接占满导致后续请求全部挂起
    server = ThreadingHTTPServer((args.host, args.port), TaskFlowHandler)
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[serve] 已停止")
        server.server_close()


if __name__ == "__main__":
    main()