"""The mail services this server offers: each folder here is one, whose `__init__.py` gives
`PROVIDER`, a `takeone_core.contracts.notify.Provider`. A provider imports nothing of another,
and of the rest only the interface and the safe fetcher (`takeone_core.fetch`); this module
knows it only by the interface. Taking a folder out takes that service away, and nothing else."""

import importlib
import logging
import pkgutil
from functools import cache

from takeone_core.contracts.notify import Provider

logger = logging.getLogger("takeone.mail")


@cache
def providers() -> dict[str, Provider]:
    """Every provider by its name, in the folders' order; read once, on first use. A folder
    that fails to load is left out, and logged."""
    found: dict[str, Provider] = {}
    for folder in sorted(pkgutil.iter_modules(__path__), key=lambda each: each.name):
        if not folder.ispkg:
            continue
        try:
            made = importlib.import_module(f"{__name__}.{folder.name}").PROVIDER
        except Exception as error:
            logger.error(
                "mail.provider_broken folder=%s error=%s", folder.name, type(error).__name__
            )
            continue
        found[made.name] = made
    return found


def provider(name: str) -> Provider | None:
    return providers().get(name)
