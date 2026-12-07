from django.urls import path

from .views import LLMEvalsAPIView, LLMModelsAPIView, LLMSettingsAPIView, LLMTestAPIView

urlpatterns = [
    path("llm/settings/", LLMSettingsAPIView.as_view(), name="llm-settings"),
    path("llm/models/", LLMModelsAPIView.as_view(), name="llm-models"),
    path("llm/test/", LLMTestAPIView.as_view(), name="llm-test"),
    path("llm/evals/", LLMEvalsAPIView.as_view(), name="llm-evals"),
]
