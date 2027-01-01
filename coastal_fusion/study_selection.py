"""Bilingual labels for reference object selections, independent of stored filter polarity."""


def selection_label(included, names, language="es"):
    en = language.startswith("en")
    selected = names.keys() & set(included)
    removed = names.keys() - selected
    if not removed:
        return "Original GOSPA" if en else "GOSPA original"

    def caption(keys):
        key, = keys
        name = names[key] or key
        if not en and name != key and name[1:2].islower():
            return name[:1].lower() + name[1:]
        return name

    if len(removed) == 1:
        return ("GOSPA excluding " if en else "GOSPA sin ") + caption(removed)
    if len(selected) == 1:
        return ("GOSPA for " if en else "GOSPA para ") + caption(selected)
    if en:
        return f"Selection GOSPA ({len(selected)} of {len(names)} objects)"
    return f"GOSPA de la selección ({len(selected)} de {len(names)} objetos)"
