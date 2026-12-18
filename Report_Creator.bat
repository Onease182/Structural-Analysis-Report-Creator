@echo off
rem Structural report (NBC 105:2025): double-click menu for main.py.
rem Same steps as run_report.bat, chosen from a menu instead of typed arguments.
setlocal EnableDelayedExpansion
cd /d "%~dp0"
title Structural Report Creator (NBC 105:2025)

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found. Install Python 3.12+ and run: python -m pip install -r requirements.txt
    pause
    exit /b 1
)

:menu
cls
echo ==================================================================
echo   Structural Report Creator  -  NBC 105:2025 / IS 456  (ETABS 19)
echo ==================================================================
echo.
echo   1  Test with the sample project      (no ETABS needed)
echo   2  Create a new project
echo   3  Extract ETABS tables              (ETABS 19 open with the saved ULS model)
echo   4  Build report + QA                 (PDF in build\NAME\)
echo   5  Open the input page               (fill project details in the browser)
echo   6  Open a project's build folder
echo   0  Exit
echo.
set "CHOICE="
set /p "CHOICE=Choose 0-6: "
if "%CHOICE%"=="1" goto sample
if "%CHOICE%"=="2" goto newproject
if "%CHOICE%"=="3" goto extract
if "%CHOICE%"=="4" goto build
if "%CHOICE%"=="5" goto frontend
if "%CHOICE%"=="6" goto openbuild
if "%CHOICE%"=="0" exit /b 0
goto menu

:sample
echo.
echo Close Word before continuing: the report is built through Word.
pause
python main.py all --project sample
set "RC=%errorlevel%"
call :result build\sample
goto menu

:newproject
echo.
set "NAME="
set /p "NAME=New project name (letters, digits, _ or -): "
if "%NAME%"=="" goto menu
python main.py init-project "%NAME%"
if not errorlevel 1 (
    echo.
    echo Next: open the model in ETABS 19, save it, then choose 3 ^(Extract^).
    echo Fill projects\%NAME%\ inputs in the workbook or with 5 ^(input page^).
)
pause
goto menu

:extract
call :pickproject || goto menu
echo.
echo ETABS 19 must be open with the saved ULS model of %NAME%.
echo The extraction analyses and SAVES that model, generates the SLS model,
echo opens it in the same ETABS, and opens your ULS model again at the end.
echo Only equivalent static models (no response spectrum cases) are supported.
set "GO="
set /p "GO=Continue? (Y/N): "
if /i not "%GO%"=="Y" goto menu
python main.py extract --project "%NAME%"
pause
goto menu

:build
call :pickproject || goto menu
echo.
echo Close Word before continuing: the report is built through Word.
pause
python main.py all --project "%NAME%"
set "RC=%errorlevel%"
call :result build\%NAME%
goto menu

:frontend
echo.
echo The input page opens in your browser. Close this window's server with Ctrl+C when done.
python -m src.frontend
pause
goto menu

:openbuild
call :pickproject || goto menu
if exist "build\%NAME%" (start "" explorer "build\%NAME%") else (echo No build\%NAME% folder yet. & pause)
goto menu

rem ---------------------------------------------------------------- helpers
:pickproject
echo.
echo Projects:
set "N=0"
for /d %%D in (projects\*) do (
    if exist "%%D\config.yaml" (
        set /a N+=1
        set "P!N!=%%~nxD"
        echo   !N!  %%~nxD
    )
)
if "%N%"=="0" (
    echo   none - choose 2 to create one
    pause
    exit /b 1
)
set "PICK="
set /p "PICK=Project number: "
set "NAME="
if defined PICK set "NAME=!P%PICK%!"
if "%NAME%"=="" (
    echo Not a project number.
    pause
    exit /b 1
)
exit /b 0

:result
echo.
if not "%RC%"=="0" (
    echo [STOPPED] Read the messages above.
) else (
    echo Done. Report PDF, QA report and unresolved.md are in %1\
    set "OPEN="
    set /p "OPEN=Open that folder now? (Y/N): "
    if /i "!OPEN!"=="Y" start "" explorer "%1"
)
pause
exit /b 0
