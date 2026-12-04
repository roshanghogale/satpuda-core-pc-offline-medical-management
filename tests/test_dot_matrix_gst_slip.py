"""The dot matrix GST slip (owner, 4 Dec 2026: "can we add this style").

A shop's slip with HSN, GST %, pack and maker on every medicine line, the patient beside
the invoice number and date, the doctor beside the drug licence, and under the table the
item count, taxable value and CGST / SGST beside Item Value and Net Amt R/O, then the
amount in words. Only the dot matrix slip; the normal printer keeps its own bill.
Made-up shop and patient.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import core.dot_matrix_print as dmp  # noqa: E402
from core import micropro_bill as mp  # noqa: E402
from core.bill_config import (  # noqa: E402
    AVAILABLE_TEMPLATES, DEFAULT_BILL_PRINT_SETTINGS, BillContext, BillItem,
)
from core.bill_gst import printed_bill_gst  # noqa: E402
from core.bill_output import _carry_forward_contexts  # noqa: E402

LINES = [
    ("PARACETAMOL 650 TAB", "10", "CIPLA LTD", "30049099", 5, "PCM24011", "2027-02-01", 6, 167.04),
    ("AMOXYCLAV 625 TAB", "10TAB", "ALKEM", "30042019", 12, "AMX2210", "2027-07-01", 6, 12.78),
    ("COUGH SYRUP 100ML", "100ML", "DEMO PHARMA", "30049011", 12, "CS7781A", "2028-09-01", 1, 47.60),
    ("VITAMIN C CHEWABLE TAB LONG NAME", "15", "SAMPLE LABS", "21069099", 18, "VC1", "2027-01-01", 2, 60.0),
]


def bill(n=3, gstin="27AAAAA0000A1Z5", disc=0.0, heading=""):
    items = [BillItem(name=a, unit=u, manufacturer=m, hsn=h, gst_percent=g, batch=b, expiry=e,
                      qty=q, amount=amt, rate=amt / q, mrp=amt / q)
             for a, u, m, h, g, b, e, q, amt in (LINES * 10)[:n]]
    sub = round(sum(i.amount for i in items), 2)
    gst = printed_bill_gst([(i.amount, i.gst_percent) for i in items], disc, gst_enabled=True)
    grand = round(sub - disc)
    ctx = BillContext(
        store_name="DEMO MEDICAL STORES", address="SHOP 4, STATION ROAD, SAMPLE NAGAR",
        phone="9000000000", gstin=gstin, dl_no="20-XX-DEMO-000001, 21-XX-DEMO-000002",
        bill_no="SCB693", bill_date="27/11/26", bill_date_landscape="27/11/2026",
        cust_name="TEST PATIENT", cust_phone="9000000001", cust_addr="SAMPLE GAON",
        doctor_name="DR DEMO", items=items, sub_total=sub, discount=disc, grand_total=grand,
        rounding=round(grand - (sub - disc), 2), amount_paid=grand, pay_mode="CASH",
        bill_heading=heading)
    ctx.taxable_amount, ctx.gst_amount = float(gst.taxable), float(gst.tax)
    ctx.cgst_amount, ctx.sgst_amount = float(gst.cgst), float(gst.sgst)
    return ctx


def slip(ctx, **over):
    s = dict(DEFAULT_BILL_PRINT_SETTINGS)
    s.update(paper_size="A6", template="dot_matrix_gst", dot_matrix_slip_height_cm=10.16)
    s.update(over)
    merged = dmp._settings_for_ctx(s, ctx)
    return dmp.printed_text(dmp.format_bill_text(ctx, merged)).splitlines(), dmp._dm(merged)


class TheTemplate(unittest.TestCase):

    def test_it_is_offered_and_is_a_wide_slip(self):
        self.assertIn("dot_matrix_gst", AVAILABLE_TEMPLATES)
        self.assertTrue(mp.is_gst_style({"template": "dot_matrix_gst"}))
        self.assertFalse(mp.is_a6_style({"template": "dot_matrix_gst"}))
        _lines, dm = slip(bill())
        self.assertEqual(dm.escp_cpi, 15)

    def test_the_header(self):
        text = "\n".join(slip(bill())[0])
        first = text.splitlines()[0]
        self.assertTrue(first.startswith("DEMO MEDICAL STORES") and first.endswith("9000000000"))
        self.assertIn("GSTIN NO.: 27AAAAA0000A1Z5", text)
        self.assertIn("State MAHARASHTRA (27)", text)
        self.assertIn("TAX INVOICE", text)
        self.assertIn("Cash", text)
        self.assertIn("Pt. Name  : TEST PATIENT", text)
        self.assertIn("Pt.Mobile: 9000000001", text)
        self.assertIn("Invoice No.  : SCB693", text)
        self.assertIn("Invoice Date : 27/11/2026", text)
        self.assertIn("Pres.By   : DR DEMO", text)
        self.assertIn("D.L.NO: 20-XX-DEMO-000001,", text)
        self.assertIn("21-XX-DEMO-000002", text)

    def test_every_line_has_hsn_gst_pack_and_maker(self):
        lines = slip(bill())[0]
        row = next(line for line in lines if "AMOXYCLAV" in line)
        for word in ("30042019", "12.00", "10TAB", "ALKE", "AMX2210", "07/27", "12.78"):
            self.assertIn(word, row)
        self.assertTrue(row.startswith("2 "))

    def test_the_money_and_the_words(self):
        ctx = bill()
        text = "\n".join(slip(ctx)[0])
        self.assertIn("No. of Items  3 / 13", text)
        self.assertIn(f"Taxable : {ctx.taxable_amount:.2f}", text)
        self.assertIn(f"Cgst Amt  {ctx.cgst_amount:.2f}", text)
        self.assertIn(f"Sgst Amt  {ctx.sgst_amount:.2f}", text)
        self.assertIn("Item Value", text)
        self.assertIn("Net Amt R/O :     227.00", text)
        self.assertIn("Rupees Two Hundred Twenty Seven Only", text)
        self.assertIn("Subject to the SAMPLE NAGAR Jurisdiction", text)

    def test_a_bill_of_supply_prints_like_the_shops_slip(self):
        # Owner's pen marks, 4 Dec 2026: the shop's own BILL OF SUPPLY slip keeps the GST
        # column, the item count, Taxable and CGST / SGST -- worked out from each line's GST %.
        ctx = bill(heading="bill_of_supply", gstin="")
        ctx.taxable_amount = ctx.gst_amount = ctx.cgst_amount = ctx.sgst_amount = 0.0
        lines = slip(ctx)[0]
        text = "\n".join(lines)
        self.assertIn("BILL OF SUPPLY", text)
        self.assertNotIn("TAX INVOICE", text)
        self.assertIn(" GST ", next(line for line in lines if "HSN CODE" in line))
        self.assertIn("12.00", next(line for line in lines if "AMOXYCLAV" in line))
        want = bill()
        self.assertIn(f"No. of Items  3 / 13   Taxable : {want.taxable_amount:.2f}", text)
        self.assertIn(f"Cgst Amt  {want.cgst_amount:.2f}", text)
        self.assertIn(f"Sgst Amt  {want.sgst_amount:.2f}", text)
        self.assertIn("State MAHARASHTRA (27)", text)     # no GSTIN: the sample's state

    def test_the_count_is_always_printed(self):
        text = "\n".join(slip(bill(), dot_matrix_item_count=False)[0])
        self.assertIn("No. of Items  3 / 13", text)

    def test_a_long_bill_of_supply_taxes_the_whole_bill_on_its_last_slip(self):
        whole = bill(20)
        ctx = bill(20, heading="bill_of_supply")
        ctx.taxable_amount = ctx.gst_amount = ctx.cgst_amount = ctx.sgst_amount = 0.0
        pages = _carry_forward_contexts(ctx, 10)
        self.assertIn(f"Taxable : {whole.taxable_amount:.2f}", "\n".join(slip(pages[-1])[0]))
        self.assertNotIn("Cgst", "\n".join(slip(pages[0])[0]))


class TheJurisdiction(unittest.TestCase):
    def test_the_district_in_the_address(self):
        # an address that ends on a landmark printed "the CLINIC Jurisdiction"
        ctx = bill()
        ctx.address = "akola road demo nagar near sample clinic"
        self.assertIn("Subject to the AKOLA Jurisdiction", "\n".join(slip(ctx)[0]))

    def test_the_last_district_named_wins(self):
        self.assertEqual(mp.district_in("NEAR AKOLA NAKA, DEMO NAGAR, DIST. BULDHANA 443001"),
                         "BULDHANA")
        self.assertEqual(mp.district_in("DEMO NAGAR, NANDURA"), "")      # not NANDURBAR

    def test_the_town_typed_in_settings_wins(self):
        ctx = bill()
        ctx.address = "akola road demo nagar"
        text = "\n".join(slip(ctx, jurisdiction_city="Demo Town")[0])
        self.assertIn("Subject to the DEMO TOWN Jurisdiction", text)

    def test_the_other_slips_keep_their_town_unless_typed(self):
        ctx = bill()
        ctx.address = "akola road demo nagar near sample clinic"
        self.assertIn("CLINIC", mp.footer(ctx, {"template": "bill_of_supply"})["eoe"])
        self.assertIn("DEMO TOWN", mp.footer(ctx, {"template": "bill_of_supply",
                                                   "jurisdiction_city": "Demo Town"})["eoe"])

    def test_every_line_is_within_the_slip_width(self):
        for n in (1, 3, 10):
            lines, dm = slip(bill(n))
            self.assertLessEqual(max(len(line) for line in lines), dm.line_width)

    def test_a_long_bill_fits_every_slip(self):
        for per in (10, 15):
            for n in (per, 23):
                for page in _carry_forward_contexts(bill(n), per):
                    lines, dm = slip(page)
                    self.assertLessEqual(len(lines), dm.slip_lines, (per, n, page.page_index))

    def test_the_last_slip_counts_the_whole_bill(self):
        pages = _carry_forward_contexts(bill(20), 10)
        text = "\n".join(slip(pages[-1])[0])
        self.assertIn("No. of Items  20", text)
        self.assertIn("Continued...", "\n".join(slip(pages[0])[0]))

    def test_the_other_templates_are_unchanged(self):
        self.assertFalse(mp.is_gst_style({"template": "dot_matrix_a6"}))
        self.assertEqual(dmp._a6_cpi({"template": "classic"}), 12)
        self.assertEqual(dmp._a6_cpi({"template": "dot_matrix_a6"}), 15)


if __name__ == "__main__":
    unittest.main()
