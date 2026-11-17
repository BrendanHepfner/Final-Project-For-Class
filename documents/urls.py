from django.urls import path
from . import views


app_name = "documents"
urlpatterns = [
    path("resume/upload/", views.resume_upload, name="resume_upload"),
]
