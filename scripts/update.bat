@echo off
python -m apc.extract_translations --apply
if errorlevel 1 exit /b %errorlevel%
python translate_catalogs.py
if errorlevel 1 exit /b %errorlevel%
