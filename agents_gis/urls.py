from django.urls import path
from .views import (
    GisConnectionTestAPIView,
    GisLayerFeaturesAPIView,
    GisLayerListAPIView,
    GisLayerTileAPIView,
    GisMvtBridgeAPIView,
)

urlpatterns = [
    path("gis/connections/test/", GisConnectionTestAPIView.as_view(), name="gis-connection-test"),
    path("gis/layers/", GisLayerListAPIView.as_view(), name="gis-layers-list"),
    path("gis/features/", GisLayerFeaturesAPIView.as_view(), name="gis-layer-features"),
    path("gis/mvt/bridge/", GisMvtBridgeAPIView.as_view(), name="gis-mvt-bridge"),
    path(
        "gis/tiles/<int:agent_id>/<str:layer>/<int:z>/<int:x>/<int:y>.mvt",
        GisLayerTileAPIView.as_view(),
        name="gis-layer-tile",
    ),
]
