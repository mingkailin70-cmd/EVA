@echo off
"%~dp0runtime\eva\Scripts\python.exe" "%~dp0launch.py"
if errorlevel 1 pause
