import asyncio
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import downloads
import paths
import workflows


class FakeSession:
    """Runs what the queue submits on a real event loop in its own thread, like the browser thread."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def submit(self, work, visible=False):
        async def run():
            return await work(None)

        return asyncio.run_coroutine_threadsafe(run(), self.loop)


def make_job(job_id, host, count=3):
    return {
        "id": job_id, "chapters": [{"title": f"C{n}", "url": f"https://{host}/{n}"} for n in range(count)],
        "book": {"title": job_id, "author": "", "language": "en"}, "source": {"site_name": host},
        "results": {}, "failures": {}, "finished": False,
    }


def wait_until(condition, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


class QueueTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = patch.object(paths, "JOBS_DIR", Path(folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.session = FakeSession()
        self.addCleanup(self.session.loop.call_soon_threadsafe, self.session.loop.stop)
        self.jobs = {}
        self.started, self.gates, self.outcome = [], {}, {}
        self.queue = downloads.DownloadQueue(lambda: self.session, self.jobs)

        async def fake_download(context, task, job, indexes):
            self.started.append(job["id"])
            gate = self.gates.setdefault(job["id"], threading.Event())
            while not gate.is_set():
                await asyncio.sleep(0.01)
            how = self.outcome.get(job["id"], "ok")
            if how == "boom":
                job["results"][indexes[0]] = {"html": "x", "chars": 1}  # one chapter was saved before the failure
                raise RuntimeError("se cerró la ventana")
            for i in indexes:
                job["results"][i] = {"html": "x", "chars": 1}
            stopped = "El sitio está limitando las peticiones." if how == "limited" else ""
            if how == "limited":
                del job["results"][indexes[-1]]
            return {"saved": len(job["results"]), "total": len(job["chapters"]), "missing": len(workflows.missing_chapters(job)), "stopped": stopped, "failures": []}

        patcher = patch.object(workflows, "download", fake_download)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.finish_everything)

    def finish_everything(self):
        """Let any download still waiting finish, so nothing is left pending when the loop stops."""
        for _ in range(5):
            for job in self.jobs.values():
                self.gates.setdefault(job["id"], threading.Event()).set()
            time.sleep(0.08)

    def test_download_interrupted_by_closing_the_app_carries_on_by_itself(self):
        import jobstore

        for job_id, wanted in (("aaa111", True), ("bbb222", False)):
            job = make_job(job_id, f"{job_id}.example")
            job["wanted"] = wanted
            jobstore.save_meta(job)
        self.queue.restore()
        self.assertTrue(wait_until(lambda: "aaa111" in self.started))
        self.assertEqual(self.state("bbb222"), "paused")
        self.assertNotIn("bbb222", self.started)

    def release(self, job_id):
        self.gates.setdefault(job_id, threading.Event()).set()

    def state(self, job_id):
        return self.jobs[job_id]["state"]

    def test_books_from_different_sites_download_side_by_side(self):
        for job_id, host in (("a", "one.test"), ("b", "two.test")):
            self.queue.add(make_job(job_id, host))
        self.assertTrue(wait_until(lambda: set(self.started) == {"a", "b"}))
        self.release("a"); self.release("b")
        self.assertTrue(wait_until(lambda: self.state("a") == self.state("b") == "done"))

    def test_books_from_the_same_site_wait_their_turn(self):
        self.queue.add(make_job("a", "one.test"))
        self.queue.add(make_job("b", "one.test"))
        self.assertTrue(wait_until(lambda: self.started == ["a"]))
        time.sleep(0.15)
        self.assertEqual((self.state("a"), self.state("b")), ("running", "queued"))
        self.release("a")
        self.assertTrue(wait_until(lambda: self.started == ["a", "b"]))
        self.release("b")
        self.assertTrue(wait_until(lambda: self.state("b") == "done"))

    def test_no_more_than_the_limit_at_once(self):
        for n in range(5):
            self.queue.add(make_job(f"j{n}", f"site{n}.test"))
        self.assertTrue(wait_until(lambda: len(self.started) == downloads.MAX_PARALLEL))
        time.sleep(0.15)
        self.assertEqual(len(self.started), downloads.MAX_PARALLEL)
        self.release("j0")
        self.assertTrue(wait_until(lambda: len(self.started) == downloads.MAX_PARALLEL + 1))

    def test_a_site_that_slows_us_down_is_retried_by_itself_and_keeps_what_was_saved(self):
        self.outcome["a"] = "limited"
        with patch.object(downloads, "AUTO_RETRY_SECONDS", 0.2):
            self.queue.add(make_job("a", "one.test"))
            self.release("a")
            self.assertTrue(wait_until(lambda: self.jobs["a"].get("attempts") == 1))
            self.assertEqual(len(self.jobs["a"]["results"]), 2)  # the first run's chapters were kept
            self.outcome["a"] = "ok"
            self.assertTrue(wait_until(lambda: self.state("a") == "done"))
        self.assertEqual(len(self.jobs["a"]["results"]), 3)
        self.assertEqual(self.started.count("a"), 2)

    def test_a_failure_pauses_with_a_message_and_never_wipes_progress(self):
        self.outcome["a"] = "boom"
        self.queue.add(make_job("a", "one.test"))
        self.release("a")
        self.assertTrue(wait_until(lambda: self.state("a") == "error"))
        self.assertIn("ventana", self.jobs["a"]["error"].lower())
        self.assertEqual(len(self.jobs["a"]["results"]), 1)
        # continuing queues it again and only the missing chapters are asked for
        self.outcome["a"] = "ok"
        self.queue.add(self.jobs["a"])
        self.assertTrue(wait_until(lambda: self.state("a") == "done"))
        self.assertEqual(len(self.jobs["a"]["results"]), 3)

    def test_cancelling_a_running_download_keeps_what_was_saved(self):
        self.queue.add(make_job("a", "one.test"))
        self.assertTrue(wait_until(lambda: self.started == ["a"]))
        self.jobs["a"]["results"][0] = {"html": "x", "chars": 1}
        self.assertTrue(self.queue.cancel("a"))
        self.assertTrue(wait_until(lambda: self.state("a") == "paused"))
        self.assertEqual(len(self.jobs["a"]["results"]), 1)

    def test_snapshot_describes_progress_for_the_page(self):
        self.queue.add(make_job("a", "one.test", count=4))
        self.assertTrue(wait_until(lambda: self.started == ["a"]))
        self.jobs["a"]["results"][0] = {"html": "x", "chars": 1}
        entry = next(j for j in self.queue.snapshot() if j["id"] == "a")
        self.assertEqual((entry["state"], entry["saved"], entry["total"], entry["site_name"]), ("running", 1, 4, "one.test"))
        self.release("a")


if __name__ == "__main__":
    unittest.main()
