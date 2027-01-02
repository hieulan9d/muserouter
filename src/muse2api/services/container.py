"""Service container wired once at startup and stored on ``app.state.services``."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from ..accounts.edit_reserved import EditReservedAccounts
from ..accounts.pool import AccountPool
from ..accounts.proxy_store import ProxyStore
from ..accounts.store import JsonAccountStore
from ..auth.keys import KeyStore
from ..config import Settings
from ..core.matting import Matting
from ..core.media import MediaStore
from ..drivers.base import MuseDriver
from ..drivers.registry import create_driver
from ..edit_v2.auth import default_payos_secret
from ..edit_v2.browser_pool import EditSandboxBrowserPool, RealCDPBackend
from ..edit_v2.executor import EditV2Executor, MuseCloudV2Executor, SandboxDeterministicExecutor
from ..edit_v2.service import EditV2Service
from ..licensing import LicenseManager
from ..updater import UpdateManager
from .browser_login import BrowserLoginManager
from .error_report import ErrorReport
from .events import EventBus
from .gateway import Gateway
from .gemini import GeminiService
from .request_log import RequestLog, current_record
from .resources import ResourceController
from .tasks import Task, TaskManager
from .uploads import UploadStore


@dataclass
class Services:
    settings: Settings
    driver: MuseDriver
    pool: AccountPool
    gateway: Gateway
    tasks: TaskManager
    media: MediaStore
    private_media: MediaStore
    uploads: UploadStore
    matting: Matting
    keys: KeyStore
    requests: RequestLog
    proxies: ProxyStore
    browser_login: BrowserLoginManager
    license: LicenseManager
    updater: UpdateManager
    events: EventBus
    resources: ResourceController
    errors: ErrorReport
    gemini: GeminiService | None = None
    edit_v2: EditV2Service | None = None

    @classmethod
    def build(cls, settings: Settings, driver: MuseDriver | None = None) -> Services:
        settings.ensure_dirs()
        driver = driver or create_driver(settings)
        resources = ResourceController(settings.data_dir)
        if "tab_idle_timeout" not in settings.model_fields_set or (settings.data_dir / "resources.json").exists():
            settings.tab_idle_timeout = resources.effective_idle_seconds
        if settings.max_open_tabs > 0 and settings.max_open_tabs < resources.effective_max_concurrent + 4:
            settings.max_open_tabs = resources.effective_max_concurrent + 4
        pool = AccountPool(
            JsonAccountStore(settings.accounts_file),
            strategy=settings.pool_strategy,
            max_concurrency=settings.account_max_concurrency,
            cooldown=settings.account_cooldown,
            acquire_timeout=settings.pool_acquire_timeout,
        )
        edit_reserved: EditReservedAccounts | None = None
        if not getattr(settings, "edit_only_service", False):
            extra = [Path(p.strip()) for p in settings.edit_reserved_dbs.split(";") if p.strip()]
            edit_reserved = EditReservedAccounts([
                settings.data_dir / "edit_v2.db", settings.data_dir / "edit_release" / "edit_v2.db", *extra,
            ])
            pool.reserved = edit_reserved.__contains__
        requests = RequestLog(settings.requests_db)
        proxies = ProxyStore(settings.proxies_file)
        driver.resolve_proxy = proxies.resolve

        async def record_outcome(task: Task) -> None:
            if task.error or task.status.value == "cancelled":
                events.finish_job(task.id, status=task.status.value,
                                  error=(task.error or {}).get("message", "cancelled"))
            record = current_record.get()
            await requests.finish_task(task.id, task.status.value, task.updated_at,
                                       (task.error or {}).get("message"),
                                       record.get("account_id") if record else None)

        license_mgr = LicenseManager(settings)
        updater = UpdateManager(settings, license_mgr, auto_restart=(settings.driver != "mock"))
        events = EventBus()
        media = MediaStore(settings.media_dir)
        private_root = settings.data_dir / "v2-results"
        private_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        private_media = MediaStore(private_root)

        errors = ErrorReport(settings.data_dir / "error-report.json")
        pool.on_error = lambda acc, exc: errors.error("muse", acc, exc)

        def _env_bool(env_key: str, configured: bool | None, default: bool) -> bool:
            raw = os.environ.get(env_key)
            if raw is not None and raw.strip() != "":
                return raw.strip().lower() in ("1", "true", "yes", "on")
            if configured is not None:
                return bool(configured)
            return default

        raw_edit_mode = (os.environ.get("MUSE2API_EDIT_V2_EXECUTOR") or settings.edit_v2_executor or "auto").strip().lower()
        auto_browser_muse = raw_edit_mode == "auto" and settings.driver == "browser"
        edit_mode = "muse" if auto_browser_muse else ("muse" if raw_edit_mode == "muse" else "sandbox")
        edit_executor: EditV2Executor
        if edit_mode == "muse":
            skill_agent_on = _env_bool(
                "MUSE2API_EDIT_SKILL_AGENT_ENABLED",
                settings.edit_skill_agent_enabled,
                auto_browser_muse,
            )
            browser_pool = None
            if skill_agent_on:
                cdp_port = int(os.environ.get("MUSE2API_EDIT_CDP_PORT") or settings.edit_cdp_port or 19225)
                env_prof = os.environ.get("MUSE2API_EDIT_BROWSER_PROFILE_DIR", "").strip()
                prof_dir = (
                    Path(env_prof)
                    if env_prof
                    else (settings.edit_browser_profile_dir or (settings.data_dir / "edit-browser-profile"))
                )
                backend = RealCDPBackend(
                    cdp_port=cdp_port,
                    profile_dir=prof_dir,
                    headless=_env_bool("MUSE2API_EDIT_HEADLESS", settings.edit_headless, True),
                    chromium_path=settings.chromium_path,
                )
                browser_pool = EditSandboxBrowserPool(
                    backend=backend,
                    max_tabs=int(os.environ.get("MUSE2API_EDIT_MAX_TABS") or settings.edit_max_tabs or 6),
                    idle_ttl_sec=float(os.environ.get("MUSE2API_EDIT_IDLE_TTL_SEC") or settings.edit_idle_ttl_sec or 240.0),
                    reaper_interval_sec=float(
                        os.environ.get("MUSE2API_EDIT_REAPER_INTERVAL_SEC") or settings.edit_reaper_interval_sec or 15.0
                    ),
                )
            default_env = "production" if auto_browser_muse else "staging"
            edit_env = (
                os.environ.get("MUSE2API_EDIT_V2_ENVIRONMENT", "").strip()
                or settings.edit_v2_environment.strip()
                or default_env
            )
            edit_executor = MuseCloudV2Executor(
                environment=edit_env,
                multilayer_enabled=_env_bool(
                    "MUSE2API_EDIT_V2_MUSE_MULTILAYER_ENABLED",
                    settings.edit_v2_muse_multilayer_enabled,
                    auto_browser_muse,
                ),
                skills_enabled=_env_bool(
                    "MUSE2API_EDIT_V2_MUSE_SKILLS_ENABLED",
                    settings.edit_v2_muse_skills_enabled,
                    True,
                ),
                cleanup_enabled=_env_bool(
                    "MUSE2API_EDIT_V2_MUSE_CLEANUP_ENABLED",
                    settings.edit_v2_muse_cleanup_enabled,
                    auto_browser_muse,
                ),
                skill_agent_enabled=skill_agent_on,
                browser_pool=browser_pool,
            )
        else:
            edit_executor = SandboxDeterministicExecutor(settings.data_dir / "edit_v2_exec")
        revision = (
            os.environ.get("MUSE2API_EDIT_V2_REVISION", "").strip()
            or settings.edit_v2_revision.strip()
            or "v3.2-skill-agent"
        )
        edit_v2 = EditV2Service(
            settings.data_dir,
            executor=edit_executor,
            revision=revision,
            payos_secret=default_payos_secret(
                settings.effective_admin_key,
                configured=settings.edit_v2_payos_secret or settings.edit_payos_secret,
            ),
            events=events,
            on_job_finish=requests.finish_task,
        )
        if edit_reserved is not None:
            edit_v2.on_account_claim = lambda _ref, _claimed: edit_reserved.invalidate()
        return cls(
            settings=settings,
            driver=driver,
            pool=pool,
            gateway=Gateway(pool, driver, max_failover=settings.max_failover, events=events, resources=resources),
            tasks=TaskManager(settings.tasks_file, on_finish=record_outcome, resources=resources, media=media,
                              private_media=private_media,
                              reconcile=getattr(driver, "reconcile_media", None)),
            resources=resources,
            media=media,
            private_media=private_media,
            uploads=UploadStore(settings.data_dir / "v2-uploads" / "references.db"),
            matting=Matting(settings.matting_model),
            keys=KeyStore(settings.keys_file),
            requests=requests,
            proxies=proxies,
            browser_login=BrowserLoginManager(settings, pool, proxies, driver),
            license=license_mgr,
            updater=updater,
            events=events,
            errors=errors,
            gemini=GeminiService(settings, events, errors) if settings.gemini_enabled else None,
            edit_v2=edit_v2,
        )
