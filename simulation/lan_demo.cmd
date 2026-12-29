@echo off
setlocal
cd /d "%~dp0.."
if not exist ".runtime\logs" mkdir ".runtime\logs"
if defined AOP_RAG_PYTHON (
  if exist "%AOP_RAG_PYTHON%" (
    start "SicFAN RAG 8790" /min cmd /c "%~dp0rag_service.cmd"
    set "HUB_KNOWLEDGE_RAG_MODE=hybrid"
    set "HUB_KNOWLEDGE_RAG_URL=http://127.0.0.1:8790"
  )
)
echo Starting LAN demo:
echo   console:   http://aop.lan:8765/web/   (admin/alice/bob + demo-password-123)
echo   workspace: http://alice.aop.lan:3181/
echo   log file:  .runtime\logs\lan_demo.log
echo Keep this window open while testing; close it to stop.
server\.venv\Scripts\python.exe simulation\run_demo.py --lan aop.lan --no-browser > ".runtime\logs\lan_demo.log" 2>&1
