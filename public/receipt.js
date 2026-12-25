const card = document.querySelector("#receipt-card");
const params = new URLSearchParams(window.location.search);
const orderId = params.get("id");
const accessToken = params.get("access");

document.querySelector("#year").textContent = new Date().getFullYear();

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
}

function money(value) {
  return new Intl.NumberFormat("ms-MY", { style: "currency", currency: "MYR" }).format(value);
}

function showMessage(title, message, success = false) {
  card.innerHTML = `<div class="receipt-result ${success ? "success" : ""}">
    <span class="receipt-status-icon">${success ? "✓" : "!"}</span>
    <div class="section-kicker"><span></span> RESIT DIGITAL</div>
    <h1>${escapeHtml(title)}</h1><p>${escapeHtml(message)}</p>
  </div>`;
}

card.addEventListener("click", (event) => {
  if (event.target.closest("#receipt-print")) window.print();
});

async function loadReceipt() {
  if (!orderId || !accessToken) {
    showMessage("Pautan resit tidak lengkap", "Buka pautan resit penuh yang dihantar ke e-mel anda.");
    return;
  }

  try {
    const response = await fetch(`/api/orders/${encodeURIComponent(orderId)}?access=${encodeURIComponent(accessToken)}`);
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Resit tidak dapat dimuatkan.");
    if (payload.status !== "paid") {
      showMessage("Bayaran sedang disahkan", "Resit akan tersedia selepas Billplz mengesahkan pembayaran. Cuba segarkan halaman sebentar lagi.");
      return;
    }

    const order = payload.order;
    const accountOrder = order.kind === "account";
    const itemDetails = accountOrder
      ? `Rank ${escapeHtml(order.rank || "—")} · ${Number(order.skins) || 0} skin`
      : `ID ${escapeHtml(order.playerId)} (${escapeHtml(order.zoneId)})`;
    const deliveryCopy = accountOrder
      ? "ZR'S STORE akan menghubungi anda untuk urusan serahan akaun. Jangan kongsi kata laluan melalui e-mel."
      : "Resit ini turut dihantar ke e-mel anda.";
    card.innerHTML = `<div class="receipt-heading">
      <span class="receipt-status-icon">✓</span>
      <div><div class="section-kicker"><span></span> BAYARAN BERJAYA</div><h1>Terima kasih, ${escapeHtml(order.name)}.</h1><p>Pesanan anda telah disahkan. ${deliveryCopy}</p></div>
    </div>
    <div class="receipt-divider"></div>
    <div class="receipt-meta"><span>NOMBOR PESANAN</span><b>${escapeHtml(order.reference)}</b><span>TARIKH</span><b>${escapeHtml(new Date(order.paidAt).toLocaleString("ms-MY", { dateStyle: "long", timeStyle: "short" }))}</b></div>
    <div class="receipt-product"><div><b>${escapeHtml(order.itemName)}</b><small>Mobile Legends · ${itemDetails}</small></div><strong>${money(order.amount)}</strong></div>
    <div class="receipt-total"><span>JUMLAH DIBAYAR</span><b>${money(order.amount)}</b></div>
    <div class="receipt-email-note"><span>✉</span> Resit dihantar ke <b>${escapeHtml(order.email)}</b></div>
    <button class="button button-primary receipt-print" id="receipt-print" type="button">Cetak resit <span aria-hidden="true">↗</span></button>`;
  } catch (error) {
    showMessage("Resit tidak dapat dimuatkan", error.message);
  }
}

loadReceipt();
