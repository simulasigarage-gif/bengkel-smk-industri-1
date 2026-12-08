const state = {
  isAdmin: false,
  admin: null,
  activeTab: "dashboard",
  inventory: [],
  assignments: [],
  submissions: [],
  submissionDetails: {},
  classRosterCache: {},
  gdriveCfg: null,
  contestRubrics: [],
  contestEntries: [],
  contestClassFilter: "",
};

const _debounceTimers = {};
function debouncedSearch(key, fn, delay = 250) {
  clearTimeout(_debounceTimers[key]);
  _debounceTimers[key] = setTimeout(() => fn(), delay);
}

async function compressImageFile(file, maxDim = 1280, quality = 0.78) {
  if (!file || !file.type || !file.type.startsWith("image/") || file.type === "image/svg+xml") {
    return file;
  }
  if (file.size <= 180 * 1024) {
    return file;
  }
  try {
    const imgUrl = URL.createObjectURL(file);
    const img = await new Promise((resolve, reject) => {
      const i = new Image();
      i.onload = () => resolve(i);
      i.onerror = reject;
      i.src = imgUrl;
    });
    URL.revokeObjectURL(imgUrl);

    let { width, height } = img;
    if (width > maxDim || height > maxDim) {
      const ratio = Math.min(maxDim / width, maxDim / height);
      width = Math.max(1, Math.round(width * ratio));
      height = Math.max(1, Math.round(height * ratio));
    }
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(img, 0, 0, width, height);

    const outMime = file.type === "image/png" && maxDim <= 400 ? "image/png" : "image/jpeg";
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, outMime, quality));
    if (!blob || blob.size >= file.size) return file;
    const baseName = (file.name || "foto").replace(/\.[^.]+$/, "");
    const ext = outMime === "image/png" ? "png" : "jpg";
    return new File([blob], `${baseName}.${ext}`, { type: outMime });
  } catch {
    return file;
  }
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function showToast(msg, isError = false) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.className = "toast" + (isError ? " error" : "");
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), 3500);
}

function sleepMs(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function api(url, options = {}) {
  const { staggerQueue = false, ...fetchOpts } = options;
  if (staggerQueue) {
    // Spread simultaneous classroom submissions across a short jitter window
    const jitterMs = 150 + Math.floor(Math.random() * 1100);
    await sleepMs(jitterMs);
  }

  const maxAttempts = 3;
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    try {
      const res = await fetch(url, fetchOpts);
      if ((res.status === 502 || res.status === 503 || res.status === 504 || res.status === 429) && attempt < maxAttempts) {
        await sleepMs(800 * attempt + Math.floor(Math.random() * 1200));
        continue;
      }
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.error || "Terjadi kesalahan pada server.");
      }
      return data;
    } catch (err) {
      const isNetworkErr = err instanceof TypeError;
      if (isNetworkErr && attempt < maxAttempts) {
        await sleepMs(800 * attempt + Math.floor(Math.random() * 1200));
        continue;
      }
      throw err;
    }
  }
}

function openModal(id) {
  document.getElementById(id).classList.remove("hidden");
}

function closeModal(id) {
  document.getElementById(id).classList.add("hidden");
}

function formatDateTime(isoStr) {
  if (!isoStr) return "-";
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return isoStr;
  return d.toLocaleString("id-ID", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function getDeadlineBadge(dueDateStr, allowLate) {
  const now = new Date();
  const due = new Date(dueDateStr);
  const diffMs = due - now;
  if (Number.isNaN(due.getTime())) {
    return { text: dueDateStr, cls: "badge", closed: false };
  }
  if (diffMs < 0) {
    return allowLate
      ? { text: "Lewat Jatuh Tempo (Masih Dibuka)", cls: "badge badge-amber", closed: false }
      : { text: "Jatuh Tempo Berakhir (Ditutup)", cls: "badge badge-red", closed: true };
  }
  const hours = Math.floor(diffMs / 3600000);
  const days = Math.floor(hours / 24);
  if (days >= 1) {
    return { text: `Aktif • Sisa ${days} hari ${hours % 24} jam`, cls: "badge badge-green", closed: false };
  }
  const mins = Math.floor((diffMs % 3600000) / 60000);
  return { text: `Segera Berakhir • ${hours}j ${mins}m lagi`, cls: "badge badge-amber", closed: false };
}

function updateClock() {
  const el = document.getElementById("serverClock");
  if (el) {
    el.textContent = new Date().toLocaleString("id-ID", {
      weekday: "short",
      day: "2-digit",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }
}

function applyAuthUI() {
  const roleBadge = document.getElementById("roleBadge");
  const btnLogin = document.getElementById("btnLoginModal");
  const btnLogout = document.getElementById("btnLogout");
  const studentNisBox = document.getElementById("studentNisBox");

  document.querySelectorAll(".admin-only").forEach((el) => {
    el.classList.toggle("hidden", !state.isAdmin);
  });
  document.querySelectorAll(".student-only").forEach((el) => {
    el.classList.toggle("hidden", state.isAdmin);
  });

  if (state.isAdmin) {
    roleBadge.textContent = `Admin: ${state.admin?.full_name || state.admin?.username}`;
    roleBadge.className = "role-pill role-admin";
    btnLogin.classList.add("hidden");
    btnLogout.classList.remove("hidden");
    studentNisBox.classList.add("hidden");
  } else {
    roleBadge.textContent = "Mode Siswa / Publik";
    roleBadge.className = "role-pill role-public";
    btnLogin.classList.remove("hidden");
    btnLogout.classList.add("hidden");
    studentNisBox.classList.remove("hidden");
  }
}

async function checkAuth() {
  const data = await api("/api/me");
  state.isAdmin = data.authenticated;
  state.admin = data.admin;
  applyAuthUI();
}

const ASSIGNMENT_VIEW_MAP = {
  "buat-tugas": "task-create",
  "tugas-aktif": "task-list",
  "pengumpulan-tugas": "task-subs",
};

function switchTab(tabName) {
  if (Object.prototype.hasOwnProperty.call(ASSIGNMENT_VIEW_MAP, tabName)) {
    state.activeTab = tabName;
    document.querySelectorAll(".nav-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === "tab-assignments");
    });
    const targetSub = ASSIGNMENT_VIEW_MAP[tabName];
    const subBtn = document.querySelector(`#tab-assignments .subtab[data-subtab="${targetSub}"]`);
    if (subBtn) switchSubtab("assignments", targetSub, subBtn);
    return;
  }
  state.activeTab = tabName;
  document.querySelectorAll(".nav-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tabName}`);
  });
  if (tabName === "dashboard") loadDashboard();
  if (tabName === "students") loadStudents();
  if (tabName === "sidang") loadSidangList();
  if (tabName === "contest") loadContest();
  if (tabName === "inventory") {
    const activeSub = document.querySelector("#tab-inventory .subtab.active")?.dataset.subtab || "inv-items";
    if (activeSub === "inv-loans") loadLoans();
    else if (activeSub === "inv-opname") loadStockOpnames();
    else loadInventory();
  }
  if (tabName === "documents") loadDocuments();
  if (tabName === "materials") loadMaterials();
  if (tabName === "assignments") {
    const activeSub = document.querySelector("#tab-assignments .subtab.active")?.dataset.subtab || "task-list";
    if (activeSub === "task-subs") {
      if (!state.assignments.length) loadAssignments();
      loadSubmissions();
    } else {
      loadAssignments();
    }
  }
}

function switchSubtab(section, targetId, btn) {
  const root = document.getElementById(`tab-${section}`);
  root.querySelectorAll(".subtab").forEach((b) => b.classList.remove("active"));
  btn.classList.add("active");
  root.querySelectorAll(".subtab-panel").forEach((p) => p.classList.remove("active"));
  document.getElementById(`sub-${targetId}`).classList.add("active");

  if (targetId === "inv-items") loadInventory();
  else if (targetId === "inv-loans") loadLoans();
  else if (targetId === "inv-opname") loadStockOpnames();
  else if (targetId === "task-create") {
    // nothing to load; create entry point
  }
  else if (targetId === "task-list") loadAssignments();
  else if (targetId === "task-subs") {
    if (!state.assignments.length) loadAssignments();
    loadSubmissions();
  }
}

function applyBrandingLogo(logoUrl) {
  const box = document.getElementById("brandLogoBox");
  if (!box) return;
  let logoSrc = logoUrl || "/static/logo.png?v=20261130";
  if (logoSrc && logoSrc.startsWith("http")) logoSrc = gdriveDirectUrl(logoSrc, "image");
  const currentImg = box.querySelector("img");
  if (currentImg && currentImg.getAttribute("src") === logoSrc) return;
  box.style.background = "transparent";
  box.style.padding = "0";
  box.style.width = "auto";
  box.style.height = "auto";
  box.innerHTML = `<img src="${escapeHtml(logoSrc)}" alt="Logo TbsmPride" width="126" height="76" decoding="async" style="height:76px;width:auto;max-width:170px;object-fit:contain;filter:drop-shadow(0 0 3px rgba(255,255,255,0.7))" />`;
}

async function loadBranding() {
  try {
    const res = await api("/api/branding");
    applyBrandingLogo(res.logo_url);
  } catch {
    // ignore
  }
}

async function uploadSchoolLogo(e) {
  const rawFile = e.target.files[0];
  if (!rawFile) return;
  const file = await compressImageFile(rawFile, 360, 0.85);
  const cfg = await ensureGdriveCfg();
  const fd = new FormData();
  let uploaded = false;
  if (cfg.enabled && cfg.webapp_url) {
    const gUrl = await uploadFileToGdrive(cfg.webapp_url, file, "Admin", "Logo");
    if (gUrl) { fd.append("gdrive_url", gUrl); uploaded = true; }
  }
  if (!uploaded) fd.append("logo", file);
  try {
    const res = await api("/api/branding/logo", { method: "POST", body: fd });
    showToast("Logo sekolah berhasil diperbarui!");
    applyBrandingLogo(res.logo_url);
  } catch (err) {
    showToast(err.message, true);
  } finally {
    e.target.value = "";
  }
}

// --- DASHBOARD & INFO PENTING ---
function renderAnnouncementsList(rows) {
  state.announcements = rows;
  const container = document.getElementById("announcementsList");
  if (!rows.length) {
    container.innerHTML = `<p class="muted">Belum ada info penting saat ini.</p>`;
    return;
  }
  container.innerHTML = rows
    .map((a) => {
      const badgeCls =
        a.priority === "Penting" ? "badge-red" : a.priority === "Peringatan" ? "badge-amber" : "badge-blue";
      let mediaSrc = a.media_path || "";
      if (mediaSrc && mediaSrc.startsWith("http") && a.media_type === "image") mediaSrc = gdriveDirectUrl(mediaSrc, "image");
      if (mediaSrc && mediaSrc.startsWith("http") && a.media_type === "video") mediaSrc = gdriveDirectUrl(mediaSrc, "video");
      let mediaHtml = "";
      if (mediaSrc && a.media_type === "image") {
        mediaHtml = `<div style="margin-top:8px"><img src="${escapeHtml(mediaSrc)}" alt="${escapeHtml(a.title)}" loading="lazy" decoding="async" style="max-width:100%;max-height:320px;border-radius:8px;border:1px solid var(--border)" /></div>`;
      } else if (mediaSrc && a.media_type === "video") {
        mediaHtml = `<div style="margin-top:8px"><video src="${escapeHtml(mediaSrc)}" controls preload="metadata" style="max-width:100%;max-height:340px;border-radius:8px;background:#000"></video></div>`;
      }
      return `
        <div class="upcoming-row" style="align-items:flex-start">
          <div style="flex:1">
            <div class="badges" style="margin-bottom:6px">
              <span class="badge ${badgeCls}">${escapeHtml(a.priority)}</span>
              <span class="badge">${formatDateTime(a.updated_at)}</span>
            </div>
            <strong>${escapeHtml(a.title)}</strong>
            <p class="muted" style="margin-top:4px;white-space:pre-line">${escapeHtml(a.content)}</p>
            ${mediaHtml}
          </div>
          <div class="btn-group admin-only ${state.isAdmin ? "" : "hidden"}">
            <button class="btn btn-sm btn-outline" onclick="openAnnouncementModalById(${a.id})">Edit</button>
            <button class="btn btn-sm btn-red" onclick="deleteAnnouncement(${a.id})">Hapus</button>
          </div>
        </div>
      `;
    })
    .join("");
}

async function loadAnnouncements() {
  const rows = await api("/api/announcements");
  renderAnnouncementsList(rows);
}

function openAnnouncementModalById(id) {
  const ann = (state.announcements || []).find((a) => a.id === id);
  if (ann) openAnnouncementModal(ann);
}

function openAnnouncementModal(ann = null) {
  document.getElementById("annId").value = ann ? ann.id : "";
  document.getElementById("announcementModalTitle").textContent = ann ? "Edit Info Penting" : "Tambah Info Penting";
  document.getElementById("annTitle").value = ann ? ann.title : "";
  document.getElementById("annPriority").value = ann ? ann.priority : "Penting";
  document.getElementById("annContent").value = ann ? ann.content : "";
  const mediaInput = document.getElementById("annMedia");
  if (mediaInput) mediaInput.value = "";
  openModal("announcementModal");
}

async function submitAnnouncement(e) {
  e.preventDefault();
  const id = document.getElementById("annId").value;
  const cfg = await ensureGdriveCfg();
  const fd = new FormData();
  fd.append("title", document.getElementById("annTitle").value);
  fd.append("priority", document.getElementById("annPriority").value);
  fd.append("content", document.getElementById("annContent").value);
  const rawMedia = document.getElementById("annMedia")?.files[0];
  if (rawMedia) {
    const mediaFile = rawMedia.type?.startsWith("image/") ? await compressImageFile(rawMedia, 1280, 0.8) : rawMedia;
    let uploaded = false;
    if (cfg.enabled && cfg.webapp_url) {
      const gUrl = await uploadFileToGdrive(cfg.webapp_url, mediaFile, "Admin", "Pengumuman");
      if (gUrl) {
        fd.append("gdrive_url", gUrl);
        fd.append("media_name", mediaFile.name);
        fd.append("media_type", mediaFile.type?.startsWith("image/") ? "image" : (mediaFile.type?.startsWith("video/") ? "video" : ""));
        uploaded = true;
      }
    }
    if (!uploaded) fd.append("media", mediaFile);
  }

  try {
    if (id) {
      await api(`/api/announcements/${id}`, { method: "PUT", body: fd });
      showToast("Info penting diperbarui.");
    } else {
      await api("/api/announcements", { method: "POST", body: fd });
      showToast("Info penting diterbitkan.");
    }
    closeModal("announcementModal");
    loadAnnouncements();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function deleteAnnouncement(id) {
  if (!confirm("Yakin ingin menghapus info penting ini?")) return;
  try {
    await api(`/api/announcements/${id}`, { method: "DELETE" });
    showToast("Info penting dihapus.");
    loadAnnouncements();
  } catch (err) {
    showToast(err.message, true);
  }
}

function renderDashboard(data) {
  const s = data.stats;
  document.getElementById("statsGrid").innerHTML = `
    <div class="stat-card">
      <div class="stat-label">Jenis Barang Bengkel</div>
      <div class="stat-value">${s.total_items}</div>
      <div class="stat-sub">Total stok: ${s.total_stock} unit • Perlu cek: ${s.damaged_items}</div>
    </div>
    <div class="stat-card amber">
      <div class="stat-label">Alat Sedang Dipinjam</div>
      <div class="stat-value">${s.active_loans}</div>
      <div class="stat-sub">Peminjaman praktik aktif</div>
    </div>
    <div class="stat-card green">
      <div class="stat-label">Dokumen Administrasi</div>
      <div class="stat-value">${s.total_docs}</div>
      <div class="stat-sub">SOP, Jadwal &amp; Arsip Bengkel</div>
    </div>
    <div class="stat-card ${s.active_tasks > 0 ? "" : "red"}">
      <div class="stat-label">Tugas Aktif</div>
      <div class="stat-value">${s.active_tasks} / ${s.total_tasks}</div>
      <div class="stat-sub">Total pengumpulan masuk: ${s.total_submissions}</div>
    </div>
  `;

  const list = document.getElementById("upcomingList");
  if (!data.upcoming_assignments.length) {
    list.innerHTML = `<p class="muted">Belum ada tugas yang dibuat.</p>`;
    return;
  }
  list.innerHTML = data.upcoming_assignments
    .map((a) => {
      const badge = getDeadlineBadge(a.due_date, true);
      return `
        <div class="upcoming-row">
          <div>
            <strong>${escapeHtml(a.title)}</strong>
            <div class="muted">${escapeHtml(a.subject)} • ${escapeHtml(a.class_name)}</div>
          </div>
          <div style="text-align:right">
            <span class="${badge.cls}">${badge.text}</span>
            <div class="muted" style="font-size:12px;margin-top:4px">Jatuh tempo: ${formatDateTime(a.due_date)}</div>
          </div>
        </div>
      `;
    })
    .join("");
}

async function loadDashboard() {
  const [, dashData] = await Promise.all([loadAnnouncements(), api("/api/dashboard")]);
  renderDashboard(dashData);
}

async function initBootstrap() {
  const data = await api("/api/bootstrap");
  state.isAdmin = Boolean(data.authenticated);
  state.admin = data.admin || null;
  applyAuthUI();
  applyBrandingLogo(data.logo_url);
  renderAnnouncementsList(data.announcements || []);
  renderDashboard(data);
}

// --- INVENTORY ---
async function loadInventory() {
  const q = encodeURIComponent(document.getElementById("invSearch").value.trim());
  const cat = encodeURIComponent(document.getElementById("invCategoryFilter").value);
  const rows = await api(`/api/inventory?q=${q}&category=${cat}`);
  state.inventory = rows;

  const tbody = document.getElementById("inventoryTableBody");
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="muted">Tidak ada data barang inventaris.</td></tr>`;
    return;
  }
  tbody.innerHTML = rows
    .map((item) => {
      const condCls =
        item.condition === "Baik"
          ? "badge-green"
          : item.condition === "Perlu Perbaikan"
          ? "badge-amber"
          : "badge-red";
      return `
        <tr>
          <td>
            <div><strong>${escapeHtml(item.name)}</strong></div>
            ${item.notes ? `<div class="muted" style="font-size:12px">${escapeHtml(item.notes)}</div>` : ""}
          </td>
          <td><span class="badge badge-blue">${escapeHtml(item.category)}</span></td>
          <td><strong>${item.quantity}</strong> ${escapeHtml(item.unit)}</td>
          <td><span class="badge ${condCls}">${escapeHtml(item.condition)}</span></td>
          <td>${escapeHtml(item.location || "-")}</td>
          <td class="admin-only ${state.isAdmin ? "" : "hidden"}">
            <div class="btn-group">
              <button class="btn btn-sm btn-outline" onclick='openInventoryModal(${JSON.stringify(item)})'>Edit</button>
              <button class="btn btn-sm btn-red" onclick="deleteInventory(${item.id})">Hapus</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

function openInventoryModal(item = null) {
  document.getElementById("invId").value = item ? item.id : "";
  document.getElementById("inventoryModalTitle").textContent = item ? "Edit Barang Inventaris" : "Tambah Barang Inventaris";
  document.getElementById("invName").value = item ? item.name : "";
  document.getElementById("invCategory").value = item ? item.category : "Alat Tangan";
  document.getElementById("invQty").value = item ? item.quantity : 1;
  document.getElementById("invUnit").value = item ? item.unit : "Unit";
  document.getElementById("invCondition").value = item ? item.condition : "Baik";
  document.getElementById("invLocation").value = item ? item.location : "";
  document.getElementById("invNotes").value = item ? item.notes : "";
  openModal("inventoryModal");
}

async function submitInventory(e) {
  e.preventDefault();
  const id = document.getElementById("invId").value;
  const payload = {
    name: document.getElementById("invName").value,
    category: document.getElementById("invCategory").value,
    quantity: Number(document.getElementById("invQty").value),
    unit: document.getElementById("invUnit").value,
    condition: document.getElementById("invCondition").value,
    location: document.getElementById("invLocation").value,
    notes: document.getElementById("invNotes").value,
  };
  try {
    if (id) {
      await api(`/api/inventory/${id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast("Barang inventaris diperbarui.");
    } else {
      await api("/api/inventory", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast("Barang inventaris ditambahkan.");
    }
    closeModal("inventoryModal");
    loadInventory();
    loadDashboard();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function deleteInventory(id) {
  if (!confirm("Yakin ingin menghapus barang ini dari inventaris?")) return;
  try {
    await api(`/api/inventory/${id}`, { method: "DELETE" });
    showToast("Barang dihapus.");
    loadInventory();
    loadDashboard();
  } catch (err) {
    showToast(err.message, true);
  }
}

// --- LOANS ---
async function loadLoans() {
  const rows = await api("/api/loans");
  const tbody = document.getElementById("loansTableBody");
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="muted">Belum ada catatan peminjaman alat.</td></tr>`;
    return;
  }
  tbody.innerHTML = rows
    .map((l) => {
      const isReturned = l.status === "Dikembalikan";
      return `
        <tr>
          <td><strong>${escapeHtml(l.borrower_name)}</strong></td>
          <td>${escapeHtml(l.borrower_class)}</td>
          <td>${escapeHtml(l.item_name)}</td>
          <td>${l.quantity} ${escapeHtml(l.item_unit)}</td>
          <td>${formatDateTime(l.loan_date)}</td>
          <td>
            <span class="badge ${isReturned ? "badge-green" : "badge-amber"}">${escapeHtml(l.status)}</span>
            ${l.return_date ? `<div class="muted" style="font-size:11.5px">Kembali: ${formatDateTime(l.return_date)}</div>` : ""}
          </td>
          <td class="admin-only ${state.isAdmin ? "" : "hidden"}">
            ${!isReturned ? `<button class="btn btn-sm btn-green" onclick="returnLoan(${l.id})">Tandai Kembali</button>` : "-"}
          </td>
        </tr>
      `;
    })
    .join("");
}

async function openLoanModal() {
  if (!state.inventory.length) {
    await loadInventory();
  }
  const select = document.getElementById("loanInventoryId");
  select.innerHTML = state.inventory
    .filter((i) => i.quantity > 0)
    .map((i) => `<option value="${i.id}">${escapeHtml(i.name)} (Stok: ${i.quantity})</option>`)
    .join("");
  document.getElementById("loanForm").reset();
  openModal("loanModal");
}

async function submitLoan(e) {
  e.preventDefault();
  try {
    await api("/api/loans", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        inventory_id: Number(document.getElementById("loanInventoryId").value),
        borrower_name: document.getElementById("loanBorrower").value,
        borrower_class: document.getElementById("loanClass").value,
        quantity: Number(document.getElementById("loanQty").value),
        notes: document.getElementById("loanNotes").value,
      }),
    });
    showToast("Peminjaman alat dicatat.");
    closeModal("loanModal");
    loadInventory();
    loadLoans();
    loadDashboard();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function returnLoan(id) {
  try {
    await api(`/api/loans/${id}/return`, { method: "PUT" });
    showToast("Alat ditandai sudah dikembalikan.");
    loadInventory();
    loadLoans();
    loadDashboard();
  } catch (err) {
    showToast(err.message, true);
  }
}

// --- DOCUMENTS ---
async function loadDocuments() {
  const q = encodeURIComponent(document.getElementById("docSearch").value.trim());
  const cat = encodeURIComponent(document.getElementById("docCategoryFilter").value);
  const rows = await api(`/api/documents?q=${q}&category=${cat}`);
  const grid = document.getElementById("documentsGrid");
  if (!rows.length) {
    grid.innerHTML = `<div class="card muted">Belum ada dokumen administrasi yang sesuai.</div>`;
    return;
  }
  grid.innerHTML = rows
    .map(
      (doc) => `
      <div class="item-card">
        <div>
          <div class="badges mb-12">
            <span class="badge badge-blue">${escapeHtml(doc.category)}</span>
            <span class="badge">${formatDateTime(doc.created_at)}</span>
          </div>
          <h3>${escapeHtml(doc.title)}</h3>
          <p class="muted" style="margin-top:6px">${escapeHtml(doc.description || "Dokumen arsip bengkel sekolah.")}</p>
        </div>
        <div class="btn-group">
          ${doc.file_path ? `<a class="btn btn-sm btn-primary" href="${escapeHtml(doc.file_path)}" target="_blank" download="${escapeHtml(doc.file_name || "")}">Unduh File</a>` : ""}
          ${doc.gdrive_url ? `<a class="btn btn-sm btn-outline" href="${escapeHtml(doc.gdrive_url)}" target="_blank" rel="noopener">Buka Google Drive</a>` : ""}
          <button class="btn btn-sm btn-red admin-only ${state.isAdmin ? "" : "hidden"}" onclick="deleteDocument(${doc.id})">Hapus</button>
        </div>
      </div>
    `
    )
    .join("");
}

function openDocumentModal() {
  document.getElementById("documentForm").reset();
  openModal("documentModal");
}

async function submitDocument(e) {
  e.preventDefault();
  const cfg = await ensureGdriveCfg();
  const fd = new FormData();
  fd.append("title", document.getElementById("docTitle").value);
  fd.append("category", document.getElementById("docCategory").value);
  fd.append("gdrive_url", document.getElementById("docGdrive").value);
  fd.append("description", document.getElementById("docDesc").value);
  const file = document.getElementById("docFile").files[0];
  if (file) {
    let uploaded = false;
    if (cfg.enabled && cfg.webapp_url) {
      const gUrl = await uploadFileToGdrive(cfg.webapp_url, file, "Admin", "Dokumen");
      if (gUrl) { fd.append("gdrive_url", gUrl); uploaded = true; }
    }
    if (!uploaded) fd.append("file", file);
  }

  try {
    await api("/api/documents", { method: "POST", body: fd });
    showToast("Dokumen administrasi tersimpan.");
    closeModal("documentModal");
    loadDocuments();
    loadMaterials();
    loadDashboard();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function deleteDocument(id) {
  if (!confirm("Yakin ingin menghapus dokumen ini?")) return;
  try {
    await api(`/api/documents/${id}`, { method: "DELETE" });
    showToast("Dokumen dihapus.");
    loadDocuments();
    loadMaterials();
    loadDashboard();
  } catch (err) {
    showToast(err.message, true);
  }
}

// --- MATERI BELAJAR (BAHAN AJAR) ---
async function loadMaterials() {
  const q = encodeURIComponent((document.getElementById("materialSearch")?.value || "").trim());
  const rows = await api(`/api/documents?category=${encodeURIComponent("Bahan Ajar")}&q=${q}`);
  const grid = document.getElementById("materialsGrid");
  if (!grid) return;
  if (!rows.length) {
    grid.innerHTML = `<div class="card muted">Belum ada materi belajar (Bahan Ajar) yang diunggah guru.</div>`;
    return;
  }
  grid.innerHTML = rows
    .map(
      (doc) => `
      <div class="item-card">
        <div>
          <div class="badges mb-12">
            <span class="badge badge-blue">Bahan Ajar</span>
            <span class="badge">${formatDateTime(doc.created_at)}</span>
          </div>
          <h3>${escapeHtml(doc.title)}</h3>
          <p class="muted" style="margin-top:6px">${escapeHtml(doc.description || "Materi pembelajaran bengkel SMK INDUSTRI NASIONAL 1.")}</p>
        </div>
        <div class="btn-group">
          ${doc.file_path ? `<a class="btn btn-sm btn-primary" href="${escapeHtml(doc.file_path)}" target="_blank" download="${escapeHtml(doc.file_name || "")}">Download Materi</a>` : ""}
          ${doc.gdrive_url ? `<a class="btn btn-sm btn-outline" href="${escapeHtml(doc.gdrive_url)}" target="_blank" rel="noopener">Buka Link Materi</a>` : ""}
          <button class="btn btn-sm btn-red admin-only ${state.isAdmin ? "" : "hidden"}" onclick="deleteDocument(${doc.id})">Hapus</button>
        </div>
      </div>
    `
    )
    .join("");
}

function openMaterialModal() {
  document.getElementById("documentForm").reset();
  document.getElementById("docCategory").value = "Bahan Ajar";
  openModal("documentModal");
}

// --- ASSIGNMENTS ---
async function loadAssignments() {
  const rows = await api("/api/assignments");
  state.assignments = rows;

  const filterSelect = document.getElementById("adminSubTaskFilter");
  filterSelect.innerHTML =
    `<option value="">Semua Tugas</option>` +
    rows.map((a) => `<option value="${a.id}">${escapeHtml(a.title)} (${escapeHtml(a.class_name)})</option>`).join("");

  const grid = document.getElementById("assignmentsGrid");
  if (!rows.length) {
    grid.innerHTML = `<div class="card muted">Belum ada tugas atau soal yang diberikan.</div>`;
    return;
  }

  grid.innerHTML = rows
    .map((a) => {
      const dl = getDeadlineBadge(a.due_date, a.allow_late);
      const typeLabel =
        a.task_type === "mcq"
          ? `Pilihan Ganda (${(a.questions || []).length} Soal)`
          : a.task_type === "essay"
          ? `Essay (${(a.questions || []).length} Soal)`
          : a.task_type === "notes"
          ? "Upload Catatan (Foto)"
          : "Upload / GDrive / GForm";
      const gradeLabel = a.grading_mode === "auto" ? "Koreksi Otomatis" : "Koreksi Manual";
      const actionText = dl.closed
        ? "Pengumpulan Ditutup"
        : a.task_type === "notes"
        ? "Upload Foto Catatan"
        : a.task_type === "upload"
        ? "Kumpulkan Tugas"
        : (state.isAdmin ? "Lihat Tugas" : "Mengerjakan Tugas");
      return `
        <div class="item-card">
          <div>
            <div class="badges mb-12">
              <span class="badge badge-blue">${escapeHtml(a.subject)}</span>
              <span class="badge">${escapeHtml(a.class_name)}</span>
              <span class="badge badge-amber">${typeLabel}</span>
              <span class="badge">${gradeLabel}</span>
              <span class="${dl.cls}">${dl.text}</span>
            </div>
            <h3>${escapeHtml(a.title)}</h3>
            <p class="muted" style="margin-top:6px">${escapeHtml(a.description || "-")}</p>
            <div class="muted" style="font-size:12.5px;margin-top:8px">
              <strong>Jatuh Tempo:</strong> ${formatDateTime(a.due_date)}
              • <strong>Pengumpulan:</strong> ${a.submission_count} siswa
            </div>
          </div>
          <div class="btn-group">
            ${a.gdrive_url ? `<a class="btn btn-sm btn-outline" href="${escapeHtml(a.gdrive_url)}" target="_blank" rel="noopener">Soal / Materi (GDrive)</a>` : ""}
            ${a.gform_url ? `<a class="btn btn-sm btn-outline" href="${escapeHtml(a.gform_url)}" target="_blank" rel="noopener">Buka Google Form</a>` : ""}
            ${a.file_path ? `<a class="btn btn-sm btn-outline" href="${escapeHtml(a.file_path)}" target="_blank">Unduh Lampiran</a>` : ""}
            <button class="btn btn-sm btn-amber" ${dl.closed ? "disabled" : ""} onclick="openSubmissionModal(${a.id})">
              ${actionText}
            </button>
            <button class="btn btn-sm btn-outline admin-only ${state.isAdmin ? "" : "hidden"}" onclick='openAssignmentModal(${JSON.stringify(a)})'>Edit</button>
            <button class="btn btn-sm btn-red admin-only ${state.isAdmin ? "" : "hidden"}" onclick="deleteAssignment(${a.id})">Hapus</button>
          </div>
        </div>
      `;
    })
    .join("");
}

let builderQuestions = [];

function getMaxQuestions() {
  return document.getElementById("taskType").value === "essay" ? 10 : 40;
}

function downloadQuestionTemplate(fmt) {
  const type = document.getElementById("taskType").value === "essay" ? "essay" : "mcq";
  window.open(`/api/assignments/template?type=${encodeURIComponent(type)}&format=${encodeURIComponent(fmt)}`, "_blank");
}

function onTaskTypeChange() {
  const type = document.getElementById("taskType").value;
  const sec = document.getElementById("questionBuilderSection");
  const isQuestionType = type === "mcq" || type === "essay";
  sec.classList.toggle("hidden", !isQuestionType);

  const descLabel = document.getElementById("taskDescLabel");
  const descInput = document.getElementById("taskDesc");
  if (descLabel && descInput) {
    if (type === "notes") {
      descLabel.textContent = "Materi yang Harus Dicatat Siswa *";
      descInput.placeholder = "Contoh: Catat materi Sistem Rem Tromol & Cakram hal. 12-18 pada buku catatan...";
      descInput.required = true;
      document.getElementById("taskGradingMode").value = "manual";
    } else {
      descLabel.textContent = "Instruksi / Deskripsi Tugas";
      descInput.placeholder = "Jelaskan langkah pengerjaan soal...";
      descInput.required = false;
    }
  }

  document.getElementById("questionBuilderTitle").textContent =
    type === "mcq" ? "Daftar Soal Pilihan Ganda (Maks. 40)" : "Daftar Soal Essay & Kunci Jawaban (Maks. 10)";
  const maxQ = getMaxQuestions();
  const countInput = document.getElementById("questionCountInput");
  if (countInput) {
    countInput.max = String(maxQ);
  }
  const hint = document.getElementById("questionLimitHint");
  if (hint) {
    hint.textContent = type === "essay" ? "Maksimal 10 butir soal Essay" : "Maksimal 40 butir soal Pilihan Ganda";
  }
  if (isQuestionType && builderQuestions.length === 0) {
    addQuestionRow();
  } else {
    if (builderQuestions.length > maxQ) {
      builderQuestions = builderQuestions.slice(0, maxQ);
    }
    renderQuestionsBuilder();
  }
}

function makeEmptyQuestion(type) {
  if (type === "mcq") {
    return { question: "", options: { A: "", B: "", C: "", D: "" }, correct: "A" };
  }
  return { question: "", answer_key: "" };
}

function applyQuestionCount() {
  collectQuestionsFromBuilder();
  const type = document.getElementById("taskType").value;
  const maxQ = getMaxQuestions();
  let target = parseInt(document.getElementById("questionCountInput").value || "1", 10);
  if (Number.isNaN(target) || target < 1) target = 1;
  if (target > maxQ) {
    target = maxQ;
    showToast(`Maksimal ${maxQ} butir soal untuk tipe ini.`, true);
  }
  document.getElementById("questionCountInput").value = target;
  while (builderQuestions.length < target) {
    builderQuestions.push(makeEmptyQuestion(type));
  }
  if (builderQuestions.length > target) {
    builderQuestions = builderQuestions.slice(0, target);
  }
  renderQuestionsBuilder();
}

function addQuestionRow() {
  collectQuestionsFromBuilder();
  const type = document.getElementById("taskType").value;
  const maxQ = getMaxQuestions();
  if (builderQuestions.length >= maxQ) {
    showToast(`Batas maksimal ${maxQ} butir soal sudah tercapai.`, true);
    return;
  }
  builderQuestions.push(makeEmptyQuestion(type));
  renderQuestionsBuilder();
}

function removeQuestionRow(idx) {
  collectQuestionsFromBuilder();
  builderQuestions.splice(idx, 1);
  renderQuestionsBuilder();
}

function collectQuestionsFromBuilder() {
  const type = document.getElementById("taskType").value;
  const rows = document.querySelectorAll("#questionsContainer .q-builder-item");
  const result = [];
  rows.forEach((row) => {
    const q = row.querySelector(".qb-question").value.trim();
    if (type === "mcq") {
      result.push({
        question: q,
        options: {
          A: row.querySelector(".qb-opt-a").value.trim(),
          B: row.querySelector(".qb-opt-b").value.trim(),
          C: row.querySelector(".qb-opt-c").value.trim(),
          D: row.querySelector(".qb-opt-d").value.trim(),
        },
        correct: row.querySelector(".qb-correct").value,
      });
    } else {
      result.push({
        question: q,
        answer_key: row.querySelector(".qb-key").value.trim(),
      });
    }
  });
  builderQuestions = result;
  return result;
}

async function importQuestionsFromFile(e) {
  const file = e.target.files[0];
  if (!file) return;
  const type = document.getElementById("taskType").value;
  const fd = new FormData();
  fd.append("file", file);
  fd.append("task_type", type);
  try {
    const res = await api("/api/assignments/import-questions", { method: "POST", body: fd });
    collectQuestionsFromBuilder();
    // Replace single empty starter row if user hasn't typed anything yet
    if (builderQuestions.length === 1 && !builderQuestions[0].question) {
      builderQuestions = res.questions;
    } else {
      builderQuestions = builderQuestions.concat(res.questions);
    }
    renderQuestionsBuilder();
    showToast(`Berhasil mengimpor ${res.count} soal dari file.`);
  } catch (err) {
    showToast(err.message, true);
  } finally {
    e.target.value = "";
  }
}

function applyListFormatToTextarea(btn, mode) {
  const wrapper = btn.closest(".form-group, .card");
  const ta = wrapper ? wrapper.querySelector("textarea") : null;
  if (!ta) return;
  const val = ta.value;
  const start = ta.selectionStart ?? val.length;
  const end = ta.selectionEnd ?? val.length;
  const selected = val.slice(start, end);

  if (selected.trim()) {
    const lines = selected.split(/\r?\n/);
    const formatted = lines
      .map((line, i) => {
        const clean = line.replace(/^\s*(?:\d+[\.\)]\s*|[•\-]\s*)/, "");
        return mode === "number" ? `${i + 1}. ${clean}` : `• ${clean}`;
      })
      .join("\n");
    ta.value = val.slice(0, start) + formatted + val.slice(end);
  } else {
    const prefix = val && !val.endsWith("\n") ? "\n" : "";
    const existingNums = val.match(/^\s*(\d+)[\.\)]/gm);
    const nextNum = existingNums ? existingNums.length + 1 : 1;
    const insert = mode === "number" ? `${prefix}${nextNum}. ` : `${prefix}• `;
    ta.value = val.slice(0, start) + insert + val.slice(end);
    const pos = start + insert.length;
    ta.focus();
    ta.setSelectionRange(pos, pos);
  }
}

function handleWordLikeEnter(e) {
  if (e.key !== "Enter") return;
  const ta = e.target;
  const pos = ta.selectionStart;
  const before = ta.value.slice(0, pos);
  const lineStart = before.lastIndexOf("\n") + 1;
  const currentLine = before.slice(lineStart);
  const numMatch = currentLine.match(/^(\s*)(\d+)([\.\)])\s+(.*)$/);
  const bulletMatch = currentLine.match(/^(\s*)([•\-])\s+(.*)$/);

  if (numMatch) {
    e.preventDefault();
    if (!numMatch[4].trim()) {
      ta.value = ta.value.slice(0, lineStart) + "\n" + ta.value.slice(pos);
      ta.setSelectionRange(lineStart + 1, lineStart + 1);
      return;
    }
    const next = `\n${numMatch[1]}${Number(numMatch[2]) + 1}${numMatch[3]} `;
    ta.value = before + next + ta.value.slice(pos);
    ta.setSelectionRange(pos + next.length, pos + next.length);
  } else if (bulletMatch) {
    e.preventDefault();
    if (!bulletMatch[3].trim()) {
      ta.value = ta.value.slice(0, lineStart) + "\n" + ta.value.slice(pos);
      ta.setSelectionRange(lineStart + 1, lineStart + 1);
      return;
    }
    const next = `\n${bulletMatch[1]}${bulletMatch[2]} `;
    ta.value = before + next + ta.value.slice(pos);
    ta.setSelectionRange(pos + next.length, pos + next.length);
  }
}

function renderQuestionsBuilder() {
  const type = document.getElementById("taskType").value;
  const container = document.getElementById("questionsContainer");
  const countInput = document.getElementById("questionCountInput");
  if (countInput && type !== "upload") {
    countInput.value = Math.max(1, builderQuestions.length);
  }
  if (type === "upload") {
    container.innerHTML = "";
    return;
  }
  const toolbarHtml = `
    <span class="btn-group" style="margin-left:auto">
      <button type="button" class="btn btn-sm btn-outline" style="padding:2px 8px;font-size:11.5px" onclick="applyListFormatToTextarea(this, 'number')">1. 2. 3.</button>
      <button type="button" class="btn btn-sm btn-outline" style="padding:2px 8px;font-size:11.5px" onclick="applyListFormatToTextarea(this, 'bullet')">• Bullet</button>
    </span>
  `;
  container.innerHTML = builderQuestions
    .map((q, idx) => {
      const no = idx + 1;
      if (type === "mcq") {
        const opts = q.options || { A: "", B: "", C: "", D: "" };
        return `
          <div class="card q-builder-item" style="padding:12px">
            <div class="card-header" style="margin-bottom:8px">
              <strong>No. ${no} (Pilihan Ganda)</strong>
              <button type="button" class="btn btn-sm btn-red" onclick="removeQuestionRow(${idx})">Hapus</button>
            </div>
            <div class="form-group">
              <div style="display:flex;align-items:center;gap:8px;margin-bottom:5px">
                <label style="margin:0">Pertanyaan No. ${no} *</label>
                ${toolbarHtml}
              </div>
              <textarea class="qb-question" rows="2" onkeydown="handleWordLikeEnter(event)" placeholder="Tulis pertanyaan nomor ${no}..." required>${escapeHtml(q.question || "")}</textarea>
            </div>
            <div class="form-row">
              <div class="form-group"><label>A.</label><input type="text" class="qb-opt-a" placeholder="Pilihan A" value="${escapeHtml(opts.A || "")}" required /></div>
              <div class="form-group"><label>B.</label><input type="text" class="qb-opt-b" placeholder="Pilihan B" value="${escapeHtml(opts.B || "")}" required /></div>
              <div class="form-group"><label>C.</label><input type="text" class="qb-opt-c" placeholder="Pilihan C" value="${escapeHtml(opts.C || "")}" required /></div>
              <div class="form-group"><label>D.</label><input type="text" class="qb-opt-d" placeholder="Pilihan D" value="${escapeHtml(opts.D || "")}" required /></div>
            </div>
            <div class="form-group" style="margin-bottom:0">
              <label>Jawaban yang Benar (No. ${no})</label>
              <select class="qb-correct">
                <option value="A" ${q.correct === "A" ? "selected" : ""}>A</option>
                <option value="B" ${q.correct === "B" ? "selected" : ""}>B</option>
                <option value="C" ${q.correct === "C" ? "selected" : ""}>C</option>
                <option value="D" ${q.correct === "D" ? "selected" : ""}>D</option>
              </select>
            </div>
          </div>
        `;
      }
      return `
        <div class="card q-builder-item" style="padding:12px">
          <div class="card-header" style="margin-bottom:8px">
            <strong>No. ${no} (Essay)</strong>
            <button type="button" class="btn btn-sm btn-red" onclick="removeQuestionRow(${idx})">Hapus</button>
          </div>
          <div class="form-group">
            <div style="display:flex;align-items:center;gap:8px;margin-bottom:5px">
              <label style="margin:0">Pertanyaan No. ${no} *</label>
              ${toolbarHtml}
            </div>
            <textarea class="qb-question" rows="2" onkeydown="handleWordLikeEnter(event)" placeholder="Tulis pertanyaan essay nomor ${no}..." required>${escapeHtml(q.question || "")}</textarea>
          </div>
          <div class="form-group" style="margin-bottom:0">
            <div style="display:flex;align-items:center;gap:8px;margin-bottom:5px">
              <label style="margin:0">Kunci / Indikator Jawaban Benar (No. ${no})</label>
              ${toolbarHtml}
            </div>
            <textarea class="qb-key" rows="2" onkeydown="handleWordLikeEnter(event)" placeholder="Tulis poin jawaban benar yang diharapkan...">${escapeHtml(q.answer_key || "")}</textarea>
          </div>
        </div>
      `;
    })
    .join("");
}

function openAssignmentModal(task = null) {
  document.getElementById("taskId").value = task ? task.id : "";
  document.getElementById("assignmentModalTitle").textContent = task ? "Edit Tugas / Soal" : "Buat Tugas / Soal Baru";
  document.getElementById("taskTitle").value = task ? task.title : "";
  document.getElementById("taskSubject").value = task ? task.subject : "";
  document.getElementById("taskClass").value = task ? task.class_name : "";
  document.getElementById("taskDesc").value = task ? task.description : "";
  document.getElementById("taskGdrive").value = task ? task.gdrive_url : "";
  document.getElementById("taskGform").value = task ? task.gform_url : "";
  document.getElementById("taskDueDate").value = task ? task.due_date.slice(0, 16) : "";
  document.getElementById("taskAllowLate").checked = task ? Boolean(task.allow_late) : true;
  document.getElementById("taskType").value = task ? (task.task_type || "upload") : "upload";
  document.getElementById("taskGradingMode").value = task ? (task.grading_mode || "manual") : "auto";
  builderQuestions = task && Array.isArray(task.questions) ? JSON.parse(JSON.stringify(task.questions)) : [];
  onTaskTypeChange();
  document.getElementById("taskFileGroup").classList.toggle("hidden", Boolean(task));
  openModal("assignmentModal");
}

async function submitAssignment(e) {
  e.preventDefault();
  const id = document.getElementById("taskId").value;
  const taskType = document.getElementById("taskType").value;
  const gradingMode = document.getElementById("taskGradingMode").value;
  const questions = (taskType === "mcq" || taskType === "essay") ? collectQuestionsFromBuilder() : [];
  try {
    if (id) {
      await api(`/api/assignments/${id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: document.getElementById("taskTitle").value,
          subject: document.getElementById("taskSubject").value,
          class_name: document.getElementById("taskClass").value,
          description: document.getElementById("taskDesc").value,
          gdrive_url: document.getElementById("taskGdrive").value,
          gform_url: document.getElementById("taskGform").value,
          due_date: document.getElementById("taskDueDate").value,
          allow_late: document.getElementById("taskAllowLate").checked,
          task_type: taskType,
          grading_mode: gradingMode,
          questions,
        }),
      });
      showToast("Tugas berhasil diperbarui.");
    } else {
      const fd = new FormData();
      fd.append("title", document.getElementById("taskTitle").value);
      fd.append("subject", document.getElementById("taskSubject").value);
      fd.append("class_name", document.getElementById("taskClass").value);
      fd.append("description", document.getElementById("taskDesc").value);
      fd.append("gdrive_url", document.getElementById("taskGdrive").value);
      fd.append("gform_url", document.getElementById("taskGform").value);
      fd.append("due_date", document.getElementById("taskDueDate").value);
      fd.append("allow_late", document.getElementById("taskAllowLate").checked ? "1" : "0");
      fd.append("task_type", taskType);
      fd.append("grading_mode", gradingMode);
      fd.append("questions_json", JSON.stringify(questions));
      const file = document.getElementById("taskFile").files[0];
      if (file) {
        const cfg = await ensureGdriveCfg();
        let uploaded = false;
        if (cfg.enabled && cfg.webapp_url) {
          const gUrl = await uploadFileToGdrive(cfg.webapp_url, file, "Admin", "Tugas");
          if (gUrl) { fd.append("gdrive_url", gUrl); uploaded = true; }
        }
        if (!uploaded) fd.append("file", file);
      }
      await api("/api/assignments", { method: "POST", body: fd });
      showToast("Tugas baru berhasil diterbitkan.");
    }
    closeModal("assignmentModal");
    loadAssignments();
    refreshStudentsIfVisible();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function deleteAssignment(id) {
  if (!confirm("Yakin ingin menghapus tugas ini beserta seluruh pengumpulannya?")) return;
  try {
    await api(`/api/assignments/${id}`, { method: "DELETE" });
    showToast("Tugas dihapus.");
    loadAssignments();
    refreshStudentsIfVisible();
  } catch (err) {
    showToast(err.message, true);
  }
}

// --- SUBMISSIONS ---
function openSubmissionModal(assignmentId) {
  const task = state.assignments.find((a) => a.id === assignmentId);
  if (!task) return;
  document.getElementById("submissionForm").reset();
  document.getElementById("subAssignmentId").value = assignmentId;

  // Kunci kelas sesuai kelas tugas supaya pengumpulan tidak masuk ke kelas lain.
  const classSelect = document.getElementById("subStudentClass");
  classSelect.disabled = false;
  const targetClassKey = String(task.class_name || "").toUpperCase().replace(/[^A-Z0-9]/g, "");
  const matchedOption = Array.from(classSelect.options).find(
    (opt) => opt.value && opt.value.toUpperCase().replace(/[^A-Z0-9]/g, "") === targetClassKey
  );
  if (matchedOption) {
    classSelect.value = matchedOption.value;
    classSelect.disabled = true;
    onSubClassChange();
  }

  document.getElementById("subTaskBanner").innerHTML = `
    <strong>${escapeHtml(task.title)}</strong><br/>
    <span>Jatuh Tempo: ${formatDateTime(task.due_date)} • Mode Koreksi: ${task.grading_mode === "auto" ? "Otomatis" : "Manual"}</span>
  `;

  const qCont = document.getElementById("subQuestionsContainer");
  const uploadBox = document.getElementById("subUploadFields");
  const qs = task.questions || [];

  if (task.task_type === "mcq" && qs.length) {
    qCont.classList.remove("hidden");
    uploadBox.classList.add("hidden");
    qCont.innerHTML = qs
      .map((q, idx) => {
        const opts = q.options || {};
        return `
          <div class="card" style="padding:12px">
            <strong>${idx + 1}. ${escapeHtml(q.question)}</strong>
            <div style="display:grid;gap:6px;margin-top:8px">
              ${["A", "B", "C", "D"]
                .map(
                  (opt) => `
                <label class="checkbox-label">
                  <input type="radio" name="sub_q_${idx}" value="${opt}" required />
                  <span><strong>${opt}.</strong> ${escapeHtml(opts[opt] || "")}</span>
                </label>
              `
                )
                .join("")}
            </div>
          </div>
        `;
      })
      .join("");
  } else if (task.task_type === "essay" && qs.length) {
    qCont.classList.remove("hidden");
    uploadBox.classList.add("hidden");
    qCont.innerHTML = qs
      .map(
        (q, idx) => `
      <div class="card" style="padding:12px">
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px">
          <label style="font-weight:700;margin:0">${idx + 1}. ${escapeHtml(q.question)}</label>
          <span class="btn-group" style="margin-left:auto">
            <button type="button" class="btn btn-sm btn-outline" style="padding:2px 8px;font-size:11.5px" onclick="applyListFormatToTextarea(this, 'number')">1. 2. 3.</button>
            <button type="button" class="btn btn-sm btn-outline" style="padding:2px 8px;font-size:11.5px" onclick="applyListFormatToTextarea(this, 'bullet')">• Bullet</button>
          </span>
        </div>
        <textarea class="sub-essay-ans" rows="3" onkeydown="handleWordLikeEnter(event)" required placeholder="Tulis jawaban Anda di sini..."></textarea>
      </div>
    `
      )
      .join("");
  } else {
    qCont.classList.add("hidden");
    qCont.innerHTML = "";
    uploadBox.classList.remove("hidden");
    const fileLabel = document.getElementById("subFileLabel");
    const fileInput = document.getElementById("subFile");
    const gformRow = document.getElementById("subGformRow");
    if (task.task_type === "notes") {
      document.getElementById("subTaskBanner").innerHTML += task.description
        ? `<div style="margin-top:6px;padding-top:6px;border-top:1px solid #bfdbfe"><strong>Materi yang Dicatat:</strong> ${escapeHtml(task.description)}</div>`
        : "";
      if (fileLabel) fileLabel.textContent = "Upload Foto Catatan (JPG / PNG / Kamera HP) *";
      if (fileInput) fileInput.setAttribute("accept", "image/*");
      if (gformRow) gformRow.classList.add("hidden");
    } else {
      if (fileLabel) fileLabel.textContent = "Upload File Hasil Tugas (PDF, Word, Foto, ZIP)";
      if (fileInput) fileInput.removeAttribute("accept");
      if (gformRow) gformRow.classList.remove("hidden");
    }
  }

  openModal("submissionModal");
}

async function submitStudentTask(e) {
  e.preventDefault();
  const assignmentId = Number(document.getElementById("subAssignmentId").value);
  const task = state.assignments.find((a) => a.id === assignmentId);
  const fd = new FormData();
  fd.append("assignment_id", assignmentId);
  fd.append("student_name", document.getElementById("subStudentName").value);
  fd.append("student_nis", document.getElementById("subStudentNis").value);
  fd.append("student_class", document.getElementById("subStudentClass").value);
  fd.append("gdrive_url", document.getElementById("subGdrive").value);
  fd.append("gform_confirmed", document.getElementById("subGformConfirmed").checked ? "1" : "0");
  fd.append("notes", document.getElementById("subNotes").value);
  const rawFile = document.getElementById("subFile").files[0];

  const answers = [];
  if (task && task.task_type === "mcq") {
    (task.questions || []).forEach((_, idx) => {
      const checked = document.querySelector(`input[name="sub_q_${idx}"]:checked`);
      answers.push(checked ? checked.value : "");
    });
  } else if (task && task.task_type === "essay") {
    document.querySelectorAll("#subQuestionsContainer .sub-essay-ans").forEach((el) => {
      answers.push(el.value.trim());
    });
  }
  fd.append("answers_json", JSON.stringify(answers));

  const submitBtn = e.target.querySelector('button[type="submit"]');
  const origText = submitBtn ? submitBtn.textContent : "Kirim Tugas";
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.textContent = "Mempersiapkan pengiriman...";
  }

  try {
    let uploadFile = rawFile;
    if (uploadFile && uploadFile.type?.startsWith("image/")) {
      uploadFile = await compressImageFile(uploadFile, 1280, 0.78);
    }

    // If Google Drive Web App is configured and student attached a file, upload directly to Teacher's Google Drive!
    let uploadedToGdrive = false;
    if (uploadFile) {
      try {
        if (!state.gdriveCfg) {
          state.gdriveCfg = await api("/api/settings/gdrive");
        }
        if (state.gdriveCfg.enabled && state.gdriveCfg.webapp_url) {
          if (submitBtn) submitBtn.textContent = "Mengunggah ke Google Drive...";
          const gUrl = await uploadFileToTeacherGdrive(
            state.gdriveCfg.webapp_url,
            uploadFile,
            document.getElementById("subStudentName").value,
            document.getElementById("subStudentClass").value
          );
          if (gUrl) {
            fd.set("gdrive_url", gUrl);
            uploadedToGdrive = true;
          }
        }
      } catch {
        // Fallback to normal server upload if GDrive script fails
      }
      if (!uploadedToGdrive) {
        fd.append("file", uploadFile);
      }
    }

    if (submitBtn) submitBtn.textContent = "Mengirim tugas...";
    const res = await api("/api/submissions", { method: "POST", body: fd, staggerQueue: true });
    if (res.score !== null && res.score !== undefined) {
      showToast(`Tugas terkirim! Nilai otomatis Anda: ${res.score}`);
    } else {
      showToast(res.is_late ? "Tugas terkirim (Status: Terlambat)." : "Tugas berhasil dikumpulkan tepat waktu!");
    }
    closeModal("submissionModal");
    loadAssignments();
    refreshStudentsIfVisible();
    if (state.isAdmin && document.getElementById("sub-task-subs")?.classList.contains("active")) {
      loadSubmissions();
    }
    if (res.score !== null && res.score !== undefined) {
      res.assignment_title = task ? task.title : "Tugas Bengkel";
      res.assignment_subject = task ? task.subject : "";
      openDetailGradeModal(res);
    }
  } catch (err) {
    showToast(err.message, true);
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.textContent = origText;
    }
  }
}

async function loadSubmissions() {
  const tbody = document.getElementById("submissionsTableBody");
  const nis = document.getElementById("nisLookupInput").value.trim();
  const taskId = document.getElementById("adminSubTaskFilter").value;
  const classFilter = document.getElementById("adminSubClassFilter").value;
  const summaryEl = document.getElementById("adminClassSummary");

  if (!state.isAdmin && !nis) {
    tbody.innerHTML = `<tr><td colspan="7" class="muted">Masukkan Nama atau NIS Anda di atas lalu klik "Cek Tugas Saya" untuk melihat status pengumpulan, rubrik penilaian, dan nilai.</td></tr>`;
    summaryEl.innerHTML = "";
    return;
  }

  let url = "/api/submissions?";
  if (state.isAdmin && taskId) url += `assignment_id=${encodeURIComponent(taskId)}&`;
  if (state.isAdmin && classFilter) url += `class_name=${encodeURIComponent(classFilter)}&`;
  if (!state.isAdmin && nis) url += `nis=${encodeURIComponent(nis)}`;

  try {
    const rows = await api(url);
    state.submissions = rows;
    if (state.isAdmin) {
      const classes = ["X TBSM 1", "X TBSM 2", "XI TBSM 1", "XI TBSM 2", "XII TBSM 1", "XII TBSM 2"];
      const counts = {};
      rows.forEach((r) => {
        counts[r.student_class] = (counts[r.student_class] || 0) + 1;
      });
      summaryEl.innerHTML = classes
        .map((c) => `<span class="badge ${classFilter === c ? "badge-blue" : ""}">${c}: ${counts[c] || 0}</span>`)
        .join("");
    }
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="muted">Belum ada data pengumpulan tugas.</td></tr>`;
      return;
    }
    tbody.innerHTML = rows
      .map((s) => {
        const links = [];
        if (s.file_path) links.push(`<a class="btn btn-sm btn-outline" href="${escapeHtml(s.file_path)}" target="_blank">File Tugas</a>`);
        if (s.gdrive_url) links.push(`<a class="btn btn-sm btn-outline" href="${escapeHtml(s.gdrive_url)}" target="_blank" rel="noopener">Link GDrive</a>`);
        if (s.gform_confirmed) links.push(`<span class="badge badge-blue">GForm Terisi</span>`);

        return `
          <tr>
            <td class="admin-only ${state.isAdmin ? "" : "hidden"}">
              <input type="checkbox" class="sub-select-cb" value="${s.id}" onchange="updateBulkDeleteBtn()" />
            </td>
            <td>
              <strong>${escapeHtml(s.student_name)}</strong>
              <div class="muted" style="font-size:12px">NIS: ${escapeHtml(s.student_nis)} • ${escapeHtml(s.student_class)}</div>
            </td>
            <td>${escapeHtml(s.assignment_title)}</td>
            <td><div class="btn-group">${links.join("") || "-"}</div></td>
            <td>${formatDateTime(s.submitted_at)}</td>
            <td><span class="badge ${s.is_late ? "badge-red" : "badge-green"}">${s.is_late ? "Terlambat" : "Tepat Waktu"}</span></td>
            <td>
              ${s.score !== null ? `<strong>Nilai: ${s.score}</strong>` : `<span class="muted">Belum dinilai</span>`}
              ${s.feedback ? `<div class="muted" style="font-size:12px">${escapeHtml(s.feedback)}</div>` : ""}
            </td>
            <td>
              <div class="btn-group">
                <button class="btn btn-sm btn-outline" onclick="openDetailGradeModalById(${s.id})">Detail / Unduh</button>
                <button class="btn btn-sm btn-primary admin-only ${state.isAdmin ? "" : "hidden"}" onclick="openGradeModalById(${s.id})">Beri Nilai</button>
                <button class="btn btn-sm btn-red admin-only ${state.isAdmin ? "" : "hidden"}" onclick="deleteSubmission(${s.id})">Hapus</button>
              </div>
            </td>
          </tr>
        `;
      })
      .join("");
    const selectAllEl = document.getElementById("selectAllSubs");
    if (selectAllEl) selectAllEl.checked = false;
    updateBulkDeleteBtn();
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="8" class="muted">${escapeHtml(err.message)}</td></tr>`;
  }
}

function toggleSelectAllSubs(master) {
  document.querySelectorAll(".sub-select-cb").forEach((cb) => {
    cb.checked = master.checked;
  });
  updateBulkDeleteBtn();
}

function updateBulkDeleteBtn() {
  const btn = document.getElementById("btnBulkDeleteSubs");
  if (!btn) return;
  const checkedCount = document.querySelectorAll(".sub-select-cb:checked").length;
  btn.textContent = `Hapus Terpilih (${checkedCount})`;
  btn.disabled = checkedCount === 0;
}

async function bulkDeleteSubmissions() {
  const ids = Array.from(document.querySelectorAll(".sub-select-cb:checked")).map((cb) => Number(cb.value));
  if (!ids.length) return;
  if (!confirm(`Yakin ingin menghapus ${ids.length} pengumpulan tugas siswa yang dipilih?`)) return;
  try {
    await api("/api/submissions/bulk-delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids }),
    });
    showToast(`${ids.length} tugas siswa berhasil dihapus.`);
    state.submissionDetails = {};
    loadSubmissions();
    loadAssignments();
    refreshStudentsIfVisible();
  } catch (err) {
    showToast(err.message, true);
  }
}

function openGradeModalById(subId) {
  const sub = state.submissions.find((s) => s.id === subId);
  if (sub) openGradeModal(sub);
}

async function openDetailGradeModalById(subId) {
  let sub = state.submissionDetails[subId];
  if (!sub) {
    try {
      const nis = document.getElementById("nisLookupInput")?.value.trim() || "";
      const qs = !state.isAdmin && nis ? `?nis=${encodeURIComponent(nis)}` : "";
      sub = await api(`/api/submissions/${subId}${qs}`);
      state.submissionDetails[subId] = sub;
    } catch {
      sub = state.submissions.find((s) => s.id === subId);
    }
  }
  if (sub) openDetailGradeModal(sub);
}

async function deleteSubmission(subId) {
  if (!confirm("Yakin ingin menghapus pengumpulan tugas siswa ini?")) return;
  try {
    await api(`/api/submissions/${subId}`, { method: "DELETE" });
    delete state.submissionDetails[subId];
    showToast("Tugas siswa berhasil dihapus.");
    loadSubmissions();
    loadAssignments();
    refreshStudentsIfVisible();
  } catch (err) {
    showToast(err.message, true);
  }
}

function openGradeModal(sub) {
  document.getElementById("gradeSubId").value = sub.id;
  document.getElementById("gradeStudentInfo").textContent = `${sub.student_name} (${sub.student_class}) — ${sub.assignment_title}`;
  document.getElementById("gradeScore").value = sub.score !== null ? sub.score : "";
  document.getElementById("gradeFeedback").value = sub.feedback || "";
  openModal("gradeModal");
}

async function submitGrade(e) {
  e.preventDefault();
  const id = document.getElementById("gradeSubId").value;
  try {
    await api(`/api/submissions/${id}/grade`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        score: Number(document.getElementById("gradeScore").value),
        feedback: document.getElementById("gradeFeedback").value,
      }),
    });
    delete state.submissionDetails[id];
    showToast("Nilai tugas disimpan.");
    closeModal("gradeModal");
    loadSubmissions();
    refreshStudentsIfVisible();
  } catch (err) {
    showToast(err.message, true);
  }
}

// --- STOCK OPNAME & REKAP BULANAN ---
async function loadStockOpnames() {
  const monthInput = document.getElementById("opnameMonthFilter");
  const month = monthInput ? monthInput.value : "";
  const url = month ? `/api/stock-opnames?month=${encodeURIComponent(month)}` : "/api/stock-opnames";
  const data = await api(url);

  const sumBody = document.getElementById("opnameSummaryBody");
  if (!data.monthly_summary.length) {
    sumBody.innerHTML = `<tr><td colspan="6" class="muted">Belum ada rekap stock opname pada bulan ini.</td></tr>`;
  } else {
    sumBody.innerHTML = data.monthly_summary
      .map(
        (s) => `
      <tr>
        <td><strong>${escapeHtml(s.opname_month)}</strong></td>
        <td><strong>${escapeHtml(s.inspector_name)}</strong></td>
        <td>${escapeHtml(s.last_date)}</td>
        <td>${s.total_checked} barang</td>
        <td><span class="badge badge-green">${s.matched_count} sesuai</span></td>
        <td><span class="badge ${s.diff_count > 0 ? "badge-red" : "badge-green"}">${s.diff_count} selisih</span></td>
      </tr>
    `
      )
      .join("");
  }

  const tbody = document.getElementById("opnameTableBody");
  if (!data.records.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="muted">Belum ada catatan stock opname.</td></tr>`;
    return;
  }
  tbody.innerHTML = data.records
    .map((r) => {
      const diffCls = r.difference === 0 ? "badge-green" : "badge-red";
      const diffText = r.difference > 0 ? `+${r.difference}` : `${r.difference}`;
      return `
        <tr>
          <td>${escapeHtml(r.opname_date)}<div class="muted" style="font-size:11.5px">Bulan: ${escapeHtml(r.opname_month)}</div></td>
          <td><strong>${escapeHtml(r.inspector_name)}</strong></td>
          <td>${escapeHtml(r.item_name)}</td>
          <td>${r.system_qty} ${escapeHtml(r.item_unit)}</td>
          <td><strong>${r.actual_qty} ${escapeHtml(r.item_unit)}</strong></td>
          <td><span class="badge ${diffCls}">${diffText}</span></td>
          <td>${escapeHtml(r.condition)}</td>
          <td>${escapeHtml(r.notes || "-")}</td>
          <td class="admin-only ${state.isAdmin ? "" : "hidden"}">
            <button class="btn btn-sm btn-red" onclick="deleteOpname(${r.id})">Hapus</button>
          </td>
        </tr>
      `;
    })
    .join("");
}

async function openOpnameModal() {
  if (!state.inventory.length) {
    await loadInventory();
  }
  if (!state.inventory.length) {
    showToast("Data barang inventaris masih kosong.", true);
    return;
  }
  const now = new Date();
  const ym = now.toISOString().slice(0, 7);
  const ymd = now.toISOString().slice(0, 10);
  document.getElementById("opnameForm").reset();
  document.getElementById("opMonth").value = ym;
  document.getElementById("opDate").value = ymd;
  document.getElementById("opInspector").value = state.admin?.full_name || "";
  document.getElementById("opSyncInventory").checked = true;

  const sel = document.getElementById("opInventoryId");
  sel.innerHTML = state.inventory
    .map((i) => `<option value="${i.id}">${escapeHtml(i.name)} (Stok: ${i.quantity})</option>`)
    .join("");
  onOpnameItemChange();
  openModal("opnameModal");
}

function onOpnameItemChange() {
  const id = Number(document.getElementById("opInventoryId").value);
  const item = state.inventory.find((i) => i.id === id);
  if (item) {
    document.getElementById("opSystemQty").value = item.quantity;
    document.getElementById("opActualQty").value = item.quantity;
    document.getElementById("opCondition").value = item.condition;
  }
}

async function submitOpname(e) {
  e.preventDefault();
  try {
    await api("/api/stock-opnames", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        opname_month: document.getElementById("opMonth").value,
        opname_date: document.getElementById("opDate").value,
        inspector_name: document.getElementById("opInspector").value,
        inventory_id: Number(document.getElementById("opInventoryId").value),
        actual_qty: Number(document.getElementById("opActualQty").value),
        condition: document.getElementById("opCondition").value,
        notes: document.getElementById("opNotes").value,
        sync_inventory: document.getElementById("opSyncInventory").checked,
      }),
    });
    showToast("Catatan stock opname berhasil disimpan.");
    closeModal("opnameModal");
    loadInventory();
    loadStockOpnames();
    loadDashboard();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function deleteOpname(id) {
  if (!confirm("Yakin ingin menghapus catatan stock opname ini?")) return;
  try {
    await api(`/api/stock-opnames/${id}`, { method: "DELETE" });
    showToast("Catatan stock opname dihapus.");
    loadStockOpnames();
  } catch (err) {
    showToast(err.message, true);
  }
}

// --- DETAIL PENILAIAN & DOWNLOAD PDF / JPG ---
let currentGradeDetail = null;

function getRubricSummaryText(sub) {
  if (sub.task_type === "mcq") {
    return "Rubrik Pilihan Ganda: Setiap jawaban benar bernilai sama. Rumus Nilai = (Jumlah Jawaban Benar / Total Soal) × 100.";
  }
  if (sub.task_type === "essay" && sub.grading_mode === "auto") {
    return "Rubrik Essay Otomatis: Skor per soal dihitung dari Bobot Kata Kunci Kunci Jawaban (70%) + Kemiripan Kalimat / Similarity (30%) (atau evaluasi AI Gemini). Nilai Akhir = Rata-rata skor seluruh soal.";
  }
  return "Rubrik Penilaian Manual: Nilai ditentukan oleh Guru / Kepala Bengkel berdasarkan ketepatan jawaban, kelengkapan dokumen/praktik, serta ketepatan waktu pengumpulan.";
}

function openDetailGradeModal(sub) {
  currentGradeDetail = sub;
  let details = [];
  try {
    details = typeof sub.grading_detail_json === "string" ? JSON.parse(sub.grading_detail_json || "[]") : (sub.grading_detail_json || []);
  } catch {
    details = [];
  }
  // Fallback for older submissions that have questions_json + answers_json
  if (!details.length && sub.questions_json && sub.answers_json) {
    try {
      const qs = JSON.parse(sub.questions_json || "[]");
      const ans = JSON.parse(sub.answers_json || "[]");
      details = qs.map((q, idx) => ({
        no: idx + 1,
        question: q.question || "",
        student_answer: ans[idx] || "-",
        correct_answer: q.correct || "",
        answer_key: q.answer_key || "",
        score: sub.task_type === "mcq" ? (String(ans[idx] || "").toUpperCase() === String(q.correct || "").toUpperCase() ? 100 : 0) : (sub.score ?? 0),
        similarity_pct: sub.task_type === "mcq" ? (String(ans[idx] || "").toUpperCase() === String(q.correct || "").toUpperCase() ? 100 : 0) : (sub.score ?? 0),
        reason: sub.feedback || "Data rincian dari riwayat pengumpulan.",
      }));
    } catch {
      details = [];
    }
  }
  currentGradeDetail._parsedDetails = details;
  const rubricText = getRubricSummaryText(sub);
  currentGradeDetail._rubricText = rubricText;

  const scoreText = sub.score !== null && sub.score !== undefined ? `${sub.score}` : "-";
  const detailsHtml = details.length
    ? details
        .map((d) => {
          const sim = d.similarity_pct !== undefined && d.similarity_pct !== null ? d.similarity_pct : d.score;
          const barColor = sim >= 70 ? "#16a34a" : sim >= 40 ? "#f59e0b" : "#dc2626";
          const matchedKw = Array.isArray(d.matched_keywords) && d.matched_keywords.length
            ? `<span class="badge badge-green">Cocok: ${escapeHtml(d.matched_keywords.join(", "))}</span>`
            : "";
          const missingKw = Array.isArray(d.missing_keywords) && d.missing_keywords.length
            ? `<span class="badge badge-red">Belum ada: ${escapeHtml(d.missing_keywords.join(", "))}</span>`
            : "";
          return `
        <div class="report-detail-item">
          <div style="display:flex;justify-content:space-between;gap:8px;margin-bottom:6px;flex-wrap:wrap">
            <strong>${d.no}. ${escapeHtml(d.question || "-")}</strong>
            <div class="badges">
              <span class="badge badge-blue">Similarity: ${sim}%</span>
              <span class="badge ${d.score >= 70 ? "badge-green" : d.score >= 40 ? "badge-amber" : "badge-red"}">Skor: ${d.score}/100</span>
            </div>
          </div>
          <div style="background:#e2e8f0;height:8px;border-radius:999px;overflow:hidden;margin-bottom:8px">
            <div style="width:${Math.max(0, Math.min(100, sim))}%;height:100%;background:${barColor}"></div>
          </div>
          <ul style="margin:0;padding-left:18px;display:grid;gap:4px">
            <li><strong>Jawaban Siswa:</strong> ${escapeHtml(d.student_answer || "-")}</li>
            ${d.correct_answer ? `<li><strong>Kunci Benar:</strong> ${escapeHtml(d.correct_answer)}</li>` : ""}
            ${d.answer_key ? `<li><strong>Kunci / Indikator:</strong> ${escapeHtml(d.answer_key)}</li>` : ""}
            ${d.formula ? `<li style="color:#1e3a8a"><strong>Perhitungan:</strong> ${escapeHtml(d.formula)}</li>` : ""}
            <li class="muted"><strong>Alasan Penilaian:</strong> ${escapeHtml(d.reason || "-")}</li>
          </ul>
          ${matchedKw || missingKw ? `<div class="badges" style="margin-top:6px">${matchedKw}${missingKw}</div>` : ""}
        </div>
      `;
        })
        .join("")
    : `<div class="report-detail-item"><strong>Catatan / Alasan Penilaian:</strong><br/>${escapeHtml(sub.feedback || (sub.score !== null ? "Dinilai manual oleh Guru/Pemeriksa." : "Menunggu penilaian dari Guru/Pemeriksa."))}</div>`;

  document.getElementById("gradeReportCard").innerHTML = `
    <div class="report-header">
      <div>
        <div style="font-size:12px;font-weight:700;color:var(--navy-700)">SMK INDUSTRI NASIONAL 1 — BENGKEL TBSM</div>
        <h3 style="margin-top:2px">${escapeHtml(sub.assignment_title || "Laporan Penilaian Tugas")}</h3>
        <div class="muted" style="font-size:12.5px">
          ${escapeHtml(sub.student_name)} • NIS: ${escapeHtml(sub.student_nis)} • Kelas: ${escapeHtml(sub.student_class)}
        </div>
        <div class="muted" style="font-size:12px">
          Dikumpulkan: ${formatDateTime(sub.submitted_at)} • Status: ${sub.is_late ? "Terlambat" : "Tepat Waktu"}
        </div>
      </div>
      <div class="report-score-box">
        <div style="font-size:11px;opacity:0.85">NILAI AKHIR</div>
        <div class="num">${scoreText}</div>
      </div>
    </div>
    <div class="report-detail-item" style="background:#eff6ff;border-color:#bfdbfe;margin-bottom:10px">
      <strong>Rubrik &amp; Indikator Penilaian:</strong><br/>
      <span>${escapeHtml(rubricText)}</span>
    </div>
    ${sub.feedback ? `<div class="banner-info" style="margin-bottom:10px"><strong>Ringkasan Perhitungan Nilai:</strong> ${escapeHtml(sub.feedback)}</div>` : ""}
    <div>
      <strong style="font-size:13.5px">Rincian Evaluasi Jawaban:</strong>
      ${detailsHtml}
    </div>
  `;
  openModal("detailGradeModal");
}

function downloadGradePdf() {
  window.print();
}

function wrapCanvasText(ctx, text, x, y, maxWidth, lineHeight) {
  const words = String(text || "").split(/\s+/);
  let line = "";
  let curY = y;
  for (let i = 0; i < words.length; i++) {
    const testLine = line ? `${line} ${words[i]}` : words[i];
    if (ctx.measureText(testLine).width > maxWidth && line) {
      ctx.fillText(line, x, curY);
      line = words[i];
      curY += lineHeight;
    } else {
      line = testLine;
    }
  }
  if (line) {
    ctx.fillText(line, x, curY);
    curY += lineHeight;
  }
  return curY;
}

function downloadGradeJpg() {
  if (!currentGradeDetail) return;
  const sub = currentGradeDetail;
  const details = sub._parsedDetails || [];

  const canvas = document.createElement("canvas");
  const width = 900;
  const estHeight = 400 + Math.max(1, details.length) * 185;
  canvas.width = width;
  canvas.height = Math.max(640, estHeight);
  const ctx = canvas.getContext("2d");

  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  // Header
  ctx.fillStyle = "#0b162c";
  ctx.fillRect(0, 0, width, 110);
  ctx.fillStyle = "#f59e0b";
  ctx.fillRect(0, 106, width, 4);

  ctx.fillStyle = "#f59e0b";
  ctx.font = "bold 14px Segoe UI, sans-serif";
  ctx.fillText("SMK INDUSTRI NASIONAL 1 — LAPORAN DETAIL PENILAIAN", 30, 34);

  ctx.fillStyle = "#ffffff";
  ctx.font = "bold 22px Segoe UI, sans-serif";
  ctx.fillText(String(sub.assignment_title || "Tugas Bengkel").slice(0, 52), 30, 65);

  ctx.fillStyle = "#cbd5e1";
  ctx.font = "14px Segoe UI, sans-serif";
  ctx.fillText(`${sub.student_name} | NIS: ${sub.student_nis} | ${sub.student_class} | ${sub.is_late ? "Terlambat" : "Tepat Waktu"}`, 30, 92);

  // Score Box
  ctx.fillStyle = "#1e3a6d";
  ctx.fillRect(width - 150, 18, 120, 74);
  ctx.fillStyle = "#cbd5e1";
  ctx.font = "bold 11px Segoe UI, sans-serif";
  ctx.fillText("NILAI AKHIR", width - 125, 38);
  ctx.fillStyle = "#f59e0b";
  ctx.font = "bold 32px Segoe UI, sans-serif";
  const scoreStr = sub.score !== null && sub.score !== undefined ? String(sub.score) : "-";
  ctx.fillText(scoreStr, width - 108, 76);

  let y = 140;
  ctx.fillStyle = "#0f172a";
  ctx.font = "bold 15px Segoe UI, sans-serif";
  ctx.fillText("Rubrik & Indikator Penilaian:", 30, y);
  y += 20;
  ctx.fillStyle = "#1e3a8a";
  ctx.font = "13px Segoe UI, sans-serif";
  y = wrapCanvasText(ctx, sub._rubricText || getRubricSummaryText(sub), 30, y, width - 60, 18);
  y += 10;

  ctx.fillStyle = "#0f172a";
  ctx.font = "bold 15px Segoe UI, sans-serif";
  ctx.fillText("Ringkasan Perhitungan Nilai:", 30, y);
  y += 20;
  ctx.fillStyle = "#334155";
  ctx.font = "14px Segoe UI, sans-serif";
  y = wrapCanvasText(ctx, sub.feedback || (sub.score !== null ? "Dinilai oleh Guru/Pemeriksa." : "Menunggu penilaian."), 30, y, width - 60, 20);
  y += 14;

  ctx.fillStyle = "#0f172a";
  ctx.font = "bold 15px Segoe UI, sans-serif";
  ctx.fillText("Rincian Evaluasi Jawaban:", 30, y);
  y += 22;

  if (!details.length) {
    ctx.fillStyle = "#475569";
    ctx.font = "14px Segoe UI, sans-serif";
    y = wrapCanvasText(ctx, "Penilaian dilakukan secara menyeluruh pada tugas yang dikumpulkan.", 30, y, width - 60, 20);
  } else {
    details.forEach((d) => {
      const sim = d.similarity_pct !== undefined && d.similarity_pct !== null ? d.similarity_pct : d.score;
      ctx.strokeStyle = "#cbd5e1";
      ctx.strokeRect(30, y - 16, width - 60, 155);
      ctx.fillStyle = "#0b162c";
      ctx.font = "bold 14px Segoe UI, sans-serif";
      ctx.fillText(`Soal #${d.no} — Skor: ${d.score}/100 | Similarity: ${sim}%`, 44, y + 6);

      // Similarity bar
      ctx.fillStyle = "#e2e8f0";
      ctx.fillRect(44, y + 14, width - 88, 7);
      ctx.fillStyle = sim >= 70 ? "#16a34a" : sim >= 40 ? "#f59e0b" : "#dc2626";
      ctx.fillRect(44, y + 14, Math.round(((width - 88) * Math.max(0, Math.min(100, sim))) / 100), 7);

      ctx.fillStyle = "#334155";
      ctx.font = "13px Segoe UI, sans-serif";
      let iy = wrapCanvasText(ctx, `Pertanyaan: ${d.question || "-"}`, 44, y + 38, width - 88, 18);
      const keyLabel = d.correct_answer || d.answer_key || "-";
      iy = wrapCanvasText(ctx, `Jawaban Siswa: ${d.student_answer || "-"} | Kunci/Indikator: ${keyLabel}`, 44, iy, width - 88, 18);
      if (d.formula) {
        ctx.fillStyle = "#1e3a8a";
        iy = wrapCanvasText(ctx, `Perhitungan: ${d.formula}`, 44, iy, width - 88, 18);
      }
      ctx.fillStyle = "#475569";
      wrapCanvasText(ctx, `Alasan: ${d.reason || "-"}`, 44, iy, width - 88, 18);
      y += 170;
    });
  }

  const link = document.createElement("a");
  const safeName = String(sub.student_name || "Siswa").replace(/[^A-Za-z0-9_-]/g, "_");
  link.download = `Detail_Nilai_${safeName}_${sub.student_nis || ""}.jpg`;
  link.href = canvas.toDataURL("image/jpeg", 0.92);
  link.click();
}

async function uploadFileToTeacherGdrive(webappUrl, file, studentName, studentClass) {
  return uploadFileToGdrive(webappUrl, file, studentName || "", studentClass || "");
}

async function uploadFileToGdrive(webappUrl, file, label, extra) {
  const b64 = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || "").split(",")[1] || "");
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
  const res = await fetch(webappUrl, {
    method: "POST",
    headers: { "Content-Type": "text/plain;charset=utf-8" },
    body: JSON.stringify({
      filename: file.name,
      mimeType: file.type || "application/octet-stream",
      data: b64,
      studentName: label || "",
      studentClass: extra || "",
    }),
  });
  const data = await res.json().catch(() => ({}));
  return data.url || "";
}

function gdriveFileId(url) {
  const m = String(url || "").match(/\/d\/([a-zA-Z0-9_-]+)/);
  return m ? m[1] : "";
}
function gdriveDirectUrl(url, kind) {
  const id = gdriveFileId(url);
  if (!id) return url;
  if (kind === "image") return `https://lh3.googleusercontent.com/d/${id}`;
  if (kind === "video") return `https://drive.google.com/file/d/${id}/preview`;
  return url;
}

async function ensureGdriveCfg() {
  if (!state.gdriveCfg) {
    try { state.gdriveCfg = await api("/api/settings/gdrive"); } catch { state.gdriveCfg = { enabled: false, webapp_url: "" }; }
  }
  return state.gdriveCfg;
}

async function openGdriveSettingModal() {
  try {
    const res = await api("/api/settings/gdrive");
    document.getElementById("gdriveStatusLabel").textContent = res.enabled ? "Aktif (Otomatis ke Google Drive)" : "Belum diatur (simpan di server)";
    document.getElementById("gdriveWebappUrl").value = res.webapp_url || "";
    openModal("gdriveSettingModal");
  } catch (err) {
    showToast(err.message, true);
  }
}

async function submitGdriveSetting(e) {
  e.preventDefault();
  try {
    const res = await api("/api/settings/gdrive", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ webapp_url: document.getElementById("gdriveWebappUrl").value }),
    });
    state.gdriveCfg = { enabled: res.enabled, webapp_url: res.webapp_url };
    showToast("Pengaturan Upload Google Drive disimpan.");
    closeModal("gdriveSettingModal");
  } catch (err) {
    showToast(err.message, true);
  }
}

// --- AI SETTING ---
async function openAiSettingModal() {
  try {
    const res = await api("/api/settings/ai");
    document.getElementById("aiKeyStatus").textContent = res.configured ? `Aktif (${res.masked})` : "Belum diatur (pakai rubrik otomatis)";
    document.getElementById("aiGeminiKey").value = "";
    openModal("aiSettingModal");
  } catch (err) {
    showToast(err.message, true);
  }
}

async function submitAiSetting(e) {
  e.preventDefault();
  try {
    await api("/api/settings/ai", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ gemini_api_key: document.getElementById("aiGeminiKey").value }),
    });
    showToast("Pengaturan AI koreksi disimpan.");
    closeModal("aiSettingModal");
  } catch (err) {
    showToast(err.message, true);
  }
}

// --- DATA SISWA & REKAP TUGAS ---
function refreshStudentsIfVisible() {
  const cls = document.getElementById("studentClassFilter")?.value;
  if (cls && state.activeTab === "students") {
    loadStudents();
  }
}

async function onSubClassChange() {
  const cls = document.getElementById("subStudentClass")?.value || "";
  const dl = document.getElementById("subStudentNameList");
  if (!dl) return;
  if (!cls) {
    dl.innerHTML = "";
    return;
  }
  try {
    let roster = state.classRosterCache[cls];
    if (!roster) {
      const data = await api(`/api/students?class_name=${encodeURIComponent(cls)}`);
      roster = (data.students || []).map((s) => s.name);
      state.classRosterCache[cls] = roster;
    }
    dl.innerHTML = roster.map((name) => `<option value="${escapeHtml(name)}"></option>`).join("");
  } catch {
    // ignore autocomplete failures
  }
}

function openInventoryImportModal() {
  document.getElementById("inventoryImportForm").reset();
  openModal("inventoryImportModal");
}

async function submitInventoryImport(e) {
  e.preventDefault();
  const fileInput = document.getElementById("invImportFile");
  const file = fileInput.files[0];
  if (!file) return alert("Pilih file Excel (.xlsx atau .csv) terlebih dahulu.");
  const fd = new FormData();
  fd.append("file", file);
  const res = await api("/api/inventory/import", { method: "POST", body: fd });
  closeModal("inventoryImportModal");
  alert(`Berhasil mengimpor ${res.imported} data barang.`);
  loadInventory();
}

async function loadStudents() {
  const cls = document.getElementById("studentClassFilter").value;
  const thead = document.getElementById("studentsTableHead");
  const tbody = document.getElementById("studentsTableBody");
  const unmatchedBanner = document.getElementById("studentsUnmatchedBanner");
  if (unmatchedBanner) {
    unmatchedBanner.classList.add("hidden");
    unmatchedBanner.innerHTML = "";
  }

  if (!cls) {
    thead.innerHTML = `<tr><th>No. Absen</th><th>Nama Siswa</th><th>NIS</th><th>Rekap Tugas &amp; Nilai</th></tr>`;
    tbody.innerHTML = `<tr><td colspan="4" class="muted">Silakan pilih kelas terlebih dahulu untuk menampilkan data siswa.</td></tr>`;
    return;
  }

  try {
    const data = await api(`/api/students?class_name=${encodeURIComponent(cls)}`, { cache: "no-store" });
    const students = data.students || [];
    const tasks = data.assignments || [];
    const unmatched = data.unmatched_submissions || [];
    state.classRosterCache[cls] = students.map((s) => s.name);

    const taskHeaders = tasks
      .map((t) => `<th style="min-width:140px">${escapeHtml(t.title)}<div class="muted" style="font-size:11px;font-weight:500">${escapeHtml(t.subject)}</div></th>`)
      .join("");

    thead.innerHTML = `
      <tr>
        <th style="width:90px">No. Absen</th>
        <th>Nama Siswa</th>
        <th>NIS</th>
        ${tasks.length ? taskHeaders : "<th>Tugas</th>"}
        ${state.isAdmin ? "<th>Aksi</th>" : ""}
      </tr>
    `;

    const colCount = 3 + (state.isAdmin ? 1 : 0) + Math.max(1, tasks.length);
    if (!students.length) {
      tbody.innerHTML = `<tr><td colspan="${colCount}" class="muted">Belum ada data siswa di kelas ${escapeHtml(cls)}. Admin dapat mengimpor data siswa via Excel.</td></tr>`;
    } else {
      tbody.innerHTML = students
        .map((st) => {
          const taskCells = tasks.length
            ? st.task_statuses
                .map((ts) =>
                  ts.submitted
                    ? `<td><span class="badge badge-green">✓ ${ts.score !== null && ts.score !== undefined ? `Nilai: ${ts.score}` : "Sudah Kumpul"}</span></td>`
                    : ts.applies === false
                      ? `<td class="muted">–</td>`
                      : `<td><span class="badge badge-red">✗ Belum</span></td>`
                )
                .join("")
            : `<td class="muted">-</td>`;

          return `
            <tr>
              <td><strong>${st.absent_no}</strong></td>
              <td><strong>${escapeHtml(st.name)}</strong></td>
              <td>${escapeHtml(st.nis || "-")}</td>
              ${taskCells}
              ${
                state.isAdmin
                  ? `<td><button class="btn btn-sm btn-red" onclick="deleteStudent(${st.id})">Hapus</button></td>`
                  : ""
              }
            </tr>
          `;
        })
        .join("");
    }

    if (state.isAdmin && unmatchedBanner && unmatched.length) {
      const itemsHtml = unmatched
        .map(
          (u) =>
            `<li><strong>${escapeHtml(u.student_name)}</strong> (NIS: ${escapeHtml(u.student_nis || "-")}) — ${escapeHtml(u.assignment_title)}${u.score !== null && u.score !== undefined ? ` • <strong>Nilai: ${u.score}</strong>` : ""}</li>`
        )
        .join("");
      unmatchedBanner.innerHTML = `
        <strong>Catatan (${unmatched.length} pengumpulan belum cocok dengan daftar absen ${escapeHtml(cls)}):</strong>
        <div class="muted" style="font-size:12.5px;margin:4px 0">Siswa berikut mengirim tugas di kelas ini tetapi nama/NIS-nya berbeda jauh atau belum terdaftar di daftar siswa:</div>
        <ul style="margin:4px 0 0 18px;font-size:12.5px">${itemsHtml}</ul>
      `;
      unmatchedBanner.classList.remove("hidden");
    }
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="4" class="muted">${escapeHtml(err.message)}</td></tr>`;
  }
}

function openStudentModal() {
  document.getElementById("studentForm").reset();
  const curClass = document.getElementById("studentClassFilter").value;
  if (curClass) document.getElementById("stuClass").value = curClass;
  openModal("studentModal");
}

async function submitStudent(e) {
  e.preventDefault();
  try {
    await api("/api/students", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        absent_no: Number(document.getElementById("stuAbsentNo").value),
        nis: document.getElementById("stuNis").value,
        name: document.getElementById("stuName").value,
        class_name: document.getElementById("stuClass").value,
      }),
    });
    showToast("Data siswa berhasil ditambahkan.");
    closeModal("studentModal");
    document.getElementById("studentClassFilter").value = document.getElementById("stuClass").value;
    loadStudents();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function deleteStudent(id) {
  if (!confirm("Yakin ingin menghapus data siswa ini?")) return;
  try {
    await api(`/api/students/${id}`, { method: "DELETE" });
    showToast("Data siswa dihapus.");
    loadStudents();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function importStudentsFromFile(e) {
  const file = e.target.files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    const res = await api("/api/students/import", { method: "POST", body: fd });
    showToast(`Berhasil mengimpor ${res.imported} data siswa dari Excel.`);
    loadStudents();
  } catch (err) {
    showToast(err.message, true);
  } finally {
    e.target.value = "";
  }
}

function downloadStudentsPdf() {
  const cls = document.getElementById("studentClassFilter").value;
  if (!cls) {
    showToast("Pilih kelas terlebih dahulu sebelum mengunduh rekap PDF.", true);
    return;
  }
  document.getElementById("studentsPrintClassLabel").textContent = `Kelas: ${cls} • Dicetak pada ${new Date().toLocaleString("id-ID")}`;
  document.body.classList.add("printing-students");
  window.print();
  setTimeout(() => document.body.classList.remove("printing-students"), 500);
}

// --- SIDANG KOMPREHENSIF (KHUSUS KELAS XII) ---
async function submitSidangUpload(e) {
  e.preventDefault();
  const fd = new FormData();
  fd.append("student_name", document.getElementById("sidangName").value);
  fd.append("student_nis", document.getElementById("sidangNis").value);
  fd.append("student_class", document.getElementById("sidangClass").value);
  fd.append("title", document.getElementById("sidangTitle").value);
  const file = document.getElementById("sidangPdfFile").files[0];
  if (file) fd.append("file", file);

  const resBox = document.getElementById("sidangCheckResult");
  const appealBox = document.getElementById("sidangAppealBox");
  resBox.classList.add("hidden");
  appealBox.classList.add("hidden");

  const submitBtn = e.target.querySelector('button[type="submit"]');
  const origText = submitBtn ? submitBtn.textContent : "Cek AI & Plagiarism lalu Unggah";
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.textContent = "Memproses dalam Antrean...";
  }

  try {
    const res = await api("/api/sidang/upload", { method: "POST", body: fd, staggerQueue: true });
    if (res.allowed) {
      const sub = res.submission;
      resBox.className = "banner-info mt-20";
      resBox.style.background = "#dcfce7";
      resBox.style.borderColor = "#86efac";
      resBox.style.color = "#166534";
      resBox.innerHTML = `
        <strong>Berhasil Diunggah!</strong> Materi Anda lolos batas maksimal 70%.<br/>
        • <strong>AI Detector:</strong> ${sub.ai_score}% (${escapeHtml(sub.ai_notes)})<br/>
        • <strong>Plagiarism:</strong> ${sub.plagiarism_score}% (${escapeHtml(sub.plagiarism_notes)})
      `;
      resBox.classList.remove("hidden");
      showToast("Materi Sidang Komprehensif berhasil diunggah!");
      document.getElementById("sidangUploadForm").reset();
      loadSidangList();
    } else {
      const peerHtml = (res.peer_matches || []).length
        ? `<div class="report-detail-item" style="background:#fff1f2;border-color:#fda4af;margin-top:10px">
            <strong style="color:#9f1239">Terdeteksi Kesamaan dengan Materi Siswa Lain:</strong>
            <ul style="margin:6px 0 0 18px">
              ${res.peer_matches
                .map((p) => `<li><strong>${escapeHtml(p.student_name)}</strong> (${escapeHtml(p.student_class)}) — Kesamaan <strong>${p.similarity_pct}%</strong></li>`)
                .join("")}
            </ul>
          </div>`
        : "";

      const tipsHtml = (res.tips || []).length
        ? `<div class="report-detail-item" style="background:#eff6ff;border-color:#bfdbfe;margin-top:10px">
            <strong style="color:#1e3a8a">Tips Menurunkan Nilai AI Detector &amp; Plagiarism:</strong>
            <ol style="margin:6px 0 0 18px;display:grid;gap:4px">
              ${res.tips.map((t) => `<li>${escapeHtml(t)}</li>`).join("")}
            </ol>
          </div>`
        : "";

      const sentencesHtml = (res.sentences_analysis || [])
        .map((s) => {
          if (s.flag === "ai") return `<span class="hl-ai" title="${escapeHtml(s.reason)}">${escapeHtml(s.text)}</span> `;
          if (s.flag === "plagiarism") return `<span class="hl-plag" title="${escapeHtml(s.reason)}">${escapeHtml(s.text)}</span> `;
          if (s.flag === "both") return `<span class="hl-both" title="${escapeHtml(s.reason)}">${escapeHtml(s.text)}</span> `;
          return `${escapeHtml(s.text)} `;
        })
        .join("");

      resBox.className = "grade-report-card mt-20";
      resBox.style = "";
      resBox.innerHTML = `
        <div class="report-header">
          <div>
            <div style="font-size:12px;font-weight:700;color:var(--navy-700)">SMK INDUSTRI NASIONAL 1 — LAPORAN CEK AI &amp; PLAGIARISM</div>
            <h3 style="margin-top:2px;color:#991b1b">Upload Ditolak — Terindikasi AI / Plagiarism</h3>
            <div class="muted" style="font-size:12.5px">
              ${escapeHtml(document.getElementById("sidangName").value)} • NIS: ${escapeHtml(document.getElementById("sidangNis").value)} • ${escapeHtml(document.getElementById("sidangClass").value)}
            </div>
            <div class="muted" style="font-size:12px">Judul: ${escapeHtml(document.getElementById("sidangTitle").value)}</div>
          </div>
          <button type="button" class="btn btn-sm btn-primary no-print" onclick="downloadSidangReportPdf()">Download Laporan (PDF)</button>
        </div>

        <div class="stats-grid" style="margin-top:10px">
          <div class="stat-card ${res.ai_score > 70 ? "red" : "amber"}">
            <div class="stat-label">AI Detector (Batas Maks. 70%)</div>
            <div class="stat-value">${res.ai_score}%</div>
            <div class="stat-sub">${escapeHtml(res.ai_notes)}</div>
          </div>
          <div class="stat-card ${res.plagiarism_score > 70 || (res.peer_matches || []).some((p) => p.similarity_pct >= 50) ? "red" : "amber"}">
            <div class="stat-label">Plagiarism Score (Batas Maks. 70%)</div>
            <div class="stat-value">${res.plagiarism_score}%</div>
            <div class="stat-sub">${escapeHtml(res.plagiarism_notes)}</div>
          </div>
        </div>

        ${peerHtml}
        ${tipsHtml}

        <div class="report-detail-item" style="margin-top:10px;background:#fff">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:8px">
            <strong>Penandaan Warna Naskah (Model SciSpace):</strong>
            <div class="badges">
              <span class="hl-ai" style="font-size:11.5px">Terindikasi AI</span>
              <span class="hl-plag" style="font-size:11.5px">Terindikasi Plagiarism / Sama Teman</span>
              <span class="hl-both" style="font-size:11.5px">Keduanya</span>
            </div>
          </div>
          <div style="line-height:1.75;font-size:13.5px;max-height:300px;overflow-y:auto;padding:8px;border:1px solid var(--border);border-radius:8px">
            ${sentencesHtml}
          </div>
        </div>
      `;
      resBox.classList.remove("hidden");
      document.getElementById("appealAiScore").value = res.ai_score;
      document.getElementById("appealPlagScore").value = res.plagiarism_score;
      appealBox.classList.remove("hidden");
      showToast("Upload ditolak! Periksa laporan penandaan warna atau ajukan sanggahan.", true);
    }
  } catch (err) {
    showToast(err.message, true);
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.textContent = origText;
    }
  }
}

async function submitSidangAppeal(e) {
  e.preventDefault();
  const submitBtn = e.target.querySelector('button[type="submit"]');
  const origText = submitBtn ? submitBtn.textContent : "Kirim Sanggahan ke Guru";
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.textContent = "Mengirim dalam Antrean...";
  }
  const fd = new FormData();
  fd.append("student_name", document.getElementById("sidangName").value);
  fd.append("student_nis", document.getElementById("sidangNis").value);
  fd.append("student_class", document.getElementById("sidangClass").value);
  fd.append("title", document.getElementById("sidangTitle").value);
  fd.append("ai_score", document.getElementById("appealAiScore").value);
  fd.append("plagiarism_score", document.getElementById("appealPlagScore").value);
  fd.append("appeal_notes", document.getElementById("appealNotes").value);
  const pdfFile = document.getElementById("sidangPdfFile").files[0];
  const rawImgFile = document.getElementById("appealScreenshot").files[0];
  const imgFile = rawImgFile ? await compressImageFile(rawImgFile, 1280, 0.8) : null;
  if (pdfFile) fd.append("file", pdfFile);
  if (imgFile) fd.append("screenshot", imgFile);

  try {
    await api("/api/sidang/appeal", { method: "POST", body: fd, staggerQueue: true });
    showToast("Sanggahan berhasil dikirim! Menunggu peninjauan (ACC / Tidak) dari Guru.");
    document.getElementById("sidangAppealForm").reset();
    document.getElementById("sidangAppealBox").classList.add("hidden");
    loadSidangList();
  } catch (err) {
    showToast(err.message, true);
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.textContent = origText;
    }
  }
}

async function loadSidangList() {
  const q = encodeURIComponent((document.getElementById("sidangSearchInput")?.value || "").trim());
  const rows = await api(`/api/sidang?q=${q}`);

  // Admin: Pending appeals
  const appealsBody = document.getElementById("sidangAppealsBody");
  if (state.isAdmin && appealsBody) {
    const pending = rows.filter((r) => r.status === "pending_review");
    if (!pending.length) {
      appealsBody.innerHTML = `<tr><td colspan="5" class="muted">Tidak ada sanggahan yang menunggu peninjauan.</td></tr>`;
    } else {
      appealsBody.innerHTML = pending
        .map(
          (r) => `
        <tr>
          <td>
            <strong>${escapeHtml(r.student_name)}</strong>
            <div class="muted" style="font-size:12px">NIS: ${escapeHtml(r.student_nis || "-")} • ${escapeHtml(r.student_class)}</div>
          </td>
          <td>
            <strong>${escapeHtml(r.title)}</strong>
            ${r.pdf_path ? `<div style="margin-top:4px"><a class="btn btn-sm btn-outline" href="${escapeHtml(r.pdf_path)}" target="_blank">Download PDF</a></div>` : ""}
          </td>
          <td>
            <span class="badge ${r.ai_score > 70 ? "badge-red" : "badge-green"}">AI: ${r.ai_score}%</span>
            <span class="badge ${r.plagiarism_score > 70 ? "badge-red" : "badge-green"}">Plag: ${r.plagiarism_score}%</span>
          </td>
          <td>
            ${r.appeal_screenshot_path ? `<a class="btn btn-sm btn-outline" href="${escapeHtml(r.appeal_screenshot_path)}" target="_blank">Lihat Screenshot JPG</a>` : ""}
            <div class="muted" style="font-size:12px;margin-top:4px">${escapeHtml(r.appeal_notes || "-")}</div>
          </td>
          <td>
            <div class="btn-group">
              <button class="btn btn-sm btn-green" onclick="reviewSidang(${r.id}, 'acc')">ACC</button>
              <button class="btn btn-sm btn-outline" onclick="reviewSidang(${r.id}, 'reject')">Tidak ACC</button>
              <button class="btn btn-sm btn-red" onclick="deleteSidang(${r.id})">Hapus</button>
            </div>
          </td>
        </tr>
      `
        )
        .join("");
    }
  }

  // Approved + search results list
  const listBody = document.getElementById("sidangListBody");
  const visibleRows = state.isAdmin ? rows.filter((r) => r.status !== "pending_review") : rows;
  if (!visibleRows.length) {
    listBody.innerHTML = `<tr><td colspan="6" class="muted">Belum ada materi Sidang Komprehensif yang diunggah.</td></tr>`;
    return;
  }
  listBody.innerHTML = visibleRows
    .map((r) => {
      let statusBadge = `<span class="badge badge-green">Lolos Otomatis</span>`;
      if (r.status === "approved_appeal") statusBadge = `<span class="badge badge-blue">ACC Guru (Sanggahan)</span>`;
      else if (r.status === "pending_review") statusBadge = `<span class="badge badge-amber">Menunggu ACC Guru</span>`;
      else if (r.status === "rejected_appeal") statusBadge = `<span class="badge badge-red">Ditolak Guru</span>`;

      return `
        <tr>
          <td>
            <strong>${escapeHtml(r.student_name)}</strong>
            <div class="muted" style="font-size:12px">${r.student_nis ? `NIS: ${escapeHtml(r.student_nis)} • ` : ""}${escapeHtml(r.student_class)}</div>
          </td>
          <td>
            <strong>${escapeHtml(r.title)}</strong>
            ${r.admin_decision_notes ? `<div class="muted" style="font-size:12px">Catatan Guru: ${escapeHtml(r.admin_decision_notes)}</div>` : ""}
          </td>
          <td><span class="badge ${r.ai_score > 70 ? "badge-red" : "badge-green"}">${r.ai_score}%</span></td>
          <td><span class="badge ${r.plagiarism_score > 70 ? "badge-red" : "badge-green"}">${r.plagiarism_score}%</span></td>
          <td>${statusBadge}</td>
          <td>
            <div class="btn-group">
              ${r.pdf_path ? `<a class="btn btn-sm btn-primary" href="${escapeHtml(r.pdf_path)}" target="_blank" download="${escapeHtml(r.pdf_name || "")}">Download Materi</a>` : "-"}
              ${r.gdrive_url ? `<a class="btn btn-sm btn-outline" href="${escapeHtml(r.gdrive_url)}" target="_blank" rel="noopener">Buka di GD</a>` : ""}
              ${state.isAdmin && !r.gdrive_url ? `<button class="btn btn-sm btn-outline" onclick="uploadSidangToGdrive(${r.id})">Upload ke GD</button>` : ""}
              ${state.isAdmin ? `<button class="btn btn-sm btn-red" onclick="deleteSidang(${r.id})">Hapus</button>` : ""}
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

async function reviewSidang(id, decision) {
  const label = decision === "acc" ? "ACC (Izinkan Upload)" : "Tidak ACC (Tolak)";
  const notes = prompt(`Catatan kebijakan Guru untuk keputusan "${label}" (opsional):`, "");
  if (notes === null) return;
  try {
    await api(`/api/sidang/${id}/review`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision, admin_notes: notes }),
    });
    showToast(decision === "acc" ? "Sanggahan di-ACC! Materi resmi disetujui." : "Sanggahan ditolak.");
    loadSidangList();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function uploadSidangToGdrive(id) {
  try {
    const res = await api(`/api/sidang/${id}/gdrive`, { method: "POST" });
    showToast(res.already ? "Sudah ada di Google Drive." : "Berhasil diupload ke Google Drive.");
    loadSidangList();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function deleteSidang(id) {
  if (!confirm("Yakin ingin menghapus data materi sidang ini?")) return;
  try {
    await api(`/api/sidang/${id}`, { method: "DELETE" });
    showToast("Data materi sidang dihapus.");
    loadSidangList();
  } catch (err) {
    showToast(err.message, true);
  }
}

function downloadSidangReportPdf() {
  document.body.classList.add("printing-sidang-report");
  window.print();
  setTimeout(() => document.body.classList.remove("printing-sidang-report"), 500);
}

// --- AUTH ---
async function submitLogin(e) {
  e.preventDefault();
  try {
    const res = await api("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: document.getElementById("loginUsername").value,
        password: document.getElementById("loginPassword").value,
      }),
    });
    state.isAdmin = true;
    state.admin = res.admin;
    state.submissionDetails = {};
    applyAuthUI();
    closeModal("loginModal");
    showToast("Berhasil login sebagai Admin.");
    switchTab(state.activeTab || "dashboard");
  } catch (err) {
    showToast(err.message, true);
  }
}

async function logoutAdmin() {
  await api("/api/logout", { method: "POST" });
  state.isAdmin = false;
  state.admin = null;
  state.submissionDetails = {};
  applyAuthUI();
  showToast("Anda telah keluar dari mode Admin.");
  const adminOnlyViews = new Set(["buat-tugas", "tugas-aktif", "pengumpulan-tugas", "documents"]);
  if (adminOnlyViews.has(state.activeTab) || document.getElementById("tab-documents")?.classList.contains("active")) {
    switchTab("dashboard");
  } else {
    switchTab(state.activeTab || "dashboard");
  }
}

// --- INIT ---
document.addEventListener("DOMContentLoaded", async () => {
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  document.getElementById("btnLoginModal").addEventListener("click", () => {
    document.getElementById("loginForm").reset();
    openModal("loginModal");
  });
  document.getElementById("btnLogout").addEventListener("click", logoutAdmin);

  updateClock();
  setInterval(updateClock, 30000);

  await initBootstrap();
});

// --- PENILAIAN KONTES ---
function selectContestClass(className, btn) {
  state.contestClassFilter = className;
  document.querySelectorAll("#contestClassTabs .subtab").forEach((b) => {
    b.classList.toggle("active", b === btn);
  });
  loadContest();
}

async function loadContest() {
  const params = new URLSearchParams();
  if (state.contestClassFilter) params.set("class", state.contestClassFilter);
  const search = (document.getElementById("contestSearchInput")?.value || "").trim();
  if (search) params.set("search", search);
  try {
    const data = await api(`/api/contest?${params.toString()}`);
    state.contestRubrics = data.rubrics || [];
    state.contestEntries = data.entries || [];
    renderContestNotice();
    renderContestClassInfo();
    renderContestTable();
  } catch (err) {
    showToast(err.message, true);
  }
}

const CONTEST_CLASS_META = {
  "Standar Proper": {
    subtitle: "Daily Use / Harian Rapi",
    focus: "Kerapian Pemasangan Part Bolt-On, Kelaikan Lalu Lintas, & Estetika Harian",
  },
  "Racing Spec": {
    subtitle: "Road Race & Drag Bike Spec",
    focus: "Presisi Rakitan Mesin Balap, Keamanan Rangka, & Kebersihan Area Terbuka",
  },
  "Custom Fest": {
    subtitle: "Kustom Kulture & Radical Bodywork",
    focus: "Kualitas Fabrikasi/Las, Proporsi Rangka-Bodi, & Kerapian Kelistrikan",
  },
  "Classic": {
    subtitle: "Classic & Restoration (Motor Tua / Retro Original)",
    focus: "Tingkat Orisinalitas Komponen, Kualitas Restorasi, & Kehalusan Mesin",
  },
};

function renderContestClassInfo() {
  const box = document.getElementById("contestClassInfo");
  if (!box) return;
  const cls = state.contestClassFilter;
  if (!cls || !CONTEST_CLASS_META[cls]) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  const meta = CONTEST_CLASS_META[cls];
  const rubrics = state.contestRubrics.filter(
    (r) => r.class_name === "ALL" || r.class_name === cls
  );
  const rubricHtml = rubrics.length
    ? `<ol style="margin:8px 0 0 18px;padding:0;font-size:13px;line-height:1.55">
        ${rubrics
          .map(
            (r) =>
              `<li style="margin-bottom:4px"><strong>${escapeHtml(r.criterion_name)} (${r.max_score}%)</strong>${r.description ? `: <span class="muted">${escapeHtml(r.description)}</span>` : ""}</li>`
          )
          .join("")}
      </ol>`
    : '<p class="muted" style="margin:6px 0 0 0;font-size:13px">Belum ada kriteria rubrik untuk kelas ini.</p>';

  box.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap">
      <div>
        <h3 style="margin:0 0 4px 0">Kelas ${escapeHtml(cls)} <span class="muted" style="font-weight:500;font-size:14px">(${escapeHtml(meta.subtitle)})</span></h3>
        <p style="margin:0;font-size:13.5px"><strong>Fokus Utama:</strong> <em>${escapeHtml(meta.focus)}</em></p>
      </div>
    </div>
    ${rubricHtml}
  `;
  box.classList.remove("hidden");
}

function renderContestNotice() {
  const notice = document.getElementById("contestRubricNotice");
  if (!notice) return;
  if (state.isAdmin && state.contestRubrics.length === 0) {
    notice.innerHTML =
      'Belum ada rubrik penilaian yang diatur. Klik <strong>Atur Rubrik Penilaian</strong> untuk menambahkan kriteria sesuai rubrik Anda (atau langsung beri skor manual 0–100 pada peserta).';
    notice.classList.remove("hidden");
  } else {
    notice.classList.add("hidden");
  }
}

function formatContestJudgeCell(entry, judgeKey, clsRubrics) {
  const scoredAt = entry[`${judgeKey}_scored_at`];
  if (!scoredAt) {
    return '<span class="badge badge-gray">Belum Dinilai</span>';
  }
  const finalScore = Number(entry[`${judgeKey}_final_score`] || 0).toFixed(2);
  const totalScore = entry[`${judgeKey}_total_score`] || 0;
  const maxTotal = entry.max_total_score || 0;
  const scoresMap = entry[`${judgeKey}_scores`] || {};
  const notes = entry[`${judgeKey}_notes`] || "";
  const detailParts = clsRubrics
    .filter((r) => scoresMap[String(r.id)] !== undefined && scoresMap[String(r.id)] !== null)
    .map((r) => `${escapeHtml(r.criterion_name)}: <strong>${scoresMap[String(r.id)]}</strong>/${r.max_score}`);
  const detailHtml = detailParts.length
    ? `<div class="muted" style="font-size:11px;margin-top:3px;line-height:1.35">${detailParts.join(" &bull; ")}</div>`
    : "";
  const notesHtml = notes
    ? `<div class="muted" style="font-size:11px;margin-top:2px;font-style:italic">Catatan: ${escapeHtml(notes)}</div>`
    : "";
  return `<strong>${finalScore}</strong>${maxTotal ? ` <span class="muted" style="font-size:11.5px">(${totalScore}/${maxTotal})</span>` : ""}${detailHtml}${notesHtml}`;
}

function renderContestTable() {
  const tbody = document.getElementById("contestTableBody");
  if (!tbody) return;
  if (!state.contestEntries.length) {
    const colSpan = state.isAdmin ? 8 : 7;
    tbody.innerHTML = `<tr><td colspan="${colSpan}" class="muted">Belum ada peserta kontes${state.contestClassFilter ? ` pada kelas ${escapeHtml(state.contestClassFilter)}` : ""}.</td></tr>`;
    return;
  }

  tbody.innerHTML = state.contestEntries
    .map((entry, idx) => {
      const rank = idx + 1;
      const rankBadge =
        rank === 1 && entry.scored_at
          ? '<span class="badge badge-amber">#1 Terbaik</span>'
          : rank === 2 && entry.scored_at
          ? '<span class="badge badge-blue">#2</span>'
          : rank === 3 && entry.scored_at
          ? '<span class="badge badge-green">#3</span>'
          : `<span class="muted">#${rank}</span>`;

      const clsRubrics = state.contestRubrics.filter(
        (r) => r.class_name === "ALL" || r.class_name === entry.contest_class
      );
      const j1Html = formatContestJudgeCell(entry, "juri1", clsRubrics);
      const j2Html = formatContestJudgeCell(entry, "juri2", clsRubrics);

      let compareHtml = '<span class="badge badge-gray">Belum Dinilai</span>';
      if (entry.scored_at) {
        const j1At = entry.juri1_scored_at;
        const j2At = entry.juri2_scored_at;
        const j1Val = Number(entry.juri1_final_score || 0);
        const j2Val = Number(entry.juri2_final_score || 0);
        let statusNote = "";
        if (j1At && j2At) {
          const diff = Math.abs(j1Val - j2Val).toFixed(2);
          const cmpLabel =
            j1Val > j2Val
              ? "Juri 1 lebih tinggi"
              : j2Val > j1Val
              ? "Juri 2 lebih tinggi"
              : "Nilai sama";
          statusNote = `<div class="muted" style="font-size:11px;margin-top:2px">Rata-rata 2 Juri &bull; Selisih ${diff} (${cmpLabel})</div>`;
        } else if (j1At) {
          statusNote = '<div style="margin-top:3px"><span class="badge badge-amber">Menunggu Juri 2</span></div>';
        } else if (j2At) {
          statusNote = '<div style="margin-top:3px"><span class="badge badge-amber">Menunggu Juri 1</span></div>';
        }
        compareHtml = `<strong style="font-size:15px;color:var(--navy-900)">${Number(entry.final_score).toFixed(2)}</strong>${statusNote}`;
      }

      return `
        <tr>
          <td>${rankBadge}</td>
          <td><strong>${escapeHtml(entry.participant_no || "-")}</strong></td>
          <td>
            <strong>${escapeHtml(entry.participant_name)}</strong>
            ${entry.vehicle_name ? `<div class="muted" style="font-size:12px">${escapeHtml(entry.vehicle_name)}</div>` : ""}
          </td>
          <td><span class="badge badge-blue">${escapeHtml(entry.contest_class)}</span></td>
          <td>${j1Html}</td>
          <td>${j2Html}</td>
          <td>${compareHtml}</td>
          <td class="admin-only ${state.isAdmin ? "" : "hidden"}">
            <div class="btn-group">
              <button class="btn btn-sm btn-primary" onclick="openContestScoreModal(${entry.id}, 'juri1')">Nilai Juri 1</button>
              <button class="btn btn-sm btn-amber" onclick="openContestScoreModal(${entry.id}, 'juri2')">Nilai Juri 2</button>
              <button class="btn btn-sm btn-outline" onclick="openContestEntryModal(${entry.id})">Edit</button>
              <button class="btn btn-sm btn-red" onclick="deleteContestEntry(${entry.id})">Hapus</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

function openContestEntryModal(entryId = null) {
  const form = document.getElementById("contestEntryForm");
  form.reset();
  document.getElementById("contestEntryId").value = "";
  document.getElementById("contestEntryModalTitle").textContent = "Tambah Peserta Kontes";
  if (state.contestClassFilter) {
    document.getElementById("contestClassSelect").value = state.contestClassFilter;
  }
  if (entryId) {
    const entry = state.contestEntries.find((e) => e.id === entryId);
    if (!entry) return;
    document.getElementById("contestEntryModalTitle").textContent = "Edit Peserta Kontes";
    document.getElementById("contestEntryId").value = entry.id;
    document.getElementById("contestParticipantNo").value = entry.participant_no || "";
    document.getElementById("contestParticipantName").value = entry.participant_name || "";
    document.getElementById("contestVehicleName").value = entry.vehicle_name || "";
    document.getElementById("contestClassSelect").value = entry.contest_class;
  }
  openModal("contestEntryModal");
}

async function saveContestEntry(event) {
  event.preventDefault();
  const entryId = document.getElementById("contestEntryId").value;
  const payload = {
    participant_no: document.getElementById("contestParticipantNo").value.trim(),
    participant_name: document.getElementById("contestParticipantName").value.trim(),
    vehicle_name: document.getElementById("contestVehicleName").value.trim(),
    contest_class: document.getElementById("contestClassSelect").value,
  };
  try {
    if (entryId) {
      await api(`/api/contest/entries/${entryId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast("Data peserta kontes diperbarui.");
    } else {
      await api("/api/contest/entries", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast("Peserta kontes berhasil ditambahkan.");
    }
    closeModal("contestEntryModal");
    await loadContest();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function deleteContestEntry(entryId) {
  if (!confirm("Hapus peserta kontes ini?")) return;
  try {
    await api(`/api/contest/entries/${entryId}`, { method: "DELETE" });
    showToast("Peserta kontes dihapus.");
    await loadContest();
  } catch (err) {
    showToast(err.message, true);
  }
}

function openContestScoreModal(entryId, judgeKey = "juri1") {
  const entry = state.contestEntries.find((e) => e.id === entryId);
  if (!entry) return;
  document.getElementById("contestScoreEntryId").value = entry.id;
  document.getElementById("contestScoreParticipantInfo").innerHTML =
    `<strong>${escapeHtml(entry.participant_no ? `#${entry.participant_no} - ` : "")}${escapeHtml(entry.participant_name)}</strong> (${escapeHtml(entry.contest_class)})${entry.vehicle_name ? ` — ${escapeHtml(entry.vehicle_name)}` : ""}`;
  switchContestScoreJudge(judgeKey);
  openModal("contestScoreModal");
}

function switchContestScoreJudge(judgeKey) {
  const entryId = Number(document.getElementById("contestScoreEntryId").value || 0);
  const entry = state.contestEntries.find((e) => e.id === entryId);
  if (!entry) return;
  const activeJudge = judgeKey === "juri2" ? "juri2" : "juri1";
  document.getElementById("contestScoreJudge").value = activeJudge;
  document.querySelectorAll("#contestScoreJudgeTabs .subtab").forEach((b) => {
    b.classList.toggle("active", b.dataset.judge === activeJudge);
  });
  const judgeLabel = activeJudge === "juri1" ? "Juri 1" : "Juri 2";
  document.getElementById("contestJudgeNotesLabel").textContent = `Catatan ${judgeLabel} (opsional)`;
  document.getElementById("contestJudgeNotes").value = entry[`${activeJudge}_notes`] || "";

  const rubrics = state.contestRubrics.filter(
    (r) => r.class_name === "ALL" || r.class_name === entry.contest_class
  );
  const fieldsEl = document.getElementById("contestScoreFields");
  if (rubrics.length) {
    const scores = entry[`${activeJudge}_scores`] || {};
    fieldsEl.innerHTML = rubrics
      .map((r) => {
        const val = scores[String(r.id)] ?? "";
        return `
          <div class="form-group">
            <label>${escapeHtml(r.criterion_name)} <span class="muted">(Maks: ${r.max_score})</span></label>
            ${r.description ? `<p class="muted" style="font-size:12px;margin:2px 0 6px 0;line-height:1.45">${escapeHtml(r.description)}</p>` : ""}
            <input type="number" class="contest-rubric-input" data-rubric-id="${r.id}" min="0" max="${r.max_score}" step="0.5" value="${val}" required placeholder="0 - ${r.max_score}" />
          </div>
        `;
      })
      .join("");
  } else {
    const scoredAt = entry[`${activeJudge}_scored_at`];
    const manualVal = scoredAt ? entry[`${activeJudge}_final_score`] : "";
    fieldsEl.innerHTML = `
      <div class="form-group">
        <label>Skor Manual ${judgeLabel} (0 - 100) <span class="muted">(Rubrik belum diatur)</span></label>
        <input type="number" id="contestManualScore" min="0" max="100" step="0.5" value="${manualVal}" required placeholder="0 - 100" />
      </div>
    `;
  }
}

async function saveContestScore(event) {
  event.preventDefault();
  const entryId = document.getElementById("contestScoreEntryId").value;
  const judge = document.getElementById("contestScoreJudge").value || "juri1";
  const rubricInputs = document.querySelectorAll(".contest-rubric-input");
  const payload = {
    judge,
    judge_notes: document.getElementById("contestJudgeNotes").value.trim(),
    scores: {},
  };
  if (rubricInputs.length) {
    rubricInputs.forEach((inp) => {
      payload.scores[inp.dataset.rubricId] = Number(inp.value || 0);
    });
  } else {
    payload.manual_score = Number(document.getElementById("contestManualScore")?.value || 0);
  }
  try {
    await api(`/api/contest/entries/${entryId}/score`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    showToast(`Nilai ${judge === "juri1" ? "Juri 1" : "Juri 2"} berhasil disimpan.`);
    closeModal("contestScoreModal");
    await loadContest();
  } catch (err) {
    showToast(err.message, true);
  }
}

function openContestRubricModal() {
  resetContestRubricForm();
  renderContestRubricTable();
  openModal("contestRubricModal");
}

function resetContestRubricForm() {
  document.getElementById("contestRubricForm").reset();
  document.getElementById("contestRubricId").value = "";
  document.getElementById("rubricMaxScore").value = "25";
  document.getElementById("rubricSortOrder").value = "0";
  document.getElementById("rubricSubmitBtn").textContent = "+ Tambah Kriteria";
  document.getElementById("rubricCancelEditBtn").classList.add("hidden");
}

function renderContestRubricTable() {
  const tbody = document.getElementById("contestRubricTableBody");
  if (!tbody) return;
  if (!state.contestRubrics.length) {
    tbody.innerHTML = '<tr><td colspan="4" class="muted">Belum ada kriteria rubrik.</td></tr>';
    return;
  }
  tbody.innerHTML = state.contestRubrics
    .map(
      (r) => `
      <tr>
        <td><strong>${escapeHtml(r.criterion_name)}</strong></td>
        <td>${r.class_name === "ALL" ? "Semua Kelas" : escapeHtml(r.class_name)}</td>
        <td>${r.max_score}</td>
        <td>
          <div class="btn-group">
            <button type="button" class="btn btn-sm btn-outline" onclick="editContestRubric(${r.id})">Edit</button>
            <button type="button" class="btn btn-sm btn-red" onclick="deleteContestRubric(${r.id})">Hapus</button>
          </div>
        </td>
      </tr>
    `
    )
    .join("");
}

function editContestRubric(rubricId) {
  const r = state.contestRubrics.find((item) => item.id === rubricId);
  if (!r) return;
  document.getElementById("contestRubricId").value = r.id;
  document.getElementById("rubricCriterionName").value = r.criterion_name;
  document.getElementById("rubricDescription").value = r.description || "";
  document.getElementById("rubricMaxScore").value = r.max_score;
  document.getElementById("rubricClassSelect").value = r.class_name || "ALL";
  document.getElementById("rubricSortOrder").value = r.sort_order ?? 0;
  document.getElementById("rubricSubmitBtn").textContent = "Simpan Perubahan";
  document.getElementById("rubricCancelEditBtn").classList.remove("hidden");
}

async function saveContestRubric(event) {
  event.preventDefault();
  const rubricId = document.getElementById("contestRubricId").value;
  const payload = {
    criterion_name: document.getElementById("rubricCriterionName").value.trim(),
    description: document.getElementById("rubricDescription").value.trim(),
    max_score: Number(document.getElementById("rubricMaxScore").value || 0),
    class_name: document.getElementById("rubricClassSelect").value,
    sort_order: Number(document.getElementById("rubricSortOrder").value || 0),
  };
  try {
    if (rubricId) {
      await api(`/api/contest/rubrics/${rubricId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast("Kriteria rubrik diperbarui.");
    } else {
      await api("/api/contest/rubrics", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast("Kriteria rubrik ditambahkan.");
    }
    resetContestRubricForm();
    await loadContest();
    renderContestRubricTable();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function deleteContestRubric(rubricId) {
  if (!confirm("Hapus kriteria rubrik ini? Nilai peserta akan dihitung ulang.")) return;
  try {
    await api(`/api/contest/rubrics/${rubricId}`, { method: "DELETE" });
    showToast("Kriteria rubrik dihapus.");
    await loadContest();
    renderContestRubricTable();
  } catch (err) {
    showToast(err.message, true);
  }
}

function openContestRecapModal() {
  const clsLabel = state.contestClassFilter ? `Kelas: ${state.contestClassFilter}` : "Semua Kelas";
  const rowsHtml = state.contestEntries.length
    ? state.contestEntries
        .map((entry, idx) => {
          const rank = idx + 1;
          const clsRubrics = state.contestRubrics.filter(
            (r) => r.class_name === "ALL" || r.class_name === entry.contest_class
          );
          const j1Str = formatContestJudgeCell(entry, "juri1", clsRubrics);
          const j2Str = formatContestJudgeCell(entry, "juri2", clsRubrics);
          const diffStr =
            entry.juri1_scored_at && entry.juri2_scored_at
              ? Math.abs(Number(entry.juri1_final_score || 0) - Number(entry.juri2_final_score || 0)).toFixed(2)
              : "-";
          const scoreDisplay = entry.scored_at
            ? `<strong>${Number(entry.final_score).toFixed(2)}</strong>`
            : "Belum Dinilai";
          return `
            <tr>
              <td style="text-align:center;font-weight:700">#${rank}</td>
              <td>${escapeHtml(entry.participant_no || "-")}</td>
              <td><strong>${escapeHtml(entry.participant_name)}</strong>${entry.vehicle_name ? `<div class="muted" style="font-size:11.5px">${escapeHtml(entry.vehicle_name)}</div>` : ""}</td>
              <td>${escapeHtml(entry.contest_class)}</td>
              <td style="font-size:12px">${j1Str}</td>
              <td style="font-size:12px">${j2Str}</td>
              <td style="text-align:center">${diffStr}</td>
              <td style="text-align:right">${scoreDisplay}</td>
            </tr>
          `;
        })
        .join("")
    : '<tr><td colspan="8" class="muted" style="text-align:center">Belum ada peserta kontes.</td></tr>';

  document.getElementById("contestRecapCard").innerHTML = `
    <div style="border-bottom:2px solid #0b162c;padding-bottom:10px;margin-bottom:12px">
      <h3 style="margin:0;color:#0b162c">SMK INDUSTRI NASIONAL 1 — REKAP &amp; KOMPARE PENILAIAN KONTES (JURI 1 vs JURI 2)</h3>
      <p class="muted" style="margin:4px 0 0 0;font-size:13px">${escapeHtml(clsLabel)} &bull; Urutan Tertinggi ke Terendah &bull; Dicetak pada ${escapeHtml(new Date().toLocaleString("id-ID"))}</p>
    </div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th style="width:50px;text-align:center">Rank</th>
            <th>No.</th>
            <th>Peserta / Tim &amp; Motor</th>
            <th>Kelas</th>
            <th>Nilai Juri 1</th>
            <th>Nilai Juri 2</th>
            <th style="text-align:center">Selisih</th>
            <th style="text-align:right">Skor Akhir</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
  `;
  openModal("contestRecapModal");
}

function printContestRecapPdf() {
  document.body.classList.add("printing-contest");
  window.print();
  setTimeout(() => document.body.classList.remove("printing-contest"), 500);
}

function downloadContestExcel() {
  const params = new URLSearchParams();
  if (state.contestClassFilter) params.set("class", state.contestClassFilter);
  const qs = params.toString();
  window.location.href = `/api/contest/export${qs ? `?${qs}` : ""}`;
}
