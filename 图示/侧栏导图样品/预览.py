"""本机只读预览。运行 python -B 预览.py，关闭页面 30 分钟后退出。"""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from time import monotonic
from zipfile import ZipFile, BadZipFile

DIR = Path(__file__).resolve().parent
SOURCE = DIR / '评论筛选.xmind'
HTML = DIR / '评论筛选.html'
HOST = '127.0.0.1'
PORT = 37841


def topic(node):
    return dict(id=node['id'], title=node['title'], children=[
        topic(c) for c in node.get('children', {}).get('attached', [])
    ])


def snapshot():
    if SOURCE.is_symlink() or SOURCE.resolve().parent != DIR:
        raise ValueError('请使用样品目录内的源图')
    stamp = SOURCE.stat().st_mtime_ns
    with ZipFile(SOURCE) as archive:
        tree = topic(json.loads(archive.read('content.json'))[0]['rootTopic'])
    names = [c['title'].split('｜')[0] for c in tree['children']]
    if (names.count('进行中') != 1 or names.count('下一步') != 1
            or SOURCE.stat().st_mtime_ns != stamp):
        raise ValueError('等待完整的步骤变更')
    return dict(root=tree, time=stamp // 1_000_000)


class Preview(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get('Host') != f'{HOST}:{PORT}':
            return self.send_error(403)
        if self.path == '/':
            data = HTML.read_bytes()
            mime = 'text/html'
        elif self.path == '/map':
            try:
                data = json.dumps(snapshot(), ensure_ascii=False).encode()
            except (BadZipFile, OSError, ValueError, KeyError, IndexError):
                return self.send_error(503, 'Waiting for complete map')
            mime = 'application/json'
        else:
            return self.send_error(404)
        self.server.last = monotonic()
        self.send_response(200)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy', "default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)


if __name__ == '__main__':
    with HTTPServer((HOST, PORT), Preview) as server:
        server.timeout = 2
        server.last = monotonic()
        print(f'http://{HOST}:{PORT}/', flush=True)
        while monotonic() - server.last < 1800:
            server.handle_request()
