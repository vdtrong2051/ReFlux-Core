[CmdletBinding()]
param(
    [Parameter(Position=0)][ValidateSet('doctor','start','status','stop','headless','test')][string]$Action='doctor',
    [string]$SetupRoot='E:\1_BigProject\_setup_ReFlux',
    [ValidateSet('m01','m02','m03','m04')][string]$Map='m02',
    [ValidateSet('r2','native')][string]$Mode='r2',
    [int]$Port=8767,[int]$Ticks=600,[string]$Profile='', [string]$Policy=''
)
$ErrorActionPreference='Stop'
$root=$PSScriptRoot
$config=Get-Content -LiteralPath (Join-Path $SetupRoot 'Environment\config\reflux.local.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ((Resolve-Path $config.workspace).Path -ne $root) {throw 'Wrong shared workspace'}
if (!(Test-Path -LiteralPath $config.python)) {throw 'Shared Python missing'}
$env:SUMO_HOME=$config.sumo_home
$env:PYTHONUTF8='1'
$env:PYTHONNOUSERSITE='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONPATH="$root;$root\apps\urban-simulator\backend;$root\apps\command-center\backend;$($config.sumo_home)\tools"
$env:PIP_CACHE_DIR=$config.pip_cache
$env:npm_config_cache=$config.npm_cache
$active=Join-Path $SetupRoot 'Environment\config\s1-active.json'
Push-Location $root
try {
    if ($Mode -eq 'native' -and $Action -eq 'headless') {throw 'Native probes require start'}
    if ($Action -eq 'doctor') {
        & $config.python scripts/s1/environment.py --setup $SetupRoot --workspace $root
        exit $LASTEXITCODE
    }
    if ($Action -eq 'status' -or $Action -eq 'stop') {
        if (!(Test-Path -LiteralPath $active)) {Write-Host 'No active S1 server';exit 0}
        $a=Get-Content -LiteralPath $active -Raw -Encoding UTF8 | ConvertFrom-Json
        $headers=@{'X-Reflux-Token'=$a.token}
        $url="http://127.0.0.1:$($a.port)"
        if ($Action -eq 'status') {
            (Invoke-RestMethod -Uri "$url/api/v1/session" -Headers $headers -TimeoutSec 10).session | ConvertTo-Json
        } else {
            Invoke-RestMethod -Uri "$url/api/v1/shutdown" -Headers $headers -Method Post -TimeoutSec 20 | ConvertTo-Json
            for ($i=0;$i -lt 100 -and (Test-Path -LiteralPath $active);$i++) {Start-Sleep -Milliseconds 200}
            if (Test-Path -LiteralPath $active) {throw 'Shutdown not confirmed; inspect foreground terminal, no process killed'}
        }
        exit 0
    }
    if ($Action -eq 'test') {
        & $config.python scripts/s1/verify_regression.py
        if ($LASTEXITCODE -ne 0) {exit $LASTEXITCODE}
        & $config.python -m unittest discover -s tests/unit -p test_foundation_pipeline.py -v
        if ($LASTEXITCODE -ne 0) {exit $LASTEXITCODE}
        & $config.python -m unittest discover -s tests/integration -v
        exit $LASTEXITCODE
    }
    if ($Action -eq 'start' -and (Test-Path -LiteralPath $active)) {throw 'S1 server active or stale marker; use status/stop first'}
    $out=Join-Path $SetupRoot ('Data\Runs\'+[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ'))
    if ($Mode -eq 'native') {
        if ($Policy) {throw 'Native mode does not accept an R2 policy'}
        $nativeArgs = @()
        if ($Profile) {$nativeArgs += @('--profile',$Profile)}
        & $config.python -m scripts.s1.run_native_session --setup $SetupRoot --map $Map.ToLowerInvariant() --runtime $out --port $Port --active-file $active @nativeArgs
        exit $LASTEXITCODE
    }
    $argv=@('-m','scripts.s1.run_kernel','--map',$Map,'--port',"$Port",'--out',$out)
    if ($Profile) {$argv+=@('--profile',$Profile)}
    if ($Policy) {$argv+=@('--policy',$Policy)}
    if ($Action -eq 'headless') {$argv+=@('--headless',"$Ticks")} else {$argv+=@('--active-file',$active)}
    & $config.python @argv
    exit $LASTEXITCODE
} finally {Pop-Location}
