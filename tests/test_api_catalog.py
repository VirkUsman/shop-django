import pytest
from rest_framework.test import APIClient

from catalog.models import Category


@pytest.fixture
def client():
    return APIClient()


def test_the_catalogue_is_public_but_writes_need_a_login(client, make_product):
    make_product()
    assert client.get("/api/products/").status_code == 200
    assert client.post("/api/products/", {}).status_code == 401


def test_shopper_reads_and_cannot_write(client, make_user, make_product, category):
    make_product(sku="A-1")
    client.force_authenticate(make_user())
    assert client.get("/api/products/").json()["count"] == 1
    r = client.post("/api/products/", {"sku": "X", "name": "x", "category": category.slug, "price_cents": 100, "stock": 1})
    assert r.status_code == 403


def test_staff_can_create(client, make_user, category):
    client.force_authenticate(make_user(is_staff=True))
    r = client.post("/api/products/", {"sku": "NEW-1", "name": "New", "category": category.slug, "price_cents": 250, "stock": 4})
    assert r.status_code == 201, r.content


def test_hidden_products_are_invisible_to_shoppers_only(client, make_user, make_product):
    make_product(sku="SHOWN")
    make_product(sku="HIDDEN", is_active=False)
    client.force_authenticate(make_user())
    assert [p["sku"] for p in client.get("/api/products/").json()["results"]] == ["SHOWN"]
    client.force_authenticate(make_user(is_staff=True))
    assert client.get("/api/products/").json()["count"] == 2


def test_filters(client, make_user, make_product):
    other = Category.objects.create(name="Plates", slug="plates")
    make_product(sku="M1", price_cents=500)
    make_product(sku="M2", price_cents=2500, stock=0)
    make_product(sku="P1", price_cents=900, category=other)
    client.force_authenticate(make_user())

    def skus(qs):
        return sorted(p["sku"] for p in client.get(f"/api/products/?{qs}").json()["results"])

    assert skus("category=plates") == ["P1"]
    assert skus("min_price=600") == ["M2", "P1"]
    assert skus("max_price=900") == ["M1", "P1"]
    assert skus("in_stock=true") == ["M1", "P1"]
    assert skus("in_stock=false") == ["M2"]
    assert skus("search=M2") == ["M2"]


def test_pagination_and_ordering(client, make_user, make_product):
    for i in range(25):
        make_product(sku=f"S{i:02d}", price_cents=100 + i)
    client.force_authenticate(make_user())
    page1 = client.get("/api/products/?ordering=-price_cents").json()
    assert page1["count"] == 25 and len(page1["results"]) == 20
    assert page1["results"][0]["price_cents"] == 124
    page2 = client.get(page1["next"]).json()
    assert len(page2["results"]) == 5
    seen = {p["sku"] for p in page1["results"]} | {p["sku"] for p in page2["results"]}
    assert len(seen) == 25


def test_product_list_query_count_does_not_grow(client, make_user, make_product, django_assert_max_num_queries):
    for i in range(15):
        make_product()
    client.force_authenticate(make_user())
    with django_assert_max_num_queries(4):
        client.get("/api/products/")
