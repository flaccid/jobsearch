from django import template

from tracker.descriptions import readable_text

register = template.Library()
register.filter("ad_text", readable_text)
