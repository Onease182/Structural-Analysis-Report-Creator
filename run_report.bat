@echo off
rem Structural report (NBC 105:2025): runs main.py with the arguments given.
rem   run_report.bat init-project NAME
rem   run_report.bat extract --project NAME      (open ETABS 19 with the saved model first)
rem   run_report.bat all --project NAME          (inputs, context, build, qa; finished steps are skipped)
setlocal
cd /d "%~dp0"
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found. Install Python 3.12+ and run: python -m pip install -r requirements.txt
    exit /b 1
)
if "%~1"=="" (
    python main.py --help
    exit /b 0
)
python main.py %*
exit /b %errorlevel%
