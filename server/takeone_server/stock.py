"""`/_tk/stock/<id>?w=<width>&fmt=<webp|jpeg>`: the stock photos that the website's pages show,
which came along as files. A size is made when it is first asked for and kept."""

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.http import HttpResponse
from django.urls import re_path
from takeone_core.media import serve
from takeone_core.media.renditions import render
from takeone_core.themes.content import STOCK_ID

FOLDER = "stock"


def original(photo_id: str) -> str:
    return f"{FOLDER}/{photo_id}/original"


def photo(request, photo_id: str) -> HttpResponse:
    width, fmt = serve.asked(request)
    name = f"{FOLDER}/{photo_id}/{width}.{fmt}"
    try:
        if default_storage.exists(name):
            with default_storage.open(name) as file:
                data = file.read()
        else:
            with default_storage.open(original(photo_id)) as file:
                data = render(file.read(), serve.spec_of(width, fmt))[0]
            default_storage.save(name, ContentFile(data))
    except FileNotFoundError:
        return serve.not_found()
    response = HttpResponse(data, content_type=serve.FORMATS[fmt])
    response["Cache-Control"] = serve.CACHE_CONTROL
    response["X-Content-Type-Options"] = "nosniff"
    return response


urlpatterns = [re_path(rf"^_tk/stock/(?P<photo_id>{STOCK_ID})\Z", photo, name="tk-stock")]
