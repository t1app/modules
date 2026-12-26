from takeone_core.manifest import Manifest

MANIFEST = Manifest(
    app="takeone_clients",
    # The link that stops a website's emails works before launch too (api/site.py).
    gate_site_public=(r"/_tk/api/clients/stop/[A-Za-z0-9_:-]{1,300}",),
)
