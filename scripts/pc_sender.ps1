param(
    [ValidateSet('Start','Stop','Install','Uninstall','Status')][string]$Action='Status',
    [int]$Fps=240,
    [string]$NanoHost='192.168.55.1',
    [string]$Monitor='auto',
    # Registration target; the same rule as pc_client.ps1 applies here.
    [string]$DeployRoot=(Join-Path $env:LOCALAPPDATA 'DisplayLink')
)
$ErrorActionPreference='Stop'
$taskRoot=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$taskName='DisplayStream'
# Names retired from earlier deployments. Install removes them so a machine
# never carries both an old registration and the current one.
$legacyTaskNames=@('Jetson-Native640-Sender')
$portablePythonw=Join-Path $taskRoot 'python/pythonw.exe'
$venvPythonw=Join-Path $taskRoot 'build/tools/pc-capture-venv/Scripts/pythonw.exe'
$pythonw=if(Test-Path -LiteralPath $portablePythonw){$portablePythonw}else{$venvPythonw}
# Modules the sender imports from its own directory; the native filter resolves
# relative to that directory's parent.
$senderScripts=@('pc_capture.py','pc_dxgi.py','pc_codec.py','pc_protocol.py',
                 'pc_geometry.py','pc_resize.py','pc_visual_radar.py','pc_doctor.py')
function Stop-TasksAndWait {
    param([string[]]$Names)
    foreach($name in $Names){
        if(Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue){
            Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        }
    }
    for($attempt=0;$attempt -lt 25;$attempt++){
        $stillRunning=$false
        foreach($name in $Names){
            $t=Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
            if($t -and $t.State -eq 'Running'){$stillRunning=$true;break}
        }
        if(-not $stillRunning){break}
        Start-Sleep -Milliseconds 200
    }
}
function Copy-WithRetry {
    param([string]$Source,[string]$Destination)
    for($attempt=0;$attempt -lt 20;$attempt++){
        try {Copy-Item -LiteralPath $Source -Destination $Destination -Force;return}
        catch {if($attempt -eq 19){throw};Start-Sleep -Milliseconds 250}
    }
}
function Resolve-DeployRoot {
    param([string]$Root)
    New-Item -ItemType Directory -Force -Path (Join-Path $Root 'scripts') | Out-Null
    foreach($name in $senderScripts){
        $source=Join-Path $taskRoot "scripts/$name"
        if(Test-Path -LiteralPath $source){
            Copy-WithRetry -Source $source -Destination (Join-Path $Root "scripts/$name")
        }
    }
    $filterSource=Join-Path $taskRoot 'build/pc-input/pc_filter.dll'
    if(Test-Path -LiteralPath $filterSource){
        New-Item -ItemType Directory -Force -Path (Join-Path $Root 'build/pc-input') | Out-Null
        Copy-WithRetry -Source $filterSource -Destination (Join-Path $Root 'build/pc-input/pc_filter.dll')
    }
    $portable=Join-Path $taskRoot 'python'
    if(Test-Path -LiteralPath $portable){
        $dstPython=Join-Path $Root 'python'
        if([IO.Path]::GetFullPath($portable) -ne [IO.Path]::GetFullPath($dstPython)){
            if(Test-Path -LiteralPath $dstPython){
                for($attempt=0;$attempt -lt 20;$attempt++){
                    try {Remove-Item -LiteralPath $dstPython -Recurse -Force;break}
                    catch {if($attempt -eq 19){throw};Start-Sleep -Milliseconds 250}
                }
            }
            Copy-Item -LiteralPath $portable -Destination $dstPython -Recurse -Force
        }
    }
    return $Root
}
switch($Action){
    'Install' {
        if(!(Test-Path -LiteralPath $pythonw)){throw 'Create build/tools/pc-capture-venv and install scripts/requirements-pc.txt first, or run scripts/pc_client.ps1 -Action Install.'}
        Stop-TasksAndWait -Names (@($taskName) + $legacyTaskNames)
        foreach($legacy in $legacyTaskNames){
            if(Get-ScheduledTask -TaskName $legacy -ErrorAction SilentlyContinue){
                Unregister-ScheduledTask -TaskName $legacy -Confirm:$false
            }
        }
        $compiler=Get-Command g++.exe -ErrorAction SilentlyContinue
        if($compiler -and (Test-Path -LiteralPath "$taskRoot/src/io/pc_filter.cpp")){
            New-Item -ItemType Directory -Force -Path "$taskRoot/build/pc-input" | Out-Null
            $filterBuild=Join-Path $taskRoot 'build/pc-input/pc_filter-build.dll'
            $filterDll=Join-Path $taskRoot 'build/pc-input/pc_filter.dll'
            & $compiler.Source -O3 -std=c++17 -shared -static-libgcc -static-libstdc++ "-I$taskRoot/src" "$taskRoot/scripts/test/pc_filter_dll.cpp" "$taskRoot/src/io/pc_filter.cpp" -o $filterBuild
            if($LASTEXITCODE -ne 0){throw 'Native filter build failed'}
            Copy-WithRetry -Source $filterBuild -Destination $filterDll
        }
        $root=Resolve-DeployRoot $DeployRoot
        $deployPythonw=Join-Path $root 'python/pythonw.exe'
        $exe=if(Test-Path -LiteralPath $deployPythonw){$deployPythonw}else{$pythonw}
        if($exe -ne $deployPythonw){Write-Warning "No portable runtime under $root; the task points into $taskRoot. Install from the portable bundle to keep the registered paths neutral."}
        $taskAction=New-ScheduledTaskAction -Execute $exe -Argument "-E -s `"$root/scripts/pc_capture.py`" --fps $Fps --host $NanoHost --monitor $Monitor" -WorkingDirectory $root
        $trigger=New-ScheduledTaskTrigger -AtLogOn -User ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name)
        $principal=New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
        # A visible registration with the ordinary lifetime a desktop helper
        # needs: no hidden flag, a finite retry count, an explicit unlimited run
        # time so the stream survives longer than the 72-hour default.
        $settings=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 10 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
        Register-ScheduledTask -TaskName $taskName -Action $taskAction -Trigger $trigger -Principal $principal -Settings $settings -Description 'Foreground display stream to the private link endpoint' -Force | Out-Null
        Start-ScheduledTask -TaskName $taskName
    }
    'Start' {Start-ScheduledTask -TaskName $taskName}
    'Stop' {Stop-ScheduledTask -TaskName $taskName}
    'Uninstall' {
        $allTasks=@($taskName) + $legacyTaskNames
        Stop-TasksAndWait -Names $allTasks
        foreach($name in $allTasks){
            if(Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue){
                Unregister-ScheduledTask -TaskName $name -Confirm:$false
            }
        }
    }
    'Status' {Get-ScheduledTask -TaskName $taskName | Select-Object TaskName,State;Get-ScheduledTaskInfo -TaskName $taskName | Select-Object LastRunTime,LastTaskResult;Get-Content -LiteralPath "$DeployRoot/build/pc-input/sender-status.json" -TotalCount 12}
}
