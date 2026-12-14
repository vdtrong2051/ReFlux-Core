param([Parameter(ValueFromRemainingArguments=$true)][string[]]$RunnerArgs)
$ErrorActionPreference = 'Stop'
$setupRoot = Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) '..\_setup_ReFlux'
$configuration = Get-Content (Join-Path $setupRoot 'Environment\config\reflux.local.json') -Raw | ConvertFrom-Json
& $configuration.python (Join-Path $PSScriptRoot 'run_b4.py') @RunnerArgs
exit $LASTEXITCODE
