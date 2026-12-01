@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem 1) 优先用环境变量 ELYSIA_PY 指定的解释器
rem 2) 其次用 PATH 里的 pythonw（需要带 tkinter）
rem 3) 最后回落到 GPT-SoVITS 自带的 runtime
if defined ELYSIA_PY (
    start "" "%ELYSIA_PY%" "%~dp0app.pyw"
    exit /b
)

where pythonw >nul 2>nul
if not errorlevel 1 (
    start "" pythonw "%~dp0app.pyw"
    exit /b
)

if exist "E:\gs\v2pro\runtime\pythonw.exe" (
    start "" "E:\gs\v2pro\runtime\pythonw.exe" "%~dp0app.pyw"
    exit /b
)

echo 找不到 pythonw。
echo 装个 Python 3.9+（勾选 tkinter），或设一个环境变量 ELYSIA_PY 指向 pythonw.exe。
pause
