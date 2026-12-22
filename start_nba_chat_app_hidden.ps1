$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $scriptDir
$shell = New-Object -ComObject WScript.Shell

$pythonCmd = $null
if (Test-Path ".venv\Scripts\python.exe") {
  $pythonCmd = (Resolve-Path ".venv\Scripts\python.exe").Path
} elseif (Test-Path "venv\Scripts\python.exe") {
  $pythonCmd = (Resolve-Path "venv\Scripts\python.exe").Path
} else {
  $python = Get-Command python.exe -ErrorAction SilentlyContinue
  if ($python) {
    $pythonCmd = $python.Source
  } else {
    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($py) {
      $pythonCmd = $py.Source
    }
  }
}

if (-not $pythonCmd) {
  $shell.Popup(
    "Could not find Python automatically. Put your virtual environment at .venv or venv in this folder, or install Python on PATH.",
    0,
    "NBA Sequential Chat",
    16
  ) | Out-Null
  exit 1
}

$targetUrl = "http://127.0.0.1:8010"
$serverOutLog = Join-Path $scriptDir "server.out.log"
$serverErrLog = Join-Path $scriptDir "server.err.log"
$chromeExe = $null
if (Test-Path "C:\Program Files\Google\Chrome\Application\chrome.exe") {
  $chromeExe = "C:\Program Files\Google\Chrome\Application\chrome.exe"
} elseif (Test-Path "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe") {
  $chromeExe = "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
}

$chromeProfileDir = Join-Path $scriptDir ".chrome-profile"
$chromeWebAppsDir = Join-Path $chromeProfileDir "Default\\Web Applications"
if (Test-Path $chromeWebAppsDir) {
  Get-ChildItem $chromeWebAppsDir -Recurse -Force -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
}
if (Test-Path $serverOutLog) {
  Remove-Item $serverOutLog -Force -ErrorAction SilentlyContinue
}
if (Test-Path $serverErrLog) {
  Remove-Item $serverErrLog -Force -ErrorAction SilentlyContinue
}
try {
  Invoke-WebRequest -Uri "$targetUrl/shutdown" -Method POST -Headers @{"X-NBA-Shutdown" = "local-launcher"} -UseBasicParsing -TimeoutSec 2 | Out-Null
} catch {
  # Nothing running, or previous instance did not respond.
}
for ($attempt = 0; $attempt -lt 10; $attempt++) {
  Start-Sleep -Milliseconds 300
  try {
    Invoke-WebRequest -Uri "$targetUrl/health" -UseBasicParsing -TimeoutSec 2 | Out-Null
  } catch {
    break
  }
}
try {
  $server = Start-Process `
    -FilePath $pythonCmd `
    -ArgumentList "-m", "uvicorn", "nba_chat_app_clean:app", "--host", "127.0.0.1", "--port", "8010" `
    -WorkingDirectory $scriptDir `
    -WindowStyle Hidden `
    -RedirectStandardOutput $serverOutLog `
    -RedirectStandardError $serverErrLog `
    -PassThru
} catch {
  $shell.Popup(
    "NBA Sequential Chat could not start." + [Environment]::NewLine + [Environment]::NewLine + $_.Exception.Message,
    0,
    "NBA Sequential Chat",
    16
  ) | Out-Null
  exit 1
}

$ready = $false
for ($attempt = 0; $attempt -lt 30; $attempt++) {
  Start-Sleep -Milliseconds 500
  if ($server.HasExited) {
    break
  }
  try {
    $response = Invoke-WebRequest -Uri "$targetUrl/health" -UseBasicParsing -TimeoutSec 2
    if ($response.StatusCode -eq 200) {
      $ready = $true
      break
    }
  } catch {
    # Keep waiting for the app to come up.
  }
}

if (-not $ready) {
  if (-not $server.HasExited) {
    Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue
  }
  $logTail = ""
  if (Test-Path $serverErrLog) {
    $logTail = (Get-Content $serverErrLog -Tail 20 -ErrorAction SilentlyContinue) -join [Environment]::NewLine
  }
  if (-not $logTail -and (Test-Path $serverOutLog)) {
    $logTail = (Get-Content $serverOutLog -Tail 20 -ErrorAction SilentlyContinue) -join [Environment]::NewLine
  }
  if (-not $logTail) {
    $logTail = "The server did not report a startup error, but it never became reachable at /health."
  }
  $shell.Popup(
    "NBA Sequential Chat could not start." + [Environment]::NewLine + [Environment]::NewLine + $logTail,
    0,
    "NBA Sequential Chat",
    16
  ) | Out-Null
  exit 1
}

if ($chromeExe) {
  Start-Process `
    -FilePath $chromeExe `
    -ArgumentList "--start-maximized", "--app=$targetUrl", "--user-data-dir=$chromeProfileDir" `
    | Out-Null
} else {
  Start-Process $targetUrl | Out-Null
}
