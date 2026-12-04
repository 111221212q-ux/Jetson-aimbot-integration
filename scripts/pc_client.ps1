param(
    [ValidateSet('Run','Install','Start','Stop','Uninstall','Status','Doctor')][string]$Action = 'Status',
    [int]$Fps = 240,
    [string]$NanoHost = '192.168.55.1',
    [string]$Monitor = 'auto',
    [switch]$WithRadar,
    # Registration target. The scripts are copied here and every path handed to
    # the task service points inside it, so no registered command line or working
    # directory names the source tree.
    [string]$DeployRoot = (Join-Path $env:LOCALAPPDATA 'DisplayLink')
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$taskRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$senderTask = 'DisplayStream'
$radarTask = 'DisplayStatus'
# Names retired from earlier deployments, removed on Install so a machine never
# carries both an old registration and the current one.
$legacyTasks = @('Jetson-Native640-Sender', 'Jetson-Visual-Radar')

function Resolve-ClientPython {
    param([switch]$AllowBootstrap)
    $candidates = @(
        @{
            Py = Join-Path $taskRoot 'python/python.exe'
            Pyw = Join-Path $taskRoot 'python/pythonw.exe'
            Kind = 'portable'
        },
        @{
            Py = Join-Path $taskRoot 'build/tools/pc-capture-venv/Scripts/python.exe'
            Pyw = Join-Path $taskRoot 'build/tools/pc-capture-venv/Scripts/pythonw.exe'
            Kind = 'venv'
        }
    )
    foreach ($c in $candidates) {
        if ((Test-Path -LiteralPath $c.Py) -and (Test-Path -LiteralPath $c.Pyw)) {
            return $c
        }
    }
    if (-not $AllowBootstrap) {
        throw "Python runtime not found. Use the portable bundle from http://$NanoHost`:8765/ or run -Action Install with Python 3.10+ installed."
    }
    $sysPy = Get-Command python.exe -ErrorAction SilentlyContinue
    if (-not $sysPy) {
        $pyLauncher = Get-Command py.exe -ErrorAction SilentlyContinue
        if ($pyLauncher) {
            $venvPath = Join-Path $taskRoot 'build/tools/pc-capture-venv'
            Write-Host "Creating Python virtual environment at $venvPath ..."
            & $pyLauncher.Source -3 -m venv $venvPath
            if ($LASTEXITCODE -ne 0) { throw 'Failed to create virtual environment via py -3.' }
        } else {
            throw "No Python found on this PC. Download the zero-dependency portable client from http://$NanoHost`:8765/ instead."
        }
    } else {
        $venvPath = Join-Path $taskRoot 'build/tools/pc-capture-venv'
        Write-Host "Creating Python virtual environment at $venvPath ..."
        & $sysPy.Source -m venv $venvPath
        if ($LASTEXITCODE -ne 0) { throw 'Failed to create virtual environment.' }
    }
    $venvPy = Join-Path $taskRoot 'build/tools/pc-capture-venv/Scripts/python.exe'
    $venvPyw = Join-Path $taskRoot 'build/tools/pc-capture-venv/Scripts/pythonw.exe'
    $req = Join-Path $taskRoot 'scripts/requirements-pc.txt'
    Write-Host 'Installing PC capture Python dependencies ...'
    & $venvPy -m pip install --upgrade pip | Out-Null
    & $venvPy -m pip install -r $req
    if ($LASTEXITCODE -ne 0) { throw 'pip install failed.' }
    return @{ Py = $venvPy; Pyw = $venvPyw; Kind = 'venv' }
}

function Build-NativeFilterIfPossible {
    $srcFilter = Join-Path $taskRoot 'src/io/pc_filter.cpp'
    $srcDll = Join-Path $taskRoot 'scripts/test/pc_filter_dll.cpp'
    $compiler = Get-Command g++.exe -ErrorAction SilentlyContinue
    if (-not ($compiler -and (Test-Path -LiteralPath $srcFilter) -and (Test-Path -LiteralPath $srcDll))) {
        return
    }
    $outDir = Join-Path $taskRoot 'build/pc-input'
    New-Item -ItemType Directory -Force -Path $outDir | Out-Null
    $filterBuild = Join-Path $outDir 'pc_filter-build.dll'
    $filterDll = Join-Path $outDir 'pc_filter.dll'
    & $compiler.Source -O3 -std=c++17 -shared -static-libgcc -static-libstdc++ "-I$taskRoot/src" $srcDll $srcFilter -o $filterBuild
    if ($LASTEXITCODE -ne 0) { throw 'Native filter build failed.' }
    $existingTask = Get-ScheduledTask -TaskName $senderTask -ErrorAction SilentlyContinue
    if ($existingTask) { Stop-ScheduledTask -TaskName $senderTask -ErrorAction SilentlyContinue }
    try {
        for ($attempt = 0; $attempt -lt 20; $attempt++) {
            try { Copy-Item -LiteralPath $filterBuild -Destination $filterDll -Force; break }
            catch { if ($attempt -eq 19) { throw }; Start-Sleep -Milliseconds 250 }
        }
    } catch {
        if ($existingTask) { Start-ScheduledTask -TaskName $senderTask -ErrorAction SilentlyContinue }
        throw
    }
}

# The sender imports these modules from its own directory; the native filter is
# resolved relative to that directory's parent.
$senderScripts = @('pc_capture.py','pc_dxgi.py','pc_codec.py','pc_protocol.py',
                   'pc_geometry.py','pc_resize.py','pc_visual_radar.py','pc_doctor.py')

function Resolve-DeployRoot {
    param([string]$Root)
    New-Item -ItemType Directory -Force -Path (Join-Path $Root 'scripts') | Out-Null
    foreach ($name in $senderScripts) {
        $source = Join-Path $taskRoot "scripts/$name"
        if (Test-Path -LiteralPath $source) {
            Copy-Item -LiteralPath $source -Destination (Join-Path $Root "scripts/$name") -Force
        }
    }
    $filterSource = Join-Path $taskRoot 'build/pc-input/pc_filter.dll'
    if (Test-Path -LiteralPath $filterSource) {
        New-Item -ItemType Directory -Force -Path (Join-Path $Root 'build/pc-input') | Out-Null
        Copy-Item -LiteralPath $filterSource -Destination (Join-Path $Root 'build/pc-input/pc_filter.dll') -Force
    }
    # A portable bundle carries its own runtime, which is copied with it; a
    # development virtual environment stays where it is and is used in place.
    $portable = Join-Path $taskRoot 'python'
    if (Test-Path -LiteralPath $portable) {
        Copy-Item -LiteralPath $portable -Destination $Root -Recurse -Force
    }
    return $Root
}

function Register-UserBackgroundTask {
    param([string]$Name, [string]$Exe, [string]$Arguments, [string]$Description, [string]$WorkingDirectory)
    $taskAction = New-ScheduledTaskAction -Execute $Exe -Argument $Arguments -WorkingDirectory $WorkingDirectory
    $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 10 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $Name -Action $taskAction -Trigger $trigger -Principal $principal -Settings $settings -Description $Description -Force | Out-Null
    Start-ScheduledTask -TaskName $Name
}

$env:PYTHONHOME = $null
$env:PYTHONPATH = $null

switch ($Action) {
    'Run' {
        $rt = Resolve-ClientPython -AllowBootstrap
        $captureScript = Join-Path $taskRoot 'scripts/pc_capture.py'
        $radarScript = Join-Path $taskRoot 'scripts/pc_visual_radar.py'
        $doctorScript = Join-Path $taskRoot 'scripts/pc_doctor.py'
        & $rt.Py -E -s $doctorScript --host $NanoHost --brief
        Write-Host ''
        Write-Host "Starting PC capture sender (host=$NanoHost, fps=$Fps, monitor=$Monitor) ..."
        Write-Host "Console: http://$NanoHost`:8765/   Press Ctrl+C or close this window to stop."
        $radarProc = $null
        try {
            if ($WithRadar -and (Test-Path -LiteralPath $radarScript)) {
                $radarProc = Start-Process -FilePath $rt.Pyw -ArgumentList @('-E', '-s', $radarScript, '--host', "$NanoHost`:8765") -WorkingDirectory $taskRoot -PassThru
            }
            & $rt.Py -E -s $captureScript --fps $Fps --host $NanoHost --monitor $Monitor
        } finally {
            if ($radarProc -and -not $radarProc.HasExited) {
                Stop-Process -Id $radarProc.Id -Force -ErrorAction SilentlyContinue
            }
        }
    }
    'Install' {
        $rt = Resolve-ClientPython -AllowBootstrap
        Build-NativeFilterIfPossible
        foreach ($legacy in $legacyTasks) {
            if (Get-ScheduledTask -TaskName $legacy -ErrorAction SilentlyContinue) {
                Stop-ScheduledTask -TaskName $legacy -ErrorAction SilentlyContinue
                Unregister-ScheduledTask -TaskName $legacy -Confirm:$false
            }
        }
        $root = Resolve-DeployRoot $DeployRoot
        $deployPythonw = Join-Path $root 'python/pythonw.exe'
        $exe = if (Test-Path -LiteralPath $deployPythonw) { $deployPythonw } else { $rt.Pyw }
        if ($exe -ne $deployPythonw) {
            Write-Warning "No portable runtime under $root; the task points into $taskRoot. Install from the portable bundle to keep the registered paths neutral."
        }
        $senderArgs = "-E -s `"$root/scripts/pc_capture.py`" --fps $Fps --host $NanoHost --monitor $Monitor"
        Register-UserBackgroundTask -Name $senderTask -Exe $exe -Arguments $senderArgs -WorkingDirectory $root -Description 'Foreground display stream to the private link endpoint'
        if ($WithRadar) {
            $radarArgs = "-E -s `"$root/scripts/pc_visual_radar.py`" --host $NanoHost`:8765"
            Register-UserBackgroundTask -Name $radarTask -Exe $exe -Arguments $radarArgs -WorkingDirectory $root -Description 'Capture and tracking status panel'
        } elseif (Get-ScheduledTask -TaskName $radarTask -ErrorAction SilentlyContinue) {
            Stop-ScheduledTask -TaskName $radarTask -ErrorAction SilentlyContinue
            Unregister-ScheduledTask -TaskName $radarTask -Confirm:$false -ErrorAction SilentlyContinue
        }
        Write-Host "Installed and started background tasks from $root."
        & $rt.Py -E -s (Join-Path $root 'scripts/pc_doctor.py') --host $NanoHost --brief
    }
    'Start' {
        foreach ($name in @($senderTask, $radarTask)) {
            if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
                Start-ScheduledTask -TaskName $name
            }
        }
    }
    'Stop' {
        foreach ($name in @($senderTask, $radarTask)) {
            if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
                Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
            }
        }
    }
    'Uninstall' {
        foreach ($name in @($senderTask, $radarTask)) {
            if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
                Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
                Unregister-ScheduledTask -TaskName $name -Confirm:$false
                Write-Host "Removed scheduled task: $name"
            }
        }
    }
    'Status' {
        foreach ($name in @($senderTask, $radarTask)) {
            $t = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
            if ($t) {
                $t | Select-Object TaskName, State
            } else {
                Write-Host "$name : Not installed"
            }
        }
        $statusFile = Join-Path $DeployRoot 'build/pc-input/sender-status.json'
        if (Test-Path -LiteralPath $statusFile) {
            Get-Content -LiteralPath $statusFile -TotalCount 14
        }
    }
    'Doctor' {
        $rt = Resolve-ClientPython
        & $rt.Py -E -s (Join-Path $taskRoot 'scripts/pc_doctor.py') --host $NanoHost
        exit $LASTEXITCODE
    }
}
