from django.urls import path

from .views import LLMModelsAPIView, LLMSettingsAPIView, LLMTestAPIView

urlpatterns = [
    path("llm/settings/", LLMSettingsAPIView.as_view(), name="llm-settings"),
    path("llm/models/", LLMModelsAPIView.as_view(), name="llm-models"),
    path("llm/test/", LLMTestAPIView.as_view(), name="llm-test"),
]
