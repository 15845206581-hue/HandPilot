param(
    [switch]$NoInstall
)

$ErrorActionPreference = 'Stop'

$project = [System.IO.Path]::GetFullPath($PSScriptRoot)
$src = Join-Path $project 'src'
$venv = Join-Path $project '.venv'
$python = Join-Path $venv 'Scripts\python.exe'
$dist = Join-Path $project 'dist'
$build = Join-Path $project 'build'
$releaseRoot = Join-Path $project 'release'
$packageName = 'HandPilot_v2.5'
$packageRoot = Join-Path $releaseRoot $packageName
$zipPath = Join-Path $releaseRoot 'HandPilot_v2.5_Portable.zip'

function Assert-UnderProject([string]$Path) {
    $resolved = [System.IO.Path]::GetFullPath($Path)
    if (-not $resolved.StartsWith($project + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Path is outside the project directory: $resolved"
    }
}

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    if ($NoInstall) {
        throw 'Missing .venv. Run .\build.ps1 without -NoInstall first.'
    }

    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3.12 -m venv $venv
    }
    elseif (Get-Command python -ErrorAction SilentlyContinue) {
        & python -m venv $venv
    }
    else {
        throw 'Python 3.12 was not found. Install Python and run this script again.'
    }
}

if (-not $NoInstall) {
    & $python -m pip install --upgrade pip
    & $python -m pip install -r (Join-Path $project 'requirements-dev.txt')
}

$projectPythonPath = "$src;$(Join-Path $project 'tests')"
if ($env:PYTHONPATH) {
    $env:PYTHONPATH = "$projectPythonPath;$env:PYTHONPATH"
}
else {
    $env:PYTHONPATH = $projectPythonPath
}
& $python -m unittest discover -s (Join-Path $project 'tests') -v
& $python (Join-Path $project 'generate_icon.py')

foreach ($path in @($dist, $build, $packageRoot, $zipPath)) {
    Assert-UnderProject $path
    if (Test-Path -LiteralPath $path) {
        Remove-Item -LiteralPath $path -Recurse -Force
    }
}

& $python -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --onedir `
    --name 'HandPilot' `
    --icon (Join-Path $src 'handpilot.ico') `
    --version-file (Join-Path $project 'version_info.txt') `
    --paths $src `
    --add-data "$(Join-Path $src 'hand_landmarker.task');." `
    --add-data "$(Join-Path $src 'handpilot.png');." `
    --add-data "$(Join-Path $src 'handpilot.ico');." `
    --add-data "$(Join-Path $src 'mobi_pet_assets');mobi_pet_assets" `
    --collect-all mediapipe `
    --collect-all cv2 `
    --collect-all pystray `
    --hidden-import PIL.ImageTk `
    --hidden-import PIL.WebPImagePlugin `
    --exclude-module scipy `
    --exclude-module pandas `
    --exclude-module tensorflow `
    --exclude-module jax `
    --distpath $dist `
    --workpath $build `
    --specpath $project `
    (Join-Path $src 'handpilot_bootstrap.py')

$builtExe = Join-Path $dist 'HandPilot\HandPilot.exe'
if (-not (Test-Path -LiteralPath $builtExe -PathType Leaf)) {
    throw 'PyInstaller did not generate HandPilot.exe.'
}

New-Item -ItemType Directory -Path $packageRoot -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $dist 'HandPilot') -Destination (Join-Path $packageRoot 'HandPilot') -Recurse -Force
Get-ChildItem -LiteralPath (Join-Path $project 'package') -Force | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination $packageRoot -Recurse -Force
}
Copy-Item -LiteralPath (Join-Path $project 'README.md') -Destination $packageRoot -Force
Copy-Item -LiteralPath (Join-Path $project 'LICENSE') -Destination $packageRoot -Force

$buildInfo = @"
HandPilot v2.5.0
Built: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
Python: $(& $python --version 2>&1)
Architecture: $env:PROCESSOR_ARCHITECTURE
"@
Set-Content -LiteralPath (Join-Path $packageRoot 'BUILD-INFO.txt') -Value $buildInfo -Encoding UTF8
Compress-Archive -LiteralPath $packageRoot -DestinationPath $zipPath -CompressionLevel Optimal

Write-Host "Package: $packageRoot" -ForegroundColor Green
Write-Host "ZIP:     $zipPath" -ForegroundColor Green
