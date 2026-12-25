const grid = document.querySelector("#package-grid");
const searchInput = document.querySelector("#package-search");
const modal = document.querySelector("#checkout-modal");
const form = document.querySelector("#checkout-form");
const submitButton = document.querySelector("#checkout-submit");
const formError = document.querySelector("#form-error");
const toast = document.querySelector("#toast");
const accountGrid = document.querySelector("#account-grid");
const state = {
  packages: [], accounts: [], adminAccounts: [], filter: "all", search: "",
  selected: null, checkoutReady: false, adminEnabled: false, isAdmin: false,
  editingAccountId: null, accountImage: "", toastTimer: null,
};

document.querySelector("#year").textContent = new Date().getFullYear();

function money(value) {
  return new Intl.NumberFormat("ms-MY", { style: "currency", currency: "MYR" }).format(value);
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
}

function packageIcon(item) {
  return item.id === "weekly-pass"
    ? '<span class="package-symbol pass-symbol">W</span>'
    : '<span class="package-symbol"><i></i><i></i><i></i></span>';
}

function renderPackages() {
  const visible = state.packages.filter((item) => {
    const isPass = item.id === "weekly-pass";
    const categoryMatch = state.filter === "all" || (state.filter === "pass" ? isPass : !isPass);
    const searchMatch = `${item.diamonds} ${item.id}`.toLowerCase().includes(state.search);
    return categoryMatch && searchMatch;
  });

  document.querySelector("#package-count").textContent = visible.length;
  if (!visible.length) {
    grid.innerHTML = '<div class="empty-state">Tiada pakej dijumpai. Cuba carian lain.</div>';
    return;
  }

  grid.innerHTML = visible.map((item, index) => {
    const label = item.label ? `<span class="package-tag ${item.label === "Popular" ? "tag-popular" : ""}">${item.label}</span>` : "";
    const title = item.id === "weekly-pass" ? "Weekly Diamond Pass" : `${item.diamonds} <small>Diamond</small>`;
    return `<button class="package-card ${item.id === "weekly-pass" ? "pass-card" : ""}" type="button" data-package="${item.id}">
      ${label}<span class="package-card-top">${packageIcon(item)}<span class="package-arrow">↗</span></span>
      <span class="package-title">${title}</span><span class="package-bottom"><b>${money(item.price)}</b><small>${item.id === "weekly-pass" ? "7 hari" : "Top up segera"}</small></span>
    </button>`;
  }).join("");

  grid.querySelectorAll("[data-package]").forEach((button) => {
    button.addEventListener("click", () => {
      const item = state.packages.find((candidate) => candidate.id === button.dataset.package);
      if (item) openCheckout({ ...item, kind: "diamond" });
    });
  });
}

function renderAccounts() {
  const accounts = state.accounts;
  if (!accounts.length) {
    accountGrid.innerHTML = '<div class="account-empty"><span class="empty-rune">◇</span><b>Belum ada akaun disenaraikan</b><span>Pemilik boleh tambah akaun melalui “Urus iklan”.</span></div>';
  } else {
    accountGrid.innerHTML = accounts.map((account, index) => {
      const unavailable = account.status === "sold" || account.reserved;
      const needsPrice = account.price == null;
      const stateBadge = account.status === "sold"
        ? '<span class="account-state sold-state">TERJUAL</span>'
        : account.reserved
          ? '<span class="account-state reserved-state">SEDANG DITEMPAH</span>'
          : needsPrice
            ? '<span class="account-state price-state">HARGA BELUM DITETAPKAN</span>'
            : '<span class="account-state available-state">SEDIA</span>';
      const priceLabel = needsPrice
        ? '<strong class="account-price-pending">Tanya harga</strong>'
        : `<strong>${money(account.price)}</strong>`;
      const inquiryUrl = `https://wa.me/601158545452?text=${encodeURIComponent(`Salam, saya berminat dengan ${account.title}. Boleh beritahu harga?`)}`;
      const orderAction = !unavailable && needsPrice
        ? `<a class="button account-buy-button" href="${inquiryUrl}" target="_blank" rel="noreferrer">Tanya harga di WhatsApp <span aria-hidden="true">↗</span></a>`
        : `<button class="button account-buy-button" type="button" data-buy-account="${account.id}" ${unavailable ? "disabled" : ""}>${unavailable ? (account.status === "sold" ? "Akaun terjual" : "Dalam tempahan") : "Beli akaun"} <span aria-hidden="true">↗</span></button>`;
      const adminTools = state.isAdmin
        ? `<div class="account-admin-tools"><button type="button" data-edit-account="${account.id}">Edit</button><button type="button" data-toggle-account="${account.id}" ${account.reserved ? "disabled" : ""}>${account.status === "sold" ? "Aktifkan" : "Tandakan terjual"}</button><button type="button" data-delete-account="${account.id}" ${account.reserved ? "disabled" : ""}>Padam</button></div>`
        : "";
      return `<article class="account-card" style="--account-index:${index}">
        <div class="account-card-art ${account.image ? "has-image" : ""}">${account.image
          ? `<img class="account-card-image" src="${escapeHtml(account.image)}" alt="${escapeHtml(account.title)}">`
          : '<div class="account-art-orbit"></div><span class="account-art-mark">◇</span><span class="account-art-label">MLBB · ACCOUNT</span>'}${stateBadge}</div>
        <div class="account-card-body">
          <div class="account-card-title"><h3>${escapeHtml(account.title)}</h3>${priceLabel}</div>
          <p class="account-description">${escapeHtml(account.description)}</p>
          <div class="account-stats"><span><small>RANK</small><b>${escapeHtml(account.rank || "—")}</b></span><span><small>SKIN</small><b>${Number(account.skins) || 0}</b></span></div>
          ${orderAction}
          ${adminTools}
        </div>
      </article>`;
    }).join("");
  }

  renderAdminList();
  accountGrid.querySelectorAll("[data-buy-account]").forEach((button) => button.addEventListener("click", () => {
    const account = state.accounts.find((item) => item.id === button.dataset.buyAccount);
    if (account && account.status === "available" && !account.reserved) {
      openCheckout({ ...account, kind: "account" });
    }
  }));
  accountGrid.querySelectorAll("[data-edit-account]").forEach((button) => button.addEventListener("click", () => {
    const account = state.accounts.find((item) => item.id === button.dataset.editAccount);
    if (account) editAccount(account);
  }));
  accountGrid.querySelectorAll("[data-toggle-account]").forEach((button) => button.addEventListener("click", () => {
    const account = state.accounts.find((item) => item.id === button.dataset.toggleAccount);
    if (account) updateAccount(account, { status: account.status === "sold" ? "available" : "sold" });
  }));
  accountGrid.querySelectorAll("[data-delete-account]").forEach((button) => button.addEventListener("click", () => {
    const account = state.accounts.find((item) => item.id === button.dataset.deleteAccount);
    if (account) deleteAccount(account);
  }));
}

function renderAdminList() {
  const list = document.querySelector("#admin-list");
  if (!state.isAdmin || !list) return;
  list.innerHTML = state.accounts.length
    ? `<h4>Senarai iklan · ${state.accounts.length}</h4>${state.accounts.map((account) => `<div class="admin-list-row"><span><b>${escapeHtml(account.title)}</b><small>${account.price == null ? "Harga belum ditetapkan" : money(account.price)} · ${account.status === "sold" ? "Terjual" : account.reserved ? "Dalam tempahan" : "Aktif"}</small></span><button type="button" data-edit-account="${account.id}">Edit</button></div>`).join("")}`
    : '<p class="admin-list-empty">Iklan anda akan muncul di sini.</p>';
  list.querySelectorAll("[data-edit-account]").forEach((button) => button.addEventListener("click", () => {
    const account = state.accounts.find((item) => item.id === button.dataset.editAccount);
    if (account) editAccount(account);
  }));
}

function setCheckoutState(config) {
  state.checkoutReady = Boolean(config.checkoutReady);
  state.adminEnabled = Boolean(config.accountAdminReady);
  const notice = document.querySelector("#service-notice");
  if (state.checkoutReady) {
    notice.textContent = "Checkout online sedia · Akaun dan Diamond boleh dibeli dengan selamat";
    document.querySelector("#payment-note").textContent = "Billplz · bayaran online selamat";
    document.querySelector("#payment-trust").textContent = "Diproses melalui Billplz";
    document.querySelector("#receipt-trust").textContent = "Resit dihantar ke e-mel";
  } else {
    notice.textContent = "Akaun MLBB dan top up Diamond · Checkout aktif selepas setup penyedia";
    document.querySelector("#payment-note").textContent = "Checkout aktif selepas setup";
    document.querySelector("#payment-trust").textContent = "Aktif selepas konfigurasi";
    document.querySelector("#receipt-trust").textContent = "E-mel selepas konfigurasi";
  }
}

function openCheckout(item) {
  state.selected = item;
  const isAccount = item.kind === "account";
  const itemName = isAccount ? item.title : (item.id === "weekly-pass" ? "Weekly Diamond Pass" : `${item.diamonds} Diamond`);
  form.reset();
  document.querySelector("#checkout-kicker").textContent = isAccount ? "TEMPAHAN AKAUN MLBB" : "TEMPAHAN TOP UP";
  document.querySelector("#checkout-title").textContent = isAccount ? "Maklumat pembeli" : "Maklumat pemain";
  document.querySelector(".modal-intro").textContent = isAccount
    ? "Isi maklumat untuk teruskan bayaran. Pemilik kedai akan hubungi anda bagi urusan serahan akaun."
    : "Pastikan semua maklumat betul sebelum ke halaman pembayaran.";
  document.querySelector("#selected-package").innerHTML = `<span>${isAccount ? '<span class="package-symbol pass-symbol">◇</span>' : packageIcon(item)}</span><span><b>${escapeHtml(itemName)}</b><small>${isAccount ? `Rank ${escapeHtml(item.rank || "—")} · ${Number(item.skins) || 0} skin` : "Mobile Legends"}</small></span><strong>${money(item.price)}</strong>`;
  const description = document.querySelector("#selected-description");
  description.hidden = !isAccount;
  description.textContent = isAccount ? item.description : "";
  document.querySelector("#diamond-player-fields").hidden = isAccount;
  document.querySelector("#player-id").required = !isAccount;
  document.querySelector("#zone-id").required = !isAccount;
  document.querySelector("#consent-copy").textContent = isAccount
    ? "Saya faham pihak kedai akan hubungi saya untuk urusan serahan akaun."
    : "Saya mengesahkan ID pemain adalah betul.";
  formError.hidden = true;
  formError.textContent = "";
  submitButton.disabled = !state.checkoutReady;
  submitButton.innerHTML = state.checkoutReady
    ? 'Teruskan ke bayaran <span aria-hidden="true">↗</span>'
    : 'Checkout belum tersedia <span aria-hidden="true">⌑</span>';
  modal.hidden = false;
  document.body.classList.add("modal-open");
  window.setTimeout(() => document.querySelector(isAccount ? "#player-name" : "#player-id").focus(), 40);
}

function closeCheckout() {
  modal.hidden = true;
  document.body.classList.remove("modal-open");
  state.selected = null;
}

function showToast(message) {
  toast.textContent = message;
  toast.classList.add("visible");
  window.clearTimeout(state.toastTimer);
  state.toastTimer = window.setTimeout(() => toast.classList.remove("visible"), 4200);
}

async function fetchConfig() {
  try {
    const response = await fetch("/api/config");
    if (!response.ok) return;
    setCheckoutState(await response.json());
  } catch {
    setCheckoutState({ checkoutReady: false });
  }
}

async function fetchPackages() {
  const response = await fetch("/packages.json");
  if (!response.ok) throw new Error("Katalog pakej tidak dapat dimuatkan.");
  state.packages = await response.json();
  renderPackages();
}

async function fetchAccounts() {
  const response = await fetch("/api/accounts");
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || "Senarai akaun tidak dapat dimuatkan.");
  state.accounts = payload.accounts;
  renderAccounts();
}

async function fetchAdminSession() {
  try {
    const response = await fetch("/api/admin/session");
    const payload = await response.json();
    state.adminEnabled = Boolean(payload.enabled);
    state.isAdmin = Boolean(payload.authenticated);
    document.querySelector("#admin-password").disabled = !state.adminEnabled;
    document.querySelector("#admin-login-form button").disabled = !state.adminEnabled;
    document.querySelector("#admin-login-error").hidden = state.adminEnabled;
    document.querySelector("#admin-login-error").textContent = state.adminEnabled
      ? ""
      : "Pemilik: tetapkan ADMIN_PASSWORD (min. 12 aksara) dalam .env untuk mengaktifkan panel.";
    if (state.isAdmin) {
      document.querySelector("#admin-login-box").hidden = true;
      document.querySelector("#admin-manager").hidden = false;
      await fetchAdminAccounts();
    } else {
      document.querySelector("#admin-login-box").hidden = false;
      document.querySelector("#admin-manager").hidden = true;
    }
    renderAccounts();
  } catch {
    state.adminEnabled = false;
  }
}

async function fetchAdminAccounts() {
  const response = await fetch("/api/admin/accounts");
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || "Senarai iklan pemilik tidak dapat dimuatkan.");
  state.accounts = payload.accounts.map((account) => ({ ...account, reserved: Boolean(account.reserved_order_id) }));
  renderAccounts();
}

function editAccount(account) {
  if (account.reserved) {
    showToast("Akaun sedang ditempah dan tidak boleh diedit buat sementara.");
    return;
  }
  state.editingAccountId = account.id;
  const form = document.querySelector("#account-editor-form");
  form.elements.title.value = account.title;
  form.elements.price.value = account.price == null ? "" : Number(account.price).toFixed(2);
  form.elements.rank.value = account.rank || "";
  form.elements.skins.value = Number(account.skins) || 0;
  form.elements.description.value = account.description;
  state.accountImage = account.image || "";
  showAccountImagePreview(state.accountImage);
  document.querySelector("#account-form-heading").textContent = "Edit iklan akaun";
  document.querySelector("#account-save-button").innerHTML = 'Simpan perubahan <span aria-hidden="true">↗</span>';
  document.querySelector("#account-cancel-edit").hidden = false;
  document.querySelector("#account-admin-panel").scrollIntoView({ behavior: "smooth", block: "start" });
  form.elements.title.focus();
}

function resetAccountEditor() {
  state.editingAccountId = null;
  state.accountImage = "";
  document.querySelector("#account-editor-form").reset();
  document.querySelector("#account-editor-form").elements.skins.value = 0;
  showAccountImagePreview("");
  document.querySelector("#account-form-heading").textContent = "Tambah iklan akaun";
  document.querySelector("#account-save-button").innerHTML = 'Simpan iklan <span aria-hidden="true">↗</span>';
  document.querySelector("#account-cancel-edit").hidden = true;
  document.querySelector("#admin-form-message").textContent = "";
}

async function updateAccount(account, changes) {
  const payload = {
    title: account.title,
    price: account.price,
    description: account.description,
    rank: account.rank || "",
    skins: account.skins || 0,
    image: account.image || "",
    status: changes.status || account.status,
    ...changes,
  };
  try {
    const response = await fetch(`/api/admin/accounts/${encodeURIComponent(account.id)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Iklan tidak dapat dikemas kini.");
    showToast("Iklan akaun berjaya dikemas kini.");
    await fetchAdminAccounts();
  } catch (error) {
    showToast(error.message);
  }
}

async function deleteAccount(account) {
  if (!window.confirm(`Padam iklan “${account.title}”? Tindakan ini tidak boleh dibatalkan.`)) return;
  try {
    const response = await fetch(`/api/admin/accounts/${encodeURIComponent(account.id)}`, { method: "DELETE" });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Iklan tidak dapat dipadam.");
    showToast("Iklan akaun telah dipadam.");
    await fetchAdminAccounts();
  } catch (error) {
    showToast(error.message);
  }
}

function showAccountImagePreview(image) {
  const preview = document.querySelector("#account-image-preview");
  preview.hidden = !image;
  if (image) document.querySelector("#account-image-preview-img").src = image;
  else document.querySelector("#account-image-preview-img").removeAttribute("src");
}

function readImageFile(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener("load", () => resolve(reader.result));
    reader.addEventListener("error", () => reject(new Error("Gambar tidak dapat dibaca.")));
    reader.readAsDataURL(file);
  });
}

document.querySelector("#account-admin-panel").hidden = true;
document.querySelector("#admin-toggle").addEventListener("click", () => {
  const panel = document.querySelector("#account-admin-panel");
  panel.hidden = !panel.hidden;
  if (!panel.hidden) {
    panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
    document.querySelector("#admin-password").focus();
  }
});

document.querySelector("#admin-login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const errorNode = document.querySelector("#admin-login-error");
  errorNode.hidden = true;
  const password = document.querySelector("#admin-password").value;
  try {
    const response = await fetch("/api/admin/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Log masuk gagal.");
    document.querySelector("#admin-password").value = "";
    state.isAdmin = true;
    document.querySelector("#admin-login-box").hidden = true;
    document.querySelector("#admin-manager").hidden = false;
    await fetchAdminAccounts();
  } catch (error) {
    errorNode.textContent = error.message;
    errorNode.hidden = false;
  }
});

document.querySelector("#admin-logout").addEventListener("click", async () => {
  try {
    await fetch("/api/admin/logout", { method: "POST" });
  } finally {
    state.isAdmin = false;
    await fetchAccounts();
    document.querySelector("#admin-manager").hidden = true;
    document.querySelector("#admin-login-box").hidden = false;
    document.querySelector("#account-admin-panel").hidden = true;
  }
});

document.querySelector("#account-editor-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const payload = Object.fromEntries(new FormData(form).entries());
  payload.skins = Number(payload.skins || 0);
  const imageFile = form.elements.image.files[0];
  const message = document.querySelector("#admin-form-message");
  const submit = document.querySelector("#account-save-button");
  submit.disabled = true;
  message.textContent = "Menyimpan…";
  try {
    payload.image = imageFile ? await readImageFile(imageFile) : state.accountImage;
    const editing = Boolean(state.editingAccountId);
    const response = await fetch(editing ? `/api/admin/accounts/${encodeURIComponent(state.editingAccountId)}` : "/api/admin/accounts", {
      method: editing ? "PATCH" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Iklan tidak dapat disimpan.");
    resetAccountEditor();
    message.textContent = "Iklan berjaya disimpan.";
    await fetchAdminAccounts();
  } catch (error) {
    message.textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});

document.querySelector("#account-cancel-edit").addEventListener("click", resetAccountEditor);
document.querySelector("#account-editor-form").elements.image.addEventListener("change", async (event) => {
  const file = event.currentTarget.files[0];
  if (!file) return;
  if (file.size > 2_000_000) {
    event.currentTarget.value = "";
    showToast("Saiz gambar mestilah tidak melebihi 2 MB.");
    return;
  }
  try {
    state.accountImage = await readImageFile(file);
    showAccountImagePreview(state.accountImage);
  } catch (error) {
    event.currentTarget.value = "";
    showToast(error.message);
  }
});
document.querySelector("#account-image-remove").addEventListener("click", () => {
  state.accountImage = "";
  document.querySelector("#account-editor-form").elements.image.value = "";
  showAccountImagePreview("");
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!state.selected || !state.checkoutReady) return;
  formError.hidden = true;
  submitButton.disabled = true;
  submitButton.innerHTML = '<span class="button-spinner"></span> Sedang sediakan bayaran…';
  const formData = new FormData(form);
  const payload = Object.fromEntries(formData.entries());
  payload.kind = state.selected.kind;
  if (state.selected.kind === "account") payload.accountId = state.selected.id;
  else payload.packageId = state.selected.id;

  try {
    const response = await fetch("/api/orders", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Pesanan tidak dapat diproses. Cuba lagi.");
    sessionStorage.setItem("zr-last-order", JSON.stringify({ id: result.orderId, access: result.accessToken }));
    window.location.assign(result.checkoutUrl);
  } catch (error) {
    formError.textContent = error.message;
    formError.hidden = false;
    submitButton.disabled = false;
    submitButton.innerHTML = 'Cuba semula <span aria-hidden="true">↗</span>';
  }
});

document.querySelectorAll(".filter-tab").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".filter-tab").forEach((tab) => tab.classList.remove("active"));
    button.classList.add("active");
    state.filter = button.dataset.filter;
    renderPackages();
  });
});

searchInput.addEventListener("input", () => {
  state.search = searchInput.value.trim().toLowerCase();
  renderPackages();
});

document.querySelector("#modal-close").addEventListener("click", closeCheckout);
modal.addEventListener("click", (event) => { if (event.target === modal) closeCheckout(); });
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !modal.hidden) closeCheckout();
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    searchInput.focus();
    document.querySelector("#packages").scrollIntoView({ behavior: "smooth" });
  }
});

document.querySelector("#menu-toggle").addEventListener("click", (event) => {
  const button = event.currentTarget;
  const opened = button.getAttribute("aria-expanded") === "true";
  button.setAttribute("aria-expanded", String(!opened));
  document.querySelector(".main-nav").classList.toggle("nav-open", !opened);
});
document.querySelectorAll(".main-nav a").forEach((link) => link.addEventListener("click", () => {
  document.querySelector(".main-nav").classList.remove("nav-open");
  document.querySelector("#menu-toggle").setAttribute("aria-expanded", "false");
}));

const paymentReturned = new URLSearchParams(window.location.search).get("payment") === "return";
if (paymentReturned) {
  const lastOrder = sessionStorage.getItem("zr-last-order");
  if (lastOrder) {
    try {
      const order = JSON.parse(lastOrder);
      window.setTimeout(async () => {
        try {
          const response = await fetch(`/api/orders/${encodeURIComponent(order.id)}?access=${encodeURIComponent(order.access)}`);
          const result = await response.json();
          showToast(result.status === "paid" ? "Bayaran disahkan. Resit telah dihantar ke e-mel anda." : "Bayaran sedang disahkan oleh penyedia. Resit akan dihantar selepas pengesahan.");
        } catch {
          showToast("Bayaran sedang disahkan. Sila semak e-mel untuk resit anda.");
        }
      }, 300);
      sessionStorage.removeItem("zr-last-order");
    } catch {
      showToast("Kembali dari halaman bayaran. Semakan pesanan akan dihantar melalui e-mel.");
    }
  } else {
    showToast("Kembali dari halaman bayaran. Semak e-mel untuk status pesanan anda.");
  }
  window.history.replaceState({}, "", "/");
}

fetchConfig();
fetchPackages().catch((error) => {
  grid.innerHTML = `<div class="empty-state">${error.message}</div>`;
});
fetchAccounts().catch((error) => {
  accountGrid.innerHTML = `<div class="account-empty">${escapeHtml(error.message)}</div>`;
});
fetchAdminSession();
