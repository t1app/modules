"""The owner's email when the website's daily limit of sign-in codes is reached.

Sent at most once a day per website (counted with `under_limit`, so it holds across web
processes). Core finds the owner and sends it (`takeone_core.contracts.notify`). A failure
is logged by its kind only, never raised: the visitor's answer is the same either way.
"""

import logging

from django.template.loader import render_to_string
from takeone_core.contracts.notify import email_owner
from takeone_core.contracts.platform import site_name
from takeone_core.siteapi.limits import under_limit
from takeone_core.tenancy.context import current_tenant

logger = logging.getLogger("takeone.visitors.notify")

DAY = 24 * 60 * 60
SUBJECT = "Sign-in codes for {site} are paused until tomorrow"


def daily_limit_reached(limit: int) -> None:
    """Tell the current website's owner, once today, that sign-in codes stopped at
    `limit`. Never raises."""
    tenant = current_tenant()
    if not under_limit(f"api:visitors-limit-notice:{tenant.schema_name}", 1, DAY):
        return
    try:
        email_owner(
            SUBJECT.format(site=site_name(tenant)),
            render_to_string(
                "takeone_visitors/email_code/limit.txt", {"site": site_name(tenant), "limit": limit}
            ),
        )
    except Exception as error:  # its text may carry an address: only its kind
        logger.error(
            "visitors.limit_notice failed tenant=%s error=%s", tenant, type(error).__name__
        )
