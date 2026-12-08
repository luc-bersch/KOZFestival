"""Grenzen van sponsoring en vrijkaarten. Dezelfde gedachte als
``festival/limits.py``: ver boven gewoon gebruik, maar één account kan de app
er niet mee vullen."""

from festival.limits import room_left

__all__ = ["room_left"]

MAX_PACKAGES_PER_EDITION = 100
MAX_DEALS_PER_EDITION = 500
MAX_LINES_PER_DEAL = 30
MAX_TICKET_TYPES = 40
MAX_FREE_TICKET_ROWS = 1000
# Zoveel relaties staan er hoogstens op het scherm; zoeken vindt de rest.
MAX_RELATIONS_SHOWN = 200
