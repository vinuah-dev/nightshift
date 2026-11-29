"""Order pricing: coupons and tax."""
from . import flags

COUPONS = {"WELCOME10": 0.10, "DIWALI20": 0.20, "FREESHIP": 0.05}

GST_RATE = 0.18

# Tax engine v2: per-region rates (behind the `new_tax_engine` flag).
REGION_RATES = {
    "MH": 0.18, "KA": 0.18, "DL": 0.18, "TN": 0.18,
    "GJ": 0.18, "WB": 0.18, "UP": 0.18, "RJ": 0.18,
}


def tax_v2(amount, region):
    return round(amount * REGION_RATES[region], 2)


def price_order(lines, coupon, region, customer_email):
    """lines: list of (price, qty). Returns subtotal, discount, tax, total."""
    subtotal = round(sum(p * q for p, q in lines), 2)
    discount = 0.0
    if coupon:
        code = coupon.strip().upper()
        discount = round(subtotal * COUPONS.get(code, 0.0), 2)
    taxable = subtotal - discount
    if flags.enabled("new_tax_engine", customer_email):
        tax = tax_v2(taxable, region)
    else:
        tax = round(taxable * GST_RATE, 2)
    return subtotal, discount, tax, round(taxable + tax, 2)
