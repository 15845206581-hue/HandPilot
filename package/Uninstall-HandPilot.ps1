$ErrorActionPreference = 'Stop'

$destination = [System.IO.Path]::GetFullPath(
    (Join-Path $env:LOCALAPPDATA 'Programs\HandPilot')
)
$expectedDestination = [System.IO.Path]::GetFullPath(
    (Join-Path $env:LOCALAPPDATA 'Programs\HandPilot')
)
if ($destination -ne $expectedDestination) {
    throw "卸载路径校验失败：$destination"
}

Get-Process -Name 'HandPilot' -ErrorAction SilentlyContinue |
    Stop-Process -Force -ErrorAction SilentlyContinue

$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
Remove-ItemProperty -Path $runKey -Name 'HandPilot' -ErrorAction SilentlyContinue

$desktopShortcut = Join-Path ([Environment]::GetFolderPath('Desktop')) 'HandPilot 桌面手势鼠标.lnk'
$startMenuDir = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\HandPilot'
Remove-Item -LiteralPath $desktopShortcut -Force -ErrorAction SilentlyContinue
if (Test-Path -LiteralPath $startMenuDir) {
    Remove-Item -LiteralPath $startMenuDir -Recurse -Force
}

$worker = Join-Path $env:TEMP "HandPilot-Uninstall-$PID.ps1"
$workerContent = @'
param([Parameter(Mandatory = $true)][string]$Target)
$ErrorActionPreference = 'Stop'
Start-Sleep -Milliseconds 900
$expected = [System.IO.Path]::GetFullPath(
    (Join-Path $env:LOCALAPPDATA 'Programs\HandPilot')
)
$resolved = [System.IO.Path]::GetFullPath($Target)
if ($resolved -ne $expected) {
    throw "Refusing unexpected uninstall target: $resolved"
}
if (Test-Path -LiteralPath $resolved) {
    Remove-Item -LiteralPath $resolved -Recurse -Force
}
Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue
'@
Set-Content -LiteralPath $worker -Value $workerContent -Encoding UTF8
Start-Process -FilePath 'powershell.exe' -ArgumentList @(
    '-NoProfile',
    '-ExecutionPolicy', 'Bypass',
    '-File', "`"$worker`"",
    '-Target', "`"$destination`""
) -WindowStyle Hidden

Write-Host 'HandPilot 已卸载。用户配置与日志仍保留在 AppData 中。' -ForegroundColor Green
