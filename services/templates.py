"""A student's saved school templates: the uploaded file kept exactly as uploaded (private storage bucket) and its row (migrations/022).

The web app asks the API; the API checks the login (main.get_authenticated_user_id) and reads and writes as the server role, always for
that one user. A saved template is only ever the student's own copy: scan reports keep their own headings, so deleting a template here
never touches a report."""
import asyncio
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from services import template_check
from services.db_service import DatabasePersistenceService

logger = logging.getLogger("resync.templates")

TABLE = "saved_template"
BUCKET = "saved-templates"
FIELDS = ("saved_template_id, saved_template_name, saved_template_department, saved_template_institution, saved_template_file_name, "
          "saved_template_file_size, saved_template_content_type, saved_template_chapters, saved_template_created_at, saved_template_updated_at")
CONTENT_TYPES = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "txt": "text/plain; charset=utf-8"}
MAX_NAME = 120
MAX_HEADING = 300
SETUP_MESSAGE = "Saved templates are not set up on the server yet. Your template was not saved."
NOT_FOUND = "This template was not found. It may have been deleted."
NAME_TAKEN = "You already have a template with this name. Choose another name."


class TemplateError(Exception):
    """A refusal the person can act on; `status` is the HTTP code main.py answers with."""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def _clean(value: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", value).strip()[:limit] if isinstance(value, str) else ""


def clean_name(value: Any) -> str:
    name = _clean(value, MAX_NAME + 1)
    if not name:
        raise TemplateError("Give the template a name.")
    if len(name) > MAX_NAME:
        raise TemplateError(f"The name can have at most {MAX_NAME} characters.")
    return name


def clean_optional(value: Any, label: str) -> Optional[str]:
    text = _clean(value, MAX_NAME + 1)
    if len(text) > MAX_NAME:
        raise TemplateError(f"The {label} can have at most {MAX_NAME} characters.")
    return text or None


def clean_chapters(value: Any) -> List[Dict[str, Any]]:
    """The chapters as read from the file in the browser: only titles and section names, as text."""
    if not isinstance(value, list):
        raise TemplateError("The template's headings could not be read.")
    chapters = []
    for chapter in value:
        if not isinstance(chapter, dict) or not isinstance(chapter.get("sections", []), list):
            raise TemplateError("The template's headings could not be read.")
        title = _clean(chapter.get("title"), MAX_HEADING)
        sections = [text for text in (_clean(section, MAX_HEADING) for section in chapter.get("sections", [])) if text]
        if title or sections:
            chapters.append({"title": title, "sections": sections})
    return chapters


def _file_kind(file_name: str) -> str:
    lowered = (file_name or "").lower()
    if lowered.endswith(".docx"):
        return "docx"
    if lowered.endswith(".txt"):
        return "txt"
    raise TemplateError(template_check.UNREADABLE_MESSAGE)


def _safe_file_name(file_name: str, kind: str) -> str:
    stem = re.sub(r"[^\w .()\-]", "_", (file_name or "template").rsplit("/", 1)[-1].rsplit("\\", 1)[-1], flags=re.UNICODE).strip(" .") or "template"
    return stem if stem.lower().endswith("." + kind) else f"{stem}.{kind}"


def public_view(row: Dict[str, Any]) -> Dict[str, Any]:
    """A template as the app shows it. The storage path stays on the server."""
    return {
        "id": row["saved_template_id"],
        "name": row["saved_template_name"],
        "department": row.get("saved_template_department"),
        "institution": row.get("saved_template_institution"),
        "file_name": row["saved_template_file_name"],
        "file_size": row["saved_template_file_size"],
        "chapters": row.get("saved_template_chapters") or [],
        "created_at": row["saved_template_created_at"],
        "updated_at": row["saved_template_updated_at"],
    }


def _is_missing_setup(exc: BaseException) -> bool:
    text = f"{type(exc).__name__} {exc}".lower()
    return any(mark in text for mark in ("pgrst205", "pgrst204", "42p01", "does not exist", "could not find the table", "bucket not found"))


def _is_duplicate(exc: BaseException) -> bool:
    text = f"{exc}".lower()
    return "23505" in text or "duplicate key" in text or "saved_template_name_once" in text


class TemplateService:
    @staticmethod
    def _client():
        return DatabasePersistenceService.get_client()

    @classmethod
    async def _run(cls, work):
        try:
            return await asyncio.to_thread(work)
        except TemplateError:
            raise
        except Exception as exc:
            if _is_missing_setup(exc):
                logger.error("saved templates are not set up: %s", str(exc)[:200])
                raise TemplateError(SETUP_MESSAGE, 503) from exc
            if _is_duplicate(exc):
                raise TemplateError(NAME_TAKEN, 409) from exc
            logger.error("saved templates failed: %s: %s", type(exc).__name__, str(exc)[:200])
            raise TemplateError("We could not reach your saved templates. Please try again.", 503) from exc

    @classmethod
    async def list_for_user(cls, user_id: str) -> List[Dict[str, Any]]:
        client = cls._client()

        def work():
            rows = client.table(TABLE).select(FIELDS).eq("user_id", user_id).order("saved_template_created_at", desc=True).execute().data
            return [public_view(row) for row in rows or []]
        return await cls._run(work)

    @classmethod
    async def create(cls, user_id: str, *, name: Any, department: Any, institution: Any, file_name: str, data: bytes, chapters: Any) -> Dict[str, Any]:
        name = clean_name(name)
        department = clean_optional(department, "department")
        institution = clean_optional(institution, "institution")
        chapters = clean_chapters(chapters)
        kind = _file_kind(file_name)
        reason = await asyncio.to_thread(template_check.template_refusal, data, file_name)
        if reason:
            raise TemplateError(reason)
        template_id = str(uuid.uuid4())
        safe_name = _safe_file_name(file_name, kind)
        path = f"{user_id}/{template_id}/{safe_name}"
        client = cls._client()

        def work():
            taken = client.table(TABLE).select("saved_template_id, saved_template_name").eq("user_id", user_id).execute().data or []
            if any(row["saved_template_name"].strip().lower() == name.lower() for row in taken):
                raise TemplateError(NAME_TAKEN, 409)
            client.storage.from_(BUCKET).upload(path, bytes(data), {"content-type": CONTENT_TYPES[kind], "upsert": "false"})
            try:
                inserted = client.table(TABLE).insert({
                    "saved_template_id": template_id, "user_id": user_id, "saved_template_name": name,
                    "saved_template_department": department, "saved_template_institution": institution,
                    "saved_template_file_name": safe_name, "saved_template_file_path": path, "saved_template_file_size": len(data),
                    "saved_template_content_type": CONTENT_TYPES[kind], "saved_template_chapters": chapters,
                }).execute().data
            except Exception:
                try:
                    client.storage.from_(BUCKET).remove([path])   # no row: do not leave the file behind
                except Exception:
                    logger.warning("could not remove an orphaned template file")
                raise
            return public_view(inserted[0])
        return await cls._run(work)

    @classmethod
    async def update(cls, user_id: str, template_id: str, changes: Dict[str, Any]) -> Dict[str, Any]:
        """Rename, or change the department or institution. Only the fields given are changed; the file is never touched."""
        values: Dict[str, Any] = {}
        if "name" in changes:
            values["saved_template_name"] = clean_name(changes["name"])
        if "department" in changes:
            values["saved_template_department"] = clean_optional(changes["department"], "department")
        if "institution" in changes:
            values["saved_template_institution"] = clean_optional(changes["institution"], "institution")
        if not values:
            raise TemplateError("There is nothing to change.")
        client = cls._client()

        def work():
            if "saved_template_name" in values:
                others = client.table(TABLE).select("saved_template_id, saved_template_name").eq("user_id", user_id).execute().data or []
                if any(row["saved_template_id"] != template_id and row["saved_template_name"].strip().lower() == values["saved_template_name"].lower() for row in others):
                    raise TemplateError(NAME_TAKEN, 409)
            updated = client.table(TABLE).update({**values, "saved_template_updated_at": datetime.now(timezone.utc).isoformat()}).eq("saved_template_id", template_id).eq("user_id", user_id).execute().data
            if not updated:
                raise TemplateError(NOT_FOUND, 404)
            return public_view(updated[0])
        return await cls._run(work)

    @classmethod
    async def delete(cls, user_id: str, template_id: str) -> None:
        client = cls._client()

        def work():
            found = client.table(TABLE).select("saved_template_id, saved_template_file_path").eq("saved_template_id", template_id).eq("user_id", user_id).execute().data
            if not found:
                raise TemplateError(NOT_FOUND, 404)
            client.table(TABLE).delete().eq("saved_template_id", template_id).eq("user_id", user_id).execute()
            try:
                client.storage.from_(BUCKET).remove([found[0]["saved_template_file_path"]])
            except Exception:
                logger.warning("template row deleted but its file could not be removed")
        await cls._run(work)

    @classmethod
    async def file(cls, user_id: str, template_id: str) -> Tuple[bytes, str, str]:
        """(bytes, content type, file name): the file exactly as it was uploaded."""
        client = cls._client()

        def work():
            found = client.table(TABLE).select("saved_template_file_path, saved_template_content_type, saved_template_file_name").eq("saved_template_id", template_id).eq("user_id", user_id).execute().data
            if not found:
                raise TemplateError(NOT_FOUND, 404)
            row = found[0]
            return client.storage.from_(BUCKET).download(row["saved_template_file_path"]), row["saved_template_content_type"], row["saved_template_file_name"]
        return await cls._run(work)


template_service = TemplateService()
