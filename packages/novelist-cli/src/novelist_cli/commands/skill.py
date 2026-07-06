"""Skill package build command."""

from __future__ import annotations

from pathlib import Path

import typer

from novelist_cli.display import console
from novelist_skills.build import TARGETS, build_skill_zip

app = typer.Typer(help="Skills 压缩包命令")


@app.command("build")
def build(
    target: str = typer.Option("all", "--target", "-t", help=f"目标: all|{ '|'.join(TARGETS) }"),
    out: Path = typer.Option(Path("dist"), "--out", "-o", help="输出目录"),
) -> None:
    """生成 skills 导入压缩包。"""
    targets = list(TARGETS) if target == "all" else [target]
    for one in targets:
        zip_path = build_skill_zip(one, out)
        console.print(f"[green]OK {zip_path}[/]")
