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
            for p in Product.objects.select_for_update()
            .filter(pk__in=[line.product_id for line in lines], is_active=True)
            .order_by("pk")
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


class OrderNotPayable(CheckoutError):
    pass


def pay_order(order_id, user=None):
    """Confirm a pending order. Refuses once the hold has run out."""
    from .tasks import send_order_confirmation

    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        if user is not None and order.user_id != user.pk:
            raise Order.DoesNotExist
        if order.status != Order.PENDING:
            raise OrderNotPayable(f"order is {order.status}")
        if order.expires_at <= timezone.now():
            raise OrderNotPayable("the hold has run out")
        order.status = Order.CONFIRMED
        order.confirmed_at = timezone.now()
        order.save(update_fields=["status", "confirmed_at"])

        def queue_confirmation():
            send_order_confirmation.delay(order.pk)

        # robust=True: a broker outage here is logged, not raised. The order is
        # already confirmed and committed, and the reconcile task re-queues it.
        transaction.on_commit(queue_confirmation, robust=True)
    return order


def release_order(order_id, new_status):
    """Give a pending order's stock back. Safe to call twice: the second call
    finds the order no longer pending and does nothing."""
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        if order.status != Order.PENDING:
            return False
        items = list(order.items.all())
        # Lock in id order, the same order checkout reads them in, so two
        # releases that share products cannot wait on each other.
        locked = {
            p.pk: p
            for p in Product.objects.select_for_update()
            .filter(pk__in=[i.product_id for i in items])
            .order_by("pk")
        }
        for item in items:
            product = locked[item.product_id]
            product.stock += item.quantity
            product.save(update_fields=["stock"])
        order.status = new_status
        order.save(update_fields=["status"])
        return True


def expire_due_orders(limit=500):
    now = timezone.now()
    ids = list(
        Order.objects.filter(status=Order.PENDING, expires_at__lte=now)
        .order_by("expires_at")
        .values_list("pk", flat=True)[:limit]
    )
    return sum(release_order(pk, Order.EXPIRED) for pk in ids)


def orders_missing_confirmation(older_than=timedelta(minutes=5)):
    cutoff = timezone.now() - older_than
    return list(
        Order.objects.filter(
            status=Order.CONFIRMED,
            confirmation_sent_at__isnull=True,
            confirmed_at__lte=cutoff,
        ).values_list("pk", flat=True)[:500]
    )
