"""The bill's header takes the height its shop details need (owner, 4 Dec 2026: "header
chi size automatic set vhayla havi header chya content nusar"). Made-up shop; nothing
prints or opens a browser. The Android app's BillHeaderFitTest checks the same numbers."""
import unittest

from core import bill_config as bc
from bill_templates.header_fit import fit_header
from core.bill_page_config import get_pdf_save_layout

LONG = "<div>AT POST DEMO NAGAR , TAL DEMO TALUKA , DIST DEMO DISTRICT 400001</div>" \
       "<div>E-Mail : demo.medical.and.general.stores@example.com</div>" \
       "<div>Phone : 9000000000</div>" \
       "<div>DL.No. : 20-DEMO-111111 , 21-DEMO-222222 ,20C-DEMO-333333 ,20B-DEMO-444444,21B-DEMO-555555</div>" \
       "<div>FSSAI : 10000000000001</div>"
SHORT = "<div>MAIN ROAD, DEMO</div><div>Phone : 9000000000</div>"
NAME = "DEMO MEDICAL & GENERAL STORES"


def _fit(markup, rows, room=0.0):
    return fit_header(name=NAME, profile_markup=markup, meta_rows=6, blessing=True, item_rows=rows,
                      layout=get_pdf_save_layout("one_a6_landscape"), font_scale=0.9, room_mm=room)


class TheHeaderFitsItsShop(unittest.TestCase):
    def test_a_short_header_is_left_as_it_was(self):
        layout = get_pdf_save_layout("one_a6_landscape")
        out, scale = _fit(SHORT, 13)
        self.assertEqual(out, layout)
        self.assertEqual(scale, 1.0)

    def test_a_long_header_grows_into_the_empty_table(self):
        out, scale = _fit(LONG, 5)
        self.assertEqual(scale, 1.0)
        self.assertEqual(out["top_h"], "29.49mm")
        self.assertEqual(out["table_h"], "34.51mm")

    def test_a_full_table_makes_the_shop_type_smaller(self):
        out, scale = _fit(LONG, 13)
        self.assertEqual(out["top_h"], "26.00mm")
        self.assertEqual(scale, 0.86)

    def test_the_one_row_footer_room_lets_it_grow(self):
        out, scale = _fit(LONG, 13, room=50.0)
        self.assertEqual(scale, 1.0)
        self.assertEqual(out["top_h"], "29.49mm")

    def test_the_printed_bill_carries_it(self):
        items = [bc.BillItem(name=f"MED {i}", batch="B1", expiry="12/27", qty=1, rate=5, mrp=6, amount=5)
                 for i in range(3)]
        ctx = bc.BillContext(store_name=NAME, address="AT POST DEMO NAGAR , TAL DEMO TALUKA , DIST DEMO DISTRICT 400001",
                             email="demo.medical.and.general.stores@example.com", phone="9000000000",
                             dl_no="20-DEMO-111111 , 21-DEMO-222222 ,20C-DEMO-333333 ,20B-DEMO-444444,21B-DEMO-555555",
                             fssai="10000000000001", show_fssai_on_bill=True, bill_no="SC1", items=items,
                             sub_total=15, grand_total=15)
        s = dict(bc.DEFAULT_BILL_PRINT_SETTINGS)
        s.update({"for_pdf_save": True, "pdf_save_layout": "one_a6_landscape", "copies": 1, "bill_copies": 1})
        html = bc.render_bill_html(ctx, s)
        self.assertNotIn("height: 26.00mm;", html.split(".shop-panel")[0].split(".top-grid")[-1])


if __name__ == "__main__":
    unittest.main()
