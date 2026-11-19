from django.contrib import admin, messages

from .models import (
    Application, Company, CompanyBoard, JobFetchLog, JobPosting, JobSearchSettings, UserCompanySite,
)


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ("name", "rating", "reviews_count", "industry", "size", "headquarters", "glassdoor_checked_at")
    list_filter = ("industry", "size")
    search_fields = ("name", "key", "glassdoor_id")
    readonly_fields = ("key", "glassdoor_checked_at", "glassdoor_error", "glassdoor_data")
    actions = ["refresh_ratings"]

    @admin.action(description="Look up Glassdoor ratings now")
    def refresh_ratings(self, request, queryset):
        from . import scraper

        queryset.update(glassdoor_checked_at=None)  # force a fresh lookup
        summary = scraper.refresh_company_ratings(companies=list(queryset), keys=scraper.resolve_keys(request.user))
        if summary is None:
            self.message_user(request, "Glassdoor isn't configured (see JOB_DATA.md).", messages.ERROR)
        else:
            self.message_user(request, f"{summary['found']} of {summary['checked']} found on Glassdoor, "
                                       f"{summary['failed']} failed.")


@admin.register(UserCompanySite)
class UserCompanySiteAdmin(admin.ModelAdmin):
    list_display = ("user", "board", "url", "added_at")
    search_fields = ("user__username", "board__name", "url")


@admin.register(JobSearchSettings)
class JobSearchSettingsAdmin(admin.ModelAdmin):
    list_display = ("user", "has_adzuna", "has_usajobs", "has_rapidapi")
    # Keys are secrets: show whether they're set, not the values.
    fields = ("user",)
    readonly_fields = ("user",)

    @admin.display(boolean=True, description="Adzuna")
    def has_adzuna(self, obj):
        return bool(obj.adzuna_app_id and obj.adzuna_app_key)

    @admin.display(boolean=True, description="USAJOBS")
    def has_usajobs(self, obj):
        return bool(obj.usajobs_api_key)

    @admin.display(boolean=True, description="RapidAPI")
    def has_rapidapi(self, obj):
        return bool(obj.rapidapi_key)


@admin.register(JobPosting)
class JobPostingAdmin(admin.ModelAdmin):
    list_display = (
        "title", "company", "location", "job_type", "work_arrangement",
        "experience_level", "salary_display", "source", "date_posted", "expires_at", "is_active",
    )
    list_filter = (
        "is_active", "source", "job_type", "work_arrangement", "experience_level",
        "industry", "expires_at", ("duplicate_of", admin.EmptyFieldListFilter),
    )
    search_fields = ("title", "company", "location", "description", "external_id")
    list_editable = ("is_active",)
    readonly_fields = ("external_id", "board", "duplicate_of", "first_seen", "last_seen", "raw_data")
    autocomplete_fields = ("employer",)
    actions = ["hide_postings", "show_postings"]

    @admin.display(description="Salary")
    def salary_display(self, obj):
        return obj.salary_display or "-"

    @admin.action(description="Hide selected postings")
    def hide_postings(self, request, queryset):
        queryset.update(is_active=False)

    @admin.action(description="Show selected postings")
    def show_postings(self, request, queryset):
        queryset.update(is_active=True)


@admin.register(CompanyBoard)
class CompanyBoardAdmin(admin.ModelAdmin):
    list_display = ("name", "ats", "slug", "industry", "is_active", "job_count", "last_fetched", "has_error")
    list_filter = ("is_active", "ats", "industry")
    list_select_related = True
    search_fields = ("name", "slug")
    list_editable = ("is_active",)
    readonly_fields = ("last_fetched", "last_error", "job_count")
    actions = ["refresh_now"]

    @admin.display(boolean=True, description="Error")
    def has_error(self, obj):
        return bool(obj.last_error)

    @admin.action(description="Refresh selected boards now")
    def refresh_now(self, request, queryset):
        from . import scraper

        summary = scraper.refresh_boards(boards=list(queryset))
        self.message_user(
            request,
            f"{summary['boards']} board(s) refreshed, {summary['failed']} failed: "
            f"{summary['created']} new postings, {summary['closed']} closed.",
            messages.WARNING if summary["failed"] else messages.SUCCESS,
        )


@admin.register(JobFetchLog)
class JobFetchLogAdmin(admin.ModelAdmin):
    list_display = ("source", "query", "location", "fetched_at", "job_count", "error")
    list_filter = ("source",)
    search_fields = ("query", "location")


@admin.register(Application)
class ApplicationAdmin(admin.ModelAdmin):
    list_display = ("user", "job", "status", "date_added")
    list_filter = ("status",)
    search_fields = ("user__username", "job__title", "job__company")
