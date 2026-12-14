@echo off
rem PC fill run for Task Scheduler. Log: output\pc_fill.log
cd /d C:\dev\spc_rates
if not exist output mkdir output
set PYTHONIOENCODING=utf-8
rem Ask KR (Korea Ratings) too, like the GitHub workflows. Without it, KR-rated SPCs got blank series (2026-12-14).
set USE_KR=1
.venv\Scripts\python.exe -u pc_fill.py >> output\pc_fill.log 2>&1
