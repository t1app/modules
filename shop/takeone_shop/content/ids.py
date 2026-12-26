"""An item's id in the API is a text; the services know rows and orders by a number."""

import re

from takeone_core.rows import MAX_ID


def number_of(item_id: str, most: int = MAX_ID) -> int:
    """The number `item_id` writes; 0, which names nothing, when it writes none up to `most`."""
    number = int(item_id) if re.fullmatch(r"[1-9][0-9]{0,18}", item_id) else 0
    return number if number <= most else 0
