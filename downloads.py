"""The download queue: several books at once, one per website at a time, never losing what is already saved.

Why one per website: the limit a site sets on how fast it can be read is per site, not per computer. Books from
different sites download side by side; books from the same site wait their turn.
"""

import asyncio
import time
from urllib.parse import urlparse

import jobstore
import keepawake
import workflows

MAX_PARALLEL = 3            # books downloading at the same moment (always from different sites)
AUTO_RETRY_SECONDS = 240    # a site that slowed us down gets this long to calm down
AUTO_RETRY_LIMIT = 4
ACTIVE = ("queued", "running")


def host_of(job: dict) -> str:
    return (urlparse(job["chapters"][0]["url"]).hostname or "").removeprefix("www.") if job["chapters"] else ""


class DownloadQueue:
    def __init__(self, get_session, jobs: dict, on_finished=None):
        self._get_session = get_session
        self.jobs = jobs                # id -> job, shared with the rest of the server
        self._order: list[str] = []
        self._running: dict[str, str] = {}   # host -> job id
        self._on_finished = on_finished
        self._restored = False

    # --- Called from the web server's threads ------------------------------------------------------

    def add(self, job: dict) -> None:
        """Queue *job* (new, or a half-done one to continue)."""
        if job.get("state") in ACTIVE:
            return
        job.update(state="queued", error="", stopped="", note="", attempts=0, not_before=0.0)
        self._want(job, True)
        job.setdefault("task", workflows.Task("download"))
        self.jobs[job["id"]] = job
        if job["id"] not in self._order:
            self._order.append(job["id"])
        self._kick()

    def cancel(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if job is None or job.get("state") not in ACTIVE:
            return False
        if job["state"] == "queued":
            job["state"] = "paused"
            job["note"] = "Pausada."
            self._want(job, False)
            return True
        atask = job.get("_atask")
        if atask is not None:
            atask.get_loop().call_soon_threadsafe(atask.cancel)
        return True

    def remove(self, job_id: str) -> None:
        if job_id in self._order:
            self._order.remove(job_id)

    def restore(self) -> None:
        """Bring back downloads left half-way in an earlier session, paused and ready to continue."""
        if self._restored:
            return
        self._restored = True
        for item in jobstore.unfinished():
            if item["id"] in self.jobs:
                continue
            job = jobstore.load(item["id"])
            if job is None:
                continue
            interrupted = bool(job.get("wanted"))   # it was still downloading when the app or the computer stopped
            job.update(state="paused", error="", stopped="", note="Pausada.", attempts=0, not_before=0.0, task=workflows.Task("download"))
            self.jobs[job["id"]] = job
            self._order.append(job["id"])
            if interrupted:
                self.add(job)    # carry on by itself, only with what is missing

    def snapshot(self) -> list[dict]:
        self.restore()
        return [self.public(self.jobs[i]) for i in self._order if i in self.jobs]

    def active_count(self) -> int:
        return sum(1 for j in self.jobs.values() if j.get("state") in ACTIVE)

    def public(self, job: dict) -> dict:
        task = job.get("task")
        running = job.get("state") == "running"
        missing = workflows.missing_chapters(job)
        return {
            "id": job["id"],
            "title": job["book"]["title"],
            "site_name": job.get("source", {}).get("site_name", ""),
            "state": job.get("state", "paused"),
            "saved": len(job["results"]),
            "total": len(job["chapters"]),
            "missing": len(missing) if not job.get("finished") else 0,
            "failed": len(job.get("failures", {})),
            "message": self._message(job, task, running),
            "blocked": bool(running and task and task.blocked),
            "error": job.get("error", ""),
            "stopped": job.get("stopped", ""),
            "output": job.get("output", "") if job.get("finished") or job.get("summary") else "",
            "finished": bool(job.get("finished")),
            "source_url": job.get("source", {}).get("url", ""),
            "reanalyze": "otra plantilla" in job.get("stopped", ""),
            "failures": [
                {"index": i, "title": job["chapters"][i]["title"] or f"Capítulo {i + 1}", "reason": workflows.explain_failure(f["reason"])}
                for i, f in sorted(job.get("failures", {}).items())[:8]
            ],
        }

    @staticmethod
    def _message(job: dict, task, running: bool) -> str:
        failures = job.get("failures", {})
        if running and failures and not job["results"]:
            reason = workflows.explain_failure(next(iter(failures.values()))["reason"])
            return f"Todavía no se ha podido leer ningún capítulo ({reason.lower()}). Si sigue así, se detendrá sola."
        return (task.message if running and task else "") or job.get("note", "")

    # --- Scheduling (runs on the browser thread) -----------------------------------------------------

    def _kick(self) -> None:
        self._get_session().submit(self._schedule)

    async def _schedule(self, context) -> None:
        now = time.time()
        for job_id in list(self._order):
            if len(self._running) >= MAX_PARALLEL:
                break
            job = self.jobs.get(job_id)
            if job is None or job.get("state") != "queued" or job.get("not_before", 0) > now:
                continue
            host = host_of(job)
            if host in self._running:
                continue
            self._running[host] = job_id
            job["state"] = "running"
            job["_atask"] = asyncio.get_running_loop().create_task(self._run(job, host, context))
        self._awake()

    def _awake(self) -> None:
        """Keep the computer from sleeping for as long as any book is waiting or downloading."""
        (keepawake.hold if self.active_count() else keepawake.release)()

    @staticmethod
    def _want(job: dict, wanted: bool) -> None:
        """Remember on disk whether this book should carry on by itself the next time the app opens."""
        job["wanted"] = wanted
        try:
            jobstore.save_meta(job)
        except OSError:
            pass

    async def _run(self, job: dict, host: str, context) -> None:
        task = job["task"] = workflows.Task("download")
        try:
            summary = await workflows.download(context, task, job, workflows.missing_chapters(job))
            job["summary"] = summary
            if summary["missing"] == 0:
                job.update(state="done", note="")
                self._want(job, False)
                if self._on_finished:
                    self._on_finished(job)
            else:
                self._pause(job, summary["stopped"], rate_limited="limitando" in summary["stopped"])
        except asyncio.CancelledError:
            job.update(state="paused", note="Cancelada. Lo descargado se ha guardado.")
            self._want(job, False)
        except Exception as exc:
            if self._browser_died(exc) and job.get("attempts", 0) < AUTO_RETRY_LIMIT:
                # The work browser was closed or crashed: start it again and carry on with what is missing.
                job.update(state="queued", attempts=job.get("attempts", 0) + 1, not_before=time.time() + 5,
                           note="El navegador de trabajo se cerró. Continúo solo…")
                asyncio.get_running_loop().call_later(6, self._kick)
            else:
                job.update(state="error", error=workflows.friendly_error(exc))
                job["note"] = ""
                self._want(job, False)
        finally:
            self._running.pop(host, None)
            self._awake()
            self._kick()

    @staticmethod
    def _browser_died(exc: Exception) -> bool:
        text = str(exc).lower()
        return any(word in text for word in ("has been closed", "browser closed", "target closed", "connection closed"))

    def _pause(self, job: dict, reason: str, rate_limited: bool) -> None:
        job["stopped"] = reason
        if rate_limited and job.get("attempts", 0) < AUTO_RETRY_LIMIT:
            job["attempts"] = job.get("attempts", 0) + 1
            job["not_before"] = time.time() + AUTO_RETRY_SECONDS
            job["state"] = "queued"
            job["note"] = f"La web frenó las descargas. Reintento solo en {AUTO_RETRY_SECONDS // 60} minutos."
            asyncio.get_running_loop().call_later(AUTO_RETRY_SECONDS + 1, self._kick)
        else:
            job["state"] = "paused"
            job["note"] = reason
            self._want(job, False)
