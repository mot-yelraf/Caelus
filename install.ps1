[CmdletBinding()]
param(
    [string]$InstallDir
)

$ErrorActionPreference = "Stop"
$SourceDir = $PSScriptRoot
$DefaultInstallDir = Join-Path $env:USERPROFILE "Caelus"
$InstallStateRoot = if ([string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
    Join-Path $env:USERPROFILE "AppData\Local"
} else {
    $env:LOCALAPPDATA
}
$InstallStateDir = Join-Path $InstallStateRoot "Caelus"
$InstallStateFile = Join-Path $InstallStateDir "install-location.txt"
$RememberedInstallDir = $DefaultInstallDir
if (Test-Path -LiteralPath $InstallStateFile -PathType Leaf) {
    $StoredInstallDir = (Get-Content -LiteralPath $InstallStateFile -Raw).Trim()
    if (-not [string]::IsNullOrWhiteSpace($StoredInstallDir)) {
        $RememberedInstallDir = $StoredInstallDir
    }
}

$ExplicitInstallDir = $PSBoundParameters.ContainsKey("InstallDir")
if (-not $ExplicitInstallDir -and -not [string]::IsNullOrWhiteSpace($env:CAELUS_INSTALL_DIR)) {
    $InstallDir = $env:CAELUS_INSTALL_DIR
    $ExplicitInstallDir = $true
}

if (-not $ExplicitInstallDir) {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.Application]::EnableVisualStyles()
    $InitialLocation = $RememberedInstallDir
    if (-not (Test-Path -LiteralPath $InitialLocation -PathType Container)) {
        $InitialLocation = Split-Path -Parent $RememberedInstallDir
    }
    if ([string]::IsNullOrWhiteSpace($InitialLocation) -or -not (Test-Path -LiteralPath $InitialLocation -PathType Container)) {
        $InitialLocation = $env:USERPROFILE
    }
    $LocationDialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $LocationDialog.Description = "Choose the Caelus folder or a parent folder. If needed, a Caelus folder will be created."
    $LocationDialog.SelectedPath = $InitialLocation
    $LocationDialog.ShowNewFolderButton = $true
    if ($LocationDialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) {
        throw "Installation was cancelled."
    }
    $SelectedLocation = [System.IO.Path]::GetFullPath($LocationDialog.SelectedPath)
    if ([System.IO.Path]::GetFileName($SelectedLocation.TrimEnd([System.IO.Path]::DirectorySeparatorChar)) -ieq "Caelus") {
        $InstallDir = $SelectedLocation
    } else {
        $InstallDir = Join-Path $SelectedLocation "Caelus"
    }
    $LocationDialog.Dispose()
}

if ([string]::IsNullOrWhiteSpace($InstallDir)) {
    throw "InstallDir must name a dedicated application directory."
}
$InstallDir = [System.IO.Path]::GetFullPath($InstallDir)
if ($InstallDir -eq [System.IO.Path]::GetPathRoot($InstallDir) -or
    $InstallDir -eq [System.IO.Path]::GetFullPath($env:USERPROFILE)) {
    throw "InstallDir must name a dedicated application directory."
}

if (Get-Command py -ErrorAction SilentlyContinue) {
    $PythonExe = (Get-Command py).Source
    $PythonArgs = @("-3")
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $PythonExe = (Get-Command python).Source
    $PythonArgs = @()
} else {
    throw "Python 3.11 or newer was not found. Install Python from python.org and enable the Python launcher."
}

& $PythonExe @PythonArgs -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
if ($LASTEXITCODE -ne 0) {
    throw "Python 3.11 or newer is required."
}

function Test-ESpeakNG {
    if (Get-Command espeak-ng.exe -CommandType Application -ErrorAction SilentlyContinue) {
        return $true
    }
    foreach ($ProgramDir in @($env:ProgramW6432, $env:ProgramFiles, ${env:ProgramFiles(x86)})) {
        if ($ProgramDir -and (Test-Path -LiteralPath (Join-Path $ProgramDir "eSpeak NG\espeak-ng.exe") -PathType Leaf)) {
            return $true
        }
    }
    return $false
}

if (-not (Test-ESpeakNG)) {
    $WinGet = Get-Command winget.exe -CommandType Application -ErrorAction SilentlyContinue
    if ($WinGet) {
        Write-Host "Installing eSpeak NG with WinGet..."
        & $WinGet.Source install --id eSpeak-NG.eSpeak-NG --exact --source winget
    }
    if (-not (Test-ESpeakNG)) {
        throw "eSpeak NG is required. Install it from https://github.com/espeak-ng/espeak-ng/releases or with WinGet, then rerun this installer."
    }
}

$Directories = @(
    $InstallDir,
    (Join-Path $InstallDir "caelus"),
    (Join-Path $InstallDir "static"),
    (Join-Path $InstallDir "templates"),
    (Join-Path $InstallDir "data")
)
foreach ($Directory in $Directories) {
    New-Item -ItemType Directory -Path $Directory -Force | Out-Null
}

if ([System.IO.Path]::GetFullPath($SourceDir) -ne [System.IO.Path]::GetFullPath($InstallDir)) {
    foreach ($File in @("Caelus.py", "requirements.txt", "requirements-acurite.txt", "README.md", "install.sh", "install.ps1", "run_caelus.sh", "run_caelus_gui.sh", "run_caelus.ps1", "run_caelus_gui.ps1", "run_caelus.cmd", "run_caelus_gui.cmd")) {
        Copy-Item (Join-Path $SourceDir $File) (Join-Path $InstallDir $File) -Force
    }
    Copy-Item (Join-Path $SourceDir "caelus\*.py") (Join-Path $InstallDir "caelus") -Force
    Copy-Item (Join-Path $SourceDir "static\*") (Join-Path $InstallDir "static") -Recurse -Force
    Copy-Item (Join-Path $SourceDir "templates\*") (Join-Path $InstallDir "templates") -Recurse -Force
}

& $PythonExe @PythonArgs -m venv (Join-Path $InstallDir ".venv")
if ($LASTEXITCODE -ne 0) {
    throw "Could not create the Caelus virtual environment."
}

$VenvPython = Join-Path $InstallDir ".venv\Scripts\python.exe"
& $VenvPython -m pip install --disable-pip-version-check -r (Join-Path $InstallDir "requirements.txt")
if ($LASTEXITCODE -ne 0) {
    throw "Python dependency installation failed."
}
& $VenvPython -c "import webview"
if ($LASTEXITCODE -ne 0) {
    throw "pywebview could not be imported after installation."
}

& $VenvPython -c "import hid; assert hasattr(hid.device, 'get_input_report')"
if ($LASTEXITCODE -ne 0) {
    throw "Native HID USB support could not be loaded. Reinstall the standard requirements."
}
Write-Host "AcuRite uses the native Windows HID driver; no USB driver replacement is required by this integration."

# Native per-user shortcuts use the same GUI entrypoint as the command launcher.
$ShortcutDirectories = @(
    [Environment]::GetFolderPath("DesktopDirectory"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "Caelus")
)
$Shell = New-Object -ComObject WScript.Shell
foreach ($ShortcutDirectory in $ShortcutDirectories) {
    New-Item -ItemType Directory -Path $ShortcutDirectory -Force | Out-Null
    $ShortcutPath = Join-Path $ShortcutDirectory "Caelus.lnk"
    $Shortcut = $Shell.CreateShortcut($ShortcutPath)
    $Shortcut.TargetPath = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    $Shortcut.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $InstallDir "run_caelus_gui.ps1") + '"'
    $Shortcut.WorkingDirectory = $InstallDir
    $Shortcut.IconLocation = (Join-Path $InstallDir "static\icons\caelus-desktop-icon.ico") + ",0"
    $Shortcut.Description = "Open the Caelus living weather dashboard"
    $Shortcut.Save()
    Write-Host "Click-to-launch icon: $ShortcutPath"
}

New-Item -ItemType Directory -Path $InstallStateDir -Force | Out-Null
$InstallStateTemp = "$InstallStateFile.tmp.$PID"
Set-Content -LiteralPath $InstallStateTemp -Value ([System.IO.Path]::GetFullPath($InstallDir)) -Encoding UTF8
Move-Item -LiteralPath $InstallStateTemp -Destination $InstallStateFile -Force

Write-Host ""
Write-Host "Caelus was installed in $InstallDir"
Write-Host "Start the desktop app with: $InstallDir\run_caelus_gui.cmd"
Write-Host "Start the headless server with: $InstallDir\run_caelus.cmd"
Write-Host "Open locally: http://127.0.0.1:8767"
Write-Host "Open on your LAN: http://<this-computer-LAN-IP>:8767"
Write-Host "Application data is preserved in: $InstallDir\data"
