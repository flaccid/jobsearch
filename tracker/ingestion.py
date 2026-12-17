from django.db import transaction
from django.utils import timezone

from .models import Listing, Opportunity, Revision


@transaction.atomic
def ingest(board, external_id, fields, *, initial_stage="inbox", expires_at=None):
    """Update source-owned fields without touching the reviewer's decisions."""
    listing = Listing.objects.filter(board=board, external_id=external_id).first()
    method, _, site = board.partition(":")
    related = None
    if method in {"jobspy", "alert"}:
        counterpart = "alert" if method == "jobspy" else "jobspy"
        related = Listing.objects.filter(board=f"{counterpart}:{site}", external_id=external_id).first()
        if not related:
            related = Listing.objects.filter(board=f"qualify:{site}", external_id=external_id).first()
    # Keep the richer JobSpy posting as the display record; still capture alert revisions.
    update_display = not (method == "alert" and related)
    if listing is None:
        matches = list(Opportunity.objects.filter(url=fields["url"], listings__isnull=True)[:2])
        if related:
            matches = [related.job]
        if len(matches) == 1:
            job = matches[0]
            previous = fields if related else {key: getattr(job, key) for key in fields}
            if update_display:
                Opportunity.objects.filter(pk=job.pk).update(**fields)
        else:
            job = Opportunity.objects.create(**fields, stage=initial_stage)
            previous = fields
        listing = Listing.objects.create(job=job, board=board, external_id=external_id,
                                         last_seen=timezone.now(), expires_at=expires_at)
        if previous != fields:
            Revision.objects.create(listing=listing, snapshot=previous)
        result = "new"
    else:
        listing.last_seen = timezone.now()
        if expires_at is not None:
            listing.expires_at = expires_at
        listing.save(update_fields=["last_seen", "expires_at"])
        if listing.revisions.latest("pk").snapshot == fields:
            return "unchanged"
        if update_display:
            Opportunity.objects.filter(pk=listing.job_id).update(**fields)
        result = "changed"
    Revision.objects.create(listing=listing, snapshot=fields)
    return result
