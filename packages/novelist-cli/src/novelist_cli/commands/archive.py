"""Archive commands."""

from __future__ import annotations

import asyncio
from pathlib import Path

import typer
from rich.markdown import Markdown

from novelist_cli.display import console
from novelist_core.services import storage
from novelist_core.runtime import direct

app = typer.Typer(help="档案命令")


@app.command("list")
def list_archives(project_id: str, directory: str = "") -> None:
    """列出 .novel 档案文件。"""
    root = storage.project_root(project_id)
    base = storage.safe_resolve(project_id, directory or ".")
    for path in sorted(base.rglob("*")):
        if path.is_file():
            console.print(str(path.relative_to(root)))


@app.command("read")
def read_archive(project_id: str, path: str) -> None:
    """读取档案。"""
    text, _size, truncated = asyncio.run(direct.read_archive(project_id, path))
    console.print(Markdown(text))
    if truncated:
        console.print("[yellow]⚠ 输出已截断[/]")


@app.command("write")
def write_archive(
    project_id: str,
    path: str,
    content: str = typer.Option(None, "--content", "-c", help="直接写入的内容"),
    file: Path | None = typer.Option(None, "--file", "-f", exists=True, readable=True, help="从文件读取内容"),
    mode: str = typer.Option("append", "--mode", help="append|overwrite|replace_section"),
    section_header: str | None = typer.Option(None, "--section-header", help="replace_section 的标题"),
    yes: bool = typer.Option(False, "--yes", "-y", help="跳过覆盖确认"),
) -> None:
    """写入或更新档案。"""
    if mode in {"overwrite", "replace_section"} and not yes:
        typer.confirm(f"确认以 {mode} 模式更新 {path}?", abort=True)
    if file is not None:
        data = file.read_text(encoding="utf-8")
    elif content is not None:
        data = content
    else:
        data = typer.edit("") or ""
    message = asyncio.run(direct.write_archive(project_id, path, mode, data, section_header=section_header))
    console.print(f"[green]{message}[/]")
