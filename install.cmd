@echo off
setlocal
if "%~1"=="" goto usage
if not "%~4"=="" goto usage
if not "%~3"=="" if /i not "%~x3"==".bin" goto usage
python -B -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul
if errorlevel 1 (
    echo Python 3.11 or newer is required.
    pause
    exit /b 1
)
if not "%~3"=="" (
    python -B "%~dp0tools\build.py" --input "%~1" "%~2" --output "%~3"
) else if "%~2"=="" (
    python -B "%~dp0tools\build.py" --input "%~1"
) else (
    python -B "%~dp0tools\build.py" --input "%~1" "%~2"
)
set "result=%errorlevel%"
if "%~3"=="" pause
exit /b %result%

:usage
echo Drag the USA BIN and CUE together, or just one file from the pair, onto install.cmd
echo Or run install.cmd "original.cue" "original.bin" "translated.bin"
pause
exit /b 2
