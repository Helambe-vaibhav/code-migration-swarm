# Legacy Inventory Models - Untyped Python 3.6 style

class Product:
    def __init__(self, sku, name, quantity=0, unit_price=0.0, reorder_level=5):
        self.sku = sku
        self.name = name
        self.quantity = int(quantity)
        self.unit_price = float(unit_price)
        self.reorder_level = int(reorder_level)

    def needs_reorder(self):
        return self.quantity <= self.reorder_level

    def total_value(self):
        return round(self.quantity * self.unit_price, 2)

    def to_dict(self):
        return {
            "sku": self.sku,
            "name": self.name,
            "quantity": self.quantity,
            "unit_price": self.unit_price,
            "reorder_level": self.reorder_level,
        }


class StockMovement:
    def __init__(self, movement_id, sku, delta, reason="ADJUSTMENT"):
        self.movement_id = movement_id
        self.sku = sku
        self.delta = int(delta)
        self.reason = reason

    def to_dict(self):
        return {
            "movement_id": self.movement_id,
            "sku": self.sku,
            "delta": self.delta,
            "reason": self.reason,
        }

