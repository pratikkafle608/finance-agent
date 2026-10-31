from celery import shared_task
from celery.signals import worker_ready

from .ollama import warm_up


@shared_task
def warm_model() -> bool:
    return warm_up()


@worker_ready.connect
def warm_model_on_start(**kwargs):
    warm_model.delay()
