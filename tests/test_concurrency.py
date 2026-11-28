"""Parallel checkouts against real MySQL. Each thread has its own connection."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection

from catalog.models import Product
from orders.models import Order
from orders.services import InsufficientStock, checkout, set_cart_line

pytestmark = pytest.mark.django_db(transaction=True)


def run_parallel(jobs):
    """Run callables on separate threads, released together by a barrier."""
    barrier = threading.Barrier(len(jobs))

    def wrap(job):
        try:
            barrier.wait(timeout=10)
            return job()
        except Exception as exc:  # returned, so the test can count outcomes
            return exc
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return list(pool.map(wrap, jobs))


def test_last_five_units_go_to_exactly_five_buyers(make_user, make_product):
    product = make_product(stock=5)
    users = [make_user() for _ in range(16)]
    for user in users:
        set_cart_line(user, product, 1)

    results = run_parallel([lambda u=u: checkout(u) for u in users])

    won = [r for r in results if isinstance(r, Order)]
    lost = [r for r in results if isinstance(r, InsufficientStock)]
    other = [r for r in results if not isinstance(r, (Order, InsufficientStock))]
    assert other == []
    assert (len(won), len(lost)) == (5, 11)
    assert Product.objects.get(pk=product.pk).stock == 0
    assert sum(i.quantity for o in won for i in o.items.all()) == 5


def test_mixed_quantities_never_oversell(make_user, make_product):
    product = make_product(stock=10)
    users = [make_user() for _ in range(12)]
    for i, user in enumerate(users):
        set_cart_line(user, product, 1 + i % 3)

    results = run_parallel([lambda u=u: checkout(u) for u in users])

    sold = sum(i.quantity for r in results if isinstance(r, Order) for i in r.items.all())
    left = Product.objects.get(pk=product.pk).stock
    assert sold <= 10
    assert sold + left == 10
