from django.contrib import admin

from .models import Application, JobPosting


@admin.register(JobPosting)
class JobPostingAdmin(admin.ModelAdmin):
    list_display = (
        "title", "company", "location", "job_type", "work_arrangement",
        "date_posted", "expires_at", "is_active",
    )
    list_filter = ("is_active", "job_type", "work_arrangement", "company", "expires_at")
    search_fields = ("title", "company", "location", "description")
    list_editable = ("is_active",)
    actions = ["hide_postings", "show_postings"]

    @admin.action(description="Hide selected postings")
    def hide_postings(self, request, queryset):
        queryset.update(is_active=False)

    @admin.action(description="Show selected postings")
    def show_postings(self, request, queryset):
        queryset.update(is_active=True)


@admin.register(Application)
class ApplicationAdmin(admin.ModelAdmin):
    list_display = ("user", "job", "status", "date_added")
    list_filter = ("status",)
    search_fields = ("user__username", "job__title", "job__company")
