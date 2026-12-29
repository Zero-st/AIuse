#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""给 markmap 导图的主分支配不重复的颜色，写回文件头的 color 那一行。

用法：
    python mindmap_palette.py 图.md

markmap 按分支标题的哈希值从色表里取色，不按先后，所以容易撞色。这里找一个够长的色表，让每个分支落在不同的格子上。
最后两个主分支固定是「等你定」和「接下来」，用橙和灰；前面的是经过，从蓝渐变到绿再到暖色。
文件头要有 colorDepth: 2 和 color 这一行。主分支改名、增删以后要重跑。哈希算法对应 @markmap/cli 1.1.2。
"""
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = "#343A40"  # 中心主题单独一个颜色，不和任何分支同色
PAST = ["#3B5BDB", "#1C7ED6", "#0C8599", "#099268", "#5C940D", "#A07800", "#9C36B5", "#C2255C"]
LAST = ["#D9480F", "#868E96"]
DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"


def node_hash(s):
    t = 2166136261
    for unit in memoryview(s.encode("utf-16-le")).cast("H"):
        t = ((t ^ unit) * 16777619) & 0xFFFFFFFF
    out = ""
    while t:
        t, r = divmod(t, 36)
        out = DIGITS[r] + out
    return out.rjust(7, "0")


def plain(s):
    """标题去掉状态记号，和网页上显示的文字一样。"""
    s = re.sub(r"^\[[ x]\]\s*", "", re.sub(r"<!--.*?-->", "", s).strip())
    return re.sub(r"\*\*|==|~~|\*", "", s).strip()


def slots(titles, n):
    """中心主题和各主分支落在 n 格色表的哪一格。root 是 markmap 给中心主题的固定编号。"""
    return [int(node_hash(i), 36) % n for i in ["root"] + [node_hash("root\0" + t) for t in titles]]


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    path = Path(sys.argv[1])
    text = path.read_text(encoding="utf-8")
    titles = [plain(t) for t in re.findall(r"^## (.+)$", text, re.M)]
    if not 3 <= len(titles) <= len(PAST) + len(LAST):
        sys.exit("主分支 %d 个，只支持 3～%d 个" % (len(titles), len(PAST) + len(LAST)))
    colors = [ROOT] + PAST[:len(titles) - 2] + LAST
    n = next((n for n in range(len(colors), 500) if len(set(slots(titles, n))) == len(colors)), None)
    if n is None:
        sys.exit("配不出不重复的颜色：主分支里有重名的吗？")
    table = [LAST[1]] * n
    for k, c in zip(slots(titles, n), colors):
        table[k] = c
    line = "  color: [%s]" % ", ".join('"%s"' % c for c in table)
    text, hit = re.subn(r"^  color: .*$", line, text, count=1, flags=re.M)
    if not hit:
        sys.exit("文件头里没有 color 这一行")
    path.write_text(text, encoding="utf-8")
    print("色表 %d 格，中心主题和 %d 个主分支颜色各不相同" % (n, len(titles)))


if __name__ == "__main__":
    main()
