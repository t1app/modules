"""Marks a public endpoint may carry on the site door (takeone_server.site_api).

`@open_while_off`: the endpoint answers while its module is off. Only what must always work
may carry it: a person stopping a website's emails (the clients' one-press unsubscribe,
docs/decisions/security.md). platform/tests/test_public_door.py names every such route."""

import functools


def open_while_off(view):
    """`view` as an endpoint that stays open while its module is off; the one given stays as
    it is. Decorators around it that use functools.wraps keep the mark."""

    @functools.wraps(view)
    def marked(*args, **kwargs):
        return view(*args, **kwargs)

    marked.open_while_off = True
    return marked
