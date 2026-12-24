"""Formatting helpers. They match the bash version's output exactly."""

KB_PER_MB = 1024
KB_PER_GB = 1024 * 1024


def human(kb: float) -> str:
    """A size in KB as the menu shows it: "0 MB", "under 1 MB", "512 MB", "1.6 GB"."""
    if kb < 0:
        return "size unknown"
    if kb < KB_PER_MB:
        return "0 MB" if kb == 0 else "under 1 MB"
    if kb < KB_PER_GB:
        return "%d MB" % (kb // KB_PER_MB)
    return "%.1f GB" % (kb / KB_PER_GB)


def gb(kb: float) -> str:
    """A size in KB as a bare number of GB with one decimal: "12.4"."""
    return "%.1f" % (kb / KB_PER_GB)


def clean(text: str) -> str:
    """Remove the characters that would break a TSV row or a SwiftBar menu line."""
    for ch in "\t|\"\\\n\r":
        text = text.replace(ch, "")
    return text
