#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""markmap 导图的本机预览：源文件一改，打开着的页面自己更新。

用法：
    python mindmap_preview.py 图.md             启动后打印链接，用编辑器自带的浏览器打开，放在右侧看
    加 --out 目录     把每次生成的网页留一份；不加就只放内存里
    加 --idle 1800    页面关闭多少秒后自动退出；--port 指定端口，默认由系统分配空闲的

只监听本机，链接里的随机串不对就拒绝。要先装 @markmap/cli。
"""
import argparse
import html
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.dont_write_bytecode = True
HOST = "127.0.0.1"

PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>__TITLE__</title>
<style>
html,body{margin:0;height:100%;overflow:hidden;background:#fff}
iframe{position:absolute;inset:0;width:100%;height:100%;border:0}
#bar{position:absolute;z-index:9;top:0;left:0;right:0;padding:6px 12px;background:#b42318;color:#fff;
font:14px/1.5 system-ui,sans-serif}
#bar[hidden]{display:none}
</style>
<div id="bar" role="status" hidden></div>
<script>
const bar = document.getElementById('bar');
let shown = -1, current = null, loading = false;
function say(text) { bar.textContent = text; bar.hidden = !text; }
function load(v) {
  loading = true;                       // 新图载入好再换掉旧图，中间不闪白
  const next = document.createElement('iframe');
  next.style.visibility = 'hidden';
  next.onload = () => {
    next.style.visibility = '';
    if (current) current.remove();
    current = next; shown = v; loading = false;
  };
  next.src = 'map?v=' + v;
  document.body.append(next);
}
async function tick() {
  try {
    const r = await fetch('state', {cache: 'no-store'});
    if (!r.ok) throw new Error(r.status);
    const s = await r.json();
    say(s.error ? (s.version ? '更新失败，当前是旧图：' : '还没有生成出图：') + s.error : '');
    if (s.version && s.version !== shown && !loading) load(s.version);
  } catch (e) {
    say('预览已停止，当前是旧图。要接着看，请重新启动预览。');
  }
  setTimeout(tick, 1000);
}
tick();
</script></html>"""


class State:
    def __init__(self, source, markmap, work, keep):
        self.source, self.markmap, self.work, self.keep = source, markmap, work, keep
        self.version, self.error, self.body = 0, "", b""
        self.last = time.monotonic()

    def stamp(self):
        try:
            s = self.source.stat()
            return s.st_mtime_ns, s.st_size, s.st_ino
        except OSError:
            return None

    def build(self):
        """先生成到临时目录，成功才换上；失败保留上一张图。"""
        tmp = self.work / "map.html"
        try:
            r = subprocess.run([self.markmap, str(self.source), "-o", str(tmp), "--no-open"],
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
            if r.returncode or not tmp.is_file() or not tmp.stat().st_size:
                lines = (r.stderr or r.stdout).strip().splitlines()
                raise RuntimeError(lines[-1][:200] if lines else "markmap 退出码 %d" % r.returncode)
            body = tmp.read_bytes()
            if self.keep:
                (self.keep / (self.source.stem + ".html")).write_bytes(body)
            self.body, self.error = body, ""
            self.version += 1
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as e:
            self.error = str(e)
        finally:
            tmp.unlink(missing_ok=True)
        print("第 %d 版%s" % (self.version, "，失败：" + self.error if self.error else ""), flush=True)

    def watch(self):
        built = seen = object()
        while True:
            now = self.stamp()
            if now is None:
                self.error, built = "找不到源文件", None
            elif now != built and now == seen:  # 连续两次一样才算写完，避免读到半个文件
                self.build()
                built = now
            seen = now
            time.sleep(0.4)


def make_handler(state, token):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, data, mime):
            self.send_response(200)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "frame-ancestors 'self'")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            prefix = "/%s/" % token
            if self.headers.get("Host") != "%s:%d" % (HOST, self.server.server_port) \
                    or not secrets.compare_digest(path[:len(prefix)].encode(), prefix.encode()):
                return self.send_error(403)
            state.last = time.monotonic()
            name = path[len(prefix):]
            if name == "":
                self.reply(PAGE.replace("__TITLE__", html.escape(state.source.stem)).encode(), "text/html")
            elif name == "state":
                self.reply(json.dumps({"version": state.version, "error": state.error},
                                      ensure_ascii=False).encode(), "application/json")
            elif name == "map" and state.body:
                self.reply(state.body, "text/html")
            else:
                self.send_error(404)

    return Handler


def main():
    ap = argparse.ArgumentParser(description="markmap 导图的本机预览")
    ap.add_argument("source")
    ap.add_argument("--port", type=int, default=0, help="0 表示由系统分配空闲端口")
    ap.add_argument("--idle", type=int, default=1800, help="多少秒没有页面访问就退出")
    ap.add_argument("--out", help="把生成的网页留一份在这个目录")
    ap.add_argument("--markmap", default=shutil.which("markmap"), help="markmap 命令的路径")
    a = ap.parse_args()
    source = Path(a.source).resolve()
    if not source.is_file():
        sys.exit("找不到源文件：%s" % source)
    if not a.markmap:
        sys.exit("找不到 markmap 命令")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # 被停掉时也把临时目录清干净
    keep = Path(a.out).resolve() if a.out else None
    if keep:
        keep.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mindmap-") as work:
        serve(State(source, a.markmap, Path(work), keep), a.port, a.idle)


def serve(state, port, idle):
    token = secrets.token_urlsafe(16)
    server = ThreadingHTTPServer((HOST, port), make_handler(state, token))
    server.daemon_threads = True
    threading.Thread(target=state.watch, daemon=True).start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print("PID %d\nhttp://%s:%d/%s/" % (os.getpid(), HOST, server.server_port, token), flush=True)
    try:
        while time.monotonic() - state.last < idle:
            time.sleep(1)
        print("没有页面在看，自动退出", flush=True)
    except KeyboardInterrupt:
        pass
    server.shutdown()


if __name__ == "__main__":
    main()
