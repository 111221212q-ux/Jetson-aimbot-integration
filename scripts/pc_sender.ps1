param([ValidateSet('Start','Stop','Install','Uninstall','Status')][string]$Action='Status')
$ErrorActionPreference='Stop'
$taskRoot=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$taskName='Jetson-Native640-Sender'
$pythonw=Join-Path $taskRoot 'build/tools/pc-capture-venv/Scripts/pythonw.exe'
switch($Action){
    'Install' {
        if(!(Test-Path -LiteralPath $pythonw)){throw 'Create build/tools/pc-capture-venv and install scripts/requirements-pc.txt first.'}
        $compiler=Get-Command g++.exe -ErrorAction SilentlyContinue
        if($compiler){
            $filterBuild=Join-Path $taskRoot 'build/pc-input/pc_filter-build.dll'
            $filterDll=Join-Path $taskRoot 'build/pc-input/pc_filter.dll'
            & $compiler.Source -O3 -std=c++17 -shared -static-libgcc -static-libstdc++ "-I$taskRoot/src" "$taskRoot/scripts/test/pc_filter_dll.cpp" "$taskRoot/src/io/pc_filter.cpp" -o $filterBuild
            if($LASTEXITCODE -ne 0){throw 'Native filter build failed'}
            $existingTask=Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
            if($existingTask){Stop-ScheduledTask -TaskName $taskName}
            try {
                for($attempt=0;$attempt -lt 20;$attempt++){
                    try {Copy-Item -LiteralPath $filterBuild -Destination $filterDll -Force;break}
                    catch {if($attempt -eq 19){throw};Start-Sleep -Milliseconds 250}
                }
            } catch {
                if($existingTask){Start-ScheduledTask -TaskName $taskName}
                throw
            }
        }
        $taskAction=New-ScheduledTaskAction -Execute $pythonw -Argument "`"$taskRoot/scripts/pc_capture.py`" --game auto --fps 120" -WorkingDirectory $taskRoot
        $trigger=New-ScheduledTaskTrigger -AtLogOn -User ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name)
        $principal=New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
        $settings=New-ScheduledTaskSettingsSet -Hidden -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
        Register-ScheduledTask -TaskName $taskName -Action $taskAction -Trigger $trigger -Principal $principal -Settings $settings -Description 'Native640 lossless foreground game capture to Nano private USB link' -Force | Out-Null
        Start-ScheduledTask -TaskName $taskName
    }
    'Start' {Start-ScheduledTask -TaskName $taskName}
    'Stop' {Stop-ScheduledTask -TaskName $taskName}
    'Uninstall' {Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue;Unregister-ScheduledTask -TaskName $taskName -Confirm:$false}
    'Status' {Get-ScheduledTask -TaskName $taskName | Select-Object TaskName,State;Get-ScheduledTaskInfo -TaskName $taskName | Select-Object LastRunTime,LastTaskResult;Get-Content -LiteralPath "$taskRoot/build/pc-input/sender-status.json" -TotalCount 12}
}
