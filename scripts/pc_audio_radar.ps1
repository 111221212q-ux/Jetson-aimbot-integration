param([ValidateSet('Build','Start','Stop','Status')][string]$Action='Status')
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$build = Join-Path $root 'build/pc-audio-radar'
$exe = Join-Path $build 'pc_audio_radar.exe'
$log = Join-Path $build 'capture-error.log'
$running = Get-Process -Name pc_audio_radar -ErrorAction SilentlyContinue |
    Where-Object Path -EQ $exe

switch ($Action) {
    'Build' {
        if ($running) { throw 'Stop the audio radar before building.' }
        $compiler = Get-Command g++.exe
        New-Item -ItemType Directory -Force -Path $build | Out-Null
        $source = Join-Path $PSScriptRoot 'pc_audio_radar.cpp'
        & $compiler.Source -O2 -std=c++17 -Wall -Wextra -D_WIN32_WINNT=0x0A00 -static -o $exe $source -lole32 -lws2_32
        if ($LASTEXITCODE -ne 0) { throw 'Audio radar build failed.' }
    }
    'Start' {
        if (-not $running) {
            if (-not (Test-Path -LiteralPath $exe)) { throw 'Run Build before Start.' }
            $running = Start-Process -FilePath $exe -WindowStyle Hidden -RedirectStandardError $log -PassThru
        }
        $running | Select-Object Id,ProcessName
    }
    'Stop' {
        if ($running) { $running | Stop-Process }
    }
    'Status' {
        if ($running) { $running | Select-Object Id,ProcessName }
        else { 'Audio radar stopped.' }
        if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Tail 8 }
    }
}
