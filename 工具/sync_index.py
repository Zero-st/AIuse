#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""索引行里的一句话描述，由条目文件头的 description 生成。随资料库走，处理自己所在的库。

用法：
    python sync_index.py --check              索引行和文件头描述必须一致；规矩还要和常驻规则文件一致。只读
    python sync_index.py --write              按文件头描述改对索引行；新条目追加到该节末尾；文件没了的行删掉
    python sync_index.py --adopt-index 目录   接管时做一次：把该目录现有索引行的描述写进各条目的文件头
    加 --only 目录...  只处理这几个目录；加 --dry-run 只打印不落盘；加 --quiet 不逐条打印
    加 --root X 换一个库目录（自测用）

索引行的格式固定为：- [标题](路径) — 描述
标题和先后顺序以索引里现有的为准，脚本不改；新条目的标题取正文的一级标题。
要改一句话描述：只改条目文件头的 description，再跑 --write。
"""
import argparse
import os
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # 换一台机器不一定装了，改用下面的简化读法
    yaml = None

sys.dont_write_bytecode = True
DEFAULT_ROOT = Path(__file__).resolve().parent.parent

MANAGED = ["00-关于我", "10-协作规矩", "20-技能", "30-方法思路", "35-决策记录", "40-技巧",
           "45-规范模板", "50-经验教训", "60-想法"]
SUB_INDEX = {"10-协作规矩": "_索引.md", "20-技能": "_索引.md",
             "45-规范模板": "_索引.md"}  # 这几类的清单在各自目录里，其余在总索引
IN_ROOT = {"20-技能": ["00-技能体系总览.md"]}  # 目录有自己的清单，但这几个文件登记在总索引
DESC_MAX = 100  # 只管登记在总索引里的条目：总索引每次查库都要整份读
REVIEWED_TAIL = "（已审）"  # 接管时不并进描述：文件头里已有状态字段
RULES_FILE = Path.home() / ".claude" / "rules" / "AiUse协作规矩.md"  # 常驻规则文件，每行「标题：描述」
RULES_DIR = "10-协作规矩"
ENTRY = re.compile(r"^- \[(.+?)\]\((.+?)\) — (.*)$")
FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.S)
DESC_LINE = re.compile(r"^description:[ \t]*(.*)$", re.M)
LINE = "- [%s](%s%s) — %s"


def die(msg):
    sys.exit("中止：" + msg)


def parse_front(block):
    """读文件头。没装 PyYAML 时只认「键: 值」一行一项，够这个库用；看不懂就报 ValueError，不猜。"""
    if yaml:
        return yaml.safe_load(block)
    data = {}
    for no, line in enumerate(block.split("\n"), 1):
        if not line.strip() or line.startswith("#"):
            continue
        m = re.match(r"([A-Za-z_-]+):(?:[ \t]+(.*))?$", line)
        if not m:
            raise ValueError("第 %d 行不是「键: 值」" % no)
        value = (m.group(2) or "").strip()
        if value[:1] in ("\"", "'"):
            if len(value) < 2 or value[-1] != value[0] or value[0] in value[1:-1] or "\\" in value:
                raise ValueError("第 %d 行的引号看不懂" % no)
            value = value[1:-1]
        elif re.search(r":\s|:$|\s#", value) or value[:1] in tuple("|>&*!%@`{}"):
            raise ValueError("第 %d 行的值要加引号" % no)
        data[m.group(1)] = value
    return data


def picked(only):
    bad = [d for d in (only or []) if d not in MANAGED]
    if bad:
        die("不认识的目录：%s" % bad)
    return [d for d in MANAGED if not only or d in only]


def groups(root, d):
    """目录 d 的条目分别登记在哪：[(索引文件, 链接前缀, {文件名: 路径})]。"""
    files = {p.name: p for p in sorted((root / d).glob("*.md")) if not p.name.startswith("_")}
    if d not in SUB_INDEX:
        return [(root / "INDEX.md", d + "/", files)]
    special = {n: files.pop(n) for n in IN_ROOT.get(d, []) if n in files}
    out = [(root / d / SUB_INDEX[d], "", files)]
    if d in IN_ROOT:
        out.append((root / "INDEX.md", d + "/", special))
    return out


def own_line(line, prefix):
    """这一行是不是登记在 prefix 下的条目；是就返回 (文件名, 标题, 描述)。"""
    m = ENTRY.match(line)
    if not m or not m.group(2).startswith(prefix):
        return None
    name = m.group(2)[len(prefix):]
    return None if "/" in name else (name, m.group(1), m.group(3))


def load_lines(idx, prefix):
    lines = idx.read_text(encoding="utf-8").split("\n")
    found = {}
    for i, line in enumerate(lines):
        hit = own_line(line, prefix)
        if not hit:
            continue
        if hit[0] in found:
            die("%s 里 %s 登记了两次" % (idx.name, hit[0]))
        found[hit[0]] = (i, hit[1], hit[2])
    return lines, found


def read_desc(path):
    m = FRONT.match(path.read_text(encoding="utf-8"))
    if not m:
        die("%s 没有文件头" % path.name)
    try:
        desc = (parse_front(m.group(1)) or {}).get("description")
    except Exception as e:  # 两种读法报的错不同，都要指出是哪个文件
        die("%s 的文件头读不懂：%s" % (path.name, str(e).splitlines()[0]))
    if not isinstance(desc, str) or not desc.strip() or "\n" in desc:
        die("%s 的文件头里没有单行的 description" % path.name)
    return desc.strip()


def write_desc(path, desc, dry):
    if '"' in desc or "\\" in desc or "\n" in desc:
        die("%s：描述里有英文双引号、反斜杠或换行，没法安全写进文件头：%s" % (path.name, desc[:40]))
    text = path.read_text(encoding="utf-8")
    m = FRONT.match(text)
    front, n = DESC_LINE.subn(lambda _: 'description: "%s"' % desc, m.group(1))
    if n != 1:
        die("%s 的文件头里 description 不是恰好一行" % path.name)
    if (parse_front(front) or {}).get("description") != desc:
        die("%s：写回后读出来和原文不一致" % path.name)
    if not dry:
        path.write_text(text[:m.start(1)] + front + text[m.end(1):], encoding="utf-8")


def h1(path):
    m = re.search(r"^# (.+)$", path.read_text(encoding="utf-8"), re.M)
    return m.group(1).strip() if m else path.stem


def rules_file_problems(root):
    """常驻规则文件里每条「标题：描述」，要和同名规矩文件头的描述一字不差。本机没有这个文件就跳过。"""
    if not RULES_FILE.is_file():
        return []
    out = []
    body = RULES_FILE.read_text(encoding="utf-8").split("\n## ", 1)[0]
    for title, text in re.findall(r"^- ([^：\n]+)：(.+)$", body, re.M):
        p = root / RULES_DIR / (title + ".md")
        if not p.is_file():
            out.append("常驻规则文件里的「%s」：%s 下没有同名文件" % (title, RULES_DIR))
        elif read_desc(p) != text.strip():
            out.append("%s/%s.md：文件头描述和常驻规则文件里那一行不一致，两处要一起改\n"
                       "        规则文件：%s\n        文件头：%s" % (RULES_DIR, title, text.strip(), read_desc(p)))
    return out


def codex_problems(root, home=None):
    """只检查当前 Codex 的查库路径，不要求用户规则逐字复制库内说明。"""
    home = Path(home or os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    for name in ("AGENTS.override.md", "AGENTS.md"):
        path = home / name
        try:
            body = path.read_text(encoding="utf-8-sig").strip()
        except FileNotFoundError:
            continue
        except (OSError, UnicodeError):
            return [f"Codex 无法读取 {name}"]
        if not body:
            continue
        index = root.resolve() / "INDEX.md"
        expected = os.path.normcase(index.as_posix())
        actual = os.path.normcase(body.replace("\\", "/"))
        if not index.is_file() or not re.search(re.escape(expected) + r"(?![\w./\\-])", actual, re.ASCII):
            return [f"Codex 的 {name} 未指向当前库的 INDEX.md，请核对查库路径"]
        return []
    return ["Codex 用户级规则缺失或为空"]


def check(root, only=None):
    """返回不合格的清单；空列表表示全部一致。只读。"""
    problems = []
    dirs = picked(only)
    for d in dirs:
        for idx, prefix, files in groups(root, d):
            _, found = load_lines(idx, prefix)
            where = str(idx.relative_to(root))
            for name, p in files.items():
                desc = read_desc(p)
                if idx.parent == root and len(desc) > DESC_MAX:
                    problems.append("%s/%s：描述 %d 字，登记在总索引里的不超过 %d 字" % (d, name, len(desc), DESC_MAX))
                if name not in found:
                    problems.append("%s/%s：%s 里没有它，跑同步脚本的 --write 补上" % (d, name, where))
                elif found[name][2] != desc:
                    problems.append("%s/%s：索引行和文件头描述不一致；改文件头，再跑同步脚本的 --write\n"
                                    "        索引行：%s\n        文件头：%s" % (d, name, found[name][2], desc))
            for name in found:
                if name not in files:
                    problems.append("%s/%s：%s 里有这一行，但文件不在或不该登记在这里；跑同步脚本的 --write 删掉"
                                    % (d, name, where))
    if RULES_DIR in dirs:
        problems += rules_file_problems(root)
    return problems


def write(root, dry, only=None, quiet=False):
    total = 0
    for d in picked(only):
        for idx, prefix, files in groups(root, d):
            lines, found = load_lines(idx, prefix)
            changed = 0
            for name, (i, title, old) in found.items():
                if name in files and read_desc(files[name]) != old:
                    lines[i] = LINE % (title, prefix, name, read_desc(files[name]))
                    changed += 1
                    quiet or print("改：%s/%s" % (d, name))
            for i in sorted((i for name, (i, _, _) in found.items() if name not in files), reverse=True):
                quiet or print("删：%s" % lines[i][:60])
                del lines[i]
                changed += 1
            new = [n for n in files if n not in found]
            if new:
                cur = [i for i, l in enumerate(lines) if own_line(l, prefix)]
                if cur:
                    at = cur[-1] + 1
                elif idx.parent == root:
                    head = [i for i, l in enumerate(lines) if l.strip() == "## " + d]
                    if not head:
                        die("%s 里没有「## %s」这一节" % (idx.name, d))
                    at = min(head[0] + 2, len(lines))
                    if at < len(lines) and lines[at].strip() == "（暂无）":
                        del lines[at]
                else:
                    at = len(lines) - 1 if lines and lines[-1] == "" else len(lines)
                for k, name in enumerate(new):
                    lines.insert(at + k, LINE % (h1(files[name]), prefix, name, read_desc(files[name])))
                    changed += 1
                    quiet or print("加：%s/%s" % (d, name))
            if changed and not dry:
                idx.write_text("\n".join(lines), encoding="utf-8")
            total += changed
    print("%s索引行 %d 处%s" % ("将改动" if dry else "改动", total, "（试运行，未落盘）" if dry else ""))


def adopt(root, d, dry, quiet=False):
    if d not in MANAGED:
        die("%s 不在脚本的 MANAGED 清单里" % d)
    n = 0
    for idx, prefix, files in groups(root, d):
        _, found = load_lines(idx, prefix)
        missing = [x for x in files if x not in found]
        gone = [x for x in found if x not in files]
        if missing or gone:
            die("接管前索引要先和文件对齐。%s 里没有的：%s；文件不在的：%s" % (idx.name, missing, gone))
        for name, (_, _, text) in found.items():
            desc = text[:-len(REVIEWED_TAIL)].rstrip() if text.endswith(REVIEWED_TAIL) else text
            old = read_desc(files[name])
            if old == desc:
                continue
            write_desc(files[name], desc, dry)
            n += 1
            quiet or print("%s\n    原来：%s\n    改成：%s" % (name, old, desc))
    print("%s：%s %d 个文件的文件头描述%s" % (d, "将改" if dry else "已改", n, "（试运行，未落盘）" if dry else ""))


def main():
    ap = argparse.ArgumentParser(description="索引行由文件头描述生成")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true", help="只读：索引行、文件头、常驻规则文件是否一致")
    g.add_argument("--write", action="store_true", help="按文件头描述改对索引行")
    g.add_argument("--adopt-index", metavar="目录", help="把该目录现有索引行的描述写进文件头")
    ap.add_argument("--only", nargs="+", metavar="目录", help="只处理这几个目录")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不落盘")
    ap.add_argument("--quiet", action="store_true", help="不逐条打印，只打印合计")
    ap.add_argument("--codex", action="store_true", help="只与 --check 同用，另查 Codex 用户规则的索引路径")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="资料库目录")
    a = ap.parse_args()
    root = Path(a.root).resolve()
    if a.codex and not a.check:
        ap.error("--codex 只与 --check 同用")
    if a.check:
        problems = check(root, a.only)
        if a.codex:
            issues = codex_problems(root)
            problems.extend(issues)
            print("Codex 查库路径：" + ("异常" if issues else "匹配（未检查规则语义）"))
        if RULES_DIR in picked(a.only) and not RULES_FILE.is_file():
            print("提示：未找到 Claude 常驻规则文件，跳过该项。")
        for p in problems:
            print("不一致：" + p)
        print("检查 %s：%s" % ("、".join(picked(a.only)), "%d 处不一致" % len(problems) if problems else "全部一致"))
        sys.exit(1 if problems else 0)
    if a.write:
        write(root, a.dry_run, a.only, a.quiet)
    else:
        adopt(root, a.adopt_index, a.dry_run, a.quiet)


if __name__ == "__main__":
    main()
