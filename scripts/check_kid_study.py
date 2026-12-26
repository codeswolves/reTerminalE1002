"""小猫打卡页回归自检: 逐一点击角色/任务/贴纸/日历, 捕获所有控制台报错。

用法: python scripts/check_kid_study.py
注意: 会真实写入 data/kid_study.json, 脚本运行前请先备份, 运行后请还原。
"""

import os
import sys

from playwright.sync_api import sync_playwright

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
URL = "http://127.0.0.1:8080/lmm.html"

errors = []
console_errors = []


def run():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        page = browser.new_page(viewport={"width": 1100, "height": 1000})
        page.on("pageerror", lambda e: errors.append("pageerror: %s" % e))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.goto(URL, wait_until="networkidle")

        # 1) 点每一个陪伴角色, 右侧应显示对应角色
        names = page.eval_on_selector_all(
            "[data-char]", "els => els.map(e => e.dataset.char)")
        for n in names:
            page.locator('.pup[data-char="%s"], .animal[data-char="%s"]' % (n, n)).first.click()
            page.wait_for_timeout(60)
            shown = page.evaluate("document.getElementById('da-lb').textContent")
            if shown != n:
                errors.append("角色 %s 点了之后右侧显示 %s" % (n, shown))

        # 2) 每个任务都点一次(先确保未勾选, 点完应高亮, 再点取消)
        items = page.eval_on_selector_all(".item .lb", "els => els.map(e => e.textContent)")
        for i in range(len(items)):
            card = page.locator(".item").nth(i)
            if "on" in (card.get_attribute("class") or ""):
                card.click()
                page.wait_for_timeout(120)
            card.click()
            page.wait_for_timeout(150)
            if "on" not in (card.get_attribute("class") or ""):
                errors.append("任务 %s 点完没有高亮" % items[i])
            card.click()
            page.wait_for_timeout(120)

        # 3) 每个贴纸都点一次
        stickers = page.eval_on_selector_all(".sticker .lb", "els => els.map(e => e.textContent)")
        for i in range(len(stickers)):
            page.locator(".sticker").nth(i).click()
            page.wait_for_timeout(120)

        # 4) 日历翻月 + 选日期
        for _ in range(3):
            page.click("text=下个月 →")
            page.wait_for_timeout(120)
        page.click("text=← 上个月")
        page.wait_for_timeout(120)
        cells = page.locator(".cal-cell:not(.blank)")
        if cells.count():
            cells.nth(0).click()
            page.wait_for_timeout(120)
            page.click("#back-today") if page.locator("#back-today").is_visible() else None
            page.wait_for_timeout(120)

        # 5) 备注 / 鼓励按钮
        page.fill("#note-input", "自检")
        page.click("text=保存")
        page.wait_for_timeout(200)
        page.click("text=🎉 今天真棒！")
        page.wait_for_timeout(200)

        state = page.evaluate(
            "() => ({chars: document.querySelectorAll('[data-char]').length,"
            " items: document.querySelectorAll('.item').length,"
            " stickers: document.querySelectorAll('.sticker').length,"
            " imgsBroken: [...document.querySelectorAll('img')].filter(i => !i.complete || !i.naturalWidth).length,"
            " overflowX: document.documentElement.scrollWidth > window.innerWidth})")
        browser.close()
    return state


if __name__ == "__main__":
    st = run()
    print("state:", st)
    if errors:
        print("\n功能问题:")
        for e in errors:
            print(" -", e)
    if console_errors:
        print("\n控制台报错:")
        for e in console_errors[:20]:
            print(" -", e)
    if not errors and not console_errors:
        print("\n全部通过, 未发现报错")
    sys.exit(1 if (errors or console_errors) else 0)
