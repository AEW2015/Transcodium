"""Compare recorded V11d observations. Never change a grant, status, or driver deadline."""


def effective(value, configured):
    """The wall-clock and boot-clock counters are sampled in integer seconds.

    The driver clamps the reported deadline to the signed wall-clock deadline.
    It can report one second earlier when a clock ticks between readings.
    """
    return (type(value) is int and type(configured) is int and configured > 1
            and value in (configured, configured - 1))


def status_fields(text, configured):
    words = text.split()
    fields = dict(w.split("=", 1) for w in words)
    expiry = fields.pop("expires", "")
    if (len(words) != len(fields) + 1 or not expiry.isascii() or not expiry.isdigit()
            or not effective(int(expiry), configured)):
        raise ValueError("invalid effective driver deadline or duplicate status field")
    return fields


def same_snapshot(first, second, configured):
    """Compare all PCI and driver fields except for the bounded clock rounding."""
    if len(first) != 4 or len(second) != 4 or first[:3] != second[:3]:
        return False
    def normalized(row):
        return {**row, "status": status_fields(row["status"], configured)}
    return normalized(first[3]) == normalized(second[3])
