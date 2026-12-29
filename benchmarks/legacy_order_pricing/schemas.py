# Legacy Order Schemas - Untyped Python 3.6 style

class LineItem:
    def __init__(self, item_id, unit_price, quantity):
        self.item_id = item_id
        self.unit_price = float(unit_price)
        self.quantity = int(quantity)

    def subtotal(self):
        return round(self.unit_price * self.quantity, 2)

    def to_dict(self):
        return {
            "item_id": self.item_id,
            "unit_price": self.unit_price,
            "quantity": self.quantity,
            "subtotal": self.subtotal(),
        }


class Order:
    def __init__(self, order_id, items, coupon_code=None, region="US"):
        self.order_id = order_id
        self.items = items
        self.coupon_code = coupon_code
        self.region = region

    def gross_subtotal(self):
        return round(sum(item.subtotal() for item in self.items), 2)

    def total_units(self):
        return sum(item.quantity for item in self.items)

