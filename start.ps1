# Lumi launcher for Windows: asks how Lumi should think, remembers your answer, and starts Docker.
#   start.bat                 ask me (menu)
#   start.bat remote [link]   remote GPU (Kaggle / Colab / cloud)   <- default
#   start.bat 3b              a local model from the list below
#   start.bat ollama:NAME     any Ollama model, e.g. ollama:llama3.2:3b
param([string]$Choice = "", [string]$Link = "")

# ===== ADD YOUR OWN MODELS HERE =====================================================
# One line per model:  "key|ollama-model-name|label|note|download size"
# (keep this list the same as in start.sh)
$Models = @(
  "3b|qwen2.5:3b|Qwen 2.5 3B|balanced default, decent Arabic|~1.9 GB",
  "1b|gemma3:1b|Gemma 3 1B|smallest and fastest, weaker (esp. Arabic)|~0.8 GB",
  "4b|gemma3:4b|Gemma 3 4B|better Arabic, still light|~3.3 GB",
  "7b|qwen2.5:7b|Qwen 2.5 7B|smartest here, wants 8 GB+ RAM|~4.7 GB"
)
# =====================================================================================

$ErrorActionPreference = "Continue"
Set-Location -Path $PSScriptRoot
$EnvFile = Join-Path $PSScriptRoot ".env"

function Get-Val($key) {
  if (Test-Path $EnvFile) {
    $line = Get-Content $EnvFile | Where-Object { $_ -match "^$key=" } | Select-Object -Last 1
    if ($line) { return $line.Substring($key.Length + 1) }
  }
  return ""
}
function Put-Val($key, $val) {
  $lines = @()
  if (Test-Path $EnvFile) { $lines = @(Get-Content $EnvFile | Where-Object { $_ -notmatch "^$key=" }) }
  $lines += "$key=$val"
  [System.IO.File]::WriteAllLines($EnvFile, $lines, (New-Object System.Text.UTF8Encoding($false)))
}

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
  Write-Host "Docker isn't installed. Install Docker Desktop first: https://docs.docker.com/get-docker/"; exit 1
}
docker info *> $null
if ($LASTEXITCODE -ne 0) { Write-Host "Docker is installed but not running. Start Docker Desktop and run this again."; exit 1 }
New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot "data\library"), (Join-Path $PSScriptRoot "data\tmp") | Out-Null

if (-not $Choice) {
  $last = Get-Val "LUMI_CHOICE"; if (-not $last) { $last = "remote" }
  Write-Host ""
  Write-Host "  Lumi - how should I think this time?"
  Write-Host ""
  Write-Host "   1) Remote GPU            Kaggle / Colab / cloud link. Nothing heavy downloaded here."
  $n = 2; $def = 1
  foreach ($m in $Models) {
    $f = $m.Split("|")
    Write-Host ("   {0}) Ollama {1,-14} {2}  ({3})" -f $n, $f[1], $f[3], $f[4])
    if ($f[0] -eq $last) { $def = $n }
    $n++
  }
  Write-Host ""
  $pick = Read-Host "  Type a number and press Enter [$def]"
  if (-not $pick) { $pick = "$def" }
  if ($pick -eq "1") { $Choice = "remote" }
  elseif ($pick -match "^\d+$" -and [int]$pick -ge 2 -and [int]$pick -le ($Models.Count + 1)) { $Choice = $Models[[int]$pick - 2].Split("|")[0] }
  else { Write-Host "  I didn't understand '$pick'."; exit 1 }
}

$mode = ""; $model = ""; $key = ""
if ($Choice -eq "remote") {
  $mode = "remote"; $key = "remote"; $model = Get-Val "LUMI_MODEL"; if (-not $model) { $model = "qwen2.5:3b" }
} elseif ($Choice.StartsWith("ollama:")) {
  $mode = "local"; $model = $Choice.Substring(7); $key = "custom"
} else {
  foreach ($m in $Models) { $f = $m.Split("|"); if ($f[0] -eq $Choice) { $mode = "local"; $model = $f[1]; $key = $Choice } }
}
if (-not $mode) { Write-Host "Unknown option '$Choice'. Use: remote | ollama:NAME | a key from the Models list in start.ps1"; exit 1 }

if ($mode -eq "remote") {
  $saved = Get-Val "LUMI_REMOTE_URL"
  if (-not $Link) {
    Write-Host ""
    Write-Host "  Paste the link your notebook printed (like https://something.trycloudflare.com)."
    if ($saved) { Write-Host "  Press Enter to keep: $saved" } else { Write-Host "  Or press Enter to add it later inside the app (it will show you how)." }
    $Link = Read-Host "  Link"
  }
  if (-not $Link) { $Link = $saved }
  Put-Val "LUMI_REMOTE_URL" $Link
  Put-Val "COMPOSE_PROFILES" ""
} else {
  Put-Val "COMPOSE_PROFILES" "ollama"
}
Put-Val "LUMI_MODE" $mode
Put-Val "LUMI_MODEL" $model
Put-Val "LUMI_CHOICE" $key

Write-Host ""
if ($mode -eq "remote") {
  docker compose --profile ollama stop ollama *> $null
  Write-Host "  Starting Lumi with a remote GPU..."
} else {
  Write-Host "  Starting Lumi with Ollama ($model). The first run downloads the model; the app shows progress."
}
docker compose up -d --build
if ($LASTEXITCODE -ne 0) { Write-Host ""; Write-Host "  Docker couldn't start Lumi. Run 'docker compose logs' to see why."; exit 1 }

$port = Get-Val "LUMI_PORT"; if (-not $port) { $port = "8080" }
Write-Host ""
Write-Host "  Lumi is up:  http://localhost:$port"
if ($mode -eq "remote" -and -not $Link) { Write-Host "  (A panel will open in the app and show the 4 steps to get a free GPU.)" }
Write-Host "  Logs: docker compose logs -f lumi      Stop: docker compose --profile ollama down"
