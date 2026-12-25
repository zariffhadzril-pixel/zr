import base64
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import server


class BillplzSignatureTests(unittest.TestCase):
    def test_validates_billplz_documented_callback_signature(self):
        params = {
            "id": "zq0tm2wc",
            "collection_id": "yhx5t1pp",
            "paid": "true",
            "state": "paid",
            "amount": "100",
            "paid_amount": "100",
            "due_at": "2018-9-27",
            "email": "tester@test.com",
            "mobile": "",
            "name": "TESTER",
            "url": "http://www.billplz-sandbox.com/bills/zq0tm2wc",
            "paid_at": "2018-09-27 15:15:09 +0800",
            "x_signature": "0fe0a20b8d557eeae570377783d062a3816a9ea80f368860bacfa7ec3ca4d00e",
        }
        self.assertTrue(server.verify_billplz_signature(params, "S-s7b4yWpp9h7rrkNM1i3Z_g"))
        params["amount"] = "101"
        self.assertFalse(server.verify_billplz_signature(params, "S-s7b4yWpp9h7rrkNM1i3Z_g"))

    def test_rejects_missing_or_malformed_signature(self):
        self.assertFalse(server.verify_billplz_signature({"id": "example"}, "secret"))
        self.assertFalse(server.verify_billplz_signature({"x_signature": "not-a-digest"}, "secret"))


class OrderValidationTests(unittest.TestCase):
    def test_catalog_has_all_requested_prices(self):
        expected = {
            "70": 6.00, "140": 11.00, "284": 20.00, "355": 26.00, "429": 31.00,
            "513": 35.00, "716": 51.00, "1085": 78.00, "1285": 93.00,
            "1446": 103.00, "1530": 109.00, "1712": 118.00, "2015": 145.00,
            "2302": 165.00, "3274": 228.00, "4562": 321.00, "5138": 361.00,
            "6092": 425.00, "6668": 455.00, "9377": 648.00, "weekly-pass": 8.40,
        }
        self.assertEqual({key: item["price"] for key, item in server.PACKAGES.items()}, expected)

    def test_price_is_taken_from_catalog_and_player_fields_are_validated(self):
        payload = {
            "packageId": "70", "playerId": "12345678", "zoneId": "1234",
            "name": "Player", "email": "player@example.com", "phone": "+60123456789",
        }
        details, error = server.validate_order_input(payload)
        self.assertIsNone(error)
        self.assertEqual(details["package"]["price"], 6.00)
        payload["packageId"] = "unlisted"
        _, error = server.validate_order_input(payload)
        self.assertEqual(error, "Sila pilih pakej yang sah.")

    def test_rejects_invalid_game_and_zone_ids(self):
        payload = {
            "packageId": "70", "playerId": "12x456", "zoneId": "1234",
            "name": "Player", "email": "player@example.com", "phone": "+60123456789",
        }
        _, error = server.validate_order_input(payload)
        self.assertEqual(error, "Game ID mesti mengandungi 4 hingga 20 digit.")
        payload["playerId"] = "123456"
        payload["zoneId"] = "x"
        _, error = server.validate_order_input(payload)
        self.assertEqual(error, "Zone ID mesti mengandungi 2 hingga 8 digit.")


class AccountListingTests(unittest.TestCase):
    def test_validates_account_prices_descriptions_and_checkout_details(self):
        account, error = server.validate_account({
            "title": "Collector account",
            "price": "349.90",
            "description": "Koleksi skin lengkap dengan beberapa skin Collector.",
            "rank": "Mythical Glory",
            "skins": "349",
        })
        self.assertIsNone(error)
        self.assertEqual(account["amount_sen"], 34990)
        self.assertEqual(account["skins"], 349)
        self.assertEqual(server.validate_account({**account, "price": "0.50"})[1],
                         "Harga akaun mestilah antara RM1.00 hingga RM1,000,000.00.")

    def test_supplied_account_photos_are_separate_unpriced_listings(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(server, "ACCOUNTS_FILE", Path(directory) / "accounts.json"):
                listings = server.read_accounts()
                self.assertEqual(len(listings), 10)
                self.assertEqual(len({item["image"] for item in listings}), 10)
                self.assertTrue(all(item["price"] is None for item in listings))
                self.assertTrue(all((server.PUBLIC / item["image"].lstrip("/")).is_file() for item in listings))
                _, error = server.validate_order_input({
                    "kind": "account",
                    "accountId": listings[0]["id"],
                    "name": "Buyer",
                    "email": "buyer@example.com",
                    "phone": "+60123456789",
                })
                self.assertEqual(error, "Harga akaun belum ditetapkan.")

        details, error = server.validate_account({
            "title": "Collector account",
            "price": "",
            "description": "Koleksi skin Collector dengan rank tinggi.",
            "rank": "Exalted Collector V",
            "skins": "273",
            "image": "/account-images/account-01.jpeg",
        })
        self.assertIsNone(error)
        self.assertIsNone(details["amount_sen"])

    def test_validates_and_exposes_uploaded_account_images(self):
        image_bytes = b"\x89PNG\r\n\x1a\nexample image data"
        image_data = "data:image/png;base64," + base64.b64encode(image_bytes).decode("ascii")
        account, error = server.validate_account({
            "title": "Collector account",
            "price": "349.90",
            "description": "Koleksi skin lengkap dengan beberapa skin Collector.",
            "rank": "Mythical Glory",
            "skins": "349",
            "image": image_data,
        })
        self.assertIsNone(error)
        self.assertEqual(account["image"], image_data)
        self.assertEqual(server.public_account({
            **account, "id": "b" * 32, "status": "available",
            "reserved_order_id": None,
        })["image"], image_data)

        invalid_image, error = server.validate_account({
            "title": "Collector account",
            "price": "349.90",
            "description": "Koleksi skin lengkap dengan beberapa skin Collector.",
            "rank": "Mythical Glory",
            "skins": "349",
            "image": "data:image/svg+xml;base64,PHN2Zy8+",
        })
        self.assertEqual(invalid_image, {})
        self.assertEqual(error, "Gambar mesti dalam format JPG, PNG atau WebP.")

        oversized = "data:image/png;base64," + base64.b64encode(
            b"\x89PNG\r\n\x1a\n" + b"x" * server.MAX_ACCOUNT_IMAGE_BYTES
        ).decode("ascii")
        _, error = server.validate_account({
            "title": "Collector account",
            "price": "349.90",
            "description": "Koleksi skin lengkap dengan beberapa skin Collector.",
            "rank": "Mythical Glory",
            "skins": "349",
            "image": oversized,
        })
        self.assertEqual(error, "Saiz gambar mestilah tidak melebihi 2 MB.")

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(server, "ACCOUNTS_FILE", Path(directory) / "accounts.json"):
                listing = {
                    **account,
                    "id": "b" * 32,
                    "status": "available",
                    "reserved_order_id": None,
                    "reserved_until": None,
                }
                server.write_accounts([listing])
                details, error = server.validate_order_input({
                    "kind": "account",
                    "accountId": listing["id"],
                    "name": "Buyer",
                    "email": "buyer@example.com",
                    "phone": "+60123456789",
                })
                self.assertIsNone(error)
                self.assertEqual(details["account"]["amount_sen"], 34990)
                listing["reserved_order_id"] = "some-other-order"
                listing["reserved_until"] = server.time.time() + 60
                server.write_accounts([listing])
                _, error = server.validate_order_input({
                    "kind": "account",
                    "accountId": listing["id"],
                    "name": "Buyer",
                    "email": "buyer@example.com",
                    "phone": "+60123456789",
                })
                self.assertEqual(error, "Akaun ini sudah ditempah atau tidak lagi tersedia.")


@contextmanager
def run_test_server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.StoreHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


class AccountAdminApiTests(unittest.TestCase):
    def test_owner_login_and_listing_crud_are_protected_and_persistent(self):
        with tempfile.TemporaryDirectory() as directory:
            config = {"admin_ready": True, "admin_password": "a-very-long-owner-password", "base_url": ""}
            with (
                patch.object(server, "ACCOUNTS_FILE", Path(directory) / "accounts.json"),
                patch.object(server, "DATA_DIR", Path(directory)),
                patch.object(server, "settings", return_value=config),
                run_test_server() as base,
            ):
                origin = base
                listing = {
                    "title": "Collector account",
                    "price": "349.90",
                    "description": "Koleksi skin lengkap dengan skin Collector dan rank tinggi.",
                    "rank": "Mythical Glory",
                    "skins": 349,
                    "image": "data:image/png;base64," + base64.b64encode(
                        b"\x89PNG\r\n\x1a\naccount photo"
                    ).decode("ascii"),
                }
                unauthenticated = Request(
                    f"{base}/api/admin/accounts",
                    data=json.dumps(listing).encode(),
                    headers={"Origin": origin, "Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(HTTPError) as failure:
                    urlopen(unauthenticated)
                self.assertEqual(failure.exception.code, 401)
                failure.exception.close()

                login = Request(
                    f"{base}/api/admin/login",
                    data=b'{"password":"a-very-long-owner-password"}',
                    headers={"Origin": origin, "Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(login) as response:
                    self.assertEqual(response.status, 200)
                    cookie = response.headers["Set-Cookie"]
                    self.assertIn("HttpOnly", cookie)
                    token = cookie.split(";", 1)[0]

                create = Request(
                    f"{base}/api/admin/accounts",
                    data=json.dumps(listing).encode(),
                    headers={"Origin": origin, "Cookie": token, "Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(create) as response:
                    created = json.load(response)["account"]
                self.assertEqual(created["price"], 349.9)
                self.assertEqual(created["image"], listing["image"])

                get = Request(f"{base}/api/accounts")
                with urlopen(get) as response:
                    public_listing = json.load(response)["accounts"][0]
                self.assertEqual(public_listing["title"], listing["title"])
                self.assertEqual(public_listing["image"], listing["image"])

                update = Request(
                    f"{base}/api/admin/accounts/{created['id']}",
                    data=json.dumps({**listing, "price": "375", "status": "sold"}).encode(),
                    headers={"Origin": origin, "Cookie": token, "Content-Type": "application/json"},
                    method="PATCH",
                )
                with urlopen(update) as response:
                    updated = json.load(response)["account"]
                self.assertEqual(updated["price"], 375)
                self.assertEqual(updated["status"], "sold")

                delete = Request(
                    f"{base}/api/admin/accounts/{created['id']}",
                    headers={"Origin": origin, "Cookie": token},
                    method="DELETE",
                )
                with urlopen(delete) as response:
                    self.assertTrue(json.load(response)["deleted"])


class BillplzCallbackTests(unittest.TestCase):
    def test_signed_callback_requires_matching_collection_and_amount_before_paid_status(self):
        with tempfile.TemporaryDirectory() as directory:
            orders_file = Path(directory) / "orders.json"
            config = {
                "billplz_signature_key": "test-signature",
                "billplz_collection_id": "collection-test",
                "email_ready": True,
                "whatsapp_ready": True,
            }
            order = {
                "id": "a" * 32,
                "reference": "ZR-261225-ABC123",
                "access_token": "secure-access-token-value-long-enough",
                "status": "pending",
                "paid_at": None,
                "bill_id": None,
                "kind": "diamond",
                "item_id": "70",
                "item_name": "70",
                "item_description": "",
                "amount_sen": 600,
                "package": {"id": "70", "diamonds": "70", "price": 6.00, "amount_sen": 600},
                "player_id": "12345678",
                "zone_id": "1234",
                "name": "Player",
                "email": "player@example.com",
                "phone": "+60123456789",
                "delivery": {"email": "pending", "whatsapp": "pending"},
            }
            with (
                patch.object(server, "ORDERS_FILE", orders_file),
                patch.object(server, "DATA_DIR", Path(directory)),
                patch.object(server, "settings", return_value=config),
                patch.object(server, "deliver_paid_notifications", return_value=[]),
            ):
                server.save_order(order)
                httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.StoreHandler)
                thread = threading.Thread(target=httpd.serve_forever, daemon=True)
                thread.start()
                try:
                    params = {
                        "id": "billplz-bill-id",
                        "collection_id": "collection-test",
                        "paid": "true",
                        "state": "paid",
                        "amount": "601",
                        "paid_amount": "600",
                        "reference_1": order["reference"],
                    }
                    params["x_signature"] = server.billplz_signature(params, config["billplz_signature_key"])
                    body = urlencode(params).encode()
                    request = Request(
                        f"http://127.0.0.1:{httpd.server_port}/api/webhooks/billplz",
                        data=body,
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                        method="POST",
                    )
                    with self.assertRaises(HTTPError) as failure:
                        urlopen(request)
                    self.assertEqual(failure.exception.code, 400)
                    failure.exception.close()
                    self.assertEqual(server.get_order(order["id"])["status"], "pending")

                    params["amount"] = "600"
                    params["x_signature"] = server.billplz_signature(params, config["billplz_signature_key"])
                    request = Request(
                        f"http://127.0.0.1:{httpd.server_port}/api/webhooks/billplz",
                        data=urlencode(params).encode(),
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                        method="POST",
                    )
                    with urlopen(request) as response:
                        self.assertEqual(response.status, 200)
                    self.assertEqual(server.get_order(order["id"])["status"], "paid")
                finally:
                    httpd.shutdown()
                    httpd.server_close()
                    thread.join(timeout=2)


class AccountCheckoutTests(unittest.TestCase):
    def test_paid_billplz_callback_marks_reserved_account_sold(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            signature_key = "account-order-test-signature"
            config = {
                "checkout_ready": True,
                "billplz_ready": True,
                "billplz_signature_key": signature_key,
                "billplz_collection_id": "collection-test",
                "billplz_api_key": "test-api-key",
                "base_url": "https://store.example",
                "sandbox": True,
                "email_ready": True,
                "whatsapp_ready": True,
                "admin_ready": True,
                "admin_password": "a-long-admin-password",
            }
            account_id = "c" * 32
            account = {
                "id": account_id,
                "title": "Collector account",
                "price": 125,
                "amount_sen": 12500,
                "description": "Koleksi skin Collector dan rank Mythical Glory.",
                "rank": "Mythical Glory",
                "skins": 500,
                "status": "available",
                "reserved_order_id": None,
                "reserved_until": None,
            }
            def fake_create_bill(order, _config):
                order["bill_id"] = "account-bill-id"
                return "https://www.billplz-sandbox.com/bills/account-bill-id"

            with (
                patch.object(server, "DATA_DIR", root),
                patch.object(server, "ORDERS_FILE", root / "orders.json"),
                patch.object(server, "ACCOUNTS_FILE", root / "accounts.json"),
                patch.object(server, "settings", return_value=config),
                patch.object(server, "create_bill", side_effect=fake_create_bill),
                patch.object(server, "deliver_paid_notifications", return_value=[]) as deliver,
            ):
                server.write_accounts([account])
                with run_test_server() as base:
                    order_request = Request(
                        f"{base}/api/orders",
                        data=json.dumps({
                            "kind": "account",
                            "accountId": account_id,
                            "name": "Buyer Name",
                            "email": "buyer@example.com",
                            "phone": "+60123456789",
                        }).encode(),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urlopen(order_request) as response:
                        created = json.load(response)
                    order = server.get_order(created["orderId"])
                    self.assertEqual(order["kind"], "account")
                    self.assertEqual(order["amount_sen"], 12500)
                    self.assertEqual(server.read_accounts()[0]["reserved_order_id"], order["id"])

                    callback = {
                        "id": "account-bill-id",
                        "collection_id": "collection-test",
                        "paid": "true",
                        "state": "paid",
                        "amount": "12500",
                        "paid_amount": "12500",
                        "reference_1": order["reference"],
                        "paid_at": "2026-12-25 13:00:00 +0800",
                    }
                    callback["x_signature"] = server.billplz_signature(callback, signature_key)
                    callback_request = Request(
                        f"{base}/api/webhooks/billplz",
                        data=urlencode(callback).encode(),
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                        method="POST",
                    )
                    with urlopen(callback_request) as response:
                        self.assertEqual(response.status, 200)
                    saved_account = server.read_accounts()[0]
                    self.assertEqual(saved_account["status"], "sold")
                    self.assertIsNone(saved_account["reserved_order_id"])
                    self.assertEqual(server.get_order(order["id"])["status"], "paid")
                    deliver.assert_called_once()
                    self.assertEqual(deliver.call_args.args[0]["kind"], "account")


if __name__ == "__main__":
    unittest.main()
