import pytest
from django.db import DataError, IntegrityError, transaction

from catalog.models import Product


def test_sku_is_unique(make_product):
    make_product(sku="DUP-1")
    with pytest.raises(IntegrityError), transaction.atomic():
        make_product(sku="DUP-1")


def test_zero_price_is_refused_by_the_database(make_product):
    with pytest.raises(IntegrityError), transaction.atomic():
        make_product(price_cents=0)


def test_negative_stock_cannot_be_stored(make_product):
    p = make_product(stock=1)
    # MySQL stores the column as UNSIGNED, so it refuses with a range error.
    with pytest.raises(DataError), transaction.atomic():
        Product.objects.filter(pk=p.pk).update(stock=-1)
