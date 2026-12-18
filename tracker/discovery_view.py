from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .discovery import commit_batch, current_batch, report, save_batch
from .discovery_input import MAX_BYTES, clean, parse_inputs
from .job_search import QUERIES, linkedin_searches


def documents(request):
    text = request.POST.get("results", "").strip()
    if text:
        yield text.encode()
    for upload in request.FILES.getlist("files"):
        yield upload.read(MAX_BYTES + 1)


@require_http_methods(["GET", "POST"])
def discovery(request):
    if not request.user.has_perm("tracker.view_opportunity"):
        raise PermissionDenied
    if request.method == "POST":
        action = request.POST.get("action")
        token = request.POST.get("token", "")
        try:
            if action == "preview":
                payload = parse_inputs(documents(request))
                term = request.POST.get("term")
                if term in QUERIES and term not in payload["queries"]:
                    payload["queries"].append(term)
                save_batch(request.user, payload)
            elif action == "import":
                if not request.user.has_perm("tracker.add_opportunity"):
                    raise PermissionDenied
                selected = set(request.POST.getlist("selected"))
                earmark = set(request.POST.getlist("earmark"))
                imported = commit_batch(request.user, token, selected, earmark)
                messages.success(request, f"Imported {len(imported)} opportunities. Earmarked {len(earmark)}.")
            elif action in ("discard", "details"):
                with transaction.atomic():
                    batch = current_batch(request.user, token)
                    if action == "discard":
                        batch.delete()
                    else:
                        item = next((r for r in batch.payload["jobs"] if r["id"] == request.POST.get("id")), None)
                        if not item:
                            raise ValueError("The selected posting is not in this review.")
                        item.update(clean({**item, **{k: request.POST.get(k, "") for k in
                                                       ("company", "title", "location", "description", "job_type")}}))
                        save_batch(request.user, batch.payload)
            else:
                raise ValueError("Choose a discovery action.")
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect("discovery")
    batch = current_batch(request.user)
    review = report(batch.payload, request.user) if batch else None
    if review:
        source = {row["id"]: row for row in batch.payload["jobs"]}
        for row in review["results"]:
            row["posting"] = source[row["id"]]
        review["results"].sort(key=lambda r: (r["decision"] != "new", not r["recommended"], r["decision"]))
    return render(request, "tracker/discovery.html", {
        **admin.site.each_context(request), "title": "Discovery", "batch": batch,
        "review": review, "searches": linkedin_searches(),
    })
