"""A business site's routes (hub.urls_tenant puts the module APIs between the two
lists): images, build assets and the sitemap, then every other path as a page of the
build."""

from django.urls import re_path

from takeone_core.media import serve as media_serve

from . import serve, sitemap, tools

tk_urlpatterns = [
    re_path(r"^_tk/img/(?P<key>m/[A-Za-z0-9]{16})\Z", media_serve.image, name="tk-img"),
    re_path(r"^assets/(?P<path>.+)\Z", serve.serve_live_asset, name="tk-asset"),
    re_path(r"^_tk/tools\Z", tools.show_tools, name="tk-tools"),
    re_path(r"^sitemap\.xml\Z", sitemap.serve_sitemap, name="tk-sitemap"),
]

page_urlpatterns = [re_path(r"^(?P<path>.*)\Z", serve.serve_page, name="tk-page")]

urlpatterns = tk_urlpatterns + page_urlpatterns
