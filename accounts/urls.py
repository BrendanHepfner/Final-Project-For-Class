from django.urls import path

from . import views

urlpatterns = [
    path("signup/", views.SignUpView.as_view(), name="signup"),
    path("settings/", views.settings_page, name="settings"),
    path("settings/appearance/", views.save_appearance, name="save_appearance"),
    path("settings/filters/", views.save_default_filters, name="save_default_filters"),
    path("settings/password/", views.change_password, name="change_password"),
    path("settings/delete/", views.delete_account, name="delete_account"),
    path("profile/", views.edit_profile, name="edit_profile"),
]
