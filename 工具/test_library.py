"""只在临时库内验证检查范围和 Codex 入口，不访问真实用户设置。"""
import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_library as library
import sync_index as sync


class LibraryTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.home = self.root / ".codex"
        self.home.mkdir()
        self.index = self.root / "INDEX.md"
        self.index.touch()
        (self.root / "README.md").write_text(
            "## 依据类型词表\n| 类型 | 说明 |\n|---|---|\n| 实测 | 测试 |\n", encoding="utf-8")
        for name in sync.SUB_INDEX:
            (self.root / name).mkdir()
            (self.root / name / "_索引.md").touch()

    def check(self):
        log = io.StringIO()
        with patch.object(sys, "argv", ["check", "--root", str(self.root)]), \
                patch.object(sync, "RULES_FILE", self.root / ".absent"), contextlib.redirect_stdout(log):
            try:
                library.main()
            except SystemExit as exc:
                self.assertEqual(exc.code, 1)
        return log.getvalue()

    def test_codex(self):
        self.assertTrue(sync.codex_problems(self.root, self.home))
        (self.home / "AGENTS.md").write_text(f"按需查 {self.index} 及分类索引。", encoding="utf-8")
        self.assertFalse(sync.codex_problems(self.root, self.home))
        override = self.home / "AGENTS.override.md"
        override.write_text(str(self.index) + ".bak", encoding="utf-8")
        self.assertTrue(sync.codex_problems(self.root, self.home))
        override.write_text("  ", encoding="utf-8")
        self.assertFalse(sync.codex_problems(self.root, self.home))

    def test_ignored_and_tracked(self):
        def git(*args):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

        git("init", "-q")
        ignore = Path(__file__).resolve().parents[1] / ".gitignore"
        (self.root / ".gitignore").write_bytes(ignore.read_bytes())
        snap = self.root / "图示/.archify-delivery-test/specification.snapshot.json"
        snap.parent.mkdir(parents=True)
        for path in (snap, self.root / "AGENTS.md", self.root / "CLAUDE.md"):
            path.write_text("test.md", encoding="utf-8")
        self.assertIn("结果：全部通过", self.check())
        git("add", "-f", "--", str(snap), "AGENTS.md")
        self.assertIn("本机引用（路径、带扩展名的文件名、项目名等；库内链接不算）：2 处", self.check())
        (snap.parent / "新增.md").write_text("other.py", encoding="utf-8")
        self.assertIn("other.py", self.check())

    def test_new_document(self):
        (self.root / "新文档.md").write_text("private.py\n[链接](missing.md)", encoding="utf-8")
        output = self.check()
        self.assertIn("private.py", output)
        self.assertIn("链接指向不存在", output)

    def test_names(self):
        for name, data in zip(library.LOCAL_NAMES_FILES, ["甲\n乙", "# 备注\n乙\n丙"]):
            file = self.root / name
            file.parent.mkdir(exist_ok=True)
            file.write_text(data, encoding="utf-8-sig")
        self.assertEqual(set(library.load_local_names(self.root)), set("甲乙丙"))


if __name__ == "__main__":
    unittest.main()
