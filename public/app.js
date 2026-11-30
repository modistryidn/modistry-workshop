/* ===================================================================== *
 * ModistryIDN Workshop — Frontend application logic (vanilla JS)
 * ===================================================================== */
"use strict";

// --------------------------------------------------------------------- //
// State
// --------------------------------------------------------------------- //
const state = {
  user: null,
  technicians: [],
  intakeFiles: { intake_exterior: [], intake_interior: [], before_service: [] },
  dbCache: [],
  dbSort: { key: "tanggal_masuk", dir: "desc" },
  lightbox: { list: [], idx: 0 },
  refreshTimer: null,
};

const OPTS = {
  ext_cat: ["baik", "kusam", "baret ringan", "baret berat", "dent"],
  ext_kaca: ["baik", "retak", "pecah"],
  ext_lampu: ["all working", "ada yang mati"],
  ext_ban: ["baik", "tebal", "tipis", "perlu ganti"],
  int_dashboard: ["baik", "retak", "kusam"],
  int_kursi: ["baik", "lecet", "sobek", "bau"],
  int_karpet: ["baik", "kotor", "basah", "lecet"],
  int_ac: ["dingin", "agak hangat", "tidak dingin"],
  int_sound: ["working", "ada yang rusak", "tidak berfungsi"],
};

const STATUS_LABEL = {
  pending_sign: "Menunggu TTD",
  in_progress: "Dikerjakan",
  completed: "Selesai",
};
const FILE_LABEL = {
  intake_exterior: "Foto Exterior",
  intake_interior: "Foto Interior",
  before_service: "Foto Before-Service",
  inspection_report: "Laporan TTD",
  progress_photo: "Progress",
  invoice: "Invoice",
};

// --------------------------------------------------------------------- //
// Tiny helpers
// --------------------------------------------------------------------- //
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const isAdmin = () => state.user && state.user.role === "admin";

function esc(s) {
  if (s === null || s === undefined) return "";
  return String(s).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}
function money(n) {
  if (n === null || n === undefined || n === "") return "—";
  return "Rp " + Number(n).toLocaleString("id-ID");
}
function fmtDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso.length <= 10 ? iso + "T00:00:00" : iso);
  if (isNaN(d)) return iso;
  return d.toLocaleDateString("id-ID", { day: "2-digit", month: "short", year: "numeric" });
}
function fmtDateTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d)) return iso;
  return d.toLocaleString("id-ID", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}
function today() { return new Date().toISOString().slice(0, 10); }
function statusBadge(s) {
  return `<span class="badge b-${s}">${esc(STATUS_LABEL[s] || s)}</span>`;
}
function carName(r) {
  const merk = [r.merk, r.tipe].filter(Boolean).join(" ");
  return merk || "—";
}

// --------------------------------------------------------------------- //
// API client
// --------------------------------------------------------------------- //
async function api(method, path, body) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  if (res.status === 401) {
    state.user = null;
    showLogin();
    throw new Error("Sesi berakhir, silakan login lagi");
  }
  let data = null;
  const ct = res.headers.get("Content-Type") || "";
  if (ct.includes("application/json")) data = await res.json();
  if (!res.ok) throw new Error((data && data.error) || ("HTTP " + res.status));
  return data;
}

// Shrink big phone photos (max 2000px, JPEG) before upload: faster on mobile
// data and keeps cloud storage usage low. PDFs and small images are untouched.
async function compressImage(file) {
  if (!/^image\/(jpeg|png)$/.test(file.type) || file.size < 1.5 * 1024 * 1024) return file;
  let bmp;
  try { bmp = await createImageBitmap(file, { imageOrientation: "from-image" }); }
  catch (e) { try { bmp = await createImageBitmap(file); } catch (e2) { return file; } }
  const scale = Math.min(1, 2000 / Math.max(bmp.width, bmp.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bmp.width * scale);
  canvas.height = Math.round(bmp.height * scale);
  canvas.getContext("2d").drawImage(bmp, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise((r) => canvas.toBlob(r, "image/jpeg", 0.82));
  if (!blob || blob.size >= file.size) return file;
  return new File([blob], file.name.replace(/\.\w+$/, "") + ".jpg", { type: "image/jpeg" });
}

// 1) ask the server for an upload slot  2) send the bytes straight there
// 3) register the file against the intake.
async function uploadFile(intakeId, fileType, file, extra = {}) {
  file = await compressImage(file);
  if (file.size > 10 * 1024 * 1024) throw new Error(file.name + ": melebihi 10MB");
  const slot = await api("POST", "/api/uploads/sign", { mime: file.type, size: file.size });
  const put = await fetch(slot.upload_url, { method: "PUT", body: file, headers: { "Content-Type": file.type } });
  if (!put.ok) throw new Error("Upload " + file.name + " gagal (" + put.status + ")");
  return api("POST", "/api/uploads", {
    intake_id: intakeId,
    file_type: fileType,
    file_name: file.name,
    mime: file.type,
    size: file.size,
    path: slot.path,
    ...extra,
  });
}

// --------------------------------------------------------------------- //
// Toast / modal / lightbox
// --------------------------------------------------------------------- //
function toast(msg, type = "ok") {
  const t = document.createElement("div");
  t.className = "toast " + type;
  t.textContent = msg;
  $("#toast").appendChild(t);
  setTimeout(() => t.remove(), 3200);
}

function openModal(html) {
  $("#modal").innerHTML = html;
  $("#modal-overlay").classList.add("open");
}
function closeModal() {
  $("#modal-overlay").classList.remove("open");
  $("#modal").innerHTML = "";
}
function confirmDialog(title, msg, okLabel = "Hapus", danger = true) {
  return new Promise((resolve) => {
    openModal(`
      <div class="mh"><h3>${esc(title)}</h3><button class="x" data-act="cancel">×</button></div>
      <div class="mb"><p style="margin:0;color:var(--soft);font-size:13.5px">${esc(msg)}</p></div>
      <div class="mf"><span class="spacer"></span>
        <button class="btn ghost" data-act="cancel">Batal</button>
        <button class="btn ${danger ? "danger" : "primary"}" data-act="ok">${esc(okLabel)}</button>
      </div>`);
    $("#modal").onclick = (e) => {
      const act = e.target.dataset.act;
      if (act === "ok") { closeModal(); resolve(true); }
      else if (act === "cancel") { closeModal(); resolve(false); }
    };
  });
}

function openLightbox(list, idx) {
  state.lightbox = { list, idx };
  renderLightbox();
  $("#lightbox").classList.add("open");
}
function renderLightbox() {
  const { list, idx } = state.lightbox;
  if (!list.length) return;
  $("#lb-img").src = list[idx];
  const multi = list.length > 1;
  $("#lb-prev").style.display = multi ? "" : "none";
  $("#lb-next").style.display = multi ? "" : "none";
}
function lbStep(d) {
  const n = state.lightbox.list.length;
  state.lightbox.idx = (state.lightbox.idx + d + n) % n;
  renderLightbox();
}

// --------------------------------------------------------------------- //
// Auth + boot
// --------------------------------------------------------------------- //
function showLogin() {
  stopAutoRefresh();
  $("#app").classList.add("hidden");
  $("#login").classList.remove("hidden");
}
function showApp() {
  $("#login").classList.add("hidden");
  $("#app").classList.remove("hidden");
  $("#who").textContent = state.user.username;
  $("#who-role").innerHTML = isAdmin()
    ? '<span class="badge b-completed" style="font-size:10px">Admin</span>'
    : '<span class="badge b-in_progress" style="font-size:10px">Viewer · lihat saja</span>';
}

async function boot() {
  wireGlobals();
  applyTheme(localStorage.getItem("mdy-theme") || "dark");
  try {
    const cfg = await fetch("/api/config").then((r) => r.json());
    // Default passwords are only shown on a local install, never on the public site.
    if (cfg.mode === "local") $("#login-hint").classList.remove("hidden");
    if (cfg.setup_needed) {
      $("#login-err").textContent = "Belum ada akun admin. Set ADMIN_PASSWORD di Vercel, lalu Redeploy.";
      $("#login-err").classList.remove("hidden");
    }
  } catch (e) {}
  try {
    const me = await fetch("/api/me").then((r) => r.json());
    if (me.user) {
      state.user = me.user;
      showApp();
      await loadTechnicians();
      route();
    } else {
      showLogin();
    }
  } catch (e) {
    showLogin();
  }
}

async function loadTechnicians() {
  try {
    const d = await api("GET", "/api/technicians");
    state.technicians = d.technicians;
  } catch (e) { state.technicians = []; }
}

// --------------------------------------------------------------------- //
// Global wiring
// --------------------------------------------------------------------- //
function wireGlobals() {
  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("#login-btn");
    btn.disabled = true; btn.innerHTML = '<span class="spinner"></span> Masuk...';
    $("#login-err").classList.add("hidden");
    try {
      const d = await api("POST", "/api/login", {
        username: $("#login-user").value, password: $("#login-pass").value,
      });
      state.user = d.user;
      showApp();
      await loadTechnicians();
      location.hash = "#/dashboard";
      route();
    } catch (err) {
      $("#login-err").textContent = err.message;
      $("#login-err").classList.remove("hidden");
    } finally {
      btn.disabled = false; btn.textContent = "Masuk";
    }
  });

  $("#logout-btn").addEventListener("click", async () => {
    try { await api("POST", "/api/logout"); } catch (e) {}
    state.user = null;
    showLogin();
  });

  $("#pw-btn").addEventListener("click", openPasswordModal);

  $("#theme-toggle").addEventListener("click", () => {
    const next = document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light";
    applyTheme(next);
    localStorage.setItem("mdy-theme", next);
  });

  // sidebar (mobile)
  const closeSide = () => { $("#side").classList.remove("open"); $("#scrim").classList.remove("open"); };
  $("#hamburger").addEventListener("click", () => {
    $("#side").classList.toggle("open"); $("#scrim").classList.toggle("open");
  });
  $("#scrim").addEventListener("click", closeSide);
  $$("#nav button").forEach((b) => b.addEventListener("click", () => {
    location.hash = "#/" + b.dataset.view; closeSide();
  }));

  // modal overlay close on backdrop
  $("#modal-overlay").addEventListener("click", (e) => {
    if (e.target.id === "modal-overlay") closeModal();
  });

  // lightbox
  $("#lb-close").addEventListener("click", () => $("#lightbox").classList.remove("open"));
  $("#lb-prev").addEventListener("click", () => lbStep(-1));
  $("#lb-next").addEventListener("click", () => lbStep(1));
  $("#lightbox").addEventListener("click", (e) => { if (e.target.id === "lightbox") $("#lightbox").classList.remove("open"); });
  document.addEventListener("keydown", (e) => {
    if ($("#lightbox").classList.contains("open")) {
      if (e.key === "Escape") $("#lightbox").classList.remove("open");
      if (e.key === "ArrowLeft") lbStep(-1);
      if (e.key === "ArrowRight") lbStep(1);
    }
    if (e.key === "Escape" && $("#modal-overlay").classList.contains("open")) closeModal();
  });

  window.addEventListener("hashchange", route);
}

function openPasswordModal() {
  openModal(`
    <div class="mh"><h3>Ganti Password</h3><button class="x" data-x>×</button></div>
    <div class="mb">
      <div class="field" style="margin-bottom:12px"><label>Password lama</label><input id="pw-old" type="password" autocomplete="current-password" /></div>
      <div class="field" style="margin-bottom:12px"><label>Password baru (min. 6 karakter)</label><input id="pw-new" type="password" autocomplete="new-password" /></div>
      <div class="field"><label>Ulangi password baru</label><input id="pw-new2" type="password" autocomplete="new-password" /></div>
    </div>
    <div class="mf"><span class="spacer"></span><button class="btn ghost" data-x>Batal</button>
      <button class="btn primary" id="pw-save">Simpan</button></div>`);
  $$("[data-x]").forEach((b) => b.addEventListener("click", closeModal));
  $("#pw-save").addEventListener("click", async () => {
    if ($("#pw-new").value !== $("#pw-new2").value) { toast("Password baru tidak sama", "err"); return; }
    try {
      await api("POST", "/api/password", { old: $("#pw-old").value, new: $("#pw-new").value });
      closeModal(); toast("Password diganti. Perangkat lain otomatis keluar.");
    } catch (e) { toast(e.message, "err"); }
  });
}

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  $("#theme-toggle").textContent = theme === "light" ? "🌙 Mode gelap" : "☀️ Mode terang";
}

// --------------------------------------------------------------------- //
// Router
// --------------------------------------------------------------------- //
function setActiveNav(view) {
  $$("#nav button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
}
function setTitle(title, desc) {
  $("#page-title").textContent = title;
  $("#page-desc").textContent = desc || "";
}
function setActions(html) { $("#topbar-actions").innerHTML = html || ""; }

function stopAutoRefresh() {
  if (state.refreshTimer) { clearInterval(state.refreshTimer); state.refreshTimer = null; }
}
function startAutoRefresh(fn) {
  stopAutoRefresh();
  state.refreshTimer = setInterval(() => { if (!document.hidden) fn(); }, 25000);
}

function route() {
  if (!state.user) { showLogin(); return; }
  stopAutoRefresh();
  setActions("");
  const hash = location.hash || "#/dashboard";
  const parts = hash.replace(/^#\//, "").split("/");
  const view = parts[0] || "dashboard";

  if (view === "detail") { setActiveNav("database"); renderDetail(parts[1]); return; }
  setActiveNav(view);
  ({
    dashboard: renderDashboard,
    intake: renderIntakeForm,
    database: renderDatabase,
    technicians: renderTechnicians,
    backup: renderBackup,
  }[view] || renderDashboard)();
}

function contentLoading() {
  $("#content").innerHTML = '<div class="loading-page"><span class="spinner" style="border-color:rgba(127,127,127,.4);border-top-color:var(--accent)"></span></div>';
}

// --------------------------------------------------------------------- //
// Dashboard
// --------------------------------------------------------------------- //
async function renderDashboard() {
  setTitle("Dashboard", "Ringkasan workshop hari ini");
  contentLoading();
  let s;
  try { s = await api("GET", "/api/stats"); }
  catch (e) { $("#content").innerHTML = errBox(e.message); return; }

  $("#ct-db").textContent = s.total;

  const kpi = (l, v, sub, accent) => `
    <div class="kpi ${accent ? "accent" : ""}"><div class="l">${l}</div>
      <div class="v">${v}</div><div class="s">${sub || ""}</div></div>`;

  const todayRows = s.today_intakes.length
    ? s.today_intakes.map(intakeRow).join("")
    : emptyRow("Belum ada mobil masuk hari ini");
  const pendingRows = s.recent.filter((r) => r.status === "pending_sign");

  $("#content").innerHTML = `
    <div class="kgrid">
      ${kpi("Masuk Hari Ini", s.today, fmtDate(today()), true)}
      ${kpi("Menunggu TTD", s.by_status.pending_sign, "perlu tanda tangan")}
      ${kpi("Sedang Dikerjakan", s.by_status.in_progress, "dalam proses")}
      ${kpi("Total Selesai", s.by_status.completed, "arsip")}
    </div>

    ${pendingRows.length ? `
    <div class="panel">
      <div class="ph"><h3>⚠️ Tugas Tertunda — Perlu Tanda Tangan</h3></div>
      <div class="tbl-wrap"><table class="tbl"><tbody>
        ${pendingRows.map(intakeRow).join("")}
      </tbody></table></div>
    </div>` : ""}

    <div class="panel">
      <div class="ph"><h3>Mobil Masuk Hari Ini</h3><span class="spacer"></span>
        ${isAdmin() ? '<button class="btn primary sm" onclick="location.hash=\'#/intake\'">+ Intake Baru</button>' : ""}
      </div>
      <div class="tbl-wrap"><table class="tbl">
        <thead><tr><th>ID</th><th>Customer</th><th>Mobil</th><th>Plat</th><th>Status</th><th></th></tr></thead>
        <tbody>${todayRows}</tbody>
      </table></div>
    </div>

    <div class="panel">
      <div class="ph"><h3>Aktivitas Terbaru</h3></div>
      <div class="tbl-wrap"><table class="tbl">
        <thead><tr><th>ID</th><th>Customer</th><th>Mobil</th><th>Plat</th><th>Status</th><th></th></tr></thead>
        <tbody>${s.recent.length ? s.recent.map(intakeRow).join("") : emptyRow("Belum ada data")}</tbody>
      </table></div>
    </div>`;

  bindRowLinks();
  startAutoRefresh(renderDashboard);
}

function intakeRow(r) {
  return `<tr class="row-link" data-id="${r.id}">
    <td><span class="code">${esc(r.code)}</span></td>
    <td class="name">${esc(r.nama)}</td>
    <td>${esc(carName(r))}</td>
    <td>${esc(r.nomor_plat)}</td>
    <td>${statusBadge(r.status)}</td>
    <td class="actions"><button class="btn ghost sm" data-id="${r.id}">Lihat ›</button></td>
  </tr>`;
}
function emptyRow(msg) {
  return `<tr><td colspan="6"><div class="empty"><div class="big">📭</div>${esc(msg)}</div></td></tr>`;
}
function errBox(msg) {
  return `<div class="panel"><div class="pb"><div class="empty"><div class="big">⚠️</div>${esc(msg)}</div></div></div>`;
}
function bindRowLinks() {
  $$(".row-link").forEach((tr) => tr.addEventListener("click", () => {
    location.hash = "#/detail/" + tr.dataset.id;
  }));
}

// --------------------------------------------------------------------- //
// Intake & Inspection form
// --------------------------------------------------------------------- //
function selectField(name, label, opts, required) {
  const o = ['<option value="">— pilih —</option>']
    .concat(opts.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`)).join("");
  return `<div class="field"><label>${esc(label)}${required ? ' <span class="req">*</span>' : ""}</label>
    <select name="${name}">${o}</select></div>`;
}
function techOptions(selected) {
  return ['<option value="">— pilih teknisi —</option>'].concat(
    state.technicians.filter((t) => t.active || t.id == selected).map((t) =>
      `<option value="${t.id}" ${t.id == selected ? "selected" : ""}>${esc(t.nama)}</option>`)
  ).join("");
}

function renderIntakeForm() {
  if (!isAdmin()) { $("#content").innerHTML = viewerNote(); setTitle("Intake Baru", ""); return; }
  setTitle("Intake & Inspeksi", "Form data kendaraan masuk");
  state.intakeFiles = { intake_exterior: [], intake_interior: [], before_service: [] };

  $("#content").innerHTML = `
  <form id="intake-form" class="content narrow" style="padding:0">
    <!-- Customer -->
    <div class="panel"><div class="ph"><h3>👤 Data Customer</h3></div><div class="pb">
      <div class="fgrid">
        <div class="field"><label>Nama Customer <span class="req">*</span></label><input name="nama" required /></div>
        <div class="field"><label>Nomor Telepon <span class="req">*</span></label><input name="telepon" inputmode="tel" required /></div>
        <div class="field"><label>Email</label><input name="email" type="email" /></div>
        <div class="field"><label>Alamat</label><input name="alamat" /></div>
      </div>
    </div></div>

    <!-- Vehicle -->
    <div class="panel"><div class="ph"><h3>🚗 Data Kendaraan</h3></div><div class="pb">
      <div class="fgrid">
        <div class="field"><label>Nomor Plat <span class="req">*</span></label><input name="nomor_plat" style="text-transform:uppercase" required /></div>
        <div class="field"><label>Merk &amp; Tipe Mobil <span class="req">*</span></label><input name="merk" placeholder="cth: Lexus RX 300" required /></div>
        <div class="field"><label>Kilometer Masuk <span class="req">*</span></label><input name="km_masuk" type="number" min="0" inputmode="numeric" required /></div>
        <div class="field"><label>Warna Mobil</label><input name="warna" /></div>
        <div class="field"><label>Tahun Produksi</label><input name="tahun" inputmode="numeric" /></div>
        <div class="field"></div>
      </div>
    </div></div>

    <!-- Intake details -->
    <div class="panel"><div class="ph"><h3>📋 Detail Masuk</h3></div><div class="pb">
      <div class="fgrid">
        <div class="field"><label>Tanggal Masuk <span class="req">*</span></label><input name="tanggal_masuk" type="date" value="${today()}" required /></div>
        <div class="field"><label>Jam Masuk</label><input name="jam_masuk" type="time" /></div>
      </div>
      ${uploaderBlock("intake_exterior", "Foto Kendaraan Exterior", "minimal 3 foto", true)}
      ${uploaderBlock("intake_interior", "Foto Kendaraan Interior", "minimal 2 foto", true)}
      ${uploaderBlock("before_service", "Foto Before-Service / Detail Kerusakan", "minimal 1 foto", true)}
    </div></div>

    <!-- Exterior inspection -->
    <div class="panel"><div class="ph"><h3>🔍 Inspeksi Exterior</h3></div><div class="pb">
      <div class="fgrid">
        ${selectField("ext_cat", "Kondisi Cat", OPTS.ext_cat)}
        ${selectField("ext_kaca", "Kondisi Kaca", OPTS.ext_kaca)}
        ${selectField("ext_lampu", "Kondisi Lampu", OPTS.ext_lampu)}
        ${selectField("ext_ban", "Kondisi Ban", OPTS.ext_ban)}
        <div class="field full"><label>Catatan Exterior</label><textarea name="ext_notes"></textarea></div>
      </div>
    </div></div>

    <!-- Interior inspection -->
    <div class="panel"><div class="ph"><h3>🪑 Inspeksi Interior</h3></div><div class="pb">
      <div class="fgrid">
        ${selectField("int_dashboard", "Kondisi Dashboard", OPTS.int_dashboard)}
        ${selectField("int_kursi", "Kondisi Kursi", OPTS.int_kursi)}
        ${selectField("int_karpet", "Kondisi Karpet", OPTS.int_karpet)}
        ${selectField("int_ac", "Kondisi AC", OPTS.int_ac)}
        ${selectField("int_sound", "Kondisi Sound System", OPTS.int_sound)}
        <div class="field"></div>
        <div class="field full"><label>Catatan Interior</label><textarea name="int_notes"></textarea></div>
      </div>
    </div></div>

    <!-- Work scope -->
    <div class="panel"><div class="ph"><h3>🛠️ Lingkup Pekerjaan</h3></div><div class="pb">
      <div class="fgrid">
        <div class="field full"><label>Pekerjaan yang Akan Dilakukan</label>
          <textarea name="work_scope" placeholder="Daftar detail pekerjaan, satu per baris..." style="min-height:90px"></textarea></div>
        <div class="field"><label>Handle by / Teknisi</label><select name="assigned_technician_id">${techOptions()}</select></div>
        <div class="field"><label>Estimasi Waktu Pengerjaan</label><input name="est_time" placeholder="cth: 5 hari kerja" /></div>
        <div class="field"><label>Estimasi Biaya (Rp)</label><input name="est_cost" type="number" min="0" inputmode="numeric" /></div>
      </div>
    </div></div>

    <div style="display:flex;gap:10px;justify-content:flex-end;margin-bottom:40px">
      <button type="button" class="btn ghost" onclick="location.hash='#/dashboard'">Batal</button>
      <button type="submit" class="btn primary" id="submit-intake">✓ Simpan & Buat ID</button>
    </div>
  </form>`;

  ["intake_exterior", "intake_interior", "before_service"].forEach(wireUploader);
  $("#intake-form").addEventListener("submit", submitIntake);
}

function uploaderBlock(key, label, hint, required) {
  return `<div class="field full form-section" style="margin-top:6px">
    <label>${esc(label)}${required ? ' <span class="req">*</span>' : ""}
      <span class="count-pill" id="cnt-${key}">0 foto</span></label>
    <div class="uploader" id="up-${key}">
      <input type="file" id="file-${key}" accept="image/jpeg,image/png" multiple style="display:none" />
      <label for="file-${key}">📷 Pilih foto</label>
      <div class="u-hint">${esc(hint)} · JPG/PNG · maks 10MB/foto · bisa pilih banyak sekaligus</div>
      <div class="thumbs" id="thumbs-${key}"></div>
    </div>
  </div>`;
}

function wireUploader(key) {
  const input = $("#file-" + key);
  const zone = $("#up-" + key);
  input.addEventListener("change", () => { addFiles(key, input.files); input.value = ""; });
  ["dragover", "dragenter"].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.add("drag"); }));
  ["dragleave", "drop"].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.remove("drag"); }));
  zone.addEventListener("drop", (e) => { if (e.dataTransfer.files) addFiles(key, e.dataTransfer.files); });
}

function addFiles(key, fileList) {
  for (const f of fileList) {
    if (!["image/jpeg", "image/png"].includes(f.type)) { toast(`${f.name}: harus JPG/PNG`, "err"); continue; }
    if (f.size > 10 * 1024 * 1024) { toast(`${f.name}: melebihi 10MB`, "err"); continue; }
    state.intakeFiles[key].push(f);
  }
  renderThumbs(key);
}
function renderThumbs(key) {
  const wrap = $("#thumbs-" + key);
  const files = state.intakeFiles[key];
  // revoke old URLs to prevent memory leak
  $$("img", wrap).forEach((img) => { if (img.src.startsWith("blob:")) URL.revokeObjectURL(img.src); });
  wrap.innerHTML = files.map((f, i) => `
    <div class="thumb"><img src="${URL.createObjectURL(f)}" alt="" />
      <button type="button" class="rm" data-key="${key}" data-i="${i}">×</button></div>`).join("");
  $$(".rm", wrap).forEach((b) => b.addEventListener("click", () => {
    state.intakeFiles[key].splice(Number(b.dataset.i), 1); renderThumbs(key);
  }));
  const cnt = $("#cnt-" + key);
  cnt.textContent = files.length + " foto";
  const mins = { intake_exterior: 3, intake_interior: 2, before_service: 1 };
  cnt.className = "count-pill" + (files.length >= mins[key] ? " ok" : "");
}

async function submitIntake(e) {
  e.preventDefault();
  const form = e.target;
  const fd = new FormData(form);
  const data = Object.fromEntries(fd.entries());

  // validation
  $$(".field.invalid", form).forEach((f) => f.classList.remove("invalid"));
  const required = { nama: "Nama customer", telepon: "Nomor telepon", nomor_plat: "Nomor plat", merk: "Merk & tipe", km_masuk: "Kilometer masuk" };
  let firstBad = null;
  for (const [k, label] of Object.entries(required)) {
    if (!String(data[k] || "").trim()) {
      const fld = form.querySelector(`[name="${k}"]`).closest(".field");
      fld.classList.add("invalid"); firstBad = firstBad || fld;
    }
  }
  const mins = { intake_exterior: 3, intake_interior: 2, before_service: 1 };
  const labels = { intake_exterior: "exterior (min 3)", intake_interior: "interior (min 2)", before_service: "before-service (min 1)" };
  let photoErr = null;
  for (const key of Object.keys(mins)) {
    if (state.intakeFiles[key].length < mins[key]) photoErr = photoErr || labels[key];
  }
  if (firstBad) { firstBad.scrollIntoView({ behavior: "smooth", block: "center" }); toast("Lengkapi field wajib (*)", "err"); return; }
  if (photoErr) { toast("Foto kurang: " + photoErr, "err"); return; }

  const btn = $("#submit-intake");
  btn.disabled = true; btn.innerHTML = '<span class="spinner"></span> Menyimpan...';
  try {
    const created = await api("POST", "/api/intakes", data);
    const id = created.id;
    // upload photos
    const all = [];
    for (const key of Object.keys(state.intakeFiles))
      for (const f of state.intakeFiles[key]) all.push({ key, f });
    let done = 0, failed = 0;
    for (const { key, f } of all) {
      btn.innerHTML = `<span class="spinner"></span> Upload foto ${++done}/${all.length}...`;
      try { await uploadFile(id, key, f); } catch (err) { failed++; }
    }
    intakeSuccess(created, failed);
  } catch (err) {
    toast(err.message, "err");
    btn.disabled = false; btn.innerHTML = "✓ Simpan & Buat ID";
  }
}

function intakeSuccess(created, failed) {
  setActions("");
  $("#content").innerHTML = `
    <div class="panel" style="max-width:560px;margin:30px auto;text-align:center">
      <div class="pb" style="padding:36px 28px">
        <div style="font-size:54px">✅</div>
        <h2 style="margin:10px 0 4px">Intake Berhasil Dibuat</h2>
        <p style="color:var(--muted);margin:0 0 18px">Data kendaraan tersimpan${failed ? ` · ${failed} foto gagal diupload` : ""}.</p>
        <div style="font-family:var(--mono);font-size:26px;font-weight:800;color:var(--accent2);letter-spacing:1px;margin-bottom:6px">${esc(created.code)}</div>
        <div style="color:var(--muted);font-size:12px;margin-bottom:24px">ID unik · simpan untuk referensi</div>
        <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap">
          <button class="btn primary" onclick="location.hash='#/detail/${created.id}'">Buka Detail & Cetak Laporan</button>
          <button class="btn" onclick="location.hash='#/intake'">+ Intake Lain</button>
          <button class="btn ghost" onclick="location.hash='#/database'">Ke Database</button>
        </div>
      </div>
    </div>`;
}

function viewerNote() {
  return `<div class="panel"><div class="pb"><div class="empty"><div class="big">🔒</div>
    Akun <b>Viewer</b> hanya bisa melihat data. Hubungi admin untuk membuat intake atau mengubah data.</div></div></div>`;
}

// --------------------------------------------------------------------- //
// Database list
// --------------------------------------------------------------------- //
async function renderDatabase() {
  setTitle("Database Customer", "Semua data kendaraan & customer");
  if (!$("#db-filters")) {
    $("#content").innerHTML = `
      <div class="panel"><div class="ph" style="gap:8px">
        <div class="filters" id="db-filters">
          <input class="search-in" id="f-q" placeholder="🔍 Cari nama / plat / merk / ID..." />
          <select id="f-status">
            <option value="">Semua status</option>
            <option value="pending_sign">Menunggu TTD</option>
            <option value="in_progress">Dikerjakan</option>
            <option value="completed">Selesai</option>
          </select>
          <select id="f-tech"><option value="">Semua teknisi</option>${
            state.technicians.map((t) => `<option value="${t.id}">${esc(t.nama)}</option>`).join("")
          }</select>
          <input type="date" id="f-from" title="Dari tanggal" />
          <input type="date" id="f-to" title="Sampai tanggal" />
          <button class="btn ghost sm" id="f-reset">Reset</button>
        </div>
        <span class="spacer"></span>
        ${isAdmin() ? '<button class="btn primary sm" onclick="location.hash=\'#/intake\'">+ Intake Baru</button>' : ""}
      </div>
      <div class="pb flush" id="db-table"></div></div>`;
    let timer;
    $("#f-q").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(loadDatabase, 300); });
    ["f-status", "f-tech", "f-from", "f-to"].forEach((id) => $("#" + id).addEventListener("change", loadDatabase));
    $("#f-reset").addEventListener("click", () => {
      ["f-q", "f-status", "f-tech", "f-from", "f-to"].forEach((id) => ($("#" + id).value = ""));
      loadDatabase();
    });
  }
  loadDatabase();
  startAutoRefresh(loadDatabase);
}

async function loadDatabase() {
  const q = new URLSearchParams();
  const map = { q: "f-q", status: "f-status", technician: "f-tech", from: "f-from", to: "f-to" };
  for (const [param, id] of Object.entries(map)) { const v = $("#" + id) && $("#" + id).value; if (v) q.set(param, v); }
  const tbl = $("#db-table");
  if (tbl) tbl.innerHTML = '<div class="loading-page"><span class="spinner" style="border-color:rgba(127,127,127,.4);border-top-color:var(--accent)"></span></div>';
  try {
    const d = await api("GET", "/api/intakes?" + q.toString());
    state.dbCache = d.intakes;
    $("#ct-db").textContent = d.intakes.length;
    drawDatabaseTable();
  } catch (e) { if (tbl) tbl.innerHTML = errBox(e.message); }
}

function drawDatabaseTable() {
  const { key, dir } = state.dbSort;
  const rows = [...state.dbCache].sort((a, b) => {
    let x = a[key], y = b[key];
    if (key === "est_cost") { x = x || 0; y = y || 0; return dir === "asc" ? x - y : y - x; }
    x = String(x || "").toLowerCase(); y = String(y || "").toLowerCase();
    return dir === "asc" ? x.localeCompare(y) : y.localeCompare(x);
  });
  const arrow = (k) => state.dbSort.key === k ? (dir === "asc" ? " ▲" : " ▼") : "";
  const body = rows.length ? rows.map((r) => `
    <tr class="row-link" data-id="${r.id}">
      <td><span class="code">${esc(r.code)}</span></td>
      <td>${fmtDate(r.tanggal_masuk)}</td>
      <td class="name">${esc(r.nama)}</td>
      <td>${esc(r.nomor_plat)}</td>
      <td>${esc(carName(r))}</td>
      <td>${esc(r.technician || "—")}</td>
      <td>${statusBadge(r.status)}</td>
      <td class="actions">
        <button class="btn ghost sm" data-id="${r.id}">Detail</button>
        ${isAdmin() ? `<button class="btn ghost sm" data-del="${r.id}" data-code="${esc(r.code)}" style="color:var(--bad)">Hapus</button>` : ""}
      </td>
    </tr>`).join("")
    : `<tr><td colspan="8"><div class="empty"><div class="big">🔍</div>Tidak ada data yang cocok</div></td></tr>`;

  $("#db-table").innerHTML = `<div class="tbl-wrap"><table class="tbl">
    <thead><tr>
      <th>ID</th>
      <th class="sortable" data-sort="tanggal_masuk">Tgl Masuk${arrow("tanggal_masuk")}</th>
      <th class="sortable" data-sort="nama">Customer${arrow("nama")}</th>
      <th class="sortable" data-sort="nomor_plat">Plat${arrow("nomor_plat")}</th>
      <th>Mobil</th><th>Teknisi</th>
      <th class="sortable" data-sort="status">Status${arrow("status")}</th>
      <th></th>
    </tr></thead><tbody>${body}</tbody></table></div>`;

  $$("#db-table th.sortable").forEach((th) => th.addEventListener("click", () => {
    const k = th.dataset.sort;
    state.dbSort = { key: k, dir: state.dbSort.key === k && state.dbSort.dir === "asc" ? "desc" : "asc" };
    drawDatabaseTable();
  }));
  $$("#db-table .row-link").forEach((tr) => tr.addEventListener("click", (e) => {
    if (e.target.dataset.del !== undefined) {
      e.stopPropagation(); deleteIntake(e.target.dataset.del, e.target.dataset.code); return;
    }
    location.hash = "#/detail/" + tr.dataset.id;
  }));
}

async function deleteIntake(id, code) {
  const ok = await confirmDialog("Hapus Data?", `Hapus intake ${code} beserta semua foto & dokumennya? Tindakan ini tidak bisa dibatalkan.`);
  if (!ok) return;
  try { await api("DELETE", "/api/intakes/" + id); toast("Data dihapus"); loadDatabase(); }
  catch (e) { toast(e.message, "err"); }
}

// --------------------------------------------------------------------- //
// Customer Detail Hub
// --------------------------------------------------------------------- //
async function renderDetail(id) {
  setTitle("Detail Customer", "");
  contentLoading();
  let intake;
  try { intake = (await api("GET", "/api/intakes/" + id)).intake; }
  catch (e) { $("#content").innerHTML = errBox(e.message); return; }
  state.currentIntake = intake;

  const tab = (location.hash.split("?tab=")[1]) || "inspeksi";
  setActions(`<button class="btn ghost sm" onclick="location.hash='#/database'">‹ Database</button>`);

  $("#content").innerHTML = `
    <div class="detail-head">
      <div>
        <div class="car-name">${esc(intake.nama)} — ${esc(carName(intake))}</div>
        <div class="sub"><span class="code">${esc(intake.code)}</span> · Plat ${esc(intake.nomor_plat)} · Masuk ${fmtDate(intake.tanggal_masuk)}</div>
      </div>
      <div class="spacer"></div>
      <div>${statusBadge(intake.status)}</div>
    </div>

    <div class="flow">
      ${flowStep("Intake", true, false)}<span class="arr">→</span>
      ${flowStep("TTD Laporan", intake.signed || intake.status !== "pending_sign", intake.status === "pending_sign")}<span class="arr">→</span>
      ${flowStep("Dikerjakan", intake.status === "completed", intake.status === "in_progress")}<span class="arr">→</span>
      ${flowStep("Selesai", intake.status === "completed", false)}
    </div>

    <div class="tabs">
      <button data-tab="inspeksi" class="${tab === "inspeksi" ? "active" : ""}">📋 Inspeksi & Laporan</button>
      <button data-tab="progress" class="${tab === "progress" ? "active" : ""}">📸 Progress & Foto</button>
      <button data-tab="invoice" class="${tab === "invoice" ? "active" : ""}">🧾 Invoice & Selesai</button>
    </div>
    <div id="tab-body"></div>`;

  $$(".tabs button").forEach((b) => b.addEventListener("click", () => {
    history.replaceState(null, "", `#/detail/${id}?tab=${b.dataset.tab}`);
    $$(".tabs button").forEach((x) => x.classList.toggle("active", x === b));
    drawTab(b.dataset.tab);
  }));
  drawTab(tab);
}

function flowStep(label, done, active) {
  return `<div class="step ${done ? "done" : ""} ${active ? "active" : ""}">
    <span class="dot">${done ? "✓" : "•"}</span>${esc(label)}</div>`;
}

function drawTab(tab) {
  const i = state.currentIntake;
  if (tab === "progress") return drawProgressTab(i);
  if (tab === "invoice") return drawInvoiceTab(i);
  return drawInspeksiTab(i);
}

function uploadsByType(intake, type) {
  return intake.uploads.filter((u) => u.file_type === type);
}
function photoGallery(uploads, deletable) {
  if (!uploads.length) return '<div style="color:var(--muted);font-size:12.5px;padding:6px 0">Belum ada foto.</div>';
  return `<div class="gallery">${uploads.map((u) => `
    <div class="gcard">
      <img class="gimg" src="/api/files/${u.id}" alt="${esc(u.file_name)}" />
      <div class="gmeta">
        ${u.caption ? `<div class="cap">${esc(u.caption)}</div>` : ""}
        <div class="sub">
          <span>${esc(u.technician_nama || "")}${u.progress_date ? " · " + fmtDate(u.progress_date) : ""}</span>
          ${deletable && isAdmin() ? `<button class="rm" data-del-up="${u.id}">hapus</button>` : ""}
        </div>
      </div>
    </div>`).join("")}</div>`;
}
// Binds every gallery inside `root`. Each image's lightbox list is derived from
// its own .gallery container, so multiple galleries in one panel stay correct.
function bindGallery(root) {
  $$(".gimg", root).forEach((img) => {
    img.onclick = () => {
      const imgs = $$(".gimg", img.closest(".gallery"));
      openLightbox(imgs.map((x) => x.getAttribute("src")), imgs.indexOf(img));
    };
  });
  $$("[data-del-up]", root).forEach((b) => b.addEventListener("click", async () => {
    const ok = await confirmDialog("Hapus Foto?", "Foto ini akan dihapus permanen.");
    if (!ok) return;
    try { await api("DELETE", "/api/uploads/" + b.dataset.delUp); toast("Foto dihapus"); reloadDetail(); }
    catch (e) { toast(e.message, "err"); }
  }));
}
async function reloadDetail() {
  const id = state.currentIntake.id;
  const tab = (location.hash.split("?tab=")[1]) || "inspeksi";
  state.currentIntake = (await api("GET", "/api/intakes/" + id)).intake;
  // refresh header status + flow by re-rendering whole detail
  await renderDetail(id);
  const btn = $(`.tabs button[data-tab="${tab}"]`);
  if (btn) btn.click();
}

// ---- Tab A: Inspeksi & Laporan ---- //
function drawInspeksiTab(i) {
  const insp = (label, val) => `<div class="item"><span class="k">${esc(label)}</span><b>${esc(val || "—")}</b></div>`;
  const ext = uploadsByType(i, "intake_exterior");
  const inter = uploadsByType(i, "intake_interior");
  const before = uploadsByType(i, "before_service");
  const report = uploadsByType(i, "inspection_report");

  $("#tab-body").innerHTML = `
    <div class="panel"><div class="ph"><h3>Data Customer & Kendaraan</h3><span class="spacer"></span>
      ${isAdmin() ? '<button class="btn sm" id="edit-intake">✎ Edit</button>' : ""}</div>
      <div class="pb"><div class="insp-grid">
        <dl class="dl">
          <dt>Nama</dt><dd>${esc(i.nama)}</dd>
          <dt>Telepon</dt><dd>${esc(i.telepon)}</dd>
          <dt>Email</dt><dd>${esc(i.email || "—")}</dd>
          <dt>Alamat</dt><dd>${esc(i.alamat || "—")}</dd>
        </dl>
        <dl class="dl">
          <dt>Plat</dt><dd>${esc(i.nomor_plat)}</dd>
          <dt>Merk / Tipe</dt><dd>${esc(carName(i))}</dd>
          <dt>Kilometer</dt><dd>${i.km_masuk != null ? Number(i.km_masuk).toLocaleString("id-ID") + " km" : "—"}</dd>
          <dt>Tahun / Warna</dt><dd>${esc(i.tahun || "—")} / ${esc(i.warna || "—")}</dd>
        </dl>
      </div></div></div>

    <div class="panel"><div class="ph"><h3>Hasil Inspeksi</h3></div><div class="pb">
      <div class="section-title">Exterior</div>
      <div class="insp-grid">
        ${insp("Kondisi Cat", i.ext_cat)}${insp("Kondisi Kaca", i.ext_kaca)}
        ${insp("Kondisi Lampu", i.ext_lampu)}${insp("Kondisi Ban", i.ext_ban)}
      </div>
      ${i.ext_notes ? `<div class="note-box" style="margin-top:10px">${esc(i.ext_notes)}</div>` : ""}
      <div class="section-title" style="margin-top:18px">Interior</div>
      <div class="insp-grid">
        ${insp("Dashboard", i.int_dashboard)}${insp("Kursi", i.int_kursi)}
        ${insp("Karpet", i.int_karpet)}${insp("AC", i.int_ac)}
        ${insp("Sound System", i.int_sound)}
      </div>
      ${i.int_notes ? `<div class="note-box" style="margin-top:10px">${esc(i.int_notes)}</div>` : ""}
    </div></div>

    <div class="panel"><div class="ph"><h3>Lingkup Pekerjaan</h3></div><div class="pb">
      <div class="note-box">${esc(i.work_scope || "—")}</div>
      <div class="insp-grid" style="margin-top:12px">
        ${insp("Teknisi", i.technician)}${insp("Estimasi Waktu", i.est_time)}
        ${insp("Estimasi Biaya", money(i.est_cost))}
      </div>
    </div></div>

    <div class="panel"><div class="ph"><h3>Foto Kondisi Masuk</h3></div><div class="pb" id="intake-photos">
      <div class="section-title">Exterior (${ext.length})</div>${photoGallery(ext, false)}
      <div class="section-title" style="margin-top:14px">Interior (${inter.length})</div>${photoGallery(inter, false)}
      <div class="section-title" style="margin-top:14px">Before-Service (${before.length})</div>${photoGallery(before, false)}
    </div></div>

    <div class="panel"><div class="ph"><h3>📝 Laporan Inspeksi & Tanda Tangan</h3>
      <span class="spacer"></span>
      ${report.length ? '<span class="badge b-completed">Sudah TTD ✓</span>' : '<span class="badge b-pending_sign">Belum TTD</span>'}
    </div><div class="pb">
      <p style="color:var(--soft);font-size:13px;margin:0 0 14px">
        1. Cetak laporan → 2. Customer & pihak Modistry tanda tangan → 3. Upload kembali file yang sudah ditandatangani.
      </p>
      <div style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:16px">
        <button class="btn primary" id="print-btn">🖨️ Cetak Laporan (PDF)</button>
        ${isAdmin() ? `<label class="btn" style="cursor:pointer">⬆️ Upload Laporan TTD
          <input type="file" id="sign-upload" accept="image/jpeg,image/png,application/pdf" style="display:none" /></label>` : ""}
      </div>
      <div id="report-files">${report.map((u) => fileRow(u, isAdmin())).join("")}</div>
    </div></div>`;

  // bind
  if (isAdmin()) $("#edit-intake").addEventListener("click", () => openEditModal(i));
  $("#print-btn").addEventListener("click", () => printReport(i));
  bindGallery($("#intake-photos"));
  bindFileRows($("#report-files"));
  const su = $("#sign-upload");
  if (su) su.addEventListener("change", () => handleSingleUpload(su, "inspection_report", "Laporan TTD"));
}

function fileRow(u, deletable) {
  const isPdf = u.mime === "application/pdf";
  return `<div class="file-row">
    <div class="ficon">${isPdf ? "📄" : "🖼️"}</div>
    <div class="fmeta"><b>${esc(FILE_LABEL[u.file_type] || "File")}: ${esc(u.file_name)}</b>
      <span>${esc(fmtDateTime(u.uploaded_at))} · ${(u.size / 1024 / 1024).toFixed(2)} MB · oleh ${esc(u.uploaded_by || "—")}</span></div>
    <a class="btn ghost sm" href="/api/files/${u.id}" target="_blank">Lihat</a>
    <a class="btn ghost sm" href="/api/files/${u.id}?download=1">Unduh</a>
    ${deletable ? `<button class="btn ghost sm" data-del-file="${u.id}" style="color:var(--bad)">Hapus</button>` : ""}
  </div>`;
}
function bindFileRows(root) {
  $$("[data-del-file]", root).forEach((b) => b.addEventListener("click", async () => {
    const ok = await confirmDialog("Hapus File?", "File ini akan dihapus permanen.");
    if (!ok) return;
    try { await api("DELETE", "/api/uploads/" + b.dataset.delFile); toast("File dihapus"); reloadDetail(); }
    catch (e) { toast(e.message, "err"); }
  }));
}

async function handleSingleUpload(input, fileType, label, extra = {}) {
  const file = input.files[0];
  input.value = "";
  if (!file) return;
  if (!["image/jpeg", "image/png", "application/pdf"].includes(file.type)) { toast("Format harus JPG, PNG, atau PDF", "err"); return; }
  if (file.size > 10 * 1024 * 1024) { toast("File melebihi 10MB", "err"); return; }
  toast("Mengupload " + label + "...");
  try { await uploadFile(state.currentIntake.id, fileType, file, extra); toast(label + " terupload"); reloadDetail(); }
  catch (e) { toast(e.message, "err"); }
}

// ---- Tab B: Progress & Foto ---- //
function drawProgressTab(i) {
  const photos = uploadsByType(i, "progress_photo");
  $("#tab-body").innerHTML = `
    ${isAdmin() ? `
    <div class="panel"><div class="ph"><h3>➕ Tambah Update Progress</h3></div><div class="pb">
      <div class="fgrid">
        <div class="field"><label>Tanggal Update</label><input type="date" id="pg-date" value="${today()}" /></div>
        <div class="field"><label>Teknisi</label><select id="pg-tech">${techOptions(i.assigned_technician_id)}</select></div>
        <div class="field full"><label>Deskripsi Pekerjaan</label>
          <input id="pg-cap" placeholder="cth: Pasang Bi-LED headlight kanan" /></div>
      </div>
      ${uploaderBlockSimple("pg-files", "Foto Progress", "JPG/PNG · bisa pilih banyak")}
      <div style="text-align:right;margin-top:12px">
        <button class="btn primary" id="pg-save">Simpan Update</button>
      </div>
    </div></div>` : ""}

    <div class="panel"><div class="ph"><h3>Galeri Progress (${photos.length})</h3></div>
      <div class="pb" id="progress-gallery">${photoGallery(photos, true)}</div></div>`;

  bindGallery($("#progress-gallery"));
  if (isAdmin()) wireProgressForm(i);
}

function uploaderBlockSimple(id, label, hint) {
  return `<div class="field full" style="margin-top:8px">
    <label>${esc(label)} <span class="count-pill" id="cnt-${id}">0 foto</span></label>
    <div class="uploader" id="up-${id}">
      <input type="file" id="${id}" accept="image/jpeg,image/png" multiple style="display:none" />
      <label for="${id}">📷 Pilih foto</label>
      <div class="u-hint">${esc(hint)}</div>
      <div class="thumbs" id="thumbs-${id}"></div>
    </div></div>`;
}

function wireProgressForm(intake) {
  state.pgFiles = [];
  const input = $("#pg-files");
  const render = () => {
    $("#thumbs-pg-files").innerHTML = state.pgFiles.map((f, idx) =>
      `<div class="thumb"><img src="${URL.createObjectURL(f)}" /><button type="button" class="rm" data-i="${idx}">×</button></div>`).join("");
    $$("#thumbs-pg-files .rm").forEach((b) => b.addEventListener("click", () => { state.pgFiles.splice(+b.dataset.i, 1); render(); }));
    $("#cnt-pg-files").textContent = state.pgFiles.length + " foto";
  };
  input.addEventListener("change", () => {
    for (const f of input.files) {
      if (!["image/jpeg", "image/png"].includes(f.type)) { toast(`${f.name}: harus JPG/PNG`, "err"); continue; }
      if (f.size > 10 * 1024 * 1024) { toast(`${f.name}: >10MB`, "err"); continue; }
      state.pgFiles.push(f);
    }
    input.value = ""; render();
  });

  $("#pg-save").addEventListener("click", async () => {
    if (!state.pgFiles.length) { toast("Pilih minimal 1 foto", "err"); return; }
    const cap = $("#pg-cap").value.trim();
    const date = $("#pg-date").value;
    const tech = $("#pg-tech").value;
    const btn = $("#pg-save"); btn.disabled = true;
    let done = 0;
    for (const f of state.pgFiles) {
      btn.innerHTML = `<span class="spinner"></span> ${++done}/${state.pgFiles.length}`;
      try { await uploadFile(intake.id, "progress_photo", f, { caption: cap, progress_date: date, technician_id: tech || null }); }
      catch (e) { toast(e.message, "err"); }
    }
    toast("Update progress tersimpan");
    reloadDetail();
  });
}

// ---- Tab C: Invoice & Completion ---- //
function drawInvoiceTab(i) {
  const invoices = uploadsByType(i, "invoice");
  $("#tab-body").innerHTML = `
    <div class="panel"><div class="ph"><h3>🧾 Invoice Final</h3>
      <span class="spacer"></span>
      ${isAdmin() ? `<label class="btn primary sm" style="cursor:pointer">⬆️ Upload Invoice
        <input type="file" id="inv-upload" accept="image/jpeg,image/png,application/pdf" style="display:none" /></label>` : ""}
    </div><div class="pb">
      <p style="color:var(--soft);font-size:13px;margin:0 0 12px">Upload invoice final (PDF/gambar). Mengupload invoice otomatis menandai pekerjaan <b>Selesai</b>.</p>
      <div id="invoice-files">${invoices.length ? invoices.map((u) => fileRow(u, isAdmin())).join("") : '<div style="color:var(--muted);font-size:12.5px">Belum ada invoice.</div>'}</div>
    </div></div>

    <div class="panel"><div class="ph"><h3>✅ Penyelesaian</h3></div><div class="pb">
      <div class="insp-grid">
        <div class="item"><span class="k">Status Saat Ini</span>${statusBadge(i.status)}</div>
        <div class="item"><span class="k">Tanggal Selesai</span><b>${i.completion_date ? fmtDate(i.completion_date) : "—"}</b></div>
      </div>
      <div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:16px">
        ${isAdmin() && i.status !== "completed" ? '<button class="btn primary" id="mark-complete">Tandai Selesai</button>' : ""}
        ${isAdmin() && i.status === "completed" ? '<button class="btn" id="reopen">Buka Kembali (In Progress)</button>' : ""}
        <button class="btn" id="summary-btn">📄 Cetak Ringkasan</button>
      </div>
    </div></div>`;

  bindFileRows($("#invoice-files"));
  const iu = $("#inv-upload");
  if (iu) iu.addEventListener("change", () => handleSingleUpload(iu, "invoice", "Invoice"));
  const mc = $("#mark-complete");
  if (mc) mc.addEventListener("click", async () => {
    try { await api("PATCH", "/api/intakes/" + i.id, { status: "completed", completion_date: today() }); toast("Ditandai selesai"); reloadDetail(); }
    catch (e) { toast(e.message, "err"); }
  });
  const ro = $("#reopen");
  if (ro) ro.addEventListener("click", async () => {
    try { await api("PATCH", "/api/intakes/" + i.id, { status: "in_progress", completion_date: null }); toast("Dibuka kembali"); reloadDetail(); }
    catch (e) { toast(e.message, "err"); }
  });
  $("#summary-btn").addEventListener("click", () => printReport(i, true));
}

// --------------------------------------------------------------------- //
// Edit modal
// --------------------------------------------------------------------- //
function openEditModal(i) {
  const f = (name, label, val, type = "text") =>
    `<div class="field"><label>${esc(label)}</label><input name="${name}" type="${type}" value="${esc(val ?? "")}" /></div>`;
  openModal(`
    <div class="mh"><h3>Edit Data — ${esc(i.code)}</h3><button class="x" data-x>×</button></div>
    <div class="mb"><form id="edit-form">
      <div class="section-title">Customer</div>
      <div class="fgrid">
        ${f("nama", "Nama", i.nama)}${f("telepon", "Telepon", i.telepon)}
        ${f("email", "Email", i.email)}${f("alamat", "Alamat", i.alamat)}
      </div>
      <div class="section-title" style="margin-top:14px">Kendaraan</div>
      <div class="fgrid">
        ${f("nomor_plat", "Plat", i.nomor_plat)}${f("merk", "Merk & Tipe", i.merk)}
        ${f("km_masuk", "Kilometer", i.km_masuk, "number")}${f("warna", "Warna", i.warna)}
        ${f("tahun", "Tahun", i.tahun)}
        <div class="field"><label>Status</label><select name="status">
          ${Object.entries(STATUS_LABEL).map(([k, v]) => `<option value="${k}" ${i.status === k ? "selected" : ""}>${v}</option>`).join("")}
        </select></div>
      </div>
      <div class="section-title" style="margin-top:14px">Pekerjaan</div>
      <div class="fgrid">
        <div class="field"><label>Teknisi</label><select name="assigned_technician_id">${techOptions(i.assigned_technician_id)}</select></div>
        ${f("est_time", "Estimasi Waktu", i.est_time)}
        ${f("est_cost", "Estimasi Biaya", i.est_cost, "number")}
        <div class="field full"><label>Lingkup Pekerjaan</label><textarea name="work_scope">${esc(i.work_scope || "")}</textarea></div>
      </div>
    </form></div>
    <div class="mf"><span class="spacer"></span>
      <button class="btn ghost" data-x>Batal</button>
      <button class="btn primary" id="edit-save">Simpan</button>
    </div>`);
  $$("[data-x]").forEach((b) => b.addEventListener("click", closeModal));
  $("#edit-save").addEventListener("click", async () => {
    const data = Object.fromEntries(new FormData($("#edit-form")).entries());
    try { await api("PATCH", "/api/intakes/" + i.id, data); closeModal(); toast("Tersimpan"); reloadDetail(); }
    catch (e) { toast(e.message, "err"); }
  });
}

// --------------------------------------------------------------------- //
// Printable inspection report
// --------------------------------------------------------------------- //
function printReport(i, isSummary = false) {
  const insRow = (k, v) => `<tr><td class="k">${esc(k)}</td><td>${esc(v || "—")}</td></tr>`;
  const ext = uploadsByType(i, "intake_exterior").concat(uploadsByType(i, "intake_interior"), uploadsByType(i, "before_service"));
  const photoGrid = ext.length ? `
    <h2>Foto Kondisi Masuk</h2>
    <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:6px">
      ${ext.slice(0, 9).map((u) => `<img src="/api/files/${u.id}" style="width:100%;height:90px;object-fit:cover;border:1px solid #ddd;border-radius:4px" />`).join("")}
    </div>` : "";

  $("#print-report").innerHTML = `
  <div class="report">
    <div class="r-head">
      <div class="r-logo"></div>
      <div>
        <h1>ModistryIDN — Ghoib by Modistry</h1>
        <div class="r-sub">${isSummary ? "Ringkasan Penyelesaian" : "Laporan Inspeksi Kendaraan"} · Workshop Customization &amp; Modification</div>
      </div>
      <div class="r-code"><div style="font-size:10px;color:#777">ID INTAKE</div><div class="c">${esc(i.code)}</div>
        <div style="font-size:10px;color:#777;margin-top:2px">${fmtDate(i.tanggal_masuk)}${i.jam_masuk ? " " + esc(i.jam_masuk) : ""}</div></div>
    </div>

    <div class="two-col">
      <div><h2>Data Customer</h2><table>
        ${insRow("Nama", i.nama)}${insRow("Telepon", i.telepon)}
        ${insRow("Email", i.email)}${insRow("Alamat", i.alamat)}
      </table></div>
      <div><h2>Data Kendaraan</h2><table>
        ${insRow("Nomor Plat", i.nomor_plat)}${insRow("Merk / Tipe", carName(i))}
        ${insRow("Kilometer", i.km_masuk != null ? Number(i.km_masuk).toLocaleString("id-ID") + " km" : "—")}
        ${insRow("Tahun / Warna", (i.tahun || "—") + " / " + (i.warna || "—"))}
      </table></div>
    </div>

    <div class="two-col">
      <div><h2>Inspeksi Exterior</h2><table>
        ${insRow("Kondisi Cat", i.ext_cat)}${insRow("Kondisi Kaca", i.ext_kaca)}
        ${insRow("Kondisi Lampu", i.ext_lampu)}${insRow("Kondisi Ban", i.ext_ban)}
        ${insRow("Catatan", i.ext_notes)}
      </table></div>
      <div><h2>Inspeksi Interior</h2><table>
        ${insRow("Dashboard", i.int_dashboard)}${insRow("Kursi", i.int_kursi)}
        ${insRow("Karpet", i.int_karpet)}${insRow("AC", i.int_ac)}
        ${insRow("Sound System", i.int_sound)}${insRow("Catatan", i.int_notes)}
      </table></div>
    </div>

    <h2>Lingkup Pekerjaan</h2>
    <div class="scope-box">${esc(i.work_scope || "—")}</div>
    <table style="margin-top:8px">
      ${insRow("Teknisi (Handle by)", i.technician)}
      ${insRow("Estimasi Waktu", i.est_time)}
      ${insRow("Estimasi Biaya", money(i.est_cost))}
      ${isSummary ? insRow("Status", STATUS_LABEL[i.status]) + insRow("Tanggal Selesai", i.completion_date ? fmtDate(i.completion_date) : "—") : ""}
    </table>

    ${photoGrid}

    <div class="sign-grid">
      <div class="sign-box"><div>Customer</div><div class="sign-line">( ${esc(i.nama)} )</div></div>
      <div class="sign-box"><div>Pihak Modistry</div><div class="sign-line">( ......................... )</div></div>
    </div>

    <div class="r-foot">Dokumen ini dicetak dari ModistryIDN Workshop System · ${fmtDateTime(new Date().toISOString())}</div>
  </div>`;

  // Give images a moment to load before printing
  const imgs = $$("#print-report img");
  let pending = imgs.length;
  const go = () => window.print();
  if (!pending) { go(); return; }
  let fired = false;
  const done = () => { if (--pending <= 0 && !fired) { fired = true; go(); } };
  imgs.forEach((img) => { if (img.complete) done(); else { img.onload = done; img.onerror = done; } });
  setTimeout(() => { if (!fired) { fired = true; go(); } }, 1500);
}

// --------------------------------------------------------------------- //
// Technicians
// --------------------------------------------------------------------- //
async function renderTechnicians() {
  setTitle("Teknisi", "Daftar teknisi workshop");
  contentLoading();
  await loadTechnicians();
  const rows = state.technicians.map((t) => `
    <tr>
      <td class="name">${esc(t.nama)} ${t.active ? "" : '<span class="badge b-pending_sign" style="font-size:10px">nonaktif</span>'}</td>
      <td>${esc(t.kontak || "—")}</td>
      <td class="actions">${isAdmin() ? `<button class="btn ghost sm" data-del-tech="${t.id}" style="color:var(--bad)">Hapus</button>` : ""}</td>
    </tr>`).join("");

  $("#content").innerHTML = `
    <div class="panel" style="max-width:680px">
      <div class="ph"><h3>Daftar Teknisi</h3><span class="spacer"></span>
        ${isAdmin() ? '<button class="btn primary sm" id="add-tech">+ Tambah</button>' : ""}</div>
      <div class="tbl-wrap"><table class="tbl">
        <thead><tr><th>Nama</th><th>Kontak</th><th></th></tr></thead>
        <tbody>${rows || '<tr><td colspan="3"><div class="empty">Belum ada teknisi</div></td></tr>'}</tbody>
      </table></div>
    </div>`;

  const add = $("#add-tech");
  if (add) add.addEventListener("click", () => {
    openModal(`<div class="mh"><h3>Tambah Teknisi</h3><button class="x" data-x>×</button></div>
      <div class="mb"><div class="field" style="margin-bottom:12px"><label>Nama <span class="req">*</span></label><input id="t-nama" /></div>
        <div class="field"><label>Kontak</label><input id="t-kontak" placeholder="no. HP (opsional)" /></div></div>
      <div class="mf"><span class="spacer"></span><button class="btn ghost" data-x>Batal</button>
        <button class="btn primary" id="t-save">Simpan</button></div>`);
    $$("[data-x]").forEach((b) => b.addEventListener("click", closeModal));
    $("#t-save").addEventListener("click", async () => {
      const nama = $("#t-nama").value.trim();
      if (!nama) { toast("Nama wajib diisi", "err"); return; }
      try { await api("POST", "/api/technicians", { nama, kontak: $("#t-kontak").value.trim() }); closeModal(); toast("Teknisi ditambahkan"); renderTechnicians(); }
      catch (e) { toast(e.message, "err"); }
    });
  });
  $$("[data-del-tech]").forEach((b) => b.addEventListener("click", async () => {
    const ok = await confirmDialog("Hapus Teknisi?", "Jika teknisi sudah pernah dipakai, ia akan dinonaktifkan (bukan dihapus permanen).");
    if (!ok) return;
    try { await api("DELETE", "/api/technicians/" + b.dataset.delTech); toast("Berhasil"); renderTechnicians(); }
    catch (e) { toast(e.message, "err"); }
  }));
}

// --------------------------------------------------------------------- //
// Backup
// --------------------------------------------------------------------- //
function renderBackup() {
  setTitle("Backup Data", "Cadangkan & pulihkan data workshop");
  $("#content").innerHTML = `
    <div class="panel" style="max-width:720px"><div class="ph"><h3>💾 Backup Database</h3></div><div class="pb">
      <p style="color:var(--soft);font-size:13.5px">
        Unduh seluruh data teks (customer, kendaraan, intake, dll) sebagai file JSON. Simpan secara berkala.
      </p>
      <a class="btn primary" href="/api/export" download>⬇️ Unduh Backup (JSON)</a>
      <div class="note-box" style="margin-top:18px;font-size:12.5px;line-height:1.7">
        <b>Backup lengkap (termasuk foto &amp; PDF):</b><br/>
        Semua file tersimpan di server (komputer yang menjalankan aplikasi), pada folder:<br/>
        • <code>modistry.db</code> — seluruh data (database)<br/>
        • folder <code>uploads/</code> — semua foto &amp; dokumen<br/>
        Untuk backup penuh, salin kedua item tersebut ke hard disk eksternal / cloud secara rutin.
        Untuk memulihkan, kembalikan kedua item ke folder aplikasi lalu jalankan ulang server.
      </div>
    </div></div>`;
}

// --------------------------------------------------------------------- //
boot();
