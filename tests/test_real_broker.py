"""A real Celery worker, a real Redis broker, a real MySQL database."""
from datetime import timedelta

import pytest
from celery.contrib.testing.worker import start_worker
from django.core import mail
from django.utils import timezone

from orders.models import Order
from orders.services import checkout, pay_order, set_cart_line
from orders.tasks import expire_reservations, send_order_confirmation
from shop.celery import app

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def worker(settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    app.control.purge()
    with start_worker(
        app, perform_ping_check=False, pool="solo", loglevel="WARNING", shutdown_timeout=20
    ):
        yield
    app.control.purge()


def test_paying_an_order_emails_the_customer_through_redis(
    worker, make_user, make_product
):
    user = make_user()
    set_cart_line(user, make_product(stock=2), 1)
    order = checkout(user)
    pay_order(order.pk)

    # Wait on the row, not on a sleep: the task stamps it in its own transaction.
    deadline = timezone.now() + timedelta(seconds=20)
    while timezone.now() < deadline:
        if Order.objects.get(pk=order.pk).confirmation_sent_at:
            break
    assert Order.objects.get(pk=order.pk).confirmation_sent_at is not None
    assert [m.to for m in mail.outbox] == [[user.email]]


def test_the_same_message_queued_five_times_sends_one_email(
    worker, make_user, make_product
):
    user = make_user()
    set_cart_line(user, make_product(stock=2), 1)
    order = checkout(user)
    Order.objects.filter(pk=order.pk).update(status=Order.CONFIRMED)

    results = [send_order_confirmation.delay(order.pk) for _ in range(5)]
    outcomes = sorted(r.get(timeout=20) for r in results)

    assert outcomes == ["already-sent"] * 4 + ["sent"]
    assert len(mail.outbox) == 1


def test_reaper_runs_on_the_worker(worker, make_user, make_product):
    user = make_user()
    product = make_product(stock=2)
    set_cart_line(user, product, 2)
    order = checkout(user)
    Order.objects.filter(pk=order.pk).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    assert expire_reservations.delay().get(timeout=20) == 1
    product.refresh_from_db()
    assert product.stock == 2
