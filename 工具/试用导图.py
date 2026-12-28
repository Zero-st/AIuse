"""为本项目复用 project-mindmap。无参数时只从现有导图刷新 HTML 预览。"""
import argparse
import html
import json
from pathlib import Path
import re
import shutil
import subprocess
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "图示"
MAP = FOLDER / "AiUse协作试用.xmind"
HELPER = Path.home() / ".agents/skills/project-mindmap/scripts/xmind-project-map.mjs"


def read_map():
    with ZipFile(MAP) as archive:
        return json.loads(archive.read("content.json"))[0]["rootTopic"]


def children(topic):
    return topic.get("children", {}).get("attached", [])


def check_targets(before, patch):
    # 改名必须带原 ID，避免把改名误作新增。
    for child in patch.get("children", []):
        key = "id" if "id" in child else "title"
        matches = [c for c in children(before) if c[key] == child[key]]
        if len(matches) > 1 or (not matches and key == "id"):
            raise SystemExit("节点已变化或重名，先回读导图再更新。")
        if matches:
            check_targets(matches[0], child)


def update(data, runtime):
    node = shutil.which("node")
    if not node or not HELPER.is_file() or not runtime.is_dir():
        raise SystemExit("缺少现有 Node、技能助手或运行目录，未改导图。")
    before = read_map()
    patch = json.loads(data.read_text(encoding="utf-8-sig"))["root"]
    if patch["title"] != before["title"]:
        raise SystemExit("根主题不符，未改导图。")
    check_targets(before, patch)
    # 仅在子进程中替换旧安装位置，保持技能原文件和工作区校验不变。
    source = HELPER.read_text(encoding="utf-8")
    for name, value in (("runtime", runtime.resolve()), ("nodeExe", Path(node))):
        line = f"const {name} = {json.dumps(value.as_posix())};"
        source, count = re.subn(rf"^const {name} = '[^'\n]+';$", lambda _: line, source, flags=re.M)
        if count != 1:
            raise SystemExit("技能助手已更新，请重新核对运行路径。")
    subprocess.run([node, "--input-type=module", "-", "--project-root", str(ROOT),
                    "--diagram-dir", FOLDER.name, "--filename", MAP.name, "--input", str(data)],
                   input=source.encode(), check=True)
    after = read_map()
    ids = {b["id"] for b in children(after)}
    if before["id"] != after["id"] or any(b["id"] not in ids for b in children(before)):
        raise SystemExit("根主题或主分支发生变化，请检查备份。")


def outline(topic):
    label = html.escape(topic["title"])
    nested = "".join(outline(t) for t in children(topic))
    if nested:
        return f"<li><details open><summary>{label}</summary><ul>{nested}</ul></details></li>"
    return f"<li>{label}</li>"


def preview(root):
    title = html.escape(root["title"])
    body = "".join(outline(t) for t in children(root))
    page = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>TITLE</title><style>
body{margin:7vh auto;padding:0 5%;max-width:1100px;background:#f4f6fa;color:#192e49;
font:17px/1.7 system-ui,'Microsoft YaHei',sans-serif}
header{color:#286b68;font-size:14px;letter-spacing:2px}h1{margin:.3em 0 1em}
ul{list-style:none;margin:0;padding:0}main>ul{display:grid;gap:20px;grid-template-columns:1fr 1fr}
main>ul>li{--ink:#216760;border-top:4px solid var(--ink);background:white;padding:24px;border-radius:12px}
main>ul>li:nth-child(2){--ink:#345eb1}main>ul>li:nth-child(3){--ink:#6842a0}
main>ul>li:last-child{--ink:#935414}summary{cursor:pointer;font-weight:650;color:var(--ink);font-size:19px}
details ul{margin:18px 0 0 7px;border-left:2px solid #dbe2ed}details li{padding:6px 0 6px 19px;position:relative}
details li:before{content:'';position:absolute;left:0;top:1.2em;width:12px;border-top:2px solid #dbe2ed}
@media(max-width:760px){main>ul{grid-template-columns:1fr}}
</style><header>AIUSE　/　协作决策导图　·　点击分支可折叠</header>
<h1>TITLE</h1><main><ul>BODY</ul></main></html>"""
    MAP.with_suffix(".html").write_text(page.replace("TITLE", title).replace("BODY", body), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    if FOLDER.resolve().parent != ROOT or MAP.resolve().parent != FOLDER or MAP.with_suffix(".html").is_symlink():
        parser.error("请检查图示目录及文件的实际位置")
    if args.input:
        if not args.runtime:
            parser.error("更新时需要 --runtime")
        update(args.input, args.runtime)
    preview(read_map())
