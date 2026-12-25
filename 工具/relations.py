#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""查谁引用了某一条、哪些条目该复看。只读，不改任何文件。随资料库走，查自己所在的库。

用法：
    python relations.py who 文档头写明状态        谁链到这一条，附那句话；再列第二层
    python relations.py due                      今天为止该复看谁；加 --date 2027-01-25 看到那天为止
    python relations.py due --event archify      这件事发生后该复看谁

只用两样现成的东西：条目正文里的库内链接，和文件头的 recheck（写法：什么时候；看什么）。
查不到的：照抄了内容却没加链接的地方，没写 recheck 的条目。
"""
import argparse
import re
import sys
import urllib.parse
from datetime import date
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_library import DEFAULT_ROOT, due_entries, read_front, strip_code  # noqa: E402

LINK = re.compile(r"\[([^\]]*)\]\(([^)#\s]+)[^)]*\)")
VERSION_BOUND = re.compile(r"升级后.{0,6}验证")  # 正文里说了要复看的固定说法


def quote(line, m):
    """链接所在的那半句：往两边找到分号、句号或表格竖线为止，链接只留标题。"""
    left = max(line.rfind(c, 0, m.start()) for c in "；。|") + 1
    ends = [i for i in (line.find(c, m.end()) for c in "；。|") if i != -1]
    text = LINK.sub(r"「\1」", line[left:min(ends) if ends else len(line)])
    text = text.replace("**", "").strip(" -")
    return text if len(text) <= 90 else text[:90] + "……"


def linked_from(texts):
    """{条目: {链到它的条目: [那句话]}}。只算正式条目，索引和入口说明不算。"""
    found = {p: {} for p in texts}
    for src, text in texts.items():
        for line in strip_code(text).splitlines():
            for m in LINK.finditer(line):
                if "://" in m.group(2):
                    continue
                dest = (src.parent / urllib.parse.unquote(m.group(2))).resolve()
                if dest in found and dest != src:
                    found[dest].setdefault(src, []).append(quote(line, m))
    return found


def plain(s):
    """去掉标点和空格再比：文件名里没有标题里的逗号、冒号。"""
    return re.sub(r"[\W_]+", "", s).lower()


def who(texts, words, rel):
    hits = [p for p in texts if plain(words) and plain(words) in plain(p.stem)]
    hits = [p for p in hits if plain(p.stem) == plain(words)] or hits
    if len(hits) != 1:
        print("匹配到 %d 条，写长一点：" % len(hits) if hits else "没有标题里带「%s」的条目" % words)
        for p in hits:
            print("    " + rel(p))
        return 1
    found = linked_from(texts)
    first = found[hits[0]]
    print("%s\n第一层，直接链到它的 %d 条：" % (rel(hits[0]), len(first)))
    for p, quotes in first.items():
        print("    %s\n        %s" % (rel(p), "\n        ".join(dict.fromkeys(quotes))))
    second = {}
    for mid in first:
        for p in found[mid]:
            if p != hits[0] and p not in first:
                second.setdefault(p, []).append(mid.stem)
    print("第二层，链到上面那些的 %d 条：" % len(second))
    for p, mids in second.items():
        print("    %s（经由：%s）" % (rel(p), "、".join(mids)))
    return 0


def due(texts, until, event, rel):
    fronts = {p: read_front(t) for p, t in texts.items()}
    checks = {p: str((data or {}).get("recheck") or "") for p, (data, _) in fronts.items()}
    if event:
        rows, bad = [(p, c) for p, c in checks.items() if event.lower() in c.lower()], []
        print("「%s」之后该复看的 %d 条：" % (event, len(rows)))
    else:
        dated, bad = due_entries(fronts, until)
        rows = [(p, c) for _, p, c in dated]
        print("到 %s 为止该复看的 %d 条：" % (until, len(rows)))
    for p, c in rows:
        print("    %s：%s" % (rel(p), c))
    for p, s in bad:
        print("    %s：recheck 里的日期 %s 不对，要写成 YYYY-MM-DD" % (rel(p), s))
    missing = sum(1 for p, t in texts.items() if not checks[p] and VERSION_BOUND.search(t))
    if event and missing:
        print("注意：另有 %d 条正文写着升级后要验证，但没写 recheck，不在上面。" % missing)
    return 0


def main():
    ap = argparse.ArgumentParser(description="查谁引用了某一条、哪些条目该复看")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="资料库目录")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("who", help="谁链到这一条").add_argument("title", help="标题的一部分")
    d = sub.add_parser("due", help="该复看谁").add_mutually_exclusive_group()
    d.add_argument("--date", type=date.fromisoformat, default=date.today(), help="到哪天为止，YYYY-MM-DD")
    d.add_argument("--event", help="recheck 里的词，例如 archify、Claude Code、换一代模型")
    a = ap.parse_args()
    root = Path(a.root).resolve()
    texts = {p: p.read_text(encoding="utf-8") for p in sorted(root.glob("[0-9][0-9]-*/**/*.md"))
             if not p.name.startswith("_")}

    def rel(p):
        return str(p.relative_to(root))

    sys.exit(who(texts, a.title, rel) if a.cmd == "who" else due(texts, a.date, a.event, rel))


if __name__ == "__main__":
    main()
