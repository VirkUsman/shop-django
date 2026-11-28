from django.contrib import admin

from .models import Category, Product


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}
    search_fields = ("name",)


class StockLevel(admin.SimpleListFilter):
    title = "stock level"
    parameter_name = "level"

    def lookups(self, request, model_admin):
        return [("out", "Out of stock"), ("low", "Under 10"), ("ok", "10 or more")]

    def queryset(self, request, queryset):
        value = self.value()
        if value == "out":
            return queryset.filter(stock=0)
        if value == "low":
            return queryset.filter(stock__gt=0, stock__lt=10)
        if value == "ok":
            return queryset.filter(stock__gte=10)
        return queryset


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("sku", "name", "category", "price_cents", "stock", "is_active")
    list_filter = ("category", "is_active", StockLevel)
    list_select_related = ("category",)
    search_fields = ("sku", "name")
    actions = ["deactivate", "activate", "restock_ten"]

    @admin.action(description="Hide selected products from the shop")
    def deactivate(self, request, queryset):
        n = queryset.update(is_active=False)
        self.message_user(request, f"{n} products hidden.")

    @admin.action(description="Show selected products in the shop")
    def activate(self, request, queryset):
        n = queryset.update(is_active=True)
        self.message_user(request, f"{n} products shown.")

    @admin.action(description="Add 10 units of stock")
    def restock_ten(self, request, queryset):
        # One UPDATE with F(), so two admins clicking at once both count.
        from django.db.models import F

        n = queryset.update(stock=F("stock") + 10)
        self.message_user(request, f"Added 10 units to {n} products.")
