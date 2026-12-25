"""Portable discovery and loading helpers for ``agent_config.toml`` and external skills.

Copy this module into a skill that needs TOML configuration or cross-skill CLI
lookup. Keeping the helper inside each skill lets that skill continue to work
when installed by itself, without depending on this repository's ``shared``
directory.
"""

from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
import re
import tomllib
from typing import Literal

CONFIG_FILENAME = "agent_config.toml"
DEFAULT_GLOBAL_CONFIG = Path.home() / ".agents" / CONFIG_FILENAME
AGENT_DIRS = (".agents", ".claude")
MissingPolicy = Literal["empty", "raise"]


class ConfigNotFoundError(FileNotFoundError):
    """Raised when no configuration file exists in the lookup chain."""

    def __init__(self, searched_paths: tuple[Path, ...]):
        self.searched_paths = searched_paths
        locations = ", ".join(str(path) for path in searched_paths)
        super().__init__(f"No configuration file found. Looked at: {locations}")


class SkillNotFoundError(FileNotFoundError):
    """Raised when a required external or local skill cannot be located."""

    def __init__(self, skill_name: str, searched_paths: tuple[Path, ...]):
        self.skill_name = skill_name
        self.searched_paths = searched_paths
        locations = ", ".join(str(path) for path in searched_paths)
        super().__init__(f"Skill '{skill_name}' not found. Looked at: {locations}")


def _absolute(path: str | Path, *, base: Path) -> Path:
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        candidate = base / candidate
    return candidate.resolve()


def _deduplicate(paths: list[Path]) -> tuple[Path, ...]:
    unique: list[Path] = []
    seen: set[Path] = set()
    for path in paths:
        try:
            resolved = path.expanduser().resolve()
        except OSError:
            resolved = path.expanduser()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(resolved)
    return tuple(unique)


def find_git_root(start: str | Path) -> Path | None:
    """Return the nearest Git root at or above ``start``."""
    current = Path(start).expanduser().resolve()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def config_candidates(
    skill_dir: str | Path,
    *,
    cwd: str | Path | None = None,
    global_config: str | Path | None = None,
    filename: str = CONFIG_FILENAME,
) -> tuple[Path, ...]:
    """Build the deduplicated config lookup chain in priority order."""
    working_dir = _absolute(cwd or Path.cwd(), base=Path.cwd())
    resolved_skill_dir = _absolute(skill_dir, base=working_dir)
    resolved_global_config = _absolute(
        global_config or DEFAULT_GLOBAL_CONFIG,
        base=working_dir,
    )

    candidates = [
        working_dir / filename,
        resolved_skill_dir / filename,
    ]
    git_root = find_git_root(working_dir)
    if git_root is not None:
        candidates.append(git_root / filename)
    candidates.append(resolved_global_config)

    return _deduplicate(candidates)


def find_config(
    skill_dir: str | Path,
    *,
    path: str | Path | None = None,
    cwd: str | Path | None = None,
    global_config: str | Path | None = None,
    filename: str = CONFIG_FILENAME,
) -> Path:
    """Find a config file, honoring an explicit path when supplied."""
    working_dir = _absolute(cwd or Path.cwd(), base=Path.cwd())
    if path is not None:
        candidates = (_absolute(path, base=working_dir),)
    else:
        candidates = config_candidates(
            skill_dir,
            cwd=working_dir,
            global_config=global_config,
            filename=filename,
        )

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise ConfigNotFoundError(candidates)


def load_config(
    skill_dir: str | Path,
    *,
    path: str | Path | None = None,
    cwd: str | Path | None = None,
    global_config: str | Path | None = None,
    filename: str = CONFIG_FILENAME,
    missing: MissingPolicy = "empty",
) -> tuple[dict, Path | None]:
    """Load the complete TOML document and return it with its source path.

    ``missing="empty"`` returns ``({}, None)`` when automatic discovery finds
    nothing. An explicit missing path always raises so configuration typos are
    not silently ignored.
    """
    if missing not in {"empty", "raise"}:
        raise ValueError("missing must be 'empty' or 'raise'")

    try:
        config_path = find_config(
            skill_dir,
            path=path,
            cwd=cwd,
            global_config=global_config,
            filename=filename,
        )
    except ConfigNotFoundError:
        if path is None and missing == "empty":
            return {}, None
        raise

    config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    return config, config_path


def load_section(
    section: str,
    skill_dir: str | Path,
    **kwargs,
) -> tuple[dict, Path | None]:
    """Load one top-level TOML table and return it with the source path."""
    config, config_path = load_config(skill_dir, **kwargs)
    value = config.get(section, {})
    if not isinstance(value, dict):
        raise TypeError(f"Configuration section [{section}] must be a TOML table")
    return value, config_path


def skill_env_var(skill_name: str) -> str:
    """Return the standard environment variable name for overriding a skill path."""
    normalized = re.sub(r"[^A-Za-z0-9]+", "_", skill_name.strip()).strip("_").upper()
    return f"{normalized}_SKILL_DIR"


def skill_candidates(
    skill_name: str,
    *,
    cwd: str | Path | None = None,
    skill_dir: str | Path | None = None,
    home: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[Path, ...]:
    """Build the deduplicated lookup chain for locating a skill directory."""
    working_dir = _absolute(cwd or Path.cwd(), base=Path.cwd())
    resolved_home = _absolute(home or Path.home(), base=working_dir)
    env_map = os.environ if env is None else env

    candidates: list[Path] = []
    raw_env = env_map.get(skill_env_var(skill_name), "").strip()
    if raw_env:
        env_path = _absolute(raw_env, base=working_dir)
        if env_path.name == "scripts":
            candidates.append(env_path.parent)
        candidates.append(env_path)

    roots: list[Path] = [working_dir]
    for start in (working_dir, _absolute(skill_dir, base=working_dir) if skill_dir else None):
        if start is None:
            continue
        git_root = find_git_root(start)
        if git_root is not None and git_root not in roots:
            roots.append(git_root)

    for root in roots:
        for agent_dir in AGENT_DIRS:
            candidates.append(root / agent_dir / "skills" / skill_name)
        candidates.append(root / "skills" / skill_name)

    # Hermes 将独立安装的技能放在同一个 skills 目录，没有 Git 根目录。
    if skill_dir:
        parent = _absolute(skill_dir, base=working_dir).parent
        if parent.name.casefold() == "skills":
            candidates.append(parent / skill_name)

    for agent_dir in AGENT_DIRS:
        candidates.append(resolved_home / agent_dir / "skills" / skill_name)

    return _deduplicate(candidates)


def find_skill_dir(
    skill_name: str,
    *,
    cwd: str | Path | None = None,
    skill_dir: str | Path | None = None,
    home: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Locate a skill's root directory across env, project, and global agent mounts."""
    candidates = skill_candidates(
        skill_name,
        cwd=cwd,
        skill_dir=skill_dir,
        home=home,
        env=env,
    )
    for candidate in candidates:
        if (candidate / "SKILL.md").is_file() or (candidate / "scripts").is_dir():
            return candidate
    raise SkillNotFoundError(skill_name, candidates)


def find_skill_scripts(
    skill_name: str,
    *,
    marker: str = "pyproject.toml",
    cwd: str | Path | None = None,
    skill_dir: str | Path | None = None,
    home: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Locate a skill's ``scripts/`` directory and verify ``marker`` exists inside it."""
    base_candidates = skill_candidates(
        skill_name,
        cwd=cwd,
        skill_dir=skill_dir,
        home=home,
        env=env,
    )
    script_candidates: list[Path] = []
    for candidate in base_candidates:
        if candidate.name == "scripts":
            script_candidates.append(candidate)
        else:
            script_candidates.append(candidate / "scripts")
    deduped = _deduplicate(script_candidates)

    for scripts_dir in deduped:
        if not scripts_dir.is_dir():
            continue
        if not marker or (scripts_dir / marker).exists():
            return scripts_dir
    raise SkillNotFoundError(skill_name, deduped)
