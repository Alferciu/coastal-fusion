"""Session-owned canonical track numbers."""
import re


def canonical_track_number(value):
    """Accept only the current identifier; never invent an alias."""
    if value is not None and (not isinstance(value, str) or re.fullmatch(r"TR[0-9]{3}", value) is None):
        raise ValueError("A track identifier must use TR followed by three digits.")
    return value


class TrackNumberAllocator:
    """Numbers belong to the surveillance session, including discarded tracks."""
    def __init__(self, next_number=1):
        if not isinstance(next_number, int) or not 1 <= next_number <= 1000:
            raise ValueError("The next track number must lie between 1 and 1000.")
        self.next_number = next_number

    @property
    def exhausted(self):
        return self.next_number > 999

    def allocate(self):
        if self.exhausted:
            return None
        number = f"TR{self.next_number:03d}"
        self.next_number += 1
        return number
