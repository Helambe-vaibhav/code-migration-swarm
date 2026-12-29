# Legacy Repository - In-memory store with blocking sleep and bare excepts
import time
from models import Product

_PRODUCTS = {}


def reset_store():
    _PRODUCTS.clear()


def save_product(product):
    time.sleep(0.01)
    _PRODUCTS[product.sku] = product
    return product


def get_product(sku):
    time.sleep(0.01)
    try:
        return _PRODUCTS[sku]
    except:
        return None


def list_products():
    return list(_PRODUCTS.values())

