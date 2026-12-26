"""Expand/contract check for migrations (deploy/README.md; the rule:
docs/decisions/deploys-and-migrations.md).

A deploy runs the new migrations while the previous code still serves requests (and
rolling back runs no migrations at all), so every migration must keep the database
usable by the code before it:

- adding a table, a nullable column or a column with a database default
  (`db_default`) is fine;
- dropping or renaming a column or table, adding a NOT NULL column without
  `db_default` (Django's `default` is dropped from the column again, so the old code's
  inserts fail), making a column NOT NULL, changing its type, shortening it, or adding
  a unique rule (a field's unique, a UniqueConstraint, unique_together) is not: do it in
  a later deploy, once no running code uses the old shape, and list that migration in
  deploy/reviewed-migrations.txt with the reason.

Database operations inside SeparateDatabaseAndState are checked; operations on a
model created earlier in the same migration are not (nothing running knows it). A
plain AddIndex is only a note (`notes`, shown as a warning): it locks writes while it
builds.

`unreviewed_risky_migrations()` checks every migration on disk (ours and our
dependencies'): a package upgrade that brings a risky migration is reviewed the same
way. RunSQL and RunPython are not inspected.
"""

import sys
import warnings
from pathlib import Path

from django.conf import settings
from django.db import connection, models
from django.db.migrations import operations as ops
from django.db.migrations.loader import MigrationLoader

REMOVALS = (ops.RemoveField, ops.RenameField, ops.RenameModel, ops.DeleteModel, ops.AlterModelTable)
# Operations that need the state before them to be judged.
STATEFUL = (ops.AlterField, ops.AlterUniqueTogether)


class MigrationNote(UserWarning):
    """Worth a look, not a failure (e.g. an index built while writes wait)."""


def reviewed_file() -> Path:
    return Path(settings.BASE_DIR) / "deploy" / "reviewed-migrations.txt"


def reviewed(path: Path | None = None) -> set[str]:
    """`app_label.migration_name` entries of the reviewed list (comments after #)."""
    path = path or reviewed_file()
    names = set()
    for line in path.read_text().splitlines():
        name = line.split("#", 1)[0].strip()
        if name:
            names.add(name)
    return names


def _database_operations(operation) -> list:
    """What an operation does to the database: SeparateDatabaseAndState's own list."""
    if isinstance(operation, ops.SeparateDatabaseAndState):
        return [o for inner in operation.database_operations for o in _database_operations(inner)]
    return [operation]


def _alter_field_risk(operation, state, app_label: str) -> str | None:
    if state is None:
        return None
    model = state.models.get((app_label, operation.model_name_lower))
    old = model.fields.get(operation.name) if model is not None else None
    if old is None:
        return None
    new = operation.field
    if old.null and not new.null:
        return "AlterField to NOT NULL"
    if getattr(old, "db_column", None) != getattr(new, "db_column", None):
        return "AlterField changes the column name"
    if old.get_internal_type() != new.get_internal_type():
        return "AlterField changes the column type"
    old_max, new_max = getattr(old, "max_length", None), getattr(new, "max_length", None)
    if old_max and new_max and new_max < old_max:
        return "AlterField shortens max_length"
    if new.unique and not old.unique and not new.primary_key:
        return "AlterField adds unique"
    return None


def _risk(operation, state, app_label: str) -> str | None:
    if isinstance(operation, REMOVALS):
        return type(operation).__name__
    if isinstance(operation, ops.AddField):
        field = operation.field
        if field.get_internal_type() in connection.data_type_check_constraints:
            return "AddField with a CHECK of its own"  # Citus refuses the two in one command
        if field.many_to_many or field.null or field.db_default is not models.NOT_PROVIDED:
            return None
        return "AddField NOT NULL without db_default"
    if isinstance(operation, ops.AlterField):
        return _alter_field_risk(operation, state, app_label)
    if isinstance(operation, ops.AddConstraint) and isinstance(
        operation.constraint, models.UniqueConstraint
    ):
        return "AddConstraint UniqueConstraint"
    if isinstance(operation, ops.AlterUniqueTogether) and state is not None:
        model = state.models.get((app_label, operation.name_lower))
        before = set(model.options.get("unique_together") or ()) if model is not None else set()
        if set(operation.unique_together or ()) - {tuple(t) for t in before}:
            return "AlterUniqueTogether adds a unique rule"
    return None


def _model_of(operation) -> str | None:
    name = getattr(operation, "model_name_lower", None) or getattr(operation, "name_lower", None)
    return name


def risky_operations(migration, state_before=None) -> list[tuple[str, str]]:
    """(kind, description) of each operation the previous code may not survive.
    `state_before` is the project state before the migration; AlterField and
    AlterUniqueTogether need it (without it, they aren't judged). Operations on a model
    this same migration creates are skipped: no running code knows that model."""
    state = state_before.clone() if state_before is not None else None
    created: set[str] = set()
    found = []
    for operation in migration.operations:
        for db_operation in _database_operations(operation):
            if isinstance(db_operation, ops.CreateModel):
                created.add(db_operation.name_lower)
                continue
            if _model_of(db_operation) in created:
                continue
            kind = _risk(db_operation, state, migration.app_label)
            if kind:
                found.append((kind, db_operation.describe()))
        if state is not None:
            operation.state_forwards(migration.app_label, state)
    return found


def notes(migration) -> list[str]:
    """Things to look at that don't fail the check."""
    found = []
    created: set[str] = set()
    for operation in migration.operations:
        for db_operation in _database_operations(operation):
            if isinstance(db_operation, ops.CreateModel):
                created.add(db_operation.name_lower)
            elif (
                type(db_operation) is ops.AddIndex and db_operation.model_name_lower not in created
            ):
                found.append(
                    f"{db_operation.describe()}: CREATE INDEX locks the table's writes while "
                    "it builds; on a big table use AddIndexConcurrently (atomic = False)"
                )
    return found


def _needs_state(migration) -> bool:
    return any(
        isinstance(db_operation, STATEFUL)
        for operation in migration.operations
        for db_operation in _database_operations(operation)
    )


def _first_party(migration) -> bool:
    module = sys.modules.get(type(migration).__module__)
    path = getattr(module, "__file__", "") or ""
    return path.startswith(str(settings.BASE_DIR)) and "site-packages" not in path


def warn_index_notes() -> None:
    """A MigrationNote warning per note in our own migrations that aren't reviewed."""
    loader = MigrationLoader(None, ignore_no_migrations=True)
    ok = reviewed()
    for key in sorted(loader.graph.nodes):
        migration = loader.graph.nodes[key]
        if f"{key[0]}.{key[1]}" in ok or not _first_party(migration):
            continue
        for note in notes(migration):
            warnings.warn(f"{key[0]}.{key[1]}: {note}", MigrationNote, stacklevel=2)


def unreviewed_risky_migrations() -> list[str]:
    """One line per risky operation in a migration that isn't in the reviewed list."""
    loader = MigrationLoader(None, ignore_no_migrations=True)
    ok = reviewed()
    problems = []
    # The graph's migrations: a squashed migration stands in for those it replaces.
    for key in sorted(loader.graph.nodes):
        label = f"{key[0]}.{key[1]}"
        if label in ok:
            continue
        migration = loader.graph.nodes[key]
        before = loader.project_state(key, at_end=False) if _needs_state(migration) else None
        for kind, description in risky_operations(migration, before):
            problems.append(f"{label}: {kind}: {description}")
    return problems


def unknown_reviewed_entries() -> list[str]:
    """Reviewed entries of installed apps that match no migration on disk."""
    loader = MigrationLoader(None, ignore_no_migrations=True)
    labels = {f"{app}.{name}" for app, name in loader.disk_migrations}
    installed = {app for app, _ in loader.disk_migrations}
    return sorted(
        entry for entry in reviewed() if entry.split(".", 1)[0] in installed and entry not in labels
    )
