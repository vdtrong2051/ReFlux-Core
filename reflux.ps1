# ReFlux developer CLI; all runtime data is external to Git.
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
& py -3.12 (Join-Path $PSScriptRoot 'scripts\reflux.py') @args
exit $LASTEXITCODE
