# ZR'S STORE

An original, responsive Mobile Legends top-up storefront. Its hero features hand-drawn SVG silhouettes of an arcane mage with a parasol and a shadow ninja with a blade—no copied official character artwork or assets.

## Run locally

Requires Python 3.10 or newer; the application uses only the Python standard library.

```bash
python3 server.py
```

Open <http://localhost:8000>. The storefront and catalogue work without credentials. Online checkout stays disabled until **all** payment and receipt integrations below are configured; the app never treats a browser redirect as proof of payment.

## Account listings and owner panel

The same storefront includes a separate Mobile Legends account marketplace alongside the Diamond catalogue. Account photos are not currently included in this public repository; listing cards use original abstract artwork until a private image host is selected. Prices were not supplied, so the ten listings show **Tanya harga** and link to WhatsApp instead of offering checkout. Set each price in **Urus iklan** to enable its checkout button. Set `ADMIN_PASSWORD` (at least 12 characters) in `.env` to enable the owner panel. After signing in, the owner can add listings, upload or remove a JPG/PNG/WebP photo (up to 2 MB), edit prices/descriptions, mark accounts sold/available, or remove them. Admin sessions expire after 8 hours; session cookies are HttpOnly and SameSite=Strict. The password is never sent to visitors except the private login request, and live listing edits stay in the private `data/` directory.

Do not put game passwords, recovery codes or other account login secrets in listing descriptions. After a paid account order, the owner arranges the handover directly with the buyer. A single pending Billplz checkout reserves that account to avoid double sale; failed Billplz setup releases the reservation, and unused checkout reservations expire after 30 days.

## Configure live checkout

Copy `.env.example` to `.env` and set:

1. **Billplz**: `BILLPLZ_API_KEY`, `BILLPLZ_X_SIGNATURE_KEY`, and `BILLPLZ_COLLECTION_ID`. Start with a Billplz sandbox account and set `BILLPLZ_SANDBOX=true`.
2. **Public HTTPS site URL**: `PUBLIC_BASE_URL`. The Render Blueprint sets this storefront's URL automatically; on other hosts, set it to the site's HTTPS origin. Billplz requires callback and redirect URLs to be publicly reachable on port 443. A local URL will not receive callbacks.
3. **Email receipts**: `RESEND_API_KEY` and a verified `RECEIPT_FROM_EMAIL`.
4. **WhatsApp owner alerts**: `WHATSAPP_WEBHOOK_URL` and, if required by your provider, `WHATSAPP_WEBHOOK_TOKEN`. Set `OWNER_WHATSAPP` to the destination number in international format.
5. **Owner listing manager**: set a unique `ADMIN_PASSWORD` with at least 12 characters.

Restart the server after changing environment settings. The online checkout is enabled only when every value is present. The `WHATSAPP_WEBHOOK_URL` is an outbound HTTP endpoint; this app sends a documented JSON event and an idempotency key, but does not assume which WhatsApp Business provider you use. Configure a provider-side adapter/automation to accept this payload and send it to the owner. Never put provider credentials in browser code.

Billplz sends its X-Signature callback to `/api/webhooks/billplz`. The server checks the HMAC signature, collection, bill reference and exact amount before recording a payment. The callback is the payment source of truth; customer redirects are not. For paid orders, a receipt email is sent through Resend and an owner alert is posted to the configured WhatsApp endpoint. Delivery is retried when Billplz retries a callback; the app sends idempotency keys to reduce duplicates.

## Deployment and operations

- **Free public demo (Render)**: push this repository to GitHub, sign in at Render, choose **New → Blueprint**, select this repository and branch, then deploy. `render.yaml` configures the free public HTTPS service in Singapore and a generated owner-panel password. Render assigns a public `https://...onrender.com` address after deployment; share that URL with visitors. The free service has no persistent disk, so account edits and orders may disappear when it restarts. Account screenshots are not included in this repository; listing photos can be uploaded later from the owner panel.
- Deploy the Python server behind HTTPS on a **single instance** and use persistent storage for `data/orders.json`. The included JSON store uses atomic file replacement and a process lock; it is intended for this small, single-instance shop. For multiple instances or higher order volume, replace it with a transactional shared database before scaling.
- Keep `.env` and `data/` private, encrypted at rest where possible, and backed up with access controls. `.env` is excluded from Git. Do not commit API keys or customer data.
- Configure Billplz's collection and X Signature key in its dashboard. Use separate sandbox and production credentials.
- An online receipt link contains a random access token. Customers should keep it private; anyone with the link can view that receipt.
- WhatsApp delivery depends on your provider-side endpoint/adapter accepting the event. Verify it and the Resend sender before taking real orders.

## Included catalogue

The prices and diamond quantities in `public/packages.json` match the shop's supplied reference. Edit that file to change the catalogue; the server uses the same data to calculate order totals.
