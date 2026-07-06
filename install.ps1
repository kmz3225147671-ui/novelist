<#
.SYNOPSIS
  novelist 一键安装（极简默认 + 可选 extras）。

.DESCRIPTION
  极简默认：项目/章节元数据（文件系统）+ LLM Agent 写章，单会话内存记忆，无 RAG。
  跨会话记忆持久化 -> -Extras redis；语义检索 RAG -> -Extras rag；全功能 -> -All。
  不引入 uv；创建/复用 .venv（不动现有 env/）。

.PARAMETER Extras
  逗号分隔的 extras：redis / rag / all（如 -Extras redis,rag）。缺省为极简默认。

.PARAMETER All
  安装全部 extras（等价 -Extras all）。

.PARAMETER Minimal
  显式极简安装（即默认行为，仅用于语义对称）。

.PARAMETER NoVenv
  不创建 .venv，直接用当前 python 安装。

.PARAMETER SkipConfig
  跳过 .env 引导与 doctor 验证。

.PARAMETER Frozen
  用 requirements/ 锁文件安装（可复现，不漂移）。仅支持 min / all 两种 profile：
  单用 -Frozen 走 min.txt；-Frozen -All 走 all.txt。其余 extras 组合请去掉 -Frozen。
#>
[CmdletBinding()]
param(
  [string]$Extras = "",
  [switch]$All,
  [switch]$Minimal,
  [switch]$NoVenv,
  [switch]$SkipConfig,
  [switch]$Frozen
)

# 注意：不设 $ErrorActionPreference="Stop"。PS 5.1 会把原生命令(pip/python)写到
# stderr 的 WARNING 当作终止性错误(NativeCommandError)从而中断脚本。这里改为
# 在每条原生命令后显式检查 $LASTEXITCODE 来实现"失败即停"。
try { $PSDefaultParameterValues['*:Encoding'] = 'utf8' } catch {}
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Write-Step($m) { Write-Host ""; Write-Host "==> $m" -ForegroundColor Cyan }
function Write-Ok($m)   { Write-Host "    [OK] $m" -ForegroundColor Green }
function Write-Info($m) { Write-Host "    [i]  $m" -ForegroundColor DarkGray }
function Write-Warn($m) { Write-Host "    [!]  $m" -ForegroundColor Yellow }
function Die($m)        { Write-Host "    [X]  $m" -ForegroundColor Red; exit 1 }

# --- 解析 extras ---
if ($All) { $Extras = "all" }
$extrasList = @($Extras.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne "" })
foreach ($e in $extrasList) {
  if ($e -notin @("redis", "rag", "all")) { Die("未知 extras: '$e'（仅支持 redis / rag / all）") }
}
$extrasTag = if ($extrasList.Count -eq 0) { "极简默认" } else { ($extrasList -join ",") }
Write-Host "novelist 一键安装（$extrasTag）" -ForegroundColor White

# --- 1. 检查 Python >= 3.11 ---
Write-Step "检查 Python"
$verOut = & python -c "import sys; print(sys.version_info.major, sys.version_info.minor)" 2>$null
if ($LASTEXITCODE -ne 0) { Die("找不到 python，请先安装 Python >= 3.11（https://www.python.org/downloads/）") }
$parts = $verOut -split '\s+'
$pyMajor = [int]$parts[0]; $pyMinor = [int]$parts[1]
if ($pyMajor -lt 3 -or ($pyMajor -eq 3 -and $pyMinor -lt 11)) {
  Die("Python 版本过低：$pyMajor.$pyMinor，需 >= 3.11")
}
Write-Ok("Python $pyMajor.$pyMinor")

# --- 2. venv（复用，不碰 env/）---
if ($NoVenv) {
  $py = "python"
  $novel = "novel"
  Write-Warn("跳过 .venv，使用当前 python")
} else {
  $venvDir = ".venv"
  if (-not (Test-Path $venvDir)) {
    Write-Step "创建 .venv"
    & python -m venv $venvDir
    if ($LASTEXITCODE -ne 0) { Die("创建 .venv 失败") }
    Write-Ok(".venv 已创建")
  } else {
    Write-Ok(".venv 已存在，复用（未改动 env/）")
  }
  $py = ".venv\Scripts\python.exe"
  $novel = ".venv\Scripts\novel.exe"
}

# --- 3. 升级 pip ---
Write-Step "升级 pip"
& $py -m pip install --upgrade pip --quiet
if ($LASTEXITCODE -ne 0) { Die("pip 升级失败") }
Write-Ok("pip 已就绪")

# --- 4. 安装三个包（editable；extras 作用于 novelist-core）---
Write-Step "安装 novelist（$extrasTag）"
if ($Frozen) {
  # 锁文件安装：仅支持 min / all 两种 profile（可复现，不漂移）
  if ($All -or $Extras -eq "all" -or $Extras -eq "redis,rag") {
    $lock = "requirements/all.txt"
  } elseif ($extrasList.Count -eq 0) {
    $lock = "requirements/min.txt"
  } else {
    Die("--frozen 仅支持 min / all 两种 profile。要锁定 redis 或 rag 单独组合，请先生成对应锁文件（pip-compile），或去掉 -Frozen 走常规解析安装。")
  }
  if (-not (Test-Path $lock)) {
    $base = [System.IO.Path]::GetFileNameWithoutExtension($lock)
    Die("锁文件不存在: $lock（先运行: pip-compile requirements/$base.in -o $lock）")
  }
  & $py -m pip install -r $lock
  if ($LASTEXITCODE -ne 0) { Die("锁文件安装失败，请查看上方 pip 输出") }
  Write-Ok("已按锁文件 $lock 安装（可复现）")
} else {
  $coreSpec = "packages/novelist-core"
  if ($extrasList.Count -gt 0) {
    $coreSpec = "packages/novelist-core[" + ($extrasList -join ",") + "]"
  }
  & $py -m pip install -e $coreSpec -e packages/novelist-cli -e packages/novelist-skills
  if ($LASTEXITCODE -ne 0) { Die("安装失败，请查看上方 pip 输出") }
  Write-Ok("novelist-core / novelist-cli / novelist-skills 已安装（editable）")
}

# --- 5. .env 引导（非交互：复制 .env.example）---
$needConfig = -not $SkipConfig
if ($needConfig) {
  if (-not (Test-Path ".env")) {
    if (Test-Path ".env.example") {
      Write-Step "生成 .env（复制 .env.example）"
      Copy-Item ".env.example" ".env"
      Write-Ok(".env 已生成")
      Write-Warn("请编辑 .env 填入 OPENAI_API_KEY，或运行: $novel config init")
    } else {
      Write-Warn("未找到 .env.example，请运行: $novel config init")
    }
  } else {
    Write-Ok(".env 已存在")
  }
}

# --- 6. doctor 验证（容忍 redis/embedding 未就绪，属正常）---
if ($needConfig) {
  Write-Step "运行 novel doctor"
  & $novel doctor
  Write-Info("redis / embedding 未就绪属正常（极简默认无需 Redis）；按需装 extras。")
  # doctor 在可选检查 FAIL 时返回非零退出码（已在上表向用户展示），不视为安装失败。
  $global:LASTEXITCODE = 0
}

# --- 7. 摘要 + 增强 hint ---
Write-Host ""
Write-Host "完成！极简默认已可开始写小说：" -ForegroundColor Green
Write-Host "  $novel ask '帮我列一个玄幻小说大纲' --thread main" -ForegroundColor White
Write-Host ""
Write-Host "增强能力（按需，重跑即可）：" -ForegroundColor Cyan
Write-Host "  跨会话记忆持久化: .\install.ps1 -Extras redis"
Write-Host "  语义检索 RAG    : .\install.ps1 -Extras rag"
Write-Host "  全功能          : .\install.ps1 -All"
Write-Host "  可复现锁定安装  : .\install.ps1 -Frozen [-All]   # 用 requirements/ 锁文件"
Write-Host "  或直接: pip install -e packages/novelist-core[all]"
Write-Host ""
