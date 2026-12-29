# Legacy Discounts Module - Untyped with blocking lookup and bare except
import time

COUPONS = {
    "SAVE10": 0.10,
    "SAVE20": 0.20,
    "WELCOME5": 0.05,
}

TAX_RATES = {
    "US": 0.08,
    "EU": 0.20,
    "IN": 0.18,
}


def get_coupon_rate(coupon_code):
    time.sleep(0.01)
    if not coupon_code:
        return 0.0
    try:
        return COUPONS[coupon_code.upper()]
    except:
        return 0.0


def get_volume_discount_rate(total_units):
    if total_units >= 50:
        return 0.15
    if total_units >= 20:
        return 0.10
    if total_units >= 10:
        return 0.05
    return 0.0


def get_tax_rate(region):
    time.sleep(0.01)
    try:
        return TAX_RATES[region.upper()]
    except:
        return 0.0

