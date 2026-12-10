from __future__ import annotations

import base64
import json
import mimetypes
from collections.abc import AsyncIterator, Callable
from typing import Any
from urllib.parse import urljoin

import httpx

from .config import StudioSettings

MAX_REFERENCE_IMAGES = 4


class GatewayError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _extract_error_message(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if isinstance(err, str) and err:
                return err
            if body.get("detail"):
                return str(body["detail"])
            if body.get("message"):
                return str(body["message"])
    except ValueError:
        pass
    text = resp.text.strip()
    return text[:400] if text else f"Upstream gateway returned HTTP {resp.status_code}"


class GatewayClient:
    """Async HTTP client talking to the local muserouter OpenAI-compatible gateway."""

    def __init__(self, settings_getter: Callable[[], StudioSettings]) -> None:
        self._get_settings = settings_getter

    def _base_url(self) -> str:
        return self._get_settings().gateway_url.rstrip("/")

    def _headers(self) -> dict[str, str]:
        api_key = self._get_settings().api_key.strip()
        if api_key:
            return {"Authorization": f"Bearer {api_key}"}
        return {}

    async def health_and_models(self) -> tuple[bool, list[dict[str, Any]], str | None]:
        url = f"{self._base_url()}/v1/models"
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
                resp = await client.get(url, headers=self._headers())
            if resp.status_code >= 400:
                return False, [], _extract_error_message(resp)
            payload = resp.json()
            data = payload.get("data", []) if isinstance(payload, dict) else []
            return True, data if isinstance(data, list) else [], None
        except httpx.HTTPError as exc:
            return False, [], str(exc)

    async def download_media(self, url: str) -> tuple[bytes, str]:
        full_url = url if url.startswith(("http://", "https://")) else urljoin(
            self._base_url() + "/", url.lstrip("/")
        )
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(120.0), follow_redirects=True) as client:
                resp = await client.get(full_url, headers=self._headers())
        except httpx.HTTPError as exc:
            raise GatewayError(502, f"Failed to download media from gateway: {exc}") from exc
        if resp.status_code >= 400:
            raise GatewayError(resp.status_code, _extract_error_message(resp))
        ctype = resp.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if not ctype or ctype == "application/octet-stream":
            guessed, _ = mimetypes.guess_type(full_url.split("?", 1)[0])
            ctype = guessed or "application/octet-stream"
        return resp.content, ctype

    async def generate_image(
        self,
        *,
        prompt: str,
        model: str,
        size: str | None = None,
        reference_files: list[tuple[str, bytes, str]] | None = None,
    ) -> list[tuple[bytes, str, str | None]]:
        refs = reference_files or []
        if len(refs) > MAX_REFERENCE_IMAGES:
            raise GatewayError(
                400,
                f"At most {MAX_REFERENCE_IMAGES} reference images are supported per request",
            )

        timeout = httpx.Timeout(connect=15.0, read=300.0, write=60.0, pool=15.0)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                if not refs:
                    payload: dict[str, Any] = {
                        "prompt": prompt,
                        "model": model,
                        "response_format": "url",
                        "n": 1,
                    }
                    if size:
                        payload["size"] = size
                    resp = await client.post(
                        f"{self._base_url()}/v1/images/generations",
                        headers=self._headers(),
                        json=payload,
                    )
                else:
                    form_data: dict[str, str] = {
                        "prompt": prompt,
                        "model": model,
                        "response_format": "url",
                    }
                    if size:
                        form_data["size"] = size
                    files = [
                        ("image[]", (fname, data, mime))
                        for fname, data, mime in refs
                    ]
                    resp = await client.post(
                        f"{self._base_url()}/v1/images/edits",
                        headers=self._headers(),
                        data=form_data,
                        files=files,
                    )
        except httpx.HTTPError as exc:
            raise GatewayError(502, f"Gateway image request failed: {exc}") from exc

        if resp.status_code >= 400:
            raise GatewayError(resp.status_code, _extract_error_message(resp))

        body = resp.json()
        items = body.get("data", []) if isinstance(body, dict) else []
        if not items:
            raise GatewayError(502, "Gateway returned no image data")

        results: list[tuple[bytes, str, str | None]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            revised = item.get("revised_prompt")
            if item.get("b64_json"):
                raw_bytes = base64.b64decode(item["b64_json"])
                results.append((raw_bytes, "image/png", revised))
            elif item.get("url"):
                raw_bytes, mime = await self.download_media(str(item["url"]))
                if not mime.startswith("image/"):
                    mime = "image/png"
                results.append((raw_bytes, mime, revised))

        if not results:
            raise GatewayError(502, "Gateway returned empty image payload")
        return results

    async def create_video(
        self,
        *,
        prompt: str,
        model: str,
        size: str | None = None,
        duration: int | None = None,
        first_frame_data_url: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "prompt": prompt,
            "model": model,
        }
        if size:
            payload["size"] = size
        if duration is not None:
            payload["duration"] = duration
        if first_frame_data_url:
            payload["image"] = first_frame_data_url

        timeout = httpx.Timeout(connect=15.0, read=60.0, write=60.0, pool=15.0)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    f"{self._base_url()}/v1/videos",
                    headers=self._headers(),
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise GatewayError(502, f"Gateway video request failed: {exc}") from exc

        if resp.status_code >= 400:
            raise GatewayError(resp.status_code, _extract_error_message(resp))
        return resp.json()

    async def get_video_task(self, upstream_task_id: str) -> dict[str, Any]:
        timeout = httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(
                    f"{self._base_url()}/v1/videos/{upstream_task_id}",
                    headers=self._headers(),
                )
        except httpx.HTTPError as exc:
            raise GatewayError(502, f"Gateway video poll failed: {exc}") from exc

        if resp.status_code >= 400:
            raise GatewayError(resp.status_code, _extract_error_message(resp))
        return resp.json()

    async def chat_complete(
        self,
        *,
        messages: list[dict[str, Any]],
        model: str,
        user: str | None = None,
    ) -> str:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
        }
        if user:
            payload["user"] = user

        timeout = httpx.Timeout(connect=15.0, read=360.0, write=60.0, pool=15.0)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    f"{self._base_url()}/v1/chat/completions",
                    headers=self._headers(),
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise GatewayError(502, f"Gateway chat request failed: {exc}") from exc

        if resp.status_code >= 400:
            raise GatewayError(resp.status_code, _extract_error_message(resp))

        body = resp.json()
        choices = body.get("choices", []) if isinstance(body, dict) else []
        if not choices:
            raise GatewayError(502, "Gateway returned no chat choices")
        msg = choices[0].get("message", {})
        return str(msg.get("content") or "")

    async def chat_stream(
        self,
        *,
        messages: list[dict[str, Any]],
        model: str,
        user: str | None = None,
    ) -> AsyncIterator[str]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": True,
        }
        if user:
            payload["user"] = user

        timeout = httpx.Timeout(connect=15.0, read=360.0, write=60.0, pool=15.0)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream(
                    "POST",
                    f"{self._base_url()}/v1/chat/completions",
                    headers=self._headers(),
                    json=payload,
                ) as resp:
                    if resp.status_code >= 400:
                        await resp.aread()
                        raise GatewayError(resp.status_code, _extract_error_message(resp))
                    async for raw_line in resp.aiter_lines():
                        line = raw_line.strip()
                        if not line or line.startswith(":"):
                            continue
                        if not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except ValueError:
                            continue
                        if isinstance(chunk, dict) and chunk.get("error"):
                            err = chunk["error"]
                            msg = err.get("message") if isinstance(err, dict) else str(err)
                            raise GatewayError(502, msg or "Upstream stream error")
                        choices = chunk.get("choices", []) if isinstance(chunk, dict) else []
                        if choices:
                            delta = choices[0].get("delta", {})
                            content = delta.get("content")
                            if content:
                                yield str(content)
        except httpx.HTTPError as exc:
            raise GatewayError(502, f"Gateway chat stream failed: {exc}") from exc
