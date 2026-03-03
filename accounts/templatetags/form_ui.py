from django import template

register = template.Library()


@register.filter
def widget_type(bound_field):
    return bound_field.field.widget.__class__.__name__
