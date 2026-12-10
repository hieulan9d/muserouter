from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

STUDIO_DIR = Path(__file__).resolve().parent
REPO_ROOT = STUDIO_DIR.parent
DEFAULT_SETTINGS_PATH = STUDIO_DIR / "studio_settings.json"
DEFAULT_REGISTRY_PATH = STUDIO_DIR / "projects_registry.json"
DEFAULT_PROJECTS_DIR = STUDIO_DIR / "projects"
FALLBACK_API_KEY = "sk-muse2api-local-secret"


def _read_dotenv_value(env_path: Path, key: str) -> str:
    if not env_path.is_file():
        return ""
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                val = v.strip().strip('"').strip("'")
                if val:
                    return val
    except OSError:
        return ""
    return ""


def _discover_default_api_key() -> str:
    env_key = os.environ.get("MUSE2API_API_KEY", "").strip()
    if env_key:
        return env_key
    dotenv_key = _read_dotenv_value(REPO_ROOT / ".env", "MUSE2API_API_KEY")
    if dotenv_key:
        return dotenv_key
    data_key_file = REPO_ROOT / "data" / "api_key"
    if data_key_file.is_file():
        try:
            stored = data_key_file.read_text(encoding="utf-8").strip()
            if stored:
                return stored
        except OSError:
            pass
    return FALLBACK_API_KEY


def _discover_default_gateway_url() -> str:
    url = os.environ.get("MUSE2API_URL", "").strip()
    if url:
        return url.rstrip("/")
    port = _read_dotenv_value(REPO_ROOT / ".env", "MUSE2API_PORT") or "18610"
    host = _read_dotenv_value(REPO_ROOT / ".env", "MUSE2API_HOST") or "127.0.0.1"
    if host in ("0.0.0.0", "::"):
        host = "127.0.0.1"
    return f"http://{host}:{port}"


def studio_host() -> str:
    return os.environ.get("MUSE_STUDIO_HOST", "127.0.0.1").strip() or "127.0.0.1"


def studio_port() -> int:
    raw = os.environ.get("MUSE_STUDIO_PORT", "18620").strip()
    try:
        return int(raw)
    except ValueError:
        return 18620


class StudioSettings(BaseModel):
    gateway_url: str = Field(default_factory=_discover_default_gateway_url)
    api_key: str = Field(default_factory=_discover_default_api_key)
    default_projects_dir: str = Field(default_factory=lambda: str(DEFAULT_PROJECTS_DIR))
    default_image_model: str = "muse-image"
    default_video_model: str = "muse-video"
    default_chat_model: str = "muse-chat"


class StudioSettingsUpdate(BaseModel):
    gateway_url: str | None = None
    api_key: str | None = None
    default_projects_dir: str | None = None
    default_image_model: str | None = None
    default_video_model: str | None = None
    default_chat_model: str | None = None


class SettingsStore:
    """Persists Muse Studio settings to studio_settings.json."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or DEFAULT_SETTINGS_PATH
        self._settings = self._load()

    def _load(self) -> StudioSettings:
        defaults = StudioSettings()
        if not self.path.is_file():
            self._write(defaults)
            return defaults
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                merged = defaults.model_dump()
                for key, val in raw.items():
                    if key in merged and val is not None:
                        merged[key] = val
                settings = StudioSettings(**merged)
                if settings.gateway_url:
                    settings.gateway_url = settings.gateway_url.rstrip("/")
                return settings
        except (OSError, ValueError):
            pass
        return defaults

    def _write(self, settings: StudioSettings) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(settings.model_dump(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    def get(self) -> StudioSettings:
        return self._settings.model_copy()

    def update(self, patch: StudioSettingsUpdate) -> StudioSettings:
        data: dict[str, Any] = self._settings.model_dump()
        updates = patch.model_dump(exclude_none=True)
        if "gateway_url" in updates:
            updates["gateway_url"] = updates["gateway_url"].strip().rstrip("/")
        if "default_projects_dir" in updates:
            updates["default_projects_dir"] = updates["default_projects_dir"].strip()
        data.update(updates)
        self._settings = StudioSettings(**data)
        self._write(self._settings)
        return self.get()
