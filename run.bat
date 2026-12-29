@echo off
setlocal
cd /d "%~dp0"

echo ============================================
echo   Telugu Voiceover Shorts - Auto Pipeline
echo ============================================
echo.

python check_env.py
if errorlevel 1 (
    echo.
    echo [STOP] Fix the missing items above and try again.
    pause
    exit /b 1
)

echo.
python pipeline.py
echo.
pause
