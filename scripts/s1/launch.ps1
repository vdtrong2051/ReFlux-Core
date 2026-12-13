[CmdletBinding()]
param([string]$SetupRoot='E:\1_BigProject\_setup_ReFlux',[ValidateSet('m01','m02','m03','m04')][string]$Map='m02',[int]$Port=8767,[int]$Headless=0)
$ErrorActionPreference='Stop'
$root=(Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$c=Get-Content -LiteralPath (Join-Path $SetupRoot 'Environment\config\reflux.local.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if (!(Test-Path -LiteralPath $c.python)) { throw 'Shared A1 Python missing' }
if ((Resolve-Path $c.workspace).Path -ne $root) { throw 'Wrong shared workspace' }
$env:SUMO_HOME=$c.sumo_home
$env:PYTHONUTF8='1'
$env:PYTHONNOUSERSITE='1'
$env:PYTHONPATH="$root;$root\apps\urban-simulator\backend;$root\apps\command-center\backend;$($c.sumo_home)\tools"
$out=Join-Path $SetupRoot ('Data\Runs\'+[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ'))
$argv=@('-m','scripts.s1.run_kernel','--map',$Map,'--port',"$Port",'--out',$out)
if ($Headless -gt 0) {$argv+=@('--headless',"$Headless")}
Push-Location $root
try { & $c.python @argv; $code=$LASTEXITCODE } finally { Pop-Location }
exit $code
