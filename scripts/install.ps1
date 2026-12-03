$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$projectRoot = Split-Path -Parent $PSScriptRoot

function Refresh-Path {
    $env:Path = @(
        "$env:USERPROFILE\.local\bin", "$env:USERPROFILE\.cargo\bin",
        "$env:LOCALAPPDATA\Programs\Ollama", $env:Path,
        [Environment]::GetEnvironmentVariable('Path', 'User'),
        [Environment]::GetEnvironmentVariable('Path', 'Machine')
    ) -join ';'
}

function Install-PackageId([string] $Id, [string[]] $Options) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "Install Microsoft's App Installer (winget), then rerun setup to install $Id."
    }
    & winget install --exact --id $Id --accept-package-agreements --accept-source-agreements @Options
    if ($LASTEXITCODE -ne 0) { throw "Installation failed for $Id (exit $LASTEXITCODE)." }
    Refresh-Path
}

Refresh-Path
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
function Find-Compiler {
    $kits = Get-ItemPropertyValue 'HKLM:\SOFTWARE\Microsoft\Windows Kits\Installed Roots' -Name KitsRoot10 -ErrorAction SilentlyContinue
    if ($kits -and (Get-ChildItem (Join-Path $kits 'bin\*\x64\rc.exe') -ErrorAction SilentlyContinue) -and (Test-Path $vswhere)) {
        & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    }
}
if (-not (Find-Compiler)) {
    $workload = 'Microsoft.VisualStudio.Workload.VCTools'
    $existing = if (Test-Path $vswhere) {
        & $vswhere -latest -products Microsoft.VisualStudio.Product.BuildTools -property installationPath
    }
    if ($existing) {
        $vsSetup = Join-Path (Split-Path $vswhere) 'setup.exe'
        $arguments = "modify --installPath `"$existing`" --add $workload --includeRecommended --passive --norestart"
        $process = Start-Process $vsSetup -ArgumentList $arguments -Verb RunAs -Wait -PassThru -WindowStyle Hidden
        if ($process.ExitCode -notin 0, 3010) { throw "Visual Studio setup failed ($($process.ExitCode))." }
    } else {
        Install-PackageId 'Microsoft.VisualStudio.2022.BuildTools' @('--override', "--wait --passive --add $workload --includeRecommended")
    }
    if (-not (Find-Compiler)) { throw 'Finish Visual Studio setup and rerun this installer.' }
}
$edgeKeys = @(
    'HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\*',
    'HKLM:\SOFTWARE\Microsoft\EdgeUpdate\Clients\*',
    'HKCU:\SOFTWARE\Microsoft\EdgeUpdate\Clients\*'
)
if (-not (Get-ItemProperty $edgeKeys -ErrorAction SilentlyContinue | Where-Object { $_.PSObject.Properties['name'] -and $_.name -like '*WebView2*' })) {
    Install-PackageId 'Microsoft.EdgeWebView2Runtime' @()
}
foreach ($tool in @(@('uv','astral-sh.uv'), @('rustup','Rustlang.Rustup'), @('ollama','Ollama.Ollama'))) {
    if (-not (Get-Command $tool[0] -ErrorAction SilentlyContinue)) { Install-PackageId $tool[1] @() }
}
& rustup run stable cargo --version
if ($LASTEXITCODE -ne 0) {
    & rustup toolchain install stable --profile minimal
    if ($LASTEXITCODE -ne 0) { throw 'Rust stable installation failed.' }
}
& uv run --no-project --python 3.12 (Join-Path $projectRoot 'scripts/setup.py')
if ($LASTEXITCODE -ne 0) { throw "EchoHUD setup failed with exit code $LASTEXITCODE." }
