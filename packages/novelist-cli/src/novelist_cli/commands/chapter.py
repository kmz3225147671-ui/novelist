"""Chapter commands."""

from __future__ import annotations

import asyncio

import typer
from rich.markdown import Markdown
from rich.panel import Panel

from novelist_cli.display import console, print_chapters
from novelist_cli.streaming import stream_to_terminal
from novelist_core.runtime import direct

app = typer.Typer(help="章节命令")


@app.command("list")
def list_chapters(project_id: str) -> None:
    """列出项目章节。"""
    chapters = asyncio.run(direct.list_chapters(project_id))
    print_chapters(chapters)


@app.command("read")
def read_chapter(project_id: str, chapter_num: int) -> None:
    """读取章节正文。"""
    chapter, body = asyncio.run(direct.read_chapter(project_id, chapter_num))
    console.print(Panel(
        f"第 {chapter.chapter_num} 章：{chapter.title}\n"
        f"字数: {chapter.word_count}  POV: {chapter.pov or '-'}",
        title="章节信息",
    ))
    console.print(Markdown(body or ""))


@app.command("write")
def write_chapter(
    project_id: str,
    chapter_num: int,
    prompt: str = typer.Option(..., "--prompt", "-p", help="写作要求"),
    thread: str = typer.Option("cli-chapter", "--thread", help="Agent thread id"),
) -> None:
    """通过 Agent/chapter-writer 写章节。"""
    message = f"项目 ID 是 {project_id}。请委派 chapter-writer 写第 {chapter_num} 章。写作要求：{prompt}"
    asyncio.run(stream_to_terminal(message, thread_id=thread))


@app.command("range")
def read_range(project_id: str, start: int, end: int) -> None:
    """通过 Agent 读取章节范围摘要。"""
    message = f"项目 ID 是 {project_id}。请读取第 {start}-{end} 章并简要概括。"
    asyncio.run(stream_to_terminal(message, thread_id="cli-read-range"))
