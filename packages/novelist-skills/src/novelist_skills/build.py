"""Build importable skills zip packages for mainstream agent tools."""

from __future__ import annotations

import argparse
import json
import shutil
import zipfile
from pathlib import Path

from novelist_core.runtime.toolspec import command_specs, openai_tool_specs, skills_manifest

TARGETS = ("claudecode", "codex", "openclaw", "trae", "generic")

TARGET_NAMES = {
    "claudecode": "Claude Code",
    "codex": "Codex",
    "openclaw": "OpenClaw",
    "trae": "Trae",
    "generic": "Generic Agent",
}


def _root_for(target: str, out_dir: Path) -> Path:
    return out_dir / f"novelist-skill-{target}"


def _write_common_files(root: Path, target: str) -> None:
    (root / "prompts").mkdir(parents=True, exist_ok=True)
    (root / "tools").mkdir(parents=True, exist_ok=True)
    (root / "scripts").mkdir(parents=True, exist_ok=True)

    manifest = skills_manifest(target)
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (root / "tools" / "openai-tools.json").write_text(json.dumps(openai_tool_specs(), ensure_ascii=False, indent=2), encoding="utf-8")
    (root / "tools" / "commands.json").write_text(json.dumps(command_specs(), ensure_ascii=False, indent=2), encoding="utf-8")

    readme = f"""# Novelist Skill for {TARGET_NAMES[target]}

这是 novelist 本地小说创作引擎的 skills 导入包。

## 无需配置

本技能包**本身不需要任何配置**——它不携带 API key、不读取自己的配置文件，全部能力通过调用本机已安装的 `novel` CLI 获得。所有 LLM / embedding / Redis 配置都在本机的 `.env` 中，由 `novel` CLI 读取。

首次使用时，请在本机配置一次环境（之后所有技能包共享这份配置）：

```bash
novel config init     # 交互式生成本机 .env（LLM API、embedding、Redis）
novel doctor          # 验证配置
```

## 前置条件

- 已安装 Python 环境和 `novel` CLI。
- 本机 `.env` 已通过 `novel config init` 配置：Redis 8+/RediSearch DB0、OpenAI 兼容 embedding 端点、OpenAI-compatible LLM。

## 安全约束

- 不要永久删除项目；项目移除只能使用 `novel project archive <project_id>`。
- 覆盖档案、删除偏好、归档项目、改写章节前必须确认用户意图。
- 不要绕过 `storage/projects/<project_id>/.novel` 安全路径直接写文件。
- 不要重新引入登录、注册、Authorization、owner_id、quota/rate-limit。

## 常用命令

```bash
novel doctor
novel project list
novel project create "书名" --genre 科幻 --target 120000 --chapter-target 3000
novel ask "帮我看看当前有哪些项目" --thread main
novel chapter write <project_id> 1 --prompt "按大纲写第一章，3000字"
novel check consistency <project_id> --scope all
```
"""
    (root / "README.md").write_text(readme, encoding="utf-8")

    skill_md = f"""# Novelist Local Core Skill ({TARGET_NAMES[target]})

你可以通过本地 `novel` CLI 调用长篇小说创作能力。

## 无需配置

本技能包不含任何 API key 或配置，全部委托本机 `novel` CLI。配置只在本机做一次：`novel config init`。技能包导入后无需再填任何密钥。

## 能力

- 项目管理：列出、创建、查看、软归档项目。
- 小说写作：通过 Agent 委派 `chapter-writer` 写章。
- 资料维护：读写人物卡、设定、总结、档案。
- 大纲：生成/读取 `outlines/main.yaml`。
- RAG：搜索章节和档案。
- 一致性审查：委派 `consistency-checker` 输出只读审查报告。

## 必须遵守

1. 永远不要调用或发明 `delete_project`。
2. 删除项目需求一律转成软归档：`novel project archive <project_id>`。
3. 覆盖写、归档、删除偏好等操作前先向用户确认。
4. 写章节优先使用：`novel chapter write <project_id> <chapter_num> --prompt "..."`。
5. 若环境失败，先运行 `novel doctor` 并报告失败项；首次配置用 `novel config init`。

## 推荐调用入口

- 单轮自然语言：`novel ask "用户需求" --thread <thread>`
- 交互会话：`novel chat --thread <thread>`
- 机器可读工具：查看 `tools/openai-tools.json` 和 `tools/commands.json`。
"""
    (root / "SKILL.md").write_text(skill_md, encoding="utf-8")

    (root / "prompts" / "write-chapter.md").write_text(
        "请根据项目 ID、章节号、字数目标、风格锁、大纲和前情，调用 `novel chapter write` 委派 chapter-writer 写章。\n",
        encoding="utf-8",
    )
    (root / "prompts" / "consistency-check.md").write_text(
        "请调用 `novel check consistency <project_id> --scope all` 委派 consistency-checker 做只读一致性审查。\n",
        encoding="utf-8",
    )

    script = """from __future__ import annotations

import subprocess
import sys


def main() -> int:
    if len(sys.argv) == 1:
        cmd = ["novel", "doctor"]
    else:
        cmd = ["novel", *sys.argv[1:]]
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
"""
    (root / "scripts" / "novelist_skill.py").write_text(script, encoding="utf-8")
    (root / "scripts" / "doctor.py").write_text("from novelist_skill import main\nraise SystemExit(main())\n", encoding="utf-8")


def _write_target_files(root: Path, target: str) -> None:
    target_text = {
        "claudecode": "Claude Code: 将本目录作为 skill 导入或复制到 Claude skills 目录；优先阅读 SKILL.md。",
        "codex": "Codex: 将 SKILL.md 作为 instructions，tools/openai-tools.json 作为函数工具参考。",
        "openclaw": "OpenClaw: 使用 manifest.json 与 tools/openai-tools.json 注册本地脚本工具。",
        "trae": "Trae: 将 SKILL.md/README.md 作为技能说明，scripts/novelist_skill.py 作为本地执行入口。",
        "generic": "Generic Agent: 适用于任何支持说明文件 + 本地脚本调用的 Agent 工具。",
    }[target]
    (root / "instructions.md").write_text(
        f"# {TARGET_NAMES[target]} Import Notes\n\n"
        f"{target_text}\n\n"
        "## 无需配置\n\n"
        "本技能包不含任何 API key 或配置，全部委托本机 `novel` CLI。"
        "首次使用在本机运行一次 `novel config init` 配置 `.env`，再 `novel doctor` 验证即可。\n",
        encoding="utf-8",
    )


def _zip_dir(src: Path, zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in src.rglob("*"):
            if path.is_file():
                zf.write(path, path.relative_to(src.parent))


def build_skill_zip(target: str, out_dir: Path | str = "dist") -> Path:
    """Build one skill zip package and return its path."""
    if target not in TARGETS:
        raise ValueError(f"Unsupported target {target!r}; expected one of {TARGETS}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    root = _root_for(target, out)
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    _write_common_files(root, target)
    _write_target_files(root, target)
    zip_path = out / f"novelist-skill-{target}.zip"
    if zip_path.exists():
        zip_path.unlink()
    _zip_dir(root, zip_path)
    return zip_path


def build_all(out_dir: Path | str = "dist") -> list[Path]:
    return [build_skill_zip(target, out_dir) for target in TARGETS]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build novelist skill zip packages")
    parser.add_argument("--target", default="all", choices=("all", *TARGETS))
    parser.add_argument("--out", default="dist")
    args = parser.parse_args(argv)
    paths = build_all(args.out) if args.target == "all" else [build_skill_zip(args.target, args.out)]
    for path in paths:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
