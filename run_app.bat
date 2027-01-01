@echo off
setlocal
cd /d "%~dp0"
set "COASTAL_PYTHON=%~dp0.venv\Scripts\python.exe"

if not exist "%COASTAL_PYTHON%" (
    echo The project's local Python environment is missing.
    echo Complete the project setup before launching Coastal Fusion.
    echo Expected environment: %COASTAL_PYTHON%
    pause
    exit /b 1
)

if not exist "%~dp0main.py" (
    echo The application entry point main.py is missing.
    echo Run this launcher from the complete project folder.
    pause
    exit /b 1
)

set "PYQTGRAPH_QT_LIB=PySide6"
set "QT_API=pyside6"
set "MPLBACKEND=Agg"
"%COASTAL_PYTHON%" "%~dp0main.py" %*
set "COASTAL_EXIT_CODE=%ERRORLEVEL%"
if not "%COASTAL_EXIT_CODE%"=="0" (
    echo.
    echo Coastal Fusion stopped with error code %COASTAL_EXIT_CODE%.
    echo Review the message above for details.
    pause
)
exit /b %COASTAL_EXIT_CODE%
