"""A bill discount comes off the value before GST: the customer pays the same, the tax is
on what they really paid, and nothing takes the discount off a second time."""

import uuid

from app.models.sale import Sale
from app.services import eway
from tests.test_sale_payments_returns import D, make_item, make_sale


def _sums(sale):
    lines = sale["items"]
    tax = sum(
        D(x["cgst_amount"]) + D(x["sgst_amount"]) + D(x["igst_amount"]) for x in lines
    )
    return sum(D(x["total_price"]) for x in lines), tax


def test_gst_is_on_the_discounted_amount_and_the_bill_adds_up(auth_client, db):
    # 1000 + 18% = 1180; 118 off leaves 1062 = 900 + 162 GST
    sale = make_sale(
        auth_client, [(make_item(auth_client, 1000, gst=18), 1)], discount=118
    )
    assert D(sale["total_amount"]) == D(1062)
    assert D(sale["sub_total"]) == D(1000)
    assert D(sale["discount"]) == D(100)  # before GST
    assert D(sale["tax_total"]) == D(162)
    line = sale["items"][0]
    assert D(line["discount"]) == D(100)
    assert D(line["cgst_amount"]) == D(line["sgst_amount"]) == D(81)
    assert _sums(sale) == (D(1062), D(162))

    row = db.get(Sale, uuid.UUID(sale["id"]))
    assert eway.summary(db, row)["taxable"] == D(900)

    pdf = auth_client.get(f"/invoices/{sale['invoice_number']}/pdf")
    assert pdf.status_code == 200, pdf.text


def test_odd_paise_still_add_up_over_mixed_rates(auth_client):
    a = make_item(auth_client, "333.33", gst=18)
    b = make_item(auth_client, "99.99", gst=5)
    c = make_item(auth_client, "10.01", gst=0)
    sale = make_sale(auth_client, [(a, 1), (b, 3), (c, 1)], discount=100)
    total, tax = _sums(sale)
    assert total == D(sale["total_amount"])
    assert tax == D(sale["tax_total"])
    assert D(sale["sub_total"]) - D(sale["discount"]) + tax == total


def test_a_return_refunds_what_was_paid_not_less(auth_client):
    sale = make_sale(
        auth_client, [(make_item(auth_client, 1000, gst=18), 2)], discount=236
    )
    r = auth_client.post(
        f"/sales/{sale['id']}/returns",
        json={
            "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}],
            "reason": "scratched",
            "refund_method": "cash",
        },
    )
    assert r.status_code in (200, 201), r.text
    back = r.json()
    assert D(back["refund_amount"]) == D(1062)  # half of 2124
    assert D(back["items"][0]["cgst_amount"]) == D(81)
    assert D(back["items"][0]["taxable_value"]) == D(900)


def test_a_bill_without_a_discount_is_unchanged(auth_client):
    sale = make_sale(auth_client, [(make_item(auth_client, 1000, gst=18), 1)])
    assert D(sale["total_amount"]) == D(1180) and D(sale["tax_total"]) == D(180)
    assert sale["items"][0]["discount"] is None
