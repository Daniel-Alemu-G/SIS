from django.urls import path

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
]


def handler404(request, exception):
    return error("not_found", "Endpoint not found.", 404)


def handler500(request):
    return error("internal_error", "The report could not be served.", 500)
