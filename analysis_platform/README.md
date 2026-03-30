# Unified Commit-by-Commit Analysis Platform

This web platform wraps the tools in the replication package behind a single English-language interface.

## What it does

- Uploads a CSV of Python repositories.
- Mines each repository commit by commit.
- Runs:
  - pythonic construct detection from `pythonicExtraction`
  - refactorable pythonic idiom detection from `nonPythonicExtraction`
  - ML-specific smell detection from `smell_ai`
  - control metrics such as `LOC`, `NLOC`, `functions`, `classes`, and `complexity`
- Stores one persistent result per commit in SQLite.
- Supports project-level pause, resume, and cancel.
- Processes multiple projects in parallel with a background scheduler.
- Shows project dashboards with frequencies and commit trends.

## Current integration status

- `pythonicExtraction`: integrated
- `nonPythonicExtraction`: integrated
- `smell_ai`: integrated
- `sonarCloudAnalysis`: not called directly yet; the platform currently computes local control metrics per commit
- `DPy`: integrated; the platform looks for `DPy`, `DPy.exe`, `dpy`, or `dpy.exe`, and you can override the path with `ANALYSIS_PLATFORM_DPY_BINARY`

## Run locally

From the repository root:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r analysis_platform/requirements.txt
python analysis_platform/run_server.py
```

Then open [http://127.0.0.1:8000](http://127.0.0.1:8000).

## Windows quick start

From `cmd.exe` in the repository root:

```bat
analysis_platform\start_windows.bat
```

Manual setup on Windows also works:

```bat
py -m venv .venv
.venv\Scripts\activate
pip install -r analysis_platform\requirements.txt
python analysis_platform\run_server.py
```

The UI folder picker now supports Windows as well as macOS. If `DPy.exe` is stored outside the repository root, set:

```bat
set ANALYSIS_PLATFORM_DPY_BINARY=C:\path\to\DPy.exe
```

before starting the server.

## Performance knobs

The platform now parallelizes both:

- across projects with `ANALYSIS_PLATFORM_MAX_WORKERS`
- within each project across commit chunks with `ANALYSIS_PLATFORM_COMMIT_WORKERS`

By default the values are chosen automatically from the machine CPU count. If you want to tune them manually, set the variables before starting the server.

## CSV format

The upload endpoint accepts a CSV containing one repository per row. Supported repository columns:

- `GitHub Repo`
- `repository`
- `repo`
- `clone_url`
- `html_url`
- `url`
- `name_with_owner`
- `full_name`

Optional branch columns:

- `branch`
- `default_branch`
- `Branch`

## Persistence model

- SQLite database: `analysis_platform/data/analysis.db`
- Uploaded CSVs: `analysis_platform/workspace/uploads/`
- Cloned repositories: `analysis_platform/workspace/repos/`

Each commit result is saved independently, so the platform can recover after shutdowns or power loss and continue from the last stored commit.
