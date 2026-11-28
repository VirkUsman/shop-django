from orders.models import Cart
from orders.services import set_cart_line


def test_setting_a_line_twice_keeps_one_row(make_user, make_product):
    user, product = make_user(), make_product()
    set_cart_line(user, product, 2)
    set_cart_line(user, product, 5)
    assert Cart.objects.get(user=user).items.get().quantity == 5


def test_quantity_zero_removes_the_line(make_user, make_product):
    user, product = make_user(), make_product()
    set_cart_line(user, product, 2)
    set_cart_line(user, product, 0)
    assert Cart.objects.get(user=user).items.count() == 0
