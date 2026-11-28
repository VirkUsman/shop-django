from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone

from orders.models import Order
from orders.services import checkout, pay_order, set_cart_line
from orders.tasks import expire_reservations, send_order_confirmation

from .test_concurrency import run_parallel

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def locmem_mail(settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"


def paid_order(make_user, make_product):
    user = make_user()
    set_cart_line(user, make_product(stock=3), 2)
    order = checkout(user)
    Order.objects.filter(pk=order.pk).update(
        status=Order.CONFIRMED, confirmed_at=timezone.now()
    )
    return order


def test_confirmation_sends_once_and_stamps_the_order(make_user, make_product):
    order = paid_order(make_user, make_product)
    assert send_order_confirmation(order.pk) == "sent"
    assert len(mail.outbox) == 1
    assert mail.outbox[0].subject == f"Order {order.pk} confirmed"
    assert Order.objects.get(pk=order.pk).confirmation_sent_at is not None


def test_second_delivery_of_the_same_message_sends_nothing(make_user, make_product):
    order = paid_order(make_user, make_product)
    assert send_order_confirmation(order.pk) == "sent"
    assert send_order_confirmation(order.pk) == "already-sent"
    assert len(mail.outbox) == 1


def test_eight_workers_racing_on_one_order_send_one_email(make_user, make_product):
    order = paid_order(make_user, make_product)
    results = run_parallel([lambda: send_order_confirmation(order.pk)] * 8)
    assert sorted(results) == ["already-sent"] * 7 + ["sent"]
    assert len(mail.outbox) == 1


def test_unconfirmed_or_missing_order_is_skipped(make_user, make_product):
    user = make_user()
    set_cart_line(user, make_product(), 1)
    pending = checkout(user)
    assert send_order_confirmation(pending.pk) == "skipped"
    assert send_order_confirmation(999_999) == "skipped"
    assert mail.outbox == []


def test_a_failed_send_leaves_the_order_unstamped(make_user, make_product, monkeypatch):
    order = paid_order(make_user, make_product)

    def boom(*a, **k):
        raise OSError("smtp down")

    monkeypatch.setattr("orders.tasks.send_mail", boom)
    with pytest.raises(OSError):
        send_order_confirmation.run(order.pk)
    assert Order.objects.get(pk=order.pk).confirmation_sent_at is None

    monkeypatch.undo()
    assert send_order_confirmation(order.pk) == "sent"


def test_paying_queues_the_confirmation_after_commit(make_user, make_product, monkeypatch):
    sent = []
    monkeypatch.setattr(
        "orders.tasks.send_order_confirmation.delay", lambda pk: sent.append(pk)
    )
    user = make_user()
    set_cart_line(user, make_product(), 1)
    order = checkout(user)
    pay_order(order.pk)
    assert sent == [order.pk]


def test_reaper_task_reports_how_many_it_released(make_user, make_product):
    user = make_user()
    set_cart_line(user, make_product(), 1)
    order = checkout(user)
    Order.objects.filter(pk=order.pk).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    assert expire_reservations() == 1
    assert expire_reservations() == 0


def test_beat_schedule_names_a_registered_task():
    from django.conf import settings

    from shop.celery import app

    app.loader.import_default_modules()
    for entry in settings.CELERY_BEAT_SCHEDULE.values():
        assert entry["task"] in app.tasks


def test_a_down_broker_does_not_undo_a_payment(make_user, make_product, monkeypatch):
    def refuse(pk):
        raise ConnectionError("redis is down")

    monkeypatch.setattr("orders.tasks.send_order_confirmation.delay", refuse)
    user = make_user()
    set_cart_line(user, make_product(), 1)
    order = checkout(user)

    paid = pay_order(order.pk)

    assert paid.status == Order.CONFIRMED
    assert Order.objects.get(pk=order.pk).status == Order.CONFIRMED


def test_unsent_confirmations_are_requeued_after_five_minutes(make_user, make_product, monkeypatch):
    from orders.tasks import requeue_confirmations

    queued = []
    monkeypatch.setattr(
        "orders.tasks.send_order_confirmation.delay", lambda pk: queued.append(pk)
    )
    fresh, old = paid_order(make_user, make_product), paid_order(make_user, make_product)
    Order.objects.filter(pk=old.pk).update(confirmed_at=timezone.now() - timedelta(minutes=6))

    assert requeue_confirmations() == 1
    assert queued == [old.pk]
    assert fresh.pk not in queued
