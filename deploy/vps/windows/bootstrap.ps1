# Ultimate Flipper - Windows VPS bootstrap.
#
# Run this in an elevated PowerShell on a fresh Windows Server 2019/2022 VPS.
# It installs Python, MetaTrader 5, NSSM, the bot, and the state publisher.
#
# Required environment variables (or the script will prompt):
#   MT5_LOGIN
#   MT5_PASSWORD
#   MT5_SERVER
#   GH_TOKEN          fine-grained PAT with Contents: Read and write
#
# Optional:
#   GITHUB_REPOSITORY default mwendajames030-wq/ultimate-flipper-bot
#   GITHUB_REF_NAME   default main
#   FLIPPER_DIR       default C:\flipper

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

function Write-Step([string]$Message) {
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Get-RemoteFile([string]$Url, [string]$Path) {
    Write-Host "    download $Url"
    Invoke-WebRequest -Uri $Url -OutFile $Path -UseBasicParsing
}

function EnvValue([string]$Value) {
    # Single quotes keep Windows backslashes literal for python-dotenv.
    if ($Value -match "'") {
        $escaped = $Value.Replace('\', '\\').Replace('"', '\"')
        return '"' + $escaped + '"'
    }
    return "'" + $Value + "'"
}

function Remove-ServiceIfPresent([string]$Nssm, [string]$Name) {
    & $Nssm stop $Name 2>$null | Out-Null
    Start-Sleep -Seconds 2
    & $Nssm remove $Name confirm 2>$null | Out-Null
}

$principal = New-Object Security.Principal.WindowsPrincipal(
    [Security.Principal.WindowsIdentity]::GetCurrent()
)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run this script as Administrator."
}

$Repo = if ($env:GITHUB_REPOSITORY) {
    $env:GITHUB_REPOSITORY
} else {
    "mwendajames030-wq/ultimate-flipper-bot"
}
$Branch = if ($env:GITHUB_REF_NAME) { $env:GITHUB_REF_NAME } else { "main" }
$InstallDir = if ($env:FLIPPER_DIR) { $env:FLIPPER_DIR } else { "C:\flipper" }

$MT5Login = $env:MT5_LOGIN
$MT5Password = $env:MT5_PASSWORD
$MT5Server = $env:MT5_SERVER
$GitHubToken = $env:GH_TOKEN

if (-not $MT5Login) { $MT5Login = Read-Host "MT5 login" }
if (-not $MT5Password) {
    $secure = Read-Host "MT5 password" -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        $MT5Password = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}
if (-not $MT5Server) { $MT5Server = Read-Host "MT5 server" }
if (-not $GitHubToken) {
    $GitHubToken = Read-Host "GitHub token with Contents: Read and write"
}

if (-not $MT5Login -or -not $MT5Password -or -not $MT5Server -or -not $GitHubToken) {
    throw "MT5_LOGIN, MT5_PASSWORD, MT5_SERVER and GH_TOKEN are required."
}

$LogDir = Join-Path $InstallDir "logs"
$BinDir = Join-Path $InstallDir "bin"
$Mt5Dir = Join-Path $InstallDir "mt5"
$VenvDir = Join-Path $InstallDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$Nssm = Join-Path $BinDir "nssm.exe"
$EnvFile = Join-Path $InstallDir ".env"

New-Item -ItemType Directory -Force -Path $InstallDir, $LogDir, $BinDir | Out-Null

Write-Step "Installing Python 3.11"
$PythonExe = "C:\Program Files\Python311\python.exe"
if (-not (Test-Path $PythonExe)) {
    $installer = Join-Path $env:TEMP "python-3.11.9-amd64.exe"
    Get-RemoteFile "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe" $installer
    $arguments = @(
        "/quiet",
        "InstallAllUsers=1",
        "PrependPath=1",
        "Include_test=0",
        "Include_launcher=0"
    )
    $process = Start-Process -FilePath $installer -ArgumentList $arguments -Wait -PassThru
    if ($process.ExitCode -ne 0 -and $process.ExitCode -ne 3010) {
        throw "Python installer failed with exit code $($process.ExitCode)."
    }
}
if (-not (Test-Path $PythonExe)) {
    throw "Python was not installed at $PythonExe."
}

Write-Step "Creating virtual environment"
if (-not (Test-Path $VenvPython)) {
    & $PythonExe -m venv $VenvDir
}
if (-not (Test-Path $VenvPython)) {
    throw "Virtual environment creation failed."
}

Write-Step "Downloading bot source"
$zipPath = Join-Path $env:TEMP "ultimate-flipper.zip"
$extractDir = Join-Path $env:TEMP "ultimate-flipper-src"
Get-RemoteFile "https://github.com/$Repo/archive/refs/heads/$Branch.zip" $zipPath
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
if (-not (Test-Path (Join-Path $InstallDir "state.json"))) {
    Copy-Item -Path (Join-Path $sourceRoot.FullName "state.json") -Destination $InstallDir -Force
}
$updateSource = Join-Path $sourceRoot.FullName "deploy\vps\windows\update.ps1"
if (Test-Path $updateSource) {
    Copy-Item -Path $updateSource -Destination (Join-Path $InstallDir "update.ps1") -Force
}

Write-Step "Installing Python dependencies"
& $VenvPython -m pip install --upgrade pip
& $VenvPython -m pip install -r (Join-Path $InstallDir "requirements-bot.txt")

Write-Step "Installing MetaTrader 5"
$Mt5Exe = Join-Path $Mt5Dir "terminal64.exe"
if (-not (Test-Path $Mt5Exe)) {
    $installer = Join-Path $env:TEMP "fxpro5setup.exe"
    Get-RemoteFile "https://progroup-cdn.com/repo/website/assets/apps/fxpro5setup.exe" $installer
    $process = Start-Process -FilePath $installer -ArgumentList "/auto" -Wait -PassThru
    if ($process.ExitCode -ne 0 -and $process.ExitCode -ne 3010) {
        throw "MetaTrader 5 installer failed with exit code $($process.ExitCode)."
    }

    $deadline = (Get-Date).AddMinutes(5)
    $terminal = $null
    while (-not $terminal -and (Get-Date) -lt $deadline) {
        $candidates = Get-ChildItem -Path "C:\Program Files", "C:\Program Files (x86)" `
            -Filter "terminal64.exe" -Recurse -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "FxPro|MetaTrader" } |
            Sort-Object FullName
        if ($candidates) {
            $terminal = $candidates |
                Where-Object { $_.FullName -match "FxPro" } |
                Select-Object -First 1
            if (-not $terminal) {
                $terminal = $candidates | Select-Object -First 1
            }
        }
        if (-not $terminal) { Start-Sleep -Seconds 5 }
    }
    if (-not $terminal) { throw "MetaTrader 5 installation failed: terminal64.exe not found." }

    Get-Process terminal64 -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    New-Item -ItemType Directory -Force -Path $Mt5Dir | Out-Null
    $sourceDir = Split-Path $terminal.FullName -Parent
    robocopy $sourceDir $Mt5Dir /E /COPYALL /R:2 /W:2 | Out-Null
    if ($LASTEXITCODE -ge 8) {
        throw "Copying the MetaTrader 5 folder failed with robocopy exit code $LASTEXITCODE."
    }
}
if (-not (Test-Path $Mt5Exe)) { throw "MetaTrader 5 copy failed: $Mt5Exe not found." }

Write-Step "Installing NSSM service wrapper"
if (-not (Test-Path $Nssm)) {
    $nssmZip = Join-Path $env:TEMP "nssm.zip"
    $nssmDir = Join-Path $env:TEMP "nssm"
    Get-RemoteFile "https://nssm.cc/release/nssm-2.24.zip" $nssmZip
    if (Test-Path $nssmDir) { Remove-Item $nssmDir -Recurse -Force }
    Expand-Archive -Path $nssmZip -DestinationPath $nssmDir -Force
    $nssmExe = Get-ChildItem $nssmDir -Filter "nssm.exe" -Recurse |
        Where-Object { $_.FullName -match "win64" } |
        Select-Object -First 1
    if (-not $nssmExe) { throw "nssm.exe was not found in the archive." }
    Copy-Item $nssmExe.FullName $Nssm -Force
}

Write-Step "Writing environment file"
$envLines = @(
    "MT5_LOGIN=$MT5Login",
    "MT5_PASSWORD=$(EnvValue $MT5Password)",
    "MT5_SERVER=$(EnvValue $MT5Server)",
    "MT5_PATH=$(EnvValue $Mt5Exe)",
    "MT5_PORTABLE=true",
    "SYMBOLS=BITCOIN",
    "TIMEFRAME=M15",
    "TIMEFRAMES=M1,M5,M15,M30,H1,H4",
    "HISTORY_CANDLES=400",
    "RSI_PERIOD=14",
    "RSI_OVERSOLD=20",
    "RSI_OVERBOUGHT=80",
    "ATR_PERIOD=14",
    "CONFIRM_REVERSAL=true",
    "TREND_TIMEFRAME=auto",
    "TREND_EMA_PERIOD=50",
    "TRADE_HOURS_UTC=0-24",
    "MAX_LEVELS=6",
    "MARTINGALE_MULT=1.3",
    "GRID_STEP_ATR=1.25",
    "BASKET_TP_ATR=0.50",
    "BASKET_TP_SPREAD_MULT=3.0",
    "BASKET_TP_LADDER_ATR=0.20",
    "SIGNAL_RISK_PERCENT=3",
    "BASKET_RISK_ATR=1.0",
    "MAX_GLOBAL_VOLUME=10.0",
    "MAX_TOTAL_VOLUME=0.50",
    "MAX_DAILY_DRAWDOWN=15",
    "MAX_SPREAD_POINTS=3000",
    "DEVIATION=500",
    "DRY_RUN=false",
    "STATE_FILE=state.json",
    "LOG_FILE=logs/flipper.log",
    "LOG_LEVEL=INFO",
    "LOOP_INTERVAL=30",
    "STATE_SYNC_INTERVAL=300",
    "GITHUB_REPOSITORY=$Repo",
    "GITHUB_REF_NAME=$Branch",
    "GH_TOKEN=$(EnvValue $GitHubToken)"
)
$envText = ($envLines -join "`r`n") + "`r`n"
[System.IO.File]::WriteAllText(
    $EnvFile,
    $envText,
    (New-Object System.Text.UTF8Encoding($false))
)

Write-Step "Writing MetaTrader startup config"
$iniTemplate = @'
[Common]
Login={0}
Password={1}
Server={2}
KeepPrivate=1
NewsEnable=0
[Experts]
AllowLiveTrading=1
Enabled=1
Api=0
Account=0
Profile=0
'@
$iniText = ($iniTemplate -f $MT5Login, $MT5Password, $MT5Server) + "`r`n"
[System.IO.File]::WriteAllText(
    (Join-Path $Mt5Dir "start.ini"),
    $iniText,
    [System.Text.Encoding]::Unicode
)

Write-Step "Writing service launcher"
$launcherTemplate = @'
$ErrorActionPreference = "Stop"
$env:PYTHONUNBUFFERED = "1"
Set-Location "{{DIR}}"

$mt5 = "{{DIR}}\mt5\terminal64.exe"
$ini = "{{DIR}}\mt5\start.ini"
if (-not (Get-Process terminal64 -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath $mt5 `
        -ArgumentList "/portable", "/config:$ini" `
        -WorkingDirectory "{{DIR}}\mt5"
    Start-Sleep -Seconds 45
}

& "{{DIR}}\.venv\Scripts\python.exe" "main.py" --live --max-seconds 0
'@
$launcher = $launcherTemplate.Replace("{{DIR}}", $InstallDir)
$launcherPath = Join-Path $InstallDir "run_flipper.ps1"
[System.IO.File]::WriteAllText(
    $launcherPath,
    $launcher,
    (New-Object System.Text.UTF8Encoding($false))
)

Write-Step "Installing Windows services"
Remove-ServiceIfPresent $Nssm "UltimateFlipper"
Remove-ServiceIfPresent $Nssm "UltimateFlipperSync"

$powershell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
& $Nssm install UltimateFlipper $powershell "-NoProfile -ExecutionPolicy Bypass -File $launcherPath"
& $Nssm set UltimateFlipper AppDirectory $InstallDir
& $Nssm set UltimateFlipper AppStdout (Join-Path $LogDir "service-bot.log")
& $Nssm set UltimateFlipper AppStderr (Join-Path $LogDir "service-bot.err.log")
& $Nssm set UltimateFlipper AppRotateFiles 1
& $Nssm set UltimateFlipper AppRotateOnline 1
& $Nssm set UltimateFlipper AppRotateBytes 10485760
& $Nssm set UltimateFlipper AppRestartDelay 5000
& $Nssm set UltimateFlipper AppExit Default Restart
& $Nssm set UltimateFlipper Start SERVICE_AUTO_START

& $Nssm install UltimateFlipperSync $VenvPython "scripts\state_sync.py"
& $Nssm set UltimateFlipperSync AppDirectory $InstallDir
& $Nssm set UltimateFlipperSync AppStdout (Join-Path $LogDir "service-sync.log")
& $Nssm set UltimateFlipperSync AppStderr (Join-Path $LogDir "service-sync.err.log")
& $Nssm set UltimateFlipperSync AppRotateFiles 1
& $Nssm set UltimateFlipperSync AppRotateOnline 1
& $Nssm set UltimateFlipperSync AppRotateBytes 10485760
& $Nssm set UltimateFlipperSync AppRestartDelay 5000
& $Nssm set UltimateFlipperSync AppExit Default Restart
& $Nssm set UltimateFlipperSync Start SERVICE_AUTO_START

Write-Step "Locking down the install directory"
& icacls $InstallDir /inheritance:r /grant:r `
    "*S-1-5-18:(OI)(CI)F" `
    "*S-1-5-32-544:(OI)(CI)F" `
    /T | Out-Null

if (Get-Command Add-MpPreference -ErrorAction SilentlyContinue) {
    Add-MpPreference -ExclusionPath $InstallDir -ErrorAction SilentlyContinue
}

Write-Step "Starting services"
& $Nssm start UltimateFlipperSync
& $Nssm start UltimateFlipper

Start-Sleep -Seconds 8
$bot = Get-Service UltimateFlipper -ErrorAction SilentlyContinue
$sync = Get-Service UltimateFlipperSync -ErrorAction SilentlyContinue
Write-Host ""
Write-Host "UltimateFlipper:     $($bot.Status)"
Write-Host "UltimateFlipperSync: $($sync.Status)"
Write-Host ""
Write-Host "Install directory: $InstallDir"
Write-Host "Bot log:          $(Join-Path $LogDir 'service-bot.log')"
Write-Host "Sync log:         $(Join-Path $LogDir 'service-sync.log')"
Write-Host ""
Write-Host "Next:"
Write-Host "  1. Get-Content (Join-Path $LogDir 'service-bot.log') -Tail 50 -Wait"
Write-Host "  2. Wait 5 minutes, then confirm state.json updates on GitHub."
Write-Host "  3. Disable the mt5_bot.yml schedule once this VPS is stable."
