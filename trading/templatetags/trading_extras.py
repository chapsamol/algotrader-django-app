# =============================================================================
# trading/templatetags/trading_extras.py (New File)
# =============================================================================
from django import template

register = template.Library()

@register.filter(name='get_item')
def get_item(dictionary, key):
    """
    A custom template filter to allow looking up a dictionary item by key.
    Usage: {{ my_dictionary|get_item:my_key }}
    """
    return dictionary.get(key)
