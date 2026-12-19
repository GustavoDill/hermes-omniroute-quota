# Windows wrapper. The real installer is install.py.
# Usage (PowerShell):  powershell -ExecutionPolicy Bypass -File .\install.ps1 [--force] [--profile NAME] [--home PATH]
$ErrorActionPreference = 'Stop'
$py = $null
foreach ($c in @('py', 'python', 'python3')) {
    if (Get-Command $c -ErrorAction SilentlyContinue) { $py = $c; break }
}
if (-not $py) { Write-Error 'Python not found. Install Python 3 or run install.py with the Python Hermes uses.'; exit 1 }
$script = Join-Path $PSScriptRoot 'install.py'
if ($py -eq 'py') { & py -3 $script @args } else { & $py $script @args }
exit $LASTEXITCODE
