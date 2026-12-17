from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class ExtensionTests(TestCase):
    def test_downloads_match_unpacked_extensions(self):
        self.client.force_login(get_user_model().objects.create_superuser("reviewer"))
        for view, folder in (("capture_extension", "browser_capture"),
                             ("application_extension", "apply_extension")):
            response = self.client.get(reverse(view))
            files = Path(__file__).with_name(folder)
            with ZipFile(BytesIO(b"".join(response.streaming_content))) as archive:
                expected = {f.name for f in files.iterdir() if f.suffix in (".html", ".js", ".json")}
                self.assertEqual(set(archive.namelist()), expected)
                for name in expected:
                    self.assertEqual(archive.read(name), (files / name).read_bytes())
