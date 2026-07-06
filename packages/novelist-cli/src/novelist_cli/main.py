"""Main entry for the novel CLI."""

from __future__ import annotations

import asyncio

import typer

from novelist_cli.commands import agent, archive, chapter, config, project, skill
from novelist_cli.commands.agent_backed import check_app, outline_app, pref_app, search_app
from novelist_cli.commands.config import warn_if_unconfigured
from novelist_cli.display import console, print_doctor
from novelist_cli.streaming import stream_to_terminal
from novelist_core.runtime.lifecycle import doctor

app = typer.Typer(name="novel", help="本地小说创作 Agent CLI")
app.add_typer(project.app, name="project")
app.add_typer(chapter.app, name="chapter")
app.add_typer(archive.app, name="archive")
app.add_typer(agent.app, name="agent")
app.add_typer(config.app, name="config")
app.add_typer(outline_app, name="outline")
app.add_typer(search_app, name="search")
app.add_typer(pref_app, name="pref")
app.add_typer(check_app, name="check")
app.add_typer(skill.app, name="skill")


@app.command("doctor")
def doctor_command() -> None:
    """检查文件存储、Redis/RediSearch、embedding、LLM 配置。"""
    checks = asyncio.run(doctor())
    print_doctor(checks)
    if not all(c.ok for c in checks):
        console.print(
            "[yellow]提示：运行 `novel config init` 引导配置环境变量，"
            "或 `novel config set <KEY> <VALUE>` 修改单项。[/]"
        )
        raise typer.Exit(code=1)


@app.command("ask")
def ask(message: str, thread: str = typer.Option("main", "--thread", "-t")) -> None:
    """单轮流式询问小说 Agent。"""
    warn_if_unconfigured()
    asyncio.run(stream_to_terminal(message, thread_id=thread))


@app.command("chat")
def chat(thread: str = typer.Option("main", "--thread", "-t")) -> None:
    """进入交互式小说 Agent 对话。"""
    warn_if_unconfigured()
    console.print(f"[bold]novel chat[/] thread=[cyan]{thread}[/]，输入 /exit 退出。")
    while True:
        message = typer.prompt("你")
        if message.strip() in {"/exit", "/quit", "exit", "quit"}:
            break
        asyncio.run(stream_to_terminal(message, thread_id=thread))


if __name__ == "__main__":
    app()
