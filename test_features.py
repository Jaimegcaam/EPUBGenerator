"""Tests for the desktop-app features: saved downloads, cover and source site, e-mail, local-server safety."""

import base64
import io
import smtplib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from bs4 import BeautifulSoup
from ebooklib import epub
from PIL import Image

import jobstore
import mailer
import paths
import server
from detect import detect_cover_url, detect_site_name
from web_to_epub import create_epub, normalize_cover


def picture(size=(300, 450), mode="RGB", fmt="PNG") -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, "red").save(out, fmt)
    return out.getvalue()


class TempDataMixin:
    """Every test gets its own empty data and books folders."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for name, value in (
            ("DATA_DIR", self.root),
            ("JOBS_DIR", self.root / "jobs"),
            ("SETTINGS_FILE", self.root / "settings.json"),
            ("USER_SITES_FILE", self.root / "sites.json"),
        ):
            patcher = patch.object(paths, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.dict("os.environ", {"EPUBGEN_OUTPUT_DIR": str(self.root / "books")})
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(mailer, "_keyring", lambda: None)  # never touch the real keychain
        patcher.start()
        self.addCleanup(patcher.stop)
        server.jobs.clear()


class JobStoreTests(TempDataMixin, unittest.TestCase):
    def make_job(self, count=5):
        return {
            "id": jobstore.new_id(),
            "created": 1.0,
            "chapters": [{"title": f"C{n}", "url": f"https://x.test/{n}"} for n in range(count)],
            "content_selector": "#c",
            "book": {"title": "Libro", "author": "A", "language": "es"},
            "source": {"site_name": "Site", "url": "https://x.test/"},
            "output": str(self.root / "books" / "Libro.epub"),
            "finished": False,
        }

    def test_chapters_survive_a_restart(self):
        job = self.make_job()
        jobstore.save_meta(job)
        jobstore.save_chapter(job, 1, {"html": "<p>uno</p>", "chars": 900})
        jobstore.save_chapter(job, 3, {"html": "<p>tres</p>", "chars": 800})

        again = jobstore.load(job["id"])
        self.assertEqual(sorted(again["results"]), [1, 3])
        self.assertEqual(again["results"][3], {"html": "<p>tres</p>", "chars": 800})
        self.assertEqual(again["book"]["title"], "Libro")

    def test_unfinished_lists_only_incomplete_downloads(self):
        half, done = self.make_job(), self.make_job(count=2)
        for job in (half, done):
            jobstore.save_meta(job)
        jobstore.save_chapter(half, 0, {"html": "x", "chars": 1})
        for index in (0, 1):
            jobstore.save_chapter(done, index, {"html": "x", "chars": 1})
        done["finished"] = True
        jobstore.save_meta(done)

        found = jobstore.unfinished()
        self.assertEqual([item["id"] for item in found], [half["id"]])
        self.assertEqual((found[0]["saved"], found[0]["total"], found[0]["site_name"]), (1, 5, "Site"))

    def test_cover_round_trip(self):
        job = self.make_job()
        jobstore.save_meta(job)
        jobstore.save_cover(job, b"jpeg-bytes")
        self.assertEqual(jobstore.load_cover(job), b"jpeg-bytes")
        jobstore.save_cover(job, None)
        self.assertIsNone(jobstore.load_cover(job))

    def test_ids_cannot_escape_the_jobs_folder(self):
        self.assertIsNone(jobstore.load("../../etc"))
        jobstore.delete("../..")  # must not raise or delete anything
        self.assertTrue(self.root.exists())

    def test_a_corrupt_job_is_ignored(self):
        broken = paths.JOBS_DIR / "abc123"
        broken.mkdir(parents=True)
        (broken / "job.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(jobstore.unfinished(), [])
        self.assertIsNone(jobstore.load("abc123"))


class CoverAndSiteTests(unittest.TestCase):
    def test_cover_from_open_graph(self):
        html = '<head><meta property="og:image" content="/img/c.jpg"></head><body><img src="/logo.png"></body>'
        self.assertEqual(detect_cover_url(html, "https://x.test/novel/1"), "https://x.test/img/c.jpg")

    def test_cover_from_a_page_image_with_a_cover_hint(self):
        html = '<body><img src="/logo.png"><div class="book-cover"><img data-src="/u/a.jpg" src="data:,"></div></body>'
        self.assertEqual(detect_cover_url(html, "https://x.test/n"), "https://x.test/u/a.jpg")

    def test_no_cover_when_nothing_looks_like_one(self):
        self.assertEqual(detect_cover_url('<body><img src="/ads/banner.png"><img src="/a.png"></body>', "https://x.test/"), "")

    def test_site_name_from_metadata_or_domain(self):
        self.assertEqual(detect_site_name('<meta property="og:site_name" content=" Novel  Phoenix ">', "https://www.x.test/a"), "Novel Phoenix")
        self.assertEqual(detect_site_name("<html></html>", "https://www.x.test/a"), "x.test")

    def test_normalize_cover_makes_a_jpeg_from_anything(self):
        for raw in (picture(), picture(mode="RGBA"), picture(fmt="WEBP"), picture(fmt="GIF")):
            jpeg = normalize_cover(raw)
            self.assertEqual(Image.open(io.BytesIO(jpeg)).format, "JPEG")

    def test_normalize_cover_shrinks_huge_images(self):
        jpeg = normalize_cover(picture(size=(3000, 4500)))
        self.assertLessEqual(max(Image.open(io.BytesIO(jpeg)).size), 1600)

    def test_normalize_cover_rejects_junk_and_tracking_pixels(self):
        self.assertIsNone(normalize_cover(b"<html>not an image</html>"))
        self.assertIsNone(normalize_cover(picture(size=(1, 1))))
        self.assertIsNone(normalize_cover(b""))


class EpubSourceTests(unittest.TestCase):
    def build(self, **extra):
        with tempfile.TemporaryDirectory() as folder:
            target = str(Path(folder) / "book.epub")
            create_epub("Mi Novela", "Ana", "es", [("Uno", "<p>a</p>"), ("Dos", "<p>b</p>")], target, **extra)
            with zipfile.ZipFile(target) as archive:
                names = archive.namelist()
            return epub.read_epub(target), names

    def test_cover_site_and_source_are_in_the_book(self):
        book, names = self.build(cover=normalize_cover(picture()), site_name="Novel Phoenix", source_url="https://x.test/n")
        self.assertTrue(any(name.endswith("cover.jpg") for name in names))
        self.assertEqual(book.get_metadata("DC", "publisher")[0][0], "Novel Phoenix")
        self.assertEqual(book.get_metadata("DC", "source")[0][0], "https://x.test/n")
        order = [book.get_item_with_id(ref).get_name() for ref, _ in book.spine if ref != "nav"]
        self.assertEqual(order[0], "cover.xhtml")
        self.assertEqual(order[1], "title.xhtml")
        self.assertEqual(order[2:], ["chapter_00001.xhtml", "chapter_00002.xhtml"])
        title_page = book.get_item_with_href("title.xhtml").get_content().decode()
        self.assertIn("Novel Phoenix", title_page)
        self.assertIn("Mi Novela", title_page)

    def test_without_extras_the_book_is_as_before(self):
        book, names = self.build()
        self.assertFalse(any("cover" in name for name in names))
        self.assertEqual(book.get_metadata("DC", "publisher"), [])
        order = [book.get_item_with_id(ref).get_name() for ref, _ in book.spine if ref != "nav"]
        self.assertEqual(order, ["chapter_00001.xhtml", "chapter_00002.xhtml"])


class MailerTests(TempDataMixin, unittest.TestCase):
    def test_provider_is_detected_from_the_address(self):
        self.assertEqual(mailer.detect_preset("ana@gmail.com"), "gmail")
        self.assertEqual(mailer.detect_preset("ana@Hotmail.com"), "outlook")
        self.assertEqual(mailer.detect_preset("ana@empresa.es"), "")

    def test_saving_keeps_the_password_out_of_what_the_page_sees(self):
        saved = mailer.save_settings({"email": "ana@gmail.com", "password": "abcd efgh ijkl mnop"})
        self.assertEqual((saved["host"], saved["port"], saved["security"]), ("smtp.gmail.com", 465, "ssl"))
        self.assertTrue(saved["has_password"])
        self.assertNotIn("password", mailer.public_settings())
        self.assertEqual(mailer.get_password("ana@gmail.com"), "abcdefghijklmnop")  # spaces removed

    def test_blank_password_keeps_the_saved_one(self):
        mailer.save_settings({"email": "ana@gmail.com", "password": "secret"})
        mailer.save_settings({"email": "ana@gmail.com", "password": "", "to": "kindle@kindle.com"})
        self.assertEqual(mailer.get_password("ana@gmail.com"), "secret")
        self.assertEqual(mailer.load_settings()["to"], "kindle@kindle.com")

    def test_invalid_settings_are_explained(self):
        with self.assertRaises(mailer.MailError):
            mailer.save_settings({"email": "not-an-address", "password": "x"})
        with self.assertRaises(mailer.MailError):
            mailer.save_settings({"email": "ana@gmail.com"})  # no password yet
        with self.assertRaises(mailer.MailError):
            mailer.save_settings({"email": "ana@empresa.es", "password": "x"})  # unknown provider needs a server

    def test_custom_server(self):
        saved = mailer.save_settings(
            {"email": "ana@empresa.es", "password": "x", "provider": "custom", "host": "smtp.empresa.es", "port": "587", "security": "starttls"}
        )
        self.assertEqual((saved["host"], saved["port"], saved["security"]), ("smtp.empresa.es", 587, "starttls"))

    def book(self, size=1000):
        path = self.root / "book.epub"
        path.write_bytes(b"x" * size)
        return str(path)

    def test_sends_the_epub_as_an_attachment(self):
        mailer.save_settings({"email": "ana@gmail.com", "password": "secret"})
        smtp = MagicMock()
        smtp.__enter__.return_value = smtp
        with patch.object(mailer, "_connect", return_value=smtp):
            mailer.send_epub("ana@gmail.com", self.book(), "Mi Novela", "Ana")
        smtp.login.assert_called_once_with("ana@gmail.com", "secret")
        message = smtp.send_message.call_args.args[0]
        self.assertEqual(message["To"], "ana@gmail.com")
        self.assertEqual(message["Subject"], "Mi Novela")
        attachment = next(message.iter_attachments())
        self.assertEqual(attachment.get_content_type(), "application/epub+zip")
        self.assertEqual(attachment.get_filename(), "book.epub")

    def test_refuses_books_too_big_for_e_mail(self):
        mailer.save_settings({"email": "ana@gmail.com", "password": "secret"})
        with patch.object(mailer, "MAX_ATTACHMENT_BYTES", 100), patch.object(mailer, "_connect") as connect:
            with self.assertRaisesRegex(mailer.MailError, "pesa"):
                mailer.send_epub("ana@gmail.com", self.book(500), "T")
        connect.assert_not_called()

    def test_wrong_password_gets_a_helpful_message(self):
        mailer.save_settings({"email": "ana@gmail.com", "password": "bad"})
        smtp = MagicMock()
        smtp.__enter__.return_value = smtp
        smtp.login.side_effect = smtplib.SMTPAuthenticationError(535, b"nope")
        with patch.object(mailer, "_connect", return_value=smtp):
            with self.assertRaisesRegex(mailer.MailError, "contraseña de aplicación"):
                mailer.send_epub("ana@gmail.com", self.book(), "T")

    def test_no_connection_is_explained(self):
        mailer.save_settings({"email": "ana@gmail.com", "password": "x"})
        with patch.object(mailer, "_connect", side_effect=OSError("unreachable")):
            with self.assertRaisesRegex(mailer.MailError, "conexión"):
                mailer.send_epub("ana@gmail.com", self.book(), "T")

    def test_needs_settings_first(self):
        with self.assertRaisesRegex(mailer.MailError, "Ajustes de correo"):
            mailer.send_epub("ana@gmail.com", self.book(), "T")

    def test_rejects_a_bad_destination(self):
        with self.assertRaises(mailer.MailError):
            mailer.send_epub("nope", self.book(), "T")


class ServerSafetyTests(TempDataMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.client = server.app.test_client()
        self.local = {"Host": "127.0.0.1:8642"}

    def test_pages_on_other_sites_cannot_drive_the_app(self):
        response = self.client.post("/api/settings/test", json={}, headers={**self.local, "Origin": "https://evil.example"})
        self.assertEqual(response.status_code, 403)

    def test_posts_must_be_json(self):
        response = self.client.post("/api/settings/test", data="x=1", headers={**self.local, "Content-Type": "text/plain"})
        self.assertEqual(response.status_code, 415)

    def test_the_apps_own_origin_is_accepted(self):
        response = self.client.get("/api/info", headers={**self.local, "Origin": "http://127.0.0.1:8642"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.get_json()["desktop"])

    def test_only_https_help_links_open(self):
        for bad in ("file:///etc/passwd", "http://x.test", "javascript:alert(1)", ""):
            response = self.client.post("/api/open-url", json={"url": bad}, headers=self.local)
            self.assertEqual(response.status_code, 400, bad)


class ServerFlowTests(TempDataMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.client = server.app.test_client()
        self.local = {"Host": "127.0.0.1:8642"}

    def post(self, path, payload):
        return self.client.post(path, json=payload, headers=self.local)

    def payload(self, **extra):
        data = {
            "chapters": [{"title": f"C{n}", "url": f"https://x.test/{n}"} for n in range(3)],
            "content_selector": "#c",
            "book": {"title": "Mi Novela", "author": "Ana", "language": "es"},
            "source": {"site_name": "X Site", "url": "https://x.test/novel"},
        }
        data.update(extra)
        return data

    def test_data_uri_cover_is_validated_and_converted(self):
        uri = "data:image/png;base64," + base64.b64encode(picture()).decode()
        self.assertEqual(Image.open(io.BytesIO(server.cover_from_data_uri(uri))).format, "JPEG")
        self.assertIsNone(server.cover_from_data_uri(""))
        for bad in ("http://x.test/a.jpg", "data:image/png;base64,AAAA", "data:text/html;base64,AAAA"):
            with self.assertRaises(ValueError):
                server.cover_from_data_uri(bad)

    def test_a_bad_cover_is_refused_before_anything_starts(self):
        response = self.post("/api/download", self.payload(cover="data:image/png;base64,AAAA"))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(jobstore.unfinished(), [])

    def test_starting_a_download_saves_it_to_disk_first_and_queues_it(self):
        uri = "data:image/png;base64," + base64.b64encode(picture()).decode()
        fake = MagicMock()
        with patch.object(server, "queue", return_value=fake):
            response = self.post("/api/download", self.payload(cover=uri))
        job_id = response.get_json()["job_id"]
        fake.add.assert_called_once()
        self.assertEqual(fake.add.call_args.args[0]["id"], job_id)
        saved = jobstore.load(job_id)
        self.assertEqual(saved["book"]["title"], "Mi Novela")
        self.assertEqual(saved["source"], {"site_name": "X Site", "url": "https://x.test/novel"})
        self.assertTrue(saved["has_cover"])
        self.assertTrue(saved["output"].endswith("Mi Novela.epub"))
        self.assertEqual([item["id"] for item in jobstore.unfinished()], [job_id])

    def test_two_books_with_the_same_title_do_not_overwrite_each_other(self):
        first = server.unique_output("Mi Novela")
        Path(first).write_bytes(b"x")
        self.assertTrue(server.unique_output("Mi Novela").endswith("Mi Novela (2).epub"))

    def test_a_job_saved_before_a_restart_can_be_resumed_and_discarded(self):
        fake = MagicMock()
        with patch.object(server, "queue", return_value=fake):
            job_id = self.post("/api/download", self.payload()).get_json()["job_id"]
            jobstore.save_chapter({"id": job_id}, 0, {"html": "<p>a</p>", "chars": 900})
            server.jobs.clear()  # the app was closed and opened again

            listed = self.client.get("/api/jobs", headers=self.local).get_json()["jobs"]
            self.assertEqual((listed[0]["saved"], listed[0]["total"]), (1, 3))
            self.assertEqual(self.post(f"/api/jobs/{job_id}/resume", {}).status_code, 200)
            resumed = fake.add.call_args.args[0]
            self.assertEqual(server.workflows.missing_chapters(resumed), [1, 2])

            self.assertEqual(self.client.delete(f"/api/jobs/{job_id}", json={}, headers=self.local).status_code, 200)
        self.assertEqual(jobstore.unfinished(), [])
        self.assertEqual(self.post(f"/api/jobs/{job_id}/resume", {}).status_code, 404)

    def test_email_endpoint_sends_the_finished_book(self):
        book = self.root / "Libro.epub"
        book.write_bytes(b"epub")
        server.jobs["j1"] = {"id": "j1", "output": str(book), "book": {"title": "Libro", "author": "Ana"}}
        with patch.object(server.mailer, "send_epub") as send:
            response = self.post("/api/jobs/j1/email", {"to": "ana@gmail.com"})
        self.assertEqual(response.get_json(), {"sent_to": "ana@gmail.com"})
        send.assert_called_once_with("ana@gmail.com", str(book), "Libro", "Ana")

        with patch.object(server.mailer, "send_epub", side_effect=mailer.MailError("Sin conexión")):
            response = self.post("/api/jobs/j1/email", {"to": "ana@gmail.com"})
        self.assertEqual((response.status_code, response.get_json()["error"]), (400, "Sin conexión"))

    def test_settings_endpoints_never_return_the_password(self):
        response = self.post("/api/settings", {"email": "ana@gmail.com", "password": "secret"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("secret", response.get_data(as_text=True))
        body = self.client.get("/api/settings", headers=self.local).get_json()
        self.assertTrue(body["mail"]["has_password"])
        self.assertNotIn("secret", str(body))
        self.assertIn("gmail", [p["key"] for p in body["presets"]])


class ChapterCleaningTests(unittest.TestCase):
    def test_bookmark_boxes_banners_and_watermarks_are_removed_but_the_story_is_kept(self):
        from web_to_epub import clean_chapter_html

        html = (
            '<div class="entry-content_wrap"><p class="x-2858">Primer párrafo.</p><p>Segundo párrafo.</p>'
            '<div class="cbxwpbkmarkwrap">Guardar Capitulo Inicia Sesion</div><div id="74187-2"></div>'
            '<a href="https://x.test">x.test</a><div id="foxynovel-banner">Descarga la app</div>'
            '<div class="share-buttons">Compartir</div></div>'
        )
        text = BeautifulSoup(clean_chapter_html(html), "lxml").get_text(" ", strip=True)
        self.assertEqual(text, "Primer párrafo. Segundo párrafo.")

    def test_a_chapter_without_extras_is_untouched(self):
        from web_to_epub import clean_chapter_html

        html = "<div id='content'><p>Uno.</p><p>Dos.</p></div>"
        self.assertEqual(BeautifulSoup(clean_chapter_html(html), "lxml").get_text(" ", strip=True), "Uno. Dos.")


if __name__ == "__main__":
    unittest.main()
