/* KasirLens — logika frontend statis (tanpa build step, tanpa CDN).
 *
 * Mode:
 *  - LIVE  : /health OK, semua panggilan ke API FastAPI.
 *  - DEMO  : data tersimpan dari demo_results.json (tidak ada panggilan API).
 *  - OFFLINE (mode demo di UI): /health gagal, hanya demo yang tersedia.
 * Status koneksi SELALU jujur dari GET /health — tidak pernah ditebak.
 */

"use strict";

var LS_KEY = "kasirlens.api_base_url";
var DEFAULT_API_BASE = "https://kunyuk95-kasirlens.hf.space";
var LOCAL_API_BASE = "http://127.0.0.1:8000";
var HEALTH_TIMEOUT_MS = 10000;
/* Intake menjalankan 3 panggilan model berurutan (+ retry backoff bila
 * Groq 429) di dalam satu request sinkron — timeout harus jauh lebih
 * longgar daripada cek health, kalau tidak browser menyerah padahal
 * server masih memproses job-nya. */
var INTAKE_TIMEOUT_MS = 120000;
var DEMO_FILE = "demo_results.json";

var state = {
  apiBase: DEFAULT_API_BASE,
  connected: false,      // true hanya bila /health terakhir berhasil
  checking: false,
  mode: "offline",       // "live" | "demo" | "offline"
  demo: null,            // isi demo_results.json
  demoResolved: {},      // flag_id -> {decision, note}
  demoExtraEntries: {},  // "YYYY-MM-DD" -> [entri ledger simulasi]
  lastJobId: null,
};

function $(id) { return document.getElementById(id); }

function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function todayStr() {
  var d = new Date();
  return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") +
    "-" + String(d.getDate()).padStart(2, "0");
}

/* Format Decimal string "178500.00" -> "Rp 178.500" */
function fmtRp(v) {
  if (v == null || v === "") return "Rp 0";
  var n = Number(v);
  if (!isFinite(n)) return "Rp " + String(v);
  return "Rp " + n.toLocaleString("id-ID", { maximumFractionDigits: 2 });
}

function fmtNum(v) {
  if (v == null || v === "") return "—";
  var n = Number(v);
  return isFinite(n) ? n.toLocaleString("id-ID", { maximumFractionDigits: 2 }) : String(v);
}

function apiUrl(path) {
  return state.apiBase.replace(/\/+$/, "") + path;
}

/* fetch dengan timeout; mengembalikan Response. Lempar Error bila gagal/timeout. */
async function fetchTimeout(url, opts, timeoutMs) {
  var ctrl = new AbortController();
  var t = setTimeout(function () { ctrl.abort(); }, timeoutMs || HEALTH_TIMEOUT_MS);
  try {
    return await fetch(url, Object.assign({}, opts || {}, { signal: ctrl.signal }));
  } catch (e) {
    if (e && e.name === "AbortError") throw new Error("waktu habis (" + (timeoutMs || HEALTH_TIMEOUT_MS) / 1000 + " dtk)");
    throw e;
  } finally {
    clearTimeout(t);
  }
}

async function apiJson(path, opts, timeoutMs) {
  var res = await fetchTimeout(apiUrl(path), opts, timeoutMs || 15000);
  var data = null;
  try { data = await res.json(); } catch (e) { /* abaikan body non-JSON */ }
  if (!res.ok) {
    var msg = (data && (data.detail || data.message)) || ("HTTP " + res.status);
    throw new Error(String(msg));
  }
  return data;
}

/* ---------- Status koneksi (jujur, dari /health) ---------- */

function setConnStatus(text, cls) {
  var el = $("conn-status");
  el.textContent = text;
  el.className = "status-line " + (cls || "");
}

function setModeBadge() {
  var b = $("mode-badge");
  if (state.mode === "live") b.textContent = "Mode: LIVE — terhubung ke API";
  else if (state.mode === "demo") b.textContent = "Mode: DEMO — hasil tersimpan, bukan API live";
  else b.textContent = "Mode: API tidak terjangkau — mode demo";
}

async function checkHealth() {
  if (state.checking) return;
  state.checking = true;
  setConnStatus("Memeriksa…", "");
  try {
    var res = await fetchTimeout(apiUrl("/health"), {}, HEALTH_TIMEOUT_MS);
    if (!res.ok) throw new Error("HTTP " + res.status);
    var data = await res.json();
    if (data && data.status === "ok") {
      state.connected = true;
      if (state.mode !== "demo") state.mode = "live";
      setConnStatus("Terhubung ke API (" + state.apiBase + ", versi " +
        (data.version || "?") + ", db " + (data.db || "?") + ")", "ok");
    } else {
      state.connected = false;
      if (state.mode !== "demo") state.mode = "offline";
      setConnStatus("API menjawab tapi status tidak sehat (" +
        (data && data.status ? data.status : "tanpa status") + ") — mode demo", "warn");
    }
  } catch (e) {
    state.connected = false;
    if (state.mode !== "demo") state.mode = "offline";
    setConnStatus("API tidak terjangkau (" + e.message + ") — mode demo", "bad");
  } finally {
    state.checking = false;
    setModeBadge();
    updateLiveControls();
  }
}

function updateLiveControls() {
  var live = state.mode === "live";
  $("btn-intake").disabled = !live;
  $("intake-hint").textContent = live
    ? "Tempel teks struk belanja atau chat orderan pelanggan. Chat orderan dicatat sebagai pemasukan; struk belanja sebagai pengeluaran."
    : "API tidak terjangkau — form intake aktif hanya bila /health OK. Gunakan Mode Demo di atas.";
}

/* ---------- Jejak audit (dipakai live + demo) ---------- */

function auditStepHtml(title, obj, veto) {
  if (!obj || typeof obj !== "object") return "";
  var rows = "";
  var skip = { flags: 1 };
  Object.keys(obj).forEach(function (k) {
    if (skip[k]) return;
    var v = obj[k];
    if (v == null) return;
    if (typeof v === "object") v = JSON.stringify(v);
    rows += "<dt>" + esc(k) + "</dt><dd>" + esc(v) + "</dd>";
  });
  var flags = "";
  if (Array.isArray(obj.flags) && obj.flags.length) {
    flags = "<ul>" + obj.flags.map(function (f) {
      return "<li><strong>" + esc(f.kind || "flag") + "</strong>: " + esc(f.detail || "") + "</li>";
    }).join("") + "</ul>";
  }
  return '<div class="audit-step' + (veto ? " veto" : "") + '"><h4>' + esc(title) +
    "</h4><dl>" + rows + "</dl>" + flags + "</div>";
}

function renderAuditTrail(trail, mount) {
  if (!trail || typeof trail !== "object") { mount.innerHTML = ""; return; }
  var veto = trail.auditor && trail.auditor.verdict === "veto";
  mount.innerHTML = '<div class="audit">' +
    auditStepHtml("1. Extractor", trail.extractor, false) +
    auditStepHtml("2. Classifier", trail.classifier, false) +
    auditStepHtml("3. Reconcile (hitung ulang kode)", trail.reconcile, false) +
    auditStepHtml("4. Auditor", trail.auditor, veto) +
    "</div>";
}

/* ---------- Intake (LIVE) ---------- */

async function submitIntake() {
  var text = $("intake-text").value.trim();
  var source = $("intake-source").value;
  var statusEl = $("intake-status");
  if (!text) { statusEl.textContent = "Teks masih kosong — tempel dulu teks struk/chat."; statusEl.className = "status-line bad"; return; }
  if (state.mode !== "live") { statusEl.textContent = "API tidak terjangkau — tidak bisa mengirim. Gunakan Mode Demo."; statusEl.className = "status-line bad"; return; }
  statusEl.textContent = "Mengirim ke pipeline…";
  statusEl.className = "status-line";
  $("btn-intake").disabled = true;
  try {
    var job = await apiJson("/api/intake", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: text, source: source }),
    }, INTAKE_TIMEOUT_MS);
    state.lastJobId = job.job_id;
    showJob(job);
    statusEl.textContent = job.status === "done"
      ? "Selesai — lolos audit, masuk ledger."
      : job.status === "review"
        ? "Masuk antrean review — veto auditor, menunggu keputusan manusia."
        : "Status job: " + job.status;
    statusEl.className = "status-line " + (job.status === "done" ? "ok" : "warn");
    $("btn-refresh-job").hidden = false;
    loadLedger();
    loadReview();
  } catch (e) {
    statusEl.textContent = "Gagal mengirim: " + e.message;
    statusEl.className = "status-line bad";
  } finally {
    $("btn-intake").disabled = false;
  }
}

function showJob(job) {
  $("job-result").hidden = false;
  $("job-id").textContent = job.job_id || "—";
  var st = $("job-status");
  st.textContent = job.status || "—";
  st.className = "pill " + (job.status === "done" ? "done" : job.status === "review" ? "review" : "failed");
  if (job.error) {
    $("job-audit").innerHTML = "<p class=\"status-line bad\">Error: " + esc(job.error) + "</p>";
  } else {
    renderAuditTrail(job.audit_trail || {}, $("job-audit"));
  }
}

async function refreshJob() {
  if (!state.lastJobId) return;
  var statusEl = $("intake-status");
  try {
    var job = await apiJson("/api/jobs/" + encodeURIComponent(state.lastJobId));
    showJob(job);
    statusEl.textContent = "Status job diperbarui: " + job.status;
    statusEl.className = "status-line ok";
  } catch (e) {
    statusEl.textContent = "Gagal memuat job: " + e.message;
    statusEl.className = "status-line bad";
  }
}

/* ---------- Ledger ---------- */

function ledgerRowsHtml(entries) {
  if (!entries || !entries.length) {
    return '<tr><td colspan="6" class="muted">Tidak ada entri untuk tanggal ini.</td></tr>';
  }
  return entries.map(function (e) {
    return '<tr class="kind-' + esc(e.kind) + '"><td>' + esc(e.date || "") + "</td><td>" +
      esc(e.kind) + "</td><td>" + esc(e.category) + "</td><td>" + esc(e.account) +
      "</td><td>" + esc(e.description) + "</td><td class=\"num\">" + fmtRp(e.amount) + "</td></tr>";
  }).join("");
}

function setLedgerTotals(masuk, keluar) {
  var m = Number(masuk || 0), k = Number(keluar || 0);
  $("total-masuk").textContent = fmtRp(m);
  $("total-keluar").textContent = fmtRp(k);
  $("total-saldo").textContent = fmtRp(m - k);
}

async function loadLedger() {
  var date = $("ledger-date").value;
  var all = $("ledger-all").checked;
  if (state.mode === "demo") { renderDemoLedger(); return; }
  if (state.mode !== "live") {
    $("ledger-source").textContent = "API tidak terjangkau — jalankan Mode Demo untuk melihat buku kas contoh.";
    $("ledger-source").className = "status-line warn";
    return;
  }
  $("ledger-source").textContent = "Memuat ledger…";
  $("ledger-source").className = "status-line";
  try {
    var path = "/api/ledger" + (all || !date ? "" : "?date=" + encodeURIComponent(date));
    var data = await apiJson(path);
    $("ledger-body").innerHTML = ledgerRowsHtml(data.entries);
    setLedgerTotals(data.total_pemasukan, data.total_pengeluaran);
    $("ledger-source").textContent = "Sumber: API live" +
      (data.date ? " — tanggal " + data.date : " — semua tanggal") + ".";
    $("ledger-source").className = "status-line ok";
  } catch (e) {
    $("ledger-source").textContent = "Gagal memuat ledger: " + e.message;
    $("ledger-source").className = "status-line bad";
  }
}

/* ---------- Review ---------- */

function reviewItemHtml(item, isDemo) {
  var total = "";
  if (item.computed_total != null || item.stated_total != null) {
    total = "<p>Total hitung-ulang kode: <strong>" + fmtRp(item.computed_total) +
      "</strong> &nbsp;|&nbsp; Total tertera di struk: <strong>" + fmtRp(item.stated_total) + "</strong></p>";
  }
  return "<li><strong>" + esc(item.kind || "flag") + "</strong> — " + esc(item.detail || "") +
    "<br><span class=\"muted\">Job " + esc(item.job_id || "—") + " · flag #" + esc(item.flag_id) + "</span>" +
    total +
    '<div class="row"><button type="button" data-act="setuju" data-flag="' + esc(item.flag_id) +
    '" data-demo="' + (isDemo ? "1" : "0") + '">Setuju</button>' +
    '<button type="button" class="btn-warn" data-act="koreksi" data-flag="' + esc(item.flag_id) +
    '" data-demo="' + (isDemo ? "1" : "0") + '">Koreksi</button></div></li>';
}

async function loadReview() {
  if (state.mode === "demo") { renderDemoReview(); return; }
  if (state.mode !== "live") {
    $("review-source").textContent = "API tidak terjangkau — jalankan Mode Demo untuk melihat antrean contoh.";
    $("review-source").className = "status-line warn";
    return;
  }
  $("review-source").textContent = "Memuat antrean review…";
  $("review-source").className = "status-line";
  try {
    var data = await apiJson("/api/review");
    renderReviewList(data.open || [], false);
    $("review-source").textContent = "Sumber: API live.";
    $("review-source").className = "status-line ok";
  } catch (e) {
    $("review-source").textContent = "Gagal memuat review: " + e.message;
    $("review-source").className = "status-line bad";
  }
}

function renderReviewList(items, isDemo) {
  var list = $("review-list");
  if (!items.length) {
    list.innerHTML = '<li class="muted">Tidak ada flag terbuka. Semua transaksi lolos audit.</li>';
    return;
  }
  list.innerHTML = items.map(function (it) { return reviewItemHtml(it, isDemo); }).join("");
  list.querySelectorAll("button[data-act]").forEach(function (btn) {
    btn.addEventListener("click", function () { resolveReview(btn); });
  });
}

async function resolveReview(btn) {
  var flagId = btn.getAttribute("data-flag");
  var act = btn.getAttribute("data-act");
  var isDemo = btn.getAttribute("data-demo") === "1";
  if (isDemo) { resolveDemoReview(flagId, act); return; }

  var body = { decision: act, corrected_total: null, items: null, note: null };
  if (act === "koreksi") {
    var raw = window.prompt("Total koreksi yang benar (Rp, angka saja, contoh: 148500):");
    if (raw == null) return;
    var val = Number(String(raw).replace(/[^\d.]/g, ""));
    if (!isFinite(val) || val < 0) { window.alert("Angka total koreksi tidak valid."); return; }
    body.corrected_total = val;
    var note = window.prompt("Catatan (opsional):", "");
    if (note != null) body.note = note;
  }
  btn.disabled = true;
  try {
    await apiJson("/api/review/" + encodeURIComponent(flagId) + "/resolve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    loadLedger();
    loadReview();
  } catch (e) {
    window.alert("Gagal menyelesaikan flag: " + e.message);
  } finally {
    btn.disabled = false;
  }
}

/* ---------- Mode Demo ---------- */

async function loadDemo() {
  var info = $("demo-info");
  info.hidden = false;
  info.textContent = "Memuat " + DEMO_FILE + "…";
  info.className = "status-line";
  try {
    var res = await fetchTimeout(DEMO_FILE, {}, HEALTH_TIMEOUT_MS);
    if (!res.ok) throw new Error("HTTP " + res.status);
    var data = await res.json();
    if (!data || !Array.isArray(data.jobs)) throw new Error("format demo_results.json tidak dikenali");
    state.demo = data;
    state.demoResolved = {};
    state.demoExtraEntries = {};
    state.mode = "demo";
    setModeBadge();
    updateLiveControls();
    info.textContent = (data.label || "Hasil pipeline tersimpan") +
      " · " + data.jobs.length + " job contoh" +
      (data.generated_at ? " · dibuat " + data.generated_at : "") +
      ". Mode demo — hasil tersimpan, bukan API live.";
    info.className = "status-line ok";
    $("btn-exit-demo").hidden = false;
    renderDemoJobs();
    renderDemoLedger();
    renderDemoReview();
  } catch (e) {
    info.textContent = "Gagal memuat demo: " + e.message +
      " — file demo_results.json belum tersedia di repo (dibuat coordinator).";
    info.className = "status-line bad";
  }
}

function exitDemo() {
  state.demo = null;
  state.demoResolved = {};
  state.demoExtraEntries = {};
  state.mode = state.connected ? "live" : "offline";
  $("demo-jobs-section").hidden = true;
  $("demo-job-detail").hidden = true;
  $("demo-info").hidden = true;
  $("btn-exit-demo").hidden = true;
  setModeBadge();
  updateLiveControls();
  loadLedger();
  loadReview();
}

function renderDemoJobs() {
  var sec = $("demo-jobs-section");
  sec.hidden = false;
  var jobs = state.demo.jobs;
  $("demo-job-list").innerHTML = jobs.map(function (j, i) {
    return '<li><button type="button" data-job="' + i + '">' + esc(j.label || j.file || j.job_id) +
      '</button> <span class="pill ' + (j.status === "done" ? "done" : j.status === "review" ? "review" : "failed") +
      '">' + esc(j.status || "?") + "</span>" +
      ' <span class="muted">' + esc(j.store_name || "") + " · " + esc(j.date || "") +
      " · " + fmtRp(j.computed_total) + "</span></li>";
  }).join("");
  $("demo-job-list").querySelectorAll("button[data-job]").forEach(function (btn) {
    btn.addEventListener("click", function () { showDemoJob(Number(btn.getAttribute("data-job"))); });
  });
}

function showDemoJob(i) {
  var j = state.demo.jobs[i];
  if (!j) return;
  var d = $("demo-job-detail");
  d.hidden = false;
  $("demo-job-title").textContent = j.label || j.file || j.job_id;
  $("demo-job-meta").textContent = "Job " + j.job_id + " · sumber " + (j.source || "text") +
    " · toko " + (j.store_name || "—") + " · tanggal " + (j.date || "—") +
    " · akun " + (j.cash_account || "tunai") +
    " · total hitung-ulang " + fmtRp(j.computed_total) +
    " vs tertera " + fmtRp(j.stated_total) +
    " · cocok: " + (j.reconciles === true ? "ya" : j.reconciles === false ? "tidak" : "—") +
    " · verdict auditor: " + (j.audit_verdict || "—") +
    " · ekstraksi: " + (j.extraction_source || "—") + " / klasifikasi: " + (j.classification_source || "—");
  var items = Array.isArray(j.items) ? j.items : [];
  $("demo-job-items").innerHTML = items.length
    ? "<h4>Item (" + items.length + ")</h4><div class=\"table-wrap\"><table><thead><tr><th>Nama</th><th>Qty</th><th class=\"num\">Harga</th><th>Kategori</th><th class=\"num\">Subtotal</th></tr></thead><tbody>" +
      items.map(function (it) {
        return "<tr><td>" + esc(it.name) + "</td><td>" + esc(it.qty) + "</td><td class=\"num\">" +
          fmtRp(it.unit_price) + "</td><td>" + esc(it.category) + "</td><td class=\"num\">" +
          fmtRp(it.subtotal) + "</td></tr>";
      }).join("") + "</tbody></table></div>"
    : "<p class=\"muted\">Tidak ada item.</p>";
  renderAuditTrail(j.audit_trail || {}, $("demo-job-audit"));
}

function demoLedgerForDate(date) {
  var byDate = (state.demo && state.demo.ledger_by_date) || {};
  var entries = [];
  var pemasukan = 0, pengeluaran = 0;
  Object.keys(byDate).forEach(function (d) {
    if (date && d !== date) return;
    var day = byDate[d] || {};
    (day.entries || []).forEach(function (e) { entries.push(e); });
    pemasukan += Number(day.pemasukan || 0);
    pengeluaran += Number(day.pengeluaran || 0);
  });
  // Entri simulasi dari resolve demo (per tanggal)
  Object.keys(state.demoExtraEntries).forEach(function (d) {
    if (date && d !== date) return;
    state.demoExtraEntries[d].forEach(function (e) {
      entries.push(e);
      if (e.kind === "masuk") pemasukan += Number(e.amount || 0);
      else pengeluaran += Number(e.amount || 0);
    });
  });
  return { entries: entries, pemasukan: pemasukan, pengeluaran: pengeluaran };
}

function renderDemoLedger() {
  var date = $("ledger-date").value;
  var all = $("ledger-all").checked;
  var data = demoLedgerForDate(all || !date ? null : date);
  $("ledger-body").innerHTML = ledgerRowsHtml(data.entries);
  setLedgerTotals(data.pemasukan, data.pengeluaran);
  $("ledger-source").textContent = "Mode demo — hasil tersimpan, bukan API live" +
    (all || !date ? " — semua tanggal" : " — tanggal " + date) + ".";
  $("ledger-source").className = "status-line ok";
}

function renderDemoReview() {
  var open = ((state.demo && state.demo.review_open) || []).filter(function (f) {
    return !state.demoResolved[f.flag_id];
  });
  renderReviewList(open, true);
  $("review-source").textContent = "Mode demo — hasil tersimpan, bukan API live. " +
    "Resolve di sini simulasi lokal — tidak tersimpan ke server.";
  $("review-source").className = "status-line ok";
}

function resolveDemoReview(flagId, act) {
  var flag = (state.demo.review_open || []).find(function (f) { return String(f.flag_id) === String(flagId); });
  if (!flag) return;
  var note = "";
  var amount = null;
  if (act === "koreksi") {
    var raw = window.prompt("Total koreksi yang benar (Rp, angka saja, contoh: 148500):");
    if (raw == null) return;
    var val = Number(String(raw).replace(/[^\d.]/g, ""));
    if (!isFinite(val) || val < 0) { window.alert("Angka total koreksi tidak valid."); return; }
    amount = val;
    note = window.prompt("Catatan (opsional):", "") || "";
  }
  state.demoResolved[flag.flag_id] = { decision: act, note: note };
  // Entri agregat simulasi ke tampilan ledger (tanggal job bila diketahui).
  var job = (state.demo.jobs || []).find(function (j) { return j.job_id === flag.job_id; });
  var entryDate = (job && job.date) || todayStr();
  var total = amount != null ? amount : Number(flag.computed_total || 0);
  var extra = {
    id: "demo-" + flag.flag_id,
    job_id: flag.job_id,
    date: entryDate,
    kind: (job && job.source === "chat") ? "masuk" : "keluar",
    category: "lainnya",
    account: (job && job.cash_account) || "tunai",
    description: "Koreksi manual (demo) — flag #" + flag.flag_id + " (" + act + ")",
    amount: String(total.toFixed(2)),
  };
  (state.demoExtraEntries[entryDate] = state.demoExtraEntries[entryDate] || []).push(extra);
  renderDemoReview();
  renderDemoLedger();
}

/* ---------- Upload foto (preview saja — OCR belum aktif) ---------- */

function onPhotoChange(ev) {
  var file = ev.target.files && ev.target.files[0];
  if (!file) return;
  var reader = new FileReader();
  reader.onload = function () {
    $("photo-preview").src = reader.result;
    $("photo-preview-wrap").hidden = false;
  };
  reader.readAsDataURL(file);
}

/* ---------- Init ---------- */

function init() {
  var saved = null;
  try { saved = window.localStorage.getItem(LS_KEY); } catch (e) { /* localStorage tidak tersedia */ }
  if (saved) state.apiBase = saved;
  $("api-base").value = state.apiBase;
  $("ledger-date").value = todayStr();

  $("btn-save-api").addEventListener("click", function () {
    var v = $("api-base").value.trim();
    if (!v) { setConnStatus("Base URL API kosong.", "bad"); return; }
    state.apiBase = v.replace(/\/+$/, "");
    try { window.localStorage.setItem(LS_KEY, state.apiBase); } catch (e) { /* abaikan */ }
    checkHealth();
  });
  document.querySelectorAll("[data-preset]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      $("api-base").value = btn.getAttribute("data-preset");
      state.apiBase = btn.getAttribute("data-preset");
      try { window.localStorage.setItem(LS_KEY, state.apiBase); } catch (e) { /* abaikan */ }
      checkHealth();
    });
  });
  $("btn-check-health").addEventListener("click", checkHealth);
  $("btn-demo").addEventListener("click", loadDemo);
  $("btn-exit-demo").addEventListener("click", exitDemo);
  $("btn-intake").addEventListener("click", submitIntake);
  $("btn-refresh-job").addEventListener("click", refreshJob);
  $("btn-ledger").addEventListener("click", loadLedger);
  $("btn-review").addEventListener("click", loadReview);
  $("photo-input").addEventListener("change", onPhotoChange);
  $("ledger-date").addEventListener("change", loadLedger);
  $("ledger-all").addEventListener("change", loadLedger);

  checkHealth();
}

document.addEventListener("DOMContentLoaded", init);
