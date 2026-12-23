#!/usr/bin/env python3
"""DiskWatch pour Linux — surveillance de l'espace disque et des restes des agents IA.

Portage de la version macOS (Swift) : mêmes relevés, mêmes alertes, mêmes règles
de nettoyage et mêmes garde-fous, plus un suivi des sessions d'agents IA
(Claude Code, Codex, Gemini CLI, Aider, OpenCode…) : pour chacune, l'espace
consommé pendant qu'elle tournait et la croissance de son dossier de travail.

Bibliothèque standard seulement. Notifications via `notify-send`.

    diskwatch daemon                    boucle de surveillance (service systemd)
    diskwatch status                    rapport texte
    diskwatch panel                     tableau de bord graphique
    diskwatch agents [--all]            sessions d'agents actives et récentes
    diskwatch scan                      mesure immédiate des dossiers surveillés
    diskwatch clean [--dry-run] [--urgent] [--json]
    diskwatch config [--path]           affiche les réglages (ou leur chemin)
"""

from __future__ import annotations

import re
import http.client
import socket
from urllib.parse import urlencode
import fcntl
import fnmatch
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

VERSION = "2.2-linux"
HOME = str(Path.home())
UID = os.getuid()

DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "diskwatch"
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "diskwatch"

# ─────────────────────────────────────────────────────────────── Formats ──


def go(b: float) -> float:
    return b / 1_000_000_000


def _num(v: float, d: int) -> str:
    s = f"{v:,.{d}f}".replace(",", " ").replace(".", ",")
    return s


def size(b: int, decimals: int | None = None) -> str:
    v = go(b)
    d = decimals if decimals is not None else (1 if v < 10 else 0)
    return _num(v, d) + " Go"


def nbytes(b: int) -> str:
    if b >= 1_000_000_000:
        return size(b)
    if b >= 1_000_000:
        mo = b / 1_000_000
        return _num(mo, 1 if mo < 10 else 0) + " Mo"
    if b >= 1_000:
        return _num(b / 1_000, 0) + " Ko"
    return f"{b} o"


NOISE_FLOOR = 50_000_000


def delta(b: int) -> str:
    return ("+" if b >= 0 else "−") + size(abs(b), 1 if abs(b) < 10_000_000_000 else 0)


def delta_or_dash(b: int | None) -> str:
    if b is None or abs(b) < NOISE_FLOOR:
        return "—"
    return delta(b)


def rate(bph: float) -> str:
    v = bph / 1_000_000_000
    return ("+" if v >= 0 else "−") + _num(abs(v), 1) + " Go/h"


def percent(r: float) -> str:
    return _num(r * 100, 0) + " %"


def age(t: float) -> str:
    s = time.time() - t
    if s < 90:
        return "à l'instant"
    if s < 3600:
        return f"il y a {int(s / 60)} min"
    if s < 86400:
        return f"il y a {int(s / 3600)} h"
    d = int(s / 86400)
    return "hier" if d == 1 else f"il y a {d} jours"


def duration(s: float) -> str:
    if s < 60:
        return f"{int(s)} s"
    if s < 3600:
        return f"{int(s / 60)} min"
    if s < 48 * 3600:
        h, m = int(s / 3600), int(s % 3600 / 60)
        return f"{h} h {m:02d}" if m else f"{h} h"
    days = int(s / 86400)
    if days < 60:
        return f"{days} j"
    months = round(s / 86400 / 30.44)
    return f"{months} mois" if months < 12 else "plus d'un an"


def expand(p: str) -> str:
    return os.path.expanduser(os.path.expandvars(p))


def abbreviate(p: str) -> str:
    if p == "docker":
        return "Docker (images, conteneurs, cache)"
    return "~" + p[len(HOME):] if p == HOME or p.startswith(HOME + "/") else p


def stamp(t: float | None = None) -> str:
    return datetime.fromtimestamp(t or time.time()).strftime("%d/%m/%Y %H:%M")


# ─────────────────────────────────────────────────────────────── Réglages ──

CLEANUP_RULES = {
    "dockerBuild": ("Cache de construction Docker", False),
    "dockerImages": ("Images Docker sans étiquette", False),
    "pythonCache": ("Téléchargements Python", False),
    "jsCache": ("Caches npm, pnpm et Yarn", False),
    "playwright": ("Navigateurs Playwright orphelins", False),
    "caches": ("Caches de compilation", True),
    "temp": ("Restes temporaires", True),
    "codeIndex": ("Index de code orphelins", True),
    "nodeModules": ("node_modules des projets inactifs", False),
}

# Signatures des agents IA en ligne de commande. On compare le nom de
# l'exécutable — ou, pour un agent lancé par node/python, celui du script.
DEFAULT_AGENTS = {
    "Claude Code": ["claude"],
    "Codex": ["codex"],
    "Gemini CLI": ["gemini"],
    "Aider": ["aider"],
    "OpenCode": ["opencode"],
    "Cursor Agent": ["cursor-agent"],
    "Goose": ["goose"],
    "Qwen Code": ["qwen"],
    "Crush": ["crush"],
    "Amp": ["amp"],
    "Copilot CLI": ["copilot"],
}

DEFAULT_CONFIG: dict = {
    "sampleIntervalMinutes": 5,
    "scanIntervalHours": 6,
    "lowSpaceThresholdsGo": [60, 30, 15, 7],
    "spikeGoPerHour": 5,
    "dailyDropGo": 25,
    "folderGrowthGo": 5,
    "historyRetentionDays": 60,
    "notificationsEnabled": True,
    "watchedPaths": None,  # calculé par default_watched_paths()
    # Nettoyage automatique
    "cleanupEnabled": True,
    "cleanupIntervalHours": 24,
    "cleanupMinAgeHours": 24,
    "dockerBuildDays": 7,
    "dockerImageDays": 30,
    "downloadCacheDays": 14,
    "playwrightDays": 30,
    "cleanOnLowSpace": True,
    "cleanupRules": {k: v[1] for k, v in CLEANUP_RULES.items()},
    "cleanupCachePaths": ["~/.cache/go-build", "~/.cache/staticcheck"],
    "cleanupTempPatterns": [
        "*gocache*", "*go-cache*", "*staticcheck*", "*.test", "jest_dx", "jest_*",
        "node-compile-cache", "go-build*", "eventflow-*", "remotion-webpack-bundle*",
        "cdp-*", "qa-build-*", "verif-*", "mesure-*", "capture-*", "comparaison-*",
        "essai-*", "dbg-*", "playwright-artifacts-*", "playwright_*_profile-*",
        "playwright-transform-cache-*", "puppeteer_dev_chrome_profile-*",
        ".org.chromium.Chromium.*", "pyright-*", "tsx-*", "vite-*",
    ],
    "nodeModulesRoots": ["~/Documents"],
    "nodeModulesIdleDays": 30,
    # Agents IA
    "agentWatchEnabled": True,
    "agentPollSeconds": 30,
    "agentGrowthGo": 2,
    "agentMeasureProjects": True,
    "agentSignatures": DEFAULT_AGENTS,
}


def _xdg_user_dir(kind: str, fallback: str) -> str:
    """Dossier utilisateur localisé : « Téléchargements » sur un bureau français."""
    try:
        out = subprocess.run(["xdg-user-dir", kind], capture_output=True, text=True, timeout=5).stdout.strip()
        if out and out != HOME:
            return abbreviate(out)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return fallback


def default_watched_paths() -> list[str]:
    paths = [_xdg_user_dir("DOCUMENTS", "~/Documents"), _xdg_user_dir("DOWNLOAD", "~/Downloads"),
             "~/.cache", "~/.local/share", "~/.config/Claude", "~/.claude", "~/.codex", "~/.gemini",
             "~/.npm", "~/.cargo", "~/go", "/tmp"]
    # Modèles d'IA locaux : des dizaines de Go qui arrivent d'un coup.
    paths += [p for p in ("~/.ollama", "~/.lmstudio", "~/models", "~/ia-lab", "~/ai") if os.path.isdir(expand(p))]
    # Outils de dev installés dans le home, et Docker (images de CI, cache de build).
    paths += [p for p in ("~/.local/lib", "~/.local/opt", "~/.nuget", "~/.dotnet", "~/snap", "~/.var/app")
              if os.path.isdir(expand(p))]
    if shutil.which("docker") and os.path.isdir("/var/lib/docker"):
        paths.append(DOCKER)
    return list(dict.fromkeys(paths))


def load_config() -> dict:
    path = CONFIG_DIR / "config.json"
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    cfg["watchedPaths"] = default_watched_paths()
    try:
        saved = json.loads(path.read_text())
        for k, v in saved.items():
            if k in ("cleanupRules", "agentSignatures") and isinstance(v, dict):
                cfg[k] = {**cfg[k], **v}  # une règle ajoutée plus tard reste à son défaut
            else:
                cfg[k] = v
    except FileNotFoundError:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    except (OSError, ValueError) as e:
        print(f"config.json illisible ({e}) : réglages par défaut", file=sys.stderr)
    return cfg


def sorted_thresholds(cfg: dict) -> list[float]:
    return sorted(set(cfg["lowSpaceThresholdsGo"]), reverse=True)


# ─────────────────────────────────────────────────────────────── Stockage ──


class Store:
    def __init__(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.history = DATA_DIR / "history.jsonl"
        self.cleanups = DATA_DIR / "cleanups.jsonl"
        self.agents = DATA_DIR / "agents.jsonl"
        self.folders = DATA_DIR / "folders.json"
        self.state = DATA_DIR / "state.json"
        self.live = DATA_DIR / "agents-live.json"

    @staticmethod
    def load_lines(p: Path) -> list[dict]:
        out = []
        try:
            with p.open() as f:
                for line in f:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
        except FileNotFoundError:
            pass
        return out

    @staticmethod
    def append_line(p: Path, obj: dict) -> None:
        with p.open("a") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")

    @staticmethod
    def rewrite_lines(p: Path, objs: list[dict]) -> None:
        tmp = p.with_suffix(p.suffix + ".tmp")
        with tmp.open("w") as f:
            for o in objs:
                f.write(json.dumps(o, ensure_ascii=False) + "\n")
        tmp.replace(p)

    def prune(self, p: Path, days: int) -> list[dict]:
        cutoff = time.time() - days * 86400
        kept = [o for o in self.load_lines(p) if o.get("t", 0) >= cutoff]
        self.rewrite_lines(p, kept)
        return kept

    @staticmethod
    def load_json(p: Path, default):
        try:
            return json.loads(p.read_text())
        except (OSError, ValueError):
            return default

    @staticmethod
    def save_json(p: Path, obj) -> None:
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False))
        tmp.replace(p)


# ───────────────────────────────────────────────────────── Disque, tendance ──


def disk_sample() -> dict | None:
    try:
        st = os.statvfs(HOME)
    except OSError:
        return None
    return {"t": time.time(), "free": st.f_bavail * st.f_frsize, "total": st.f_blocks * st.f_frsize}


def sample_ago(history: list[dict], ago: float) -> dict | None:
    target = time.time() - ago
    tol = max(900, ago * 0.25)
    near = [s for s in history if abs(s["t"] - target) <= tol]
    return min(near, key=lambda s: abs(s["t"] - target)) if near else None


def trend(history: list[dict]) -> dict:
    t: dict = {"free": 0, "total": 0, "d1h": None, "d24h": None, "d7d": None, "rate": None}
    if not history:
        return t
    last = history[-1]
    t["free"], t["total"] = last["free"], last["total"]
    for key, ago_s in (("d1h", 3600), ("d24h", 86400), ("d7d", 604800)):
        s = sample_ago(history, ago_s)
        if s:
            t[key] = last["free"] - s["free"]
    recent = [s for s in history if s["t"] >= time.time() - 3 * 3600]
    if len(recent) >= 3:
        hours = (recent[-1]["t"] - recent[0]["t"]) / 3600
        if hours > 0.2:
            t["rate"] = (recent[-1]["free"] - recent[0]["free"]) / hours
    return t


def time_to_full(t: dict) -> float | None:
    r = t.get("rate")
    if r is None or r >= -100_000_000:
        return None
    secs = t["free"] / -r * 3600
    return secs if secs < 365 * 86400 else None


# ──────────────────────────────────────────────────────── Mesure des dossiers ──


DOCKER = "docker"  # entrée spéciale de watchedPaths : images, conteneurs, volumes, cache de build
_UNITS = {"B": 1, "KB": 10**3, "MB": 10**6, "GB": 10**9, "TB": 10**12}


def measure_docker(timeout: float | None = 60) -> int | None:
    """/var/lib/docker n'est lisible que par root : on demande sa taille au démon Docker."""
    if not shutil.which("docker"):
        return None
    try:
        out = subprocess.run(["docker", "system", "df", "--format", "{{json .}}"],
                             capture_output=True, text=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if out.returncode != 0:
        return None
    total = 0
    for line in out.stdout.splitlines():
        try:
            size = json.loads(line)["Size"].strip().upper()
        except (ValueError, KeyError, AttributeError):
            continue
        num = size.rstrip("BKMGT")
        unit = size[len(num):] or "B"
        try:
            total += int(float(num) * _UNITS.get(unit, 1))
        except ValueError:
            continue
    return total


def measure(path: str, timeout: float | None = None) -> int | None:
    """`du -skx` en basse priorité : -x ne franchit pas les points de montage."""
    if path == DOCKER:
        return measure_docker(timeout or 60)
    if not os.path.exists(path):
        return None
    try:
        out = subprocess.run(
            ["nice", "-n", "10", "ionice", "-c3", "du", "-skx", path],
            capture_output=True, text=True, timeout=timeout,
        ).stdout
    except (subprocess.TimeoutExpired, OSError):
        return None
    for line in reversed(out.splitlines()):
        field0 = line.split("\t", 1)[0].strip()
        if field0.isdigit():
            return int(field0) * 1024
    return None


def scan_folders(paths: list[str]) -> dict[str, int]:
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = pool.map(lambda p: (p, measure(expand(p))), paths)
    return {p: b for p, b in results if b is not None}


def folder_rows(folders: dict) -> list[dict]:
    cur, prev = folders.get("current"), folders.get("previous")
    if not cur:
        return []
    rows = []
    for p, b in cur["sizes"].items():
        d = None
        if prev and p in prev["sizes"]:
            d = b - prev["sizes"][p]
        rows.append({"path": p, "size": b, "delta": d})

    def key(r):
        d = r["delta"]
        return (d if d is not None and d >= NOISE_FLOOR else 0, r["size"])

    return sorted(rows, key=key, reverse=True)


# ───────────────────────────────────────────────────────────── Notifications ──


def notify(cfg: dict, title: str, body: str, urgency: str = "normal") -> None:
    print(f"[{stamp()}] {title} — {body}", flush=True)
    if not cfg.get("notificationsEnabled", True) or not shutil.which("notify-send"):
        return
    try:
        subprocess.run(
            ["notify-send", "--app-name=DiskWatch", "--icon=drive-harddisk",
             f"--urgency={urgency}", title, body],
            timeout=10, capture_output=True,
        )
    except (subprocess.TimeoutExpired, OSError):
        pass


# ─────────────────────────────────────────────────────────── Processus (/proc) ──


def own_pids() -> list[int]:
    pids = []
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                if os.stat(f"/proc/{name}").st_uid == UID:
                    pids.append(int(name))
            except OSError:
                pass
    return pids


def open_paths() -> set[str] | None:
    """Tous les chemins utilisés par nos processus — descripteurs ouverts,
    dossiers courants, fichiers projetés en mémoire — plus leurs ancêtres :
    un dossier dont un fichier est ouvert est lui-même en usage.

    Lu dans /proc plutôt qu'avec lsof : plus rapide, sans risque de blocage sur
    un montage réseau figé. `None` si /proc est illisible : sans cette liste,
    aucune suppression n'est sûre."""
    try:
        pids = own_pids()
    except OSError:
        return None
    if not pids:
        return None
    raw: set[str] = set()
    for pid in pids:
        base = f"/proc/{pid}"
        for link in ("cwd", "root", "exe"):
            try:
                raw.add(os.readlink(f"{base}/{link}"))
            except OSError:
                pass
        try:
            for fd in os.listdir(f"{base}/fd"):
                try:
                    raw.add(os.readlink(f"{base}/fd/{fd}"))
                except OSError:
                    pass
        except OSError:
            pass
        try:
            with open(f"{base}/maps") as f:
                for line in f:
                    i = line.find("/")
                    if i > 0:
                        raw.add(line[i:].rstrip("\n"))
        except OSError:
            pass

    result: set[str] = set()
    for p in raw:
        if not p.startswith("/"):
            continue
        if p.endswith(" (deleted)"):
            p = p[: -len(" (deleted)")]
        p = p.rstrip("/") or "/"
        if p in result:
            continue
        result.add(p)
        while True:
            p = os.path.dirname(p)
            if p in result or p == "/":
                result.add(p)
                break
            result.add(p)
    return result


def is_open(path: str, opened: set[str]) -> bool:
    p = path.rstrip("/")
    if p in opened:
        return True
    real = os.path.realpath(p)
    return real != p and real in opened


# ───────────────────────────────────────────────────────────────── Nettoyage ──

URGENT_CACHE_AGE_H = 3


@dataclass
class Report:
    dry_run: bool
    urgent: bool
    auto: bool
    min_age_h: int
    cache_age_h: int
    date: float = field(default_factory=time.time)
    status: str = "completed"  # completed | cancelled | aborted
    items: list = field(default_factory=list)  # (path, rule, bytes, count)
    kept: list = field(default_factory=list)  # (path, rule, reason, count)
    errors: list = field(default_factory=list)
    by_rule: dict = field(default_factory=dict)
    free_before: int | None = None
    free_after: int | None = None
    duration: float = 0

    def add(self, path: str, rule: str, b: int, count: int = 1) -> None:
        self.items.append((path, rule, b, count))
        self.by_rule[rule] = self.by_rule.get(rule, 0) + b

    def keep(self, path: str, rule: str, reason: str, count: int = 1) -> None:
        self.kept.append((path, rule, reason, count))

    def error(self, msg: str) -> None:
        if len(self.errors) < 100:
            self.errors.append(msg)

    @property
    def total(self) -> int:
        return sum(self.by_rule.values())

    @property
    def count(self) -> int:
        return sum(i[3] for i in self.items)

    def record(self) -> dict:
        return {"t": self.date, "auto": self.auto, "urgent": self.urgent,
                "freed": self.total, "count": self.count, "byRule": self.by_rule}


KEEP_LABEL = {"open": "ouvert", "active": "actif", "projectActive": "projet actif",
              "unverifiable": "non vérifiable"}


def _alloc(st: os.stat_result) -> int:
    return st.st_blocks * 512


def _inspect(path: str, cutoff: float):
    """('idle', octets) | ('active',) | ('gone',). Un lien n'est jamais suivi."""
    try:
        st = os.lstat(path)
    except OSError:
        return ("gone",)
    if st.st_mtime > cutoff:
        return ("active",)
    if not stat.S_ISDIR(st.st_mode):
        return ("idle", _alloc(st))
    total = 0
    for root, dirs, files in os.walk(path, onerror=lambda e: None):
        for n in dirs + files:
            try:
                s = os.lstat(os.path.join(root, n))
            except OSError:
                continue
            if s.st_mtime > cutoff:
                return ("active",)
            if stat.S_ISREG(s.st_mode):
                total += _alloc(s)
    return ("idle", total)


def _remove(path: str, rep: Report) -> str:
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.unlink(path)
        return "removed"
    except FileNotFoundError:
        return "gone"
    except OSError as e:
        if not os.path.lexists(path):
            return "gone"
        rep.error(f"{abbreviate(path)} : {e.strerror}")
        return "failed"


def is_safe_cache_root(p: str) -> bool:
    if not p.startswith(HOME + "/"):
        return False
    parts = p[len(HOME) + 1:].split("/")
    if len(parts) < 2 or ".." in parts:
        return False
    # ~/.cache ou ~/.local/share en entier : non.
    return not (parts[0] in (".local", ".config") and len(parts) < 3)


def is_valid_pattern(p: str) -> bool:
    return "/" not in p and len([c for c in p if c not in "*?[]"]) >= 3


def temp_roots() -> list[str]:
    cands = ["/tmp", "/var/tmp", os.environ.get("TMPDIR", "")]
    seen, roots = set(), []
    for c in cands:
        c = c.rstrip("/")
        if not c or c in ("/", HOME):
            continue
        real = os.path.realpath(c)
        if real in seen or not os.path.isdir(real):
            continue
        seen.add(real)
        roots.append(c)
    return roots


class ProjectResolver:
    """Retrouve le projet d'une base codebase-memory-mcp à partir de son nom
    (chemin absolu, « / » remplacé par « - »), en parcourant le disque."""

    REMOVABLE = ("/media", "/mnt", "/run/media")

    def __init__(self) -> None:
        self.cache: dict[str, list | None] = {}

    @staticmethod
    def norm(s: str) -> str:
        out, last_dash = [], True
        for ch in s.lower():
            if ch.isascii() and (ch.isalnum() or ch in "_."):
                out.append(ch)
                last_dash = False
            elif not last_dash:
                out.append("-")
                last_dash = True
        return "".join(out).rstrip("-")

    def entries(self, d: str):
        if d not in self.cache:
            try:
                names = os.listdir(d)
                self.cache[d] = [
                    (n, {self.norm(n), self.norm(unicodedata.normalize("NFKD", n)
                                                  .encode("ascii", "ignore").decode())})
                    for n in names
                ]
            except OSError:
                self.cache[d] = None
        return self.cache[d]

    def resolve(self, encoded: str) -> str:
        toks = [t for t in encoded.split("-") if t]
        return self._resolve("/", toks) if toks else "unknown"

    def _resolve(self, d: str, toks: list[str]) -> str:
        ents = self.entries(d)
        if ents is None:
            return "unknown"
        unknown = False
        for k in range(1, len(toks) + 1):
            target = self.norm("-".join(toks[:k]))
            if not target:
                continue
            for name, keys in ents:
                if target not in keys:
                    continue
                if k == len(toks):
                    return "exists"
                child = (d if d != "/" else "") + "/" + name
                if not os.path.isdir(child):
                    continue
                r = self._resolve(child, toks[k:])
                if r == "exists":
                    return "exists"
                if r == "unknown":
                    unknown = True
        if d in self.REMOVABLE or d.startswith("/run/media/"):
            unknown = True
        return "unknown" if unknown else "absent"


class LocalDocker(http.client.HTTPConnection):
    """Le moteur local uniquement, même si DOCKER_HOST désigne une autre machine."""
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect("/var/run/docker.sock")


def docker_request(path, filters=None):
    method = "GET"
    if filters is not None:
        method = "POST"
        path += "?" + urlencode({"filters": json.dumps(filters)})
    conn = LocalDocker("localhost", timeout=120)
    try:
        conn.request(method, "/v1.48/" + path)
        response = conn.getresponse()
        data = json.load(response)
        if response.status != 200:
            raise OSError(data.get("message", response.reason))
        return data
    finally:
        conn.close()


def cache_days(cfg, key):
    value = cfg.get(key)
    if type(value) is not int or not 1 <= value <= 3650:
        raise ValueError(f"{key} doit être un nombre entier de jours (1 à 3650)")
    return value


def docker_cleanup(cfg, rep, cancelled):
    if not os.path.exists("/var/run/docker.sock"):
        return
    try:
        stats = docker_request("system/df?type=build-cache&type=image")
        for rule, key, endpoint in (
            ("dockerBuild", "dockerBuildDays", "build/prune"),
            ("dockerImages", "dockerImageDays", "images/prune"),
        ):
            if cancelled.is_set() or not cfg["cleanupRules"].get(rule):
                continue
            days = cache_days(cfg, key)
            cutoff = time.time() - days * 86400
            filters = {"until": [f"{days * 24}h"]}
            if rule == "dockerBuild":
                candidates = [
                    entry["Size"] for entry in stats.get("BuildCache") or []
                    if not entry["InUse"] and not entry["Shared"]
                    and entry["Type"] not in ("internal", "frontend")
                    and datetime.fromisoformat(entry.get("LastUsedAt") or entry["CreatedAt"]).timestamp() < cutoff
                ]
            else:
                filters["dangling"] = ["true"]
                candidates = [
                    max(0, image["Size"] - image["SharedSize"])
                    for image in stats.get("Images") or []
                    if not image["RepoTags"] and image["Containers"] == 0
                    and image["Created"] < cutoff and image["SharedSize"] >= 0
                ]
            if not candidates or cancelled.is_set():
                continue
            if rep.dry_run:
                amount, count = sum(candidates), len(candidates)
            else:
                # Le moteur revérifie les références au moment du nettoyage.
                result = docker_request(endpoint, filters)
                amount = result["SpaceReclaimed"]
                count = len(result.get("CachesDeleted" if rule == "dockerBuild" else "ImagesDeleted") or [])
            if amount or count:
                rep.add(CLEANUP_RULES[rule][0], rule, amount, max(1, count))
    except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        rep.error(f"Docker : {exc}")


# Uniquement des données de téléchargement régénérables. Les archives uv,
# le store pnpm et les environnements peuvent être liés aux projets.
DOWNLOADS = {
    "pythonCache": [".cache/pip/http", ".cache/pip/http-v2", ".cache/pip/wheels",
                    ".cache/uv/simple-v[0-9]*"],
    "jsCache": [".npm/_cacache/content-v2", ".npm/_logs", ".cache/pnpm/metadata*",
                ".cache/yarn/v6"],
}


def cache_tool_active(rule):
    tools = {
        "pythonCache": ("pip", "uv", "uvx", "poetry", "pipenv"),
        "jsCache": ("npm", "npx", "yarn", "pnpm", "corepack"),
        "playwright": ("playwright", "npm", "npx", "pnpm", "yarn"),
    }
    for pid in own_pids():
        try:
            args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[:5]
        except FileNotFoundError:
            continue
        for arg in args:
            name = os.path.basename(os.fsdecode(arg))
            command = name.split(" ", 1)[0].removesuffix(".js").removesuffix("-cli")
            if command in tools[rule] or (rule == "pythonCache" and re.fullmatch(r"pip[0-9.]+", command)):
                return True
    return False


def cache_busy(root, opened):
    return root.is_symlink() or root.resolve() != root or root.is_mount() or is_open(str(root), opened)


def clean_downloads(rule, cutoff, opened, rep, cancelled):
    for pattern in DOWNLOADS[rule]:
        for root in Path(HOME).glob(pattern):
            if not root.is_dir() or cache_busy(root, opened):
                rep.keep(str(root), rule, "open")
                continue
            amount = count = 0
            for directory, dirs, files, fd in os.fwalk(root, follow_symlinks=False):
                if cancelled.is_set():
                    return
                if directory != str(root) and os.path.ismount(directory):
                    dirs.clear()
                    continue
                if ".git" in dirs + files or "pyvenv.cfg" in files or "pyproject.toml" in files:
                    dirs.clear()
                    continue
                for name in files:
                    if root.name == "v6":
                        if name != ".yarn-tarball.tgz":
                            continue
                    elif name.startswith(".") or name.endswith((".lock", ".partial")):
                        continue
                    try:
                        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                        if (not stat.S_ISREG(info.st_mode) or info.st_uid != UID or info.st_nlink != 1
                                or max(info.st_mtime, info.st_atime, info.st_ctime) >= cutoff):
                            continue
                        if not rep.dry_run:
                            os.unlink(name, dir_fd=fd)
                        amount += _alloc(info)
                        count += 1
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        rep.error(f"{directory}/{name} : {exc}")
            if count:
                rep.add(str(root), rule, amount, count)


def playwright_cleanup(cutoff, opened, rep, cancelled):
    root = Path(HOME) / ".cache/ms-playwright"
    if not root.is_dir() or cache_busy(root, opened):
        return
    # Une installation sans registre exploitable est conservée intégralement.
    revisions = set()
    if not (root / ".links").is_dir():
        rep.keep(str(root), "playwright", "unverifiable")
        return
    for link in (root / ".links").iterdir():
        package = Path(link.read_text().strip())
        if not package.is_absolute():
            raise ValueError("chemin Playwright invalide")
        try:
            package.stat()
        except FileNotFoundError:
            continue
        manifest = json.loads((package / "browsers.json").read_text())
        for browser in manifest["browsers"]:
            revisions.add(str(browser["revision"]))
            revisions.update(map(str, browser.get("revisionOverrides", {}).values()))
    if not revisions:
        rep.keep(str(root), "playwright", "unverifiable")
        return
    for folder in root.iterdir():
        if cancelled.is_set():
            return
        engine, _, revision = folder.name.rpartition("-")
        if (engine not in ("chromium", "chromium_headless_shell", "firefox", "webkit", "ffmpeg")
                or not revision.isdigit() or revision in revisions or cache_busy(folder, opened)
                or not (folder / "INSTALLATION_COMPLETE").is_file()):
            continue
        if any((folder / marker).exists() for marker in (".git", "pyvenv.cfg", "package.json")):
            continue
        state = _inspect(str(folder), cutoff)
        if state[0] == "idle" and (rep.dry_run or _remove(str(folder), rep) == "removed"):
            rep.add(str(folder), "playwright", state[1])


class Cleaner:
    def __init__(self) -> None:
        self.cancelled = threading.Event()

    def run(self, cfg: dict, urgent: bool, dry_run: bool, auto: bool = False) -> Report:
        started = time.time()
        min_age = max(1, int(cfg["cleanupMinAgeHours"]))
        rep = Report(dry_run, urgent, auto, min_age,
                     min(min_age, URGENT_CACHE_AGE_H) if urgent else min_age)
        s = disk_sample()
        rep.free_before = s["free"] if s else None

        def finish(status: str) -> Report:
            rep.status = status
            rep.items.sort(key=lambda i: i[2], reverse=True)
            s2 = disk_sample()
            rep.free_after = s2["free"] if s2 else None
            rep.duration = time.time() - started
            return rep

        rules = [r for r in CLEANUP_RULES if cfg["cleanupRules"].get(r, CLEANUP_RULES[r][1])]
        if not rules:
            return finish("completed")
        opened = open_paths()
        if opened is None:
            rep.error("/proc illisible : impossible de savoir quels fichiers sont ouverts, rien n'est supprimé")
            return finish("aborted")

        min_age_s, cache_age_s = min_age * 3600, rep.cache_age_h * 3600
        if "dockerBuild" in rules or "dockerImages" in rules:
            docker_cleanup(cfg, rep, self.cancelled)
            opened = open_paths()
            if opened is None:
                rep.error("Impossible de vérifier les fichiers ouverts après Docker")
                return finish("cancelled")
        for rule in rules:
            if self.cancelled.is_set():
                break
            if rule in DOWNLOADS or rule == "playwright":
                try:
                    if cache_tool_active(rule):
                        rep.keep(CLEANUP_RULES[rule][0], rule, "active")
                        continue
                    if rule == "playwright":
                        cutoff = started - cache_days(cfg, "playwrightDays") * 86400
                        playwright_cleanup(cutoff, opened, rep, self.cancelled)
                    else:
                        cutoff = started - cache_days(cfg, "downloadCacheDays") * 86400
                        clean_downloads(rule, cutoff, opened, rep, self.cancelled)
                except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
                    rep.error(f"{CLEANUP_RULES[rule][0]} : {exc}")
            elif rule == "caches":
                self._caches(cfg, rep, opened, started - cache_age_s)
            elif rule == "temp":
                self._temp(cfg, rep, opened, started - min_age_s)
            elif rule == "codeIndex":
                self._code_index(rep, opened, started - min_age_s)
            elif rule == "nodeModules":
                self._node_modules(cfg, rep, opened, started, started - min_age_s)
        return finish("cancelled" if self.cancelled.is_set() else "completed")

    # Règle 1 — caches de compilation : fichiers inutilisés, un par un.
    def _caches(self, cfg, rep: Report, opened, cutoff) -> None:
        for raw in cfg["cleanupCachePaths"]:
            p = os.path.normpath(expand(raw))
            if not is_safe_cache_root(p) or os.path.realpath(p) != p:
                rep.error(f"Cache ignoré, trop large ou hors du dossier personnel : {raw}")
                continue
            if not os.path.isdir(p):
                continue
            root = os.path.realpath(p)
            b = removed = kept_open = 0
            for d, _dirs, files in os.walk(root, onerror=lambda e: None):
                if d == root:
                    continue  # métadonnées du cache (README, trim.txt)
                if self.cancelled.is_set():
                    return
                for n in files:
                    f = os.path.join(d, n)
                    try:
                        st = os.lstat(f)
                    except OSError:
                        continue
                    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_mtime >= cutoff:
                        continue
                    if f in opened:
                        kept_open += 1
                        continue
                    if rep.dry_run:
                        b += _alloc(st); removed += 1
                        continue
                    try:
                        os.unlink(f)
                        b += _alloc(st); removed += 1
                    except FileNotFoundError:
                        pass
                    except OSError as e:
                        rep.error(f"{abbreviate(f)} : {e.strerror}")
            if removed:
                rep.add(p, "caches", b, removed)
            if kept_open:
                rep.keep(p, "caches", "open", kept_open)

    # Règle 2 — restes temporaires nommés selon un motif.
    def _temp(self, cfg, rep: Report, opened, cutoff) -> None:
        patterns = []
        for p in (x.strip() for x in cfg["cleanupTempPatterns"]):
            if not p:
                continue
            if is_valid_pattern(p):
                patterns.append(p)
            else:
                rep.error(f"Motif ignoré, trop large ou invalide : {p}")
        cands = []
        for root in temp_roots():
            try:
                names = sorted(os.listdir(root))
            except OSError:
                continue
            cands += [f"{root}/{n}" for n in names if any(fnmatch.fnmatchcase(n, p) for p in patterns)]
        for path in cands:
            if self.cancelled.is_set():
                return
            try:
                if os.lstat(path).st_uid != UID:
                    continue  # /tmp est partagé : ce qui n'est pas à nous n'est pas à nettoyer
            except OSError:
                continue
            if any(os.path.lexists(os.path.join(path, marker)) for marker in
                   (".git", "pyvenv.cfg", "package.json", "go.mod", "pyproject.toml", "Cargo.toml")):
                rep.keep(path, "temp", "projectActive")
                continue
            if is_open(path, opened):
                rep.keep(path, "temp", "open")
                continue
            r = _inspect(path, cutoff)
            if r[0] == "active":
                rep.keep(path, "temp", "active")
            elif r[0] == "idle":
                if rep.dry_run or _remove(path, rep) == "removed":
                    rep.add(path, "temp", r[1])

    # Règle 3 — index codebase-memory-mcp dont le projet a disparu.
    def _code_index(self, rep: Report, opened, cutoff) -> None:
        d = expand("~/.cache/codebase-memory-mcp")
        try:
            names = sorted(n for n in os.listdir(d) if n.endswith(".db") and not n.startswith("_"))
        except OSError:
            return
        resolver = ProjectResolver()
        for n in names:
            if self.cancelled.is_set():
                return
            main = f"{d}/{n}"
            r = resolver.resolve(n[:-3])
            if r == "exists":
                continue
            if r == "unknown":
                rep.keep(main, "codeIndex", "unverifiable")
                continue
            files = [f for f in (main, main + "-wal", main + "-shm") if os.path.lexists(f)]
            if any(is_open(f, opened) for f in files):
                rep.keep(main, "codeIndex", "open")
                continue
            newest, b = 0.0, 0
            for f in files:
                try:
                    st = os.lstat(f)
                    newest, b = max(newest, st.st_mtime), b + _alloc(st)
                except OSError:
                    pass
            if newest > cutoff:
                rep.keep(main, "codeIndex", "active")
                continue
            if rep.dry_run:
                rep.add(main, "codeIndex", b)
                continue
            for f in files:
                res = _remove(f, rep)
                if f == main:
                    if res == "failed":
                        break
                    if res == "removed":
                        rep.add(main, "codeIndex", b)

    # Règle 4 — node_modules des projets inactifs (désactivée par défaut).
    SKIP = {"node_modules", ".git", "dist", "build", ".next"}

    def _node_modules(self, cfg, rep: Report, opened, now, active_cutoff) -> None:
        idle_cutoff = now - max(1, int(cfg["nodeModulesIdleDays"])) * 86400
        found = []
        for raw in cfg["nodeModulesRoots"]:
            root = os.path.normpath(expand(raw))
            if root == "/" or not os.path.isdir(root):
                continue
            base_depth = root.count("/")
            for d, dirs, _files in os.walk(root, onerror=lambda e: None):
                if self.cancelled.is_set():
                    return
                keep = []
                for n in dirs:
                    full = os.path.join(d, n)
                    if os.path.islink(full):
                        continue
                    if n == "node_modules":
                        found.append((full, root))
                    elif not n.startswith(".") and full.count("/") - base_depth < 5:
                        keep.append(n)
                dirs[:] = keep
        for nm, root in found:
            if self.cancelled.is_set():
                return
            project = os.path.dirname(nm)
            rel = nm[len(root):].split("/")
            if any(x.startswith(".") for x in rel if x) or not os.path.lexists(f"{project}/package.json"):
                continue
            if is_open(nm, opened):
                rep.keep(nm, "nodeModules", "open")
                continue
            try:
                installed = os.lstat(nm).st_mtime
            except OSError:
                continue
            if installed > idle_cutoff or self._recent(project, idle_cutoff):
                rep.keep(nm, "nodeModules", "projectActive")
                continue
            r = _inspect(nm, active_cutoff)
            if r[0] == "active":
                rep.keep(nm, "nodeModules", "active")
            elif r[0] == "idle":
                if rep.dry_run or _remove(nm, rep) == "removed":
                    rep.add(nm, "nodeModules", r[1])

    def _recent(self, project: str, cutoff: float) -> bool:
        base = project.count("/")
        for d, dirs, files in os.walk(project, onerror=lambda e: None):
            dirs[:] = [n for n in dirs if n not in self.SKIP and d.count("/") - base < 2
                       and not os.path.islink(os.path.join(d, n))]
            for n in files:
                try:
                    if os.lstat(os.path.join(d, n)).st_mtime > cutoff:
                        return True
                except OSError:
                    pass
        return False


def cleanup_text(r: Report, cfg: dict) -> str:
    out = [f"DiskWatch — nettoyage, {stamp(r.date)}",
           "Mode : aperçu, rien n'est supprimé" if r.dry_run else "Mode : passage réel"]
    a = (f"{r.min_age_h} h, caches {r.cache_age_h} h (urgence)"
         if r.urgent and r.cache_age_h != r.min_age_h else f"{r.min_age_h} h")
    out.append(f"Compilation et temporaires : {a}")
    out.append(f"Docker : cache {cfg['dockerBuildDays']} j, images sans étiquette {cfg['dockerImageDays']} j"
               f" · Téléchargements {cfg['downloadCacheDays']} j · Playwright {cfg['playwrightDays']} j")
    active = [CLEANUP_RULES[k][0] for k in CLEANUP_RULES if cfg["cleanupRules"].get(k)]
    out.append("Règles : " + (", ".join(active) or "aucune"))
    if r.free_before is not None:
        after = "" if r.dry_run or r.free_after is None else f", {size(r.free_after)} après"
        out.append(f"Espace libre : {size(r.free_before)} avant{after}")
    out.append(f"Durée : {duration(max(r.duration, 1))}")
    if r.status == "cancelled":
        out.append("Passage interrompu : résultat partiel")
    elif r.status == "aborted":
        out.append("Passage abandonné : rien n'a été supprimé")
    out += ["", "Supprimable, par règle" if r.dry_run else "Libéré, par règle"]
    for k in CLEANUP_RULES:
        if cfg["cleanupRules"].get(k):
            n = sum(i[3] for i in r.items if i[1] == k)
            out.append(f"  {CLEANUP_RULES[k][0]:<36}{nbytes(r.by_rule.get(k, 0)):>10}  {n} élément{'s' if n > 1 else ''}")
    out.append(f"  {'Total':<36}{nbytes(r.total):>10}")
    out += ["", f"{'À supprimer' if r.dry_run else 'Supprimés'} ({len(r.items)})"]
    for p, rule, b, c in r.items[:200]:
        more = f"  [{c} fichiers]" if c > 1 else ""
        out.append(f"  {nbytes(b):>10}  {CLEANUP_RULES[rule][0]:<24}  {abbreviate(p)}{more}")
    if not r.items:
        out.append("  (rien)")
    out += ["", f"Gardés ({len(r.kept)})"]
    for p, rule, reason, c in r.kept[:200]:
        more = f"  [{c} fichiers]" if c > 1 else ""
        out.append(f"  {KEEP_LABEL[reason]:<14}  {CLEANUP_RULES[rule][0]:<24}  {abbreviate(p)}{more}")
    if not r.kept:
        out.append("  (rien)")
    out += ["", f"Erreurs ({len(r.errors)})"] + [f"  {e}" for e in r.errors]
    if not r.errors:
        out.append("  (aucune)")
    return "\n".join(out)


class CleanLock:
    """Un seul passage à la fois, que ce soit le démon ou la ligne de commande."""

    def __enter__(self):
        self.f = open(DATA_DIR / "clean.lock", "w")
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.f.close()
            raise RuntimeError("un nettoyage est déjà en cours")
        return self

    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


# ───────────────────────────────────────────────────────────────── Agents IA ──


def _read_cmdline(pid: int) -> list[str]:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
    except OSError:
        return []


def _ppid_and_start(pid: int) -> tuple[int, float] | None:
    try:
        with open(f"/proc/{pid}/stat") as f:
            data = f.read()
        rest = data[data.rindex(")") + 2:].split()
        ppid, start_ticks = int(rest[1]), int(rest[19])
    except (OSError, ValueError, IndexError):
        return None
    with open("/proc/uptime") as f:
        uptime = float(f.read().split()[0])
    boot = time.time() - uptime
    return ppid, boot + start_ticks / os.sysconf("SC_CLK_TCK")


INTERPRETERS = {"node", "nodejs", "bun", "deno", "python", "python3", "uv", "uvx", "npx", "pnpm", "env"}


def _agent_of(argv: list[str], sigs: dict[str, list[str]]) -> str | None:
    if not argv:
        return None
    names = [os.path.basename(argv[0])]
    if names[0].startswith("python") or names[0] in INTERPRETERS:
        # L'agent est le premier argument qui n'est pas une option : node …/codex.js
        for a in argv[1:]:
            if not a.startswith("-"):
                names.append(os.path.basename(a))
                break
    for n in names:
        stem = n.split(".")[0].lower()
        for agent, keys in sigs.items():
            if stem in keys:
                return agent
    return None


def find_agents(cfg: dict) -> dict[int, dict]:
    """Les sessions d'agents en cours. Un agent lance souvent des sous-processus
    du même nom (serveurs MCP, workers) : on ne garde que le plus haut de la
    chaîne, celui dont le parent n'est pas un agent."""
    sigs = cfg.get("agentSignatures") or DEFAULT_AGENTS
    found: dict[int, dict] = {}
    for pid in own_pids():
        argv = _read_cmdline(pid)
        agent = _agent_of(argv, sigs)
        if not agent:
            continue
        info = _ppid_and_start(pid)
        if not info:
            continue
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            cwd = ""
        found[pid] = {"pid": pid, "ppid": info[0], "start": info[1], "agent": agent,
                      "cwd": cwd, "argv": " ".join(argv)[:300]}
    return {p: a for p, a in found.items() if a["ppid"] not in found}


def project_measurable(cwd: str) -> bool:
    """Le dossier de travail vaut d'être mesuré s'il est un projet, pas le
    dossier personnel ou la racine entière."""
    if not cwd or cwd in ("/", HOME) or cwd.startswith(("/proc", "/sys", "/dev")):
        return False
    return os.path.isdir(cwd) and cwd.count("/") >= 3


class AgentWatcher:
    def __init__(self, cfg: dict, store: Store, sample_fn) -> None:
        self.cfg, self.store, self.sample_fn = cfg, store, sample_fn
        live = store.load_json(store.live, {})
        # Sessions reprises après un redémarrage du démon : seulement si le
        # processus existe toujours, avec la même date de démarrage.
        self.sessions: dict[int, dict] = {}
        for k, s in live.items():
            info = _ppid_and_start(int(k))
            if info and abs(info[1] - s["start"]) < 5:
                self.sessions[int(k)] = s
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=2)

    def _measure_async(self, pid: int, key: str) -> None:
        def job():
            with self.lock:
                s = self.sessions.get(pid)
                cwd = s["cwd"] if s else None
            if not cwd:
                return
            b = measure(cwd, timeout=300)
            with self.lock:
                s = self.sessions.get(pid)
                if s is not None and b is not None:
                    s[key] = b
                    self._persist()
        self.pool.submit(job)

    def _persist(self) -> None:
        self.store.save_json(self.store.live, {str(k): v for k, v in self.sessions.items()})

    def poll(self) -> None:
        current = find_agents(self.cfg)
        free = (self.sample_fn() or {}).get("free")
        with self.lock:
            for pid, a in current.items():
                s = self.sessions.get(pid)
                if s and abs(s["start"] - a["start"]) < 5:
                    s["cwd"] = a["cwd"] or s["cwd"]
                    s["lastSeen"] = time.time()
                    if free is not None:
                        s["minFree"] = min(s.get("minFree", free), free)
                        s["freeNow"] = free
                    continue
                self.sessions[pid] = {
                    **a, "firstSeen": time.time(), "lastSeen": time.time(),
                    "freeStart": free, "freeNow": free, "minFree": free,
                }
                if self.cfg.get("agentMeasureProjects", True) and project_measurable(a["cwd"]):
                    self._measure_async(pid, "projectStart")
            ended = [pid for pid in self.sessions if pid not in current
                     or abs(current[pid]["start"] - self.sessions[pid]["start"]) >= 5]
            finished = [self.sessions.pop(pid) for pid in ended]
            self._persist()
        for s in finished:
            self._finish(s, free)

    def _finish(self, s: dict, free: int | None) -> None:
        rec = {
            "t": time.time(), "agent": s["agent"], "pid": s["pid"], "cwd": s["cwd"],
            "start": s["start"], "end": s.get("lastSeen", time.time()),
            "freeStart": s.get("freeStart"), "freeEnd": free, "minFree": s.get("minFree"),
            "projectStart": s.get("projectStart"),
        }
        if self.cfg.get("agentMeasureProjects", True) and s.get("projectStart") is not None:
            rec["projectEnd"] = measure(s["cwd"], timeout=300)
        self.store.append_line(self.store.agents, rec)
        self._alert(rec, final=True)

    def _alert(self, rec: dict, final: bool) -> None:
        limit = self.cfg.get("agentGrowthGo", 2)
        proj = None
        if rec.get("projectStart") is not None and rec.get("projectEnd") is not None:
            proj = rec["projectEnd"] - rec["projectStart"]
        used = None
        if rec.get("freeStart") is not None and rec.get("freeEnd") is not None:
            used = rec["freeStart"] - rec["freeEnd"]
        where = abbreviate(rec["cwd"]) if rec["cwd"] else "?"
        if proj is not None and go(proj) >= limit:
            notify(self.cfg, f"{rec['agent']} : dossier en forte croissance",
                   f"{where} : {delta(proj)} pendant la session ({duration(rec['end'] - rec['start'])}).")
        elif used is not None and go(used) >= limit:
            notify(self.cfg, f"{rec['agent']} : session gourmande",
                   f"{size(used)} d'espace disque consommés pendant la session dans {where} "
                   f"({duration(rec['end'] - rec['start'])}). Lancez « diskwatch scan » pour trouver où.")

    def watched_projects(self) -> list[str]:
        with self.lock:
            return sorted({s["cwd"] for s in self.sessions.values() if project_measurable(s["cwd"])})


# ───────────────────────────────────────────────────────────────────── Démon ──


class Daemon:
    FIRST_CLEANUP_DELAY = 120
    URGENT_GAP = 3600
    NOTIFIABLE_CLEANUP = 1_000_000_000

    def __init__(self) -> None:
        self.store = Store()
        self.cfg = load_config()
        self.cfg_mtime = self._cfg_mtime()
        self.state = self.store.load_json(self.store.state, {})
        self.history = self.store.prune(self.store.history, self.cfg["historyRetentionDays"])
        cleanups = self.store.prune(self.store.cleanups, self.cfg["historyRetentionDays"])
        self.store.prune(self.store.agents, max(self.cfg["historyRetentionDays"], 30))
        self.last_cleanup = max((c["t"] for c in cleanups), default=None)
        self.last_attempt: float | None = None
        self.folders = self.store.load_json(self.store.folders, {})
        self.started = time.time()
        self.stop = threading.Event()
        self.scanning = threading.Lock()
        self.cleaning = threading.Lock()
        self.agents = AgentWatcher(self.cfg, self.store, disk_sample)

    def _cfg_mtime(self) -> float:
        try:
            return (CONFIG_DIR / "config.json").stat().st_mtime
        except OSError:
            return 0

    def _reload_config_if_changed(self) -> None:
        m = self._cfg_mtime()
        if m != self.cfg_mtime:
            self.cfg_mtime = m
            self.cfg = load_config()
            self.agents.cfg = self.cfg
            print(f"[{stamp()}] réglages rechargés", flush=True)

    def run(self) -> None:
        signal.signal(signal.SIGTERM, lambda *_: self.stop.set())
        signal.signal(signal.SIGINT, lambda *_: self.stop.set())
        signal.signal(signal.SIGUSR1, lambda *_: threading.Thread(target=self.scan, daemon=True).start())
        print(f"[{stamp()}] DiskWatch {VERSION} démarré — données dans {DATA_DIR}", flush=True)

        self.take_sample()
        cur = self.folders.get("current")
        if not cur or time.time() - cur["t"] > self.cfg["scanIntervalHours"] * 3600:
            threading.Thread(target=self.scan, daemon=True).start()

        next_sample = time.time() + self.cfg["sampleIntervalMinutes"] * 60
        next_agents = time.time()
        first_clean_done = False
        while not self.stop.is_set():
            now = time.time()
            self._reload_config_if_changed()
            if self.cfg.get("agentWatchEnabled", True) and now >= next_agents:
                try:
                    self.agents.poll()
                except Exception as e:  # un /proc capricieux ne doit pas tuer le démon
                    print(f"[{stamp()}] suivi des agents : {e}", flush=True)
                next_agents = now + max(5, self.cfg.get("agentPollSeconds", 30))
            if now >= next_sample:
                self.take_sample()
                next_sample = now + max(1, self.cfg["sampleIntervalMinutes"]) * 60
            if not first_clean_done and now - self.started >= self.FIRST_CLEANUP_DELAY:
                first_clean_done = True
                self.auto_clean_if_due()
            cur = self.folders.get("current")
            if (not cur or now - cur["t"] > self.cfg["scanIntervalHours"] * 3600) and not self.scanning.locked():
                threading.Thread(target=self.scan, daemon=True).start()
            self.stop.wait(5)
        print(f"[{stamp()}] arrêt", flush=True)

    # Relevés
    def take_sample(self) -> None:
        s = disk_sample()
        if not s:
            return
        self.history.append(s)
        self.store.append_line(self.store.history, s)
        cutoff = time.time() - 8 * 86400
        self.history = [h for h in self.history if h["t"] >= cutoff]
        self.trend = trend(self.history)
        self.evaluate_space_alerts()
        self.auto_clean_if_due()

    # Dossiers
    def scan(self) -> None:
        if not self.scanning.acquire(blocking=False):
            return
        try:
            paths = list(self.cfg["watchedPaths"])
            for p in self.agents.watched_projects():
                if not any(p == expand(w) or p.startswith(expand(w).rstrip("/") + "/") for w in paths):
                    paths.append(p)
            sizes = scan_folders(paths)
            if not sizes:
                return
            self.folders = {"previous": self.folders.get("current"),
                            "current": {"t": time.time(), "sizes": sizes}}
            self.store.save_json(self.store.folders, self.folders)
            self.evaluate_folder_alerts()
        finally:
            self.scanning.release()

    # Nettoyage
    def can_clean(self) -> bool:
        return (self.cfg["cleanupEnabled"] and not self.cleaning.locked()
                and any(self.cfg["cleanupRules"].values()))

    def reference(self) -> float | None:
        v = [x for x in (self.last_cleanup, self.last_attempt) if x]
        return max(v) if v else None

    def auto_clean_if_due(self) -> None:
        if not self.can_clean() or time.time() - self.started < self.FIRST_CLEANUP_DELAY:
            return
        ref = self.reference()
        if ref and time.time() - ref < self.cfg["cleanupIntervalHours"] * 3600:
            return
        threading.Thread(target=self.clean, args=(True, False), daemon=True).start()

    def urgent_clean(self) -> None:
        if not self.cfg["cleanOnLowSpace"] or not self.can_clean():
            return
        ref = self.reference()
        if ref and time.time() - ref < self.URGENT_GAP:
            return
        threading.Thread(target=self.clean, args=(True, True), daemon=True).start()

    def clean(self, auto: bool, urgent: bool) -> None:
        if not self.cleaning.acquire(blocking=False):
            return
        try:
            with CleanLock():
                r = Cleaner().run(self.cfg, urgent=urgent, dry_run=False, auto=auto)
        except RuntimeError:
            return
        finally:
            self.cleaning.release()
        self.last_attempt = time.time()
        if r.status == "completed" or (r.status == "cancelled" and r.count):
            self.store.append_line(self.store.cleanups, r.record())
            self.last_cleanup = r.date
        print(f"[{stamp()}] nettoyage {'urgent' if urgent else 'auto'} : {nbytes(r.total)} libérés, "
              f"{r.count} éléments, {len(r.errors)} erreurs", flush=True)
        if r.auto and r.total < self.NOTIFIABLE_CLEANUP:
            return
        if r.status == "aborted":
            notify(self.cfg, "Nettoyage impossible", r.errors[0] if r.errors else "Aucune suppression.")
            return
        top = sorted(r.by_rule.items(), key=lambda kv: kv[1], reverse=True)[:2]
        body = (f"{nbytes(r.total)} libérés — " + ", ".join(f"{CLEANUP_RULES[k][0]} {nbytes(v)}" for k, v in top)
                if r.total else "Rien à nettoyer.")
        notify(self.cfg, "Nettoyage d'urgence" if urgent else "Nettoyage automatique", body)

    # Alertes
    def evaluate_space_alerts(self) -> None:
        now, t, st = time.time(), self.trend, self.state
        free_go = go(t["free"])
        breached = min((x for x in sorted_thresholds(self.cfg) if free_go < x), default=None)
        needs_room = False
        last = st.get("lastLevelGo")
        if last is not None and free_go > last * 1.08:
            st["lastLevelGo"] = breached
        if breached is not None and (st.get("lastLevelGo") is None or breached < st["lastLevelGo"]):
            notify(self.cfg, "Espace disque faible",
                   f"Seuil de {int(breached)} Go franchi — il reste {size(t['free'])}.", "critical")
            st["lastLevelGo"] = breached
            needs_room = True
        d = t.get("d1h")
        if d is not None and go(-d) >= self.cfg["spikeGoPerHour"] and now - st.get("lastSpikeAt", 0) > 1800:
            culprits = self._agent_hint()
            notify(self.cfg, "Chute rapide d'espace disque",
                   f"{delta(d)} en 1 h — il reste {size(t['free'])}.{culprits} Analyse des dossiers lancée.",
                   "critical")
            st["lastSpikeAt"] = now
            threading.Thread(target=self.scan, daemon=True).start()
            needs_room = True
        d = t.get("d24h")
        if d is not None and go(-d) >= self.cfg["dailyDropGo"] and now - st.get("lastDailyAt", 0) > 86400:
            notify(self.cfg, "Espace disque en baisse continue",
                   f"{delta(d)} sur 24 h — il reste {size(t['free'])}.")
            st["lastDailyAt"] = now
        self.store.save_json(self.store.state, st)
        if needs_room:
            self.urgent_clean()

    def _agent_hint(self) -> str:
        with self.agents.lock:
            names = sorted({f"{s['agent']} ({abbreviate(s['cwd'])})" for s in self.agents.sessions.values()})
        return f" Agents actifs : {', '.join(names[:3])}." if names else ""

    def evaluate_folder_alerts(self) -> None:
        cur, prev = self.folders.get("current"), self.folders.get("previous")
        if not cur or not prev or cur["t"] - prev["t"] <= 180:
            return
        now = time.time()
        fn = self.state.setdefault("folderNotifiedAt", {})
        for r in folder_rows(self.folders):
            d = r["delta"]
            if d is None or go(d) < self.cfg["folderGrowthGo"] or now - fn.get(r["path"], 0) <= 21600:
                continue
            notify(self.cfg, "Dossier en forte croissance",
                   f"{abbreviate(expand(r['path']))} : {delta(d)} → {size(r['size'])}")
            fn[r["path"]] = now
        self.store.save_json(self.store.state, self.state)


# ──────────────────────────────────────────────────────────────── Commandes ──


def cmd_status(_args) -> int:
    store, cfg = Store(), load_config()
    hist = store.load_lines(store.history)
    s = disk_sample()
    if s:
        hist.append(s)
    t = trend(hist)
    out = [f"DiskWatch — {stamp()}",
           f"Volume : {size(t['free'])} libres sur {size(t['total'])} "
           f"({percent((t['total'] - t['free']) / t['total'] if t['total'] else 0)} occupé)"]
    for k, label in (("d1h", "Variation 1 h "), ("d24h", "Variation 24 h"), ("d7d", "Variation 7 j ")):
        if t[k] is not None:
            out.append(f"{label} : {delta(t[k])}")
    if t["rate"] is not None:
        out.append(f"Tendance 3 h   : {rate(t['rate'])}")
    ttf = time_to_full(t)
    if ttf:
        out.append(f"Saturation dans : {duration(ttf)} à ce rythme")
    out.append(f"Échantillons   : {len(hist)}")
    cl = store.load_lines(store.cleanups)
    last = max(cl, key=lambda c: c["t"]) if cl else None
    lt = (f"dernier {age(last['t'])}, " + (f"{nbytes(last['freed'])} libérés" if last["freed"] else "rien à nettoyer")
          if last else "jamais lancé")
    out.append(f"Nettoyage auto : {'toutes les ' + str(cfg['cleanupIntervalHours']) + ' h' if cfg['cleanupEnabled'] else 'désactivé'} — {lt}")
    out.append(f"Service        : {_service_state()}")

    live = store.load_json(store.live, {})
    out += ["", f"Agents IA actifs ({len(live)}) :"]
    for sess in sorted(live.values(), key=lambda x: x["start"]):
        out.append("  " + _session_line(sess, live=True))
    if not live:
        out.append("  (aucun)")

    folders = store.load_json(store.folders, {})
    rows = folder_rows(folders)
    if rows:
        out += ["", f"Dossiers surveillés (mesurés {age(folders['current']['t'])}) :"]
        for r in rows:
            out.append(f"  {size(r['size']):>9}  {delta_or_dash(r['delta']):>9}  {abbreviate(expand(r['path']))}")
    print("\n".join(out))
    return 0


def _session_line(s: dict, live: bool) -> str:
    end = time.time() if live else s.get("end", time.time())
    used = None
    fe = s.get("freeNow") if live else s.get("freeEnd")
    if s.get("freeStart") is not None and fe is not None:
        used = s["freeStart"] - fe
    proj = ""
    if s.get("projectStart") is not None:
        pe = s.get("projectEnd")
        proj = (f", projet {size(s['projectStart'])} → {size(pe)} ({delta_or_dash(pe - s['projectStart'])})"
                if pe is not None else f", projet {size(s['projectStart'])} au départ")
    disk = f"disque {delta_or_dash(-used) if used is not None else '—'}"
    when = f"depuis {duration(end - s['start'])}" if live else f"{stamp(s['start'])}, {duration(end - s['start'])}"
    return f"{s['agent']:<12} pid {s['pid']:<7} {when:<22} {disk}{proj}  {abbreviate(s['cwd'])}"


def cmd_agents(args) -> int:
    store, cfg = Store(), load_config()
    live = store.load_json(store.live, {})
    if not live and _service_state() != "actif":
        # Pas de démon : détection directe, sans historique.
        live = {str(p): {**a, "freeStart": None} for p, a in find_agents(cfg).items()}
    print(f"Sessions d'agents IA actives ({len(live)}) :")
    for s in sorted(live.values(), key=lambda x: x["start"]):
        print("  " + _session_line(s, live=True))
    if not live:
        print("  (aucune)")
    hist = store.load_lines(store.agents)
    hist = hist if "--all" in args else hist[-20:]
    print(f"\nSessions terminées ({'toutes' if '--all' in args else '20 dernières'}) :")
    for s in reversed(hist):
        print("  " + _session_line(s, live=False))
    if not hist:
        print("  (aucune)")
    # Bilan par projet : qui a fait grossir quoi.
    agg: dict[str, int] = {}
    for s in store.load_lines(store.agents):
        if s.get("projectStart") is not None and s.get("projectEnd") is not None:
            agg[s["cwd"]] = agg.get(s["cwd"], 0) + s["projectEnd"] - s["projectStart"]
    top = sorted(agg.items(), key=lambda kv: kv[1], reverse=True)[:10]
    if top:
        print("\nCroissance cumulée des projets pendant les sessions :")
        for cwd, d in top:
            print(f"  {delta_or_dash(d):>9}  {abbreviate(cwd)}")
    return 0


def cmd_scan(_args) -> int:
    store, cfg = Store(), load_config()
    if _service_state() == "actif":
        subprocess.run(["systemctl", "--user", "kill", "-s", "USR1", "diskwatch.service"])
        print("Mesure demandée au service ; résultat dans « diskwatch status » d'ici quelques minutes.")
        return 0
    print("Mesure des dossiers…", flush=True)
    sizes = scan_folders(cfg["watchedPaths"])
    folders = store.load_json(store.folders, {})
    store.save_json(store.folders, {"previous": folders.get("current"),
                                    "current": {"t": time.time(), "sizes": sizes}})
    return cmd_status(_args)


def cmd_clean(args) -> int:
    bad = [a for a in args if a not in ("--dry-run", "--urgent", "--json")]
    if bad:
        print(f"Argument inconnu : {bad[0]}\nUsage : diskwatch clean [--dry-run] [--urgent] [--json]", file=sys.stderr)
        return 2
    store, cfg = Store(), load_config()
    dry = "--dry-run" in args
    try:
        with CleanLock():
            r = Cleaner().run(cfg, urgent="--urgent" in args, dry_run=dry)
    except RuntimeError as e:
        print(f"Impossible : {e}", file=sys.stderr)
        return 1
    if not dry and r.status != "aborted":
        store.append_line(store.cleanups, r.record())
    if "--json" in args:
        print(json.dumps({"total": nbytes(r.total), "errors": len(r.errors),
                          "categories": [f"{label} · {nbytes(r.by_rule.get(k, 0))}"
                                         for k, (label, _) in CLEANUP_RULES.items() if cfg["cleanupRules"].get(k)]}))
    else:
        print(cleanup_text(r, cfg))
    return 1 if r.status == "aborted" else 0


def cmd_panel(_args) -> int:
    tray = os.path.join(os.path.dirname(os.path.realpath(__file__)), "diskwatch-tray.py")
    # Remplace ce processus au lieu d'attendre à côté : un interpréteur de moins en mémoire.
    os.execv(sys.executable, [sys.executable, tray, "--panel"])


def cmd_config(args) -> int:
    load_config()
    p = CONFIG_DIR / "config.json"
    print(p if "--path" in args else p.read_text())
    return 0


def _service_state() -> str:
    try:
        r = subprocess.run(["systemctl", "--user", "is-active", "diskwatch.service"],
                           capture_output=True, text=True, timeout=5)
        return {"active": "actif", "inactive": "arrêté", "failed": "en échec"}.get(r.stdout.strip(), r.stdout.strip() or "inconnu")
    except (OSError, subprocess.TimeoutExpired):
        return "inconnu"


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "--clean":  # compatibilité avec la version macOS
        cmd = "clean"
    table = {"daemon": lambda a: Daemon().run() or 0, "status": cmd_status, "agents": cmd_agents,
             "scan": cmd_scan, "clean": cmd_clean, "config": cmd_config,
             "panel": cmd_panel, "version": lambda a: print(VERSION) or 0}
    if cmd not in table:
        print(f"Commande inconnue : {cmd}\n{__doc__}", file=sys.stderr)
        return 2
    return table[cmd](rest)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
