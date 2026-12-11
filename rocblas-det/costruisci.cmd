@echo off
rem Costruisce il ponte rocblas_det (rocblas.dll) con MSVC.
rem   costruisci.cmd <rocblas.dll originale> <nome dell'originale rinominato> <cartella d'uscita>
rem   La Ruota 2.5  (rocBLAS 5.7):   costruisci.cmd "...\torch\lib\rocblas.dll" rocblas_ruota57 costruzione57
rem   La Ruota 2.15 (rocBLAS 10.1):  costruisci.cmd "...\_rocm_sdk_libraries\bin\rocblas.dll" rocblas_ruota101 costruzione101
rem Variabili: PY = python con torch ROCm e hipRTC (per compilare il kernel gfx906), VCVARS = vcvars64.bat.
setlocal
if "%~3"=="" (echo uso: costruisci.cmd ^<rocblas.dll originale^> ^<nome originale rinominato^> ^<cartella^> & exit /b 1)
if "%PY%"=="" set "PY=python"
if "%VCVARS%"=="" set "VCVARS=C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
cd /d "%~dp0"
call "%VCVARS%" >nul || exit /b 1
"%PY%" genera.py "%~1" %2 || exit /b 1
if not exist "%~3" mkdir "%~3"
lib /nologo /def:%2.def /machine:x64 /out:"%~3\%2.lib" >nul || exit /b 1
cl /nologo /O2 /EHsc /MD /LD /W3 /D_CRT_SECURE_NO_WARNINGS rocblas_det.cpp /Fo:"%~3\\" /Fe:"%~3\rocblas.dll" /link /DEF:rocblas.def "%~3\%2.lib" || exit /b 1
echo COSTRUITA: %~3\rocblas.dll
