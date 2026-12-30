from fastapi import APIRouter

from ...edit_v2 import routes as edit_v2
from . import (
    admin,
    admin_samples,
    chat,
    dashboard,
    files,
    gemini,
    health,
    images,
    jobs,
    media,
    media_preflight,
    models,
    responses,
    videos,
)


def build_router() -> APIRouter:
    router = APIRouter()
    for module in (health, models, chat, responses, images, videos, media, media_preflight, files, jobs, admin, admin_samples, gemini, dashboard, edit_v2):
        router.include_router(module.router)
    router.include_router(admin.events_router)
    return router
