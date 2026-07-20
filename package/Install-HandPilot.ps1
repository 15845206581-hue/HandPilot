$ErrorActionPreference = 'Stop'

$source = Join-Path $PSScriptRoot 'HandPilot'
$sourceExe = Join-Path $source 'HandPilot.exe'
$destination = [System.IO.Path]::GetFullPath(
    (Join-Path $env:LOCALAPPDATA 'Programs\HandPilot')
)
$expectedDestination = [System.IO.Path]::GetFullPath(
    (Join-Path $env:LOCALAPPDATA 'Programs\HandPilot')
)

if (-not (Test-Path -LiteralPath $sourceExe -PathType Leaf)) {
    throw "找不到 HandPilot.exe：$sourceExe"
}
if ($destination -ne $expectedDestination) {
    throw "安装路径校验失败：$destination"
}

Get-Process -Name 'HandPilot' -ErrorAction SilentlyContinue |
    Stop-Process -Force -ErrorAction SilentlyContinue

if (Test-Path -LiteralPath $destination) {
    Remove-Item -LiteralPath $destination -Recurse -Force
}
New-Item -ItemType Directory -Path $destination -Force | Out-Null
Get-ChildItem -LiteralPath $source -Force | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination $destination -Recurse -Force
}
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'Uninstall-HandPilot.ps1') -Destination $destination -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot '卸载 HandPilot.cmd') -Destination $destination -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'README.md') -Destination $destination -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'THIRD_PARTY_NOTICES.txt') -Destination $destination -Force

$installedExe = Join-Path $destination 'HandPilot.exe'
$desktopShortcut = Join-Path ([Environment]::GetFolderPath('Desktop')) 'HandPilot 桌面手势鼠标.lnk'
$startMenuDir = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\HandPilot'
New-Item -ItemType Directory -Path $startMenuDir -Force | Out-Null

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($desktopShortcut)
$shortcut.TargetPath = $installedExe
$shortcut.WorkingDirectory = $destination
$shortcut.IconLocation = "$installedExe,0"
$shortcut.Description = 'HandPilot 桌面手势鼠标'
$shortcut.Save()

$startShortcut = $shell.CreateShortcut((Join-Path $startMenuDir 'HandPilot 桌面手势鼠标.lnk'))
$startShortcut.TargetPath = $installedExe
$startShortcut.WorkingDirectory = $destination
$startShortcut.IconLocation = "$installedExe,0"
$startShortcut.Description = 'HandPilot 桌面手势鼠标'
$startShortcut.Save()

$uninstallShortcut = $shell.CreateShortcut((Join-Path $startMenuDir '卸载 HandPilot.lnk'))
$uninstallShortcut.TargetPath = 'powershell.exe'
$uninstallShortcut.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$destination\Uninstall-HandPilot.ps1`""
$uninstallShortcut.WorkingDirectory = $destination
$uninstallShortcut.IconLocation = "$installedExe,0"
$uninstallShortcut.Description = '卸载 HandPilot'
$uninstallShortcut.Save()

Write-Host "HandPilot 已安装到：$destination" -ForegroundColor Green
Write-Host '已创建桌面和开始菜单快捷方式。'
Start-Process -FilePath $installedExe
