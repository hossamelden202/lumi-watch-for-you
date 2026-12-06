# Lumi launcher for Windows: asks how Lumi should think, remembers your answer, and starts Docker.
#   start.bat                 ask me
#   start.bat remote [link]   remote GPU (Kaggle / Colab / cloud)   <- default
#   start.bat 3b              Ollama + qwen2.5:3b on this computer
#   start.bat 1b              Ollama + gemma3:1b on this computer
param([string]$Choice = "", [string]$Link = "")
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

if (-not $Choice) {
  $last = Get-Val "LUMI_CHOICE"; if (-not $last) { $last = "1" }
  Write-Host ""
  Write-Host "  Lumi - how should I think this time?"
  Write-Host ""
  Write-Host "   1) Remote GPU         Kaggle / Colab / cloud link. Nothing heavy downloaded here."
  Write-Host "   2) Ollama qwen2.5:3b   runs on this computer (about 3 GB the first time)"
  Write-Host "   3) Ollama gemma3:1b    smallest and lightest (about 2 GB the first time)"
  Write-Host ""
  $pick = Read-Host "  Press 1, 2 or 3 and Enter [$last]"
  if (-not $pick) { $pick = $last }
  switch ($pick) { "1" { $Choice = "remote" } "2" { $Choice = "3b" } "3" { $Choice = "1b" } default { Write-Host "  I didn't understand '$pick'."; exit 1 } }
}

$model = "qwen2.5:3b"; $num = "2"
switch -Regex ($Choice) {
  "^(remote|1)$" { $mode = "remote"; $num = "1"; $m = Get-Val "LUMI_MODEL"; if ($m) { $model = $m } }
  "^(3b|2)$"     { $mode = "local"; $model = "qwen2.5:3b"; $num = "2" }
  "^(1b|3)$"     { $mode = "local"; $model = "gemma3:1b"; $num = "3" }
  "^ollama:"     { $mode = "local"; $model = $Choice.Substring(7); $num = "2" }
  default        { Write-Host "Unknown option '$Choice'. Use: remote | 3b | 1b | ollama:NAME"; exit 1 }
}
# note: for "remote" the pattern ^(remote|1)$ matches before the others, so a literal "1" means remote when passed as an argument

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
Put-Val "LUMI_CHOICE" $num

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
