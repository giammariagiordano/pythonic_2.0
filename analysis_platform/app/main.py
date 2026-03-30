from __future__ import annotations

import platform
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from .config import PLATFORM_DIR, UPLOADS_DIR, ensure_directories
from .database import init_db
from .services.runner import (
    AnalysisScheduler,
    aggregate_project_dashboard,
    build_csv_content,
    build_project_observation_table,
    build_run_observation_table,
    cancel_project,
    create_run_from_csv,
    create_run_from_directory,
    delete_project,
    delete_run,
    list_runs_with_projects,
    resume_project,
    set_project_pause,
)


app = FastAPI(title="Code Smell Analytics Platform")
templates = Jinja2Templates(directory=str(PLATFORM_DIR / "app" / "templates"))
app.mount("/static", StaticFiles(directory=str(PLATFORM_DIR / "app" / "static")), name="static")
scheduler = AnalysisScheduler()


class DirectoryAnalysisRequest(BaseModel):
    directory_path: str


def _pick_directory_via_macos() -> str:
    script = 'POSIX path of (choose folder with prompt "Select the folder containing your projects")'
    completed = subprocess.run(
        ["osascript", "-e", script],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        stderr = (completed.stderr or "").strip()
        if "User canceled" in stderr:
            raise RuntimeError("Folder selection was cancelled.")
        raise RuntimeError(stderr or "Could not open the native folder picker.")
    selected = (completed.stdout or "").strip()
    if not selected:
        raise RuntimeError("No folder was selected.")
    return selected


def _pick_directory_via_windows() -> str:
    powershell_binary = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell_binary:
        raise RuntimeError("PowerShell is not available on this machine.")

    script = """
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = 'Select the folder containing your projects'
$dialog.ShowNewFolderButton = $false
if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
    [Console]::Out.Write($dialog.SelectedPath)
    exit 0
}
Write-Error 'Folder selection was cancelled.'
exit 1
""".strip()

    completed = subprocess.run(
        [powershell_binary, "-NoProfile", "-STA", "-Command", script],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        stderr = (completed.stderr or "").strip()
        if "cancelled" in stderr.lower() or "canceled" in stderr.lower():
            raise RuntimeError("Folder selection was cancelled.")
        raise RuntimeError(stderr or "Could not open the Windows folder picker.")
    selected = (completed.stdout or "").strip()
    if not selected:
        raise RuntimeError("No folder was selected.")
    return selected


def _pick_directory_via_tkinter() -> str:
    try:
        import tkinter as tk
        from tkinter import filedialog
    except Exception as exc:
        raise RuntimeError("Tkinter is not available for the fallback folder picker.") from exc

    root = tk.Tk()
    root.withdraw()
    root.update()
    try:
        selected = filedialog.askdirectory(title="Select the folder containing your projects")
    finally:
        root.destroy()
    if not selected:
        raise RuntimeError("Folder selection was cancelled.")
    return selected


def pick_directory_via_system_dialog() -> str:
    system_name = platform.system()
    errors: list[str] = []

    if system_name == "Darwin":
        try:
            return _pick_directory_via_macos()
        except Exception as exc:
            errors.append(str(exc))
    elif system_name == "Windows":
        try:
            return _pick_directory_via_windows()
        except Exception as exc:
            errors.append(str(exc))

    try:
        return _pick_directory_via_tkinter()
    except Exception as exc:
        errors.append(str(exc))

    message = "; ".join(error for error in errors if error) or "No folder picker backend is available."
    raise RuntimeError(f"Could not open a folder picker on {system_name}: {message}")


@app.on_event("startup")
def startup_event() -> None:
    ensure_directories()
    init_db()
    scheduler.start()


@app.on_event("shutdown")
def shutdown_event() -> None:
    scheduler.shutdown()


@app.get("/", response_class=HTMLResponse)
def homepage(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "title": "Commit-by-Commit Code Smell Analytics",
        },
    )


@app.get("/api/runs")
def get_runs() -> JSONResponse:
    return JSONResponse({"runs": list_runs_with_projects()})


@app.get("/api/projects/{project_id}/dashboard")
def get_project_dashboard(project_id: int) -> JSONResponse:
    try:
        dashboard = aggregate_project_dashboard(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse(dashboard)


@app.get("/api/projects/{project_id}/table")
def get_project_table(project_id: int) -> JSONResponse:
    try:
        project, columns, rows = build_project_observation_table(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse({"project": project, "columns": columns, "rows": rows})


@app.get("/api/projects/{project_id}/export.csv")
def export_project_csv(project_id: int) -> Response:
    try:
        project, columns, rows = build_project_observation_table(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    csv_content = build_csv_content(columns, rows)
    filename = f"{project['slug'] or project['name']}_commit_analysis.csv"
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    return Response(content=csv_content, media_type="text/csv", headers=headers)


@app.get("/api/runs/{run_id}/export.csv")
def export_run_csv(run_id: int) -> Response:
    try:
        run, columns, rows = build_run_observation_table(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    csv_content = build_csv_content(columns, rows)
    filename = f"{run['name']}_all_projects_commit_analysis.csv"
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    return Response(content=csv_content, media_type="text/csv", headers=headers)


@app.post("/api/runs/upload")
async def upload_csv(file: UploadFile = File(...)) -> JSONResponse:
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Please upload a CSV file.")

    timestamp = datetime.utcnow().strftime("%Y%m%d%H%M%S")
    destination = UPLOADS_DIR / f"{timestamp}_{Path(file.filename).name}"
    with destination.open("wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    try:
        run_id = create_run_from_csv(destination)
    except Exception as exc:
        if destination.exists():
            destination.unlink()
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return JSONResponse({"run_id": run_id})


@app.post("/api/runs/from-directory")
def create_run_from_local_directory(payload: DirectoryAnalysisRequest) -> JSONResponse:
    try:
        run_id = create_run_from_directory(Path(payload.directory_path))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse({"run_id": run_id})


@app.post("/api/system/pick-directory")
def pick_directory() -> JSONResponse:
    try:
        directory_path = pick_directory_via_system_dialog()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse({"directory_path": directory_path})


@app.post("/api/projects/{project_id}/pause")
def pause_project(project_id: int) -> JSONResponse:
    try:
        set_project_pause(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse({"ok": True})


@app.post("/api/projects/{project_id}/resume")
def unpause_project(project_id: int) -> JSONResponse:
    try:
        resume_project(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse({"ok": True})


@app.post("/api/projects/{project_id}/cancel")
def stop_project(project_id: int) -> JSONResponse:
    try:
        cancel_project(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse({"ok": True})


@app.delete("/api/projects/{project_id}")
def remove_project(project_id: int) -> JSONResponse:
    try:
        delete_project(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse({"ok": True})


@app.delete("/api/runs/{run_id}")
def remove_run(run_id: int) -> JSONResponse:
    try:
        delete_run(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse({"ok": True})
