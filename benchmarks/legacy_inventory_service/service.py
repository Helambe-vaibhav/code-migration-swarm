# Legacy Inventory Service - Synchronous business logic
import time
from models import Product, StockMovement
import repository


def add_product(sku, name, quantity, unit_price, reorder_level=5):
    if not sku or not name:
        return {"success": False, "error": "Invalid SKU or name"}
    if quantity < 0 or unit_price < 0:
        return {"success": False, "error": "Negative values not allowed"}
    if repository.get_product(sku) is not None:
        return {"success": False, "error": "Product already exists"}

    product = Product(sku, name, quantity, unit_price, reorder_level)
    repository.save_product(product)
    return {"success": True, "product": product.to_dict()}


def reserve_stock(sku, qty):
    time.sleep(0.01)
    if qty <= 0:
        return {"success": False, "error": "Quantity must be positive"}

    product = repository.get_product(sku)
    if product is None:
        return {"success": False, "error": "Product not found"}
    if product.quantity < qty:
        return {"success": False, "error": "Insufficient stock"}

    product.quantity -= qty
    repository.save_product(product)
    movement = StockMovement("mov_%s_-%d" % (sku, qty), sku, -qty, reason="RESERVE")
    return {
        "success": True,
        "remaining": product.quantity,
        "needs_reorder": product.needs_reorder(),
        "movement": movement.to_dict(),
    }


def restock(sku, qty):
    if qty <= 0:
        return {"success": False, "error": "Quantity must be positive"}

    product = repository.get_product(sku)
    if product is None:
        return {"success": False, "error": "Product not found"}

    product.quantity += qty
    repository.save_product(product)
    movement = StockMovement("mov_%s_+%d" % (sku, qty), sku, qty, reason="RESTOCK")
    return {
        "success": True,
        "quantity": product.quantity,
        "needs_reorder": product.needs_reorder(),
        "movement": movement.to_dict(),
    }


def get_inventory_summary():
    products = repository.list_products()
    total_value = round(sum(p.total_value() for p in products), 2)
    low_stock = [p.sku for p in products if p.needs_reorder()]
    return {
        "total_skus": len(products),
        "total_value": total_value,
        "low_stock_skus": sorted(low_stock),
    }

