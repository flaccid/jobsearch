"""Google OIDC for existing staff accounts. Linking requires an authenticated session."""
import secrets
import time
from io import BytesIO
from urllib.parse import urlsplit

from authlib.common.errors import AuthlibBaseError
from authlib.integrations.django_client import OAuth
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from joserfc.errors import JoseError
from PIL import Image, ImageOps
from requests import RequestException, get

from .models import GoogleIdentity


def client():
    if not settings.GOOGLE_CLIENT:
        raise Http404
    return OAuth().register(
        "google", client_id=settings.GOOGLE_CLIENT["client_id"],
        client_secret=settings.GOOGLE_CLIENT["client_secret"],
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        access_token_url="https://oauth2.googleapis.com/token",
        jwks_uri="https://www.googleapis.com/oauth2/v3/certs",
        issuer="https://accounts.google.com", id_token_signing_alg_values_supported=["RS256"],
        client_kwargs={"scope": "openid email profile", "code_challenge_method": "S256",
                       "token_endpoint_auth_method": "client_secret_post", "timeout": 10},
    )


@never_cache
@require_POST
def start(request):
    google = client()
    linking = request.POST.get("link") == "1"
    if linking != request.user.is_authenticated or (linking and not request.user.is_staff):
        raise Http404
    target = request.POST.get("next", "")
    if not target.startswith("/") or not url_has_allowed_host_and_scheme(target, allowed_hosts=set()):
        target = "/"
    state = secrets.token_urlsafe(32)
    request.session["google_flow"] = {
        "state": state, "user": request.user.pk, "next": target, "expires": time.time() + 600,
    }
    uri = f"https://{settings.PUBLIC_HOST}{reverse('google_callback')}"
    return google.authorize_redirect(request, uri, state=state, prompt="select_account")


def google_avatar(url):
    """Only fetch Google's own image hosts, and keep a small re-encoded thumbnail."""
    try:
        if not isinstance(url, str):
            return None
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc not in {
            f"lh{i}.googleusercontent.com" for i in range(3, 7)
        }:
            return None
        with get(url, stream=True, timeout=3, allow_redirects=False) as response:
            if response.status_code != 200:
                return None
            data = BytesIO()
            for chunk in response.iter_content(16384):
                data.write(chunk)
                if data.tell() > 1024 * 1024:
                    return None
        with Image.open(data, formats=["JPEG", "PNG", "WEBP"]) as image:
            if max(image.size) > 2048:
                return None
            thumbnail = ImageOps.fit(image.convert("RGB"), (96, 96))
            output = BytesIO()
            thumbnail.save(output, format="JPEG", quality=88)
            return output.getvalue()
    except (RequestException, OSError, ValueError, Image.DecompressionBombError):
        return None


def matched_user(claims, linking_user):
    email, subject = claims.get("email"), claims.get("sub")
    if not (claims.get("email_verified") is True and isinstance(email, str) and email
            and isinstance(subject, str) and 0 < len(subject) <= 255):
        return None
    User = get_user_model()
    try:
        user = User.objects.get(email__iexact=email)
    except (User.DoesNotExist, User.MultipleObjectsReturned):
        return None
    if not user.is_active or not user.is_staff:
        return None
    if linking_user is not None:
        if linking_user != user.pk:
            return None
        try:
            with transaction.atomic():
                GoogleIdentity.objects.get_or_create(user=user, subject=subject)
        except IntegrityError:
            return None
    identity = GoogleIdentity.objects.filter(user=user, subject=subject).first()
    if not identity:
        return None
    changed = []
    for field, claim in (("first_name", "given_name"), ("last_name", "family_name")):
        value = claims.get(claim)
        if not isinstance(value, str):
            continue
        value = value.strip()
        if value and len(value) <= User._meta.get_field(field).max_length and value != getattr(user, field):
            setattr(user, field, value)
            changed.append(field)
    if changed:
        user.save(update_fields=changed)
    avatar = google_avatar(claims.get("picture"))
    if avatar is not None and avatar != identity.avatar:
        identity.avatar = avatar
        identity.save(update_fields=["avatar"])
    return user


@never_cache
@require_GET
def callback(request):
    google = client()
    flow = request.session.pop("google_flow", None)
    if (flow and flow["expires"] > time.time() and flow["user"] == request.user.pk
            and request.GET.get("state") == flow["state"] and request.GET.get("code")
            and not request.GET.get("error")):
        try:
            token = google.authorize_access_token(request, claims_options={
                "iss": {"value": "https://accounts.google.com"},
                "aud": {"value": google.client_id},
            })
            claims = token.get("userinfo") if token.get("id_token") else None
        except (AuthlibBaseError, JoseError, RequestException, ValueError):
            claims = None
        user = matched_user(claims, flow["user"]) if claims else None
        if user:
            if flow["user"] is not None:
                messages.success(request, "Google account linked.")
                return redirect("admin:management")
            login(request, user)
            return redirect(flow["next"])
    messages.error(request, "Google sign-in could not be verified. Check the linked account and try again.")
    return redirect("admin:management" if request.user.is_authenticated else "admin:login")
