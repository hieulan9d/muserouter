from fastapi import APIRouter

from ...edit_v1 import routes as edit_v1_routes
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


def build_router(*, edit_only_service: bool = False) -> APIRouter:
    router = APIRouter()
    if edit_only_service:
        router.add_api_route("/healthz", health.healthz, methods=["GET"], tags=["health"])
        router.include_router(edit_v1_routes.router)
        router.include_router(edit_v1_routes.ui_router)
        router.include_router(edit_v1_routes.admin_router)
        return router
    for module in (health, models, chat, responses, images, videos, media, media_preflight, files, jobs, admin, admin_samples, gemini, dashboard):
        router.include_router(module.router)
    router.include_router(admin.events_router)
    router.include_router(edit_v1_routes.router)
    router.include_router(edit_v1_routes.ui_router)
    router.include_router(edit_v1_routes.admin_router)
    return router
