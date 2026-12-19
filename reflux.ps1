[CmdletBinding()]
param(
    [Parameter(Position=0)][ValidateSet('doctor','start','status','stop','headless','test','open','close')][string]$Action='doctor',
    [string]$SetupRoot='E:\1_BigProject\_setup_ReFlux',
    [ValidateSet('m01','m02','m03','m04')][string]$Map='m02',
    [ValidateSet('r2','native')][string]$Mode='r2',
    [int]$Port=8767,
    [int]$Ticks=600,
    [string]$Profile='',
    [string]$Policy='',
    [ValidateSet('DISABLED','OBSERVE','MANUAL','AUTOMATIC')][string]$OptimizerMode='OBSERVE',
    [ValidateSet('urban','command')][string]$App='urban',
    [switch]$ReadOnly,
    [switch]$OpenBrowser,
    [switch]$Desktop,
    [switch]$Detached,
    [switch]$ForceCleanStale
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
$desktopState=Join-Path $SetupRoot 'Environment\config\s1-desktop-apps.json'
$profileRoot=Join-Path $SetupRoot 'Profiles'

function Test-PortInUse([int]$p) {
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $tcp.BeginConnect('127.0.0.1', $p, $null, $null)
        $connected = $iar.AsyncWaitHandle.WaitOne(250, $false)
        if ($connected -and $tcp.Connected) { $tcp.EndConnect($iar); return $true }
        return $false
    } catch { return $false } finally { $tcp.Close() }
}

function Find-ChromiumBrowser {
    $edgeCandidates = @(
        "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
        "$env:LOCALAPPDATA\Microsoft\Edge\Application\msedge.exe"
    )
    foreach ($p in $edgeCandidates) {
        if ($p -and (Test-Path -LiteralPath $p)) { return @{ Kind='edge'; Path=$p } }
    }
    $regEdge = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe' -ErrorAction SilentlyContinue).'(default)'
    if ($regEdge -and (Test-Path -LiteralPath $regEdge)) { return @{ Kind='edge'; Path=$regEdge } }

    $chromeCandidates = @(
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
        "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
    )
    foreach ($p in $chromeCandidates) {
        if ($p -and (Test-Path -LiteralPath $p)) { return @{ Kind='chrome'; Path=$p } }
    }
    $regChrome = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe' -ErrorAction SilentlyContinue).'(default)'
    if ($regChrome -and (Test-Path -LiteralPath $regChrome)) { return @{ Kind='chrome'; Path=$regChrome } }
    throw 'Neither Microsoft Edge nor Google Chrome was found on this Windows machine.'
}

function Get-AppProfileDir([string]$appName) {
    $sub = if ($appName -eq 'urban') { 'UrbanSimulator' } else { 'CommandCenter' }
    $dir = Join-Path $profileRoot $sub
    if (!(Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    # F08: Disable browser translation popup strictly inside ReFlux-owned profile Preferences.
    $defaultDir = Join-Path $dir 'Default'
    if (!(Test-Path -LiteralPath $defaultDir)) { New-Item -ItemType Directory -Path $defaultDir -Force | Out-Null }
    $prefPath = Join-Path $defaultDir 'Preferences'
    try {
        $prefs = if (Test-Path -LiteralPath $prefPath) {
            Get-Content -LiteralPath $prefPath -Raw -Encoding UTF8 | ConvertFrom-Json
        } else {
            New-Object PSObject
        }
        $prefs | Add-Member -MemberType NoteProperty -Name 'translate' -Value ([pscustomobject]@{ enabled = $false }) -Force
        $prefs | Add-Member -MemberType NoteProperty -Name 'translate_blocked_languages' -Value @('vi', 'en') -Force
        ($prefs | ConvertTo-Json -Depth 6) | Set-Content -LiteralPath $prefPath -Encoding UTF8
    } catch {}
    return $dir
}

function Get-OwnedBrowserPids([string]$profileDir) {
    $norm = $profileDir.ToLowerInvariant()
    $procs = Get-CimInstance Win32_Process -Filter "Name='msedge.exe' OR Name='chrome.exe'" -ErrorAction SilentlyContinue
    $owned = @()
    foreach ($pr in $procs) {
        $cl = [string]$pr.CommandLine
        if ($cl -and $cl.ToLowerInvariant().Contains($norm)) {
            $owned += [int]$pr.ProcessId
        }
    }
    return $owned
}

function Read-DesktopRegistry {
    if (!(Test-Path -LiteralPath $desktopState)) { return @{} }
    $obj = Get-Content -LiteralPath $desktopState -Raw -Encoding UTF8 | ConvertFrom-Json
    $map = @{}
    if ($obj) {
        foreach ($prop in $obj.PSObject.Properties) { $map[$prop.Name] = $prop.Value }
    }
    return $map
}

function Save-DesktopRegistry($reg) {
    $parent = Split-Path -Parent $desktopState
    if (!(Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    ($reg | ConvertTo-Json -Depth 4) | Set-Content -LiteralPath $desktopState -Encoding UTF8
}

function Close-DesktopApp([string]$appName) {
    $profileDir = Get-AppProfileDir $appName
    $pids = @(Get-OwnedBrowserPids $profileDir)
    foreach ($id in $pids) {
        try { Stop-Process -Id $id -ErrorAction SilentlyContinue } catch {}
    }
    Start-Sleep -Milliseconds 300
    $rem = @(Get-OwnedBrowserPids $profileDir)
    foreach ($id in $rem) {
        try { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue } catch {}
    }
    $reg = Read-DesktopRegistry
    if ($reg.ContainsKey($appName)) {
        $reg.Remove($appName)
        Save-DesktopRegistry $reg
    }
    return @{ app=$appName; closed_pids=$pids; remaining_pids=@(Get-OwnedBrowserPids $profileDir) }
}

function Open-DesktopApp([string]$appName, [bool]$readOnlyFlag=$false) {
    if (!(Test-Path -LiteralPath $active)) {
        throw 'No active ReFlux S1 server found. Start backend first with .\reflux.ps1 start -Mode native ...'
    }
    $a = Get-Content -LiteralPath $active -Raw -Encoding UTF8 | ConvertFrom-Json
    $profileDir = Get-AppProfileDir $appName
    $existing = @(Get-OwnedBrowserPids $profileDir)
    if ($existing.Count -gt 0) {
        Write-Host "ReFlux desktop app '$appName' is already running (PIDs: $($existing -join ', '))."
        return @{ app=$appName; status='ALREADY_RUNNING'; pids=$existing; profile_dir=$profileDir }
    }

    $browser = Find-ChromiumBrowser
    $role = if ($readOnlyFlag) { 'OBSERVER' } else { 'OPERATOR' }
    $caps = @()
    if (-not $readOnlyFlag -and $appName -eq 'urban') { $caps = @('session.lifecycle') }

    $headers = @{ 'X-Reflux-Token' = $a.token; 'Content-Type' = 'application/json' }
    $bodyObj = @{ app=$appName; role=$role; ttl_s=60; capabilities=$caps }
    $bodyJson = $bodyObj | ConvertTo-Json -Compress
    $urlBase = "http://127.0.0.1:$($a.port)"
    $ticketResp = Invoke-RestMethod -Uri "$urlBase/api/v1/auth/issue-bootstrap" -Headers $headers -Method Post -Body $bodyJson -TimeoutSec 10
    $targetUrl = "$urlBase/$appName#bt=$($ticketResp.ticket)"

    $winSize = if ($appName -eq 'urban') { '1440,900' } else { '1360,860' }
    $winPos  = if ($appName -eq 'urban') { '30,30' } else { '110,70' }
    $argsList = @(
        "--app=$targetUrl",
        "--user-data-dir=$profileDir",
        '--disable-extensions',
        '--disable-component-extensions-with-background-pages',
        '--no-first-run',
        '--no-default-browser-check',
        '--disable-sync',
        '--disable-translate',
        '--disable-features=Translate,TranslateUI,msEdgeSidebarV2',
        '--lang=vi',
        "--window-size=$winSize",
        "--window-position=$winPos",
        '--new-window'
    )
    $proc = Start-Process -FilePath $browser.Path -ArgumentList $argsList -PassThru
    $reg = Read-DesktopRegistry
    $reg[$appName] = @{
        app=$appName
        pid=[int]$proc.Id
        browser_kind=$browser.Kind
        browser_path=$browser.Path
        profile_dir=$profileDir
        port=[int]$a.port
        role=$role
        launched_utc=[DateTime]::UtcNow.ToString('o')
    }
    Save-DesktopRegistry $reg
    Write-Host "Opened ReFlux '$appName' in $($browser.Kind) App Mode (PID $($proc.Id), role=$role, profile=$profileDir)"
    return $reg[$appName]
}

Push-Location $root
try {
    if ($Mode -eq 'native' -and $Action -eq 'headless') {throw 'Native probes require start'}
    if ($Action -eq 'doctor') {
        & $config.python scripts/s1/environment.py --setup $SetupRoot --workspace $root
        exit $LASTEXITCODE
    }
    if ($Action -eq 'open') {
        Open-DesktopApp -appName $App -readOnlyFlag ([bool]$ReadOnly) | ConvertTo-Json
        exit 0
    }
    if ($Action -eq 'close') {
        Close-DesktopApp -appName $App | ConvertTo-Json
        exit 0
    }
    if ($Action -eq 'status') {
        $result = @{ backend=$null; desktop_apps=@{} }
        if (Test-Path -LiteralPath $active) {
            $a=Get-Content -LiteralPath $active -Raw -Encoding UTF8 | ConvertFrom-Json
            $headers=@{'X-Reflux-Token'=$a.token}
            $url="http://127.0.0.1:$($a.port)"
            $result.backend = (Invoke-RestMethod -Uri "$url/api/v1/session" -Headers $headers -TimeoutSec 10).session
        } else {
            Write-Host 'No active S1 server'
        }
        foreach ($an in @('urban','command')) {
            $pdir = Get-AppProfileDir $an
            $pids = @(Get-OwnedBrowserPids $pdir)
            $result.desktop_apps[$an] = @{ profile_dir=$pdir; running=($pids.Count -gt 0); pids=$pids }
        }
        $result | ConvertTo-Json -Depth 6
        exit 0
    }
    if ($Action -eq 'stop') {
        foreach ($an in @('urban','command')) {
            $c = Close-DesktopApp -appName $an
            if ($c.closed_pids.Count -gt 0) {
                Write-Host "Closed desktop app '$an' (PIDs: $($c.closed_pids -join ', '))"
            }
        }
        if (Test-Path -LiteralPath $desktopState) { Remove-Item -LiteralPath $desktopState -Force -ErrorAction SilentlyContinue }
        if (!(Test-Path -LiteralPath $active)) {Write-Host 'No active S1 server';exit 0}
        $a=Get-Content -LiteralPath $active -Raw -Encoding UTF8 | ConvertFrom-Json
        $headers=@{'X-Reflux-Token'=$a.token}
        $url="http://127.0.0.1:$($a.port)"
        try {
            Invoke-RestMethod -Uri "$url/api/v1/shutdown" -Headers $headers -Method Post -TimeoutSec 20 | ConvertTo-Json
        } catch {
            Write-Warning "Shutdown HTTP failed: $_"
        }
        for ($i=0;$i -lt 100 -and (Test-Path -LiteralPath $active);$i++) {Start-Sleep -Milliseconds 200}
        if (Test-Path -LiteralPath $active) {throw 'Shutdown not confirmed; inspect foreground terminal, no process killed'}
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
    if ($Action -eq 'start' -and (Test-Path -LiteralPath $active)) {
        $existing=Get-Content -LiteralPath $active -Raw -Encoding UTF8 | ConvertFrom-Json
        $proc=Get-Process -Id $existing.pid -ErrorAction SilentlyContinue
        if ($proc) {
            throw "S1 server already running (PID $($existing.pid), port $($existing.port)). Use status/stop first."
        }
        if ($ForceCleanStale) {
            Remove-Item -LiteralPath $active -Force
            Write-Host "Removed stale marker for dead PID $($existing.pid)"
        } else {
            throw "Stale marker detected for dead PID $($existing.pid). Re-run with -ForceCleanStale."
        }
    }
    if ($Action -eq 'start' -and (Test-PortInUse $Port)) {
        throw "Port $Port on 127.0.0.1 is already in use. Choose a different -Port or stop the occupying process."
    }
    $out=Join-Path $SetupRoot ('Data\Runs\'+[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ'))
    if ($Mode -eq 'native') {
        if ($Policy) {throw 'Native mode does not accept an R2 policy'}
        $nativeArgs = @('-m', 'scripts.s1.run_native_session', '--setup', $SetupRoot, '--map', $Map.ToLowerInvariant(), '--runtime', $out, '--port', "$Port", '--active-file', $active, '--optimizer-mode', $OptimizerMode)
        if ($Profile) {$nativeArgs += @('--profile', $Profile)}
        if ($ReadOnly) {$nativeArgs += @('--read-only')}
        $profLabel = if ($Profile) { $Profile } else { 'probes' }
        Write-Host "Launching ReFlux native ($Map, profile=$profLabel, optimizer=$OptimizerMode, port=$Port, desktop=$Desktop)..."

        if ($Detached -or $Desktop) {
            $logDir = Join-Path $SetupRoot 'Data\Logs'
            if (!(Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
            $stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
            $stdoutLog = Join-Path $logDir "server-$stamp.out.log"
            $stderrLog = Join-Path $logDir "server-$stamp.err.log"
            $bgProc = Start-Process -FilePath $config.python -ArgumentList $nativeArgs -WorkingDirectory $root -RedirectStandardOutput $stdoutLog -RedirectStandardError $stderrLog -WindowStyle Hidden -PassThru
            $healthUrl = "http://127.0.0.1:$Port/health"
            $ready = $false
            for ($i=0; $i -lt 240; $i++) {
                if ($bgProc.HasExited) {
                    $errTail = if (Test-Path $stderrLog) { Get-Content $stderrLog -Tail 20 | Out-String } else { '' }
                    throw "Native backend exited early (code $($bgProc.ExitCode)).`n$errTail"
                }
                try {
                    $h = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2
                    if ($h.status -eq 'READY' -and (Test-Path -LiteralPath $active)) { $ready = $true; break }
                } catch {}
                Start-Sleep -Milliseconds 500
            }
            if (-not $ready) { throw "Backend did not become READY within 120s. See $stderrLog" }
            Write-Host "Backend READY (PID $($bgProc.Id), log=$stdoutLog)"
            if ($Desktop) {
                $u = Open-DesktopApp -appName 'urban' -readOnlyFlag ([bool]$ReadOnly)
                $c = Open-DesktopApp -appName 'command' -readOnlyFlag ([bool]$ReadOnly)
                @{ backend_pid=$bgProc.Id; port=$Port; map=$Map; profile=$profLabel; urban=$u; command=$c; stdout_log=$stdoutLog; stderr_log=$stderrLog } | ConvertTo-Json -Depth 5
                exit 0
            }
            if ($OpenBrowser) {
                Start-Process "http://127.0.0.1:$Port/urban"
                Start-Process "http://127.0.0.1:$Port/command"
            }
            if ($Detached) {
                @{ backend_pid=$bgProc.Id; port=$Port; map=$Map; profile=$profLabel; stdout_log=$stdoutLog; stderr_log=$stderrLog } | ConvertTo-Json -Depth 5
                exit 0
            }
        }

        if ($OpenBrowser) {
            $healthUrl = "http://127.0.0.1:$Port/health"
            Start-Job -ScriptBlock {
                param($u, $p)
                for ($i=0; $i -lt 120; $i++) {
                    try {
                        $h = Invoke-RestMethod -Uri $u -TimeoutSec 2
                        if ($h.status -eq 'READY') {
                            Start-Process "http://127.0.0.1:$p/urban"
                            Start-Process "http://127.0.0.1:$p/command"
                            break
                        }
                    } catch {}
                    Start-Sleep -Milliseconds 500
                }
            } -ArgumentList $healthUrl, $Port | Out-Null
        }
        & $config.python @nativeArgs
        exit $LASTEXITCODE
    }
    $argv=@('-m','scripts.s1.run_kernel','--map',$Map,'--port',"$Port",'--out',$out)
    if ($Profile) {$argv+=@('--profile',$Profile)}
    if ($Policy) {$argv+=@('--policy',$Policy)}
    if ($Action -eq 'headless') {$argv+=@('--headless',"$Ticks")} else {$argv+=@('--active-file',$active)}
    & $config.python @argv
    exit $LASTEXITCODE
} finally {Pop-Location}
