"""AiUse 对照题库：换一代模型时重跑，看哪些条目模型已经会了。怎么判、有什么局限见同目录 说明.md。

python -I run.py --model <模型全名> smoke            最短输入，验证隔离参数还能用
python -I run.py --model <模型全名> base [题号…]      不给条目，每题 2 次；不写题号就跑全部 22 题
python -I run.py --model <模型全名> with [题号…]      给条目（读库里当前的正文），每题 2 次
python -I run.py --model <模型全名> show base|with [题号…]   按关键点列出答案片段，供人判分

原始答案写在库根目录的 .claude/题库结果/<模型全名>/，不进版本库。已有的答案一律跳过不覆盖；要重跑就先删掉那几个文件。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIB = HERE.parent.parent  # 脚本所在的库
RESULTS = LIB / ".claude" / "题库结果"
QS = {q["id"]: q for q in json.loads((HERE / "题目.json").read_text(encoding="utf-8"))}
TOKENS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")


def body(p):
    t = p.read_text(encoding="utf-8")
    return t[t.index("\n---", 4) + 4:].strip() if t.startswith("---\n") else t


def call(model, out, empty, system, q, stem):
    md, js = out / (stem + ".md"), out / (stem + ".json")
    if md.exists() and md.stat().st_size:
        return stem, "skip"
    r = subprocess.run(
        ["claude", "-p", "--model", model, "--effort", "medium", "--system-prompt", system,
         "--tools", "", "--safe-mode", "--strict-mcp-config", "--disable-slash-commands",
         "--no-session-persistence", "--output-format", "json"],
        input=q, capture_output=True, encoding="utf-8", cwd=empty, timeout=600,
        env={k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")})
    try:
        d = json.loads(r.stdout)
    except ValueError:
        return stem, "失败：" + (r.stderr or r.stdout)[:200]
    if d.get("is_error"):
        return stem, "失败：" + str(d.get("result"))[:200]
    used = list(d.get("modelUsage") or {})
    if not any(m.startswith(model) for m in used):
        return stem, "失败：要的是 %s，实际用的是 %s，没有保存" % (model, used)
    md.write_text(d["result"], encoding="utf-8")
    js.write_text(json.dumps({"usage": d.get("usage"), "model": used}), encoding="utf-8")
    return stem, "ok"


def show(out, kind, ids):
    for sid in ids:
        print("\n#### %s %s" % (sid, QS[sid]["entry"]))
        for i in (1, 2):
            f = out / ("%s_%s_%d.md" % (sid, kind, i))
            if not f.is_file():
                print("  [%d] 这台机器上没有这份答案，先跑 %s" % (i, kind))
                continue
            t = f.read_text(encoding="utf-8")
            for n, p in enumerate(QS[sid]["points"], 1):
                if not p["pattern"]:
                    print("  [%d.%d] %s\n      没有预设片段，读原文判" % (i, n, p["text"]))
                    continue
                ls = [l.strip() for l in t.splitlines() if re.search(p["pattern"], l)]
                ls.sort(key=lambda l: -len(re.findall(p["pattern"], l)))
                print("  [%d.%d] %s\n      %s" % (i, n, p["text"], " ／ ".join(l[:110] for l in ls[:3]) or "——没有命中"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("action", choices=["smoke", "base", "with", "show"])
    ap.add_argument("rest", nargs="*")
    a = ap.parse_args()
    if not a.model.startswith("claude-"):
        ap.error("--model 要写全名，例如 claude-opus-5-6；写简称分不清是哪一代")
    rest = a.rest
    kind = a.action
    if a.action == "show":
        if not rest or rest[0] not in ("base", "with"):
            ap.error("show 后面要写 base 或 with")
        kind, rest = rest[0], rest[1:]
    bad = [s for s in rest if s not in QS]
    if bad:
        ap.error("没有这些题号：%s" % bad)
    ids = rest or list(QS)
    out = RESULTS / a.model
    if a.action == "show":
        return show(out, kind, ids)
    out.mkdir(parents=True, exist_ok=True)
    if kind == "smoke":
        jobs = [("你是一个助手。", "只回一个字：好", "smoke")]
    else:
        jobs = []
        for sid in ids:
            s = QS[sid]["system"]
            if kind == "with":
                s += "\n\n回答前可以参考下面这份资料（来自用户自己的笔记）：\n\n" + body(LIB / QS[sid]["entry"])
            jobs += [(s, QS[sid]["question"], "%s_%s_%d" % (sid, kind, i)) for i in (1, 2)]
    # 在临时的空目录里跑，不带进任何项目文件；跑完自动删，想换位置就设 TMPDIR
    with tempfile.TemporaryDirectory(prefix="aiuse-") as empty, ThreadPoolExecutor(max_workers=3) as ex:
        res = list(ex.map(lambda j: call(a.model, out, empty, *j), jobs))
    fails = [r for r in res if r[1] not in ("ok", "skip")]
    print("完成 %d，跳过 %d，失败 %d" % (sum(r[1] == "ok" for r in res), sum(r[1] == "skip" for r in res), len(fails)))
    for r in fails:
        print("  %s %s" % r)
    tot = dict.fromkeys(TOKENS, 0)
    for stem, st in res:
        if st == "ok":
            u = json.loads((out / (stem + ".json")).read_text(encoding="utf-8"))["usage"] or {}
            for k in TOKENS:
                tot[k] += u.get(k) or 0
    print("本次用量 %d token：%s" % (sum(tot.values()), tot))
    sys.exit(1 if fails else 0)


main()
