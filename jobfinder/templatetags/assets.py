"""{% load assets %}{% asset 'js/search-results.js' %} - like {% static %}, but the address
changes whenever the file does, so browsers never keep running an old copy."""
from django import template

from ..context_processors import versioned

register = template.Library()


@register.simple_tag
def asset(path):
    return versioned(path)
