from datetime import timedelta

import pytest
from django.utils import timezone

from catalog.models import Product
from orders.models import Order
from orders.services import (
    CheckoutError,
    checkout,
    expire_due_orders,
    pay_order,
    set_cart_line,
)

from .test_concurrency import run_parallel

pytestmark = pytest.mark.django_db(transaction=True)


def test_double_click_on_checkout_makes_one_order(make_user, make_product):
    product = make_product(stock=10)
    user = make_user()
    set_cart_line(user, product, 2)

    results = run_parallel([lambda: checkout(user) for _ in range(6)])

    assert sum(isinstance(r, Order) for r in results) == 1
    assert Order.objects.filter(user=user).count() == 1
    assert Product.objects.get(pk=product.pk).stock == 8


def test_payment_and_reaper_racing_leave_one_consistent_outcome(make_user, make_product):
    product = make_product(stock=10)
    orders = []
    for _ in range(10):
        user = make_user()
        set_cart_line(user, product, 1)
        orders.append(checkout(user))
    assert Product.objects.get(pk=product.pk).stock == 0

    # Half the holds have run out by the time the payments and the reaper start.
    for order in orders[1::2]:
        Order.objects.filter(pk=order.pk).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
    jobs = [lambda o=o: pay_order(o.pk) for o in orders] + [expire_due_orders]
    results = run_parallel(jobs)

    unexpected = [
        r for r in results if isinstance(r, Exception) and not isinstance(r, CheckoutError)
    ]
    assert unexpected == []
    confirmed = Order.objects.filter(status=Order.CONFIRMED).count()
    expired = Order.objects.filter(status=Order.EXPIRED).count()
    assert confirmed + expired == 10
    # Every expired order returned its one unit, no confirmed order did.
    assert Product.objects.get(pk=product.pk).stock == expired
