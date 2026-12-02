"""The fixed 2x2 grid: one lettuce per cell.

Slot numbering:   1 | 2
                  --+--
                  3 | 4
"""


def grid_fractions(settings):
    """Normalised (0..1) cell rectangles keyed by slot, for overlays and cropping."""
    left = float(settings["grid_left"])
    top = float(settings["grid_top"])
    right = float(settings["grid_right"])
    bottom = float(settings["grid_bottom"])
    sx = left + (right - left) * float(settings["grid_split_x"])
    sy = top + (bottom - top) * float(settings["grid_split_y"])
    return {
        1: (left, top, sx, sy),
        2: (sx, top, right, sy),
        3: (left, sy, sx, bottom),
        4: (sx, sy, right, bottom),
    }


def grid_pixels(settings, width, height):
    return {
        slot: (x1 * width, y1 * height, x2 * width, y2 * height)
        for slot, (x1, y1, x2, y2) in grid_fractions(settings).items()
    }


def slot_for_point(cells, x, y):
    for slot, (x1, y1, x2, y2) in cells.items():
        if x1 <= x < x2 and y1 <= y < y2:
            return slot
    return None


def validate(settings):
    """Return an error message, or None if the grid values make sense."""
    try:
        left, top, right, bottom, split_x, split_y = (
            float(settings[k]) for k in
            ("grid_left", "grid_top", "grid_right", "grid_bottom", "grid_split_x", "grid_split_y"))
    except (KeyError, ValueError):
        return "Grid values must be numbers."
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        return "Grid box must satisfy 0 <= left < right <= 1 and 0 <= top < bottom <= 1."
    if not (0 < split_x < 1 and 0 < split_y < 1):
        return "Splits must be strictly between 0 and 1."
    return None
