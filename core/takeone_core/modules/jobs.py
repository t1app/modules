"""The modules' background jobs (found by Procrastinate's task autodiscovery)."""

from takeone_core.tenancy.jobs import tenant_task

from . import exports


@tenant_task(queue="imports")
def write_module_export(schema_name: str, export_id: int) -> None:
    """Write a big module export to private storage (`exports.write`), on the imports
    worker so it never holds a web worker or delays a chat turn."""
    exports.write(export_id)
