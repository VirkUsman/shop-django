import pytest
from rest_framework.test import APIClient

from catalog.models import Product
from orders.models import Order


@pytest.fixture
def api():
    return APIClient()


def login(api, user):
    api.force_authenticate(user)
    return api


def test_cart_put_adds_changes_and_removes(api, make_user, make_product):
    p = make_product(stock=9)
    login(api, make_user())
    r = api.put("/api/cart/", {"product": p.pk, "quantity": 3}, format="json")
    assert [(i["sku"], i["quantity"]) for i in r.json()["items"]] == [(p.sku, 3)]
    r = api.put("/api/cart/", {"product": p.pk, "quantity": 1}, format="json")
    assert r.json()["items"][0]["quantity"] == 1
    r = api.put("/api/cart/", {"product": p.pk, "quantity": 0}, format="json")
    assert r.json()["items"] == []


def test_cart_rejects_hidden_products_and_silly_quantities(api, make_user, make_product):
    hidden = make_product(is_active=False)
    login(api, make_user())
    assert api.put("/api/cart/", {"product": hidden.pk, "quantity": 1}, format="json").status_code == 400
    ok = make_product()
    assert api.put("/api/cart/", {"product": ok.pk, "quantity": -2}, format="json").status_code == 400
    assert api.put("/api/cart/", {"product": ok.pk, "quantity": 500}, format="json").status_code == 400


def test_checkout_then_pay(api, make_user, make_product):
    p = make_product(stock=5, price_cents=700)
    user = make_user()
    login(api, user)
    api.put("/api/cart/", {"product": p.pk, "quantity": 2}, format="json")

    r = api.post("/api/checkout/")
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "pending" and body["total_cents"] == 1400
    assert Product.objects.get(pk=p.pk).stock == 3

    r = api.post(f"/api/orders/{body['id']}/pay/")
    assert r.status_code == 200 and r.json()["status"] == "confirmed"


def test_checkout_without_enough_stock_is_a_409_with_the_numbers(api, make_user, make_product):
    p = make_product(stock=1)
    login(api, make_user())
    api.put("/api/cart/", {"product": p.pk, "quantity": 3}, format="json")
    r = api.post("/api/checkout/")
    assert r.status_code == 409
    assert (r.json()["sku"], r.json()["available"]) == (p.sku, 1)


def test_empty_checkout_is_a_400(api, make_user):
    login(api, make_user())
    assert api.post("/api/checkout/").status_code == 400


def test_cancel_returns_stock_and_a_second_cancel_is_refused(api, make_user, make_product):
    p = make_product(stock=5)
    login(api, make_user())
    api.put("/api/cart/", {"product": p.pk, "quantity": 2}, format="json")
    oid = api.post("/api/checkout/").json()["id"]
    assert api.post(f"/api/orders/{oid}/cancel/").status_code == 200
    assert Product.objects.get(pk=p.pk).stock == 5
    assert api.post(f"/api/orders/{oid}/cancel/").status_code == 409


def test_users_cannot_see_or_touch_each_others_orders(api, make_user, make_product):
    p = make_product(stock=5)
    mine, theirs = make_user(), make_user()
    login(api, theirs)
    api.put("/api/cart/", {"product": p.pk, "quantity": 1}, format="json")
    oid = api.post("/api/checkout/").json()["id"]

    login(api, mine)
    assert api.get("/api/orders/").json()["count"] == 0
    assert api.get(f"/api/orders/{oid}/").status_code == 404
    assert api.post(f"/api/orders/{oid}/pay/").status_code == 404
    assert api.post(f"/api/orders/{oid}/cancel/").status_code == 404
    assert Order.objects.get(pk=oid).status == Order.PENDING


def test_staff_sees_all_orders_and_can_filter_by_status(api, make_user, make_product):
    p = make_product(stock=5)
    shopper = make_user()
    login(api, shopper)
    api.put("/api/cart/", {"product": p.pk, "quantity": 1}, format="json")
    api.post("/api/checkout/")

    login(api, make_user(is_staff=True))
    assert api.get("/api/orders/?status=pending").json()["count"] == 1
    assert api.get("/api/orders/?status=confirmed").json()["count"] == 0


def test_order_list_query_count_is_flat(api, make_user, make_product, django_assert_max_num_queries):
    user = make_user()
    login(api, user)
    for _ in range(6):
        p = make_product(stock=5)
        api.put("/api/cart/", {"product": p.pk, "quantity": 1}, format="json")
        api.post("/api/checkout/")
    with django_assert_max_num_queries(5):
        assert api.get("/api/orders/").json()["count"] == 6


def test_token_login_works(make_user, db):
    user = make_user(username="ana")
    r = APIClient().post("/api/token/", {"username": "ana", "password": "pw-for-tests"})
    assert r.status_code == 200 and "token" in r.json()
