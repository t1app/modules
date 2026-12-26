"""The addresses of a website's own server: its pictures, the modules' APIs for visitors, the
API for the owner's programs, a payment provider's webhook, /admin and its sign-in, and then
every other path as a page. hub/urls_tenant.py is the same on take.one."""

from django.conf import settings
from django.urls import include, path, re_path
from django.views.static import serve
from takeone_admin.urls import urlpatterns as admin_urlpatterns
from takeone_core.siteapi.errors import not_found_view
from takeone_core.themes.urls import page_urlpatterns, tk_urlpatterns

from .key_api import key_api
from .sign_in import sign_in
from .site_api import site_api
from .stock import urlpatterns as stock_urlpatterns

# The pictures' originals, which the panel shows large. Nothing else that is stored has an address.
_originals = re_path(
    r"^media/(?P<path>t/[a-z0-9_]+/original_images/[A-Za-z0-9._-]+)\Z",
    serve,
    {"document_root": settings.MEDIA_ROOT},
)

urlpatterns = [
    _originals,
    *tk_urlpatterns,
    *stock_urlpatterns,
    path("_tk/api/", site_api.urls),
    re_path(r"^_tk/api/", not_found_view),
    path("api/v1/", key_api.urls),
    re_path(r"^api/v1/", not_found_view),
    *[path("", include(urlconf)) for urlconf in settings.TAKEONE_MODULE_WEBSITE_URLCONFS],
    re_path(r"^_tk/admin/sign-in\Z", sign_in, name="tk-sign-in"),
    *admin_urlpatterns,
    *page_urlpatterns,
]
