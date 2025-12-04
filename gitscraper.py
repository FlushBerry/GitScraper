#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import math
import re
import tarfile
import shutil
import argparse
import subprocess
from urllib.parse import urlparse
from datetime import datetime
from typing import Dict, Any, List, Optional, Tuple

import requests

# =================== Constantes ===================

API = "https://api.github.com"
PER_PAGE = 25
GET_DIR = "GET_GIT"
TOOLS_DIR = "TOOLS"
BIN_DIR = os.path.join(TOOLS_DIR, "bin")
LOG_DIR = "LOG"

# Largeurs FIXES (caractères visibles)
W_ID = 10
W_USER = 20
W_REPO = 28
W_DESC = 64
W_NB = 10
W_DATE = 16
W_UPDATE = 16
W_LOCAL = 5

SEARCH_HIGHLIGHT_UNDERSCORE = True  # surlignage jaune souligné des matches

# =================== Couleurs ===================

class Colors:
    RESET = "\033[0m"
    BOLD  = "\033[1m"
    UNDER = "\033[4m"

    RED   = "\033[31m"
    GREEN = "\033[32m"
    YELLOW= "\033[33m"
    WHITE = "\033[37m"
    GRAY  = "\033[90m"

def enable_windows_ansi():
    try:
        import colorama
        colorama.just_fix_windows_console()
    except Exception:
        pass

enable_windows_ansi()
C = Colors

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
def strip_ansi(s: str) -> str:
    return ANSI_RE.sub("", s)

def color(s: str, col: str) -> str:
    return f"{col}{s}{C.RESET}"

def underline_yellow(s: str) -> str:
    return f"{C.UNDER}{C.YELLOW}{s}{C.RESET}"

# =================== Utils ===================

def human_size(num_bytes: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    size = float(num_bytes)
    for u in units:
        if size < 1024.0: return f"{size:.1f} {u}"
        size /= 1024.0
        # continue loop
    return f"{size:.1f} EB"

def y_or_n(prompt: str) -> bool:
    ans = input(f"{color(prompt, C.WHITE)} {color('[y/N]', C.GRAY)}: ").strip().lower()
    return ans in ("y", "yes", "o", "oui")

def fmt_date(iso_str: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return iso_str

def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def which(cmd: str) -> Optional[str]:
    return shutil.which(cmd)

def run(cmd: List[str] | str, cwd: Optional[str] = None, check: bool = False, shell: bool = False) -> int:
    if shell:
        echo = str(cmd)
        print(color("  $ " + echo, C.GRAY))
        try:
            return subprocess.run(cmd, cwd=cwd, check=check, shell=True).returncode
        except subprocess.CalledProcessError as e:
            print(color(f"  ⚠️ Erreur (code {e.returncode})", C.RED)); return e.returncode
    else:
        echo = " ".join(cmd) if isinstance(cmd, list) else str(cmd)
        print(color("  $ " + echo, C.GRAY))
        try:
            return subprocess.run(cmd, cwd=cwd, check=check).returncode
        except FileNotFoundError:
            if isinstance(cmd, list) and cmd:
                print(color(f"  ⚠️ Commande introuvable: {cmd[0]}", C.YELLOW))
            else:
                print(color("  ⚠️ Commande introuvable", C.YELLOW))
            return 127
        except subprocess.CalledProcessError as e:
            print(color(f"  ⚠️ Erreur (code {e.returncode})", C.RED)); return e.returncode

def ensure_dir(path: str):
    os.makedirs(path, exist_ok=True)

# =================== Logs ===================

def ensure_log_dir():
    ensure_dir(LOG_DIR)

def log_action(tool: str, lines: List[str]):
    ensure_log_dir()
    fn = os.path.join(LOG_DIR, f"LOG_SCAN_{tool}.txt")
    with open(fn, "a", encoding="utf-8") as f:
        f.write(f"[{now_iso()}] --- {tool} ---\n")
        for ln in lines: f.write(ln + "\n")
        f.write("\n")

# =================== Session GitHub ===================

def get_session() -> requests.Session:
    s = requests.Session()
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token: s.headers.update({"Authorization": f"Bearer {token}"})
    s.headers.update({"Accept": "application/vnd.github+json", "User-Agent": "gh-scraper/2.1"})
    return s

def check_rate_limit(resp: requests.Response):
    if resp.status_code == 403:
        try: msg = resp.json().get("message", "")
        except Exception: msg = ""
        if "rate limit" in msg.lower():
            raise RuntimeError("Rate limit exceeded by GitHub API.")
        else:
            raise RuntimeError(f"Forbidden (403): {msg}")
    resp.raise_for_status()

def gh_get(session: requests.Session, url: str, params: Dict[str, Any]=None) -> requests.Response:
    resp = session.get(url, params=params, timeout=30)
    check_rate_limit(resp)
    return resp

# =================== API: Recherche & Listing user/org ===================

def build_search_query(freetext: str, repo: Optional[str], user: Optional[str], org: Optional[str]) -> str:
    parts = []
    if freetext: parts.append(freetext)
    if repo:     parts.append(f"repo:{repo}")
    if user:     parts.append(f"user:{user}")
    if org:      parts.append(f"org:{org}")
    return " ".join(parts) if parts else "stars:>0"

def search_repos(session: requests.Session, query: str, page: int = 1) -> Dict[str, Any]:
    params = {"q": query, "sort": "updated", "order": "desc", "per_page": PER_PAGE, "page": page}
    return gh_get(session, f"{API}/search/repositories", params).json()

def extract_last_page(link_header: str) -> Optional[int]:
    if not link_header: return None
    try:
        for part in link_header.split(","):
            if 'rel="last"' in part:
                s = part.find("page=")
                if s != -1:
                    s += 5
                    e = part.find(">", s)
                    if e == -1: e = len(part)
                    return int(part[s:e])
    except Exception:
        return None
    return None

def whois_login(session: requests.Session, login: str) -> Optional[str]:
    try:
        data = gh_get(session, f"{API}/users/{login}").json()
        t = data.get("type")
        if t in ("User", "Organization"):
            return t
    except Exception:
        return None
    return None

def parse_login_from_input(s: str) -> str:
    s = s.strip().strip("/")
    if s.startswith("http://") or s.startswith("https://"):
        try:
            u = urlparse(s)
            parts = [p for p in u.path.split("/") if p]
            if parts: return parts[0]
        except Exception:
            pass
        return s.rsplit("/", 1)[-1]
    return s

def list_user_or_org_repos(session: requests.Session, login_or_url: str, page: int = 1) -> Tuple[List[Dict[str, Any]], int]:
    login = parse_login_from_input(login_or_url)
    typ = whois_login(session, login) or "User"
    if typ == "Organization":
        base = f"{API}/orgs/{login}/repos"
    else:
        base = f"{API}/users/{login}/repos"

    resp1 = gh_get(session, base, {"per_page": 1, "type": "all", "sort": "updated", "direction": "desc"})
    last = extract_last_page(resp1.headers.get("Link", ""))
    resp = gh_get(session, base, {"per_page": PER_PAGE, "page": page, "type": "all", "sort": "updated", "direction": "desc"})
    items = resp.json() if isinstance(resp.json(), list) else []
    if last:
        total_count = (last * PER_PAGE) if page < last else (last - 1) * PER_PAGE + len(items)
    else:
        total_count = len(items)
    return items, total_count

def get_branch_count(session: requests.Session, owner: str, repo: str) -> int:
    url = f"{API}/repos/{owner}/{repo}/branches"
    resp = gh_get(session, url, {"per_page": 1})
    last = extract_last_page(resp.headers.get("Link", ""))
    if last: return last
    try:
        return len(resp.json())
    except Exception:
        return 0

# =================== Locaux ===================

def repo_local_path(owner: str, name: str) -> str:
    return os.path.join(GET_DIR, f"{owner}__{name}")

def local_exists(owner: str, name: str) -> bool:
    path = repo_local_path(owner, name)
    return os.path.isdir(path) and os.path.isdir(os.path.join(path, ".git"))

def ensure_repos_dir():
    ensure_dir(GET_DIR)

def list_all_local_repos() -> List[Tuple[str, str, str]]:
    """
    Parcourt GET_GIT/ et retourne [(owner, repo, abs_path)] pour tous les dossiers owner__repo avec .git/.
    """
    results: List[Tuple[str, str, str]] = []
    if not os.path.isdir(GET_DIR):
        return results
    for entry in os.listdir(GET_DIR):
        full = os.path.join(GET_DIR, entry)
        if not os.path.isdir(full):
            continue
        if "__" not in entry:
            continue
        owner, repo = entry.split("__", 1)
        if os.path.isdir(os.path.join(full, ".git")):
            results.append((owner, repo, os.path.abspath(full)))
    return results

# =================== Affichage tableau ===================

def normalize_for_match(s: str) -> str:
    return "".join(s.split()).lower()

def cell_matches_query(cell: str, query: str) -> bool:
    if not query: return False
    return normalize_for_match(query) in normalize_for_match(cell)

def pad_trim_plain(s: str, width: int) -> str:
    if len(s) > width: s = s[:max(0, width-1)] + "…"
    return s.ljust(width)

def pad_trim_colored(s: str, width: int) -> str:
    plain = strip_ansi(s)
    if len(plain) > width: plain = plain[:max(0, width-1)] + "…"
    return plain.ljust(width)

def make_table(rows: List[Tuple[int, str, str, str, int, str, str, str]], query_str: str, colorize_out: bool = True) -> str:
    headers = ["ID", "User", "Repo", "Desc.", "Nb Branch", "Date Créa", "Last Update", "Local?"]
    widths  = [W_ID, W_USER, W_REPO, W_DESC, W_NB, W_DATE, W_UPDATE, W_LOCAL]
    total_width = sum(widths) + 3 * len(widths) + 1
    sep_line = "_" * total_width

    def fmt_row(vals, colored=True):
        out = [pad_trim_colored(v, w) if colored else pad_trim_plain(v, w) for v, w in zip(vals, widths)]
        return "|| " + " | ".join(out) + " ||"

    hdr = fmt_row(headers, colored=False)
    if colorize_out: hdr = color(hdr, C.WHITE)

    lines = [sep_line, hdr, "||" + "-" * (total_width - 4) + "||"]

    for r in rows:
        rid, user, repo, desc, branches, created, updated, localyn = r
        id_disp      = color(str(rid), C.YELLOW) if colorize_out else str(rid)  # ID JAUNE
        user_disp    = color(user, C.WHITE) if colorize_out else user
        repo_disp    = color(repo, C.WHITE) if colorize_out else repo
        desc_disp    = color(desc, C.WHITE) if colorize_out else desc
        nb_disp      = color(str(branches), C.WHITE) if colorize_out else str(branches)
        created_disp = color(created, C.WHITE) if colorize_out else created
        updated_disp = color(updated, C.WHITE) if colorize_out else updated
        local_disp   = color("YES", C.GREEN) if (localyn == "YES" and colorize_out) else \
                       color("NO",  C.RED)   if (localyn == "NO"  and colorize_out) else localyn

        if colorize_out and SEARCH_HIGHLIGHT_UNDERSCORE and cell_matches_query(user, query_str):
            user_disp = underline_yellow(strip_ansi(user_disp))
        if colorize_out and SEARCH_HIGHLIGHT_UNDERSCORE and cell_matches_query(repo, query_str):
            repo_disp = underline_yellow(strip_ansi(repo_disp))
        if colorize_out and SEARCH_HIGHLIGHT_UNDERSCORE and cell_matches_query(desc, query_str):
            desc_disp = underline_yellow(strip_ansi(desc_disp))

        lines.append(fmt_row([id_disp, user_disp, repo_disp, desc_disp, nb_disp, created_disp, updated_disp, local_disp], colored=True))

    lines.append(sep_line)
    return "\n".join(lines)

def write_log_table(filename: str, rows: List[Tuple[int, str, str, str, int, str, str, str]]):
    content = make_table(rows, query_str="", colorize_out=False)
    with open(filename, "w", encoding="utf-8") as f: f.write(content + "\n")

# =================== Clonage ===================

def compute_selected_size_kb(items: List[Dict[str, Any]], selected_ids: List[int]) -> int:
    total = 0
    for it in items:
        if it["id"] in selected_ids: total += int(it.get("size", 0))
    return total

def git_clone_selected(items: List[Dict[str, Any]], selected_ids: List[int]):
    ensure_repos_dir()
    to_clone = []
    for it in items:
        if it["id"] not in selected_ids: continue
        owner = it["owner"]["login"]; name = it["name"]
        if local_exists(owner, name):
            print(color(f"• Déjà présent: {owner}/{name} (skip)", C.YELLOW))
        else:
            to_clone.append((owner, name, it["clone_url"]))
    if not to_clone:
        print(color("Rien à cloner: tous les dépôts sélectionnés sont déjà présents.", C.YELLOW)); return
    print(color(f"\nClonage de {len(to_clone)} dépôts dans '{GET_DIR}/' ...\n", C.WHITE))
    for owner, name, url in to_clone:
        dest = repo_local_path(owner, name)
        print(color(f"- git clone {owner}/{name}", C.WHITE))
        run(["git", "clone", "--depth", "1", url, dest])

def git_clone_menu(items: List[Dict[str, Any]]):
    valid_ids = [it["id"] for it in items]
    raw = input(color("IDs à cloner (ex: 123,456) ou 'page' pour les 25 affichés: ", C.WHITE)).strip().lower()
    if raw in ("page",):
        selected = valid_ids
    else:
        selected = []
        for part in raw.replace(" ", "").split(","):
            if not part: continue
            try:
                rid = int(part)
                if rid in valid_ids: selected.append(rid)
                else: print(color(f"  ⚠️ ID {rid} non présent dans la page affichée.", C.YELLOW))
            except ValueError: print(color(f"  ⚠️ Valeur invalide: {part}", C.YELLOW))
    if not selected:
        print(color("Aucun ID sélectionné.", C.YELLOW)); return

    missing_ids = []
    for it in items:
        if it["id"] in selected:
            owner = it["owner"]["login"]; name = it["name"]
            if not local_exists(owner, name): missing_ids.append(it["id"])
    if not missing_ids:
        print(color("Tous les dépôts sélectionnés existent déjà localement.", C.YELLOW)); return

    total_kb = compute_selected_size_kb(items, missing_ids)
    print(color("\nEstimation des tailles à télécharger (approx GitHub 'size') :", C.WHITE))
    for it in items:
        if it["id"] in missing_ids:
            owner = it["owner"]["login"]; name = it["name"]; size_kb = int(it.get("size", 0))
            print(color(f"  - {owner}/{name}: ~{human_size(size_kb * 1024)}", C.WHITE))
    print(color(f"Total estimé à télécharger: ~{human_size(total_kb * 1024)}", C.WHITE))
    if y_or_n("Procéder au clonage ?"): git_clone_selected(items, missing_ids)
    else: print(color("Clonage annulé.", C.YELLOW))

# =================== Sélection cibles pour actions ===================

def ids_to_targets_from_page(ids: List[int], page_items: List[Dict[str, Any]]) -> List[Tuple[str, str, str]]:
    """
    Convertit des IDs présents sur la page en [(owner, repo, abs_path)].
    """
    targets: List[Tuple[str, str, str]] = []
    for it in page_items:
        if it["id"] in ids:
            owner = it["owner"]["login"]; name = it["name"]
            path = os.path.abspath(repo_local_path(owner, name))
            targets.append((owner, name, path))
    return targets

def prompt_targets_for_action(page_items: List[Dict[str, Any]], action_label: str, require_local: bool = True) -> List[Tuple[str, str, str]]:
    """
    Demande: IDs (ex: 123,456), 'page' ou 'all'
    Retourne la liste des cibles [(owner, repo, abs_path)], filtrées localement si require_local=True.
    """
    valid_ids = [it["id"] for it in page_items]
    raw = input(color(f"Cibles pour {action_label} — IDs '123,456', 'page' (25 affichés) ou 'all' (tout GET_GIT): ", C.WHITE)).strip().lower()

    if raw == "all":
        targets = list_all_local_repos()
    elif raw == "page":
        targets = ids_to_targets_from_page(valid_ids, page_items)
    else:
        targets = []
        for part in raw.replace(" ", "").split(","):
            if not part: continue
            try:
                rid = int(part)
                if rid in valid_ids:
                    targets.extend(ids_to_targets_from_page([rid], page_items))
                else:
                    print(color(f"  ⚠️ ID {rid} non présent dans la page affichée.", C.YELLOW))
            except ValueError:
                print(color(f"  ⚠️ Valeur invalide: {part}", C.YELLOW))

    if require_local:
        # filtre par présence locale .git
        filtered = []
        missing: List[Tuple[str, str, str]] = []
        for owner, name, path in targets:
            if os.path.isdir(path) and os.path.isdir(os.path.join(path, ".git")):
                filtered.append((owner, name, path))
            else:
                missing.append((owner, name, path))
        if missing:
            print(color("⚠️ Dépôts non présents localement (utilise [c] pour les cloner) :", C.YELLOW))
            for owner, name, path in missing:
                print(color(f"  - {owner}/{name} -> {path}", C.WHITE))
        return filtered

    return targets

def prompt_targets_for_history(page_items: List[Dict[str, Any]]) -> List[Tuple[str, str]]:
    """
    Histoire: accepte IDs, 'page' ou 'all'.
    'all' = tous les owner/repo présents dans GET_GIT/.
    Retourne [(owner, repo)].
    """
    valid_ids = [it["id"] for it in page_items]
    raw = input(color("Cibles pour Historique — IDs '123,456', 'page' (25 affichés) ou 'all' (tout GET_GIT): ", C.WHITE)).strip().lower()

    pairs: List[Tuple[str, str]] = []
    if raw == "all":
        for owner, repo, _ in list_all_local_repos():
            pairs.append((owner, repo))
    elif raw == "page":
        for it in page_items:
            owner = it["owner"]["login"]; name = it["name"]
            pairs.append((owner, name))
    else:
        for part in raw.replace(" ", "").split(","):
            if not part: continue
            try:
                rid = int(part)
                found = False
                for it in page_items:
                    if it["id"] == rid:
                        pairs.append((it["owner"]["login"], it["name"]))
                        found = True; break
                if not found:
                    print(color(f"  ⚠️ ID {rid} non présent dans la page affichée.", C.YELLOW))
            except ValueError:
                print(color(f"  ⚠️ Valeur invalide: {part}", C.YELLOW))
    # dédupliquer
    return sorted(set(pairs))

# =================== OUTILS ===================

def ensure_bin_dir():
    ensure_dir(BIN_DIR)

# --- Trufflehog (binaire précompilé) ---
TRUFFLEHOG_URL = "https://github.com/trufflesecurity/trufflehog/releases/download/v3.90.8/trufflehog_3.90.8_linux_amd64.tar.gz"
def ensure_trufflehog() -> Dict[str, Any]:
    ensure_bin_dir()
    path_in_path = which("trufflehog")
    if path_in_path: return {"name": "trufflehog", "mode": "binary", "cmd": path_in_path}
    dst_tgz = os.path.join(BIN_DIR, "trufflehog.tar.gz")
    bin_path = os.path.join(BIN_DIR, "trufflehog")
    if not os.path.isfile(bin_path):
        print(color("→ Téléchargement binaire trufflehog (v3.90.8)…", C.WHITE))
        try:
            r = requests.get(TRUFFLEHOG_URL, timeout=60); r.raise_for_status()
            with open(dst_tgz, "wb") as f: f.write(r.content)
            with tarfile.open(dst_tgz, "r:gz") as tf: tf.extractall(BIN_DIR)
            os.chmod(bin_path, 0o755); print(color(f"✓ trufflehog installé: {bin_path}", C.WHITE))
        except Exception as e:
            print(color(f"⚠️ Échec téléchargement/installation trufflehog: {e}", C.RED))
    else: print(color(f"✓ trufflehog déjà installé: {bin_path}", C.WHITE))
    return {"name": "trufflehog", "mode": "binary", "cmd": bin_path if os.path.isfile(bin_path) else None}

def run_trufflehog_on(targets: List[Tuple[str, str, str]], info: Dict[str, Any]):
    """
    Lancer depuis TOOLS/bin :
      cwd   = TOOLS/bin
      cmd   = ./trufflehog filesystem ../../GET_GIT/<owner>__<repo>
    """
    tool = "TRUFFLEHOG"
    print(color("\n=== Trufflehog ===", C.WHITE))
    if info.get("mode") != "binary" or not info.get("cmd"):
        msg = "Trufflehog indisponible."; print(color(f"⚠️ {msg}", C.YELLOW)); log_action(tool, [msg]); return

    bin_cwd = BIN_DIR
    for owner, name, path in targets:
        rel = os.path.relpath(path, start=bin_cwd)  # ex: ../../GET_GIT/<owner>__<repo>
        cmd = ["./trufflehog", "filesystem", rel]
        print(color(f"\n→ Scan {owner}/{name} (cwd={bin_cwd}): {' '.join(cmd)}", C.WHITE))
        rc = run(cmd, cwd=bin_cwd)
        log_action(tool, [f"CWD: {bin_cwd}", f"CMD: {' '.join(cmd)}", f"TGT_ABS: {path}", f"TGT_REL: {rel}", f"RC : {rc}"])

# --- credential-detector : cloner + go run (cwd=TOOLS/credential-detector) ---
def ensure_credential_detector_repo() -> Dict[str, Any]:
    ensure_dir(TOOLS_DIR)
    dst = os.path.join(TOOLS_DIR, "credential-detector")
    if not os.path.isdir(dst):
        print(color("→ Clone credential-detector …", C.WHITE))
        run(["git", "clone", "https://github.com/ynori7/credential-detector", dst])
    else:
        print(color("✓ credential-detector déjà présent.", C.WHITE))
    return {"name": "credential-detector", "cwd": dst}

def run_credential_detector_on(targets: List[Tuple[str, str, str]], info: Dict[str, Any]):
    """
    Lancer depuis TOOLS/credential-detector :
      cwd   = TOOLS/credential-detector
      cmd   = go run main.go --path ../../GET_GIT/<owner>__<repo>
    """
    tool = "CREDENTIAL_DETECTOR"
    print(color("\n=== credential-detector ===", C.WHITE))
    go = which("go")
    if not go:
        msg = "Go introuvable pour 'go run'."; print(color(f"⚠️ {msg}", C.YELLOW)); log_action(tool, [msg]); return
    cwd = info.get("cwd")
    for owner, name, path in targets:
        rel = os.path.relpath(path, start=cwd)
        cmd = [go, "run", "main.go", "--path", rel]
        print(color(f"\n→ Scan {owner}/{name} (cwd={cwd}): {' '.join(cmd)}", C.WHITE))
        rc = run(cmd, cwd=cwd)
        log_action(tool, [f"CWD: {cwd}", f"CMD: {' '.join(cmd)}", f"TGT_ABS: {path}", f"TGT_REL: {rel}", f"RC : {rc}"])

# --- repo-security-scanner (git log -p | ./repo-security-scanner) ---
RSS_TARGZ_NAME = "repo-security-scanner_0.4.1_Linux_X86_64.tar.gz"
RSS_URL = f"https://github.com/techjacker/repo-security-scanner/releases/download/0.4.1/{RSS_TARGZ_NAME}"

def ensure_repo_security_scanner() -> Dict[str, Any]:
    ensure_bin_dir()
    targz_path = os.path.join(BIN_DIR, RSS_TARGZ_NAME)
    if not os.path.isfile(targz_path):
        print(color("→ Téléchargement repo-security-scanner tar.gz (0.4.1)…", C.WHITE))
        try:
            r = requests.get(RSS_URL, timeout=60); r.raise_for_status()
            with open(targz_path, "wb") as f: f.write(r.content)
        except Exception as e:
            print(color(f"⚠️ Téléchargement échoué: {e}", C.RED))
            return {"name": "repo-security-scanner", "targz": None, "bin": None}
    else:
        print(color(f"✓ archive présente: {targz_path}", C.WHITE))
    try:
        with tarfile.open(targz_path, "r:gz") as tf: tf.extractall(BIN_DIR)
    except Exception as e:
        print(color(f"⚠️ Extraction échouée: {e}", C.RED))
    # détecter le binaire
    bin_candidate = None
    for root, _d, files in os.walk(BIN_DIR):
        for fn in files:
            if fn.startswith("repo-security-scanner"):
                bin_candidate = os.path.join(root, fn); break
        if bin_candidate: break
    if not bin_candidate:
        print(color("⚠️ Binaire repo-security-scanner introuvable après extraction.", C.YELLOW))
    else:
        try: os.chmod(bin_candidate, 0o755)
        except Exception: pass
        print(color(f"✓ binaire détecté: {bin_candidate}", C.WHITE))
    return {"name": "repo-security-scanner", "targz": targz_path, "bin": bin_candidate}

def run_repo_security_scanner_on(targets: List[Tuple[str, str, str]], info: Dict[str, Any]):
    tool = "REPO_SECURITY_SCANNER"
    print(color("\n=== repo-security-scanner ===", C.WHITE))
    bin_src = info.get("bin")
    if not bin_src:
        msg = "Binaire repo-security-scanner indisponible."
        print(color(f"⚠️ {msg}", C.YELLOW)); log_action(tool, [msg]); return
    for owner, name, path in targets:
        print(color(f"\n→ Scan {owner}/{name} (git log -p | scanner): {path}", C.WHITE))
        local_bin = os.path.join(path, "repo-security-scanner")
        try:
            shutil.copyfile(bin_src, local_bin); os.chmod(local_bin, 0o755)
            cmd = "git log -p | ./repo-security-scanner"
            rc = run(cmd, cwd=path, shell=True)
            log_action(tool, [f"PWD: {path}", f"CMD: {cmd}", f"RC : {rc}"])
        except Exception as e:
            log_action(tool, [f"ERREUR sur {path}: {e}"]); print(color(f"  ⚠️ {e}", C.RED))
        finally:
            try: os.remove(local_bin)
            except Exception: pass

# --- Gitleaks (binaire précompilé v8.28.0) ---
GITLEAKS_URL = "https://github.com/gitleaks/gitleaks/releases/download/v8.28.0/gitleaks_8.28.0_linux_x64.tar.gz"
def ensure_gitleaks() -> Dict[str, Any]:
    ensure_bin_dir()
    path_in_path = which("gitleaks")
    if path_in_path: return {"name": "gitleaks", "mode": "binary", "cmd": path_in_path}
    dst_tgz = os.path.join(BIN_DIR, "gitleaks.tar.gz")
    bin_path = os.path.join(BIN_DIR, "gitleaks")
    if not os.path.isfile(bin_path):
        print(color("→ Téléchargement binaire gitleaks (v8.28.0)…", C.WHITE))
        try:
            r = requests.get(GITLEAKS_URL, timeout=60); r.raise_for_status()
            with open(dst_tgz, "wb") as f: f.write(r.content)
            with tarfile.open(dst_tgz, "r:gz") as tf: tf.extractall(BIN_DIR)
            os.chmod(bin_path, 0o755); print(color(f"✓ gitleaks installé: {bin_path}", C.WHITE))
        except Exception as e:
            print(color(f"⚠️ Échec téléchargement/installation gitleaks: {e}", C.RED))
    else: print(color(f"✓ gitleaks déjà installé: {bin_path}", C.WHITE))
    return {"name": "gitleaks", "mode": "binary", "cmd": bin_path if os.path.isfile(bin_path) else None}

def run_gitleaks_on(targets: List[Tuple[str, str, str]], info: Dict[str, Any]):
    tool = "GITLEAKS"
    print(color("\n=== Gitleaks ===", C.WHITE))
    if info.get("mode") != "binary" or not info.get("cmd"):
        msg = "gitleaks indisponible."; print(color(f"⚠️ {msg}", C.YELLOW)); log_action(tool, [msg]); return
    for owner, name, path in targets:
        print(color(f"\n→ Scan {owner}/{name}: {path}", C.WHITE))
        cmd = [info["cmd"], "dir", path, "-v"]
        rc = run(cmd)
        log_action(tool, [f"PWD: {os.getcwd()}", f"CMD: {' '.join(cmd)}", f"RC : {rc}", f"TGT: {path}"])

# =================== Emails via extract_emails.py ===================

EXTRACT_SCRIPT_PATH = os.path.join(TOOLS_DIR, "extract_emails.py")
EXTRACT_SCRIPT_CONTENT = r'''import re, os, sys, subprocess, zipfile, tarfile, gzip
from collections import defaultdict

EMAIL_RE = re.compile(rb'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}', re.I)
results = set()

def scan_bytes(b):
    for m in EMAIL_RE.findall(b):
        try:
            results.add(m.decode('utf-8', errors='ignore'))
        except:
            results.add(m.decode('latin-1', errors='ignore'))

def scan_file(path):
    try:
        with open(path,'rb') as f:
            data = f.read()
            scan_bytes(data)
    except Exception as e:
        try:
            if zipfile.is_zipfile(path):
                with zipfile.ZipFile(path,'r') as z:
                    for name in z.namelist():
                        try:
                            scan_bytes(z.read(name))
                        except: pass
            elif tarfile.is_tarfile(path):
                with tarfile.open(path,'r:*') as t:
                    for m in t.getmembers():
                        if m.isfile():
                            f = t.extractfile(m)
                            if f:
                                scan_bytes(f.read())
            elif path.endswith('.gz'):
                with gzip.open(path,'rb') as g:
                    scan_bytes(g.read())
        except Exception:
            pass

def walk_and_scan(root):
    for dirpath, dirs, files in os.walk(root):
        for fname in files:
            full = os.path.join(dirpath,fname)
            try:
                scan_file(full)
            except Exception:
                pass

def scan_git_history(root):
    try:
        p = subprocess.run(['git','-C',root,'log','--all','-p'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120)
        scan_bytes(p.stdout)
    except Exception:
        pass
    try:
        p2 = subprocess.run(['git','-C',root,'log','--all','--pretty=format:%ae%n%an'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
        scan_bytes(p2.stdout)
    except:
        pass

if __name__ == '__main__':
    root = sys.argv[1] if len(sys.argv)>1 else '.'
    walk_and_scan(root)
    scan_git_history(root)
    out = os.path.join(root,'extracted_emails.txt')
    with open(out,'w',encoding='utf-8') as f:
        for e in sorted(results):
            f.write(e + '\n')
    print("Wrote", out, "found", len(results), "unique emails")
'''

def ensure_extract_script():
    ensure_dir(TOOLS_DIR)
    if not os.path.isfile(EXTRACT_SCRIPT_PATH):
        with open(EXTRACT_SCRIPT_PATH, "w", encoding="utf-8") as f:
            f.write(EXTRACT_SCRIPT_CONTENT)
    return EXTRACT_SCRIPT_PATH

def action_emails_on_targets(targets: List[Tuple[str, str, str]]):
    script = ensure_extract_script()
    py = which("python3") or which("python") or "python3"

    ensure_log_dir()
    out_file = os.path.join(LOG_DIR, "MAIL")
    with open(out_file, "w", encoding="utf-8") as OUT:
        for owner, name, path in targets:
            repo_name = f"{owner}/{name}"
            print(color(f"\n→ Extraction emails: {repo_name}", C.WHITE))
            rc = run([py, script, path])
            emails_file = os.path.join(path, "extracted_emails.txt")
            emails = []
            try:
                with open(emails_file, "r", encoding="utf-8", errors="ignore") as f:
                    emails = sorted(set(e.strip() for e in f if e.strip()))
            except Exception:
                pass
            OUT.write(f"###REPO {repo_name} ###\n")
            for e in emails:
                OUT.write(e + "\n")
    print(color(f"✓ Emails écrits → {out_file}", C.WHITE))

# =================== Historique ===================

def fetch_all_pages(session: requests.Session, url: str, per_page: int = 100, limit: int = 10000, params: Dict[str, Any] = None):
    if params is None: params = {}
    page = 1; total = 0
    while True:
        p = params.copy(); p.update({"per_page": per_page, "page": page})
        resp = gh_get(session, url, p); data = resp.json()
        if not isinstance(data, list) or not data: break
        for item in data:
            yield item; total += 1
            if total >= limit: return
        page += 1

def action_history_on_pairs(session: requests.Session, pairs: List[Tuple[str, str]]):
    ensure_log_dir()
    for owner, name in pairs:
        repo_full = f"{owner}/{name}"
        print(color(f"\n→ Récupération historique: {repo_full}", C.WHITE))
        out_path = os.path.join(LOG_DIR, f"HISTORY_{owner}__{name}.txt")
        with open(out_path, "w", encoding="utf-8") as out:
            out.write(f"###REPO {repo_full} ###\n")
            # COMMITS
            commits_url = f"{API}/repos/{owner}/{name}/commits"
            out.write("[COMMITS]\n"); cnt = 0
            for c in fetch_all_pages(session, commits_url, per_page=100, limit=5000):
                sha = (c.get("sha") or "")[:7]
                commit = c.get("commit") or {}
                msg = (commit.get("message") or "").splitlines()[0]
                author = (commit.get("author") or {}).get("name") or (c.get("author") or {}).get("login") or "unknown"
                date = (commit.get("author") or {}).get("date") or ""; date = fmt_date(date) if date else ""
                out.write(f"{date} | {sha} | {author} | {msg}\n"); cnt += 1
            out.write(f"TOTAL_COMMITS={cnt}\n\n")
            # BRANCHES
            out.write("[BRANCHES]\n")
            try:
                for b in fetch_all_pages(session, f"{API}/repos/{owner}/{name}/branches", per_page=100, limit=5000):
                    out.write(str(b.get("name") or "") + "\n")
            except Exception: pass
            out.write("\n")
            # TAGS
            out.write("[TAGS]\n")
            try:
                for t in fetch_all_pages(session, f"{API}/repos/{owner}/{name}/tags", per_page=100, limit=5000):
                    out.write(str(t.get("name") or "") + "\n")
            except Exception: pass
            out.write("\n")
            # RELEASES
            out.write("[RELEASES]\n")
            try:
                for rls in fetch_all_pages(session, f"{API}/repos/{owner}/{name}/releases", per_page=100, limit=5000):
                    out.write(f"{rls.get('tag_name','')} | {rls.get('name','')} | {fmt_date(rls.get('created_at',''))}\n")
            except Exception: pass
            out.write("\n")
            # CONTRIBUTORS
            out.write("[CONTRIBUTORS]\n")
            try:
                for u in fetch_all_pages(session, f"{API}/repos/{owner}/{name}/contributors", per_page=100, limit=5000):
                    out.write(f"{u.get('login','')} | contributions={u.get('contributions',0)}\n")
            except Exception: pass
            out.write("\n")
        print(color(f"✓ Historique écrit → {out_path}", C.WHITE))

# =================== Mapping d’une page -> rows ===================

def page_to_rows(session: requests.Session, items: List[Dict[str, Any]]) -> List[Tuple[int, str, str, str, int, str, str, str]]:
    rows = []
    for it in items:
        repo_id = it["id"]; owner = it["owner"]["login"]; name = it["name"]
        desc = (it.get("description") or "").replace("\n", " ")
        created = fmt_date(it.get("created_at", "")); updated = fmt_date(it.get("updated_at", ""))
        try: branches = get_branch_count(session, owner, name)
        except Exception: branches = -1
        localyn = "YES" if local_exists(owner, name) else "NO"
        rows.append((repo_id, owner, name, desc, branches, created, updated, localyn))
    return rows

# =================== Export complet (recherche) ===================

def export_all_to_log(session: requests.Session, query: str, total_count: int, filename: str):
    cap = min(total_count, 1000)
    print(color(f"\n📄 Export du tableau complet dans '{filename}' (jusqu'à {cap} résultats)...", C.WHITE))
    all_rows: List[Tuple[int, str, str, str, int, str, str, str]] = []; page = 1; fetched = 0
    try:
        while fetched < cap:
            data = search_repos(session, query, page=page); items = data.get("items", [])
            if not items: break
            rows = page_to_rows(session, items); all_rows.extend(rows)
            fetched += len(items); print(color(f"  • Page {page} -> {len(items)} dépôts (total: {fetched}/{cap})", C.GRAY))
            page += 1
    except Exception as e:
        print(color(f"  ⚠️ Arrêt de l'export (partiel) suite à une erreur: {e}", C.RED))

    if all_rows: write_log_table(filename, all_rows); print(color(f"✅ Écrit {len(all_rows)} lignes dans le fichier.", C.WHITE))
    else: print(color("⚠️ Aucun résultat écrit.", C.YELLOW))

# =================== Boucle d’affichage interactive (générique) ===================

def interactive_page_loop(session: requests.Session, items_provider, title_prefix: str, query_for_highlight: str, logfile_name: str, initial_total: int):
    page = 1
    total_count = initial_total
    while True:
        items, total_count = items_provider(page)
        if not items and page > 1:
            print(color("Pas d'autres résultats.", C.YELLOW)); page -= 1; continue

        rows = page_to_rows(session, items)
        max_pages = max(1, math.ceil(total_count / PER_PAGE))
        title = f"{title_prefix} — page {page}/{max_pages} — ~{total_count} dépôts (tri: updated desc)"
        print(color(title, C.WHITE)); print(make_table(rows, query_str=query_for_highlight, colorize_out=True))

        write_log_table(logfile_name, rows)
        print(color(f"(Fichier mis à jour: {logfile_name} — {len(rows)} lignes de la page courante)", C.GRAY))

        def item(short, label):
            print(color(f"  [{short}]", C.YELLOW) + " " + color(label, C.WHITE))

        print(color("\nActions :", C.WHITE))
        item("n",  "Page suivante")
        item("p",  "Page précédente")
        item("c",  "Cloner (IDs séparés par virgule) OU 'page' pour les 25 affichés")
        item("e",  "Exporter TOUT (jusqu’à 1000) vers le fichier log (mode recherche)")
        print(color("  --- Outils & scans ---", C.WHITE))
        item("hist","Historique (IDs / page / all(GET_GIT))")
        item("th", "Trufflehog (IDs / page / all(GET_GIT))")
        item("gl", "Gitleaks (IDs / page / all(GET_GIT))")
        item("cd", "credential-detector (IDs / page / all(GET_GIT))")
        item("rss","repo-security-scanner (IDs / page / all(GET_GIT))")
        item("em", "Extraction emails (IDs / page / all(GET_GIT)) → LOG/MAIL")
        item("q",  "Quitter")

        choice = input(color("Ton choix: ", C.WHITE)).strip().lower()

        if choice == "n":
            page += 1

        elif choice == "p":
            page = max(1, page - 1)

        elif choice == "c":
            git_clone_menu(items)

        elif choice == "e":
            print(color("Astuce: l’export complet n’est dispo que pour la recherche plein texte (API search).", C.GRAY))

        elif choice == "hist":
            pairs = prompt_targets_for_history(items)
            if not pairs:
                print(color("Aucune cible sélectionnée.", C.YELLOW))
            else:
                action_history_on_pairs(session, pairs)

        elif choice in ("th", "gl", "cd", "rss", "em"):
            targets = prompt_targets_for_action(items, action_label=choice.upper(), require_local=True)
            if not targets:
                print(color("Aucune cible locale valide.", C.YELLOW)); continue

            if choice == "th":
                info = ensure_trufflehog();              run_trufflehog_on(targets, info)
            elif choice == "gl":
                info = ensure_gitleaks();                run_gitleaks_on(targets, info)
            elif choice == "cd":
                info = ensure_credential_detector_repo();run_credential_detector_on(targets, info)
            elif choice == "rss":
                info = ensure_repo_security_scanner();   run_repo_security_scanner_on(targets, info)
            elif choice == "em":
                action_emails_on_targets(targets)

        elif choice == "q":
            print(color("Bye!", C.WHITE)); break

        else:
            print(color("Choix invalide.", C.RED))

# =================== main ===================

def main():
    parser = argparse.ArgumentParser(description="Scraper GitHub (repositories) trié par 'recently updated'")
    # Mode RECHERCHE (par défaut)
    parser.add_argument("query", nargs="?", default="", help='Texte de recherche (facultatif, ex: "flask jwt")')
    parser.add_argument("-r", "--repo", help="Filtre repo: owner/name", default=None)
    parser.add_argument("-u", "--user", help="Filtre user: login", default=None)
    parser.add_argument("-o", "--org",  help="Filtre org: organisation", default=None)
    # Mode LISTE USER/ORG
    parser.add_argument("--list-user", help="Lister les dépôts d’un user/org (login ou URL GitHub)", default=None)
    parser.add_argument("--no-export-all-on-start", action="store_true",
                        help="Ne PAS tenter d'exporter tout de suite tous les résultats vers le fichier log.")
    args = parser.parse_args()

    ensure_dir(TOOLS_DIR); ensure_dir(BIN_DIR); ensure_repos_dir(); ensure_log_dir()
    session = get_session()

    # ---- MODE LISTE USER/ORG ----
    if args.list_user:
        login = parse_login_from_input(args.list_user)
        try:
            def provider(page: int):
                items, total = list_user_or_org_repos(session, login, page=page)
                return items, total

            who = whois_login(session, login) or "User/Org"
            title_prefix = f"=== Dépôts de {login} ({who})"
            logfile_name = f"log_tab_user_{login}.txt"

            first_items, first_total = provider(1)
            if not args.no_export_all_on_start:
                print(color("\nℹ️ Conseil: utilise [c] pour cloner et les actions pour scanner.\n", C.GRAY))

            def first_provider(page: int, _cache={"1": (first_items, first_total)}):
                if page == 1 and "1" in _cache:
                    return _cache["1"]
                return provider(page)

            interactive_page_loop(session, first_provider, title_prefix, query_for_highlight=login, logfile_name=logfile_name, initial_total=first_total)
        except Exception as e:
            print(color(f"Erreur lors du listing de {login}: {e}", C.RED))
        return

    # ---- MODE RECHERCHE ----
    query_built = build_search_query(args.query, args.repo, args.user, args.org)
    try:
        first = search_repos(session, query_built, page=1)
    except Exception as e:
        print(color(f"Erreur lors de la recherche: {e}", C.RED)); sys.exit(1)

    total_count = int(first.get("total_count", 0))
    print(color(f"🔎 {total_count} dépôts trouvés (scope: Repositories, tri: Recently Updated).", C.WHITE))
    filename = f"log_tab_{(args.query or 'search').replace(' ', '_')}.txt"

    if not args.no_export_all_on_start:
        print(color("\nℹ️ Utilise le menu [e] pour exporter jusqu’à 1000 résultats dans le fichier log.", C.GRAY))
        print(color("   Conseil: configure GITHUB_TOKEN pour limiter les erreurs de rate limit.\n", C.GRAY))

    def search_provider(page: int):
        data = search_repos(session, query_built, page=page)
        return data.get("items", []), total_count

    interactive_page_loop(session, search_provider, f"=== Résultats '{query_built}'", query_for_highlight=args.query, logfile_name=filename, initial_total=total_count)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(color("\nInterrompu par l’utilisateur.", C.YELLOW))
