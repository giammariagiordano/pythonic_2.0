from pathlib import Path
import pandas as pd
from git import Repo
import lizard

# === CONFIG ===
CSV_PATH = Path("/Users/broke31/Downloads/rp2/30_projects_additional_analysis/github/github.csv")
CLONE_DIR = Path("./_repos")
CLONE_DIR.mkdir(parents=True, exist_ok=True)

# colonne candidate dove può esserci il repo (url o owner/repo)
REPO_COLS = [
    "GitHub Repo","full_name","name_with_owner","repository","repo_full_name","repo",
    "html_url","url","clone_url","ssh_url","git_url"
]
EXCLUDE_DIR_FRAGMENTS = ("/.git/", "/node_modules/", "/dist/", "/build/", "/.venv/", "/venv/", "/.tox/")

def pick_repo_col(df: pd.DataFrame) -> str:
    for c in REPO_COLS:
        if c in df.columns:
            return c
    raise ValueError(f"Nessuna colonna repo trovata. Colonne presenti: {list(df.columns)}")

def to_https_url(val: str) -> tuple[str, str]:
    v = str(val or "").strip()
    if not v:
        return "", ""
    def clean(u: str) -> str:
        return u.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    if v.startswith(("http://","https://")):
        u = clean(v)
        if not u.endswith(".git"):
            u += ".git"
        return u, Path(u).stem
    if v.startswith("git@github.com:"):
        owner_repo = v.split("git@github.com:")[1].split(".git")[0].strip("/")
        return f"https://github.com/{owner_repo}.git", owner_repo.split("/")[-1]
    if "github.com/" in v:
        owner_repo = clean(v).split("github.com/")[1].split(".git")[0].strip("/")
        return f"https://github.com/{owner_repo}.git", owner_repo.split("/")[-1]
    if "/" in v:  # owner/repo
        owner_repo = v.strip().strip("/")
        return f"https://github.com/{owner_repo}.git", owner_repo.split("/")[-1]
    return "", ""

# === MAIN ===
df = pd.read_csv(CSV_PATH)
repo_col = pick_repo_col(df)

# assicurati che la colonna esista (se c'è già, la sovrascriviamo con i nuovi valori)
df["file_complexity"] = pd.NA

for idx, row in df.iterrows():
    url, name = to_https_url(row[repo_col])
    if not url:
        print(f"[{idx}] Nessun URL valido in '{repo_col}' → salto")
        continue

    repo_dir = CLONE_DIR / name
    try:
        if not repo_dir.exists():
            print(f"[{idx}] Clono {url} → {repo_dir}")
            Repo.clone_from(url, repo_dir, depth=1)
        else:
            print(f"[{idx}] Repo già clonato: {name}")
    except Exception as e:
        print(f"[{idx}] Clone fallito per {url}: {e}")
        continue

    # Lizard può restituire un iteratore: cast a list
    try:
        results = list(lizard.analyze([str(repo_dir)]))
    except Exception as e:
        print(f"[{idx}] Analisi fallita per {name}: {e}")
        continue

    total_complexity = 0
    for res in results:
        fname = str(res.filename).replace("\\", "/")
        if any(frag in fname for frag in EXCLUDE_DIR_FRAGMENTS):
            continue
        # file complexity (stile Sonar) = somma CC delle funzioni nel file
        total_complexity += sum(func.cyclomatic_complexity for func in res.function_list)

    df.loc[idx, "file_complexity"] = int(total_complexity)
    print(f"[{idx}] {name}: file_complexity = {int(total_complexity)}")

# salva SULLO STESSO FILE (mantiene tutte le altre colonne intatte)
df.to_csv(CSV_PATH, index=False)
print(f"✔ Aggiornato '{CSV_PATH}' con colonna 'file_complexity'")