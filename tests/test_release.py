import threading
from datetime import timedelta

import pytest
from django.db import connection
from django.utils import timezone

from catalog.models import Product
from orders.models import Order
from orders.services import (
    OrderNotPayable,
    checkout,
    expire_due_orders,
    pay_order,
    release_order,
    set_cart_line,
)

from .test_concurrency import run_parallel


def order_with(make_user, products_and_qty):
    user = make_user()
    for product, qty in products_and_qty:
        set_cart_line(user, product, qty)
    return checkout(user)


def age(order, minutes):
    Order.objects.filter(pk=order.pk).update(
        expires_at=timezone.now() - timedelta(minutes=minutes)
    )


def test_expired_order_gives_its_stock_back(make_user, make_product):
    p = make_product(stock=4)
    order = order_with(make_user, [(p, 3)])
    assert Product.objects.get(pk=p.pk).stock == 1
    age(order, 1)

    assert expire_due_orders() == 1

    assert Product.objects.get(pk=p.pk).stock == 4
    assert Order.objects.get(pk=order.pk).status == Order.EXPIRED


def test_an_order_still_inside_its_hold_is_left_alone(make_user, make_product):
    p = make_product(stock=4)
    order_with(make_user, [(p, 3)])
    assert expire_due_orders() == 0
    assert Product.objects.get(pk=p.pk).stock == 1


def test_releasing_twice_returns_stock_once(make_user, make_product):
    p = make_product(stock=4)
    order = order_with(make_user, [(p, 3)])
    assert release_order(order.pk, Order.CANCELLED) is True
    assert release_order(order.pk, Order.CANCELLED) is False
    assert Product.objects.get(pk=p.pk).stock == 4


def test_confirmed_order_is_never_released(make_user, make_product):
    p = make_product(stock=4)
    order = order_with(make_user, [(p, 3)])
    pay_order(order.pk)
    age(order, 5)
    assert expire_due_orders() == 0
    assert Product.objects.get(pk=p.pk).stock == 1


def test_late_payment_is_refused(make_user, make_product):
    p = make_product(stock=4)
    order = order_with(make_user, [(p, 1)])
    age(order, 1)
    with pytest.raises(OrderNotPayable):
        pay_order(order.pk)


@pytest.mark.django_db(transaction=True)
def test_reapers_on_opposite_line_orders_do_not_deadlock(make_user, make_product):
    a, b = make_product(stock=100), make_product(stock=100)
    orders = []
    for _ in range(12):
        orders.append(order_with(make_user, [(a, 1), (b, 1)]))
        orders.append(order_with(make_user, [(b, 1), (a, 1)]))
    for order in orders:
        age(order, 1)

    results = run_parallel([lambda o=o: release_order(o.pk, Order.EXPIRED) for o in orders])

    assert results == [True] * len(orders), results
    assert Product.objects.get(pk=a.pk).stock == 100
    assert Product.objects.get(pk=b.pk).stock == 100
