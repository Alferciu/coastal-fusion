"""Localized presentation of study measurements. Never used for analysis."""
from decimal import Decimal, localcontext


def _number(value):
    if value is not None:
        number = Decimal(str(value))
        if number.is_finite():
            return number
    return None


def _local(text, language):
    spanish = language if isinstance(language, bool) else language.startswith("es")
    return text.translate(str.maketrans(".,", ",.")) if spanish else text


def format_value(value, unit, language="es", decimals=2, *, age_unit="s",
                 exact=False, show_unit=True):
    """Render a reading, retaining a visible bound for nonzero rounded values.

    Exact readings in the source unit retain the shortest round-trip decimal.
    Conversion of a duration to a recurring decimal is for display only.
    """
    x = _number(value)
    if x is None:
        return "—"
    if unit == "fraction":
        x *= 100
        unit = "%"
    elif unit == "s" and age_unit != "s":
        x /= {"ms": Decimal(".001"), "min": 60, "h": 3600}[age_unit]
        unit = age_unit
    if unit == "count":
        unit = ""
        if x == x.to_integral_value():
            decimals = 0
            x = x.to_integral_value()
    if not x:
        x = x.copy_abs()
    if exact:
        text = str(x)
    elif x.adjusted() > 11:
        text = format(x, f".{decimals}E")
    else:
        text = format(x, f",.{decimals}f")
        if x and not Decimal(text.replace(",", "")):
            text = ("<" if x > 0 else ">−") + format(Decimal(1).scaleb(-decimals), "f")
    return _local(text, language) + (f" {unit}" if show_unit and unit else "")


def _seconds(number):
    if not number:
        return "0"
    text = format(number, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def format_time(t, language="es", *, suffix=True):
    number = _number(t)
    if number is None:
        return "—"
    return _local(_seconds(number), language) + (" s" if suffix else "")


def clock_time(t, language="es"):
    number = _number(t)
    if number is None:
        return "—"
    with localcontext() as context:
        context.prec = max(28, number.adjusted() + 2)
        minutes, seconds = divmod(number.copy_abs(), 60)
        clock = f"{int(minutes):02d}:" + ("0" if seconds < 10 else "") + _seconds(seconds)
    return ("−" if number < 0 else "") + _local(clock, language)
