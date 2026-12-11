@echo off
rem Start PDF For Physicists from source (no console window). Pass a PDF to open it.
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0run_pdfstudio.py" %*
