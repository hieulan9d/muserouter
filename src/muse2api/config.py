"""Runtime configuration, loaded from environment variables (prefix ``MUSE2API_``) and ``.env``."""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DriverName = Literal["mock", "browser", "http"]
PoolStrategyName = Literal["round_robin", "lru", "affinity"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MUSE2API_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- server ---
    host: str = "127.0.0.1"
    port: int = 18610
    log_level: str = "INFO"
    public_base: str = Field(
        default="",
        description="Externally reachable base URL used when building media links. "
        "Empty means derive from the incoming request.",
    )

    # --- auth ---
    api_key: str = Field(default="", description="Bearer key for /v1/*. Auto-generated if empty.")
    admin_key: str = Field(default="", description="Bearer key for /admin/*. Falls back to api_key.")

    # --- storage ---
    data_dir: Path = Path("data")
    request_log_retention_days: float = Field(
        default=14, description="Days of /v1/* request history kept in data/requests.db.",
    )
    media_retention_days: float = Field(
        default=14, description="Days generated media files are kept in data/media. "
        "0 disables automatic cleanup.",
    )
    sample_video_reuse_enabled: bool = Field(
        default=False,
        description="Enable reference_video_ids reuse on /v1/media/preflight and /v1/videos (default OFF).",
    )
    sample_video_ttl_seconds: int = Field(
        default=7 * 86400,
        description="Default TTL in seconds for admin-managed sample videos.",
    )

    # --- upstream driver ---
    driver: DriverName = "mock"
    site_url: str = "https://muse.ai"
    edit_executor: Literal["mock", "muse"] = Field(
        default="mock",
        description="Muse Edit V1 executor backend: 'mock' (staging deterministic) or 'muse' (Muse Cloud).",
    )
    edit_cdp_port: int | None = Field(
        default=None,
        description="Optional dedicated Chromium CDP port for Muse Edit V1 when edit_executor='muse'.",
    )
    edit_profile_dir: Path | None = Field(
        default=None,
        description="Optional dedicated Chromium profile directory for Muse Edit V1 when edit_executor='muse'.",
    )
    edit_admin_test_only: bool = Field(
        default=True,
        description="Keep Muse Edit V1 marked admin_test_only until server-side generative lock is guaranteed.",
    )
    edit_public_customer_enabled: bool = Field(
        default=False,
        description="Whether public customer traffic is enabled on Muse Edit V1.",
    )
    edit_only_service: bool = Field(
        default=False,
        description="When True, expose ONLY /v1/edit/* and /healthz (block all Admin and Shared routes).",
    )

    # --- Gemini web (chat models gemini-web*, admin key only), next to the driver above ---
    gemini_enabled: bool = False
    gemini_browser_path: str = Field(
        default="", description="Browser for Gemini profiles. Empty: Brave, else Chrome/Chromium.",
    )
    gemini_profiles_dir: Path = Field(
        default=Path(), description="Signed-in browser profiles. Empty: data/gemini-profiles.",
    )
    gemini_cdp_port: int = Field(
        default=19310, description="First DevTools port; each further Gemini account takes the next.",
    )
    gemini_max_tabs: int = Field(
        default=1, description="Parallel chats per Gemini account; further requests queue. "
        "Above 1, some messages were left without a reply in testing.",
    )

    # browser driver
    chromium_path: str = ""
    cdp_port: int = 19210
    headless: bool = True
    browser_proxy: str = Field(
        default="",
        description="Proxy for the browser only, e.g. socks5://127.0.0.1:10808 or http://10.144.1.10:8080. "
        "Python's own calls (session renewal) follow http_proxy/https_proxy instead.",
    )
    browser_profile_dir: Path | None = None
    page_ready_timeout: float = 45.0
    warm_threads: int = Field(
        default=0,
        description="Pre-started muse.ai threads kept per account. A new thread takes muse.ai "
        "20-40s to answer its first message, a started one about 5s, so a chat that opens a new "
        "thread goes into a warm one instead. Each costs one extra short message of quota. "
        "Opt in explicitly; requires MUSE2API_ACCOUNT_MAX_CONCURRENCY of at least 2. "
        "Leave at 0 for no-submit readiness checks.",
    )
    warm_prompt: str = Field(default="Hi", description="Message that starts a warm thread.")
    tab_idle_timeout: float = Field(
        default=300.0,
        description="Seconds an idle browser tab is kept open before closing to save RAM/CPU; 0 disables.",
    )
    max_open_tabs: int = Field(
        default=10,
        description="Maximum total open browser tabs across all accounts; oldest idle tab is evicted when reached. 0 = unlimited.",
    )

    # --- timeouts (seconds) ---
    chat_timeout: float = 300.0
    first_token_timeout: float = 75.0
    stream_heartbeat_interval: float = Field(
        default=0.0,
        description="SSE ': keepalive' comment interval while waiting for the first "
        "stream token; 0 disables. Keeps idle clients/proxies from timing out.",
    )
    image_timeout: float = 240.0
    video_timeout: float = 600.0

    # --- account pool ---
    pool_strategy: PoolStrategyName = "affinity"
    pool_acquire_timeout: float = 60.0
    account_max_concurrency: int = 4
    account_cooldown: float = 120.0
    max_failover: int = 2

    # --- background removal (images with background="transparent") ---
    matting_model: str = Field(
        default="birefnet-general",
        description="rembg model used to cut out the subject, e.g. birefnet-general "
        "(best) or birefnet-general-lite (faster).",
    )

    # --- keepalive (session renewal) ---
    keepalive_enabled: bool = True
    keepalive_interval: float = 600

    # --- licensing & updates ---
    license_url: str = Field(
        default="https://htmediakey.click",
        description="License and OTA update gateway base URL.",
    )
    license_key: str = Field(
        default="",
        description="MuseRouter license key (MSR-XXXX-XXXX). Also stored in data/license.json.",
    )
    license_enforce: bool = Field(
        default=True,
        description="Require an active license for /v1/* when not running the mock driver.",
    )

    @field_validator("browser_profile_dir", "edit_profile_dir", mode="before")
    @classmethod
    def _blank_profile_dir_is_unset(cls, value: object) -> object:
        """``.env.example`` ships ``MUSE2API_BROWSER_PROFILE_DIR=``; ``Path("")`` would be the
        working directory, so Chrome would scatter its profile across the repo root."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def accounts_file(self) -> Path:
        return self.data_dir / "accounts.json"

    @property
    def proxies_file(self) -> Path:
        return self.data_dir / "proxies.json"

    @property
    def tasks_file(self) -> Path:
        return self.data_dir / "tasks.json"

    @property
    def key_file(self) -> Path:
        return self.data_dir / "api_key"

    @property
    def admin_key_file(self) -> Path:
        return self.data_dir / "admin_key"

    @property
    def keys_file(self) -> Path:
        return self.data_dir / "keys.json"

    @property
    def requests_db(self) -> Path:
        return self.data_dir / "requests.db"

    @property
    def license_file(self) -> Path:
        return self.data_dir / "license.json"

    @property
    def profile_dir(self) -> Path:
        # Absolute: Chrome on Windows treats a relative --user-data-dir as its default
        # profile, and then never opens the DevTools port.
        return (self.browser_profile_dir or (self.data_dir / "browser-profile")).resolve()

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.media_dir):
            d.mkdir(parents=True, exist_ok=True)

    def resolve_api_key(self) -> str:
        """Return the configured key, or load/generate a persistent one under ``data_dir``."""
        if self.api_key:
            return self.api_key
        self.ensure_dirs()
        if self.key_file.is_file():
            key = self.key_file.read_text(encoding="utf-8").strip()
            if key:
                self.api_key = key
                return key
        key = "m2a-" + secrets.token_urlsafe(24)
        self.key_file.write_text(key + "\n", encoding="utf-8")
        self.key_file.chmod(0o600)
        self.api_key = key
        return key

    def resolve_admin_key(self) -> str:
        """Load persisted admin key from ``data/admin_key`` if present."""
        if self.admin_key_file.is_file():
            stored = self.admin_key_file.read_text(encoding="utf-8").strip()
            if stored:
                self.admin_key = stored
                return stored
        return self.effective_admin_key

    def save_admin_key(self, new_key: str) -> str:
        """Persist a new admin key to ``data/admin_key`` and activate it immediately."""
        cleaned = new_key.strip()
        if len(cleaned) < 6 or any(c.isspace() for c in cleaned):
            message = "admin key must be at least 6 characters with no spaces"
            raise ValueError(message)
        self.ensure_dirs()
        self.admin_key_file.write_text(cleaned + "\n", encoding="utf-8")
        self.admin_key_file.chmod(0o600)
        self.admin_key = cleaned
        return cleaned

    @property
    def effective_admin_key(self) -> str:
        return self.admin_key or self.api_key


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
