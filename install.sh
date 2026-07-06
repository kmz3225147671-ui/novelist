#!/usr/bin/env bash
#
# novelist 一键安装（极简默认 + 可选 extras）。
#
# 极简默认：项目/章节元数据（文件系统）+ LLM Agent 写章，单会话内存记忆，无 RAG。
# 跨会话记忆持久化 -> --extras redis；语义检索 RAG -> --extras rag；全功能 -> --all。
# 不引入 uv；创建/复用 .venv（不动现有 env/）。
#
# 用法:
#   ./install.sh                      # 极简默认
#   ./install.sh --extras redis       # 跨会话记忆持久化
#   ./install.sh --extras rag         # 语义检索 RAG
#   ./install.sh --extras redis,rag   # 两者皆要
#   ./install.sh --all                # 全功能
#   ./install.sh --frozen             # 用 requirements/min.txt 锁定版本安装（可复现，不漂移）
#   ./install.sh --frozen --all       # 用 requirements/all.txt 锁定全功能版本
#   ./install.sh --no-venv            # 不建 .venv，用当前 python
#   ./install.sh --skip-config        # 跳过 .env 引导与 doctor
#
set -euo pipefail

EXTRAS=""
ALL=0
NO_VENV=0
SKIP_CONFIG=0
FROZEN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --extras)    EXTRAS="$2"; shift 2 ;;
    --all)       ALL=1; shift ;;
    --minimal)   shift ;;              # 默认即极简，仅为语义对称
    --frozen)    FROZEN=1; shift ;;     # 用 requirements/ 锁文件安装，可复现
    --no-venv)   NO_VENV=1; shift ;;
    --skip-config) SKIP_CONFIG=1; shift ;;
    -h|--help)
      sed -n '2,18p' "$0"; exit 0 ;;
    *) echo "未知参数: $1" >&2; exit 1 ;;
  esac
done

if [[ "$ALL" -eq 1 ]]; then EXTRAS="all"; fi

# 解析 extras
IFS=',' read -ra EXTRAS_LIST <<< "$EXTRAS"
for e in "${EXTRAS_LIST[@]:-}"; do
  e="${e// /}"
  [[ -z "$e" ]] && continue
  case "$e" in
    redis|rag|all) ;;
    *) echo "未知 extras: '$e'（仅支持 redis / rag / all）" >&2; exit 1 ;;
  esac
done

if [[ ${#EXTRAS_LIST[@]} -gt 0 && -n "${EXTRAS_LIST[0]}" ]]; then
  EXTRAS_TAG="${EXTRAS_LIST[*]}"
  EXTRAS_TAG="${EXTRAS_TAG// /,}"
else
  EXTRAS_TAG="极简默认"
fi

c_cyan()  { printf '\033[36m%s\033[0m\n' "$*"; }
c_green() { printf '\033[32m%s\033[0m\n' "$*"; }
c_yel()   { printf '\033[33m%s\033[0m\n' "$*"; }
c_red()   { printf '\033[31m%s\033[0m\n' "$*" >&2; }
step() { echo; c_cyan "==> $*"; }
ok()   { echo "    [OK] $*"; }
info() { echo "    [i]  $*"; }
warn() { c_yel "    [!]  $*"; }
die()  { c_red "    [X]  $*"; exit 1; }

echo "novelist 一键安装（${EXTRAS_TAG}）"

# --- 1. 检查 Python >= 3.11 ---
step "检查 Python"
PY_BIN=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then PY_BIN="$cand"; break; fi
done
[[ -z "$PY_BIN" ]] && die "找不到 python，请先安装 Python >= 3.11"
ver="$("$PY_BIN" -c 'import sys; print(sys.version_info.major, sys.version_info.minor)' 2>/dev/null || true)"
[[ -z "$ver" ]] && die "无法探测 Python 版本"
read -r py_major py_minor <<< "$ver"
if (( py_major < 3 || (py_major == 3 && py_minor < 11) )); then
  die "Python 版本过低：${py_major}.${py_minor}，需 >= 3.11"
fi
ok "Python ${py_major}.${py_minor}"

# --- 2. venv（复用，不碰 env/）---
if [[ "$NO_VENV" -eq 1 ]]; then
  PY="$PY_BIN"; NOVEL="novel"
  warn "跳过 .venv，使用当前 python"
else
  if [[ ! -d .venv ]]; then
    step "创建 .venv"
    "$PY_BIN" -m venv .venv || die "创建 .venv 失败"
    ok ".venv 已创建"
  else
    ok ".venv 已存在，复用（未改动 env/）"
  fi
  PY=".venv/bin/python"
  NOVEL=".venv/bin/novel"
  # Windows Git Bash / MSYS 下 venv 可执行文件在 Scripts/
  [[ -x "$PY" ]] || PY=".venv/Scripts/python.exe"
  [[ -x "$NOVEL" ]] || NOVEL=".venv/Scripts/novel.exe"
fi

# --- 3. 升级 pip ---
step "升级 pip"
"$PY" -m pip install --upgrade pip --quiet || die "pip 升级失败"
ok "pip 已就绪"

# --- 4. 安装三个包（editable；extras 作用于 novelist-core）---
step "安装 novelist（${EXTRAS_TAG}）"
if [[ "$FROZEN" -eq 1 ]]; then
  # 锁文件安装：仅支持 min / all 两种 profile（可复现，不漂移）
  # min.txt = 极简；all.txt = redis+rag 全功能
  if [[ "$ALL" -eq 1 || "$EXTRAS" == "all" || "$EXTRAS" == "redis,rag" ]]; then
    LOCK="requirements/all.txt"
  elif [[ -z "$EXTRAS" ]]; then
    LOCK="requirements/min.txt"
  else
    die "--frozen 仅支持 min / all 两种 profile。要锁定 redis 或 rag 单独组合，请先生成对应锁文件（pip-compile），或去掉 --frozen 走常规解析安装。"
  fi
  [[ -f "$LOCK" ]] || die "锁文件不存在: $LOCK（先运行: pip-compile requirements/$(basename ${LOCK%.txt}).in -o $LOCK）"
  "$PY" -m pip install -r "$LOCK" \
    || die "锁文件安装失败，请查看上方 pip 输出"
  ok "已按锁文件 $LOCK 安装（可复现）"
else
  CORE_SPEC="packages/novelist-core"
  if [[ -n "$EXTRAS" ]]; then
    CORE_SPEC="packages/novelist-core[${EXTRAS}]"
  fi
  "$PY" -m pip install -e "$CORE_SPEC" -e packages/novelist-cli -e packages/novelist-skills \
    || die "安装失败，请查看上方 pip 输出"
  ok "novelist-core / novelist-cli / novelist-skills 已安装（editable）"
fi

# --- 5. .env 引导（非交互：复制 .env.example）---
if [[ "$SKIP_CONFIG" -eq 0 ]]; then
  if [[ ! -f .env ]]; then
    if [[ -f .env.example ]]; then
      step "生成 .env（复制 .env.example）"
      cp .env.example .env
      ok ".env 已生成"
      warn "请编辑 .env 填入 OPENAI_API_KEY，或运行: $NOVEL config init"
    else
      warn "未找到 .env.example，请运行: $NOVEL config init"
    fi
  else
    ok ".env 已存在"
  fi
fi

# --- 6. doctor 验证（容忍 redis/embedding 未就绪，属正常）---
if [[ "$SKIP_CONFIG" -eq 0 ]]; then
  step "运行 novel doctor"
  "$NOVEL" doctor || true
  info "redis / embedding 未就绪属正常（极简默认无需 Redis）；按需装 extras。"
fi

# --- 7. 摘要 + 增强 hint ---
echo
c_green "完成！极简默认已可开始写小说："
echo "  $NOVEL ask '帮我列一个玄幻小说大纲' --thread main"
echo
c_cyan "增强能力（按需，重跑即可）："
echo "  跨会话记忆持久化: ./install.sh --extras redis"
echo "  语义检索 RAG    : ./install.sh --extras rag"
echo "  全功能          : ./install.sh --all"
echo "  可复现锁定安装  : ./install.sh --frozen [--all]   # 用 requirements/ 锁文件"
echo "  或直接: pip install -e packages/novelist-core[all]"
echo
