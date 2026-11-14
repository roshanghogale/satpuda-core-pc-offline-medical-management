"""The wholesale sale screen on an Online PC (owner, 14 Nov 2026: "Wholesale Online pan chalu kar").

Online the engine runs on an empty :memory: shell and the store lives on the server, so the
screen read nothing: a picked batch answered "Medicine not found." and the bill could not be
saved at all (``online_mode``). Now every read goes to the server the way retail's does
(core/server_crud.get_doc, core/online_catalog) and the bill is written there through
retail's Online save, with the invoice header and line fields in the sale document (the
server keeps them in extra_fields, as it does for the offline-first push).

A fake server (dicts) stands in for every Online service; nothing reaches a network.
"""
from __future__ import annotations

import copy
import json
import os
import sqlite3
import unittest
from unittest import mock

from core import db_setup, wholesale_sale as ws

_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin(state: str, pan: str) -> str:
    body = f"{state}{pan}1Z"
    total = 0
    for i, ch in enumerate(body):
        v = _CHARS.index(ch) * (2 if i % 2 else 1)
        total += v // 36 + v % 36
    return body + _CHARS[(36 - total % 36) % 36]


SHOP_GSTIN = gstin("27", "AAAPS1111A")
LOCAL_BUYER = gstin("27", "BBBPB2222B")
OTHER_BUYER = gstin("24", "CCCPC3333C")

PROFILE = {"name": "TEST WHOLESALE AGENCY", "address": "Shop 1, Market Road, Testnagar",
           "phone": "9000000000", "email": "", "gstin": SHOP_GSTIN,
           "dl_number": "20B-111, 21B-112", "fssai_number": "", "bank_name": "TEST BANK",
           "bank_account_no": "000111222", "bank_ifsc": "TEST0000001", "bank_branch": ""}


class FakeServer:
    """The store as the server holds it: documents by collection and id, the extras
    (rate_a, party fields, invoice fields) spread on them as a pull answers them."""

    def __init__(self):
        self.docs = {
            "medicines": {
                1: {"id": 1, "local_id": 1, "name": "TESTOCIN 500", "type": "Tablet",
                    "unit": "10", "gst_percent": 12, "mrp": 120, "rate": 70, "stock_qty": 500,
                    "batch_no": "TB01", "expiry_date": "2028-04-01", "hsn_code": "30049099",
                    "manufacturer": "TEST PHARMA", "version": 3,
                    "rate_a": 90, "rate_b": 85, "rate_c": 80, "purchase_rate": 70},
                2: {"id": 2, "local_id": 2, "name": "TESTO SYRUP", "type": "Syrup",
                    "unit": "100ml", "gst_percent": 5, "mrp": 60, "rate": 40, "stock_qty": 50,
                    "batch_no": "SY01", "expiry_date": "2027-12-01", "hsn_code": "30045010",
                    "version": 1},
            },
            "customers": {
                1: {"id": 1, "local_id": 1, "name": "TEST MEDICAL ONE", "phone": "9111111111",
                    "address": "Main Road, Testpur", "total_due": 0, "total_credit": 0,
                    "version": 2, "party_type": "medical", "dl_numbers": "20B-9, 21B-10",
                    "rate_tier": "B", "credit_limit": 1000, "credit_days": 30},
                2: {"id": 2, "local_id": 2, "name": "TEST MEDICAL TWO", "phone": "",
                    "address": "", "total_due": 0, "total_credit": 0, "version": 1,
                    "party_type": "medical", "state_code": "24", "rate_tier": "A"},
                3: {"id": 3, "local_id": 3, "name": "A WALK IN BUYER", "phone": "9222222222",
                    "address": "", "total_due": 0, "total_credit": 0, "version": 1},
                4: {"id": 4, "local_id": 4, "name": "COUNTER SALE", "phone": "", "address": "",
                    "total_due": 0, "total_credit": 0, "version": 1},
            },
            "sales": {},
        }
        self.kv = {"customer_gst:1": json.dumps({"gstin": LOCAL_BUYER, "since": "2026-01-01"})}
        self.next_id = {"sales": 500, "customers": 50}
        self.serial = 40
        self.bundles: list[dict] = []
        self.gets: list[tuple[str, int]] = []

    # get_doc / pushes
    def get_doc(self, collection, local_id):
        self.gets.append((collection, int(local_id)))
        doc = self.docs.get(collection, {}).get(int(local_id))
        return copy.deepcopy(doc) if doc else None

    def _store(self, collection, doc):
        lid = int(doc.get("local_id") or doc.get("id"))
        held = self.docs.setdefault(collection, {}).get(lid)
        if collection == "customers" and held:
            merged = dict(held)
            merged.update(copy.deepcopy(doc))  # the server merges a party's extras key by key
            self.docs[collection][lid] = merged
        else:
            self.docs[collection][lid] = copy.deepcopy(doc)

    def push_bundle(self, bundle):
        self.bundles.append(copy.deepcopy(bundle))
        out = {}
        for collection, docs in bundle.items():
            res = []
            for d in docs:
                self._store(collection, d)
                res.append({"id": d.get("id"), "status": "applied", "bill_no": d.get("bill_no")})
            out[collection] = {"results": res}
        return out

    def upsert_docs(self, collection, docs):
        for d in docs:
            self._store(collection, d)
        return {"results": [{"id": d.get("id"), "status": "applied"} for d in docs]}

    def allocate_id(self, collection):
        self.next_id[collection] += 1
        return self.next_id[collection]

    def allocate_ids_map(self, requests):
        return {r["collection"]: self.allocate_id(r["collection"]) for r in requests}

    def allocate_fy(self, token, kind, date_s):
        self.serial += 1
        return {"fy_serial": self.serial, "fy_start_year": 2026}

    # online_catalog: the lists as the store-query endpoints answer them -- WITHOUT the
    # extras (no rates on inventory rows, no party fields on customer rows)
    def catalog_medicine(self, mid):
        d = self.docs["medicines"].get(int(mid))
        if not d:
            return None
        return {k: v for k, v in d.items() if k not in ("rate_a", "rate_b", "rate_c", "purchase_rate")}

    def catalog_customers(self, **_kw):
        return [{"id": c["id"], "name": c["name"], "phone": c.get("phone", ""),
                 "address": c.get("address", ""), "total_due": c.get("total_due", 0),
                 "total_credit": c.get("total_credit", 0)}
                for c in self.docs["customers"].values() if not c.get("deleted")]

    def customer_by_id(self, cid):
        for c in self.catalog_customers():
            if int(c["id"]) == int(cid or 0):
                return c
        return None

    def customer_by_name(self, name, force=False):
        for c in self.catalog_customers():
            if c["name"].strip().upper() == str(name or "").strip().upper():
                return c
        return None


class _Online(unittest.TestCase):
    wholesale_store = "1"

    def setUp(self):
        self.srv = srv = FakeServer()
        self.queued: list[dict] = []
        ws.forget_online_sale()
        from core import customer_gst

        customer_gst._cache.update(at=0.0, rows={})

        def enqueue(**kw):
            self.queued.append(copy.deepcopy(kw))
            return {"local_id": kw.get("local_id") or -1}

        def push_kv(key, value):
            srv.kv[key] = value

        patches = [
            mock.patch("core.sync_prefs.is_online_mode", return_value=True),
            mock.patch("core.sync_prefs.get_sync_mode", return_value="online"),
            mock.patch("core.offline_first.runtime.is_active", return_value=False),
            mock.patch.dict(os.environ, {"SATPUDA_WHOLESALE_OVERRIDE": self.wholesale_store}),
            mock.patch("core.online_guard.ensure_can_mutate", lambda *a, **k: None),
            mock.patch("core.server_crud.get_doc", side_effect=srv.get_doc),
            mock.patch("core.server_crud.push_bundle", side_effect=srv.push_bundle),
            mock.patch("core.server_crud.upsert_docs", side_effect=srv.upsert_docs),
            mock.patch("core.server_crud.allocate_id", side_effect=srv.allocate_id),
            mock.patch("core.server_crud.allocate_ids_map", side_effect=srv.allocate_ids_map),
            mock.patch("core.server_crud._token", return_value="t"),
            mock.patch("core.server_crud._device_id", return_value="test-pc"),
            mock.patch("core.server_api.allocate_fy", side_effect=srv.allocate_fy),
            mock.patch("core.server_api.store_token_for_active", return_value="t"),
            mock.patch("core.online_catalog.medicine_by_id", side_effect=srv.catalog_medicine),
            mock.patch("core.online_catalog.customers", side_effect=srv.catalog_customers),
            mock.patch("core.online_catalog.find_customer_by_id", side_effect=srv.customer_by_id),
            mock.patch("core.online_catalog.find_customer_by_name", side_effect=srv.customer_by_name),
            mock.patch("core.online_catalog.patch_docs", lambda *a, **k: None),
            mock.patch("core.online_catalog.patch_customer_cache", lambda *a, **k: None),
            mock.patch("core.customer_gst._server_rows", lambda force=False: dict(srv.kv)),
            mock.patch("core.server_live.push_settings_kv", side_effect=push_kv),
            mock.patch("core.pharmacy_profile_io.load_pharmacy_profile",
                       lambda conn=None: dict(PROFILE)),
            mock.patch("core.customer_service._remember_customer_village", lambda *a, **k: None),
            mock.patch("core.sale_availability.lines_unavailable_on", return_value=[]),
            mock.patch("core.desktop_returns_service.edit_below_returned_error", return_value=None),
            mock.patch("core.desktop_sales_service._next_hint", return_value=""),
            mock.patch("core.online_mutation_queue.enqueue", side_effect=enqueue),
            mock.patch("core.online_mutation_queue.flush_now", return_value=True),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        # the Online shell: the schema, no rows
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        db_setup.initialise(self.conn)
        self.conn.execute("DELETE FROM pharmacy_profile")
        self.conn.commit()
        self.addCleanup(self.conn.close)

    def body(self, **kw):
        out = {"customer_id": 1, "bill_date": "2026-11-14", "payment_mode": "Due",
               "items": [
                   {"id": 1, "qty": 3, "free": 1, "rate": 85, "disc_pct": 10, "scheme_pct": 5,
                    "gst_percent": 12, "rate_tier": "B"},
                   {"id": 2, "qty": 4, "free": 0, "rate": 40, "disc_pct": 0, "scheme_pct": 0,
                    "gst_percent": 5},
               ],
               "transport": "TEST ROADWAYS", "lr_no": "LR-7"}
        out.update(kw)
        return out

    def save(self, **kw):
        res = ws.save_sale(self.conn, {**self.body(**kw), "invoice_mode": ws.WHOLESALE})
        self.assertTrue(res.get("ok"), res)
        return res


class ScreenReads(_Online):
    def test_a_picked_batch_becomes_a_line_with_the_partys_tier_rate(self):
        res = ws.build_line(self.conn, {"medicine_id": 1, "rate_tier": "B"})
        self.assertTrue(res["ok"], res)
        line = res["line"]
        self.assertEqual((line["rate"], line["rate_tier"]), (85.0, "B"))
        self.assertEqual(line["tier_rates"], {"A": 90.0, "B": 85.0, "C": 80.0})
        self.assertEqual((line["units_per_pack"], line["stock_packs"]), (10, 50.0))
        self.assertEqual((line["batch"], line["hsn_code"], line["gst_percent"]),
                         ("TB01", "30049099", 12.0))
        self.assertNotIn("warning", line)

    def test_a_batch_without_rates_asks_for_rate_a(self):
        line = ws.build_line(self.conn, {"medicine_id": 2, "rate_tier": "A"})["line"]
        self.assertTrue(line["rate_missing"])
        self.assertEqual(line["rate"], 0.0)

    def test_an_unknown_batch_is_still_not_found(self):
        self.assertFalse(ws.build_line(self.conn, {"medicine_id": 99})["ok"])

    def test_the_party_list_medicals_first_without_the_counter(self):
        names = [p["name"] for p in ws.list_parties(self.conn, "")]
        self.assertNotIn("COUNTER SALE", names)
        self.assertEqual(set(names), {"TEST MEDICAL ONE", "TEST MEDICAL TWO", "A WALK IN BUYER"})
        self.assertEqual([p["name"] for p in ws.list_parties(self.conn, "two")], ["TEST MEDICAL TWO"])
        self.assertEqual([p["id"] for p in ws.list_parties(self.conn, "92222")], [3])

    def test_the_party_comes_with_its_fields_and_gstin(self):
        p = ws.party(self.conn, 1)
        self.assertEqual((p["gstin"], p["state_code"], p["rate_tier"]), (LOCAL_BUYER, "27", "B"))
        self.assertEqual((p["dl_numbers"], p["credit_limit"], p["credit_days"]),
                         ("20B-9, 21B-10", 1000.0, 30))
        self.assertEqual(ws.party(self.conn, 2)["state_code"], "24")
        self.assertIsNone(ws.party(self.conn, 99))

    def test_party_endpoint_and_place_of_supply(self):
        from core import wholesale_sale_api as api

        st, res = api.handle_get("/api/wholesale/sale/party", {"customer_id": ["2"]}, self.conn)
        self.assertEqual(st, 200, res)
        self.assertEqual((res["shop_state"], res["place_of_supply"], res["intra_state"]),
                         ("27", "24", False))

    def test_calc_sale(self):
        inv = ws.calc_sale(self.conn, self.body())
        self.assertTrue(inv["ok"])
        self.assertEqual((inv["taxable_total"], inv["cgst_total"], inv["grand_total"]),
                         (378.02, 17.08, 412.0))
        self.assertEqual(inv["due_date"], "2026-12-14")

    def test_open_returns_answer_like_retail_online(self):
        res = ws.open_returns_for_party(self.conn, 1)
        self.assertEqual((res["supported"], res["returns"]), (False, []))


class SaveOnline(_Online):
    def test_a_new_bill_goes_to_the_server_with_its_invoice_fields(self):
        res = self.save()
        self.assertTrue(res["bill_no"].startswith("SCB41"), res)
        sid = res["sale_id"]
        doc = self.srv.docs["sales"][sid]
        self.assertEqual(doc["invoice_mode"], "wholesale")
        self.assertEqual((doc["buyer_gstin"], doc["place_of_supply"]), (LOCAL_BUYER, "27"))
        self.assertEqual((doc["taxable_total"], doc["cgst_total"], doc["sgst_total"],
                          doc["igst_total"]), (378.02, 17.08, 17.08, 0.0))
        self.assertEqual((doc["transport"], doc["lr_no"], doc["eway_bill_no"]),
                         ("TEST ROADWAYS", "LR-7", ""))
        self.assertEqual(doc["due_date"], "2026-12-14")
        self.assertEqual(doc["total_amount"], 412.0)
        first = next(it for it in doc["items"] if it["medicine_id"] == 1)
        self.assertEqual((first["qty"], first["free_qty"], first["rate_tier"]), (40.0, 1, "B"))
        self.assertEqual((first["taxable"], first["gst_amt"], first["scheme_pct"]),
                         (218.02, 26.16, 5.0))
        self.assertEqual(first["hsn_code"], "30049099")
        # (3 + 1 free) strips of 10 left stock on the server; the party owes the bill
        self.assertEqual(self.srv.docs["medicines"][1]["stock_qty"], 460.0)
        self.assertEqual(self.srv.docs["medicines"][2]["stock_qty"], 46.0)
        self.assertEqual(self.srv.docs["customers"][1]["total_due"], 412.0)
        self.assertEqual(res["customer_due"], 412.0)
        # the party's own fields were not lost on the way
        self.assertEqual(self.srv.docs["customers"][1]["rate_tier"], "B")

    def test_more_than_the_stock_is_refused(self):
        self.srv.docs["medicines"][2]["stock_qty"] = 3
        res = ws.save_sale(self.conn, self.body())
        self.assertEqual(res["code"], "insufficient_stock")
        self.assertEqual(self.srv.bundles, [])

    def test_load_print_and_preview_read_the_server(self):
        sid = self.save()["sale_id"]
        got = ws.load_sale(self.conn, sid)
        self.assertTrue(got["ok"], got)
        first = got["items"][0]
        self.assertEqual((first["qty"], first["free"], first["rate"], first["disc_pct"],
                          first["scheme_pct"]), (3, 1, 85.0, 10.0, 5.0))
        self.assertEqual((first["units_per_pack"], first["batch"]), (10, "TB01"))
        self.assertEqual(got["party"]["name"], "TEST MEDICAL ONE")
        self.assertEqual(got["lr_no"], "LR-7")

        self.assertTrue(ws.is_wholesale_bill(self.conn, sid))
        inv = ws.invoice_context(self.conn, sid)
        self.assertEqual(inv["shop"]["name"], "TEST WHOLESALE AGENCY")
        self.assertEqual(inv["buyer"]["gstin"], LOCAL_BUYER)
        self.assertEqual(inv["lines"][0]["mfg"], "TEST PHARMA")
        self.assertEqual(inv["lines"][0]["gross"], 255.0)
        self.assertEqual((inv["grand_total"], inv["ledger_balance"]), (412.0, 412.0))
        self.assertIn(("Bank", "TEST BANK"), [tuple(b) for b in inv["shop"]["bank"]])

        from core import desktop_sales_service as dss
        from core import wholesale_sale_api as api

        st, res = api.handle_get("/api/wholesale/sale/preview",
                                 {"sale_id": [str(sid)], "paper": ["A5"]}, self.conn)
        self.assertEqual(st, 200, res)
        self.assertIn("TESTOCIN 500", res["html"])
        prev = dss.get_bill_preview(self.conn, sid)
        self.assertEqual(prev.get("template"), "wholesale", prev)

    def test_the_pdf_takes_the_invoice_template(self):
        sid = self.save()["sale_id"]
        from core import bill_output

        self.assertIsNotNone(bill_output._wholesale_invoice_ctx(self.conn, sid))

    def test_print_all_sorts_the_tax_invoices_out(self):
        sid = self.save()["sale_id"]
        self.srv.docs["sales"][9] = {"id": 9, "bill_no": "SCB1/FY2026-27", "items": []}
        from core import history_print

        self.assertEqual(history_print._split_wholesale(self.conn, [9, sid]), ([9], [sid]))

    def test_an_edit_goes_through_the_queue_with_its_fields(self):
        sid = self.save()["sale_id"]
        items = self.body()["items"]
        items[0] = {**items[0], "qty": 5}
        res = ws.save_sale(self.conn, {**self.body(items=items, lr_no="LR-8"),
                                       "editing_sale_id": sid, "invoice_mode": ws.WHOLESALE})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["sale_id"], sid)
        self.assertTrue(res["bill_no"].startswith("SCB41"), res)
        self.assertEqual(len(self.queued), 1)
        payload = self.queued[0]["payload"]
        self.assertEqual(payload["wholesale"]["lr_no"], "LR-8")
        self.assertEqual(payload["customer_phone"], "9111111111")  # the party keeps its phone

        from core.online_mutation_queue import _flush_sale_update

        _flush_sale_update(payload, sid)
        doc = self.srv.docs["sales"][sid]
        self.assertEqual((doc["invoice_mode"], doc["lr_no"]), ("wholesale", "LR-8"))
        first = next(it for it in doc["items"] if it["medicine_id"] == 1)
        self.assertEqual((first["qty"], first["free_qty"]), (60.0, 1))
        self.assertGreater(first["taxable"], 218.02)
        # 2 more strips left stock; the phone on the server is still the party's
        self.assertEqual(self.srv.docs["medicines"][1]["stock_qty"], 440.0)
        self.assertEqual(self.srv.docs["customers"][1]["phone"], "9111111111")
        again = ws.load_sale(self.conn, sid)
        self.assertEqual(again["items"][0]["qty"], 5)

    def test_a_retail_bill_is_not_edited_here(self):
        self.srv.docs["sales"][9] = {"id": 9, "bill_no": "SCB1/FY2026-27", "customer_id": 3,
                                     "items": []}
        res = ws.save_sale(self.conn, {**self.body(), "editing_sale_id": 9})
        self.assertEqual(res["code"], "retail_bill")
        self.assertFalse(ws.load_sale(self.conn, 9)["ok"])

    def test_a_typed_new_party_is_made_on_the_server_with_the_bill(self):
        res = self.save(customer_id=0, customer_name="test medical three",
                        customer_phone="9333333333", buyer_gstin=OTHER_BUYER,
                        buyer_dl="20B-77")
        cid = res["customer_id"]
        made = self.srv.docs["customers"][cid]
        self.assertEqual((made["name"], made["phone"], made["party_type"], made["rate_tier"]),
                         ("TEST MEDICAL THREE", "9333333333", "medical", "A"))
        self.assertEqual(made["dl_numbers"], "20B-77")
        self.assertEqual(json.loads(self.srv.kv[f"customer_gst:{cid}"])["gstin"], OTHER_BUYER)
        doc = self.srv.docs["sales"][res["sale_id"]]
        self.assertEqual((doc["customer_id"], doc["place_of_supply"]), (cid, "24"))
        self.assertGreater(doc["igst_total"], 0)
        # the same name again is that party, not a second one
        res2 = self.save(customer_id=0, customer_name="TEST MEDICAL THREE")
        self.assertEqual(res2["customer_id"], cid)

    def test_a_queued_create_keeps_the_invoice_fields(self):
        from core import server_crud

        with mock.patch.object(server_crud, "save_new_sale_online",
                               side_effect=ConnectionError("server unreachable")):
            res = self.save()
        self.assertEqual(res["bill_no"], "PENDING")
        payload = self.queued[0]["payload"]
        self.assertEqual(payload["wholesale"]["invoice_mode"], "wholesale")
        self.assertIn("wholesale", payload["medicines"][0])

        from core.online_mutation_queue import _flush_sale_create

        _flush_sale_create(payload)
        doc = list(self.srv.docs["sales"].values())[-1]
        self.assertEqual((doc["invoice_mode"], doc["lr_no"]), ("wholesale", "LR-7"))
        self.assertEqual(doc["items"][0]["free_qty"], 1)


class OtherScreensOnline(_Online):
    """Returns, Bill details and the purchase's last rates read the server too."""

    def test_a_return_of_a_tax_invoice_counts_in_strips(self):
        sid = self.save()["sale_id"]
        from core import desktop_returns_service as drs

        with mock.patch.object(drs, "_bill_returned_map", return_value={}), \
             mock.patch.object(drs, "_pending_returned_qty", return_value=0.0), \
             mock.patch("core.customer_service.get_customer_due", return_value=(412.0, 0.0)):
            got = drs.load_sales_bill_for_return(self.conn, sid)
            self.assertTrue(got["ok"], got)
            self.assertEqual(got["invoice_mode"], "wholesale")
            self.srv.docs["sales"][9] = {"id": 9, "bill_no": "SCB1/FY2026-27", "customer_id": 3,
                                         "items": []}
            self.assertEqual(drs.load_sales_bill_for_return(self.conn, 9)["invoice_mode"], "")

    def test_return_lines_of_a_tax_invoice_are_shown_in_packs(self):
        sid = self.save()["sale_id"]
        from core import return_details

        items = [{"medicine_id": 1, "qty": 20.0, "rate": 6.11, "amount": 122.2}]
        self.assertTrue(return_details._in_packs(self.conn, sid, items))
        self.assertEqual((items[0]["qty"], items[0]["units_per_pack"], items[0]["rate"]),
                         (2.0, 10, 61.1))

    def test_bill_details_of_a_tax_invoice(self):
        sid = self.save()["sale_id"]
        from core import desktop_sales_service as dss

        got = dss.get_bill_details(self.conn, sid)
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["invoice_mode"], "wholesale")
        self.assertEqual((got["buyer_gstin"], got["taxable_total"], got["lr_no"]),
                         (LOCAL_BUYER, 378.02, "LR-7"))
        first = got["items"][0]
        self.assertEqual((first["qty"], first["free"], first["rate"], first["taxable"]),
                         (3.0, 1.0, 85.0, 218.02))

    def test_purchase_takes_the_last_rates_from_the_server(self):
        from core import wholesale_api
        from core.wholesale_rates import last_rates

        st, got = wholesale_api.handle_get("/api/wholesale/last-rates?medicine_id=1", self.conn)
        self.assertEqual(st, 200)
        self.assertEqual((got["found"], got["rate_a"], got["rate_b"], got["rate_c"],
                          got["purchase_rate"]), (True, 90.0, 85.0, 80.0, 70.0))
        # by name: the catalog row has no rates, so the batch is asked of the server
        with mock.patch("core.online_catalog.medicines_for_name",
                        return_value=[self.srv.catalog_medicine(1)]):
            got = last_rates(self.conn, name="testocin 500")
        self.assertEqual((got["found"], got["medicine_id"], got["rate_a"]), (True, 1, 90.0))
        self.assertFalse(last_rates(self.conn, medicine_id=2)["found"])


class RetailStaysAsItWas(_Online):
    wholesale_store = "0"

    def test_a_retail_store_never_asks_the_server_which_kind(self):
        self.srv.docs["sales"][9] = {"id": 9, "invoice_mode": "wholesale", "items": []}
        self.assertFalse(ws.is_wholesale_bill(self.conn, 9))
        self.assertEqual(self.srv.gets, [])

    def test_a_retail_online_sale_document_carries_no_wholesale_keys(self):
        from core.server_crud import save_new_sale_online

        _no, sid = save_new_sale_online(
            customer_id=3, medicines=[{"id": 2, "name": "TESTO SYRUP", "qty": 1, "rate": 60,
                                       "amount": 60, "batch": "SY01"}],
            discount_pct=0, rounding=0, cash_paid=60, online_paid=0, doctor_name="",
            doctor_phone="", previous_due=0, bill_date="2026-11-14")
        doc = self.srv.docs["sales"][sid]
        for key in ws.SALE_FIELDS:
            self.assertNotIn(key, doc)
        for key in ("rate_tier", "free_qty", "scheme_pct", "taxable", "gst_amt"):
            self.assertNotIn(key, doc["items"][0])


if __name__ == "__main__":
    unittest.main()
