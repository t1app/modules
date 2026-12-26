"""The marketing apps this server offers: each folder here is one, whose `__init__.py` gives
`APP`, an `interface.MarketingApp`. An app imports nothing of another, and of the rest only the
interface, the audience contract's data and the safe fetcher (`takeone_core.fetch`); this module
knows it only by the interface. Taking a folder out takes that app away, and nothing else."""

import importlib
import logging
import pkgutil
from functools import cache

from ..interface import MarketingApp

logger = logging.getLogger("takeone.marketing")


@cache
def providers() -> dict[str, MarketingApp]:
    """Every app by its name, in the folders' order; read once, on first use. A folder that
    fails to load is left out, and logged."""
    found: dict[str, MarketingApp] = {}
    for folder in sorted(pkgutil.iter_modules(__path__), key=lambda each: each.name):
        if not folder.ispkg:
            continue
        try:
            made = importlib.import_module(f"{__name__}.{folder.name}").APP
        except Exception as error:
            logger.error(
                "marketing.app_broken folder=%s error=%s", folder.name, type(error).__name__
            )
            continue
        found[made.name] = made
    return found


def provider(name: str) -> MarketingApp | None:
    return providers().get(name)
