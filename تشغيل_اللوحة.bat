@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -m streamlit run dashboard.py
if errorlevel 1 pause
