from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

from ..config import EXCLUDED_DIR_NAMES, ROOT_DIR
from ..models import SnapshotAnalysis


PYTHONIC_ZERO_TEMPLATE = {
    "PY_Assign Multi Targets": 0,
    "PY_Call Star": 0,
    "PY_List Comprehension": 0,
    "PY_Dict Comprehension": 0,
    "PY_Set Comprehension": 0,
    "PY_Truth Value Test": 0,
    "PY_Chain Compare": 0,
    "PY_For Multi Targets": 0,
    "PY_For Else": 0,
}

REFACTORABLE_ZERO_TEMPLATE = {
    "Assign Multi Targets": 0,
    "Call Star": 0,
    "List Comprehension": 0,
    "Dict Comprehension": 0,
    "Set Comprehension": 0,
    "Truth Value Test": 0,
    "Chain Compare": 0,
    "For Multi Targets": 0,
    "For Else": 0,
}

ML_SMELL_NAMES = [
    "Broadcasting Feature Not Used",
    "Chain Indexing",
    "Columns and DataType Not Explicitly Set",
    "DataFrame Conversion API Misused",
    "Deterministic Algorithm Option Not Used",
    "Empty Column Misinitialization",
    "Gradients Not Cleared",
    "Hyperparameters Not Explicitly Set",
    "In-Place APIs Misused",
    "Matrix Multiplication API Misused",
    "Memory Not Freed",
    "Merge API Parameter Not Explicitly Set",
    "NaN Equivalence Comparison Misused",
    "PyTorch Call Method Misused",
    "TensorArray Not Used",
    "Unnecessary Iteration",
]


def _smell_slug(smell_name: str) -> str:
    normalized = re.sub(r"[^a-zA-Z0-9]+", " ", smell_name).strip().lower()
    return " ".join(normalized.split())


ML_SMELL_CANONICAL_BY_SLUG = {_smell_slug(name): name for name in ML_SMELL_NAMES}


def _normalize_smell_name(smell_name: str) -> str:
    normalized = smell_name.replace("_", " ").strip()
    if normalized.lower() == normalized:
        normalized = normalized.title()
    return normalized


def canonicalize_ml_smell_name(smell_name: str) -> str:
    canonical = ML_SMELL_CANONICAL_BY_SLUG.get(_smell_slug(smell_name))
    if canonical:
        return canonical
    return _normalize_smell_name(smell_name)


def _load_pythonic_visitor():
    path = str(ROOT_DIR / "pythonicExtraction")
    if path not in sys.path:
        sys.path.insert(0, path)
    from PythonicVisitor import PythonicVisitor  # type: ignore

    return PythonicVisitor


def _load_refactoring_entrypoint():
    package_root = str(ROOT_DIR / "nonPythonicExtraction" / "RefactoringIdioms-0.0.11")
    if package_root not in sys.path:
        sys.path.insert(0, package_root)
    from RefactoringIdioms.main import get_refactoring  # type: ignore

    return get_refactoring


def _load_smell_ai_inspector():
    smell_ai_root = str(ROOT_DIR / "smell_ai")
    if smell_ai_root not in sys.path:
        sys.path.insert(0, smell_ai_root)
    from components.inspector import Inspector  # type: ignore

    return Inspector


_ML_INSPECTOR: Any | None = None


def iter_python_files(repo_path: Path) -> Iterable[Path]:
    for path in repo_path.rglob("*.py"):
        if any(part in EXCLUDED_DIR_NAMES for part in path.parts):
            continue
        yield path


def _get_smell_ai_inspector():
    global _ML_INSPECTOR
    if _ML_INSPECTOR is not None:
        return _ML_INSPECTOR
    Inspector = _load_smell_ai_inspector()
    smell_ai_root = ROOT_DIR / "smell_ai"
    _ML_INSPECTOR = Inspector(
        output_path=str(ROOT_DIR / "analysis_platform" / "data" / "ml_output"),
        dataframe_dict_path=str(smell_ai_root / "obj_dictionaries" / "dataframes.csv"),
        model_dict_path=str(smell_ai_root / "obj_dictionaries" / "models.csv"),
        tensor_dict_path=str(smell_ai_root / "obj_dictionaries" / "tensors.csv"),
    )
    return _ML_INSPECTOR


def _zero_control_metrics() -> dict[str, int]:
    return {
        "files": 0,
        "loc": 0,
        "nloc": 0,
        "comment_lines": 0,
        "functions": 0,
        "classes": 0,
        "complexity": 0,
    }


def _read_source(file_path: Path) -> str | None:
    try:
        return file_path.read_text(encoding="utf-8")
    except Exception:
        return None


def _analyze_pythonic_source(source: str) -> dict[str, int]:
    PythonicVisitor = _load_pythonic_visitor()
    totals = Counter(PYTHONIC_ZERO_TEMPLATE)
    try:
        tree = ast.parse(source)
    except Exception:
        return dict(totals)
    visitor = PythonicVisitor()
    visitor.visit(tree)
    totals.update(visitor.get_pythonic_metrics())
    return dict(totals)


def _analyze_refactorable_source(source: str, file_path: Path) -> dict[str, int]:
    get_refactoring = _load_refactoring_entrypoint()
    totals = Counter(REFACTORABLE_ZERO_TEMPLATE)
    buffer = io.StringIO()
    try:
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
            findings, _ = get_refactoring("All", source, str(file_path))
    except Exception:
        return dict(totals)
    for finding in findings:
        idiom = getattr(finding, "idiom", None)
        if idiom in totals:
            totals[idiom] += 1
    return dict(totals)


def _analyze_ml_file(file_path: Path) -> dict[str, int]:
    inspector = _get_smell_ai_inspector()
    totals = Counter({name: 0 for name in ML_SMELL_NAMES})
    try:
        result = inspector.inspect(str(file_path))
    except Exception:
        return dict(totals)
    if result.empty:
        return dict(totals)
    for smell_name, count in result["smell_name"].value_counts().items():
        totals[canonicalize_ml_smell_name(str(smell_name))] += int(count)
    return dict(totals)


def _compute_control_metrics_for_source(source: str) -> dict[str, int]:
    metrics = _zero_control_metrics()
    metrics["files"] = 1
    lines = source.splitlines()
    metrics["loc"] = len(lines)
    metrics["comment_lines"] = sum(1 for line in lines if line.strip().startswith("#"))
    metrics["nloc"] = sum(1 for line in lines if line.strip() and not line.strip().startswith("#"))
    try:
        tree = ast.parse(source)
    except Exception:
        return metrics
    metrics["functions"] = sum(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) for node in ast.walk(tree)
    )
    metrics["classes"] = sum(isinstance(node, ast.ClassDef) for node in ast.walk(tree))
    metrics["complexity"] = _compute_file_complexity(tree)
    return metrics


def _analyze_file_bundle(file_path: Path, source: str) -> dict[str, Any]:
    return {
        "pythonic": _analyze_pythonic_source(source),
        "refactorable_pythonic": _analyze_refactorable_source(source, file_path),
        "ml_smells": _analyze_ml_file(file_path),
        "control_metrics": _compute_control_metrics_for_source(source),
    }


def _hash_source(source: str) -> str:
    return hashlib.sha1(source.encode("utf-8", errors="ignore")).hexdigest()


def analyze_pythonic(repo_path: Path) -> dict[str, int]:
    PythonicVisitor = _load_pythonic_visitor()
    totals = Counter(PYTHONIC_ZERO_TEMPLATE)
    for file_path in iter_python_files(repo_path):
        try:
            source = file_path.read_text(encoding="utf-8")
            tree = ast.parse(source)
        except Exception:
            continue
        visitor = PythonicVisitor()
        visitor.visit(tree)
        totals.update(visitor.get_pythonic_metrics())
    return dict(totals)


def analyze_refactorable_pythonic(repo_path: Path) -> dict[str, int]:
    get_refactoring = _load_refactoring_entrypoint()
    totals = Counter(REFACTORABLE_ZERO_TEMPLATE)
    for file_path in iter_python_files(repo_path):
        try:
            source = file_path.read_text(encoding="utf-8")
        except Exception:
            continue
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
                findings, _ = get_refactoring("All", source, str(file_path))
        except Exception:
            continue
        for finding in findings:
            idiom = getattr(finding, "idiom", None)
            if idiom in totals:
                totals[idiom] += 1
    return dict(totals)


def analyze_ml_smells(repo_path: Path) -> dict[str, int]:
    inspector = _get_smell_ai_inspector()
    totals = Counter({name: 0 for name in ML_SMELL_NAMES})
    for file_path in iter_python_files(repo_path):
        try:
            result = inspector.inspect(str(file_path))
        except Exception:
            continue
        if result.empty:
            continue
        for smell_name, count in result["smell_name"].value_counts().items():
            totals[canonicalize_ml_smell_name(str(smell_name))] += int(count)
    return dict(totals)


def _resolve_dpy_binary() -> Path:
    candidates: list[Path] = []
    configured = os.getenv("ANALYSIS_PLATFORM_DPY_BINARY", "").strip()
    if configured:
        candidates.append(Path(configured).expanduser())

    for name in ("DPy", "DPy.exe", "dpy", "dpy.exe"):
        candidates.append(ROOT_DIR / name)
        resolved = shutil.which(name)
        if resolved:
            candidates.append(Path(resolved))

    seen: set[str] = set()
    for candidate in candidates:
        normalized = str(candidate.resolve(strict=False))
        if normalized in seen:
            continue
        seen.add(normalized)
        if candidate.exists() and candidate.is_file():
            return candidate

    searched = ", ".join(seen) if seen else "no candidate paths"
    raise FileNotFoundError(
        "DPy binary not found. Set ANALYSIS_PLATFORM_DPY_BINARY to the executable path if needed. "
        f"Searched: {searched}"
    )


def _prepare_dpy_input_path(repo_path: Path, input_path: Path) -> Path:
    try:
        input_path.symlink_to(repo_path, target_is_directory=True)
        return input_path
    except Exception:
        # Fallback for environments where symlink creation is restricted.
        shutil.copytree(repo_path, input_path, dirs_exist_ok=False)
        return input_path


def analyze_python_specific_smells(repo_path: Path) -> dict[str, int]:
    dpy_binary = _resolve_dpy_binary()

    with tempfile.TemporaryDirectory(prefix="dpy_") as tmpdir:
        temp_root = Path(tmpdir)
        input_dir = _prepare_dpy_input_path(repo_path, temp_root / "repo")
        output_dir = temp_root / "out"
        output_dir.mkdir()
        command = [
            str(dpy_binary),
            "analyze",
            "-i",
            str(input_dir),
            "-o",
            str(output_dir),
            "-f",
            "json",
        ]
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(
                f"DPy exited with code {completed.returncode}: {completed.stderr or completed.stdout}"
            )

        smell_counts: Counter[str] = Counter()
        for pattern in ("*_implementation_smells.json", "*_design_smells.json", "*_arch_smells.json"):
            for json_file in output_dir.glob(pattern):
                try:
                    items = json.loads(json_file.read_text(encoding="utf-8"))
                except Exception as exc:
                    raise RuntimeError(f"Failed to parse DPy output {json_file.name}: {exc}") from exc
                if not isinstance(items, list):
                    continue
                for item in items:
                    smell_name = str(item.get("Smell", "")).strip()
                    if smell_name:
                        smell_counts[smell_name] += 1

        return dict(smell_counts)


def _compute_file_complexity(tree: ast.AST) -> int:
    complexity = 0
    for node in ast.walk(tree):
        if isinstance(
            node,
            (
                ast.If,
                ast.For,
                ast.AsyncFor,
                ast.While,
                ast.IfExp,
                ast.With,
                ast.AsyncWith,
                ast.ExceptHandler,
                ast.Assert,
            ),
        ):
            complexity += 1
        elif isinstance(node, ast.BoolOp):
            complexity += max(len(node.values) - 1, 0)
        elif isinstance(node, ast.comprehension):
            complexity += len(node.ifs)
    return complexity


def compute_control_metrics(repo_path: Path) -> dict[str, int]:
    metrics = {
        "files": 0,
        "loc": 0,
        "nloc": 0,
        "comment_lines": 0,
        "functions": 0,
        "classes": 0,
        "complexity": 0,
    }
    for file_path in iter_python_files(repo_path):
        try:
            source = file_path.read_text(encoding="utf-8")
        except Exception:
            continue
        metrics["files"] += 1
        lines = source.splitlines()
        metrics["loc"] += len(lines)
        metrics["comment_lines"] += sum(1 for line in lines if line.strip().startswith("#"))
        metrics["nloc"] += sum(
            1 for line in lines if line.strip() and not line.strip().startswith("#")
        )
        try:
            tree = ast.parse(source)
        except Exception:
            continue
        metrics["functions"] += sum(
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) for node in ast.walk(tree)
        )
        metrics["classes"] += sum(isinstance(node, ast.ClassDef) for node in ast.walk(tree))
        metrics["complexity"] += _compute_file_complexity(tree)
    return metrics


def analyze_snapshot(
    repo_path: Path,
    file_cache: dict[str, dict[str, Any]] | None = None,
) -> SnapshotAnalysis:
    metadata = {}
    file_cache = file_cache if file_cache is not None else {}

    pythonic_counter = Counter(PYTHONIC_ZERO_TEMPLATE)
    refactorable_counter = Counter(REFACTORABLE_ZERO_TEMPLATE)
    ml_counter = Counter({name: 0 for name in ML_SMELL_NAMES})
    control_metrics = _zero_control_metrics()
    cache_hits = 0
    cache_misses = 0

    for file_path in iter_python_files(repo_path):
        source = _read_source(file_path)
        if source is None:
            continue
        source_hash = _hash_source(source)
        bundle = file_cache.get(source_hash)
        if bundle is None:
            bundle = _analyze_file_bundle(file_path, source)
            file_cache[source_hash] = bundle
            cache_misses += 1
        else:
            cache_hits += 1
        pythonic_counter.update(bundle["pythonic"])
        refactorable_counter.update(bundle["refactorable_pythonic"])
        ml_counter.update(bundle["ml_smells"])
        for key, value in bundle["control_metrics"].items():
            control_metrics[key] += int(value)

    pythonic = dict(pythonic_counter)
    refactorable_pythonic = dict(refactorable_counter)
    ml_smells = dict(ml_counter)
    metadata["pythonic_adapter"] = "ok"
    metadata["refactorable_adapter"] = "ok"
    metadata["ml_smell_adapter"] = "ok"
    metadata["control_metrics_adapter"] = "ok"
    metadata["file_cache_hits"] = cache_hits
    metadata["file_cache_misses"] = cache_misses

    try:
        python_specific_smells = analyze_python_specific_smells(repo_path)
        metadata["dpy_adapter"] = "ok"
    except Exception as exc:
        python_specific_smells = {}
        metadata["dpy_adapter"] = f"skipped: {exc}"

    return SnapshotAnalysis(
        pythonic=pythonic,
        refactorable_pythonic=refactorable_pythonic,
        ml_smells=ml_smells,
        python_specific_smells=python_specific_smells,
        control_metrics=control_metrics,
        metadata=metadata,
    )
