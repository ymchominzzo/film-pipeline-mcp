"""Repo discovery + collision-safe module loader for the film pipeline.

The pipeline is assembled from 12 repositories owned by ``ymchominzzo``:

    engines (Python)   choreo, Stillframe, Canvaslint, Framecheck, stillgen
    skill packs (md)   affectskill, characterskill, danceskill,
                       directingskill, scenarioskill, swordskill, worldskill

None of those repos ships a package manifest, and two of them both have a
file named ``engine.py`` (choreo and Stillframe).  So they are not put on
``sys.path`` and imported by name; every module is loaded straight from its
file path with ``importlib.util.spec_from_file_location`` under a unique
module name (``film_pipeline_vendor_<repo>_<stem>``).

A few modules still do intra-repo absolute imports
(``steel_parallel``, ``framecheck``, ``vector_body``, ``skeleton_extract``).
Those names are unique across the 12 repos, so when the owning module is
loaded its natural name is registered in ``sys.modules`` as an alias of the
same module object.

Repo locations, searched per repo in order:

1. ``$FILM_PIPELINE_REPOS_DIR/<repo>`` (explicit override)
2. ``<film-pipeline-mcp>/vendor/<repo>`` (optional git submodule / copy)
3. ``<film-pipeline-mcp>/../video-skill-audit/<repo>`` (sibling checkout)
4. ``<film-pipeline-mcp>/../../work/video-skill-audit/<repo>``

Canonical names (``stillframe``, ``canvaslint``, ``framecheck``) match the
names Canvaslint accepts in a ``skill_packs:`` line, while the GitHub repo
directories keep their original spelling (``Stillframe`` etc.).
"""
from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent

# Canonical pack name -> repo directory name (as on GitHub).
REPOS: dict[str, str] = {
    "choreo": "choreo",
    "stillframe": "Stillframe",
    "canvaslint": "Canvaslint",
    "framecheck": "Framecheck",
    "stillgen": "stillgen",
    "affectskill": "affectskill",
    "characterskill": "characterskill",
    "danceskill": "danceskill",
    "directingskill": "directingskill",
    "scenarioskill": "scenarioskill",
    "swordskill": "swordskill",
    "worldskill": "worldskill",
}

ENGINE_REPOS = ("choreo", "stillframe", "canvaslint", "framecheck", "stillgen")
SKILL_PACK_REPOS = (
    "affectskill", "characterskill", "danceskill", "directingskill",
    "scenarioskill", "swordskill", "worldskill",
)

# repo -> relative file path of the modules the pipeline loads.
MODULE_FILES: dict[str, dict[str, str]] = {
    "choreo": {
        "engine": "engine.py",
        "prompt_compile": "prompt_compile.py",
        "video_extract": "video_extract.py",
        "pipeline_bridge": "pipeline_bridge.py",
        "detail_fields": "detail_fields.py",
        "steel_parallel": "steel_parallel.py",
        "vector_layers": "vector_layers.py",
        "action_blocking": "action_blocking.py",
    },
    "stillframe": {"engine": "engine.py"},
    "canvaslint": {"canvaslint": "canvaslint.py"},
    "framecheck": {"framecheck": "framecheck.py", "video_check": "video_check.py"},
    "stillgen": {
        "stillgen": "stillgen.py",
        "vector_body": "vector_body.py",
        "skeleton_extract": "skeleton_extract.py",
    },
}

# Intra-repo modules imported by a natural (unprefixed) name somewhere in
# the 12 repos.  Unique across repos, so aliasing them is safe.
NATURAL_ALIASES: dict[tuple[str, str], str] = {
    ("choreo", "steel_parallel"): "steel_parallel",
    ("choreo", "vector_layers"): "vector_layers",
    ("choreo", "action_blocking"): "action_blocking",
    ("framecheck", "framecheck"): "framecheck",
    ("stillgen", "vector_body"): "vector_body",
    ("stillgen", "skeleton_extract"): "skeleton_extract",
}

_HEX40 = re.compile(r"^[0-9a-f]{40}$")

_MODULES: dict[tuple[str, str], object] = {}
_MODULE_LOCK = threading.RLock()

_PIN_LOCK = threading.Lock()
_PIN_CACHE: dict[str, str] | None = None


def candidate_roots() -> list[Path]:
    """Directories that may contain the 12 repo checkouts, in priority order."""
    roots: list[Path] = []
    env = os.environ.get("FILM_PIPELINE_REPOS_DIR")
    if env:
        roots.append(Path(env).expanduser())
    roots.append(PACKAGE_DIR / "vendor")
    roots.append(PACKAGE_DIR.parent / "video-skill-audit")
    roots.append(PACKAGE_DIR.parent.parent / "work" / "video-skill-audit")
    return roots


def repo_dir(name: str) -> Path:
    """Resolve one repo's checkout directory, or raise with what was tried."""
    if name not in REPOS:
        raise KeyError(f"unknown repo '{name}'; known: {', '.join(REPOS)}")
    dirname = REPOS[name]
    # Tolerate lower-case directory spelling for the three capitalised repos.
    spellings = dict.fromkeys((dirname, dirname.lower(), name))
    tried: list[str] = []
    for root in candidate_roots():
        for spelling in spellings:
            path = root / spelling
            tried.append(str(path))
            if path.is_dir():
                return path
    env = os.environ.get("FILM_PIPELINE_REPOS_DIR")
    raise FileNotFoundError(
        f"repo '{name}' (directory '{dirname}') not found. Searched: "
        + ", ".join(tried)
        + ". Clone the 12 repos into <film-pipeline-mcp>/vendor/ or next to "
        "this project (../video-skill-audit/<repo>), or set "
        "FILM_PIPELINE_REPOS_DIR to the directory holding them."
        + (f" (FILM_PIPELINE_REPOS_DIR={env})" if env else "")
    )


def repo_paths() -> dict[str, Path]:
    """All 12 repo directories; raises listing every missing repo at once."""
    found: dict[str, Path] = {}
    missing: list[str] = []
    for name in REPOS:
        try:
            found[name] = repo_dir(name)
        except FileNotFoundError as exc:
            missing.append(str(exc))
    if missing:
        raise FileNotFoundError("\n".join(missing))
    return found


def load_module(repo: str, module: str) -> object:
    """Load ``repo/module`` once under a unique name (no engine.py clash)."""
    if repo not in MODULE_FILES or module not in MODULE_FILES[repo]:
        raise KeyError(f"no module '{module}' declared for repo '{repo}'")
    key = (repo, module)
    with _MODULE_LOCK:
        cached = _MODULES.get(key)
        if cached is not None:
            return cached
        path = repo_dir(repo) / MODULE_FILES[repo][module]
        unique_name = f"film_pipeline_vendor_{repo}_{module}"
        spec = importlib.util.spec_from_file_location(unique_name, path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load module from {path}")
        module_obj = importlib.util.module_from_spec(spec)
        sys.modules[unique_name] = module_obj
        try:
            spec.loader.exec_module(module_obj)
        except Exception:
            sys.modules.pop(unique_name, None)
            raise
        _MODULES[key] = module_obj
        natural = NATURAL_ALIASES.get(key)
        if natural and natural not in sys.modules:
            sys.modules[natural] = module_obj
        return module_obj


# --------------------------------------------------------------- accessors

def choreo_engine():
    return load_module("choreo", "engine")


def choreo_prompt_compile():
    return load_module("choreo", "prompt_compile")


def choreo_video_extract():
    return load_module("choreo", "video_extract")


def choreo_pipeline_bridge():
    return load_module("choreo", "pipeline_bridge")


def choreo_detail_fields():
    return load_module("choreo", "detail_fields")


def choreo_vector_layers():
    return load_module("choreo", "vector_layers")


def choreo_action_blocking():
    return load_module("choreo", "action_blocking")


def stillframe_engine():
    return load_module("stillframe", "engine")


def canvaslint():
    return load_module("canvaslint", "canvaslint")


def framecheck():
    return load_module("framecheck", "framecheck")


def framecheck_video():
    # framecheck first: video_check.py does ``import framecheck as fc``.
    load_module("framecheck", "framecheck")
    return load_module("framecheck", "video_check")


def stillgen():
    # vector_body / skeleton_extract are imported inside stillgen functions
    # by their natural names, so make sure both aliases exist first.
    load_module("stillgen", "vector_body")
    load_module("stillgen", "skeleton_extract")
    return load_module("stillgen", "stillgen")


def skill_pack_dirs() -> dict[str, Path]:
    return {name: repo_dir(name) for name in SKILL_PACK_REPOS}


# ------------------------------------------------------- commit pins (trace/1)

def _git_head(directory: Path) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(directory), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    sha = proc.stdout.strip().lower()
    if proc.returncode == 0 and _HEX40.match(sha):
        return sha
    return None


def repo_pins(refresh: bool = False) -> dict[str, str]:
    """``{pack_name: 40-hex commit}`` for the local checkouts (trace/1).

    These are what a ``skill_packs: repo@<40hex>`` line records: the exact
    skill-pack commit that produced the declaration.  Repos that are not a
    git checkout (or whose HEAD cannot be read) are simply left out; the
    caller may compare against ``REPOS`` to spot an incomplete pin set.
    """
    global _PIN_CACHE
    with _PIN_LOCK:
        if _PIN_CACHE is not None and not refresh:
            return dict(_PIN_CACHE)
        pins: dict[str, str] = {}
        for name in REPOS:
            try:
                directory = repo_dir(name)
            except FileNotFoundError:
                continue
            sha = _git_head(directory)
            if sha:
                pins[name] = sha
        _PIN_CACHE = pins
        return dict(pins)


def missing_pins(pins: dict[str, str] | None = None) -> list[str]:
    pins = repo_pins() if pins is None else pins
    return [name for name in REPOS if name not in pins]


def status() -> dict:
    """Small diagnostic snapshot (used by the MCP resource and tests)."""
    repos: dict[str, dict] = {}
    for name in REPOS:
        try:
            directory = repo_dir(name)
            repos[name] = {"found": True, "path": str(directory)}
        except FileNotFoundError:
            repos[name] = {"found": False, "path": None}
    pins = repo_pins()
    for name, info in repos.items():
        info["commit"] = pins.get(name)
    loaded = sorted(f"{repo}:{module}" for repo, module in _MODULES)
    return {
        "schema": "film-pipeline-repos/1",
        "repos": repos,
        "missing_pins": missing_pins(pins),
        "loaded_modules": loaded,
        "roots_searched": [str(root) for root in candidate_roots()],
    }
