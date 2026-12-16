"""Coordinate spaces for the MEUNIERE driver.

Spaces
------
guest / display
    The 1024x768 Android display of the guest.  ``adb shell input tap``
    consumes this space.
screenshot
    Pixel coordinates of a 1024x768 screencap.  The screencap covers the
    whole display, so this space is identical to guest space.
game
    The 16:9 FGO picture expressed in the 1280x720 reference used by
    FGO-py's published crop geometry.  FGO letterboxes that picture
    inside the 4:3 display: 1024x576 content centred vertically, rows
    96..671, with 96-row bars above and below.

The letterbox offset follows from the 4:3 / 16:9 fit:
768 - 1024*9/16 = 192, and 192 >> 1 = 96.

All conversions are exact rational arithmetic.  Inputs may be int, float
or Fraction; results are Fractions (convert with float() at the edge).
"""

from fractions import Fraction

GAME_WIDTH = 1280
GAME_HEIGHT = 720
SCREEN_WIDTH = 1024
SCREEN_HEIGHT = 768
LETTERBOX_TOP = 96
CONTENT_HEIGHT = 576


def _frac(value):
    if isinstance(value, Fraction):
        return value
    return Fraction(value)


def game_to_screen(x, y):
    """Map a point from 1280x720 game space to 1024x768 screenshot space."""
    fx, fy = _frac(x), _frac(y)
    return (fx * SCREEN_WIDTH / GAME_WIDTH,
            LETTERBOX_TOP + fy * CONTENT_HEIGHT / GAME_HEIGHT)


def screen_to_game(x, y):
    """Map a point from 1024x768 screenshot space to 1280x720 game space."""
    fx, fy = _frac(x), _frac(y)
    return (fx * GAME_WIDTH / SCREEN_WIDTH,
            (fy - LETTERBOX_TOP) * GAME_HEIGHT / CONTENT_HEIGHT)


def game_rect_to_screen(rect):
    """Map an (x1, y1, x2, y2) rect from game space to screenshot space."""
    x1, y1, x2, y2 = rect
    sx1, sy1 = game_to_screen(x1, y1)
    sx2, sy2 = game_to_screen(x2, y2)
    return (sx1, sy1, sx2, sy2)


def round_half_up(value):
    """Round a Fraction/int/float to an int, halves toward +infinity."""
    return int((_frac(value) + Fraction(1, 2)).__floor__())


def round_rect(rect):
    """Round a Fraction rect to integer pixel bounds."""
    return tuple(round_half_up(v) for v in rect)


def to_tap(x, y):
    """Round a point to integer tap coordinates."""
    return (round_half_up(x), round_half_up(y))


def guest_to_screen(x, y):
    """Guest space and screenshot space coincide on this guest."""
    return (_frac(x), _frac(y))


def screen_to_guest(x, y):
    """Screenshot space and guest space coincide on this guest."""
    return (_frac(x), _frac(y))
