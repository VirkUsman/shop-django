import pytest
from django.contrib.auth import get_user_model

from catalog.models import Category, Product


@pytest.fixture
def category(db):
    return Category.objects.create(name="Mugs", slug="mugs")


@pytest.fixture
def make_product(category):
    counter = {"n": 0}

    def make(stock=10, price_cents=1500, **kwargs):
        counter["n"] += 1
        kwargs.setdefault("sku", f"SKU-{counter['n']:04d}")
        kwargs.setdefault("name", f"Product {counter['n']}")
        kwargs.setdefault("category", category)
        return Product.objects.create(stock=stock, price_cents=price_cents, **kwargs)

    return make


@pytest.fixture
def make_user(db):
    User = get_user_model()
    counter = {"n": 0}

    def make(**kwargs):
        counter["n"] += 1
        return User.objects.create_user(
            username=kwargs.pop("username", f"user{counter['n']}"),
            password="pw-for-tests",
            email=f"user{counter['n']}@example.com",
            **kwargs,
        )

    return make
