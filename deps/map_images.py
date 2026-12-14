"""Map artwork lookup for the match-start GIF.

Images live in ``assets/maps/<slug>.jpg`` (800x450, downloaded from Ubisoft's map pages). Map names come
from several sources (stats.cc presence, R6 Tracker, our DB) and spell some maps differently, so every
name is reduced to a slug first.
"""

import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Optional

from PIL import Image

MAPS_DIR = Path(__file__).resolve().parent.parent / "assets" / "maps"

# Slugs of names that differ from the file name (anything else is looked up directly).
_SLUG_ALIASES = {
    "kafedostoyevsky": "cafedostoyevsky",
    "closequarter": "closequarters",
    "hereford": "herefordbase",
    "nighthaven": "nighthavenlabs",
    "plane": "presidentialplane",
}


def map_slug(map_name: str) -> str:
    """``"Café Dostoyevsky"`` / ``"Kafe Dostoyevsky"`` -> ``"cafedostoyevsky"``."""
    ascii_name = unicodedata.normalize("NFKD", map_name).encode("ascii", "ignore").decode("ascii")
    slug = "".join(ch for ch in ascii_name.lower() if ch.isalnum())
    return _SLUG_ALIASES.get(slug, slug)


@lru_cache(maxsize=1)
def _known_map_slugs() -> frozenset[str]:
    return frozenset(path.stem for path in MAPS_DIR.glob("*.jpg"))


def is_known_map(name: Optional[str]) -> bool:
    """True when ``name`` is a Siege map the bot has artwork for (``"Nighthaven Labs"``, ``"Kafe Dostoyevsky"``)."""
    return bool(name) and map_slug(name or "") in _known_map_slugs()


def load_map_image(map_name: Optional[str]) -> Optional[Image.Image]:
    """The map's artwork as an RGB image, or None when the map is unknown or has no artwork."""
    if not map_name:
        return None
    path = MAPS_DIR / f"{map_slug(map_name)}.jpg"
    if not path.is_file():
        return None
    with Image.open(path) as image:
        return image.convert("RGB")
