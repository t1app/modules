"""Core's side of the content types (takeone_core.contracts.content): what a module declares,
checked as a whole (`types_of`); the API built from it (router), what that says (wire), and the
check of what is sent (values, photos)."""

from collections.abc import Iterable, Iterator

from takeone_core.capabilities import Actor, registered
from takeone_core.contracts.content import ContentType, Field
from takeone_core.contracts.declaration import ModuleDeclaration


def types_of(decl: ModuleDeclaration) -> tuple[ContentType, ...]:
    """The content types `decl` declares; ValueError when one is wrong in a way that only
    the whole module shows: a key used twice, a `to` that names no content type of it, a
    capability nobody registered, a table its export doesn't have."""
    types = decl.content() if decl.content else ()
    keys = [each.key for each in types]
    export = decl.data.export() if types and decl.data.export else None
    tables = {table.name for table in export.tables} if export else set()
    for each in types:
        where = f"{decl.module}: content type {each.key}"
        if keys.count(each.key) > 1:
            raise ValueError(f"{where}: two have this key")
        for name, to in _links(each):
            if to not in keys:
                raise ValueError(f"{where}: {name}: to: {to!r} is no content type of the module")
        for name, capability in _capabilities(each):
            if capability not in registered():
                raise ValueError(f"{where}: {name}: unregistered capability {capability!r}")
        if each.table not in tables:
            raise ValueError(f"{where}: table: the module's export has no {each.table!r}")
    return types


def viewable(actor: Actor, types: Iterable[ContentType]) -> frozenset[str]:
    """The keys of those of a module's content `types` that `actor` may view."""
    return frozenset(each.key for each in types if each.view.capability in actor.capabilities)


def _every_field(fields: tuple[Field, ...]) -> Iterator[Field]:
    """`fields`, and the cells of the rows among them."""
    for field in fields:
        yield field
        yield from field.fields


def _links(each: ContentType) -> Iterator[tuple[str, str]]:
    for field in _every_field(each.fields):
        if field.to:
            yield f"field {field.key}", field.to
    for filter_ in each.filters:
        if filter_.to:
            yield f"filter {filter_.key}", filter_.to


def _capabilities(each: ContentType) -> Iterator[tuple[str, str]]:
    for name in ("view", "add", "edit", "delete", "move"):
        if can := getattr(each, name):
            yield name, can.capability
    for action in each.actions:
        yield f"action {action.key}", action.can.capability
    for field in _every_field(each.fields):
        if field.capability:
            yield f"field {field.key}", field.capability
