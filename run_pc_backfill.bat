@echo off
rem PC backfill, continuous: started by hand (Task Scheduler task without triggers). Log: output\pc_backfill.log
rem Stops when output\backfill_stop.txt appears, before the next 07:30, or when no dates are left.
cd /d C:\dev\spc_rates
if not exist output mkdir output
set PYTHONIOENCODING=utf-8
set PC_BACKFILL=1
set PC_CONTINUOUS=1
.venv\Scripts\python.exe -u pc_fill.py >> output\pc_backfill.log 2>&1
