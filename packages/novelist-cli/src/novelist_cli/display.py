"""Rich display helpers for the novel CLI."""

from __future__ import annotations

import sys

from rich.console import Console
from rich.table import Table

# 中文 Windows 默认控制台代码页是 GBK(cp936), rich 的 legacy Windows 渲染器
# 遇到工具输出 / LLM 回复里的非 GBK 字符(如 emoji 📭🔎、生僻字)会
# UnicodeEncodeError 崩溃。把 stdout/stderr 重配为 UTF-8(errors="replace"),
# 现代 Windows Terminal / VS Code 终端即可正确渲染, 旧 cmd.exe 也不崩(降级显示)。
for _stream in (sys.stdout, sys.stderr):
    try:
        if getattr(_stream, "encoding", "").lower() != "utf-8":
            _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001 —— 重配失败不阻塞启动
        pass

# legacy_windows=False: 走 ANSI 转义(UTF-8 流)而非 Win32 控制台 API, 避免 GBK 编码路径。
console = Console(emoji=False, legacy_windows=False)


def print_projects(projects) -> None:
    table = Table(title="本地小说项目")
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("书名", style="magenta")
    table.add_column("类型", style="green")
    table.add_column("目标字数", justify="right")
    table.add_column("单章目标", justify="right")
    table.add_column("状态")
    for project in projects:
        table.add_row(
            project.id,
            project.name,
            project.genre or "-",
            str(project.target_words),
            str(project.chapter_target_words),
            project.status,
        )
    console.print(table)


def print_chapters(chapters) -> None:
    table = Table(title="章节")
    table.add_column("章号", justify="right")
    table.add_column("标题")
    table.add_column("字数", justify="right")
    table.add_column("POV")
    table.add_column("文件")
    for ch in chapters:
        table.add_row(str(ch.chapter_num), ch.title, str(ch.word_count), ch.pov or "-", ch.file_path or "-")
    console.print(table)


def print_doctor(checks) -> None:
    table = Table(title="novelist doctor")
    table.add_column("检查项")
    table.add_column("状态")
    table.add_column("说明")
    table.add_column("详情")
    for check in checks:
        table.add_row(
            check.name,
            "[green]OK[/]" if check.ok else "[red]FAIL[/]",
            check.message,
            check.detail or "",
        )
    console.print(table)
