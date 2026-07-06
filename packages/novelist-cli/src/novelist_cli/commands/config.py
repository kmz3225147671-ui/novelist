"""Configuration commands: guided env setup for the local CLI.

The CLI itself depends on `.env` (Redis / LLM). Project and chapter metadata live
on the filesystem under STORAGE_ROOT — no database. RAG retrieval runs on local
sqlite FTS5 + jieba (BM25), needing no service or config of its own. These
commands guide users through writing the .env file. The skills packages, by
contrast, delegate to the already-configured local `novel` CLI and carry no
configuration of their own.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import typer
from rich.table import Table

from novelist_cli.display import console, print_doctor
from novelist_core.runtime.lifecycle import doctor
from novelist_core.settings import PROJECT_ROOT, get_settings

app = typer.Typer(help="配置命令：引导生成本机 .env")

# Canonical .env layout (section -> ordered keys). Matches settings.py defaults.
CANONICAL_LAYOUT: list[tuple[str, list[str]]] = [
    ("应用", ["APP_ENV", "APP_DEBUG", "APP_PORT", "APP_CORS_ORIGINS"]),
    ("Redis（checkpointer；需 DB 0）", ["REDIS_URL"]),
    ("文件存储", ["STORAGE_ROOT"]),
    ("Agent / LLM", ["OPENAI_API_KEY", "OPENAI_BASE_URL", "AGENT_MODEL_NAME", "AGENT_MODEL_LIGHT"]),
]
ALL_CANONICAL_KEYS = [k for _, keys in CANONICAL_LAYOUT for k in keys]

# Default values mirroring novelist_core.settings.Settings defaults.
DEFAULTS: dict[str, str] = {
    "APP_ENV": "development",
    "APP_DEBUG": "true",
    "APP_PORT": "8000",
    "APP_CORS_ORIGINS": "http://localhost:3000,http://localhost:5173",
    "REDIS_URL": "redis://127.0.0.1:6379/0",
    "STORAGE_ROOT": "./storage",
    "OPENAI_API_KEY": "",
    "OPENAI_BASE_URL": "https://api.deepseek.com",
    "AGENT_MODEL_NAME": "deepseek-chat",
    "AGENT_MODEL_LIGHT": "",
}

SECRET_KEYS = {"OPENAI_API_KEY"}

# LLM provider presets -> (label, base_url, model)
PROVIDER_PRESETS: dict[str, tuple[str, str, str]] = {
    "1": ("DeepSeek", "https://api.deepseek.com", "deepseek-chat"),
    "2": ("OpenAI", "https://api.openai.com/v1", "gpt-4o-mini"),
    "3": ("OpenRouter", "https://openrouter.ai/api/v1", "deepseek/deepseek-chat"),
    "4": ("其它自定义", "", ""),
}


def _env_path() -> Path:
    return PROJECT_ROOT / ".env"


def _read_env(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines from .env, skipping comments and blanks."""
    data: dict[str, str] = {}
    if not path.exists():
        return data
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        data[key.strip()] = value.strip()
    return data


def _write_env(path: Path, values: dict[str, str]) -> None:
    """Write .env with canonical section layout, preserving unknown keys."""
    lines: list[str] = []
    for section, keys in CANONICAL_LAYOUT:
        present = [k for k in keys if k in values]
        if not present:
            continue
        lines.append(f"# ─── {section} ───")
        for k in present:
            lines.append(f"{k}={values[k]}")
        lines.append("")
    others = [k for k in values if k not in ALL_CANONICAL_KEYS]
    if others:
        lines.append("# ─── 其他 ───")
        for k in others:
            lines.append(f"{k}={values[k]}")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def _mask_secret(value: str) -> str:
    if not value:
        return "(未设置)"
    if len(value) <= 4:
        return "****"
    return "****" + value[-4:]


_URL_PW_RE = re.compile(r"(://[^:/@]+):([^@]+)@")


def _mask_url_password(value: str) -> str:
    return _URL_PW_RE.sub(r"\1:****@", value)


def _mask_value(key: str, value: str) -> str:
    if key in SECRET_KEYS:
        return _mask_secret(value)
    if key == "REDIS_URL":
        return _mask_url_password(value)
    return value


def warn_if_unconfigured() -> None:
    """Print a hint when the LLM key is missing. Non-blocking."""
    if not get_settings().OPENAI_API_KEY:
        console.print(
            "[yellow]提示: 未检测到 OPENAI_API_KEY。"
            "运行 `novel config init` 引导配置环境变量。[/]"
        )


@app.command("init")
def init() -> None:
    """交互式生成本机 .env（LLM / Redis 等；元数据走文件系统,无数据库。RAG 走本地 BM25,零配置）。"""
    env_path = _env_path()
    existing = _read_env(env_path)
    if existing:
        console.print(f"[dim]检测到已有 {env_path}，将以现有值为默认，未涉及的键保留。[/]")

    # --- LLM provider preset ---
    console.print("[bold]选择 LLM 服务商:[/]")
    for idx, (name, base, model) in PROVIDER_PRESETS.items():
        extra = f"  (base={base}, model={model})" if base else ""
        console.print(f"  {idx}. {name}{extra}")
    choice = typer.prompt("输入序号", default="1")
    preset = PROVIDER_PRESETS.get(choice, PROVIDER_PRESETS["1"])
    base_default = existing.get("OPENAI_BASE_URL") or preset[1] or DEFAULTS["OPENAI_BASE_URL"]
    model_default = existing.get("AGENT_MODEL_NAME") or preset[2] or DEFAULTS["AGENT_MODEL_NAME"]

    # --- OPENAI_API_KEY (secret, hidden, enter keeps existing) ---
    key_existing = existing.get("OPENAI_API_KEY", "")
    console.print(
        f"OPENAI_API_KEY  当前: {_mask_secret(key_existing) if key_existing else '(未设置)'}"
    )
    raw_key = typer.prompt("  输入新值（回车保留）", hide_input=True, default="", show_default=False)
    api_key = raw_key.strip() if raw_key.strip() else key_existing

    # --- Remaining fields (enter keeps default) ---
    def field(key: str, label: str, override_default: str | None = None) -> str:
        default = override_default if override_default is not None else existing.get(key, DEFAULTS[key])
        return typer.prompt(label, default=default)

    openai_base = field("OPENAI_BASE_URL", "OPENAI_BASE_URL", base_default)
    agent_model = field("AGENT_MODEL_NAME", "AGENT_MODEL_NAME", model_default)
    light_model = field("AGENT_MODEL_LIGHT", "AGENT_MODEL_LIGHT（轻量模型,留空回退主模型）")
    redis = field("REDIS_URL", "REDIS_URL")
    storage = field("STORAGE_ROOT", "STORAGE_ROOT")

    values = dict(existing)
    values.update({
        "OPENAI_API_KEY": api_key,
        "OPENAI_BASE_URL": openai_base,
        "AGENT_MODEL_NAME": agent_model,
        "AGENT_MODEL_LIGHT": light_model,
        "REDIS_URL": redis,
        "STORAGE_ROOT": storage,
    })
    # Fill canonical APP_* defaults so the generated file is complete.
    for k, v in DEFAULTS.items():
        values.setdefault(k, v)

    _write_env(env_path, values)
    get_settings.cache_clear()
    console.print(f"[green]已写入 {env_path}[/]")
    console.print("[dim]OPENAI_API_KEY 已隐藏保存，不会回显。[/]")

    if typer.confirm("运行 `novel doctor` 验证?", default=True):
        checks = asyncio.run(doctor())
        print_doctor(checks)


@app.command("show")
def show() -> None:
    """打印当前生效配置（密钥掩码）。"""
    s = get_settings()
    table = Table(title="novel config (当前生效)")
    table.add_column("键", style="cyan")
    table.add_column("值")
    rows = [
        ("APP_ENV", s.APP_ENV),
        ("APP_DEBUG", str(s.APP_DEBUG)),
        ("APP_PORT", str(s.APP_PORT)),
        ("APP_CORS_ORIGINS", s.APP_CORS_ORIGINS),
        ("REDIS_URL", _mask_url_password(s.REDIS_URL)),
        ("STORAGE_ROOT", s.STORAGE_ROOT),
        ("OPENAI_API_KEY", _mask_secret(s.OPENAI_API_KEY)),
        ("OPENAI_BASE_URL", s.OPENAI_BASE_URL),
        ("AGENT_MODEL_NAME", s.AGENT_MODEL_NAME),
        ("AGENT_MODEL_LIGHT", s.AGENT_MODEL_LIGHT or "(空 → 回退 AGENT_MODEL_NAME)"),
    ]
    for k, v in rows:
        table.add_row(k, v)
    console.print(table)


@app.command("get")
def get(key: str) -> None:
    """读取单个配置项（密钥掩码）。"""
    s = get_settings()
    if not hasattr(s, key):
        console.print(f"[red]未知配置项: {key}[/]")
        raise typer.Exit(code=1)
    console.print(_mask_value(key, str(getattr(s, key))))


@app.command("set")
def set_cmd(key: str, value: str) -> None:
    """设置单个配置项到 .env（密钥不会回显）。"""
    env_path = _env_path()
    values = _read_env(env_path)
    values[key] = value
    _write_env(env_path, values)
    get_settings.cache_clear()
    display = _mask_value(key, value)
    console.print(f"[green]已设置 {key} = {display}[/]")
