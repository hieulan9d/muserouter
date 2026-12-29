"""Service container wired once at startup and stored on ``app.state.services``."""

from __future__ import annotations

from dataclasses import dataclass

from ..accounts.pool import AccountPool
from ..accounts.proxy_store import ProxyStore
from ..accounts.store import JsonAccountStore
from ..auth.keys import KeyStore
from ..config import Settings
from ..core.matting import Matting
from ..core.media import MediaStore
from ..drivers.base import MuseDriver
from ..drivers.registry import create_driver
from ..edit_v1 import EditV1Service, LocalVietnameseASRWorker, MockEditExecutor, MuseCloudEditExecutor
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
    edit_v1: EditV1Service
    gemini: GeminiService | None = None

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
        asr_worker = LocalVietnameseASRWorker()
        dedicated_driver = None
        if settings.edit_executor == "muse":
            if settings.edit_cdp_port is not None or settings.edit_profile_dir is not None:
                from ..drivers.browser.driver import BrowserDriver

                edit_settings = settings.model_copy(update={
                    "driver": "browser",
                    "cdp_port": settings.edit_cdp_port or settings.cdp_port,
                    "browser_profile_dir": settings.edit_profile_dir or settings.browser_profile_dir,
                })
                dedicated_driver = BrowserDriver(edit_settings)
                dedicated_driver.resolve_proxy = proxies.resolve
                edit_executor = MuseCloudEditExecutor(dedicated_driver, asr_worker=asr_worker)
            else:
                edit_executor = MuseCloudEditExecutor(driver, asr_worker=asr_worker)
        else:
            edit_executor = MockEditExecutor(asr_worker=asr_worker)

        def _resolve_dedicated_account(account_ref: str):
            acc = pool.get(account_ref)
            if acc is not None:
                return acc
            if settings.accounts_file.is_file():
                import json as _json
                from ..accounts.model import Account as _Account

                try:
                    raw = _json.loads(settings.accounts_file.read_text(encoding="utf-8"))
                    for item in raw:
                        if isinstance(item, dict) and item.get("id") == account_ref:
                            return _Account.model_validate(item)
                except Exception:
                    return None
            return None

        edit_v1 = EditV1Service(
            settings.data_dir,
            executor=edit_executor,
            asr_worker=asr_worker,
            account_resolver=_resolve_dedicated_account,
            admin_test_only=settings.edit_admin_test_only,
            public_customer_enabled=settings.edit_public_customer_enabled,
            dedicated_driver=dedicated_driver,
        )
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
            edit_v1=edit_v1,
            gemini=GeminiService(settings, events, errors) if settings.gemini_enabled else None,
        )
