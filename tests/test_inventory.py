"""Exercise the public CLI with disposable, fictional skills only."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


TESTS = Path(__file__).resolve().parent
SCRIPT = TESTS.parent / "starter" / "skills" / "inventory.py"


def skill(folder, name, description, extra=""):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n{extra}---\n"
        "正文不应进入盘点表\n",
        encoding="utf-8",
    )


class InventoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=TESTS)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "示例目录"
        self.root.mkdir()

    def invoke(self, *args, success=True):
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPT), *map(str, args)],
            cwd=self.base,
            capture_output=True,
            encoding="utf-8",
            timeout=15,
        )
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Traceback", result.stderr)
        return result.stdout

    def test_preview_reads_only_declared_fields_and_writes_nothing(self):
        skill(self.root, "page-helper", "排版示例", "note: 不收录的备注\n")
        folder = self.root / "nested" / "other-name"
        skill(folder, "chart-helper", "检查图例", "disable-model-invocation: true\n")
        (folder / "run.py").write_text(
            "from pathlib import Path\nPath(__file__).with_name('ran').touch()\n",
            encoding="utf-8",
        )
        before = {p: p.read_bytes() for p in self.base.rglob("*") if p.is_file()}
        draft = self.invoke(self.root)
        for item in ("page-helper", "排版示例", "chart-helper", "检查图例", "仅手动"):
            self.assertIn(item, draft)
        self.assertIn("nested/other-name", draft.replace("\\", "/"))
        for item in (self.base.name, "正文不应进入盘点表", "不收录的备注"):
            self.assertNotIn(item, draft)
        after = {p: p.read_bytes() for p in self.base.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_duplicate_names_remain_distinct_across_roots(self):
        other = self.base / "another"
        skill(self.root / "one", "review", "检查图例")
        skill(other / "two", "review", "检查标题")
        draft = self.invoke(self.root, other)
        self.assertIn("同名", draft)
        for label, text in (("R1", "检查图例"), ("R2", "检查标题")):
            self.assertTrue(any(label in line and "review" in line and text in line
                                for line in draft.splitlines()), draft)

    def test_incomplete_metadata_does_not_hide_valid_skills(self):
        (self.root / "SKILL.md").write_text(
            "---\nname: missing-description\n---\n不能拿正文补描述\n", encoding="utf-8"
        )
        skill(self.root / "valid", "outline", "提取提纲")
        draft = self.invoke(self.root)
        self.assertIn("待核对", draft)
        self.assertNotIn("不能拿正文补描述", draft)
        self.assertIn("提取提纲", draft)

    def test_multiline_and_untrusted_metadata(self):
        skill(self.root / "my_name", "sheet-tools", ">-\n  表格 | 汇总\n  <b>示例</b>", "note: 非公开备注\n")
        draft = self.invoke(self.root)
        self.assertIn("表格", draft)
        self.assertIn("汇总", draft)
        self.assertNotIn("<b>", draft)
        self.assertNotIn("非公开备注", draft)
        row = next(line for line in draft.splitlines() if "sheet-tools" in line)
        self.assertEqual(row.count("|"), 5)
        self.assertNotIn("汇总", self.invoke(self.root, "--no-descriptions"))

    def test_yaml_end_marker_stops_before_body(self):
        (self.root / "SKILL.md").write_text(
            "---\nname: brief\n... # end\ndescription: body-only\n---\n", encoding="utf-8"
        )
        draft = self.invoke(self.root)
        self.assertNotIn("body-only", draft)
        self.assertIn("待核对", draft)

    def test_unclosed_header_and_invalid_encoding(self):
        (self.root / "SKILL.md").write_bytes(b"---\nname: example\ndescription: not-for-output\n")
        nested = self.root / "nested"
        nested.mkdir()
        (nested / "SKILL.md").write_bytes(b"---\nname: \xff\ndescription: invalid\n---\n")
        report = self.invoke(self.root)
        self.assertNotIn("not-for-output", report)
        self.assertEqual(report.count("待核对"), 2)

    def test_cannot_use_an_entry_or_register_as_the_draft(self):
        for name in ("SKILL.md", "registry.md", "registry.local.md", "not-markdown.txt"):
            with self.subTest(name=name):
                path = self.base / name
                self.invoke(self.root, "--output", path, success=False)
                self.assertFalse(path.exists())

    def test_ignored_directories(self):
        skill(self.root / ".git", "ignore-git", "不应展示")
        skill(self.root / "lib" / "node_modules", "ignore-deps", "不应展示")
        self.assertNotIn("不应展示", self.invoke(self.root))

    def test_links_do_not_expand_scope(self):
        outside = self.base / "outside"
        skill(outside, "outside-skill", "范围之外")
        try:
            (self.root / "linked").symlink_to(outside, target_is_directory=True)
            (self.root / "SKILL.md").symlink_to(outside / "SKILL.md")
        except (OSError, NotImplementedError):
            self.skipTest("Symbolic links are not available on this system")
        self.assertNotIn("范围之外", self.invoke(self.root))

    def test_output_is_utf8_and_never_overwrites(self):
        skill(self.root, "summary", "示例摘要")
        target = self.base / "草稿.md"
        self.invoke(self.root, "--output", target)
        self.assertIn("示例摘要", target.read_text(encoding="utf-8"))
        target.write_text("已人工确认", encoding="utf-8")
        self.invoke(self.root, "--output", target, success=False)
        self.assertEqual(target.read_text(encoding="utf-8"), "已人工确认")

    def test_empty_directory_is_different_from_an_invalid_root(self):
        self.assertIn("0", self.invoke(self.root))
        self.invoke(self.base / "missing", success=False)
        self.invoke(success=False)


if __name__ == "__main__":
    unittest.main()
