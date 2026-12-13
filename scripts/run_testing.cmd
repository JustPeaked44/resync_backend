@echo off
rem Local testing only: unlimited scan credits and the strict scoring rules, on this computer.
rem It listens on 127.0.0.1 so nobody else can reach it. Never use it on a deployed server.
rem A value for the same setting in your .env file wins over the one here.
cd /d "%~dp0.."
set CREDITS_UNLIMITED_FOR_TESTING=true
set SCORING_PROFILES=applicability_v1,evidence_v1,numbers_v2,skim_v1,coverage_v1,understanding_v1,proof_v1,penalty_v1
set VERDICT_CACHE=off
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
echo Resync TESTING server: unlimited credits, strict scoring, http://localhost:8000
"%PY%" -m uvicorn main:app --host 127.0.0.1 --port 8000 %*
