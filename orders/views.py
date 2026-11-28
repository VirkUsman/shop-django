from django.db.models import Prefetch
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.response import Response

from .models import Cart, Order, OrderItem
from .serializers import (
    CartLineInput,
    CartSerializer,
    OrderSerializer,
)
from .services import (
    CheckoutError,
    InsufficientStock,
    OrderNotPayable,
    checkout,
    pay_order,
    release_order,
    set_cart_line,
)


@api_view(["GET", "PUT"])
def cart_view(request):
    if request.method == "PUT":
        line = CartLineInput(data=request.data)
        line.is_valid(raise_exception=True)
        set_cart_line(request.user, line.validated_data["product"], line.validated_data["quantity"])
    cart, _ = Cart.objects.get_or_create(user=request.user)
    return Response(CartSerializer(cart).data)


@api_view(["POST"])
def checkout_view(request):
    try:
        order = checkout(request.user)
    except InsufficientStock as exc:
        return Response(
            {"detail": str(exc), "sku": exc.sku, "available": exc.available},
            status=status.HTTP_409_CONFLICT,
        )
    except CheckoutError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)


class OrderViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = OrderSerializer
    filterset_fields = ["status"]
    ordering_fields = ["created_at", "total_cents"]

    def get_queryset(self):
        qs = Order.objects.prefetch_related(
            Prefetch("items", queryset=OrderItem.objects.select_related("product"))
        )
        if not self.request.user.is_staff:
            qs = qs.filter(user=self.request.user)
        return qs

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        order = self.get_object()
        try:
            order = pay_order(order.pk, user=None if request.user.is_staff else request.user)
        except OrderNotPayable as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(OrderSerializer(self.get_queryset().get(pk=order.pk)).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        order = self.get_object()
        if not release_order(order.pk, Order.CANCELLED):
            return Response(
                {"detail": f"order is {order.status}"}, status=status.HTTP_409_CONFLICT
            )
        return Response(OrderSerializer(self.get_queryset().get(pk=order.pk)).data)
