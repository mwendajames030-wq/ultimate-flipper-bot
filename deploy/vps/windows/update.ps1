# Ultimate Flipper - in-place Windows VPS update.
#
# Downloads the latest main branch, replaces code only, keeps:
#   .env, state.json, logs/, .venv/, mt5/, bin/, run_flipper.ps1
# then restarts the bot and state publisher.

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$InstallDir = if ($env:FLIPPER_DIR) { $env:FLIPPER_DIR } else { "C:\flipper" }
$Repo = if ($env:GITHUB_REPOSITORY) {
    $env:GITHUB_REPOSITORY
} else {
    "mwendajames030-wq/ultimate-flipper-bot"
}
$Branch = if ($env:GITHUB_REF_NAME) { $env:GITHUB_REF_NAME } else { "main" }
$Nssm = Join-Path $InstallDir "bin\nssm.exe"
$VenvPython = Join-Path $InstallDir ".venv\Scripts\python.exe"

$principal = New-Object Security.Principal.WindowsPrincipal(
    [Security.Principal.WindowsIdentity]::GetCurrent()
)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run this script as Administrator."
}
if (-not (Test-Path $Nssm)) { throw "NSSM not found at $Nssm. Run bootstrap.ps1 first." }
if (-not (Test-Path $VenvPython)) { throw "Python venv not found at $VenvPython. Run bootstrap.ps1 first." }

Write-Host "Stopping services..."
& $Nssm stop UltimateFlipper 2>$null | Out-Null
& $Nssm stop UltimateFlipperSync 2>$null | Out-Null
Start-Sleep -Seconds 3

try {
    $zipPath = Join-Path $env:TEMP "ultimate-flipper-update.zip"
    $extractDir = Join-Path $env:TEMP "ultimate-flipper-update"
    Invoke-WebRequest `
        -Uri "https://github.com/$Repo/archive/refs/heads/$Branch.zip" `
        -OutFile $zipPath -UseBasicParsing
    if (Test-Path $extractDir) { Remove-Item $extractDir -Recurse -Force }
    Expand-Archive -Path $zipPath -DestinationPath $extractDir -Force
    $sourceRoot = Get-ChildItem $extractDir -Directory | Select-Object -First 1
    if (-not $sourceRoot) { throw "The downloaded archive did not contain a source folder." }

    $codeItems = @(
        "config.py",
        "main.py",
        "core",
        "strategy",
        "scripts",
        "requirements-bot.txt",
        "README.md"
    )
    foreach ($item in $codeItems) {
        $from = Join-Path $sourceRoot.FullName $item
        if (-not (Test-Path $from)) { throw "Missing source item: $item" }
        $to = Join-Path $InstallDir $item
        if (Test-Path $to) { Remove-Item $to -Recurse -Force }
        Copy-Item -Path $from -Destination $to -Recurse -Force
    }

    Write-Host "Installing dependencies..."
    & $VenvPython -m pip install -r (Join-Path $InstallDir "requirements-bot.txt")
} finally {
    Write-Host "Starting services..."
    & $Nssm start UltimateFlipperSync 2>$null | Out-Null
    & $Nssm start UltimateFlipper 2>$null | Out-Null
}

Write-Host "Update complete."
Write-Host "Bot log:  $(Join-Path $InstallDir 'logs\service-bot.log')"
Write-Host "Sync log: $(Join-Path $InstallDir 'logs\service-sync.log')"
