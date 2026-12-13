[CmdletBinding()]
param([string]$SetupRoot='E:\1_BigProject\_setup_ReFlux',[ValidateSet('m01','m02','m03','m04')][string]$Map='m02',[int]$Port=8767,[int]$Headless=0)
& (Join-Path $PSScriptRoot 'scripts\s1\launch.ps1') -SetupRoot $SetupRoot -Map $Map -Port $Port -Headless $Headless
exit $LASTEXITCODE
