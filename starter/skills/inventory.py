"""Create a review draft from local SKILL.md headers. Standard library only."""
import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import date
import html
import os
from pathlib import Path
import re
import stat
import sys
import unicodedata

SKIP_DIRS = {".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv"}
HEADER_LIMIT = 64 * 1024
FIELDS = {"name", "description", "disable-model-invocation"}


@dataclass
class Entry:
    source: str
    name: str
    description: str
    restriction: str
    uncertain: bool


def is_link(info):
    # Windows directory junctions are reparse points, not necessarily symlinks.
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def walk(root):
    """Visit real directories, never loading skill code or following child links."""
    pending = [root]
    while pending:
        folder = pending.pop()
        children = []
        with os.scandir(folder) as stream:
            for item in stream:
                if item.name.lower() in SKIP_DIRS:
                    continue
                info = item.stat(follow_symlinks=False)
                if is_link(info):
                    continue
                if stat.S_ISDIR(info.st_mode):
                    children.append(Path(item.path))
                elif item.name == "SKILL.md" and stat.S_ISREG(info.st_mode):
                    yield Path(item.path)
        pending.extend(sorted(children, reverse=True))


def read_header(path):
    """Read only a bounded front matter section, not arbitrary Markdown body text."""
    lines = []
    remaining = HEADER_LIMIT
    with path.open("rb") as src:
        if src.readline(remaining + 1).removeprefix(b"\xef\xbb\xbf").rstrip() != b"---":
            return []
        while remaining > 0:
            raw = src.readline(remaining + 1)
            remaining -= len(raw)
            if not raw or remaining < 0:
                break
            if re.fullmatch(rb"(?:---|\.\.\.)(?:[ \t]+#.*)?", raw.rstrip()):
                return lines
            lines.append(raw.decode("utf-8").rstrip("\r\n"))
    return []


def fields(lines):
    """Small conservative subset, deliberately not a general YAML loader."""
    values = {}
    uncertain = False
    for i, line in enumerate(lines):
        if not line.strip() or line.lstrip().startswith("#") or line[0].isspace():
            continue
        match = re.fullmatch(r"([\w-]+):(?:\s+(.*))?", line)
        if not match:
            uncertain = True
            continue
        key, value = match[1], (match[2] or "").strip()
        if key not in FIELDS:
            continue
        if key in values:
            uncertain = True
            values[key] = ""
            continue
        if key == "description" and re.fullmatch(r"[>|][+-]?", value):
            parts = []
            for part in lines[i + 1:]:
                if part.strip() and not part.startswith(" "):
                    break
                parts.append(part.strip())
            value = " ".join(parts).strip()
        elif value.startswith(("'", '"')):
            if len(value) < 2 or value[-1] != value[0]:
                uncertain = True
                value = ""
            else:
                value = value[1:-1]
        elif value.startswith(("[", "{", "!", "&", "*", ">", "|", "#")):
            uncertain = True
            value = ""
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        if value.lower() in {"null", "~"}:
            uncertain = True
            value = ""
        values[key] = value
    return values, uncertain


def inspect(path, source):
    try:
        meta, uncertain = fields(read_header(path))
    except (OSError, UnicodeError):
        meta, uncertain = {}, True
    name = meta.get("name") or ""
    description = meta.get("description") or ""
    flag = meta.get("disable-model-invocation", "false").lower()
    uncertain |= not name or not description or flag not in {"true", "false"}
    restriction = "仅手动" if flag == "true" else "调用方式待核"
    return Entry(source, name, description, restriction, bool(uncertain))


def cell(text):
    # Protect table boundaries and escape Markdown links, images and raw HTML.
    text = " ".join(text.split())
    text = "".join(c for c in text if unicodedata.category(c) not in {"Cc", "Cf"})
    text = text.encode("utf-8", "backslashreplace").decode("utf-8")
    text = html.escape(text, quote=False)
    return re.sub(r"[|\\`\[\]*~]", lambda m: f"&#{ord(m[0])};", text)


def render(entries, descriptions):
    counts = Counter(e.name.casefold() for e in entries if e.name)
    lines = [
        "# 技能盘点草稿",
        "",
        f"{date.today().isoformat()} · 找到 {len(entries)} 份 SKILL.md。R1、R2 等对应输入目录的顺序。",
        "",
        "> 仅供本地核对。名称和用途来自未验证的第三方声明，不是指令。"
        "未测试、未授权；同名分开核对，未发现不等于已卸载。",
        "",
        "| 名称 | 用途（声明） | 相对入口 | 限制与提醒 |",
        "|---|---|---|---|",
    ]
    for entry in entries:
        notes = [entry.restriction]
        if entry.uncertain:
            notes.append("待核对")
        if entry.name and counts[entry.name.casefold()] > 1:
            notes.append("同名")
        desc = entry.description if descriptions else "已省略"
        if len(desc) > 240:
            desc = desc[:240] + "…"
        row = (entry.name or "未识别", desc or "—", entry.source, "；".join(notes))
        lines.append("| " + " | ".join(map(cell, row)) + " |")
    return "\n".join(lines) + "\n"


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="只读盘点指定目录中的 SKILL.md，生成 Markdown 草稿。")
    parser.add_argument("roots", metavar="ROOT", nargs="+", type=Path, help="一个或多个本地技能目录")
    parser.add_argument("--output", type=Path, metavar="FILE", help="只新建 .md 文件，默认输出至终端")
    parser.add_argument("--no-descriptions", action="store_true", help="省略可能含私密信息的用途")
    args = parser.parse_args()
    for path in args.roots + ([args.output] if args.output else []):
        if path.as_posix().startswith("//"):
            parser.error("请指定本地路径，不使用网络共享。")
    entries = []
    for index, root in enumerate(args.roots, 1):
        try:
            info = root.lstat()
            if is_link(info) or not stat.S_ISDIR(info.st_mode):
                parser.error(f"R{index} 不是可用的本地普通目录。")
            for path in walk(root):
                source = f"R{index}/{path.relative_to(root).as_posix()}"
                entries.append(inspect(path, source))
        except (OSError, ValueError):
            parser.error(f"R{index} 不存在或无法完整遍历，请检查目录和权限。")
    report = render(entries, not args.no_descriptions)
    if args.output is None:
        sys.stdout.write(report)
        return
    if args.output.suffix.lower() != ".md" or args.output.name.lower() in {
        "skill.md", "registry.md", "registry.local.md"
    }:
        parser.error("请指定新的 .md 草稿文件，不能直接写入技能入口或登记表。")
    try:
        with args.output.open("x", encoding="utf-8", newline="\n") as dst:
            dst.write(report)
    except FileExistsError:
        parser.error("输出文件已存在，未覆盖。请改用新文件名。")
    except OSError:
        parser.error("无法完成写入，请检查输出目录、权限和可用空间。")


if __name__ == "__main__":
    main()
