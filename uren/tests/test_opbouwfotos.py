"""C12: foto's en video's van de opbouw. De bucket is nagebootst; geen test
bereikt de echte opslag."""

import io
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from uren import media_store
from uren.models import AuditEvent, BuildDay, BuildPhoto
from uren.photos import cleanup_unfinished

from .factories import user

MEDIA = {
    "MEDIA_BUCKET": "koz-test",
    "MEDIA_ENDPOINT": "https://t3.storageapi.dev",
    "MEDIA_ACCESS_KEY_ID": "test",
    "MEDIA_SECRET_ACCESS_KEY": "test",
}


class FakeStore:
    def __init__(self):
        self.objects = {}
        self.deleted = []

    def upload_form(self, key, content_type, max_size):
        return {"url": "https://koz-test.t3.storageapi.dev/", "fields": {"key": key, "Content-Type": content_type}}

    def size_of(self, key):
        return self.objects.get(key)

    def view_url(self, key, *, download_name=""):
        return f"https://koz-test.t3.storageapi.dev/{key}?sig=1" + ("&dl=1" if download_name else "")

    def delete(self, key):
        self.deleted.append(key)
        self.objects.pop(key, None)


def jpeg():
    out = io.BytesIO()
    Image.new("RGB", (900, 600), (200, 30, 40)).save(out, "JPEG")
    return SimpleUploadedFile("voorbeeld.jpg", out.getvalue(), content_type="image/jpeg")


@override_settings(**MEDIA)
class BuildPhotoTests(TestCase):
    def setUp(self):
        self.store = FakeStore()
        for name in ("upload_form", "size_of", "view_url", "delete"):
            patcher = __import__("unittest.mock", fromlist=["patch"]).patch.object(media_store, name, getattr(self.store, name))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.sanne = user(username="sanne", full_name="Sanne Stal")
        self.piet = user(username="piet", full_name="Piet Plank")
        self.admin = user(username="ada", full_name="Ada Admin", is_volunteer=False, is_admin=True)
        self.day = BuildDay.objects.create(date=timezone.localdate() - timedelta(days=2), label="Decorbouw")

    def client_for(self, person):
        client = Client()
        client.force_login(person)
        return client

    def start(self, client, **data):
        values = {"type": "image/jpeg", "size": "2000000", "name": "IMG_1.jpg", "build_day": self.day.pk}
        values.update(data)
        return client.post(reverse("build_photo_start"), values)

    def upload(self, client):
        ticket = self.start(client).json()
        photo = BuildPhoto.objects.get(pk=ticket["id"])
        self.store.objects[photo.key] = 1_950_000
        response = client.post(reverse("build_photo_done", args=[photo.pk]), {"thumbnail": jpeg()})
        self.assertEqual(response.status_code, 200)
        return BuildPhoto.objects.get(pk=photo.pk)

    def test_full_upload_shows_in_the_gallery(self):
        client = self.client_for(self.sanne)
        photo = self.upload(client)
        self.assertTrue(photo.ready)
        self.assertEqual(photo.size, 1_950_000)
        self.assertTrue(photo.key.startswith(f"opbouw/{self.day.date:%Y-%m-%d}/"))
        self.assertEqual(Image.open(io.BytesIO(bytes(photo.thumbnail))).size, (480, 320))
        page = client.get(reverse("build_photos"))
        self.assertContains(page, reverse("build_photo_thumbnail", args=[photo.pk]))
        policy = page["Content-Security-Policy"]
        connect = next(part for part in policy.split(";") if part.strip().startswith("connect-src"))
        self.assertIn("https://koz-test.t3.storageapi.dev", connect)
        # Alleen op de fotopagina.
        self.assertNotIn("storageapi", client.get(reverse("my_hours"))["Content-Security-Policy"])
        thumb = client.get(reverse("build_photo_thumbnail", args=[photo.pk]))
        self.assertEqual(thumb["Content-Type"], "image/jpeg")
        view = client.get(reverse("build_photo_file", args=[photo.pk]))
        self.assertEqual(view.status_code, 302)
        self.assertTrue(view["Location"].startswith("https://koz-test.t3.storageapi.dev/opbouw/"))
        self.assertTrue(AuditEvent.objects.filter(action="media.build_photo_added").exists())

    def test_wrong_type_size_or_day_is_refused(self):
        client = self.client_for(self.sanne)
        self.assertEqual(self.start(client, type="application/pdf").status_code, 400)
        self.assertEqual(self.start(client, size=str(31 * 1024 * 1024)).status_code, 400)
        self.assertEqual(self.start(client, type="video/mp4", size=str(250 * 1024 * 1024)).status_code, 200)
        self.assertEqual(self.start(client, type="video/mp4", size=str(301 * 1024 * 1024)).status_code, 400)
        future = BuildDay.objects.create(date=timezone.localdate() + timedelta(days=3))
        self.assertEqual(self.start(client, build_day=future.pk).status_code, 400)

    def test_not_finished_until_the_file_is_there(self):
        client = self.client_for(self.sanne)
        ticket = self.start(client).json()
        response = client.post(reverse("build_photo_done", args=[ticket["id"]]))
        self.assertEqual(response.status_code, 409)
        self.assertNotContains(client.get(reverse("build_photos")), "klein.jpg")

    def test_someone_else_cannot_finish_or_delete_my_upload(self):
        mine = self.upload(self.client_for(self.sanne))
        other = self.client_for(self.piet)
        self.assertEqual(other.post(reverse("build_photo_delete", args=[mine.pk])).status_code, 404)
        ticket = self.start(self.client_for(self.sanne)).json()
        self.assertEqual(other.post(reverse("build_photo_done", args=[ticket["id"]])).status_code, 404)

    def test_owner_and_admin_can_delete_and_the_file_goes_too(self):
        photo = self.upload(self.client_for(self.sanne))
        self.client_for(self.sanne).post(reverse("build_photo_delete", args=[photo.pk]))
        self.assertFalse(BuildPhoto.objects.filter(pk=photo.pk).exists())
        self.assertEqual(self.store.deleted, [photo.key])
        second = self.upload(self.client_for(self.piet))
        self.client_for(self.admin).post(reverse("build_photo_delete", args=[second.pk]))
        self.assertFalse(BuildPhoto.objects.filter(pk=second.pk).exists())

    def test_unfinished_uploads_are_cleaned_up_after_a_day(self):
        ticket = self.start(self.client_for(self.sanne)).json()
        BuildPhoto.objects.filter(pk=ticket["id"]).update(created_at=timezone.now() - timedelta(hours=25))
        self.assertEqual(cleanup_unfinished(), 1)
        self.assertFalse(BuildPhoto.objects.exists())

    def test_thumbnail_must_be_a_small_jpeg(self):
        from uren import photos

        out = io.BytesIO()
        Image.new("RGB", (4000, 10), (1, 2, 3)).save(out, "JPEG")
        self.assertEqual(photos.thumbnail(SimpleUploadedFile("groot.jpg", out.getvalue())), b"")
        png = io.BytesIO()
        Image.new("RGB", (100, 100)).save(png, "PNG")
        self.assertEqual(photos.thumbnail(SimpleUploadedFile("x.png", png.getvalue())), b"")

    def test_daily_volume_is_capped(self):
        from uren import photos

        client = self.client_for(self.sanne)
        BuildPhoto.objects.create(
            day=self.day.date, kind="video", key="opbouw/x.mp4", content_type="video/mp4",
            size=photos.DAILY_BYTES - 1000, uploaded_by=self.sanne, ready=True,
        )
        self.assertEqual(self.start(client).status_code, 429)

    def test_a_failed_storage_delete_keeps_it_for_the_cleanup(self):
        photo = self.upload(self.client_for(self.sanne))

        def broken(key):
            raise RuntimeError("opslag weg")

        with __import__("unittest.mock", fromlist=["patch"]).patch.object(media_store, "delete", broken):
            self.client_for(self.sanne).post(reverse("build_photo_delete", args=[photo.pk]))
        photo.refresh_from_db()
        self.assertFalse(photo.ready)
        self.assertNotContains(self.client_for(self.sanne).get(reverse("build_photos")), "klein.jpg")
        self.assertEqual(cleanup_unfinished(), 1)
        self.assertFalse(BuildPhoto.objects.exists())

    def test_download_gets_a_file_name(self):
        photo = self.upload(self.client_for(self.sanne))
        response = self.client_for(self.piet).get(reverse("build_photo_file", args=[photo.pk]), {"bewaren": "1"})
        self.assertTrue(response["Location"].endswith("&dl=1"))

    def test_logged_out_sees_nothing(self):
        self.assertEqual(Client().get(reverse("build_photos")).status_code, 302)

    @override_settings(MEDIA_BUCKET="")
    def test_without_storage_it_says_so(self):
        client = self.client_for(self.sanne)
        self.assertContains(client.get(reverse("build_photos")), "Foto's staan nog niet aan")
        self.assertEqual(self.start(client).status_code, 503)
