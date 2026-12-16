@echo off
setlocal
cd /d "%~dp0"
title SLS / ULS drift check - NBC 105:2025 (legacy)
REM LEGACY: kept for the image/SCWB workflow. The report itself is built by
REM   python -m src.build_report --project NAME   (main.py replaces this file in TASKS T12).
REM Case names, Rmu and Omega come from projects\<PROJECT>\config.yaml; tables go to projects\<PROJECT>\.

REM ======================================================================
REM  SETTINGS - edit if needed
REM ======================================================================
set "PY=python"
REM Project folder name under projects\ (needs projects\<PROJECT>\config.yaml)
set "PROJECT=sample"
set "PDIR=projects\%PROJECT%"
set "ULS_DIR=%PDIR%\tables"
set "SLS_DIR=%PDIR%\sls_tables"
REM Folder for the .e2k model files (ULS .e2k you export, generated SLS .e2k). Never cleaned by the scripts.
set "E2K_DIR=%PDIR%\e2k"
set "OUT_IMG=%PDIR%\report\SLS_Drift_Check.jpg"
set "OUT_SCWB=%PDIR%\report\SCWB_Biaxial_Check.docx"
REM Image of the critical-joint hand calculation (X and Y)
set "OUT_SCWB_IMG=%PDIR%\report\SCWB_Critical_Joint_Hand_Calc.jpg"
REM Exact elastic design coefficient C(T)=Z*I*Ch(T) of the ULS model, e.g. 1.0 for Z=0.40, I=1.0, Ch=2.5.
REM Needed when the SHEARCOEFF in the ULS .e2k is rounded to 3 decimals (otherwise the SLS coefficient is slightly wrong).
REM Leave empty to use the e2k value (a WARNING is printed if it looks rounded).
set "CT="
set "CT_ARG="
if not "%CT%"=="" set "CT_ARG=--ct %CT%"
REM Leave HEIGHT empty to take H from the ETABS story data (metres if set)
set "HEIGHT="
if not exist "%PDIR%\config.yaml" (
    echo [ERROR] %PDIR%\config.yaml not found. Copy projects\sample\config.yaml and edit the case names and factors.
    goto :fail
)
REM ======================================================================

%PY% --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found. Install Python or edit PY at the top of this file.
    goto :fail
)

REM ---- Python packages (matplotlib etc.) ----
%PY% -c "import matplotlib, pandas, comtypes, PIL, docx" >nul 2>&1
if errorlevel 1 (
    echo [SETUP] Installing missing Python packages from requirements.txt ...
    %PY% -m pip install -r requirements.txt
    %PY% -c "import matplotlib, pandas, comtypes, PIL, docx" >nul 2>&1
    if errorlevel 1 (
        echo [ERROR] Could not install the packages. Run:  %PY% -m pip install matplotlib pandas pillow comtypes python-docx
        goto :fail
    )
)

for %%F in (etabs_extract_tables.py make_sls_e2k.py etabs_open_sls_model.py etabs_extract_sls_drifts.py generate_sls_drift_report.py scwb_critical_joint.py) do (
    if not exist "%%F" (
        echo [ERROR] Missing script: %%F
        goto :fail
    )
)

echo.
echo ==========================================================
echo  STEP 1 of 5 : ULS extraction
echo ==========================================================
echo  In ETABS, open the model with ULS stiffness
echo  (beams 0.35, columns 0.70 - Table 3-1), SAVE it,
echo  and make sure the ULS cases of %PDIR%\config.yaml exist.
echo.
pause
%PY% etabs_extract_tables.py --project %PROJECT%
if errorlevel 1 (
    echo [ERROR] ULS extraction failed.
    goto :fail
)
if not exist "%ULS_DIR%\31_Joint_Drifts.csv" (
    echo [ERROR] %ULS_DIR%\31_Joint_Drifts.csv was not written. Check the ULS case names in %PDIR%\config.yaml.
    goto :fail
)

echo.
echo ==========================================================
echo  STEP 2 of 5 : Generate the SLS .e2k from the ULS .e2k
echo ==========================================================
if not exist "%SLS_DIR%" mkdir "%SLS_DIR%"
if not exist "%E2K_DIR%" mkdir "%E2K_DIR%"
set "ULS_ARG="
if defined ULS_E2K (
    set "ULS_ARG=--uls "%E2K_DIR%\%ULS_E2K%""
    if not exist "%E2K_DIR%\%ULS_E2K%" (
        echo [ERROR] ULS_E2K is set to "%ULS_E2K%" but "%E2K_DIR%\%ULS_E2K%" does not exist.
        goto :fail
    )
    goto :have_e2k
)
dir /b "%E2K_DIR%\*.e2k" 2>nul | findstr /v /i "_SLS.e2k" >nul
if errorlevel 1 (
    echo [WARN] No ULS .e2k found in "%E2K_DIR%".
    echo  In ETABS, with the ULS model open: File ^> Export ^> ETABS .e2k Text File
    echo  and save it into the "%E2K_DIR%" folder.
    echo.
    pause
    dir /b "%E2K_DIR%\*.e2k" 2>nul | findstr /v /i "_SLS.e2k" >nul
    if errorlevel 1 (
        echo [ERROR] Still no ULS .e2k in "%E2K_DIR%".
        goto :fail
    )
)
:have_e2k
%PY% make_sls_e2k.py --project %PROJECT% --uls-dir "%E2K_DIR%" %ULS_ARG% --sls-dir "%E2K_DIR%" %CT_ARG%
if errorlevel 1 (
    echo [ERROR] SLS .e2k generation failed. Read the messages above.
    goto :fail
)

echo.
echo ==========================================================
echo  STEP 3 of 5 : SLS extraction
echo ==========================================================
echo  Opening the SLS .e2k in ETABS through the API. This replaces the
echo  model now open in ETABS, so the ULS model must already be saved.
echo.
pause
%PY% etabs_open_sls_model.py --project %PROJECT% --sls-dir "%E2K_DIR%"
if errorlevel 2 (
    echo.
    echo [WARN] The SLS file OPENED, but its SLS cases are missing from it.
    echo  Open the *_SLS.e2k and search for the seismic case names; they must match
    echo  cases.uls / cases.sls in %PDIR%\config.yaml. Fix the config, then run this step again.
    echo.
    pause
) else if errorlevel 1 (
    echo.
    echo [WARN] Automatic open failed. Do it by hand in ETABS:
    echo  File ^> Import ^> ETABS .e2k Text File, open the new file in "%E2K_DIR%",
    echo  SAVE it, and make sure the SLS cases of %PDIR%\config.yaml exist.
    echo.
    pause
)
%PY% etabs_extract_sls_drifts.py --project %PROJECT%
if errorlevel 1 (
    echo [WARN] SLS extraction reported problems. Read the messages above.
    choice /M "Continue to report generation anyway"
    if errorlevel 2 goto :fail
)

echo.
echo ==========================================================
echo  STEP 4 of 5 : Generate the images
echo ==========================================================
if not exist "%PDIR%\report" mkdir "%PDIR%\report"

set "ARGS=--project %PROJECT% --output "%OUT_IMG%""
if defined HEIGHT set "ARGS=%ARGS% --height %HEIGHT%"
if exist report_context.json set "ARGS=%ARGS% --context report_context.json"

%PY% generate_sls_drift_report.py %ARGS%
if errorlevel 1 (
    echo [ERROR] Report generation failed.
    goto :fail
)

echo.
echo ==========================================================
echo  STEP 5 of 5 : Biaxial column-beam capacity check (Word + hand-calc JPG)
echo ==========================================================
set "SCWB_ARGS=--project %PROJECT% --out "%OUT_SCWB%" --img "%OUT_SCWB_IMG%""
if defined HEIGHT set "SCWB_ARGS=%SCWB_ARGS% --height %HEIGHT%"
if exist report_context.json set "SCWB_ARGS=%SCWB_ARGS% --context report_context.json"

%PY% scwb_critical_joint.py %SCWB_ARGS%
if errorlevel 1 (
    echo [ERROR] Biaxial check failed. Close the Word file if it is open and read the messages above.
    goto :fail
)

echo.
echo ==========================================================
echo  DONE. Files in the report folder:
echo    SLS_Drift_Check.jpg
echo    Displacement_Drift_Criteria.jpg
echo    Torsional_Irregularity_Check.jpg
echo    CM_CR_Eccentricity.jpg
echo    Column_Reinforcement_Details.jpg
echo    Beam_Reinforcement_Details.jpg
echo    Beam_Layout_Plan.jpg
echo    Column_Layout_Plan.jpg
echo    Beam_Column_Capacity_Biaxial.jpg
echo    SCWB_Biaxial_Check.docx
echo    SCWB_Critical_Joint_Hand_Calc.jpg
echo ==========================================================
start "" "%PDIR%\report"
pause
exit /b 0

:fail
echo.
echo Process stopped.
pause
exit /b 1