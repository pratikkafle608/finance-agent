from django.urls import path

from . import views

app_name = "assistant"

urlpatterns = [
    path("model/", views.model_health, name="model-health"),
    path("chat/", views.chat, name="chat"),
]
