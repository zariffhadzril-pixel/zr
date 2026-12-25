#!/usr/bin/env python3
"""Small single-instance storefront server for ZR'S STORE."""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.cookies
import json
import os
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlparse
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
DATA_DIR = ROOT / "data"
ORDERS_FILE = DATA_DIR / "orders.json"
ACCOUNTS_FILE = DATA_DIR / "accounts.json"
INITIAL_ACCOUNTS_FILE = ROOT / "initial_accounts.json"
STORE_NAME = "ZR'S STORE"
STORE_WHATSAPP = "+601158545452"
STORE_INSTAGRAM = "@ZR11STORE"
MAX_BODY_BYTES = 3_000_000
MAX_ACCOUNT_IMAGE_BYTES = 2_000_000
PACKAGES = {item["id"]: item for item in json.loads((PUBLIC / "packages.json").read_text(encoding="utf-8"))}
_store_lock = threading.RLock()
_rate_lock = threading.Lock()
_delivery_locks_guard = threading.Lock()
_delivery_locks: dict[str, threading.Lock] = {}
_order_rate: dict[str, list[float]] = {}
_admin_sessions_lock = threading.Lock()
_admin_sessions: dict[str, float] = {}
_admin_login_rate: dict[str, list[float]] = {}


def load_env_file() -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        if key and key not in os.environ:
            os.environ[key] = value


def settings() -> dict[str, str | bool]:
    load_env_file()
    base_url = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    parsed_base_url = urlparse(base_url)
    try:
        base_url_valid = (
            parsed_base_url.scheme == "https"
            and bool(parsed_base_url.hostname)
            and parsed_base_url.port in (None, 443)
            and parsed_base_url.path in ("", "/")
            and not parsed_base_url.query
            and not parsed_base_url.fragment
            and not parsed_base_url.username
            and not parsed_base_url.password
        )
    except ValueError:
        base_url_valid = False
    whatsapp_url = os.environ.get("WHATSAPP_WEBHOOK_URL", "").strip()
    parsed_whatsapp_url = urlparse(whatsapp_url)
    try:
        whatsapp_url_valid = (
            parsed_whatsapp_url.scheme == "https"
            and bool(parsed_whatsapp_url.hostname)
            and parsed_whatsapp_url.port in (None, 443)
            and not parsed_whatsapp_url.username
            and not parsed_whatsapp_url.password
            and not parsed_whatsapp_url.fragment
        )
    except ValueError:
        whatsapp_url_valid = False
    billplz_ready = all(
        os.environ.get(key, "").strip()
        for key in ("BILLPLZ_API_KEY", "BILLPLZ_X_SIGNATURE_KEY", "BILLPLZ_COLLECTION_ID")
    ) and base_url_valid
    receipt_from = os.environ.get("RECEIPT_FROM_EMAIL", "").strip()
    email_ready = bool(os.environ.get("RESEND_API_KEY", "").strip() and is_valid_email(receipt_from))
    owner_whatsapp = os.environ.get("OWNER_WHATSAPP", STORE_WHATSAPP).strip()
    whatsapp_ready = bool(whatsapp_url_valid and re.fullmatch(r"\+?[1-9]\d{7,14}", owner_whatsapp))
    return {
        "base_url": base_url,
        "billplz_ready": bool(billplz_ready),
        "email_ready": email_ready,
        "whatsapp_ready": whatsapp_ready,
        "checkout_ready": bool(billplz_ready and email_ready and whatsapp_ready),
        "sandbox": os.environ.get("BILLPLZ_SANDBOX", "true").lower() not in ("false", "0", "no", "production"),
        "billplz_api_key": os.environ.get("BILLPLZ_API_KEY", "").strip(),
        "billplz_signature_key": os.environ.get("BILLPLZ_X_SIGNATURE_KEY", "").strip(),
        "billplz_collection_id": os.environ.get("BILLPLZ_COLLECTION_ID", "").strip(),
        "resend_api_key": os.environ.get("RESEND_API_KEY", "").strip(),
        "receipt_from": receipt_from,
        "whatsapp_url": whatsapp_url,
        "whatsapp_token": os.environ.get("WHATSAPP_WEBHOOK_TOKEN", "").strip(),
        "owner_whatsapp": owner_whatsapp,
        "admin_password": os.environ.get("ADMIN_PASSWORD", ""),
        "admin_ready": len(os.environ.get("ADMIN_PASSWORD", "")) >= 12,
    }


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_orders() -> dict[str, dict]:
    if not ORDERS_FILE.exists():
        return {}
    with ORDERS_FILE.open("r", encoding="utf-8") as handle:
        orders = json.load(handle)
    if not isinstance(orders, dict):
        raise ValueError("Order store must contain a JSON object")
    return orders


def write_orders(orders: dict[str, dict]) -> None:
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(DATA_DIR, 0o700)
    temporary = ORDERS_FILE.with_suffix(f".{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            os.chmod(temporary, 0o600)
            json.dump(orders, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, ORDERS_FILE)
    finally:
        if temporary.exists():
            temporary.unlink()


def save_order(order: dict) -> None:
    with _store_lock:
        orders = read_orders()
        orders[order["id"]] = order
        write_orders(orders)


def get_order(order_id: str) -> dict | None:
    with _store_lock:
        return read_orders().get(order_id)


def read_accounts() -> list[dict]:
    source = ACCOUNTS_FILE if ACCOUNTS_FILE.exists() else INITIAL_ACCOUNTS_FILE
    if not source.exists():
        return []
    with source.open("r", encoding="utf-8") as handle:
        accounts = json.load(handle)
    if not isinstance(accounts, list) or any(not isinstance(item, dict) for item in accounts):
        raise ValueError("Account store must contain a JSON array")
    return accounts


def write_accounts(accounts: list[dict]) -> None:
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(DATA_DIR, 0o700)
    temporary = ACCOUNTS_FILE.with_suffix(f".{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            os.chmod(temporary, 0o600)
            json.dump(accounts, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, ACCOUNTS_FILE)
    finally:
        if temporary.exists():
            temporary.unlink()


def public_account(account: dict) -> dict:
    return {
        "id": account["id"],
        "title": account["title"],
        "price": account["price"],
        "description": account["description"],
        "rank": account["rank"],
        "skins": account["skins"],
        "image": account.get("image", ""),
        "status": account["status"],
        "reserved": bool(account.get("reserved_order_id")),
    }


def clear_expired_reservations(accounts: list[dict]) -> bool:
    now = time.time()
    changed = False
    for account in accounts:
        reserved_until = account.get("reserved_until")
        if account.get("reserved_order_id") and (reserved_until is None or reserved_until <= now):
            account["reserved_order_id"] = None
            account["reserved_until"] = None
            account["updated_at"] = now_iso()
            changed = True
    return changed


def validate_account(payload: object) -> tuple[dict, str | None]:
    if not isinstance(payload, dict):
        return {}, "Maklumat akaun tidak sah."
    title = str(payload.get("title", "")).strip()
    description = str(payload.get("description", "")).strip()
    rank = str(payload.get("rank", "")).strip()
    price = str(payload.get("price", "")).strip()
    skins = str(payload.get("skins", "0")).strip()
    image = payload.get("image", "")
    if not 3 <= len(title) <= 80:
        return {}, "Tajuk akaun mesti mengandungi 3 hingga 80 aksara."
    if not 10 <= len(description) <= 900:
        return {}, "Penerangan mesti mengandungi 10 hingga 900 aksara."
    if len(rank) > 60:
        return {}, "Nama rank tidak boleh melebihi 60 aksara."
    amount_sen = None
    if price:
        if not re.fullmatch(r"\d{1,6}(?:\.\d{1,2})?", price):
            return {}, "Harga mesti nombor sehingga dua tempat perpuluhan."
        whole, _, fraction = price.partition(".")
        amount_sen = int(whole) * 100 + int((fraction + "00")[:2])
        if amount_sen < 100 or amount_sen > 100_000_000:
            return {}, "Harga akaun mestilah antara RM1.00 hingga RM1,000,000.00."
    if not re.fullmatch(r"\d{1,4}", skins):
        return {}, "Bilangan skin mesti nombor antara 0 hingga 9999."
    if not isinstance(image, str):
        return {}, "Fail gambar tidak sah."
    if image:
        if re.fullmatch(r"/account-images/[a-zA-Z0-9_-]+\.(?:png|jpe?g|webp)", image):
            return {
                "title": title,
                "description": description,
                "rank": rank,
                "skins": int(skins),
                "price": amount_sen / 100 if amount_sen is not None else None,
                "amount_sen": amount_sen,
                "image": image,
            }, None
        match = re.fullmatch(r"data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/]*={0,2})", image)
        if not match:
            return {}, "Gambar mesti dalam format JPG, PNG atau WebP."
        try:
            image_bytes = base64.b64decode(match.group(2), validate=True)
        except ValueError:
            return {}, "Fail gambar tidak sah."
        if not image_bytes or len(image_bytes) > MAX_ACCOUNT_IMAGE_BYTES:
            return {}, "Saiz gambar mestilah tidak melebihi 2 MB."
        image_type = match.group(1)
        valid_signature = (
            (image_type == "png" and image_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
            or (image_type == "jpeg" and image_bytes.startswith(b"\xff\xd8\xff"))
            or (
                image_type == "webp"
                and len(image_bytes) >= 12
                and image_bytes.startswith(b"RIFF")
                and image_bytes[8:12] == b"WEBP"
            )
        )
        if not valid_signature:
            return {}, "Kandungan fail tidak sepadan dengan format gambar."
    return {
        "title": title,
        "description": description,
        "rank": rank,
        "skins": int(skins),
        "price": amount_sen / 100 if amount_sen is not None else None,
        "amount_sen": amount_sen,
        "image": image,
    }, None


def billplz_signature(params: dict[str, str], signature_key: str) -> str:
    """Compute Billplz's documented X-Signature callback digest."""
    pairs = [(key, value) for key, value in params.items() if key != "x_signature"]
    source = "|".join(
        f"{key}{value}"
        for key, value in sorted(pairs, key=lambda pair: f"{pair[0]}{pair[1]}".lower())
    )
    return hmac.new(signature_key.encode("utf-8"), source.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_billplz_signature(params: dict[str, str], signature_key: str) -> bool:
    received = params.get("x_signature", "")
    if not re.fullmatch(r"[a-fA-F0-9]{64}", received):
        return False
    expected = billplz_signature(params, signature_key)
    return hmac.compare_digest(expected.lower(), received.lower())


def is_valid_email(value: str) -> bool:
    return len(value) <= 254 and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value) is not None


def validate_order_input(payload: object) -> tuple[dict, str | None]:
    if not isinstance(payload, dict):
        return {}, "Maklumat pesanan tidak sah."
    kind = payload.get("kind", "diamond")
    if kind == "account":
        account_id = str(payload.get("accountId", "")).strip()
        with _store_lock:
            accounts = read_accounts()
            if clear_expired_reservations(accounts):
                write_accounts(accounts)
            account = next((item for item in accounts if item["id"] == account_id), None)
        if account is None or account["status"] != "available" or account.get("reserved_order_id"):
            return {}, "Akaun ini sudah ditempah atau tidak lagi tersedia."
        if account.get("amount_sen") is None:
            return {}, "Harga akaun belum ditetapkan."
        name = str(payload.get("name", "")).strip()
        email = str(payload.get("email", "")).strip()
        phone = str(payload.get("phone", "")).strip()
        if len(name) < 2 or len(name) > 80:
            return {}, "Nama mesti mengandungi 2 hingga 80 aksara."
        if not is_valid_email(email):
            return {}, "Masukkan alamat e-mel yang sah."
        if not re.fullmatch(r"[+0-9() -]{8,22}", phone):
            return {}, "Masukkan nombor telefon yang sah."
        return {"kind": "account", "account": account, "name": name, "email": email, "phone": phone}, None
    if kind != "diamond":
        return {}, "Jenis pesanan tidak sah."
    package_id = str(payload.get("packageId", "")).strip()
    package = PACKAGES.get(package_id)
    if package is None:
        return {}, "Sila pilih pakej yang sah."

    player_id = str(payload.get("playerId", "")).strip()
    zone_id = str(payload.get("zoneId", "")).strip()
    name = str(payload.get("name", "")).strip()
    email = str(payload.get("email", "")).strip()
    phone = str(payload.get("phone", "")).strip()

    if not re.fullmatch(r"\d{4,20}", player_id):
        return {}, "Game ID mesti mengandungi 4 hingga 20 digit."
    if not re.fullmatch(r"\d{2,8}", zone_id):
        return {}, "Zone ID mesti mengandungi 2 hingga 8 digit."
    if len(name) < 2 or len(name) > 80:
        return {}, "Nama mesti mengandungi 2 hingga 80 aksara."
    if not is_valid_email(email):
        return {}, "Masukkan alamat e-mel yang sah."
    if not re.fullmatch(r"[+0-9() -]{8,22}", phone):
        return {}, "Masukkan nombor telefon yang sah."

    return {
        "kind": "diamond",
        "package": package,
        "player_id": player_id,
        "zone_id": zone_id,
        "name": name,
        "email": email,
        "phone": phone,
    }, None


def post_json(url: str, payload: dict, headers: dict[str, str], timeout: int = 8) -> dict:
    request = Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json", **headers},
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read(64_000)
    except HTTPError as error:
        raise RuntimeError(f"Provider returned HTTP {error.code}") from error
    except (URLError, TimeoutError) as error:
        raise RuntimeError("Could not reach the configured provider") from error
    try:
        decoded = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        decoded = {}
    if not isinstance(decoded, dict):
        raise RuntimeError("Provider returned an invalid response")
    return decoded


def create_bill(order: dict, config: dict) -> str:
    host = "https://www.billplz-sandbox.com" if config["sandbox"] else "https://www.billplz.com"
    fields = {
        "collection_id": config["billplz_collection_id"],
        "email": order["email"],
        "name": order["name"],
        "amount": str(order["amount_sen"]),
        "description": f"MLBB {order['item_name']} - {order['reference']}",
        "callback_url": f"{config['base_url']}/api/webhooks/billplz",
        "redirect_url": f"{config['base_url']}/?payment=return",
        "reference_1_label": "Order ID",
        "reference_1": order["reference"],
    }
    credentials = base64.b64encode(f"{config['billplz_api_key']}:".encode("utf-8")).decode("ascii")
    request = Request(
        f"{host}/api/v3/bills",
        data=urlencode(fields).encode("utf-8"),
        headers={"Authorization": f"Basic {credentials}", "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=12) as response:
            body = response.read(64_000)
    except HTTPError as error:
        raise RuntimeError(f"Billplz returned HTTP {error.code}") from error
    except (URLError, TimeoutError) as error:
        raise RuntimeError("Could not connect to Billplz") from error

    try:
        bill = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RuntimeError("Billplz returned an invalid response") from error
    payment_url = bill.get("url") if isinstance(bill, dict) else None
    bill_id = bill.get("id") if isinstance(bill, dict) else None
    expected_amount = str(order["amount_sen"])
    if (
        not isinstance(payment_url, str)
        or not isinstance(bill_id, str)
        or not bill_id
        or bill.get("collection_id") != config["billplz_collection_id"]
        or str(bill.get("amount")) != expected_amount
    ):
        raise RuntimeError("Billplz did not return a payment URL")
    parsed = urlparse(payment_url)
    allowed_hosts = {"www.billplz.com", "www.billplz-sandbox.com"}
    if parsed.scheme != "https" or parsed.hostname not in allowed_hosts:
        raise RuntimeError("Billplz returned an unsafe payment URL")
    order["bill_id"] = bill_id
    return payment_url


def receipt_url(order: dict, config: dict) -> str:
    return f"{config['base_url']}/receipt.html?id={order['id']}&access={order['access_token']}"


def send_receipt_email(order: dict, config: dict) -> None:
    link = receipt_url(order, config)
    price = f"RM {order['amount_sen'] / 100:.2f}"
    item = order["item_name"]
    name = order["name"]
    item_details = (
        "<tr><td style=\"padding:12px 0;border-bottom:1px solid #eee\">Jenis pesanan</td>"
        "<td style=\"padding:12px 0;border-bottom:1px solid #eee;text-align:right\"><b>Akaun MLBB</b></td></tr>"
        if order["kind"] == "account"
        else (
            f"<tr><td style=\"padding:12px 0;border-bottom:1px solid #eee\">Game ID (Zone ID)</td>"
            f"<td style=\"padding:12px 0;border-bottom:1px solid #eee;text-align:right\"><b>{html_escape(order['player_id'])} ({html_escape(order['zone_id'])})</b></td></tr>"
        )
    )
    fulfillment_note = (
        "ZR'S STORE akan menghubungi anda untuk urusan serahan akaun. Jangan hantar kata laluan dalam borang atau e-mel."
        if order["kind"] == "account"
        else "Simpan pautan resit ini dengan selamat. Ia mengandungi akses peribadi kepada resit anda."
    )
    html = f"""<!doctype html><html lang="ms"><body style="margin:0;background:#f8f7fb;font-family:Arial,sans-serif;color:#252337">
      <div style="max-width:580px;margin:32px auto;padding:32px;background:#fff;border:1px solid #ebe9f1;border-radius:12px">
        <p style="font-size:11px;letter-spacing:2px;color:#8068c4">ZR'S STORE · RESIT DIGITAL</p>
        <h1 style="font-size:24px">Bayaran anda disahkan.</h1>
        <p style="font-size:14px;color:#777484">Terima kasih, {html_escape(name)}. Berikut ialah ringkasan pesanan anda.</p>
        <table style="width:100%;border-collapse:collapse;margin:24px 0;font-size:13px">
          <tr><td style="padding:12px 0;border-bottom:1px solid #eee">No. pesanan</td><td style="padding:12px 0;border-bottom:1px solid #eee;text-align:right"><b>{html_escape(order['reference'])}</b></td></tr>
          <tr><td style="padding:12px 0;border-bottom:1px solid #eee">Item</td><td style="padding:12px 0;border-bottom:1px solid #eee;text-align:right"><b>{html_escape(item)}</b></td></tr>
          {item_details}
          <tr><td style="padding:14px 0">Jumlah dibayar</td><td style="padding:14px 0;text-align:right;color:#634ab4"><b>{price}</b></td></tr>
        </table>
        <a href="{link}" style="display:inline-block;padding:13px 18px;border-radius:6px;background:#7055c7;color:#fff;text-decoration:none;font-size:13px;font-weight:bold">Lihat resit online ↗</a>
        <p style="margin-top:28px;color:#9996a4;font-size:11px">{html_escape(fulfillment_note)}</p>
      </div></body></html>"""
    text = (
        f"ZR'S STORE — Resit pesanan {order['reference']}\n"
        f"Bayaran disahkan.\nItem: {item}\n"
        + (
            "ZR'S STORE akan menghubungi anda untuk urusan serahan akaun.\n"
            if order["kind"] == "account"
            else f"Game ID (Zone ID): {order['player_id']} ({order['zone_id']})\n"
        )
        + f"Jumlah: {price}\nResit online: {link}"
    )
    post_json(
        "https://api.resend.com/emails",
        {
            "from": config["receipt_from"],
            "to": [order["email"]],
            "subject": f"Resit {order['reference']} — ZR'S STORE",
            "html": html,
            "text": text,
        },
        {"Authorization": f"Bearer {config['resend_api_key']}", "Idempotency-Key": f"receipt-{order['id']}"},
    )


def html_escape(value: str) -> str:
    return (value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def send_whatsapp_alert(order: dict, config: dict) -> None:
    extra_details = (
        "Jenis: Akaun Mobile Legends"
        if order["kind"] == "account"
        else f"Player ID: {order['player_id']} ({order['zone_id']})"
    )
    payload = {
        "event": "order.paid",
        "idempotencyKey": f"paid-{order['id']}",
        "to": config["owner_whatsapp"],
        "text": (
            f"Pesanan baru telah dibayar di ZR'S STORE\\n"
            f"No: {order['reference']}\\n"
            f"Item: {order['item_name']} — RM {order['amount_sen'] / 100:.2f}\\n"
            f"{extra_details}\\n"
            f"Nama: {order['name']}\\nE-mel: {order['email']}\\nWhatsApp pelanggan: {order['phone']}"
        ),
        "order": {
            "reference": order["reference"],
            "itemKind": order["kind"],
            "item": order["item_name"],
            "amount": order["amount_sen"] / 100,
            "playerId": order.get("player_id"),
            "zoneId": order.get("zone_id"),
            "customerName": order["name"],
            "customerEmail": order["email"],
            "customerPhone": order["phone"],
        },
    }
    headers = {"Idempotency-Key": f"paid-{order['id']}"}
    if config["whatsapp_token"]:
        headers["Authorization"] = f"Bearer {config['whatsapp_token']}"
    post_json(config["whatsapp_url"], payload, headers)


def deliver_paid_notifications(order: dict, config: dict) -> list[str]:
    errors: list[str] = []
    for name, ready_key, sender in (
        ("email", "email_ready", send_receipt_email),
        ("whatsapp", "whatsapp_ready", send_whatsapp_alert),
    ):
        if order["delivery"].get(name) == "sent":
            continue
        if not config[ready_key]:
            order["delivery"][name] = "not_configured"
            errors.append(name)
            continue
        try:
            sender(order, config)
        except (RuntimeError, HTTPError, URLError, TimeoutError) as error:
            order["delivery"][name] = "pending"
            print(f"Delivery failed for {order['reference']} ({name}): {error}", flush=True)
            errors.append(name)
        else:
            order["delivery"][name] = "sent"
        save_order(order)
    return errors


def check_rate_limit(address: str) -> bool:
    current = time.monotonic()
    with _rate_lock:
        attempts = [attempt for attempt in _order_rate.get(address, []) if current - attempt < 60]
        if len(attempts) >= 8:
            _order_rate[address] = attempts
            return False
        attempts.append(current)
        _order_rate[address] = attempts
        return True


def delivery_lock(order_id: str) -> threading.Lock:
    with _delivery_locks_guard:
        return _delivery_locks.setdefault(order_id, threading.Lock())


def check_admin_login_rate(address: str) -> bool:
    current = time.monotonic()
    with _rate_lock:
        attempts = [attempt for attempt in _admin_login_rate.get(address, []) if current - attempt < 300]
        if len(attempts) >= 5:
            _admin_login_rate[address] = attempts
            return False
        attempts.append(current)
        _admin_login_rate[address] = attempts
        return True


class StoreHandler(BaseHTTPRequestHandler):
    server_version = "ZRStore"

    def log_message(self, fmt: str, *args: object) -> None:
        status = args[1] if len(args) > 1 else ""
        print(f"{self.client_address[0]} - {self.command} {urlparse(self.path).path} {status}", flush=True)

    def send_json(self, status: int, payload: dict, headers: dict[str, str] | None = None) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(encoded)

    def security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/config":
            config = settings()
            self.send_json(200, {
                "checkoutReady": config["checkout_ready"],
                "paymentReady": config["billplz_ready"],
                "emailReady": config["email_ready"],
                "whatsappReady": config["whatsapp_ready"],
                "accountAdminReady": config["admin_ready"],
            })
            return
        if parsed.path == "/api/accounts":
            try:
                with _store_lock:
                    accounts = read_accounts()
                self.send_json(200, {"accounts": [public_account(item) for item in accounts]})
            except (OSError, ValueError, json.JSONDecodeError) as error:
                print(f"Could not read account listings: {error}", flush=True)
                self.send_json(500, {"error": "Senarai akaun tidak dapat dimuatkan."})
            return
        if parsed.path == "/api/admin/session":
            self.send_json(200, {
                "enabled": settings()["admin_ready"],
                "authenticated": self.admin_session() is not None,
            })
            return
        if parsed.path == "/api/admin/accounts":
            if not self.require_admin():
                return
            try:
                with _store_lock:
                    accounts = read_accounts()
                self.send_json(200, {"accounts": accounts})
            except (OSError, ValueError, json.JSONDecodeError) as error:
                print(f"Could not read admin account listings: {error}", flush=True)
                self.send_json(500, {"error": "Senarai akaun tidak dapat dimuatkan."})
            return
        if parsed.path.startswith("/api/orders/"):
            self.handle_order_status(parsed.path.rsplit("/", 1)[-1], parsed.query)
            return
        self.serve_static(parsed.path)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/orders":
            self.handle_create_order()
        elif parsed.path == "/api/admin/login":
            self.handle_admin_login()
        elif parsed.path == "/api/admin/logout":
            if self.require_admin():
                token = self.admin_session()
                if token:
                    with _admin_sessions_lock:
                        _admin_sessions.pop(token, None)
                self.send_response(204)
                self.send_header("Set-Cookie", self.admin_cookie("", 0))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
        elif parsed.path == "/api/admin/accounts":
            self.handle_admin_create_account()
        elif parsed.path == "/api/webhooks/billplz":
            self.handle_billplz_callback()
        else:
            self.send_json(404, {"error": "Endpoint tidak ditemui."})

    def do_PATCH(self) -> None:
        parsed = urlparse(self.path)
        prefix = "/api/admin/accounts/"
        if parsed.path.startswith(prefix):
            self.handle_admin_update_account(parsed.path[len(prefix):])
        else:
            self.send_json(404, {"error": "Endpoint tidak ditemui."})

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        prefix = "/api/admin/accounts/"
        if parsed.path.startswith(prefix):
            self.handle_admin_delete_account(parsed.path[len(prefix):])
        else:
            self.send_json(404, {"error": "Endpoint tidak ditemui."})

    def admin_cookie(self, token: str, max_age: int) -> str:
        secure = "; Secure" if settings()["base_url"].startswith("https://") else ""
        return f"zr_admin={token}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Strict{secure}"

    def admin_session(self) -> str | None:
        cookie = http.cookies.SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except http.cookies.CookieError:
            return None
        morsel = cookie.get("zr_admin")
        if morsel is None or len(morsel.value) != 64:
            return None
        with _admin_sessions_lock:
            expires = _admin_sessions.get(morsel.value)
            if expires is None:
                return None
            if expires <= time.time():
                _admin_sessions.pop(morsel.value, None)
                return None
        return morsel.value

    def origin_is_same_site(self) -> bool:
        origin = self.headers.get("Origin", "")
        parsed_origin = urlparse(origin)
        config_origin = urlparse(str(settings()["base_url"]))
        if config_origin.scheme and config_origin.hostname:
            expected_scheme = config_origin.scheme
            expected_host = config_origin.netloc.lower()
        else:
            expected_scheme = "http"
            expected_host = self.headers.get("Host", "").lower()
        origin_host = parsed_origin.netloc.lower()
        return parsed_origin.scheme == expected_scheme and origin_host == expected_host and bool(origin_host)

    def require_admin(self) -> bool:
        if not self.origin_is_same_site():
            self.send_json(403, {"error": "Permintaan silang laman tidak dibenarkan."})
            return False
        if not settings()["admin_ready"]:
            self.send_json(503, {"error": "Panel pemilik belum dikonfigurasi. Tetapkan ADMIN_PASSWORD (sekurang-kurangnya 12 aksara)."})
            return False
        if self.admin_session() is None:
            self.send_json(401, {"error": "Sila log masuk semula untuk mengurus iklan."})
            return False
        return True

    def read_json_body(self) -> dict | None:
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Format permintaan tidak disokong.")
        payload = json.loads(self.read_body().decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Maklumat permintaan tidak sah.")
        return payload

    def handle_admin_login(self) -> None:
        if not self.origin_is_same_site():
            self.send_json(403, {"error": "Permintaan silang laman tidak dibenarkan."})
            return
        if not check_admin_login_rate(self.client_address[0]):
            self.send_json(429, {"error": "Terlalu banyak cubaan log masuk. Cuba lagi dalam beberapa minit."})
            return
        config = settings()
        if not config["admin_ready"]:
            self.send_json(503, {"error": "Panel pemilik belum dikonfigurasi. Tetapkan ADMIN_PASSWORD (sekurang-kurangnya 12 aksara)."})
            return
        try:
            payload = self.read_json_body()
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
            self.send_json(400, {"error": str(error) or "Maklumat log masuk tidak sah."})
            return
        password = payload.get("password", "")
        if not isinstance(password, str) or not hmac.compare_digest(password.encode("utf-8"), str(config["admin_password"]).encode("utf-8")):
            self.send_json(401, {"error": "Kata laluan tidak betul."})
            return
        token = secrets.token_hex(32)
        with _admin_sessions_lock:
            _admin_sessions[token] = time.time() + 8 * 60 * 60
        self.send_json(200, {"authenticated": True}, {"Set-Cookie": self.admin_cookie(token, 8 * 60 * 60)})

    def handle_admin_create_account(self) -> None:
        if not self.require_admin():
            return
        try:
            payload = self.read_json_body()
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
            self.send_json(400, {"error": str(error) or "Maklumat akaun tidak sah."})
            return
        details, error = validate_account(payload)
        if error:
            self.send_json(400, {"error": error})
            return
        account = {
            **details,
            "id": uuid.uuid4().hex,
            "status": "available",
            "reserved_order_id": None,
            "reserved_until": None,
            "created_at": now_iso(),
            "updated_at": now_iso(),
        }
        try:
            with _store_lock:
                accounts = read_accounts()
                accounts.insert(0, account)
                write_accounts(accounts)
        except (OSError, ValueError) as error:
            print(f"Could not save account listing: {error}", flush=True)
            self.send_json(500, {"error": "Iklan tidak dapat disimpan."})
            return
        self.send_json(201, {"account": account})

    def handle_admin_update_account(self, account_id: str) -> None:
        if not self.require_admin():
            return
        if not re.fullmatch(r"[a-f0-9]{32}", account_id):
            self.send_json(404, {"error": "Iklan tidak ditemui."})
            return
        try:
            payload = self.read_json_body()
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
            self.send_json(400, {"error": str(error) or "Maklumat akaun tidak sah."})
            return
        details, error = validate_account(payload)
        if error:
            self.send_json(400, {"error": error})
            return
        status = payload.get("status", "available")
        if status not in ("available", "sold"):
            self.send_json(400, {"error": "Status iklan tidak sah."})
            return
        try:
            with _store_lock:
                accounts = read_accounts()
                account = next((item for item in accounts if item["id"] == account_id), None)
                if account is None:
                    self.send_json(404, {"error": "Iklan tidak ditemui."})
                    return
                if account.get("reserved_order_id"):
                    self.send_json(409, {"error": "Akaun sedang ditempah oleh pembeli dan tidak boleh diedit."})
                    return
                account.update(details)
                account["status"] = status
                account["updated_at"] = now_iso()
                write_accounts(accounts)
        except (OSError, ValueError) as error:
            print(f"Could not update account listing {account_id}: {error}", flush=True)
            self.send_json(500, {"error": "Iklan tidak dapat dikemas kini."})
            return
        self.send_json(200, {"account": account})

    def handle_admin_delete_account(self, account_id: str) -> None:
        if not self.require_admin():
            return
        if not re.fullmatch(r"[a-f0-9]{32}", account_id):
            self.send_json(404, {"error": "Iklan tidak ditemui."})
            return
        try:
            with _store_lock:
                accounts = read_accounts()
                account = next((item for item in accounts if item["id"] == account_id), None)
                if account is None:
                    self.send_json(404, {"error": "Iklan tidak ditemui."})
                    return
                if account.get("reserved_order_id"):
                    self.send_json(409, {"error": "Akaun sedang ditempah dan tidak boleh dipadam."})
                    return
                write_accounts([item for item in accounts if item["id"] != account_id])
        except (OSError, ValueError) as error:
            print(f"Could not delete account listing {account_id}: {error}", flush=True)
            self.send_json(500, {"error": "Iklan tidak dapat dipadam."})
            return
        self.send_json(200, {"deleted": True})

    def read_body(self) -> bytes:
        raw_length = self.headers.get("Content-Length", "")
        try:
            length = int(raw_length)
        except ValueError:
            raise ValueError("Panjang permintaan tidak sah.") from None
        if length < 0 or length > MAX_BODY_BYTES:
            raise ValueError("Permintaan terlalu besar.")
        return self.rfile.read(length)

    def handle_create_order(self) -> None:
        if not check_rate_limit(self.client_address[0]):
            self.send_json(429, {"error": "Terlalu banyak cubaan. Sila tunggu sebentar."})
            return
        config = settings()
        if not config["checkout_ready"]:
            self.send_json(503, {"error": "Checkout online belum tersedia. Sila hubungi kami melalui WhatsApp."})
            return
        try:
            if self.headers.get_content_type() != "application/json":
                raise ValueError("Format permintaan tidak disokong.")
            payload = json.loads(self.read_body().decode("utf-8"))
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
            self.send_json(400, {"error": str(error) or "Maklumat pesanan tidak sah."})
            return

        details, error = validate_order_input(payload)
        if error:
            self.send_json(400, {"error": error})
            return
        kind = details["kind"] if details["kind"] == "account" else "diamond"
        item = details["account"] if kind == "account" else details["package"]
        item_price = item["price"]
        amount_sen = item["amount_sen"] if kind == "account" else round(item_price * 100)
        order_id = uuid.uuid4().hex
        reference = f"ZR-{datetime.now().strftime('%y%m%d')}-{secrets.token_hex(3).upper()}"
        order = {
            "id": order_id,
            "reference": reference,
            "access_token": secrets.token_urlsafe(32),
            "status": "pending",
            "created_at": now_iso(),
            "paid_at": None,
            "bill_id": None,
            "kind": kind,
            "item_id": item["id"],
            "item_name": item["title"] if kind == "account" else item["diamonds"],
            "item_description": item.get("description", ""),
            "amount_sen": amount_sen,
            "package": {
                "id": item["id"],
                "diamonds": item["title"] if kind == "account" else item["diamonds"],
                "price": item_price,
                "amount_sen": amount_sen,
            },
            "name": details["name"],
            "email": details["email"],
            "phone": details["phone"],
            "delivery": {"email": "pending", "whatsapp": "pending"},
        }
        if kind == "diamond":
            order["player_id"] = details["player_id"]
            order["zone_id"] = details["zone_id"]
        else:
            order["account_id"] = item["id"]
            order["account_rank"] = item["rank"]
            order["account_skins"] = item["skins"]
        try:
            with _store_lock:
                if kind == "account":
                    accounts = read_accounts()
                    if clear_expired_reservations(accounts):
                        write_accounts(accounts)
                    account = next((entry for entry in accounts if entry["id"] == item["id"]), None)
                    if account is None or account["status"] != "available" or account.get("reserved_order_id"):
                        self.send_json(409, {"error": "Akaun ini baru sahaja ditempah oleh pelanggan lain."})
                        return
                    account["reserved_order_id"] = order_id
                    account["reserved_until"] = time.time() + 30 * 24 * 60 * 60
                    account["updated_at"] = now_iso()
                    write_accounts(accounts)
                save_order(order)
            payment_url = create_bill(order, config)
            save_order(order)
        except (OSError, ValueError, RuntimeError) as exception:
            order["status"] = "payment_setup_failed"
            try:
                if kind == "account":
                    with _store_lock:
                        accounts = read_accounts()
                        account = next((entry for entry in accounts if entry["id"] == order["account_id"]), None)
                        if account and account.get("reserved_order_id") == order_id:
                            account["reserved_order_id"] = None
                            account["reserved_until"] = None
                            write_accounts(accounts)
                save_order(order)
            except (OSError, ValueError):
                pass
            print(f"Could not create Billplz bill for {reference}: {exception}", flush=True)
            self.send_json(502, {"error": "Pautan bayaran tidak dapat disediakan. Tiada bayaran dibuat; sila cuba lagi."})
            return
        self.send_json(201, {
            "orderId": order_id,
            "accessToken": order["access_token"],
            "checkoutUrl": payment_url,
        })

    def handle_billplz_callback(self) -> None:
        config = settings()
        if not config["billplz_signature_key"]:
            self.send_json(503, {"error": "Callback belum dikonfigurasi."})
            return
        try:
            if self.headers.get_content_type() != "application/x-www-form-urlencoded":
                raise ValueError("Format callback tidak sah.")
            pairs = parse_qsl(self.read_body().decode("utf-8"), keep_blank_values=True, strict_parsing=True)
            if len({key for key, _ in pairs}) != len(pairs):
                raise ValueError("Parameter callback berulang.")
            params = dict(pairs)
        except (ValueError, UnicodeDecodeError) as error:
            self.send_json(400, {"error": str(error)})
            return
        if not verify_billplz_signature(params, str(config["billplz_signature_key"])):
            self.send_json(401, {"error": "Tandatangan callback tidak sah."})
            return
        if params.get("paid", "").lower() != "true":
            self.send_json(200, {"received": True})
            return
        reference = params.get("reference_1", "")
        amount = params.get("amount", "")
        bill_id = params.get("id", "")
        paid_amount = params.get("paid_amount", amount)
        if (
            not reference
            or not bill_id
            or not re.fullmatch(r"\d+", amount)
            or not re.fullmatch(r"\d+", paid_amount)
        ):
            self.send_json(400, {"error": "Maklumat bayaran tidak lengkap."})
            return
        with delivery_lock(reference):
            with _store_lock:
                orders = read_orders()
                order = next((item for item in orders.values() if item["reference"] == reference), None)
            if order is None:
                self.send_json(404, {"error": "Pesanan tidak ditemui."})
                return
            if (
                params.get("collection_id") != config["billplz_collection_id"]
                or int(amount) != order["amount_sen"]
                or int(paid_amount) != order["amount_sen"]
                or (order.get("bill_id") and order["bill_id"] != bill_id)
            ):
                self.send_json(400, {"error": "Maklumat bayaran tidak sepadan dengan pesanan."})
                return
            if order["status"] == "payment_setup_failed":
                self.send_json(409, {"error": "Pesanan ini tidak mempunyai pautan bayaran yang sah."})
                return
            if order["kind"] == "account":
                with _store_lock:
                    accounts = read_accounts()
                    account = next((entry for entry in accounts if entry["id"] == order["account_id"]), None)
                    if account is None or (
                        account["status"] == "sold" and account.get("sold_order_id") != order["id"]
                    ) or (
                        account.get("reserved_order_id") != order["id"]
                        and account.get("sold_order_id") != order["id"]
                    ):
                        self.send_json(409, {"error": "Status tempahan akaun tidak sepadan."})
                        return
                    if account["status"] != "sold":
                        account["status"] = "sold"
                        account["sold_order_id"] = order["id"]
                        account["reserved_order_id"] = None
                        account["reserved_until"] = None
                        account["updated_at"] = now_iso()
                        write_accounts(accounts)
            order["bill_id"] = bill_id
            order["status"] = "paid"
            order["paid_at"] = order["paid_at"] or params.get("paid_at") or now_iso()
            save_order(order)
            delivery_errors = deliver_paid_notifications(order, config)
            if delivery_errors:
                self.send_json(503, {"error": "Bayaran diterima; penghantaran resit/notifikasi akan dicuba semula."})
                return
            self.send_json(200, {"received": True})

    def handle_order_status(self, order_id: str, query: str) -> None:
        if not re.fullmatch(r"[a-f0-9]{32}", order_id):
            self.send_json(404, {"error": "Pesanan tidak ditemui."})
            return
        params = dict(parse_qsl(query, keep_blank_values=True))
        access_token = params.get("access", "")
        if len(access_token) < 32:
            self.send_json(404, {"error": "Pesanan tidak ditemui."})
            return
        order = get_order(order_id)
        if order is None or not hmac.compare_digest(order["access_token"], access_token):
            self.send_json(404, {"error": "Pesanan tidak ditemui."})
            return
        response = {"status": order["status"]}
        if order["status"] == "paid":
            response["order"] = {
                "reference": order["reference"],
                "paidAt": order["paid_at"],
                "kind": order["kind"],
                "itemName": order["item_name"],
                "itemDescription": order.get("item_description", ""),
                "amount": order["amount_sen"] / 100,
                "name": order["name"],
                "email": order["email"],
            }
            if order["kind"] == "diamond":
                response["order"]["playerId"] = order["player_id"]
                response["order"]["zoneId"] = order["zone_id"]
            else:
                response["order"]["rank"] = order["account_rank"]
                response["order"]["skins"] = order["account_skins"]
        self.send_json(200, response)

    def serve_static(self, request_path: str) -> None:
        relative = "index.html" if request_path in ("", "/") else request_path.lstrip("/")
        candidate = (PUBLIC / relative).resolve()
        if not candidate.is_relative_to(PUBLIC) or not candidate.is_file():
            self.send_json(404, {"error": "Halaman tidak ditemui."})
            return
        content_types = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".webp": "image/webp",
        }
        content = candidate.read_bytes()
        self.send_response(200)
        self.security_headers()
        self.send_header("Content-Type", content_types.get(candidate.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache" if candidate.suffix in (".html", ".json") else "public, max-age=3600")
        self.end_headers()
        self.wfile.write(content)


def main() -> None:
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), StoreHandler)
    print(f"{STORE_NAME} is running at http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server.", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
