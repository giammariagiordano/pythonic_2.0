#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List

import pandas as pd
from dotenv import load_dotenv

# Se lanci questo file fuori da un venv "pulito", potresti vedere il warning LibreSSL di urllib3.
# Non è bloccante per git/subprocess; puoi ignorarlo.

# Colonne idiomi supportate dal tool (mantieni i nomi identici a quelli prodotti in JSON)
IDIOM_COLS = [
    'Assign Multi Targets',
    'Call Star',
    'List Comprehension',
    'Dict Comprehension',
    'Set Comprehension',
    'Truth Value Test',
    'Chain Compare',
    'For Multi Targets',
    'For Else',
]


class RIdiomRunner:
    def __init__(self) -> None:
        # --- Setup percorsi, env e logging ---
        self.script_dir: Path = Path(__file__).resolve().parent
        load_dotenv(dotenv_path=self.script_dir / ".env")

        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] %(message)s",
        )

        repo_path_env = os.getenv("REPO_PATH")
        if not repo_path_env:
            raise RuntimeError(
                "Variabile d'ambiente REPO_PATH mancante. "
                "Definisci REPO_PATH nel file .env accanto allo script o nelle variabili d'ambiente."
            )
        self.base_path: Path = Path(repo_path_env).expanduser().resolve()
        self.base_path.mkdir(parents=True, exist_ok=True)

        # path alla libreria RefactoringIdioms (come nel tuo repo)
        self.ridiom_path: Path = self.script_dir / 'RefactoringIdioms-0.0.11' / 'RefactoringIdioms'
        self.main_py: Path = self.ridiom_path / "main.py"
        if not self.main_py.is_file():
            raise FileNotFoundError(
                f"main.py non trovato in {self.main_py}. Verifica il path di RefactoringIdioms."
            )

        # --- Caricamento dataset da path fisso ---
        # Usa direttamente il CSV di input richiesto
        self.out_csv: Path = Path("/Users/broke31/Downloads/results.csv").expanduser().resolve()
        self.dataset_dir: Path = self.out_csv.parent  # solo per riferimento

        if not self.out_csv.is_file():
            raise FileNotFoundError(f"File CSV non trovato: {self.out_csv}")

        try:
            self.df = pd.read_csv(self.out_csv)
        except Exception as e:
            raise RuntimeError(f"Impossibile leggere il CSV {self.out_csv}: {e}")

        # Verifica colonna fondamentale
        if 'GitHub Repo' not in self.df.columns:
            raise RuntimeError(
                "Il CSV deve contenere la colonna 'GitHub Repo' (con valori tipo 'owner/repo' o URL https://github.com/... .git)."
            )

        # Normalizza eventuali valori 'owner/repo' in URL completi .git
        def _to_url(x: str) -> str:
            x = str(x).strip().strip('/')
            if x.startswith("http"):
                return x if x.endswith(".git") else f"{x}.git"
            return f"https://github.com/{x}.git"

        self.df['GitHub Repo'] = self.df['GitHub Repo'].apply(_to_url)

        # Assicurati che le colonne degli idiomi esistano
        for col in IDIOM_COLS:
            if col not in self.df.columns:
                self.df[col] = 0

        # Salva subito lo stato "sanificato"
        self._save_progress()

    # ----------------- Utility -----------------

    def _save_progress(self) -> None:
        self.df.to_csv(self.out_csv, index=False)

    def _already_processed(self, repo_url: str) -> bool:
        mask = self.df['GitHub Repo'] == repo_url
        if not mask.any():
            return False
        # Considera "processato" se almeno un conteggio > 0
        return (self.df.loc[mask, IDIOM_COLS].sum(axis=1) > 0).any()

    @staticmethod
    def _repo_folder_name(repo_url: str) -> str:
        # https://github.com/owner/repo.git -> repo
        tail = repo_url.rstrip('/').split('/')[-1]
        return tail.replace('.git', '')

    def _clone_repo(self, repo_url: str) -> Path:
        repo_name = self._repo_folder_name(repo_url)
        dest = self.base_path / repo_name
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        cmd = ["git", "clone", "--depth", "1", "--quiet", repo_url, str(dest)]
        logging.info("Clonazione repo: %s", repo_url)
        subprocess.run(cmd, check=True, cwd=str(self.base_path))
        return dest

    @staticmethod
    def _list_py_files(root: Path) -> List[Path]:
        # Escludi directory rumorose/larghe
        EXCLUDE_DIRS = {".git", "venv", ".venv", "site-packages", "__pycache__", "build", "dist", "node_modules"}
        files: List[Path] = []
        for p in root.rglob("*.py"):
            # esclude se un pezzo del path è in EXCLUDE_DIRS
            if any(part in EXCLUDE_DIRS for part in p.parts):
                continue
            files.append(p)
        return files

    def _analyze_single_file(self, py_file: Path, out_json: Path) -> None:
        """
        Invoca RefactoringIdioms/main.py sul singolo file Python.
        Scrive il JSON in out_json.
        """
        out_json.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            "python3",
            str(self.main_py),
            "--filepath",
            str(py_file),
            "--output_codepair",
            str(out_json),
        ]
        # Nota: main.py fa open(file_path, 'r') -> richiede un file, NON una directory
        subprocess.run(cmd, check=True, cwd=str(self.ridiom_path))

    @staticmethod
    def _aggregate_json(json_path: Path, counts: Dict[str, int]) -> None:
        if not json_path.is_file():
            return
        try:
            with json_path.open("r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError:
            data = []
        except Exception:
            data = []

        for item in data:
            idiom = item.get("idiom")
            if idiom in counts:
                counts[idiom] += 1

    # ----------------- Run principale -----------------

    def run(self) -> None:
        for repo_url in self.df['GitHub Repo']:
            if self._already_processed(repo_url):
                logging.info("Già processato, salto: %s", repo_url)
                continue

            logging.info("Mining repository: %s", repo_url)
            repo_path: Path = None
            tmp_dir: Path = None
            counts: Dict[str, int] = {c: 0 for c in IDIOM_COLS}

            try:
                # 1) clone
                repo_path = self._clone_repo(repo_url)
                logging.info("Clonato in: %s", repo_path)

                # 2) trova file .py
                py_files = self._list_py_files(repo_path)
                if not py_files:
                    logging.warning("Nessun file .py trovato in %s", repo_path)
                    # aggiorna DF a zero, salva e passa oltre
                    mask = self.df['GitHub Repo'] == repo_url
                    for k, v in counts.items():
                        self.df.loc[mask, k] = v
                    self._save_progress()
                    continue

                # 3) dir temporanea per JSON per-file
                tmp_dir = Path(tempfile.mkdtemp(prefix="ridioms_"))

                # 4) analizza ogni file
                for pyf in py_files:
                    # genera un nome JSON stabile per ogni file (sostituisci separatori con __)
                    rel = pyf.relative_to(repo_path).as_posix()
                    out_file = tmp_dir / (rel.replace("/", "__") + ".json")
                    try:
                        self._analyze_single_file(pyf, out_file)
                        self._aggregate_json(out_file, counts)
                    except subprocess.CalledProcessError as e:
                        # Logga e continua con gli altri file
                        logging.error("Analisi fallita per %s: %s", pyf, getattr(e, 'stderr', ''))
                    except Exception as e:
                        logging.error("Errore su %s: %s", pyf, e)

                # 5) aggiorna DataFrame per il repo
                mask = self.df['GitHub Repo'] == repo_url
                for k, v in counts.items():
                    self.df.loc[mask, k] = v

                # 6) salva progressi
                self._save_progress()

            except subprocess.CalledProcessError as e:
                logging.error("Errore di subprocess: %s", e)
            except Exception as e:
                logging.exception("Errore inatteso su %s: %s", repo_url, e)
            finally:
                # 7) cleanup temporanei e repo clonato
                if tmp_dir and tmp_dir.exists():
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                if repo_path and repo_path.exists():
                    shutil.rmtree(repo_path, ignore_errors=True)


if __name__ == "__main__":
    runner = RIdiomRunner()
    runner.run()