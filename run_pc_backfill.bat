@echo off
rem PC backfill run for Task Scheduler (every 3 hours). Log: output\pc_backfill.log
cd /d C:\dev\spc_rates
if not exist output mkdir output
set PYTHONIOENCODING=utf-8
set PC_BACKFILL=1
.venv\Scripts\python.exe -u pc_fill.py >> output\pc_backfill.log 2>&1
