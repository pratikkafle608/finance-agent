from celery import shared_task
from celery.signals import worker_ready

from .ollama import warm_up


@shared_task
def warm_model() -> bool:
    return warm_up()


@shared_task
def prime_chat(user_id: int) -> bool:
    from django.contrib.auth import get_user_model

    from .prime import prime

    user = get_user_model().objects.filter(pk=user_id).first()
    return prime(user) if user else False


@worker_ready.connect
def warm_model_on_start(**kwargs):
    warm_model.delay()
