from django.contrib import admin
from django.urls import path
from django.views.generic import RedirectView

from .views import dismiss_search_review, ranked_jobs, search_settings, source_pilot, upload_alert
from .qualify_view import capture_extension, qualify
from .discovery_view import discovery
from .applications import application, application_extension, application_file, archive_files, career_release, submitted_file
from .ad_archive import archived_ad
from .materials import materials, preview_document, review_release
from .rehearsal import drafting_models, rehearsal, suggest
from .contacts import contacts, prefill_answers
from .writing import writing_preferences
from .variants import tailor, preview_variant
from . import google_login

urlpatterns = [
    path("auth/google/", google_login.start, name="google_start"),
    path("auth/google/callback/", google_login.callback, name="google_callback"),
    path("applications/<int:pk>/prefill/", admin.site.admin_view(prefill_answers), name="prefill_answers"),
    path("applications/writing/", admin.site.admin_view(writing_preferences), name="writing_preferences"),
    path("applications/drafting-models/", admin.site.admin_view(drafting_models), name="drafting_models"),
    path("applications/contacts/", admin.site.admin_view(contacts), name="contacts"),
    path("applications/browser-extension.zip", admin.site.admin_view(application_extension), name="application_extension"),
    path("applications/materials/", admin.site.admin_view(materials), name="materials"),
    path("applications/materials/<int:pk>/", admin.site.admin_view(review_release), name="review_release"),
    path("applications/materials/<int:pk>/<str:kind>/", admin.site.admin_view(preview_document), name="preview_document"),
    path("applications/rehearsal/", admin.site.admin_view(rehearsal), name="rehearsal"),
    path("applications/rehearsal/suggest/", admin.site.admin_view(suggest), name="practice_suggest"),
    path("applications/<int:pk>/suggest/", admin.site.admin_view(suggest), name="suggest"),
    path("applications/<int:pk>/", admin.site.admin_view(application), name="application"),
    path("applications/<int:pk>/resume/", admin.site.admin_view(tailor), name="tailor"),
    path("applications/<int:pk>/resume/<int:variant>/", admin.site.admin_view(preview_variant), name="preview_variant"),
    path("applications/<int:pk>/ad/", admin.site.admin_view(archived_ad), name="archived_ad"),
    path("applications/<int:pk>/files/<str:kind>/", admin.site.admin_view(application_file), name="application_file"),
    path("applications/<int:pk>/archive/", admin.site.admin_view(archive_files), name="archive_files"),
    path("applications/<int:pk>/archive/<int:file_id>/", admin.site.admin_view(submitted_file), name="submitted_file"),
    path("applications/<int:pk>/materials/", admin.site.admin_view(career_release), name="career_release"),
    path("qualify/browser-extension.zip", admin.site.admin_view(capture_extension), name="capture_extension"),
    path("tracker/opportunity/qualify/", admin.site.admin_view(qualify), name="qualify"),
    path("tracker/opportunity/discovery/", admin.site.admin_view(discovery), name="discovery"),
    path("tracker/opportunity/ranked/", admin.site.admin_view(ranked_jobs), name="ranked_jobs"),
    path("search/review/dismiss/", admin.site.admin_view(dismiss_search_review), name="dismiss_search_review"),
    path("admin/source-refresh/", admin.site.admin_view(source_pilot), name="source_pilot"),
    path("admin/settings/search/", admin.site.admin_view(search_settings), name="search_settings"),
    path("pilot/", RedirectView.as_view(pattern_name="source_pilot", query_string=True)),
    path("settings/search/", RedirectView.as_view(pattern_name="search_settings")),
    path("alerts/import/", admin.site.admin_view(upload_alert), name="import_alert"),
    path("", admin.site.urls),
]
