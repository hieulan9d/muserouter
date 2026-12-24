import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from ...core.models import (
    ALIASES,
    GEMINI_IMAGE,
    GEMINI_MAX_REFERENCES,
    GEMINI_MODELS,
    IMAGE_V2,
    MEDIA_V2,
    MODELS,
    V2_RATIOS,
)
from ...core.video_duration import MAX_SECONDS, MIN_SECONDS
from ...services.container import Services
from ..deps import gemini_allowed, get_services, require_api_key

router = APIRouter(tags=["models"], dependencies=[Depends(require_api_key)])

_CREATED = int(time.time())


@router.get("/v1/models")
async def list_models(request: Request, svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    """V2 catalogue is not authorization: exact inputs are checked again at dispatch."""
    data: list[dict[str, Any]] = [
        {"id": m.id, "object": "model", "created": _CREATED, "owned_by": m.owned_by, "kind": m.kind}
        for m in MODELS.values()
    ]
    for item in data:
        model = item["id"]
        if model in ("muse-video", "muse-image"):
            video = model == "muse-video"
            item["contract"] = {
                "scope": "router_ceilings_not_provider_grants", "selection": "automatic",
                "preflight": True, "uploaded_files": True, "authenticated_result": False,
                "max_images": 10, "max_videos": 5 if video else 0, "max_audios": 5 if video else 0,
                "image_field_max": 1 if video else 4,
                **({"reference_video_ids": svc.settings.sample_video_reuse_enabled} if video else {}),
            }
        if model not in MEDIA_V2:
            continue
        image = model == IMAGE_V2
        mock = svc.driver.name == "mock" and not svc.driver.requires_account
        available = svc.gateway.media_available(model)
        item.update(
            available=available, verification="mock" if mock else "verified" if available else "unverified",
            contract={"scope": "router_ceilings_not_provider_grants",
                      "preflight": True, "uploaded_files": True, "authenticated_result": True,
                      "ratios": V2_RATIOS, "max_images": 10, "requires_exact_combination": True,
                      **({"n": 1} if image else {"min_seconds": MIN_SECONDS, "max_seconds": MAX_SECONDS,
                                                 "allow_auto": True,
                                                 "max_videos": 5, "max_audios": 5,
                                                 "reference_video_ids": svc.settings.sample_video_reuse_enabled}),
                      **({"max_total_files": 10} if mock else {})},
        )
    video = next(item for item in data if item["id"] == "muse-video")
    data.append({**video, "id": "muse", "alias_of": "muse-video"})
    data += [
        {"id": alias, "object": "model", "created": _CREATED, "owned_by": "muse",
         "kind": MODELS[target].kind, "alias_of": target}
        for alias, target in ALIASES.items()
    ]
    if svc.gemini and gemini_allowed(request):
        data += [{"id": m.id, "object": "model", "created": _CREATED, "owned_by": m.owned_by,
                  "kind": m.kind,
                  **({"contract": {"ratios": V2_RATIOS, "max_images": GEMINI_MAX_REFERENCES, "n": 1}}
                     if m.id == GEMINI_IMAGE else {})} for m in GEMINI_MODELS.values()]
    return {"object": "list", "data": data}
