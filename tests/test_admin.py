import pytest
from django.urls import reverse

from catalog.models import Product
from orders.models import Order
from orders.services import checkout, pay_order, set_cart_line


@pytest.fixture
def admin_client(client, make_user):
    client.force_login(make_user(is_staff=True, is_superuser=True))
    return client


def post_action(client, url_name, action, ids):
    return client.post(
        reverse(url_name),
        {"action": action, "_selected_action": ids},
        follow=True,
    )


def test_every_changelist_renders(admin_client, make_product, make_user):
    make_product()
    for name in ["catalog_product", "catalog_category", "orders_order", "orders_cart"]:
        assert admin_client.get(reverse(f"admin:{name}_changelist")).status_code == 200


@pytest.mark.parametrize(
    "level,expected",
    [("out", {"EMPTY"}), ("low", {"LOW"}), ("ok", {"FULL"}), ("", {"EMPTY", "LOW", "FULL"})],
)
def test_stock_level_filter(admin_client, make_product, level, expected):
    make_product(sku="EMPTY", stock=0)
    make_product(sku="LOW", stock=3)
    make_product(sku="FULL", stock=40)
    r = admin_client.get(reverse("admin:catalog_product_changelist"), {"level": level})
    shown = {p.sku for p in r.context["cl"].result_list}
    assert shown == expected


def test_restock_action_adds_ten(admin_client, make_product):
    p = make_product(stock=2)
    post_action(admin_client, "admin:catalog_product_changelist", "restock_ten", [p.pk])
    assert Product.objects.get(pk=p.pk).stock == 12


def test_hide_and_show_actions(admin_client, make_product):
    p = make_product()
    post_action(admin_client, "admin:catalog_product_changelist", "deactivate", [p.pk])
    assert Product.objects.get(pk=p.pk).is_active is False
    post_action(admin_client, "admin:catalog_product_changelist", "activate", [p.pk])
    assert Product.objects.get(pk=p.pk).is_active is True


def test_cancel_action_releases_stock_and_skips_confirmed_orders(
    admin_client, make_user, make_product, monkeypatch
):
    monkeypatch.setattr("orders.tasks.send_order_confirmation.delay", lambda pk: None)
    p = make_product(stock=6)
    a, b = make_user(), make_user()
    set_cart_line(a, p, 2)
    pending = checkout(a)
    set_cart_line(b, p, 1)
    confirmed = checkout(b)
    pay_order(confirmed.pk)

    post_action(
        admin_client, "admin:orders_order_changelist", "cancel_and_release",
        [pending.pk, confirmed.pk],
    )

    assert Order.objects.get(pk=pending.pk).status == Order.CANCELLED
    assert Order.objects.get(pk=confirmed.pk).status == Order.CONFIRMED
    assert Product.objects.get(pk=p.pk).stock == 5


def test_order_status_filter_and_detail_page(admin_client, make_user, make_product):
    p = make_product(stock=3)
    user = make_user()
    set_cart_line(user, p, 1)
    order = checkout(user)
    r = admin_client.get(reverse("admin:orders_order_changelist"), {"status": "pending"})
    assert [o.pk for o in r.context["cl"].result_list] == [order.pk]
    r = admin_client.get(reverse("admin:orders_order_change", args=[order.pk]))
    assert r.status_code == 200


def test_resend_action_queues_only_confirmed_orders(
    admin_client, make_user, make_product, monkeypatch
):
    queued = []
    monkeypatch.setattr("orders.tasks.send_order_confirmation.delay", lambda pk: queued.append(pk))
    monkeypatch.setattr("orders.admin.send_order_confirmation.delay", lambda pk: queued.append(pk))
    p = make_product(stock=3)
    user = make_user()
    set_cart_line(user, p, 1)
    order = checkout(user)
    post_action(admin_client, "admin:orders_order_changelist", "resend_confirmation", [order.pk])
    assert queued == []
    pay_order(order.pk)
    queued.clear()
    post_action(admin_client, "admin:orders_order_changelist", "resend_confirmation", [order.pk])
    assert queued == [order.pk]
