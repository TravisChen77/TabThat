"""Calibration format shared by the editor and the optional vision worker."""

MAX_FRET = 19
FRET_CENTERS = "fret_centers"


def wire_bounds(data):
    """Return the two outside boundaries of the selected physical frets."""
    frets = data.get("frets")
    mode = data.get("calibration_mode", "wires")  # Untagged saved calibrations.
    if mode not in ("wires", FRET_CENTERS):
        raise ValueError("Unknown calibration mode.")
    minimum = 1 if mode == FRET_CENTERS else 0
    if (not isinstance(frets, list) or len(frets) != 2
            or any(type(f) is not int for f in frets)
            or not minimum <= frets[0] < frets[1] <= MAX_FRET):
        raise ValueError(f"Choose two increasing whole numbers from {minimum} to {MAX_FRET}.")
    return frets[0] - minimum, frets[1]
