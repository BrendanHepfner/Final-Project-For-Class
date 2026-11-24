"""Template helpers for the bookmark (quick save) button on job cards.

Usage in a template:
    {% load saved_jobs %}
    {% saved_jobs_lookup as saved %}          {# once per page: {job id: saved-job id} #}
    {% include "jobfinder/_save_button.html" with job=job saved=saved %}
"""
from django import template

register = template.Library()


@register.simple_tag(takes_context=True)
def saved_jobs_lookup(context):
    """{job id: Application id} for the logged-in user's Saved Jobs ({} when logged out).

    One query per page, so each card can show a filled or empty bookmark.
    """
    user = context["request"].user
    if not user.is_authenticated:
        return {}
    return dict(user.applications.values_list("job_id", "pk"))


@register.filter
def lookup(mapping, key):
    """{{ saved|lookup:job.pk }} - the value for key, or None."""
    return mapping.get(key) if mapping else None
