"""The square icon on a job: the company's color with a picture for the job type.

Use it in a template with:  {% load job_icon %}  {% job_icon job %}
"""
import zlib

from django import template
from django.utils.html import format_html

from ..models import JobPosting

register = template.Library()

# All dark enough for a white picture on top.
COMPANY_COLORS = [
    "#1F5F8B",  # blue
    "#2E7D5B",  # green
    "#A85B16",  # orange
    "#5B4A9E",  # purple
    "#0F7173",  # teal
    "#9C3D3D",  # brick red
    "#70193D",  # maroon
    "#4A5A6A",  # slate
]

# Bootstrap Icons names
TYPE_ICONS = {
    JobPosting.JobType.INTERNSHIP: "bi-mortarboard",
    JobPosting.JobType.FULL_TIME: "bi-briefcase",
    JobPosting.JobType.PART_TIME: "bi-clock",
    JobPosting.JobType.CONTRACT: "bi-file-earmark-text",
}


def company_color(name):
    """The same company always gets the same color, on every page and after a restart."""
    key = (name or "").strip().lower().encode("utf-8")
    return COMPANY_COLORS[zlib.crc32(key) % len(COMPANY_COLORS)]


@register.simple_tag
def job_icon(job):
    return format_html(
        '<span class="job-icon" style="background: {}" aria-hidden="true"><i class="bi {}"></i></span>',
        company_color(job.company),
        TYPE_ICONS.get(job.job_type, "bi-briefcase"),
    )
