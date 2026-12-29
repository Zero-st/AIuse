#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""检查可移植资料库 AiUse/ 是否合格。只读，不改任何文件。随资料库走，检查自己所在的库。

用法：
    python check_library.py            检查脚本所在的库
    python check_library.py --root X   检查另一个目录（自测用）

项目名这类只有本机才有的名字，写在库根目录 .claude/本机名字.txt 或 .codex/本机名字.txt，一行一个，不进版本库。
没有这份清单也能跑，会提醒项目名没查。

全部通过退出码 0；有任何一项不过退出码 1。
被误报时不要改这个脚本：换一种写法，或者在回复里向用户提出。
"""
import argparse
import re
import subprocess
import sys
import urllib.parse
from datetime import date, timedelta
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from sync_index import check as index_sync_check, codex_problems, parse_front, yaml  # noqa: E402

DEFAULT_ROOT = HERE.parent

LOCAL_NAMES_FILES = (".claude/本机名字.txt", ".codex/本机名字.txt")
TOOL_DIR = "工具"  # 这里放代码：文件名和路径样式是代码的一部分，不查；真实的用户目录和本机名字照查
SAMPLE_DIR = ("图示", "侧栏导图样品")  # 演示样品：代码和预览页按代码产物同口径，不查带扩展名文件名；真实路径和本机名字照查
LOCAL_REF = (
    r"/home/|~/|\.claude/|(?:^|[^A-Za-z])prd/|evals/"
    r"|[A-Za-z0-9_-]+\.(?:md|sh|py|json|txt|js|env)(?![A-Za-z])"
    r"|记忆 [a-z]|计划 [_a-z]|\[\[")
REAL_PATH = r"/(?:home|Users)/\w[^\s\"']*|[A-Za-z]:\\{1,2}Users\\{1,2}\w[^\s\"']*"
ALLOW_TOKENS = {"Node.js", "node.js", "Next.js", "Vue.js", "D3.js"}  # 公开产品名，不是文件名
BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".webm", ".mp4", ".xmind"}
MD_LINK = re.compile(r"\[[^\]]*\]\([^)]*\)")
PUBLIC_DOMAINS = (
    "github.com", "github.io", "githubusercontent.com", "claude.ai", "claude.com",
    "anthropic.com", "npmjs.com", "pypi.org", "python.org", "google.com",
    "cloudflare.com", "jsdelivr.net", "unpkg.com", "openai.com", "x.com",
    "youtube.com", "obsidian.md",
    "microsoft.com", "mozilla.org", "chromium.org", "npmjs.org", "nodejs.org", "apache.org",
    "kubernetes.io", "docker.com", "gitlab.com", "stackoverflow.com", "wikipedia.org",
    "readthedocs.io", "example.com", "w3.org",
)
SENSITIVE = [
    ("密码类字样", re.compile(r"密码|口令|password|passwd", re.I)),
    ("密钥类字样", re.compile(
        r"api[_-]?key|secret|bearer\s+\S|sk-[A-Za-z0-9_-]{16,}"
        r"|token\s*[=:：]\s*[A-Za-z0-9_-]{12,}", re.I)),
    ("IP 地址", re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")),
    ("邮箱", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")),
    ("域名", re.compile(
        r"(?<![\w@.-])[A-Za-z0-9][A-Za-z0-9-]*(?:\.[A-Za-z0-9-]+)*"
        r"\.(?:edu\.cn|com\.cn|gov\.cn|org\.cn|cn|com|net|org|io|ai)(?![\w-])", re.I)),
]
REQUIRED_KEYS = ("name", "description", "type", "status", "date")
CARD_MAX_LINES = 160  # 2026-11-27 本人定：由 150 抬到 160，当时最长的一张 154 行
CARD_NEW_FROM = "2026-12-24"  # 从这天起写的新卡用短模板，旧卡不重写
CARD_NEW_MAX_LINES = 60
CARD_FIXED = "对应的原始材料不随本库提供"
TEMPLATE_MAX_LINES = 160  # 2026-12-08 规范模板沿用技能卡上限；当时最长的一份约 150 行
TEMPLATE_SECTIONS = ("## 怎么用", "## 为什么这么定", "## 模板正文", "## 原项目里的使用情况")
SUB_INDEX = "_索引.md"  # 协作规矩、技能卡的清单放在各自目录的这个文件里，和总索引一起算登记
INDEX_MAX_BYTES = 18000  # 总索引每次查库都要整份读；超了就该审旧条目或再分层
SHOW = 15  # 每项最多打印几条明细
DUE_AHEAD_DAYS = 14  # 文件头 recheck 里的日期，提前几天开始提醒


def scan_sensitive(text):
    """返回 [(类型, 匹配文本, [行号...])]，同一文本合并行号。"""
    found = {}
    for no, line in enumerate(text.splitlines(), 1):
        for kind, pat in SENSITIVE:
            for m in pat.finditer(line):
                s = m.group(0)
                if kind == "IP 地址" and s in ("127.0.0.1", "0.0.0.0"):
                    continue
                if kind == "域名" and any(
                        s.lower() == d or s.lower().endswith("." + d) for d in PUBLIC_DOMAINS):
                    continue
                found.setdefault((kind, s), []).append(no)
    return [(k, s, nos) for (k, s), nos in sorted(found.items())]


def load_local_names(root):
    """合并本机清单，避免因切换工具丢掉已有检查。"""
    names = set()
    for name in LOCAL_NAMES_FILES:
        path = root / name
        if path.is_file():
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    names.add(line)
    return sorted(names)


def local_artifacts(root):
    """只排除已被 Git 忽略的本机指引和已知临时产物。强制入库后仍检查。"""
    if not (root / ".git").exists():
        return set()
    try:
        raw = subprocess.check_output(
            ["git", "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--",
             "AGENTS.md", "CLAUDE.md", "图示/**/.backup/", ":(glob)图示/.archify-delivery-*/specification.snapshot.json"],
            cwd=root, stderr=subprocess.PIPE)
    except (OSError, subprocess.CalledProcessError):
        print("提醒：无法确认 Git 忽略状态，本次保留本机文件参与检查。")
        return set()
    return {root / item for item in raw.decode("utf-8").split("\0") if item}


def strip_code(text):
    """去掉代码块和行内代码，里面的链接是示例，不算真链接。"""
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    return re.sub(r"`[^`\n]*`", "", text)


def read_front(text):
    if not text.startswith("---\n"):
        return None, "没有文件头"
    end = text.find("\n---", 4)
    if end == -1:
        return None, "文件头没有闭合"
    try:
        data = parse_front(text[4:end])
    except Exception as e:  # 解析失败正是要报告的情况
        return None, "文件头不是合法的 YAML：%s" % str(e).splitlines()[0]
    if not isinstance(data, dict):
        return None, "文件头不是键值结构"
    return data, ""


def load_vocab(readme):
    """从入口说明的「依据类型词表」一节读第一列，词表只在那里维护一份。"""
    parts = readme.read_text(encoding="utf-8").split("## 依据类型词表", 1)
    if len(parts) < 2:
        return []
    rows = [l for l in parts[1].split("\n## ", 1)[0].splitlines() if l.startswith("|")]
    return [r.strip().strip("|").split("|")[0].strip() for r in rows[2:]]


def split_outside_parens(s):
    """按分号拆，但括号里的分号不拆。"""
    parts, buf, depth = [], [], 0
    for ch in s:
        if ch in "（(":
            depth += 1
        elif ch in "）)":
            depth = max(0, depth - 1)
        if ch in "；;" and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


def not_in_vocab(value, vocab):
    return [p for p in split_outside_parens(value) if not any(p.startswith(v) for v in vocab)]


def due_entries(fronts, until):
    """文件头 recheck 里写了日期的条目。fronts 是 {路径: read_front 的结果}。

    返回两份清单：到 until 这天为止该复看的 [(日期, 路径, recheck 原文)]，日期写错的 [(路径, 写错的日期)]。
    一条写了几个日期也只列一次，按最早的那个排。
    """
    due, bad = [], []
    for p, (data, _) in fronts.items():
        text, days = str((data or {}).get("recheck") or ""), []
        for s in re.findall(r"\d{4}-\d{1,2}-\d{1,2}", text):
            try:
                days.append(date.fromisoformat(s))
            except ValueError:  # 13 月、少补零这类，报出来，不悄悄跳过
                bad.append((p, s))
        if days and min(days) <= until:
            due.append((min(days), p, text))
    return sorted(due), bad


def main():
    ap = argparse.ArgumentParser(description="检查 AiUse 资料库")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="要检查的资料库目录")
    ap.add_argument("--codex", action="store_true", help="核对 Codex 用户规则的查库路径")
    args = ap.parse_args()
    root = Path(args.root).resolve()
    if not ((root / "README.md").is_file() and (root / "INDEX.md").is_file()):
        print("错误：%s 不像 AiUse 资料库（缺入口说明或索引）" % root)
        sys.exit(1)

    def rel(p):
        return str(p.relative_to(root))

    # 顶层以点开头的（版本库目录、agent 的计划目录、忽略清单）不属于库内容，不查
    local = local_artifacts(root)
    if local:
        print(f"跳过 Git 已忽略的本机指引和临时产物，共 {len(local)} 个文件。")
    files = sorted(p for p in root.rglob("*")
                   if p.is_file() and not p.relative_to(root).parts[0].startswith(".") and p not in local)
    texts = {p: p.read_text(encoding="utf-8", errors="replace") for p in files
             if p.suffix.lower() not in BINARY_SUFFIXES}
    md = [p for p in files if p.suffix == ".md"]
    content = [p for p in md
               if re.match(r"\d\d-", p.relative_to(root).parts[0]) and not p.name.startswith("_")]
    vocab = load_vocab(root / "README.md")
    fronts = {p: read_front(texts[p]) for p in content}
    results = []  # (检查项, 错误列表, 提醒列表)
    if yaml is None:
        print("提醒：没装 PyYAML，用简化读法读文件头。")

    # 图片等二进制文件按文本读会在压缩数据里碰巧凑出「[[」「~/」，造成误报，不查（2026-12-03 本人同意）
    def is_binary(p):
        if p.suffix.lower() in BINARY_SUFFIXES:
            return True
        with open(p, "rb") as fh:
            return b"\x00" in fh.read(8192)

    names = load_local_names(root)
    by_name = "".join("|" + re.escape(n) for n in names or [])
    doc_ref, tool_ref = re.compile(REAL_PATH + "|" + LOCAL_REF + by_name), re.compile(REAL_PATH + by_name)

    def in_tools(p):
        parts = p.relative_to(root).parts
        return parts[0] == TOOL_DIR or tuple(parts[:2]) == SAMPLE_DIR

    errs, warns = [], []
    if not names:
        warns.append("本机名字清单缺失或为空，项目名未查。可选清单：" + "、".join(LOCAL_NAMES_FILES))
    for p in files:
        if is_binary(p):
            continue
        for no, line in enumerate(texts[p].splitlines(), 1):
            for m in (tool_ref if in_tools(p) else doc_ref).finditer(MD_LINK.sub("", line)):
                if m.group(0) not in ALLOW_TOKENS:
                    errs.append("%s 第 %d 行：%s" % (rel(p), no, m.group(0).strip()))
    results.append(("本机引用（路径、带扩展名的文件名、项目名等；库内链接不算）", errs, warns))

    errs, warns = [], []
    for p in md + [p for p in files if in_tools(p) and p.suffix != ".md" and not is_binary(p)]:
        for kind, s, nos in scan_sensitive(texts[p]):
            if in_tools(p) and (kind == "密码类字样" or s.lower() == "secret"):  # 检查脚本写着这两种查找规则，会查到自己
                continue
            item = "%s 第 %s 行：%s %s" % (rel(p), "、".join(str(n) for n in nos), kind, s)
            (warns if kind == "密码类字样" else errs).append(item)
    results.append(("敏感词（域名、IP、邮箱、密钥算不过；「密码」字样只提醒）", errs, warns))

    errs = []
    for p in content:
        data, why = fronts[p]
        if data is None:
            errs.append("%s：%s" % (rel(p), why))
            continue
        missing = [k for k in REQUIRED_KEYS if not data.get(k)]
        if missing:
            errs.append("%s：文件头缺 %s" % (rel(p), "、".join(missing)))
    results.append(("文件头（能解析，有 name、description、type、status、date）", errs, []))

    errs, index_targets = [], set()
    for p in md:
        for target in re.findall(r"\]\(([^)#\s]+)\)", strip_code(texts[p])):
            if "://" in target:
                continue
            dest = (p.parent / urllib.parse.unquote(target)).resolve()
            if not dest.exists():
                errs.append("%s：链接指向不存在的 %s" % (rel(p), target))
            elif (p.name == "INDEX.md" and p.parent == root) or p.name == SUB_INDEX:
                index_targets.add(dest)
    results.append(("库内链接（没有断链）", errs, []))

    errs = ["%s：索引里没有它" % rel(p) for p in content if p.resolve() not in index_targets]
    results.append(("索引登记（每个条目在总索引或所在目录的 %s 里有一行）" % SUB_INDEX, errs, []))

    size = (root / "INDEX.md").stat().st_size
    errs = [] if size <= INDEX_MAX_BYTES else [
        "INDEX.md 现在 %d 字节，超过 %d：先审一遍旧条目，或把某一类清单搬到所在目录的 %s"
        % (size, INDEX_MAX_BYTES, SUB_INDEX)]
    results.append(("总索引体积（不超过 %d 字节）" % INDEX_MAX_BYTES, errs, []))

    try:
        errs = index_sync_check(root)
    except SystemExit as e:  # 同步脚本遇到结构问题会直接中止，这里转成一条错误
        errs = [str(e)]
    results.append(("索引行和文件头描述一致（只管同步脚本已接管的目录）", errs, []))
    if args.codex:
        results.append(("Codex 查库路径（不检查规则语义）", codex_problems(root), []))

    errs = ["%s：名字里有空格" % rel(p) for p in files if re.search(r"\s", rel(p))]
    results.append(("文件名（不带空格）", errs, []))

    errs = []
    if not vocab:
        errs.append("入口说明里找不到「依据类型词表」")
    for p in content:
        data, _ = fronts[p]
        kind = (data or {}).get("type", "")
        lines = [l for l in texts[p].splitlines() if l.startswith("依据类型：")]
        if kind in ("协作规矩", "规范模板") and not lines:
            errs.append("%s：%s缺「依据类型：」一行" % (rel(p), kind))
        if kind == "规范模板":
            n = len(texts[p].splitlines())
            if n > TEMPLATE_MAX_LINES:
                errs.append("%s：规范模板 %d 行，超过 %d 行" % (rel(p), n, TEMPLATE_MAX_LINES))
            for sec in TEMPLATE_SECTIONS:
                if not re.search(r"^" + re.escape(sec), texts[p], re.M):
                    errs.append("%s：规范模板缺「%s」一节" % (rel(p), sec[3:]))
        for l in lines:
            for bad in not_in_vocab(l[len("依据类型："):].rstrip("。"), vocab):
                errs.append("%s：依据类型「%s」不在词表里" % (rel(p), bad))
        if kind != "技能卡":
            continue
        n = len(texts[p].splitlines())
        limit = CARD_NEW_MAX_LINES if str(data.get("date", "")) >= CARD_NEW_FROM else CARD_MAX_LINES
        if n > limit:
            errs.append("%s：技能卡 %d 行，超过 %d 行" % (rel(p), n, limit))
        if CARD_FIXED not in texts[p]:
            errs.append("%s：技能卡缺那句固定的话「%s」" % (rel(p), CARD_FIXED))
        sec = texts[p].split("## 关键决策", 1)
        rows = [l for l in (sec[1].split("\n## ", 1)[0].splitlines() if len(sec) > 1 else [])
                if l.startswith("|")][2:]
        if not rows:
            errs.append("%s：技能卡的「关键决策」表是空的" % rel(p))
        for r in rows:
            cells = [c.strip() for c in r.strip().strip("|").split("|")]
            for bad in not_in_vocab(cells[-1], vocab):
                errs.append("%s：决策「%s」的依据类型「%s」不在词表里" % (rel(p), cells[0], bad))
    results.append(("依据类型、技能卡和规范模板专项", errs, []))

    print("检查 %s：%d 个文件，其中条目 %d 个" % (root, len(files), len(content)))
    failed = 0
    for name, errs, warns in results:
        print("[%s] %s%s" % ("不过" if errs else "通过", name, "：%d 处" % len(errs) if errs else ""))
        for e in errs[:SHOW]:
            print("    " + e)
        if len(errs) > SHOW:
            print("    ……还有 %d 处" % (len(errs) - SHOW))
        for w in warns[:SHOW]:
            print("    提醒：" + w)
        failed += bool(errs)
    due, bad = due_entries(fronts, date.today() + timedelta(days=DUE_AHEAD_DAYS))
    if due or bad:  # 只提醒，不算不过
        print("[提醒] 该复看的条目（recheck 的日期已到，或 %d 天内到）：%d 条" % (DUE_AHEAD_DAYS, len(due)))
        for _, p, text in due:
            print("    %s：%s" % (rel(p), text))
        for p, s in bad:
            print("    %s：recheck 里的日期 %s 不对，要写成 YYYY-MM-DD" % (rel(p), s))
    if failed:
        print("结果：%d 项不过。" % failed)
        print("提示：公开工具的脚本名去掉扩展名再写；库内文件之间用 Markdown 链接；"
              "公开域名被误报时改成文字描述，或在回复里向用户提出，不要改这个脚本。")
        sys.exit(1)
    print("结果：全部通过。")


if __name__ == "__main__":
    main()
