"""Allocate distinct simulated MMSIs.

ITU-R M.585-10, Annex 1 Section 1, and the ITU GLAD MID table
(checked 2026-11-02): ship identities are MID + six decimal digits;
224 and 225 belong to Spain. No allocation lookup or radio transmission occurs.
"""
def next_test_mmsi(existing=()):
    """Choose a distinct test value; format compatibility is not allocation."""
    existing = set(existing)
    for number in range(1, 1000000):
        candidate = f"224{number:06d}"
        if candidate not in existing:
            return candidate
    raise ValueError("No unused simulated identity remains in the selected test range.")
