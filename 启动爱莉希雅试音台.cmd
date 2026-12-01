@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

rem 1) 优先用环境变量 ELYSIA_PY 指定的解释器
rem 2) 其次用 PATH 里的 pythonw（需要带 tkinter）
rem 3) 最后从同级 config.json 解析 python_exe 或 gsv_dir\runtime\pythonw.exe
if defined ELYSIA_PY (
    if exist "%ELYSIA_PY%" (
        start "" "%ELYSIA_PY%" "%~dp0app.pyw"
        exit /b
    )
)

where pythonw >nul 2>nul
if not errorlevel 1 (
    start "" pythonw "%~dp0app.pyw"
    exit /b
)

set "CFG_PY="
if exist "%~dp0config.json" (
    for /f "usebackq delims=" %%I in (`powershell -NoProfile -Command "try { $c = Get-Content -Raw -Encoding UTF8 '%~dp0config.json' | ConvertFrom-Json; $cands = @(); if ($c.python_exe) { $p = [Environment]::ExpandEnvironmentVariables($c.python_exe); $cands += ($p -replace 'python\.exe$','pythonw.exe'), $p }; if ($c.gsv_dir) { $d = [Environment]::ExpandEnvironmentVariables($c.gsv_dir); $cands += (Join-Path $d 'runtime\pythonw.exe'), (Join-Path $d 'runtime\python.exe') }; foreach ($x in $cands) { if ($x -and (Test-Path $x)) { Write-Output $x; break } } } catch {}" 2^>nul`) do (
        set "CFG_PY=%%I"
    )
)

if defined CFG_PY (
    start "" "%CFG_PY%" "%~dp0app.pyw"
    exit /b
)

echo 找不到可用的 pythonw 解释器。
echo 请安装 Python 3.9+（勾选 tcl/tk），或在 config.json 中填好 gsv_dir / python_exe，
echo 也可以设置环境变量 ELYSIA_PY 指向 pythonw.exe。
pause
