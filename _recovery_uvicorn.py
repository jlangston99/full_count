"""Detached API recovery launcher — survives agents that Stop-Process matching uvicorn CLI."""
import uvicorn

if __name__ == "__main__":
    uvicorn.run("backend.main:app", host="127.0.0.1", port=8000, reload=True, reload_excludes=["_tmp_*.py", "saves/*"])
