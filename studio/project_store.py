from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import threading
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .models import (
    CanvasEdge,
    CanvasNode,
    CanvasNodeType,
    CanvasState,
    CanvasViewport,
    ChatMessageRecord,
    ChatSession,
    ChatSummary,
    ImageAsset,
    ProjectCounts,
    ProjectDetail,
    ProjectMeta,
    ProjectSummary,
    ReferenceAsset,
    VideoAsset,
    VideoJob,
    VideoJobStatus,
    utc_now_iso,
)

PROJECT_META_FILENAME = "project.muse.json"
CANVAS_FILENAME = "canvas.json"
ALLOWED_ASSET_KINDS = ("refs", "images", "videos")
SUBDIRS = ("refs", "images", "videos", "chats")

_MIME_TO_EXT: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
}


class StoreError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _slugify(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", name.strip())
    cleaned = re.sub(r"\s+", "-", cleaned)
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-. ")
    return cleaned[:64] or "project"


def _ext_from_mime_or_name(mime_type: str | None, filename: str | None, default: str) -> str:
    if filename:
        suffix = Path(filename).suffix.lower()
        if suffix and len(suffix) <= 10 and re.fullmatch(r"\.[a-z0-9]+", suffix):
            return suffix
    if mime_type:
        base_mime = mime_type.split(";", 1)[0].strip().lower()
        if base_mime in _MIME_TO_EXT:
            return _MIME_TO_EXT[base_mime]
        guessed = mimetypes.guess_extension(base_mime)
        if guessed:
            return ".jpg" if guessed == ".jpe" else guessed
    return default


def _guess_mime(path_or_name: str, fallback: str = "application/octet-stream") -> str:
    mime, _ = mimetypes.guess_type(path_or_name)
    return mime or fallback


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _asset_url(project_id: str, kind: str, filename: str) -> str:
    return f"/api/projects/{project_id}/files/{kind}/{filename}"


class ProjectStore:
    """Manages folder-based Muse Studio projects, registry, assets, and chats."""

    def __init__(
        self,
        registry_path: Path,
        default_projects_dir_getter: Callable[[], Path],
    ) -> None:
        self.registry_path = registry_path
        self._get_default_projects_dir = default_projects_dir_getter
        self._lock = threading.RLock()

    # ---- Registry ----

    def _load_registry(self) -> dict[str, str]:
        if not self.registry_path.is_file():
            return {}
        try:
            raw = json.loads(self.registry_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                projects = raw.get("projects", raw)
                if isinstance(projects, dict):
                    return {str(k): str(v) for k, v in projects.items() if isinstance(v, str)}
        except (OSError, ValueError):
            pass
        return {}

    def _save_registry(self, mapping: dict[str, str]) -> None:
        _atomic_write_json(self.registry_path, {"projects": mapping})

    def _discover_default_projects(self, mapping: dict[str, str]) -> bool:
        """Scan default_projects_dir for folders with project.muse.json and register them."""
        root = self._get_default_projects_dir()
        if not root.is_dir():
            return False
        changed = False
        known_paths = {str(Path(p).resolve()).lower() for p in mapping.values()}
        try:
            entries = list(root.iterdir())
        except OSError:
            return False
        for entry in entries:
            if not entry.is_dir():
                continue
            meta_file = entry / PROJECT_META_FILENAME
            if not meta_file.is_file():
                continue
            resolved = str(entry.resolve())
            if resolved.lower() in known_paths:
                continue
            try:
                raw = json.loads(meta_file.read_text(encoding="utf-8"))
                pid = str(raw.get("id") or "")
                if not pid:
                    continue
                if pid not in mapping:
                    mapping[pid] = resolved
                    known_paths.add(resolved.lower())
                    changed = True
            except (OSError, ValueError):
                continue
        return changed

    def _ensure_subdirs(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        for sub in SUBDIRS:
            (folder / sub).mkdir(parents=True, exist_ok=True)

    def _meta_path(self, folder: Path) -> Path:
        return folder / PROJECT_META_FILENAME

    def _load_meta(self, folder: Path) -> ProjectMeta:
        meta_file = self._meta_path(folder)
        if not meta_file.is_file():
            raise StoreError(404, f"Project metadata not found in {folder}")
        try:
            raw = json.loads(meta_file.read_text(encoding="utf-8"))
            return ProjectMeta(**raw)
        except Exception as exc:
            raise StoreError(500, f"Failed to read project metadata: {exc}") from exc

    def _save_meta(self, folder: Path, meta: ProjectMeta) -> None:
        meta.updated_at = utc_now_iso()
        _atomic_write_json(self._meta_path(folder), meta.model_dump())

    def get_project_path(self, project_id: str) -> Path:
        with self._lock:
            mapping = self._load_registry()
            if project_id not in mapping:
                if self._discover_default_projects(mapping):
                    self._save_registry(mapping)
            raw_path = mapping.get(project_id)
            if not raw_path:
                raise StoreError(404, f"Project '{project_id}' not found")
            folder = Path(raw_path)
            if not folder.is_dir() or not self._meta_path(folder).is_file():
                raise StoreError(404, f"Project folder for '{project_id}' is missing on disk")
            return folder

    def _chat_summaries(self, folder: Path) -> list[ChatSummary]:
        chats_dir = folder / "chats"
        if not chats_dir.is_dir():
            return []
        items: list[ChatSummary] = []
        for f in chats_dir.glob("*.json"):
            try:
                session = ChatSession(**json.loads(f.read_text(encoding="utf-8")))
                items.append(
                    ChatSummary(
                        id=session.id,
                        title=session.title,
                        model=session.model,
                        message_count=len(session.messages),
                        created_at=session.created_at,
                        updated_at=session.updated_at,
                    )
                )
            except (OSError, ValueError):
                continue
        items.sort(key=lambda c: c.updated_at, reverse=True)
        return items

    def _build_counts(self, meta: ProjectMeta, chat_count: int) -> ProjectCounts:
        return ProjectCounts(
            references=len(meta.references),
            images=len(meta.images),
            videos=len(meta.videos),
            chats=chat_count,
        )

    def _build_summary(self, folder: Path, meta: ProjectMeta) -> ProjectSummary:
        chats = self._chat_summaries(folder)
        return ProjectSummary(
            id=meta.id,
            name=meta.name,
            description=meta.description,
            path=str(folder.resolve()),
            created_at=meta.created_at,
            updated_at=meta.updated_at,
            counts=self._build_counts(meta, len(chats)),
        )

    def _build_detail(self, folder: Path, meta: ProjectMeta) -> ProjectDetail:
        chats = self._chat_summaries(folder)
        return ProjectDetail(
            id=meta.id,
            name=meta.name,
            description=meta.description,
            path=str(folder.resolve()),
            created_at=meta.created_at,
            updated_at=meta.updated_at,
            counts=self._build_counts(meta, len(chats)),
            references=meta.references,
            images=meta.images,
            videos=meta.videos,
            video_jobs=meta.video_jobs,
            chats=chats,
        )

    # ---- Projects CRUD ----

    def list_projects(self) -> list[ProjectSummary]:
        with self._lock:
            mapping = self._load_registry()
            if self._discover_default_projects(mapping):
                self._save_registry(mapping)
            summaries: list[ProjectSummary] = []
            for _pid, raw_path in list(mapping.items()):
                folder = Path(raw_path)
                if not folder.is_dir() or not self._meta_path(folder).is_file():
                    continue
                try:
                    meta = self._load_meta(folder)
                    summaries.append(self._build_summary(folder, meta))
                except StoreError:
                    continue
            summaries.sort(key=lambda p: p.updated_at, reverse=True)
            return summaries

    def create_project(
        self,
        name: str,
        folder_path: str | None = None,
        description: str = "",
    ) -> ProjectDetail:
        with self._lock:
            clean_name = name.strip()
            if not clean_name:
                raise StoreError(400, "Project name cannot be empty")
            if folder_path and folder_path.strip():
                folder = Path(folder_path.strip()).expanduser().resolve()
            else:
                base_dir = self._get_default_projects_dir().resolve()
                base_dir.mkdir(parents=True, exist_ok=True)
                slug = _slugify(clean_name)
                candidate = base_dir / slug
                if candidate.exists():
                    candidate = base_dir / f"{slug}-{uuid.uuid4().hex[:6]}"
                folder = candidate

            if self._meta_path(folder).is_file():
                raise StoreError(
                    409,
                    f"Folder already contains a Muse Studio project: {folder}",
                )

            self._ensure_subdirs(folder)
            pid = f"proj_{uuid.uuid4().hex[:12]}"
            now = utc_now_iso()
            meta = ProjectMeta(
                id=pid,
                name=clean_name,
                description=description.strip(),
                created_at=now,
                updated_at=now,
            )
            self._save_meta(folder, meta)

            mapping = self._load_registry()
            mapping[pid] = str(folder.resolve())
            self._save_registry(mapping)
            return self._build_detail(folder, meta)

    def open_project(self, folder_path: str) -> ProjectDetail:
        with self._lock:
            folder = Path(folder_path.strip()).expanduser().resolve()
            if not folder.exists() or not folder.is_dir():
                raise StoreError(404, f"Folder not found: {folder}")

            self._ensure_subdirs(folder)
            meta_file = self._meta_path(folder)
            if meta_file.is_file():
                meta = self._load_meta(folder)
            else:
                now = utc_now_iso()
                meta = ProjectMeta(
                    id=f"proj_{uuid.uuid4().hex[:12]}",
                    name=folder.name or "Untitled Project",
                    description="",
                    created_at=now,
                    updated_at=now,
                )
                self._save_meta(folder, meta)

            mapping = self._load_registry()
            resolved_str = str(folder.resolve())
            # Deduplicate if this exact path was somehow registered under another ID
            for existing_id, existing_path in list(mapping.items()):
                if (
                    existing_id != meta.id
                    and str(Path(existing_path).resolve()).lower() == resolved_str.lower()
                ):
                    del mapping[existing_id]
            mapping[meta.id] = resolved_str
            self._save_registry(mapping)
            return self._build_detail(folder, meta)

    def get_project_detail(self, project_id: str) -> ProjectDetail:
        with self._lock:
            folder = self.get_project_path(project_id)
            meta = self._load_meta(folder)
            return self._build_detail(folder, meta)

    def update_project(
        self,
        project_id: str,
        name: str | None = None,
        description: str | None = None,
    ) -> ProjectDetail:
        with self._lock:
            folder = self.get_project_path(project_id)
            meta = self._load_meta(folder)
            if name is not None:
                clean = name.strip()
                if not clean:
                    raise StoreError(400, "Project name cannot be empty")
                meta.name = clean
            if description is not None:
                meta.description = description.strip()
            self._save_meta(folder, meta)
            return self._build_detail(folder, meta)

    def delete_project(self, project_id: str, delete_files: bool = False) -> dict[str, Any]:
        with self._lock:
            mapping = self._load_registry()
            if project_id not in mapping:
                if self._discover_default_projects(mapping):
                    self._save_registry(mapping)
            raw_path = mapping.get(project_id)
            if not raw_path:
                raise StoreError(404, f"Project '{project_id}' not found")

            folder = Path(raw_path).resolve()
            del mapping[project_id]
            self._save_registry(mapping)

            deleted_on_disk = False
            if delete_files and folder.is_dir():
                if folder.parent == folder:
                    raise StoreError(400, "Refusing to delete filesystem root")
                shutil.rmtree(folder)
                deleted_on_disk = True

            return {
                "id": project_id,
                "deleted": True,
                "deleted_files": deleted_on_disk,
            }

    # ---- Safe file serving ----

    def resolve_asset_path(self, project_id: str, kind: str, filename: str) -> Path:
        if kind not in ALLOWED_ASSET_KINDS:
            raise StoreError(400, f"Invalid asset kind '{kind}'")
        if (
            not filename
            or "/" in filename
            or "\\" in filename
            or "\x00" in filename
            or ".." in filename
            or Path(filename).name != filename
        ):
            raise StoreError(400, "Invalid filename")
        folder = self.get_project_path(project_id)
        kind_dir = (folder / kind).resolve()
        target = (kind_dir / filename).resolve()
        try:
            target.relative_to(kind_dir)
        except ValueError as exc:
            raise StoreError(400, "Invalid file path") from exc
        if not target.is_file():
            raise StoreError(404, f"File '{filename}' not found")
        return target

    # ---- References ----

    def list_references(self, project_id: str) -> list[ReferenceAsset]:
        with self._lock:
            folder = self.get_project_path(project_id)
            return self._load_meta(folder).references

    def add_reference_bytes(
        self,
        project_id: str,
        data: bytes,
        original_filename: str | None = None,
        mime_type: str | None = None,
        label: str = "",
        tag: str = "",
    ) -> ReferenceAsset:
        if not data:
            raise StoreError(400, "Uploaded file is empty")
        with self._lock:
            folder = self.get_project_path(project_id)
            self._ensure_subdirs(folder)
            meta = self._load_meta(folder)

            ref_id = f"ref_{uuid.uuid4().hex[:12]}"
            ext = _ext_from_mime_or_name(mime_type, original_filename, ".png")
            filename = f"{ref_id}{ext}"
            target = folder / "refs" / filename
            target.write_bytes(data)

            resolved_mime = (
                mime_type
                if mime_type and mime_type.startswith("image/")
                else _guess_mime(filename, "image/png")
            )
            default_label = (
                label.strip()
                or (Path(original_filename).stem if original_filename else ref_id)
            )
            asset = ReferenceAsset(
                id=ref_id,
                filename=filename,
                url=_asset_url(project_id, "refs", filename),
                label=default_label,
                tag=tag.strip(),
                mime_type=resolved_mime,
                size_bytes=len(data),
            )
            meta.references.insert(0, asset)
            self._save_meta(folder, meta)
            return asset

    def add_reference_from_path(
        self,
        project_id: str,
        file_path: str,
        label: str = "",
        tag: str = "",
    ) -> ReferenceAsset:
        src = Path(file_path.strip()).expanduser().resolve()
        if not src.is_file():
            raise StoreError(404, f"Local file not found: {src}")
        try:
            data = src.read_bytes()
        except OSError as exc:
            raise StoreError(400, f"Cannot read local file: {exc}") from exc
        mime = _guess_mime(src.name, "image/png")
        return self.add_reference_bytes(
            project_id=project_id,
            data=data,
            original_filename=src.name,
            mime_type=mime,
            label=label,
            tag=tag,
        )

    def update_reference(
        self,
        project_id: str,
        ref_id: str,
        label: str | None = None,
        tag: str | None = None,
    ) -> ReferenceAsset:
        with self._lock:
            folder = self.get_project_path(project_id)
            meta = self._load_meta(folder)
            for ref in meta.references:
                if ref.id == ref_id:
                    if label is not None:
                        ref.label = label.strip()
                    if tag is not None:
                        ref.tag = tag.strip()
                    self._save_meta(folder, meta)
                    return ref
            raise StoreError(404, f"Reference '{ref_id}' not found")

    def delete_reference(self, project_id: str, ref_id: str) -> ReferenceAsset:
        with self._lock:
            folder = self.get_project_path(project_id)
            meta = self._load_meta(folder)
            idx = next((i for i, r in enumerate(meta.references) if r.id == ref_id), None)
            if idx is None:
                raise StoreError(404, f"Reference '{ref_id}' not found")
            removed = meta.references.pop(idx)
            file_path = folder / "refs" / removed.filename
            if file_path.is_file():
                try:
                    file_path.unlink()
                except OSError:
                    pass
            self._save_meta(folder, meta)
            return removed

    def get_reference_file(self, project_id: str, ref_id: str) -> tuple[ReferenceAsset, Path]:
        with self._lock:
            folder = self.get_project_path(project_id)
            meta = self._load_meta(folder)
            for ref in meta.references:
                if ref.id == ref_id:
                    path = folder / "refs" / ref.filename
                    if not path.is_file():
                        raise StoreError(404, f"Reference file missing on disk: {ref.filename}")
                    return ref, path
            raise StoreError(404, f"Reference '{ref_id}' not found")

    # ---- Images ----

    def list_images(self, project_id: str) -> list[ImageAsset]:
        with self._lock:
            folder = self.get_project_path(project_id)
            return self._load_meta(folder).images

    def add_image_bytes(
        self,
        project_id: str,
        data: bytes,
        mime_type: str,
        prompt: str,
        model: str,
        size: str | None = None,
        resolution: str | None = None,
        reference_ids: list[str] | None = None,
        revised_prompt: str | None = None,
    ) -> ImageAsset:
        with self._lock:
            folder = self.get_project_path(project_id)
            self._ensure_subdirs(folder)
            meta = self._load_meta(folder)

            img_id = f"img_{uuid.uuid4().hex[:12]}"
            ext = _ext_from_mime_or_name(mime_type, None, ".png")
            filename = f"{img_id}{ext}"
            target = folder / "images" / filename
            target.write_bytes(data)

            asset = ImageAsset(
                id=img_id,
                filename=filename,
                url=_asset_url(project_id, "images", filename),
                prompt=prompt,
                revised_prompt=revised_prompt,
                model=model,
                size=size,
                resolution=resolution,
                reference_ids=list(reference_ids or []),
                mime_type=mime_type or _guess_mime(filename, "image/png"),
                size_bytes=len(data),
            )
            meta.images.insert(0, asset)
            self._save_meta(folder, meta)
            return asset

    def get_image_file(self, project_id: str, image_id: str) -> tuple[ImageAsset, Path]:
        with self._lock:
            folder = self.get_project_path(project_id)
            meta = self._load_meta(folder)
            for img in meta.images:
                if img.id == image_id:
                    path = folder / "images" / img.filename
                    if not path.is_file():
                        raise StoreError(404, f"Image file missing on disk: {img.filename}")
                    return img, path
            raise StoreError(404, f"Image '{image_id}' not found")

    def promote_image_to_reference(
        self,
        project_id: str,
        image_id: str,
        label: str = "",
        tag: str = "",
    ) -> ReferenceAsset:
        img, path = self.get_image_file(project_id, image_id)
        data = path.read_bytes()
        default_label = label.strip() or img.prompt[:48].strip() or img.id
        return self.add_reference_bytes(
            project_id=project_id,
            data=data,
            original_filename=img.filename,
            mime_type=img.mime_type,
            label=default_label,
            tag=tag,
        )

    def delete_image(self, project_id: str, image_id: str) -> ImageAsset:
        with self._lock:
            folder = self.get_project_path(project_id)
            meta = self._load_meta(folder)
            idx = next((i for i, img in enumerate(meta.images) if img.id == image_id), None)
            if idx is None:
                raise StoreError(404, f"Image '{image_id}' not found")
            removed = meta.images.pop(idx)
            file_path = folder / "images" / removed.filename
            if file_path.is_file():
                try:
                    file_path.unlink()
                except OSError:
                    pass
            self._save_meta(folder, meta)
            return removed

    # ---- Videos & Video Jobs ----

    def list_videos(self, project_id: str) -> tuple[list[VideoAsset], list[VideoJob]]:
        with self._lock:
            folder = self.get_project_path(project_id)
            meta = self._load_meta(folder)
            return meta.videos, meta.video_jobs

    def create_video_job(
        self,
        project_id: str,
        upstream_task_id: str | None,
        prompt: str,
        model: str,
        size: str | None = None,
        duration: int | None = None,
        source_reference_id: str | None = None,
        source_image_id: str | None = None,
        status: VideoJobStatus = "queued",
        progress: int = 0,
    ) -> VideoJob:
        with self._lock:
            folder = self.get_project_path(project_id)
            meta = self._load_meta(folder)
            now = utc_now_iso()
            job = VideoJob(
                id=f"vjob_{uuid.uuid4().hex[:12]}",
                project_id=project_id,
                upstream_task_id=upstream_task_id,
                status=status,
                progress=progress,
                prompt=prompt,
                model=model,
                size=size,
                duration=duration,
                source_reference_id=source_reference_id,
                source_image_id=source_image_id,
                created_at=now,
                updated_at=now,
            )
            meta.video_jobs.insert(0, job)
            if len(meta.video_jobs) > 100:
                meta.video_jobs = meta.video_jobs[:100]
            self._save_meta(folder, meta)
            return job

    def get_video_job(self, project_id: str, job_id: str) -> VideoJob:
        with self._lock:
            folder = self.get_project_path(project_id)
            meta = self._load_meta(folder)
            for job in meta.video_jobs:
                if job.id == job_id:
                    return job
            raise StoreError(404, f"Video job '{job_id}' not found")

    def update_video_job(
        self,
        project_id: str,
        job_id: str,
        *,
        status: VideoJobStatus | None = None,
        progress: int | None = None,
        error: str | None = None,
        video: VideoAsset | None = None,
    ) -> VideoJob:
        with self._lock:
            folder = self.get_project_path(project_id)
            meta = self._load_meta(folder)
            for job in meta.video_jobs:
                if job.id == job_id:
                    if status is not None:
                        job.status = status
                    if progress is not None:
                        job.progress = progress
                    if error is not None:
                        job.error = error
                    if video is not None:
                        job.video = video
                    job.updated_at = utc_now_iso()
                    self._save_meta(folder, meta)
                    return job
            raise StoreError(404, f"Video job '{job_id}' not found")

    def add_video_bytes(
        self,
        project_id: str,
        data: bytes,
        mime_type: str,
        prompt: str,
        model: str,
        size: str | None = None,
        duration: int | None = None,
        source_reference_id: str | None = None,
        source_image_id: str | None = None,
        width: int | None = None,
        height: int | None = None,
    ) -> VideoAsset:
        with self._lock:
            folder = self.get_project_path(project_id)
            self._ensure_subdirs(folder)
            meta = self._load_meta(folder)

            vid_id = f"vid_{uuid.uuid4().hex[:12]}"
            ext = _ext_from_mime_or_name(mime_type, None, ".mp4")
            filename = f"{vid_id}{ext}"
            target = folder / "videos" / filename
            target.write_bytes(data)

            asset = VideoAsset(
                id=vid_id,
                filename=filename,
                url=_asset_url(project_id, "videos", filename),
                prompt=prompt,
                model=model,
                size=size,
                duration=duration,
                source_reference_id=source_reference_id,
                source_image_id=source_image_id,
                mime_type=mime_type or _guess_mime(filename, "video/mp4"),
                size_bytes=len(data),
                width=width,
                height=height,
            )
            meta.videos.insert(0, asset)
            self._save_meta(folder, meta)
            return asset

    def delete_video(self, project_id: str, video_id: str) -> VideoAsset:
        with self._lock:
            folder = self.get_project_path(project_id)
            meta = self._load_meta(folder)
            idx = next((i for i, v in enumerate(meta.videos) if v.id == video_id), None)
            if idx is None:
                raise StoreError(404, f"Video '{video_id}' not found")
            removed = meta.videos.pop(idx)
            file_path = folder / "videos" / removed.filename
            if file_path.is_file():
                try:
                    file_path.unlink()
                except OSError:
                    pass
            self._save_meta(folder, meta)
            return removed

    # ---- Chats ----

    def _chat_path(self, folder: Path, chat_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", chat_id):
            raise StoreError(400, f"Invalid chat id '{chat_id}'")
        return folder / "chats" / f"{chat_id}.json"

    def list_chats(self, project_id: str) -> list[ChatSummary]:
        with self._lock:
            folder = self.get_project_path(project_id)
            return self._chat_summaries(folder)

    def create_chat(
        self,
        project_id: str,
        title: str | None = None,
        system_prompt: str = "",
        model: str = "muse-chat",
    ) -> ChatSession:
        with self._lock:
            folder = self.get_project_path(project_id)
            self._ensure_subdirs(folder)
            chat_id = f"chat_{uuid.uuid4().hex[:12]}"
            now = utc_now_iso()
            session = ChatSession(
                id=chat_id,
                title=(title or "").strip() or "New Chat",
                system_prompt=system_prompt.strip(),
                model=model,
                messages=[],
                created_at=now,
                updated_at=now,
            )
            _atomic_write_json(self._chat_path(folder, chat_id), session.model_dump())
            return session

    def get_chat(self, project_id: str, chat_id: str) -> ChatSession:
        with self._lock:
            folder = self.get_project_path(project_id)
            path = self._chat_path(folder, chat_id)
            if not path.is_file():
                raise StoreError(404, f"Chat '{chat_id}' not found")
            try:
                return ChatSession(**json.loads(path.read_text(encoding="utf-8")))
            except Exception as exc:
                raise StoreError(500, f"Failed to load chat '{chat_id}': {exc}") from exc

    def save_chat(self, project_id: str, session: ChatSession) -> ChatSession:
        with self._lock:
            folder = self.get_project_path(project_id)
            session.updated_at = utc_now_iso()
            _atomic_write_json(self._chat_path(folder, session.id), session.model_dump())
            return session

    def append_chat_message(
        self,
        project_id: str,
        chat_id: str,
        message: ChatMessageRecord,
        auto_title: bool = False,
    ) -> ChatSession:
        with self._lock:
            session = self.get_chat(project_id, chat_id)
            session.messages.append(message)
            if (
                auto_title
                and message.role == "user"
                and session.title == "New Chat"
                and message.content.strip()
            ):
                first_line = message.content.strip().splitlines()[0]
                session.title = first_line[:60] + ("..." if len(first_line) > 60 else "")
            return self.save_chat(project_id, session)

    def delete_chat(self, project_id: str, chat_id: str) -> dict[str, Any]:
        with self._lock:
            folder = self.get_project_path(project_id)
            path = self._chat_path(folder, chat_id)
            if not path.is_file():
                raise StoreError(404, f"Chat '{chat_id}' not found")
            path.unlink()
            return {"id": chat_id, "deleted": True}

    # ---- Infinite Canvas (canvas.json) ----

    def _canvas_path(self, folder: Path) -> Path:
        return folder / CANVAS_FILENAME

    @staticmethod
    def _ref_node_id(ref_id: str) -> str:
        return f"node_ref_{ref_id}"

    @staticmethod
    def _img_node_id(image_id: str) -> str:
        return f"node_img_{image_id}"

    @staticmethod
    def _vid_node_id(video_or_job_id: str) -> str:
        return f"node_vid_{video_or_job_id}"

    @staticmethod
    def _ref_node_data(ref: ReferenceAsset) -> dict[str, Any]:
        return {
            "asset_id": ref.id,
            "ref_id": ref.id,
            "filename": ref.filename,
            "url": ref.url,
            "label": ref.label,
            "tag": ref.tag,
        }

    @staticmethod
    def _img_node_data(img: ImageAsset) -> dict[str, Any]:
        return {
            "asset_id": img.id,
            "image_id": img.id,
            "filename": img.filename,
            "url": img.url,
            "prompt": img.prompt,
            "model": img.model,
            "size": img.size,
            "resolution": img.resolution,
            "reference_ids": list(img.reference_ids),
        }

    @staticmethod
    def _video_job_node_data(job: VideoJob) -> dict[str, Any]:
        return {
            "job_id": job.id,
            "video_id": job.video.id if job.video else None,
            "asset_id": job.video.id if job.video else job.id,
            "url": job.video.url if job.video else None,
            "filename": job.video.filename if job.video else None,
            "prompt": job.prompt,
            "model": job.model,
            "size": job.size,
            "duration": job.duration,
            "status": job.status,
            "progress": job.progress,
            "error": job.error,
            "source_reference_id": job.source_reference_id,
            "source_image_id": job.source_image_id,
        }

    @staticmethod
    def _video_asset_node_data(vid: VideoAsset) -> dict[str, Any]:
        return {
            "job_id": None,
            "video_id": vid.id,
            "asset_id": vid.id,
            "url": vid.url,
            "filename": vid.filename,
            "prompt": vid.prompt,
            "model": vid.model,
            "size": vid.size,
            "duration": vid.duration,
            "status": "succeeded",
            "progress": 100,
            "error": None,
            "source_reference_id": vid.source_reference_id,
            "source_image_id": vid.source_image_id,
        }

    @staticmethod
    def _overlaps(
        nodes: list[CanvasNode],
        x: float,
        y: float,
        width: float,
        height: float,
        pad: float = 24.0,
    ) -> bool:
        for n in nodes:
            if (
                x < n.x + n.width + pad
                and x + width + pad > n.x
                and y < n.y + n.height + pad
                and y + height + pad > n.y
            ):
                return True
        return False

    def _find_next_position(
        self,
        nodes: list[CanvasNode],
        node_type: CanvasNodeType,
        width: float = 280.0,
        height: float = 260.0,
        source_node_ids: list[str] | None = None,
    ) -> tuple[float, float]:
        if source_node_ids:
            by_id = {n.id: n for n in nodes}
            sources = [by_id[sid] for sid in source_node_ids if sid in by_id]
            if sources:
                base_x = max(s.x + s.width for s in sources) + 100.0
                base_y = sum(s.y for s in sources) / len(sources)
                y = base_y
                for _ in range(30):
                    if not self._overlaps(nodes, base_x, y, width, height):
                        return round(base_x, 1), round(y, 1)
                    y += height + 40.0
                return round(base_x, 1), round(y, 1)

        col_x_map: dict[str, float] = {
            "reference": 60.0,
            "note": 60.0,
            "image": 440.0,
            "video": 820.0,
        }
        base_x = col_x_map.get(node_type, 440.0)
        y = 60.0
        for _ in range(50):
            if not self._overlaps(nodes, base_x, y, width, height):
                return round(base_x, 1), round(y, 1)
            y += height + 40.0
        return round(base_x, 1), round(y, 1)

    def _seed_canvas_from_meta(self, meta: ProjectMeta) -> CanvasState:
        nodes: list[CanvasNode] = []
        edges: list[CanvasEdge] = []
        node_ids: set[str] = set()

        for idx, ref in enumerate(reversed(meta.references)):
            nid = self._ref_node_id(ref.id)
            nodes.append(
                CanvasNode(
                    id=nid,
                    type="reference",
                    x=60.0,
                    y=60.0 + idx * 300.0,
                    width=260.0,
                    height=240.0,
                    data=self._ref_node_data(ref),
                )
            )
            node_ids.add(nid)

        for idx, img in enumerate(reversed(meta.images)):
            nid = self._img_node_id(img.id)
            nodes.append(
                CanvasNode(
                    id=nid,
                    type="image",
                    x=440.0,
                    y=60.0 + idx * 320.0,
                    width=280.0,
                    height=280.0,
                    data=self._img_node_data(img),
                )
            )
            node_ids.add(nid)
            for ref_id in img.reference_ids:
                src_id = self._ref_node_id(ref_id)
                if src_id in node_ids:
                    edges.append(
                        CanvasEdge(
                            id=f"edge_{uuid.uuid4().hex[:10]}",
                            source=src_id,
                            target=nid,
                            label="ref",
                        )
                    )

        linked_video_ids: set[str] = set()
        vid_idx = 0
        for job in reversed(meta.video_jobs):
            nid = self._vid_node_id(job.id)
            if job.video:
                linked_video_ids.add(job.video.id)
            nodes.append(
                CanvasNode(
                    id=nid,
                    type="video",
                    x=820.0,
                    y=60.0 + vid_idx * 320.0,
                    width=300.0,
                    height=280.0,
                    data=self._video_job_node_data(job),
                )
            )
            node_ids.add(nid)
            vid_idx += 1
            src_id: str | None = None
            if job.source_image_id:
                cand = self._img_node_id(job.source_image_id)
                if cand in node_ids:
                    src_id = cand
            elif job.source_reference_id:
                cand = self._ref_node_id(job.source_reference_id)
                if cand in node_ids:
                    src_id = cand
            if src_id:
                edges.append(
                    CanvasEdge(
                        id=f"edge_{uuid.uuid4().hex[:10]}",
                        source=src_id,
                        target=nid,
                        label="first_frame",
                    )
                )

        for vid in reversed(meta.videos):
            if vid.id in linked_video_ids:
                continue
            nid = self._vid_node_id(vid.id)
            nodes.append(
                CanvasNode(
                    id=nid,
                    type="video",
                    x=820.0,
                    y=60.0 + vid_idx * 320.0,
                    width=300.0,
                    height=280.0,
                    data=self._video_asset_node_data(vid),
                )
            )
            node_ids.add(nid)
            vid_idx += 1

        return CanvasState(nodes=nodes, edges=edges, viewport=CanvasViewport())

    def _load_or_seed_canvas(self, folder: Path) -> CanvasState:
        cpath = self._canvas_path(folder)
        if cpath.is_file():
            try:
                return CanvasState(**json.loads(cpath.read_text(encoding="utf-8")))
            except Exception:
                pass
        meta = self._load_meta(folder)
        state = self._seed_canvas_from_meta(meta)
        _atomic_write_json(cpath, state.model_dump())
        return state

    def _save_canvas_state(self, folder: Path, state: CanvasState) -> CanvasState:
        state.updated_at = utc_now_iso()
        _atomic_write_json(self._canvas_path(folder), state.model_dump())
        return state

    def get_canvas(self, project_id: str) -> CanvasState:
        with self._lock:
            folder = self.get_project_path(project_id)
            return self._load_or_seed_canvas(folder)

    def save_canvas(
        self,
        project_id: str,
        nodes: list[CanvasNode],
        edges: list[CanvasEdge],
        viewport: CanvasViewport,
    ) -> CanvasState:
        with self._lock:
            folder = self.get_project_path(project_id)
            state = CanvasState(nodes=nodes, edges=edges, viewport=viewport)
            return self._save_canvas_state(folder, state)

    def add_canvas_node(
        self,
        project_id: str,
        node_type: CanvasNodeType,
        *,
        node_id: str | None = None,
        x: float | None = None,
        y: float | None = None,
        width: float = 280.0,
        height: float = 260.0,
        data: dict[str, Any] | None = None,
    ) -> CanvasNode:
        with self._lock:
            folder = self.get_project_path(project_id)
            state = self._load_or_seed_canvas(folder)
            nid = (node_id or "").strip() or f"node_{uuid.uuid4().hex[:10]}"
            if any(n.id == nid for n in state.nodes):
                raise StoreError(409, f"Canvas node '{nid}' already exists")
            if x is None or y is None:
                auto_x, auto_y = self._find_next_position(state.nodes, node_type, width, height)
                px = auto_x if x is None else x
                py = auto_y if y is None else y
            else:
                px, py = x, y
            node = CanvasNode(
                id=nid,
                type=node_type,
                x=px,
                y=py,
                width=width,
                height=height,
                data=dict(data or {}),
            )
            state.nodes.append(node)
            self._save_canvas_state(folder, state)
            return node

    def update_canvas_node(
        self,
        project_id: str,
        node_id: str,
        *,
        x: float | None = None,
        y: float | None = None,
        width: float | None = None,
        height: float | None = None,
        data: dict[str, Any] | None = None,
    ) -> CanvasNode:
        with self._lock:
            folder = self.get_project_path(project_id)
            state = self._load_or_seed_canvas(folder)
            for node in state.nodes:
                if node.id == node_id:
                    if x is not None:
                        node.x = x
                    if y is not None:
                        node.y = y
                    if width is not None:
                        node.width = width
                    if height is not None:
                        node.height = height
                    if data is not None:
                        node.data = {**node.data, **data}
                    self._save_canvas_state(folder, state)
                    return node
            raise StoreError(404, f"Canvas node '{node_id}' not found")

    def delete_canvas_node(self, project_id: str, node_id: str) -> dict[str, Any]:
        with self._lock:
            folder = self.get_project_path(project_id)
            state = self._load_or_seed_canvas(folder)
            idx = next((i for i, n in enumerate(state.nodes) if n.id == node_id), None)
            if idx is None:
                raise StoreError(404, f"Canvas node '{node_id}' not found")
            state.nodes.pop(idx)
            state.edges = [
                e for e in state.edges if e.source != node_id and e.target != node_id
            ]
            self._save_canvas_state(folder, state)
            return {"id": node_id, "deleted": True}

    def add_canvas_edge(
        self,
        project_id: str,
        source: str,
        target: str,
        *,
        label: str = "",
        edge_id: str | None = None,
    ) -> CanvasEdge:
        with self._lock:
            folder = self.get_project_path(project_id)
            state = self._load_or_seed_canvas(folder)
            node_ids = {n.id for n in state.nodes}
            if source not in node_ids:
                raise StoreError(404, f"Source canvas node '{source}' not found")
            if target not in node_ids:
                raise StoreError(404, f"Target canvas node '{target}' not found")
            if source == target:
                raise StoreError(400, "Cannot connect a canvas node to itself")
            for existing in state.edges:
                if existing.source == source and existing.target == target:
                    if label:
                        existing.label = label
                        self._save_canvas_state(folder, state)
                    return existing
            edge = CanvasEdge(
                id=(edge_id or "").strip() or f"edge_{uuid.uuid4().hex[:10]}",
                source=source,
                target=target,
                label=label.strip(),
            )
            state.edges.append(edge)
            self._save_canvas_state(folder, state)
            return edge

    def delete_canvas_edge(self, project_id: str, edge_id: str) -> dict[str, Any]:
        with self._lock:
            folder = self.get_project_path(project_id)
            state = self._load_or_seed_canvas(folder)
            idx = next((i for i, e in enumerate(state.edges) if e.id == edge_id), None)
            if idx is None:
                raise StoreError(404, f"Canvas edge '{edge_id}' not found")
            state.edges.pop(idx)
            self._save_canvas_state(folder, state)
            return {"id": edge_id, "deleted": True}

    def _ensure_edge(self, state: CanvasState, source: str, target: str, label: str) -> None:
        node_ids = {n.id for n in state.nodes}
        if source not in node_ids or target not in node_ids or source == target:
            return
        if any(e.source == source and e.target == target for e in state.edges):
            return
        state.edges.append(
            CanvasEdge(
                id=f"edge_{uuid.uuid4().hex[:10]}",
                source=source,
                target=target,
                label=label,
            )
        )

    def sync_reference_to_canvas(
        self,
        project_id: str,
        ref: ReferenceAsset,
        *,
        canvas_x: float | None = None,
        canvas_y: float | None = None,
    ) -> CanvasState:
        with self._lock:
            folder = self.get_project_path(project_id)
            state = self._load_or_seed_canvas(folder)
            nid = self._ref_node_id(ref.id)
            data = self._ref_node_data(ref)
            existing = next((n for n in state.nodes if n.id == nid), None)
            if existing:
                existing.data.update(data)
                if canvas_x is not None:
                    existing.x = canvas_x
                if canvas_y is not None:
                    existing.y = canvas_y
            else:
                if canvas_x is None or canvas_y is None:
                    ax, ay = self._find_next_position(state.nodes, "reference", 260.0, 240.0)
                    px = ax if canvas_x is None else canvas_x
                    py = ay if canvas_y is None else canvas_y
                else:
                    px, py = canvas_x, canvas_y
                state.nodes.append(
                    CanvasNode(
                        id=nid,
                        type="reference",
                        x=px,
                        y=py,
                        width=260.0,
                        height=240.0,
                        data=data,
                    )
                )
            return self._save_canvas_state(folder, state)

    def sync_image_to_canvas(
        self,
        project_id: str,
        img: ImageAsset,
        *,
        canvas_x: float | None = None,
        canvas_y: float | None = None,
    ) -> CanvasState:
        with self._lock:
            folder = self.get_project_path(project_id)
            state = self._load_or_seed_canvas(folder)
            nid = self._img_node_id(img.id)
            source_ids = [self._ref_node_id(rid) for rid in img.reference_ids]
            data = self._img_node_data(img)
            existing = next((n for n in state.nodes if n.id == nid), None)
            if existing:
                existing.data.update(data)
                if canvas_x is not None:
                    existing.x = canvas_x
                if canvas_y is not None:
                    existing.y = canvas_y
            else:
                if canvas_x is None or canvas_y is None:
                    ax, ay = self._find_next_position(
                        state.nodes, "image", 280.0, 280.0, source_node_ids=source_ids
                    )
                    px = ax if canvas_x is None else canvas_x
                    py = ay if canvas_y is None else canvas_y
                else:
                    px, py = canvas_x, canvas_y
                state.nodes.append(
                    CanvasNode(
                        id=nid,
                        type="image",
                        x=px,
                        y=py,
                        width=280.0,
                        height=280.0,
                        data=data,
                    )
                )
            for sid in source_ids:
                self._ensure_edge(state, sid, nid, "ref")
            return self._save_canvas_state(folder, state)

    def sync_video_job_to_canvas(
        self,
        project_id: str,
        job: VideoJob,
        *,
        canvas_x: float | None = None,
        canvas_y: float | None = None,
    ) -> CanvasState:
        with self._lock:
            folder = self.get_project_path(project_id)
            state = self._load_or_seed_canvas(folder)
            nid = self._vid_node_id(job.id)
            source_ids: list[str] = []
            if job.source_image_id:
                source_ids.append(self._img_node_id(job.source_image_id))
            if job.source_reference_id:
                source_ids.append(self._ref_node_id(job.source_reference_id))
            data = self._video_job_node_data(job)
            existing = next((n for n in state.nodes if n.id == nid), None)
            if existing:
                existing.data.update(data)
                if canvas_x is not None:
                    existing.x = canvas_x
                if canvas_y is not None:
                    existing.y = canvas_y
            else:
                if canvas_x is None or canvas_y is None:
                    ax, ay = self._find_next_position(
                        state.nodes, "video", 300.0, 280.0, source_node_ids=source_ids
                    )
                    px = ax if canvas_x is None else canvas_x
                    py = ay if canvas_y is None else canvas_y
                else:
                    px, py = canvas_x, canvas_y
                state.nodes.append(
                    CanvasNode(
                        id=nid,
                        type="video",
                        x=px,
                        y=py,
                        width=300.0,
                        height=280.0,
                        data=data,
                    )
                )
            for sid in source_ids:
                self._ensure_edge(state, sid, nid, "first_frame")
            return self._save_canvas_state(folder, state)

    def remove_asset_nodes_from_canvas(
        self,
        project_id: str,
        *,
        ref_id: str | None = None,
        image_id: str | None = None,
        video_id: str | None = None,
    ) -> CanvasState | None:
        with self._lock:
            folder = self.get_project_path(project_id)
            if not self._canvas_path(folder).is_file():
                return None
            state = self._load_or_seed_canvas(folder)
            remove_ids: set[str] = set()
            if ref_id:
                remove_ids.add(self._ref_node_id(ref_id))
            if image_id:
                remove_ids.add(self._img_node_id(image_id))
            if video_id:
                remove_ids.add(self._vid_node_id(video_id))
                for n in state.nodes:
                    if n.type == "video" and n.data.get("video_id") == video_id:
                        remove_ids.add(n.id)
            before = len(state.nodes)
            state.nodes = [n for n in state.nodes if n.id not in remove_ids]
            if len(state.nodes) == before:
                return None
            state.edges = [
                e for e in state.edges
                if e.source not in remove_ids and e.target not in remove_ids
            ]
            return self._save_canvas_state(folder, state)
