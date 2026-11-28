from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from catalog.models import Product

from .models import Cart, CartItem, Order, OrderItem


class CheckoutError(Exception):
    pass


class EmptyCart(CheckoutError):
    pass


class InsufficientStock(CheckoutError):
    def __init__(self, sku, wanted, available):
        super().__init__(f"{sku}: wanted {wanted}, {available} left")
        self.sku = sku
        self.wanted = wanted
        self.available = available


def set_cart_line(user, product, quantity):
    cart, _ = Cart.objects.get_or_create(user=user)
    if quantity <= 0:
        CartItem.objects.filter(cart=cart, product=product).delete()
        return None
    item, _ = CartItem.objects.update_or_create(
        cart=cart, product=product, defaults={"quantity": quantity}
    )
    return item


def checkout(user):
    """Turn the user's cart into a pending order and take the stock off the shelf.

    The product rows are read with SELECT ... FOR UPDATE, so two checkouts for
    the last unit cannot both see it. Stock is not decremented by a blind
    UPDATE: the row is locked, checked, then written.
    """
    with transaction.atomic():
        cart = Cart.objects.select_for_update().filter(user=user).first()
        lines = list(cart.items.all()) if cart else []
        if not lines:
            raise EmptyCart("the cart is empty")

        products = {
            p.pk: p
            for p in Product.objects.select_for_update().filter(
                pk__in=[line.product_id for line in lines], is_active=True
            )
        }
        total = 0
        for line in lines:
            product = products.get(line.product_id)
            if product is None:
                raise InsufficientStock(f"product {line.product_id}", line.quantity, 0)
            if product.stock < line.quantity:
                raise InsufficientStock(product.sku, line.quantity, product.stock)
            total += product.price_cents * line.quantity

        order = Order.objects.create(
            user=user,
            total_cents=total,
            expires_at=timezone.now() + timedelta(minutes=settings.RESERVATION_MINUTES),
        )
        for line in lines:
            product = products[line.product_id]
            product.stock -= line.quantity
            product.save(update_fields=["stock"])
            OrderItem.objects.create(
                order=order,
                product=product,
                quantity=line.quantity,
                unit_price_cents=product.price_cents,
            )
        cart.items.all().delete()
        return order
