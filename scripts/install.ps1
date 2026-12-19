# One-line Windows installer for Chrome AI Patcher
# Usage: irm https://raw.githubusercontent.com/dasmanka/chrome-ai-patcher/main/scripts/install.ps1 | iex
$ErrorActionPreference = "Stop"

$Repo = "dasmanka/chrome-ai-patcher"
$InstallDir = Join-Path $env:LOCALAPPDATA "Programs\ChromeAIPatcher"
$ExePath = Join-Path $InstallDir "ChromeAIPatcher.exe"

Write-Host "Installing Chrome AI Patcher..." -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null

$ReleaseUrl = "https://github.com/$Repo/releases/latest/download/ChromeAIPatcher-Windows.exe"
try {
    Write-Host "Downloading latest standalone app..." -ForegroundColor Gray
    Invoke-WebRequest -Uri $ReleaseUrl -OutFile $ExePath -UseBasicParsing
} catch {
    Write-Host "Standalone release binary not found yet; installing via uv..." -ForegroundColor Yellow
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        irm https://astral.sh/uv/install.ps1 | iex
        $env:PATH = "$env:USERPROFILE\.local\bin;$env:PATH"
    }
    uv tool install --force "git+https://github.com/$Repo"
    Write-Host "Installed! Run 'chrome-ai-patcher-gui' or 'chrome-ai-patcher patch'." -ForegroundColor Green
    exit 0
}

# Create Start Menu & Desktop shortcuts
$ws = New-Object -ComObject WScript.Shell
$StartMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Chrome AI Patcher.lnk"
$Desktop = Join-Path ([Environment]::GetFolderPath("Desktop")) "Chrome AI Patcher.lnk"

foreach ($lnkPath in @($StartMenu, $Desktop)) {
    $sc = $ws.CreateShortcut($lnkPath)
    $sc.TargetPath = $ExePath
    $sc.WorkingDirectory = $InstallDir
    $sc.Description = "Enable Gemini in Chrome (Glic) & Chrome AI"
    $sc.Save()
}

Write-Host "Chrome AI Patcher installed to: $ExePath" -ForegroundColor Green
Write-Host "Desktop & Start Menu shortcuts created. Launching app..." -ForegroundColor Green
Start-Process -FilePath $ExePath
