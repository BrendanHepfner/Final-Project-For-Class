from django.urls import path

from . import views

app_name = "jobfinder"

urlpatterns = [
    path("", views.home, name="home"),
    path("contact/", views.contact, name="contact"),
    path("search/", views.search_jobs, name="search_jobs"),
    path("search/count/", views.search_count, name="search_count"),
    path("search/suggestions/", views.search_suggestions, name="search_suggestions"),
    path("search/updates/", views.search_updates, name="search_updates"),
    path("jobs/<int:pk>/panel/", views.job_panel, name="job_panel"),
    path("jobs/<int:pk>/company/", views.company_card, name="company_card"),
    path("jobs/<int:pk>/", views.job_detail, name="job_detail"),
    path("jobs/<int:pk>/save/", views.save_job, name="save_job"),
    path("profile/", views.user_information, name="user_information"),
    path("profile/location/", views.save_home_location, name="save_home_location"),
    path("profile/sites/", views.add_company_site, name="add_company_site"),
    path("profile/sites/<int:pk>/delete/", views.remove_company_site, name="remove_company_site"),
    path("tracker/", views.tracker, name="tracker"),
    path("tracker/<int:pk>/status/", views.application_status, name="application_status"),
    path("tracker/<int:pk>/delete/", views.application_delete, name="application_delete"),
]
