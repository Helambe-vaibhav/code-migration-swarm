# Legacy Pricing Engine - Synchronous orchestration
import time
from schemas import Order, LineItem
import discounts


def calculate_shipping(discounted_subtotal):
    if discounted_subtotal <= 0:
        return 0.0
    if discounted_subtotal >= 100.0:
        return 0.0
    return 9.99


def calculate_order_total(order):
    time.sleep(0.01)
    if not order.items:
        return {
            "order_id": order.order_id,
            "gross_subtotal": 0.0,
            "discount": 0.0,
            "shipping": 0.0,
            "tax": 0.0,
            "total": 0.0,
        }

    gross = order.gross_subtotal()
    coupon_rate = discounts.get_coupon_rate(order.coupon_code)
    volume_rate = discounts.get_volume_discount_rate(order.total_units())
    combined_rate = min(coupon_rate + volume_rate, 0.30)

    discount_amount = round(gross * combined_rate, 2)
    discounted_subtotal = round(gross - discount_amount, 2)
    shipping = calculate_shipping(discounted_subtotal)
    tax_rate = discounts.get_tax_rate(order.region)
    tax_amount = round(discounted_subtotal * tax_rate, 2)
    total = round(discounted_subtotal + shipping + tax_amount, 2)

    return {
        "order_id": order.order_id,
        "gross_subtotal": gross,
        "discount": discount_amount,
        "shipping": shipping,
        "tax": tax_amount,
        "total": total,
    }

