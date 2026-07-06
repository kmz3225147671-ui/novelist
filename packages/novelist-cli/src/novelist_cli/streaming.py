"""Agent streaming renderer for terminal output."""

from __future__ import annotations

from rich.status import Status

from novelist_cli.display import console
from novelist_core.runtime.agent import stream_agent_events


async def stream_to_terminal(message: str, thread_id: str = "main") -> None:
    """Render one agent turn to the terminal."""
    with Status("[bold blue]Agent 思考中...[/]", console=console, spinner="dots") as status:
        async for event in stream_agent_events(message=message, thread_id=thread_id):
            etype = event.get("type")
            if etype == "token":
                status.stop()
                console.print(event.get("content", ""), end="")
            elif etype == "tool_call":
                status.stop()
                console.print(f"\n[dim]TOOL 调用: {event.get('tool')}[/]")
            elif etype == "tool_result":
                console.print(f"[dim]TOOL 完成: {event.get('tool')}[/]")
            elif etype == "agent_start":
                status.stop()
                console.print(f"\n[bold yellow]子 Agent 启动: {event.get('name')}[/]")
            elif etype == "agent_end":
                console.print(f"[dim]子 Agent 结束: {event.get('name')}[/]")
            elif etype == "error":
                status.stop()
                console.print(f"\n[red]ERROR: {event.get('message')}[/]")
            elif etype == "done":
                break
    console.print()
