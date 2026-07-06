"""Project commands."""

from __future__ import annotations

import asyncio
from pathlib import Path

import typer
from rich.panel import Panel

from novelist_cli.display import console, print_projects
from novelist_core.runtime import direct

app = typer.Typer(help="项目管理命令")


@app.command("list")
def list_projects() -> None:
    """列出所有本地项目。"""
    projects = asyncio.run(direct.list_projects())
    print_projects(projects)


@app.command("create")
def create_project(
    name: str = typer.Argument(..., help="小说项目名"),
    genre: str | None = typer.Option(None, "--genre", "-g", help="类型/题材"),
    target_words: int = typer.Option(800_000, "--target", "-t", help="目标总字数"),
    chapter_target_words: int = typer.Option(4_000, "--chapter-target", "-c", help="单章目标字数"),
) -> None:
    """创建新项目。"""
    project = asyncio.run(direct.create_project(
        name=name,
        genre=genre,
        target_words=target_words,
        chapter_target_words=chapter_target_words,
    ))
    console.print(Panel(
        f"已创建项目 [bold]{project.name}[/]\n\n"
        f"ID: [cyan]{project.id}[/]\n"
        f"存储: {project.storage_path}",
        title="创建成功",
    ))


@app.command("info")
def project_info(project_id: str) -> None:
    """显示项目详情。"""
    project = asyncio.run(direct.get_project(project_id))
    console.print(Panel(
        f"书名: [bold]{project.name}[/]\n"
        f"ID: [cyan]{project.id}[/]\n"
        f"类型: {project.genre or '-'}\n"
        f"目标字数: {project.target_words}\n"
        f"单章目标: {project.chapter_target_words}\n"
        f"状态: {project.status}\n"
        f"存储: {project.storage_path}",
        title="项目详情",
    ))


@app.command("archive")
def archive_project(
    project_id: str,
    yes: bool = typer.Option(False, "--yes", "-y", help="跳过确认"),
) -> None:
    """软归档项目；不会永久删除。"""
    if not yes:
        typer.confirm("确认软归档该项目？此操作不会永久删除，可后续恢复。", abort=True)
    asyncio.run(direct.archive_project(project_id))
    console.print("[green]项目已软归档[/]")


@app.command("export")
def export_project_cmd(
    project_id: str = typer.Argument(..., help="要导出的项目 ID"),
    out: str | None = typer.Option(
        None, "--out", "-o", help="输出 zip 路径；默认 cwd/<书名>-<短ID>.zip"
    ),
) -> None:
    """导出项目为 zip 备份（章节、元数据）。检索索引为派生缓存,不打包,导入后自动重建。"""
    path = asyncio.run(
        direct.export_project(
            project_id,
            out=Path(out) if out else None,
        )
    )
    console.print(
        Panel(
            f"已导出: {path}",
            title="导出成功",
        )
    )


@app.command("import")
def import_project_cmd(
    zip_path: str = typer.Argument(..., help="要导入的 zip 文件路径"),
    new_id: bool = typer.Option(
        False, "--new-id", help="生成新项目 ID（导入为副本；解决 ID 冲突）"
    ),
) -> None:
    """从 zip 导入项目。ID 冲突默认拒绝，--new-id 导入为新副本。"""
    result = asyncio.run(direct.import_project(Path(zip_path), new_id=new_id))
    lines = [
        f"已导入: [bold]{result.project.name}[/]",
        f"ID: [cyan]{result.project.id}[/]",
    ]
    if result.new_id_assigned:
        lines.append("（已分配新 ID）")
    if result.chroma_skipped:
        lines.append("[yellow]向量库已跳过[/]")
    for w in result.warnings:
        lines.append(f"[yellow]! {w}[/]")
    console.print(Panel("\n".join(lines), title="导入成功"))
