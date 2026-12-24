from math import isfinite


def identifier(value):
    """Normalize the spelling shared by invoice, GPS and fleet records."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float):
        if not isfinite(value):
            return None
        if value.is_integer():
            value = int(value)
    return str(value).strip() or None
