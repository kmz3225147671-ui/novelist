"""Agent commands."""

from __future__ import annotations

import asyncio

import typer

from novelist_cli.display import console
from novelist_cli.streaming import stream_to_terminal
from novelist_core.runtime.agent import delete_thread, list_threads

app = typer.Typer(help="Agent 对话与会话命令")
thread_app = typer.Typer(help="会话管理")
app.add_typer(thread_app, name="thread")


@app.command("ask")
def ask(message: str, thread: str = typer.Option("main", "--thread", "-t")) -> None:
    """单轮流式询问小说 Agent。"""
    asyncio.run(stream_to_terminal(message, thread_id=thread))


@app.command("chat")
def chat(thread: str = typer.Option("main", "--thread", "-t")) -> None:
    """进入交互式小说 Agent 对话。"""
    console.print(f"[bold]novel chat[/] thread=[cyan]{thread}[/]，输入 /exit 退出。")
    while True:
        message = typer.prompt("你")
        if message.strip() in {"/exit", "/quit", "exit", "quit"}:
            break
        asyncio.run(stream_to_terminal(message, thread_id=thread))


@thread_app.command("list")
def thread_list() -> None:
    """列出本地 Agent 会话。"""
    data = asyncio.run(list_threads())
    for item in data.threads:
        console.print(item.thread_id)
    console.print(f"total={data.total}")


@thread_app.command("delete")
def thread_delete(thread_id: str, yes: bool = typer.Option(False, "--yes", "-y")) -> None:
    """删除一个 Agent 会话 checkpoint。"""
    if not yes:
        typer.confirm(f"确认删除会话 {thread_id}?", abort=True)
    data = asyncio.run(delete_thread(thread_id))
    console.print(f"[green]deleted_keys={data.deleted_keys}[/]")
