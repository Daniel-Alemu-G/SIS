from django.urls import path, re_path

from app.geo import views
from app.geo.http import error


urlpatterns = [
    path("api/point/", views.point),
    path("api/search/", views.search),
    path("api/layers/", views.layers),
    path("api/crops/", views.crops),
    path("api/meta/", views.meta),
    path("api/health/", views.health),
    path("api/stats/woreda/", views.stats),
    re_path(r"^tiles/v(?P<version>[0-9]{1,4})/(?P<layer_id>[a-z][a-z0-9_]{0,59})/"
            r"(?P<z>[0-9]{1,2})/(?P<x>[0-9]{1,9})/(?P<y>[0-9]{1,9})\.png$", views.tile),
]


def handler404(request, exception):
    return error("not_found", "Endpoint not found.", 404)


def handler500(request):
    return error("internal_error", "The report could not be served.", 500)
