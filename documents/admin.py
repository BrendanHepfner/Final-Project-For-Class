from django.contrib import admin

from .models import Resume


@admin.register(Resume)
class ResumeAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "is_primary", "total_yoe", "degree", "created_at")
    list_filter = ("is_primary", "degree")
    search_fields = ("name", "user__username", "raw_text")
    readonly_fields = ("created_at", "updated_at")
