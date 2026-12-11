"""Downloads kept on disk, so a failure, a cancel or closing the app never means starting over.

Each download is a folder under ``paths.JOBS_DIR``::

    <job id>/job.json          what is being downloaded (chapters, selectors, book data…)
    <job id>/cover.jpg         the cover, when there is one
    <job id>/chapters/N.json   one file per chapter already read ({"html", "chars"})
"""

import json
import os
import shutil
import time
import uuid
from pathlib import Path

import paths

FINISHED_KEEP_DAYS = 14


def new_id() -> str:
    return uuid.uuid4().hex[:10]


def job_dir(job_id: str) -> Path:
    if not job_id.isalnum():  # ids come from the page: never let one point outside the jobs folder
        raise ValueError("bad job id")
    return paths.JOBS_DIR / job_id


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


META_FIELDS = ("id", "created", "chapters", "content_selector", "book", "site", "source", "output", "finished", "has_cover", "wanted")


def save_meta(job: dict) -> None:
    job["updated"] = time.time()
    meta = {key: job[key] for key in META_FIELDS if key in job}
    meta["updated"] = job["updated"]
    _write_json(job_dir(job["id"]) / "job.json", meta)


def save_cover(job: dict, jpeg: bytes | None) -> None:
    path = job_dir(job["id"]) / "cover.jpg"
    if jpeg:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(jpeg)
        job["has_cover"] = True
    else:
        path.unlink(missing_ok=True)
        job["has_cover"] = False


def load_cover(job: dict) -> bytes | None:
    if not job.get("has_cover"):
        return None
    try:
        return (job_dir(job["id"]) / "cover.jpg").read_bytes()
    except OSError:
        return None


def save_chapter(job: dict, index: int, result: dict) -> None:
    _write_json(job_dir(job["id"]) / "chapters" / f"{index}.json", {"html": result["html"], "chars": result["chars"]})


def _chapter_files(directory: Path):
    return [p for p in (directory / "chapters").glob("*.json") if p.stem.isdigit()]


def load(job_id: str) -> dict | None:
    """The whole job, with the chapters already read. ``None`` if it does not exist."""
    try:
        directory = job_dir(job_id)
    except ValueError:
        return None
    meta = _read_json(directory / "job.json")
    if not isinstance(meta, dict) or not isinstance(meta.get("chapters"), list):
        return None
    job = dict(meta)
    job["results"] = {}
    for path in _chapter_files(directory):
        data = _read_json(path)
        if isinstance(data, dict) and "html" in data and int(path.stem) < len(job["chapters"]):
            job["results"][int(path.stem)] = {"html": data["html"], "chars": int(data.get("chars", 0))}
    job["failures"] = {}
    return job


def unfinished() -> list[dict]:
    """Short descriptions of the downloads that were left half-way, newest first."""
    found = []
    if not paths.JOBS_DIR.exists():
        return found
    for directory in paths.JOBS_DIR.iterdir():
        meta = _read_json(directory / "job.json") if directory.is_dir() else None
        if not isinstance(meta, dict) or meta.get("finished") or not isinstance(meta.get("chapters"), list):
            continue
        saved = len(_chapter_files(directory))
        total = len(meta["chapters"])
        if saved >= total:
            continue
        found.append({
            "id": meta.get("id", directory.name),
            "title": meta.get("book", {}).get("title", ""),
            "site_name": meta.get("source", {}).get("site_name", ""),
            "saved": saved,
            "total": total,
            "updated": meta.get("updated", 0),
        })
    return sorted(found, key=lambda item: item["updated"], reverse=True)


def delete(job_id: str) -> None:
    try:
        shutil.rmtree(job_dir(job_id), ignore_errors=True)
    except ValueError:
        pass


def prune_finished() -> None:
    """Remove the working files of books finished more than ``FINISHED_KEEP_DAYS`` ago (the EPUB stays)."""
    if not paths.JOBS_DIR.exists():
        return
    limit = time.time() - FINISHED_KEEP_DAYS * 86400
    for directory in paths.JOBS_DIR.iterdir():
        meta = _read_json(directory / "job.json") if directory.is_dir() else None
        if isinstance(meta, dict) and meta.get("finished") and meta.get("updated", 0) < limit:
            shutil.rmtree(directory, ignore_errors=True)
