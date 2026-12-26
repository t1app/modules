"""The shop's categories: added, renamed, deleted and put in order, two levels deep."""

from takeone_core.capabilities import Actor, require
from takeone_core.contracts.content import Can, Column, ContentType, Done, Field, ListQuery, Saved
from takeone_core.rows import page_at

from .. import catalog, export
from ..capabilities import EDIT, VIEW
from ..models import Category
from .ids import number_of

KEPT = "Those with subcategories were kept: {count}. Delete their subcategories first."


def _item(category: Category) -> dict:
    parent = category.parent_id
    return {
        "id": str(category.pk),
        "name": category.name,
        "parent": None if parent is None else str(parent),
        "slug": category.slug,
    }


def _tree(categories: list[Category]) -> list[Category]:
    """Each main category, then its own; both in the owner's order, which they come in."""
    at = {category.pk: n for n, category in enumerate(categories)}
    return sorted(categories, key=lambda c: (at[c.parent_id or c.pk], bool(c.parent_id), at[c.pk]))


def _list(actor: Actor, query: ListQuery) -> tuple[list[dict], int]:
    found = _tree(catalog.list_categories(actor))
    found = [each for each in found if query.q.casefold() in each.name.casefold()]
    products = catalog.products_by_category(actor)
    shown = found[page_at(query.page, query.per_page, total=len(found)).rows]
    return [_item(each) | {"products": products.get(each.pk, 0)} for each in shown], len(found)


def _get(actor: Actor, item_id: str) -> dict:
    return _item(catalog.get_category(actor, number_of(item_id)))


def _add(actor: Actor, values: dict) -> Saved:
    parent = values.get("parent")
    parent_id = None if parent is None else number_of(parent)
    return Saved(_item(catalog.create_category(actor, values.get("name", ""), parent_id)))


def _edit(actor: Actor, item_id: str, changes: dict) -> Saved:
    require(actor, EDIT)  # also when nothing changes
    if "name" in changes:
        return Saved(_item(catalog.rename_category(actor, number_of(item_id), changes["name"])))
    return Saved(_get(actor, item_id))


def _delete(actor: Actor, ids: list[str]) -> Done:
    if len(ids) == 1:
        catalog.delete_category(actor, number_of(ids[0]))
        return Done(1)
    deleted, kept = catalog.delete_categories(actor, [number_of(each) for each in ids])
    return Done(deleted, KEPT.format(count=kept) if kept else "")


def _move(actor: Actor, item_id: str, direction: str) -> None:
    catalog.move_category(actor, number_of(item_id), direction)


CATEGORIES = ContentType(
    key="categories",
    one="category",
    many="Categories",
    title_field="name",
    note="Deleting a category leaves its products in the shop.",
    empty="No categories yet.",
    table=export.CATEGORIES,
    search=True,
    fields=(
        Field(
            key="name",
            kind="text",
            label="Name",
            required=True,
            max_length=catalog.CATEGORY_NAME_MAX,
        ),
        Field(
            key="parent",
            kind="related",
            label="Under",
            help="Leave it empty for a main category. It can't be changed later.",
            to="categories",
            fixed=True,
        ),
        Field(
            key="slug",
            kind="text",
            label="Address",
            help="The end of its page's address. It stays when the name changes.",
            read_only=True,
        ),
    ),
    columns=(
        Column(key="name"),
        Column(key="parent"),
        Column(key="products", label="Products", kind="number"),
        Column(key="slug", minor=True),
    ),
    view=Can(VIEW, _list),
    get=_get,
    add=Can(EDIT, _add),
    edit=Can(EDIT, _edit),
    delete=Can(EDIT, _delete),
    move=Can(EDIT, _move),
)
