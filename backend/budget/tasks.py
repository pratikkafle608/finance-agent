from celery import shared_task

from .services.recurring import post_all_due


@shared_task
def post_recurring_transactions():
    """Posts recurring payments whose date has arrived."""
    return post_all_due()
