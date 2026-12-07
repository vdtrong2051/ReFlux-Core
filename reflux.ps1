$ErrorActionPreference='Stop'
$root=$PSScriptRoot
if (-not $env:REFLUX_PYTHON) {throw 'Set REFLUX_PYTHON to the REBUILD-A venv python.exe printed by run.ps1.'}
& $env:REFLUX_PYTHON (Join-Path $root 'scripts\reflux.py') @args
if ($LASTEXITCODE -ne 0) { Write-Warning 'ReFlux reported an error; see Evidence.' }
