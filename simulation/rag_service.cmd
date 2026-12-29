@echo off
setlocal
cd /d "%~dp0.."
set "AOP_RAG_PORT=8790"
set "AOP_RAG_HOST=127.0.0.1"
if not exist ".runtime\logs" mkdir ".runtime\logs"
if not defined AOP_RAG_PYTHON (
  echo Set AOP_RAG_PYTHON to the Python executable of the RAG environment ^(see lab\rag\README.md^).
  exit /b 1
)
"%AOP_RAG_PYTHON%" lab\rag\service.py > ".runtime\logs\rag_service.log" 2>&1
