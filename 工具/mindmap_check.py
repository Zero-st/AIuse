#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""在真浏览器里检查一张 markmap 导图画出来的样子。只读源文件。

用法：
    python mindmap_check.py 图.md             全部通过退出码 0，有一项不过退出码 1
    加 --shots 目录   留下半屏、全屏、点开说明三张截图
    加 --chrome 路径  浏览器不在默认位置时用

查这些：编号不重复且递增、节点一个不少、卡片不重叠、不出画面、不被右下角工具栏盖住、主分支不撞色、标题都是一行、灰点点得开。
左右展开又有「等你定」那一段的，再查：它之前的段都在右边，它和后面的都在左边。
要先装 @markmap/cli、Chrome 和 Python 的 websocket-client。
"""
import argparse
import base64
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from mindmap_palette import plain  # noqa: E402

VIEWS = (("半屏", 960, 990), ("全屏", 1900, 990))
VIEW = "document.querySelector('markmap-view').shadowRoot"
CARDS = """(()=>{const g=[...%s.querySelectorAll('g[data-node-id]')].filter(x=>x.querySelector(':scope>rect'));
return g.length?JSON.stringify(g.map(x=>{const q=x.querySelector(':scope>rect'),b=q.getBoundingClientRect(),t=x.querySelector('text');
const d=[...x.querySelectorAll('rect')].find(e=>(e.getAttribute('fill')||e.style.fill||'').includes('note-dot')),e=d&&d.getBoundingClientRect();
return {s:x.textContent.replace(/\\s+/g,' ').trim(),x:b.x,y:b.y,w:b.width,h:b.height,c:getComputedStyle(q).stroke,
f:t?parseFloat(getComputedStyle(t).fontSize)*t.getScreenCTM().a:0,dot:e?[e.x+e.width/2,e.y+e.height/2]:null}})):null})()""" % VIEW
POPOVER = """(()=>{const f=r=>{for(const e of r.querySelectorAll('*')){if(e.classList.contains('markmap-popover'))return e;
if(e.shadowRoot){const x=f(e.shadowRoot);if(x)return x}}};const p=f(document);if(!p)return null;
const b=p.getBoundingClientRect();return b.width>0&&b.left>=0&&b.right<=innerWidth?p.innerText.trim():null})()"""


def squash(s):
    return re.sub(r"\s", "", s)


def wait(fn, sec):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.2)
    return None


class Page:
    """用调试协议开一个页面。端口由系统分配，只听本机；用独立的用户目录，不碰日常用的浏览器。"""

    def __init__(self, chrome, work, url):
        import websocket
        profile = work / "profile"
        self.proc = subprocess.Popen(
            [chrome, "--headless=new", "--password-store=basic", "--no-first-run", "--remote-debugging-port=0",
             "--user-data-dir=%s" % profile, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            flag = profile / "DevToolsActivePort"
            port = wait(lambda: flag.is_file() and flag.read_text().split("\n")[0], 30)
            if not port:
                sys.exit("浏览器没起来")

            def tabs():
                with urllib.request.urlopen("http://127.0.0.1:%s/json" % port, timeout=5) as r:
                    return [t for t in json.load(r) if t["type"] == "page"]
            self.ws = websocket.create_connection(wait(tabs, 15)[0]["webSocketDebuggerUrl"],
                                                  suppress_origin=True, timeout=20)
        except BaseException:
            self.close()
            raise
        self.n = 0

    def cmd(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("id") == self.n:
                return m.get("result", {})

    def js(self, code):
        return self.cmd("Runtime.evaluate", expression=code, returnByValue=True).get("result", {}).get("value")

    def shot(self, path):
        path.write_bytes(base64.b64decode(self.cmd("Page.captureScreenshot", format="png")["data"]))

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


def number_problems(body):
    """段号递增不重复；小项的段号和所在的段一致，小号只许递增，可以有空号（定了的挪走，原号不补）。"""
    out, seg, last = [], 0, 0
    for mark, title in re.findall(r"^(##|-)\s+(.+)$", body, re.M):
        title = plain(title)
        m = re.match(r"(\d+) " if mark == "##" else r"(\d+)\.(\d+) ", title)
        if not m:
            out.append("没有编号：" + title)
        elif mark == "##":
            if int(m.group(1)) <= seg:
                out.append("段号没有递增：" + title)
            seg, last = int(m.group(1)), 0
        else:
            if int(m.group(1)) != seg or int(m.group(2)) <= last:
                out.append("编号重复、倒退或段号不对：" + title)
            last = int(m.group(2))
    return out


def wrong_side(text, body, cards):
    """放错边的段。「等你定」之前是发生过的，该在右边；它和后面的该在左边。没有这一段或不是左右展开的，返回 None。"""
    segs = [squash(plain(t)) for t in re.findall(r"^## (.+)$", body, re.M)]
    wait_at = next((i for i, s in enumerate(segs) if "等你定" in s), None)
    if wait_at is None or not re.search(r"^  layout: two-sided\s*$", text, re.M):
        return None
    x = {squash(c["s"]): c["x"] for c in cards}
    root = x.get(squash(plain(re.search(r"^# (.+)$", body, re.M).group(1))), 0)
    return ["%s 跑到了%s边" % (s, "右" if x[s] > root else "左")
            for i, s in enumerate(segs) if s in x and (x[s] > root) != (i < wait_at)]


def main():
    ap = argparse.ArgumentParser(description="检查 markmap 导图画出来的样子")
    ap.add_argument("source")
    ap.add_argument("--shots", help="截图放在这个目录")
    ap.add_argument("--chrome", default=next(filter(None, map(shutil.which, (
        "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"))), None))
    a = ap.parse_args()
    try:
        import websocket  # noqa: F401
    except ImportError:
        sys.exit("缺 websocket-client：在这个 Python 里装上再跑")
    markmap = shutil.which("markmap")
    if not markmap or not a.chrome:
        sys.exit("找不到 %s" % ("markmap 命令" if not markmap else "浏览器，用 --chrome 指定"))
    shots = Path(a.shots).resolve() if a.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)

    bad = []

    def ok(name, cond, extra=""):
        print("[%s] %s%s" % ("通过" if cond else "不过", name, "：" + extra if extra else ""))
        cond or bad.append(name)

    text = Path(a.source).read_text(encoding="utf-8")
    body = text.split("\n---\n", 1)[-1]
    want = [plain(m) for m in re.findall(r"^(?:#{1,6}|\s*-)\s+(.+)$", body, re.M)]
    wrong = number_problems(body)
    ok("编号", not wrong, "；".join(wrong[:3]))

    with tempfile.TemporaryDirectory(prefix="mindmap-", ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        copy, html = tmp / "map.md", tmp / "map.html"  # 副本里去掉折叠，才数得全
        copy.write_text(re.sub(r"<!--\s*markmap:\s*fold(All)?\s*-->", "", text), encoding="utf-8")
        subprocess.run([markmap, str(copy), "-o", str(html), "--no-open"], check=True, capture_output=True)
        page = Page(a.chrome, tmp, html.as_uri())
        try:
            for name, w, h in VIEWS:
                page.cmd("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=False)
                page.cmd("Page.reload")
                time.sleep(1.5)  # 等展开动画停下来再量
                raw = wait(lambda: page.js(CARDS), 15)
                if not raw:
                    ok(name + "：画出图来", False)
                    continue
                n = json.loads(raw)
                ok(name + "：节点一个不少", sorted(squash(c["s"]) for c in n) == sorted(map(squash, want)),
                   "源文件 %d，页面 %d" % (len(want), len(n)))
                hit = [c["s"] + " 和 " + d["s"] for i, c in enumerate(n) for d in n[i + 1:]
                       if c["x"] < d["x"] + d["w"] and d["x"] < c["x"] + c["w"]
                       and c["y"] < d["y"] + d["h"] and d["y"] < c["y"] + c["h"]]
                ok(name + "：卡片不重叠", not hit, "；".join(hit[:3]))
                out = [c["s"] for c in n if c["x"] < 0 or c["y"] < 0 or c["x"] + c["w"] > w or c["y"] + c["h"] > h
                       or (c["x"] + c["w"] > w - 210 and c["y"] + c["h"] > h - 44)]
                ok(name + "：不出画面，不被工具栏盖住", not out, "；".join(out[:3]))
                heads = {squash(plain(t)) for t in re.findall(r"^#{1,2} (.+)$", body, re.M)}
                top = [c for c in n if squash(c["s"]) in heads]
                ok(name + "：中心主题和主分支不撞色", len({c["c"] for c in top}) == len(heads), "%d 个" % len(heads))
                side = wrong_side(text, body, n)
                if side is not None:
                    ok(name + "：发生过的在右边，等你定的和以后的在左边", not side,
                       "；".join(side) + "。把最早做完的几项并起来，细节留在说明里" if side else "")
                low = min(c["h"] for c in n)
                tall = [c["s"] for c in n if c["h"] > 1.4 * low]
                ok(name + "：标题都是一行", not tall, "；".join(tall[:3]))
                print("       字号约 %.1f 像素" % min(c["f"] for c in n))
                if shots:
                    page.shot(shots / (name + ".png"))
                dots = [c for c in n if c["dot"]]
                if name == VIEWS[0][0] and dots:
                    x, y = dots[-1]["dot"]
                    for t in ("mousePressed", "mouseReleased"):
                        page.cmd("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=1)
                    ok(name + "：灰点点得开", bool(wait(lambda: page.js(POPOVER), 3)), dots[-1]["s"])
                    if shots:
                        time.sleep(0.5)
                        page.shot(shots / "点开说明.png")
        finally:
            page.close()
    print("结果：" + ("%d 项不过" % len(bad) if bad else "全部通过"))
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
