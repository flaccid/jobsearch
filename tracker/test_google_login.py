from io import BytesIO
from time import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from joserfc import jwt
from joserfc.jwk import RSAKey
from PIL import Image

from .google_login import client
from .models import GoogleIdentity


@override_settings(PUBLIC_HOST="jobs.example.org", GOOGLE_CLIENT={"client_id": "demo", "client_secret": "test"})
class GoogleLoginTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("tester", email="test@example.org", is_staff=True)

    def start(self, **data):
        response = self.client.post("/auth/google/", data)
        url = urlsplit(response.url)
        self.assertEqual(url.netloc, "accounts.google.com")
        params = parse_qs(url.query)
        self.assertEqual(params["redirect_uri"], ["https://jobs.example.org/auth/google/callback/"])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertIn("profile", params["scope"][0].split())
        return params

    def finish(self, params, **changes):
        now = int(time())
        claims = {"iss": "https://accounts.google.com", "sub": "123", "aud": "demo", "iat": now,
                  "exp": now + 300, "nonce": params["nonce"][0], "email_verified": True,
                  "email": "TEST@example.org", **changes}
        key = RSAKey.generate_key()
        token = jwt.encode({"alg": "RS256"}, claims, key)
        google = client()
        with patch("tracker.google_login.client", return_value=google), \
                patch.object(google, "fetch_jwk_set", return_value={"keys": [key.as_dict(private=False)]}), \
                patch.object(google, "fetch_access_token", return_value={"id_token": token, "access_token": "test"}):
            return self.client.get("/auth/google/callback/", {"code": "test", "state": params["state"][0]})

    def test_link_then_sign_in_with_pinned_identity(self):
        self.assertEqual(self.finish(self.start()).url, "/login/")
        self.assertFalse(GoogleIdentity.objects.exists())
        self.client.force_login(self.user)
        self.assertEqual(self.finish(self.start(link="1")).url, "/admin/")
        self.assertEqual(GoogleIdentity.objects.get().user, self.user)
        self.client.logout()
        for claims in [{"sub": "other"}, {"email_verified": False}, {"nonce": "bad"},
                       {"aud": "other"}, {"iss": "https://example.org"}, {"email": "other@example.org"}]:
            self.assertEqual(self.finish(self.start(), **claims).url, "/login/")
            self.assertNotIn("_auth_user_id", self.client.session)
        flow = self.start(next="/tracker/opportunity/?q=example")
        self.assertEqual(self.finish(flow).url, "/tracker/opportunity/?q=example")
        self.assertEqual(self.client.session["_auth_user_id"], str(self.user.pk))

    def test_verified_profile_sync_and_admin_status(self):
        admin = get_user_model().objects.create_superuser("operator")
        self.client.force_login(admin)
        url = f"/auth/user/{self.user.pk}/change/"
        self.assertContains(self.client.get(url), "Not linked")
        self.client.logout()
        GoogleIdentity.objects.create(user=self.user, subject="123")
        self.finish(self.start(), sub="other", given_name="Wrong")
        self.user.refresh_from_db()
        self.assertFalse(self.user.first_name)
        self.finish(self.start(), given_name=" Alex ", family_name="Smith")
        self.user.refresh_from_db()
        self.assertEqual((self.user.first_name, self.user.last_name), ("Alex", "Smith"))
        self.client.logout()
        self.finish(self.start(), given_name="Alexandra", family_name=" ")
        self.user.refresh_from_db()
        self.assertEqual((self.user.first_name, self.user.last_name), ("Alexandra", "Smith"))
        self.client.force_login(admin)
        self.assertContains(self.client.get(url), "Linked</strong> · Sign-in requires the verified email test@example.org")

    @patch("tracker.google_login.get")
    def test_avatar_is_local_and_only_downloaded_for_a_verified_link(self, get):
        identity = GoogleIdentity.objects.create(user=self.user, subject="123")
        picture = "https://lh3.googleusercontent.com/example"
        self.finish(self.start(), sub="other", picture=picture)
        self.finish(self.start(), picture="https://example.org/avatar")
        get.assert_not_called()
        self.client.logout()
        image = BytesIO()
        Image.new("RGB", (120, 160), "teal").save(image, "PNG")
        response = get.return_value.__enter__.return_value
        response.status_code = 200
        response.iter_content.return_value = [image.getvalue()]
        self.finish(self.start(), picture=picture)
        identity.refresh_from_db()
        with Image.open(BytesIO(identity.avatar)) as thumbnail:
            self.assertEqual(thumbnail.size, (96, 96))
        page = self.client.get("/")
        self.assertContains(page, "data:image/jpeg;base64,")
        self.assertNotContains(page, picture)

    @override_settings(GOOGLE_ONLY=True)
    def test_google_only_and_safe_redirect(self):
        GoogleIdentity.objects.create(user=self.user, subject="123")
        page = self.client.get("/login/")
        self.assertContains(page, "Sign in with Google")
        self.assertNotContains(page, 'name="password"')
        self.assertEqual(self.client.post("/login/").status_code, 405)
        self.assertEqual(self.finish(self.start(next="//example.org/")).url, "/")

    def test_password_sign_in_and_sign_out(self):
        self.user.set_password("test-password")
        self.user.save()
        page = self.client.get("/login/?next=/admin/")
        self.assertNotContains(page, 'class="theme-toggle"')
        self.assertContains(page, "Sign in with Google")
        self.assertContains(page, 'name="password"')
        response = self.client.post("/login/", {"username": "tester", "password": "test-password",
                                                "next": "/admin/"})
        self.assertEqual(response.url, "/admin/")
        page = self.client.post("/logout/")
        self.assertContains(page, "Sign in again")
        self.assertNotContains(page, 'class="theme-toggle"')
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_password_throttle_does_not_block_google(self):
        from django.core.cache import cache
        self.addCleanup(cache.clear)
        for _ in range(7):
            response = self.client.post("/login/", {"username": "limited", "password": "incorrect"})
        self.assertContains(response, "Too many password attempts")
        self.start()

    def test_state_is_session_bound_and_link_requires_login(self):
        self.assertEqual(self.client.post("/auth/google/", {"link": "1"}).status_code, 404)
        flow = self.start()
        flow["state"] = ["wrong"]
        self.assertEqual(self.finish(flow).url, "/login/")
        self.assertNotIn("_auth_user_id", self.client.session)
