"""A print never hangs on the one before it, and a failed print says which bill (4 Dec 2026).

Owner: Print Sales 1/2 and Sales History did nothing on a counter PC. A silent print that
failed opened the system print dialog from the windowless engine, out of sight, and every
later print waited behind it for ever. Now the engine never opens that dialog: the failure
comes back with the bill number, and a print that finds the printer still busy gives up
after _PRINT_LOCK_WAIT_S with a reason. Made-up shop; no browser, printer or server.
"""
from __future__ import annotations

import time
import unittest
from unittest import mock

from core import bill_output, desktop_sales_service
from core.printer_manager import PrinterManager

from tests.test_offline_first_save_and_print_render_once import (
    OfflineFirstSaveThenPrint, _item, _join_pdf_threads, DAY,
)


class PrintNeverHangs(OfflineFirstSaveThenPrint):
    def _saved(self):
        body = {"items": [_item(self.mid, "DOLO 650", 1, 30.0)], "customer_name": "",
                "payment_mode": "Cash", "pay_full": True, "bill_date": DAY, "discount_rs": 0}
        res = desktop_sales_service.save_sale(self.conn, body)
        _join_pdf_threads()
        self.assertTrue(res.get("ok"), res)
        return res

    def test_a_print_behind_a_stuck_one_gives_up_with_a_reason(self):
        saved = self._saved()
        desktop_sales_service._PRINT_LOCK.acquire()
        try:
            with mock.patch.object(desktop_sales_service, "_PRINT_LOCK_WAIT_S", 0.3):
                t0 = time.time()
                res = desktop_sales_service.print_sale(
                    self.conn, {"sale_id": saved["sale_id"], "slot": 1, "mode": "slot"})
                took = time.time() - t0
        finally:
            desktop_sales_service._PRINT_LOCK.release()
        self.assertFalse(res.get("ok"), res)
        self.assertIn("previous bill is still printing", res["error"])
        self.assertIn(saved["bill_no"], res["error"])          # by number, not by id
        self.assertLess(took, 5.0)
        self.assertEqual(self.printed, [])
        self.assertEqual(self.dialogs, [])

    def test_the_lock_is_free_again_after_a_failed_print(self):
        saved = self._saved()

        def no_printer(cls, pdf_path, printer_name=None, copies=1):
            raise RuntimeError('Printer "NO SUCH PRINTER" is not installed')

        with mock.patch.object(PrinterManager, "print_pdf_silently", classmethod(no_printer)):
            res = desktop_sales_service.print_sale(
                self.conn, {"sale_id": saved["sale_id"], "slot": 2, "mode": "slot"})
        self.assertFalse(res.get("ok"), res)
        self.assertIn(f"Bill {saved['bill_no']} print failed", res["error"])
        self.assertIn("NO SUCH PRINTER", res["error"])
        # The engine has no window: the hidden system dialog is never opened.
        self.assertEqual(self.dialogs, [])
        self.assertFalse(desktop_sales_service._PRINT_LOCK.locked())
        # ...and the next print goes straight through.
        res2 = desktop_sales_service.print_sale(
            self.conn, {"sale_id": saved["sale_id"], "slot": 1, "mode": "slot"})
        self.assertTrue(res2.get("ok"), res2)
        self.assertEqual(len(self.printed), 1, self.printed)


# Only the two tests above run from this file; the parent's run in their own file.
for _name in [n for n in vars(OfflineFirstSaveThenPrint) if n.startswith("test_")]:
    setattr(PrintNeverHangs, _name, None)
del OfflineFirstSaveThenPrint


if __name__ == "__main__":
    unittest.main()
