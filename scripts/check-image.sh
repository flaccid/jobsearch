#!/usr/bin/env bash
# Build from Git, not from a workspace containing private data or test artifacts.
set -euo pipefail
revision=$(git rev-parse HEAD)
image=${1:-jobsearch-check:$revision}
git archive "$revision" | docker build --provenance=false --label "org.opencontainers.image.revision=$revision" -t "$image" -
docker run --rm --network none --tmpfs /data:uid=10001,gid=10001,mode=0700 \
  -e JOB_SEARCH_HOST=localhost "$image" sh -ec '
    python -m pip check
    python manage.py check
    python manage.py migrate --noinput
    python manage.py collectstatic --noinput
    python manage.py shell -c "
import re
from django.test import Client
from django.templatetags.static import static
client = Client(HTTP_HOST=\"localhost\")
login = client.get(\"/login/\", secure=True)
assert login.status_code == 200
for name in (\"wallaby.css\", \"account_menu.js\", \"jobsearch.webmanifest\"):
    url = static(\"tracker/\" + name)
    assert re.search(r\"[.][a-f0-9]{12}[.]\", url), url
    if name != \"account_menu.js\":
        assert url.encode() in login.content, url
    asset = client.get(url, secure=True)
    assert asset.status_code == 200 and \"immutable\" in asset[\"Cache-Control\"], url
    asset.close()
assert client.get(\"/static/admin/css/base.css\").status_code == 200
"
  '
