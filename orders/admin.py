from django.contrib import admin

from .models import Cart, CartItem, Order, OrderItem
from .services import release_order
from .tasks import send_order_confirmation


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    can_delete = False
    readonly_fields = ("product", "quantity", "unit_price_cents")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        "id", "user", "status", "total_cents", "created_at", "expires_at",
        "confirmation_sent_at",
    )
    list_filter = ("status", "created_at")
    list_select_related = ("user",)
    search_fields = ("user__username", "user__email")
    date_hierarchy = "created_at"
    readonly_fields = ("total_cents", "confirmed_at", "confirmation_sent_at")
    inlines = [OrderItemInline]
    actions = ["cancel_and_release", "resend_confirmation"]

    @admin.action(description="Cancel pending orders and release their stock")
    def cancel_and_release(self, request, queryset):
        done = sum(
            release_order(pk, Order.CANCELLED)
            for pk in queryset.filter(status=Order.PENDING).values_list("pk", flat=True)
        )
        self.message_user(request, f"{done} orders cancelled, stock released.")

    @admin.action(description="Queue the confirmation email again")
    def resend_confirmation(self, request, queryset):
        # Clearing the stamp is what lets the idempotent task send a second time.
        ids = list(queryset.filter(status=Order.CONFIRMED).values_list("pk", flat=True))
        Order.objects.filter(pk__in=ids).update(confirmation_sent_at=None)
        for pk in ids:
            send_order_confirmation.delay(pk)
        self.message_user(request, f"{len(ids)} confirmations queued.")


class CartItemInline(admin.TabularInline):
    model = CartItem
    extra = 0


@admin.register(Cart)
class CartAdmin(admin.ModelAdmin):
    list_display = ("user", "updated_at")
    inlines = [CartItemInline]
