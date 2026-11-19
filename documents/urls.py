from django.urls import path

from . import views

app_name = "documents"
urlpatterns = [
    path("resume/upload/", views.resume_upload, name="resume_upload"),
    path("resume/<int:pk>/", views.resume_detail, name="resume_detail"),
    path("resume/<int:pk>/file/", views.resume_file, name="resume_file"),
    path("resume/<int:pk>/reparse/", views.resume_reparse, name="resume_reparse"),
    path("resume/<int:pk>/skill/", views.resume_skill, name="resume_skill"),
    path("resume/<int:pk>/primary/", views.resume_make_primary, name="resume_make_primary"),
    path("resume/<int:pk>/delete/", views.resume_delete, name="resume_delete"),
]
