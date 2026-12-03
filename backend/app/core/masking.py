"""Masking of personal data shown to other users."""


def mask_name(name: str | None) -> str:
    """Ticker label: the first letter of the person's name, the rest hidden — 'А*****'. The number of stars
    follows the name length but is kept between 3 and 7, so short or long names do not stand out."""
    letters = [ch for ch in (name or "").strip().lstrip("@") if ch.isalnum()]
    if not letters:
        return "Трейдер"
    return letters[0].upper() + "*" * max(3, min(7, len(letters) - 1))
