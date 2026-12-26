"""Plan limits (the photo storage allowance, ...): ours to set per plan, not owner
settings. Read through the platform's hook, `takeone_core.contracts.platform.plan_limit`,
so modules never import the platform. Without it (a self-host), `no_plan` gives None
and each module's default applies.
"""

from takeone_core.contracts.platform import plan_limit


def no_plan(tenant, name: str) -> int | None:
    """The self-host default: no plan sets anything."""
    return None


def limit(tenant, name: str, default: int) -> int:
    """The plan limit `name` for `tenant`, or `default` when the plan sets none."""
    value = plan_limit(tenant, name)
    return default if value is None else value
