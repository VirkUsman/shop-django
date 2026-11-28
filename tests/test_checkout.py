import pytest

from catalog.models import Product
from orders.models import Order
from orders.services import EmptyCart, InsufficientStock, checkout, set_cart_line


def test_checkout_takes_stock_and_clears_the_cart(make_user, make_product):
    user = make_user()
    mug, plate = make_product(stock=5, price_cents=1200), make_product(stock=3, price_cents=800)
    set_cart_line(user, mug, 2)
    set_cart_line(user, plate, 1)

    order = checkout(user)

    assert order.status == Order.PENDING
    assert order.total_cents == 2 * 1200 + 800
    assert order.items.count() == 2
    mug.refresh_from_db()
    plate.refresh_from_db()
    assert (mug.stock, plate.stock) == (3, 2)
    assert user.cart.items.count() == 0


def test_empty_cart_is_refused(make_user):
    with pytest.raises(EmptyCart):
        checkout(make_user())


def test_not_enough_stock_changes_nothing(make_user, make_product):
    user = make_user()
    ok, short = make_product(stock=5), make_product(stock=1)
    set_cart_line(user, ok, 2)
    set_cart_line(user, short, 2)

    with pytest.raises(InsufficientStock) as exc:
        checkout(user)

    assert exc.value.available == 1
    assert Product.objects.get(pk=ok.pk).stock == 5
    assert Order.objects.count() == 0
    assert user.cart.items.count() == 2


def test_price_is_frozen_on_the_order(make_user, make_product):
    user, product = make_user(), make_product(price_cents=1000)
    set_cart_line(user, product, 1)
    order = checkout(user)
    Product.objects.filter(pk=product.pk).update(price_cents=9999)
    assert order.items.get().unit_price_cents == 1000


def test_inactive_product_cannot_be_bought(make_user, make_product):
    user, product = make_user(), make_product(is_active=False)
    set_cart_line(user, product, 1)
    with pytest.raises(InsufficientStock):
        checkout(user)
