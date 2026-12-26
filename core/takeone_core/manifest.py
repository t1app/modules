"""A module's manifest: what the server must know about it before Django's settings exist
(docs/modules/standard.md §3). The declaration (`contracts.declaration`) says the rest, once
Django runs. This file, and every module's `manifest.py`, imports the standard library only.

A module names its manifest as an entry point in its pyproject.toml:

    [project.entry-points."takeone.modules"]
    takeone_shop = "takeone_shop.manifest:MANIFEST"
"""

import os
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from importlib.metadata import entry_points

GROUP = "takeone.modules"
ALLOW_LIST = "TAKEONE_MODULES"  # the environment's: only these modules, comma separated


@dataclass(frozen=True)
class Manifest:
    # The module's Django app, installed in every website's schema: its package's name.
    app: str
    # Its apps whose tables are in the public schema, one set for every website.
    public_apps: tuple[str, ...] = ()
    # A URL module mounted at the root of the platform's host.
    platform_urls: str = ""
    # The same at the root of a self-host's one website: only what needs no sign-in.
    website_urls: str = ""
    # Paths the pre-launch gate leaves open on the platform's hosts (whole path, regex).
    gate_public: tuple[str, ...] = ()
    # Paths it leaves open on every website's own host (whole path, regex): only what must work
    # before launch too, as a person stopping a website's emails.
    gate_site_public: tuple[str, ...] = ()
    # Its Django settings, read from the environment it is given.
    settings: Callable[[Mapping[str, str]], dict[str, object]] | None = None
    # What some of those settings are in tests (no real network, no real keys).
    tests: Mapping[str, object] = field(default_factory=dict)


def installed(environ: Mapping[str, str] = os.environ) -> list[Manifest]:
    """The installed modules' manifests, in name order."""
    entries = {entry.name: entry for entry in entry_points(group=GROUP)}
    allowed = {name.strip() for name in environ.get(ALLOW_LIST, "").split(",")} - {""}
    if unknown := sorted(allowed - entries.keys()):
        raise RuntimeError(f"{ALLOW_LIST}: not an installed module: {', '.join(unknown)}")
    manifests = []
    for name in sorted(allowed or entries):
        manifest = entries[name].load()
        if manifest.app != name:
            raise RuntimeError(f"{name}'s manifest is for the app {manifest.app}")
        manifests.append(manifest)
    return manifests


def module_settings(
    manifests: Iterable[Manifest], environ: Mapping[str, str], taken: Collection[str]
) -> dict[str, object]:
    """Every module's settings together. A name has one owner: not two modules, and none of
    the hub's or Django's (`taken`)."""
    values: dict[str, object] = {}
    owners: dict[str, str] = {}
    for manifest in manifests:
        own = manifest.settings(environ) if manifest.settings else {}
        for name, value in own.items():
            if name in taken:
                raise RuntimeError(f"{manifest.app} sets {name}, which isn't a module's to set")
            if name in owners:
                raise RuntimeError(f"{owners[name]} and {manifest.app} both set {name}")
            owners[name] = manifest.app
            values[name] = value
    return values


def settings_in_tests(manifests: Iterable[Manifest]) -> dict[str, object]:
    """What the modules' settings are in tests. A module changes only settings of its own."""
    values: dict[str, object] = {}
    for manifest in manifests:
        own = manifest.settings({}) if manifest.settings else {}
        if foreign := sorted(manifest.tests.keys() - own.keys()):
            raise RuntimeError(
                f"{manifest.app}'s `tests` names settings it doesn't set: {', '.join(foreign)}"
            )
        values.update(manifest.tests)
    return values
