from celery import shared_task
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import Order


@shared_task(name="orders.expire_reservations")
def expire_reservations():
    from .services import expire_due_orders

    return expire_due_orders()


@shared_task(name="orders.requeue_confirmations")
def requeue_confirmations():
    """Safety net for a queue that was down at commit: anything confirmed and
    still unsent after five minutes is queued again. Safe because the
    confirmation task is idempotent."""
    from .services import orders_missing_confirmation

    ids = orders_missing_confirmation()
    for pk in ids:
        send_order_confirmation.delay(pk)
    return len(ids)


@shared_task(
    name="orders.send_order_confirmation",
    autoretry_for=(OSError,),
    retry_backoff=2,
    max_retries=5,
)
def send_order_confirmation(order_id):
    """Idempotent: the row lock and confirmation_sent_at make a second delivery
    of the same message a no-op, so at-least-once delivery sends one email."""
    with transaction.atomic():
        order = (
            Order.objects.select_for_update()
            .select_related("user")
            .prefetch_related("items__product")
            .filter(pk=order_id)
            .first()
        )
        if order is None or order.status != Order.CONFIRMED:
            return "skipped"
        if order.confirmation_sent_at is not None:
            return "already-sent"
        lines = "\n".join(
            f"{i.quantity} x {i.product.name}" for i in order.items.all()
        )
        send_mail(
            subject=f"Order {order.pk} confirmed",
            message=f"Thanks. Your order:\n{lines}\nTotal: {order.total_cents / 100:.2f}",
            from_email=None,
            recipient_list=[order.user.email],
        )
        order.confirmation_sent_at = timezone.now()
        order.save(update_fields=["confirmation_sent_at"])
        return "sent"
