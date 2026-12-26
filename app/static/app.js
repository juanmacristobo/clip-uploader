// Clip Uploader — interfaz (JS simple, sin build)
const NETS = {
  instagram: { label: "Instagram (Reel)", short: "IG" },
  youtube: { label: "YouTube (Short)", short: "YT" },
  tiktok: { label: "TikTok", short: "TT" },
};
const STATUS_LABEL = {
  pendiente: "Pendiente", programado: "Programado", subiendo: "Subiendo…", procesando: "Procesando…",
  publicado: "Publicado", borrador_enviado: "Borrador enviado", listo_para_subir: "Listo para subir",
  reintentando: "Reintentando", error: "Error", cancelado: "Cancelado",
};
const ACTIVE = new Set(["pendiente", "subiendo", "procesando"]);
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtDate = (iso) => iso ? new Date(iso).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" }) : "";

const fmtNum = (n) => (n === null || n === undefined) ? "–" : Number(n).toLocaleString("es-AR");
const METRIC_ICONS = [["views", "👁", "vistas"], ["likes", "♥", "likes"], ["comments", "💬", "comentarios"], ["shares", "↗", "compartidos"]];
function metricsHtml(m) {
  if (!m) return "";
  return METRIC_ICONS.filter(([k]) => m[k] !== null && m[k] !== undefined)
    .map(([k, icon, label]) => `<span class="metric" title="${label}">${icon} ${fmtNum(m[k])}</span>`).join("");
}
const canMetrics = (j) => j.status === "publicado" && (j.platform === "tiktok" ? !!j.metrics_id : !!(j.metrics_id || j.external_id));
const canSearch = (j) => j.platform === "tiktok" && !j.metrics_id && ["borrador_enviado", "listo_para_subir"].includes(j.status);
const needsLink = (j) => j.platform === "tiktok" && !j.metrics_id && ["borrador_enviado", "listo_para_subir", "publicado"].includes(j.status);

let state = { status: null, upload: null, edited: {}, refreshTimer: null, inboxTimer: null, templates: [], thumb: newThumb() };
// Miniatura de YouTube: auto (la elige YouTube) | frame (un segundo del clip) | image (imagen tuya)
function newThumb() { return { mode: "auto", time: null, file: null, url: null }; }

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `Error ${res.status}`);
  return body;
}

function banner(msg, kind = "") {
  const b = $("#banner");
  if (!msg) { b.hidden = true; return; }
  b.className = "banner " + kind; b.innerHTML = msg; b.hidden = false;
}

// ---------- navegación ----------
function route() {
  clearInterval(state.refreshTimer);
  const [tab, query] = (location.hash.slice(1) || "nueva").split("?");
  const params = new URLSearchParams(query || "");
  const name = tab.startsWith("post-") ? "detalle" : tab;
  document.querySelectorAll(".tab").forEach((s) => (s.hidden = s.id !== "tab-" + name));
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.tab === name || (name === "detalle" && a.dataset.tab === "historial")));
  banner("");
  if (name === "historial") loadHistory();
  if (name === "detalle") loadDetail(Number(tab.slice(5)));
  if (name === "cuentas") {
    loadAccounts();
    if (params.get("conectada")) banner(`¡${esc(NETS[params.get("conectada")]?.label || "Cuenta")} conectada!`, "ok");
  }
  if (name === "ajustes") { loadSettings(); loadTemplates().then(renderTemplateManager); }
  clearInterval(state.inboxTimer);
  if (name === "nueva") {
    loadStatus().then(renderTargets); loadTemplates().then(renderTemplateBars);
    loadInbox(); state.inboxTimer = setInterval(loadInbox, 5000);
  }
}
window.addEventListener("hashchange", route);

async function loadStatus() {
  state.status = await api("/api/status");
  return state.status;
}

// ---------- carpeta vigilada ----------
const fmtSize = (b) => (b / 1048576).toFixed(1) + " MB";
async function loadInbox() {
  let data;
  try { data = await api("/api/inbox"); } catch { return; }
  const box = $("#inbox");
  const n = data.items.length;
  document.title = n ? `(${n}) Clip Uploader` : "Clip Uploader";
  // mientras escribís un texto no molestamos con la lista
  if (!data.enabled || state.upload) { box.hidden = true; return; }
  box.hidden = false;
  if (!data.exists) {
    box.innerHTML = `<div class="inbox-head"><h2>Carpeta vigilada</h2></div>
      <p class="error-msg">No encuentro la carpeta <code>${esc(data.folder)}</code>. Cambiala en <a href="#ajustes">Ajustes</a>.</p>`;
    return;
  }
  const head = `<div class="inbox-head"><div><h2>${n ? `Clips nuevos (${n})` : "Clips nuevos"}</h2>
      <span class="muted">Mirando <code>${esc(data.folder)}</code></span></div>
      <div class="actions"><button type="button" class="small" data-inbox="open">Abrir carpeta</button>
      ${n > 1 ? `<button type="button" class="small" data-inbox="dismiss-all">Descartar todos</button>` : ""}</div></div>`;
  box.innerHTML = head + (n ? `<ul class="inbox-list">${data.items.map((it) => `
      <li class="inbox-item"><span class="name" title="${esc(it.path)}">🎬 <strong>${esc(it.filename)}</strong>
        <span class="muted"> · ${fmtSize(it.size)} · ${fmtDate(new Date(it.mtime * 1000).toISOString())}</span></span>
        <button type="button" class="small" data-inbox="use" data-id="${it.id}">Usar este</button>
        <button type="button" class="small" data-inbox="dismiss" data-id="${it.id}">Descartar</button></li>`).join("")}</ul>`
    : `<p class="muted">Todavía no hay clips nuevos. Cuando exportes uno a esa carpeta aparece acá solo.</p>`);
  box.querySelectorAll("button[data-inbox]").forEach((b) => (b.onclick = () => inboxAction(b.dataset.inbox, Number(b.dataset.id), b)));
}

async function inboxAction(act, id, btn) {
  try {
    if (act === "open") { await api("/api/inbox/open-folder", { method: "POST" }); return; }
    if (act === "dismiss") await api(`/api/inbox/${id}/dismiss`, { method: "POST" });
    if (act === "dismiss-all") await api("/api/inbox/dismiss-all", { method: "POST" });
    if (act === "use") {
      btn.disabled = true; btn.textContent = "Copiando…";
      banner("Copiando y revisando el clip…");
      const body = await api(`/api/inbox/${id}/use`, { method: "POST" });
      banner("");
      state.upload = body; state.edited = {}; resetThumb();
      if (!state.status) await loadStatus();
      $("#inbox").hidden = true;
      showCompose();
      applySuggested(body.suggested);
      return;
    }
    loadInbox();
  } catch (err) { banner(esc(err.message), "err"); loadInbox(); }
}

// ---------- nueva publicación ----------
const drop = $("#drop"), fileInput = $("#file");
$("#pick").onclick = () => fileInput.click();
fileInput.onchange = () => fileInput.files[0] && uploadFile(fileInput.files[0]);
drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", (e) => {
  e.preventDefault(); drop.classList.remove("over");
  if (e.dataTransfer.files[0]) uploadFile(e.dataTransfer.files[0]);
});

function uploadFile(file) {
  banner("");
  const bar = $("#upload-progress"); bar.hidden = false; bar.value = 0;
  const fd = new FormData(); fd.append("file", file);
  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/uploads");
  xhr.upload.onprogress = (e) => e.lengthComputable && (bar.value = (e.loaded / e.total) * 100);
  xhr.onload = async () => {
    bar.hidden = true;
    let body = {}; try { body = JSON.parse(xhr.responseText); } catch {}
    if (xhr.status >= 400) return banner(esc(body.detail || "No se pudo subir el archivo."), "err");
    state.upload = body; state.edited = {}; resetThumb();
    if (!state.status) await loadStatus();
    $("#inbox").hidden = true;
    showCompose();
  };
  xhr.onerror = () => { bar.hidden = true; banner("Se cortó la subida del archivo.", "err"); };
  xhr.send(fd);
}

function showCompose() {
  const { info } = state.upload.validation;
  const mins = Math.floor(info.duration / 60), secs = Math.round(info.duration % 60);
  $("#file-summary").innerHTML = `<strong>${esc(state.upload.filename)}</strong><br>
    <span class="muted">${info.width}×${info.height} · ${mins}:${String(secs).padStart(2, "0")} min ·
    ${(info.size_bytes / 1048576).toFixed(1)} MB · ${esc(info.video_codec || "?")}/${esc(info.audio_codec || "sin audio")} · ${info.fps} fps</span>`;
  drop.hidden = true; $("#compose").hidden = false;
  renderTargets(); renderPerNetwork(); syncTexts();
}

function renderTargets() {
  if (!state.upload || !state.status) return;
  const v = state.upload.validation.platforms;
  $("#targets").innerHTML = Object.keys(NETS).map((n) => {
    const r = v[n], acc = state.status.accounts[n];
    const notes = [
      ...r.errors.map((e) => `<li class="err">✗ ${esc(e)}</li>`),
      ...r.warnings.map((w) => `<li class="warn">⚠ ${esc(w)}</li>`),
    ];
    if (!acc.connected && !(n === "tiktok" && state.status.settings.tiktok_mode === "manual"))
      notes.push(`<li class="warn">⚠ Cuenta no conectada. <a href="#cuentas">Conectala</a> antes de publicar.</li>`);
    if (n === "tiktok") notes.push(`<li class="muted">Modo: ${esc(state.status.settings.tiktok_mode)}</li>`);
    return `<div class="target"><label><input type="checkbox" name="target" value="${n}" ${r.ok ? "checked" : ""}>
      ${NETS[n].label} ${r.ok ? "✓" : "— no pasa la validación"}</label>${notes.length ? `<ul>${notes.join("")}</ul>` : ""}</div>`;
  }).join("");
  document.querySelectorAll("input[name=target]").forEach((c) => (c.onchange = renderPerNetwork));
}

function selectedTargets() {
  return [...document.querySelectorAll("input[name=target]:checked")].map((c) => c.value);
}

function renderPerNetwork() {
  const limits = state.status.text_limits;
  const keep = {};
  document.querySelectorAll("#per-network [data-net]").forEach((el) => (keep[el.dataset.net + ":" + el.dataset.kind] = el.value));
  $("#per-network").innerHTML = selectedTargets().map((n) => `
    <div class="net-box ${n}">
      ${n === "youtube" ? `<div class="row">
        <label class="field"><span>Título de YouTube <small class="counter" data-for="youtube:title"></small></span>
          <input type="text" data-net="youtube" data-kind="title" maxlength="100"></label>
        <label class="field"><span>Visibilidad</span>
          <select data-net="youtube" data-kind="privacy"><option value="public">Pública</option><option value="unlisted">No listada</option><option value="private">Privada</option></select></label>
      </div>` : ""}
      <label class="field"><span>${n === "youtube" ? "Descripción" : "Texto"} para ${NETS[n].label} <small class="counter" data-for="${n}:text" data-limit="${limits[n]}"></small></span>
        <textarea rows="3" data-net="${n}" data-kind="text"></textarea></label>
      <div class="tpl-bar" data-insert="${n}"></div>
      ${n === "youtube" ? thumbHTML() : ""}
    </div>`).join("");
  wireThumb();
  document.querySelectorAll("#per-network [data-net]").forEach((el) => {
    const key = el.dataset.net + ":" + el.dataset.kind;
    if (keep[key] !== undefined) el.value = keep[key];
    el.addEventListener("input", () => { state.edited[key] = true; updateCounters(); });
  });
  renderTemplateBars();
  syncTexts();
}

// Texto que dejó Clip Maker junto al clip. Queda cargado en el formulario y se puede cambiar.
function applySuggested(s) {
  if (!s || $("#base-text").value.trim()) return; // no pisa algo que ya escribiste
  $("#base-text").value = s.text;
  const title = $("#per-network [data-kind=title]");
  if (title && s.title) { title.value = s.title; state.edited["youtube:title"] = true; }
  syncTexts();
  banner("Cargué el título, la descripción y los hashtags de Clip Maker. Revisalos antes de publicar.");
}

function syncTexts() {
  const base = $("#base-text").value;
  document.querySelectorAll("#per-network [data-kind=text]").forEach((el) => {
    if (!state.edited[el.dataset.net + ":text"]) el.value = base;
  });
  const title = $("#per-network [data-kind=title]");
  if (title && !state.edited["youtube:title"]) title.value = (base.split("\n")[0] || "").slice(0, 100);
  updateCounters();
}
$("#base-text").addEventListener("input", syncTexts);

function updateCounters() {
  const base = $("#base-text").value.length;
  $(".counter[data-for=base]").textContent = `${base} caracteres`;
  document.querySelectorAll("#per-network .counter").forEach((c) => {
    const [net, kind] = c.dataset.for.split(":");
    const el = $(`#per-network [data-net=${net}][data-kind=${kind}]`);
    const limit = kind === "title" ? 100 : Number(c.dataset.limit);
    const len = el ? el.value.length : 0;
    c.textContent = `${len}/${limit}`; c.classList.toggle("over", len > limit);
  });
}

document.querySelectorAll("input[name=when]").forEach((r) => (r.onchange = () => {
  $("#when-at").disabled = r.value !== "later" || !r.checked;
  $("#publish").textContent = $("input[name=when]:checked").value === "later" ? "Programar" : "Publicar";
}));

$("#restart").onclick = resetCompose;
function resetCompose() {
  state.upload = null; state.edited = {}; resetThumb();
  $("#compose").reset(); $("#compose").hidden = true; drop.hidden = false; fileInput.value = "";
  $("#when-at").disabled = true; $("#publish").textContent = "Publicar";
  loadInbox();
}

$("#compose").onsubmit = async (e) => {
  e.preventDefault();
  const nets = selectedTargets();
  if (!nets.length) return banner("Elegí al menos una red.", "err");
  let scheduled_at = null;
  if ($("input[name=when]:checked").value === "later") {
    const v = $("#when-at").value;
    if (!v) return banner("Elegí la fecha y hora.", "err");
    const d = new Date(v); // datetime-local = tu hora local
    if (d <= new Date()) return banner("La fecha tiene que ser en el futuro.", "err");
    scheduled_at = d.toISOString();
  }
  const targets = {};
  for (const n of nets) {
    const get = (k) => $(`#per-network [data-net=${n}][data-kind=${k}]`)?.value;
    targets[n] = { text: get("text") || "" };
    if (n === "youtube") { targets[n].title = get("title") || null; targets[n].privacy = get("privacy"); }
  }
  const t = state.thumb;
  if (targets.youtube && t.mode === "frame") targets.youtube.thumbnail_time = t.time ?? defaultThumbTime();
  if (targets.youtube && t.mode === "image" && !t.file) return banner("Elegí la imagen para la miniatura, o cambiá a otra opción.", "err");
  $("#publish").disabled = true;
  try {
    if (targets.youtube && t.mode === "image") targets.youtube.thumbnail_image = await uploadThumbImage(t.file);
    const post = await api("/api/posts", { method: "POST", body: JSON.stringify({
      upload_id: state.upload.upload_id, filename: state.upload.filename,
      base_text: $("#base-text").value, scheduled_at, targets,
      inbox_id: state.upload.inbox_id || null }) });
    resetCompose();
    location.hash = "post-" + post.id;
  } catch (err) { banner(esc(err.message), "err"); }
  finally { $("#publish").disabled = false; }
};

// ---------- miniatura de YouTube ----------
function resetThumb() {
  if (state.thumb.url) URL.revokeObjectURL(state.thumb.url);
  state.thumb = newThumb();
}
const fmtSecs = (s) => `${Math.floor(s / 60)}:${(s % 60).toFixed(1).padStart(4, "0")}`;
function clipDuration() { return Number(state.upload?.validation?.info?.duration) || 0; }
function defaultThumbTime() { return Math.min(1, Math.max(0, clipDuration() - 0.1)); }

function thumbHTML() {
  const t = state.thumb, max = Math.max(0, clipDuration() - 0.1).toFixed(1);
  const radio = (v, label) => `<label><input type="radio" name="thumb-mode" value="${v}" ${t.mode === v ? "checked" : ""}> ${label}</label>`;
  return `<div class="thumb">
    <span class="thumb-title">Miniatura</span>
    <div class="thumb-modes">${radio("auto", "La elige YouTube")}${radio("frame", "Un momento del clip")}${radio("image", "Subir imagen")}</div>
    <div class="thumb-frame" ${t.mode === "frame" ? "" : "hidden"}>
      <input type="range" id="thumb-time" min="0" max="${max}" step="0.1" value="${t.time ?? defaultThumbTime()}">
      <span id="thumb-time-label" class="muted"></span>
    </div>
    <div class="thumb-image" ${t.mode === "image" ? "" : "hidden"}>
      <input type="file" id="thumb-file" accept="image/jpeg,image/png,.jpg,.jpeg,.png">
    </div>
    <img id="thumb-preview" class="thumb-preview" alt="Vista previa de la miniatura" hidden>
    <p class="muted thumb-help" ${t.mode === "auto" ? "hidden" : ""}>Se pone cuando YouTube termina de procesar el video (puede tardar unos minutos).
      Tu canal tiene que estar verificado con el teléfono (<a href="https://www.youtube.com/verify" target="_blank" rel="noopener">youtube.com/verify</a>).
      Si no se puede, el video igual se publica y te aviso en el historial.</p>
  </div>`;
}

let thumbTimer = null;
function wireThumb() {
  const box = $("#per-network .thumb");
  if (!box) return;
  const slider = $("#thumb-time", box), label = $("#thumb-time-label", box), img = $("#thumb-preview", box);
  const paint = () => {
    const t = state.thumb;
    $(".thumb-frame", box).hidden = t.mode !== "frame";
    $(".thumb-image", box).hidden = t.mode !== "image";
    $(".thumb-help", box).hidden = t.mode === "auto";
    label.textContent = fmtSecs(Number(slider.value));
    if (t.mode === "frame") {
      clearTimeout(thumbTimer);
      thumbTimer = setTimeout(() => {
        img.src = `/api/uploads/${encodeURIComponent(state.upload.upload_id)}/frame?t=${Number(slider.value).toFixed(1)}`;
        img.hidden = false;
      }, 150);
    } else if (t.mode === "image" && t.url) { img.src = t.url; img.hidden = false; }
    else img.hidden = true;
  };
  img.onerror = () => { img.hidden = true; banner("No pude sacar ese cuadro del clip. Probá otro momento.", "err"); };
  box.querySelectorAll("input[name=thumb-mode]").forEach((r) => (r.onchange = () => { state.thumb.mode = r.value; paint(); }));
  slider.oninput = () => { state.thumb.time = Number(slider.value); paint(); };
  $("#thumb-file", box).onchange = (e) => {
    const f = e.target.files[0];
    if (!f) return;
    if (!/^image\/(jpeg|png)$/.test(f.type)) { e.target.value = ""; return banner("La miniatura tiene que ser JPG o PNG.", "err"); }
    if (f.size > 50 * 1048576) { e.target.value = ""; return banner("La imagen pesa más de 50 MB (el máximo de YouTube).", "err"); }
    if (state.thumb.url) URL.revokeObjectURL(state.thumb.url);
    state.thumb.file = f; state.thumb.url = URL.createObjectURL(f); paint();
  };
  paint();
}

async function uploadThumbImage(file) {
  const fd = new FormData(); fd.append("file", file);
  const res = await fetch("/api/thumbnails", { method: "POST", body: fd });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || "No se pudo subir la imagen de la miniatura.");
  return body.image_id;
}

// ---------- historial ----------
document.querySelectorAll("input[name=filter]").forEach((r) => (r.onchange = loadHistory));
async function loadHistory() {
  const filter = $("input[name=filter]:checked").value;
  const posts = await api("/api/posts?filter=" + filter);
  $("#history").innerHTML = posts.length ? posts.map((p) => `
    <div class="post" data-id="${p.id}">
      <div class="post-head"><strong>${esc(p.filename)}</strong><span class="muted">${fmtDate(p.created_at)}${p.scheduled_at ? " · programada para " + fmtDate(p.scheduled_at) : ""}</span></div>
      <div class="post-text">${esc(p.base_text) || "<em>(sin texto)</em>"}</div>
      <div class="chips">${p.jobs.map((j) => `<span class="chip s-${j.status}">${NETS[j.platform].short}: ${(STATUS_LABEL[j.status] || j.status)}${j.late ? " (tarde)" : ""}${j.metrics && j.metrics.views != null ? ` · 👁 ${fmtNum(j.metrics.views)}` : ""}</span>
        ${j.url && j.status !== "listo_para_subir" ? `<a class="chip" href="${esc(j.url)}" target="_blank" rel="noopener">ver ↗</a>` : ""}`).join("")}</div>
    </div>`).join("") : `<p class="muted">No hay publicaciones${filter !== "todas" ? " con ese filtro" : " todavía"}.</p>`;
  document.querySelectorAll(".post").forEach((el) => (el.onclick = (e) => {
    if (e.target.tagName !== "A") location.hash = "post-" + el.dataset.id;
  }));
  if (posts.some((p) => p.jobs.some((j) => ACTIVE.has(j.status)))) {
    clearInterval(state.refreshTimer); state.refreshTimer = setInterval(loadHistory, 4000);
  }
}

// ---------- detalle ----------
async function loadDetail(id) {
  let post;
  try { post = await api("/api/posts/" + id); } catch (err) { return banner(esc(err.message), "err"); }
  const hasError = post.jobs.some((j) => j.status === "error" || j.status === "reintentando");
  $("#detail").innerHTML = `
    <h2>${esc(post.filename)}</h2>
    <p class="muted">Creada ${fmtDate(post.created_at)}${post.scheduled_at ? " · programada para " + fmtDate(post.scheduled_at) : ""}</p>
    <p style="white-space:pre-wrap">${esc(post.base_text)}</p>
    <div id="jobs"></div>
    ${hasError || post.jobs.some((j) => canMetrics(j) || canSearch(j)) ? `<div class="actions">
      ${hasError ? `<button class="primary" id="retry">Reintentar las que fallaron</button>` : ""}
      ${post.jobs.some((j) => canMetrics(j) || canSearch(j)) ? `<button class="secondary" id="refresh-metrics">Actualizar métricas</button>` : ""}</div>` : ""}`;
  const box = $("#jobs");
  for (const j of post.jobs) {
    const el = $("#tpl-job").content.cloneNode(true);
    $(".net", el).textContent = NETS[j.platform].label;
    const badge = $(".badge", el); badge.textContent = (STATUS_LABEL[j.status] || j.status) + (j.late ? " · salió tarde" : ""); badge.classList.add("s-" + j.status);
    const parts = [];
    if (j.scheduled_at && j.status === "programado") parts.push(`<div>Sale el ${fmtDate(j.scheduled_at)}</div>`);
    if (j.scheduled_at && j.status === "reintentando") parts.push(`<div>Vuelve a probar sola el ${fmtDate(j.scheduled_at)}</div>`);
    if (j.error) parts.push(`<div class="error-msg">${esc(j.error)}</div>`);
    if (j.note) parts.push(`<div class="muted">${esc(j.note)}</div>`);
    if (j.url && j.status !== "listo_para_subir") parts.push(`<div><a href="${esc(j.url)}" target="_blank" rel="noopener">Ver publicación ↗</a></div>`);
    if (j.metrics || canMetrics(j)) {
      const m = j.metrics || {};
      parts.push(`<div class="metrics">${metricsHtml(m) || '<span class="muted">Sin métricas todavía.</span>'}
        ${j.metrics_at ? `<span class="muted">actualizado ${fmtDate(j.metrics_at)}</span>` : ""}
        ${canMetrics(j) ? `<button class="small" data-act="metrics" data-id="${j.id}">↻ Actualizar</button>` : ""}</div>`);
      if (m.note) parts.push(`<div class="muted">${esc(m.note)}</div>`);
      if (m.error) parts.push(`<div class="error-msg">${esc(m.error)}</div>`);
    }
    if (canSearch(j)) {
      parts.push(`<div class="muted">Cuando lo publiques desde la app de TikTok, tocá «Actualizar métricas»: la app lo busca sola por la descripción y lo vincula.</div>`);
    }
    if (needsLink(j)) {
      parts.push(`<div class="actions"><input type="url" data-link="${j.id}" placeholder="…o pegá el link del TikTok publicado" style="flex:1;min-width:14rem">
        <button class="small" data-act="link" data-id="${j.id}">Vincular para ver métricas</button></div>`);
    }
    const btns = [];
    if (j.status === "programado") {
      btns.push(`<input type="datetime-local" data-resched="${j.id}" style="width:auto">`,
        `<button class="small" data-act="reschedule" data-id="${j.id}">Reprogramar</button>`,
        `<button class="small" data-act="cancel" data-id="${j.id}">Cancelar</button>`);
    }
    if (j.status === "listo_para_subir") {
      btns.push(`<button class="small" data-act="copy-open" data-id="${j.id}">Copiar texto y abrir TikTok</button>`,
        `<button class="small" data-act="folder" data-id="${j.id}">Abrir carpeta del video</button>`,
        `<button class="small" data-act="confirm" data-id="${j.id}">Ya lo subí</button>`);
    }
    if (j.platform === "tiktok" && j.status === "borrador_enviado" && !j.metrics_id) {
      btns.push(`<button class="small" data-act="resend" data-id="${j.id}" title="Sube el video otra vez a la bandeja de TikTok">¿No te llegó? Reenviar a TikTok</button>`);
    }
    if (btns.length) parts.push(`<div class="actions">${btns.join("")}</div>`);
    $(".job-body", el).innerHTML = parts.join("");
    box.appendChild(el);
  }
  box.querySelectorAll("button[data-act]").forEach((b) => (b.onclick = () => jobAction(b.dataset.act, Number(b.dataset.id), post)));
  if ($("#refresh-metrics")) $("#refresh-metrics").onclick = async (e) => {
    e.target.disabled = true; e.target.textContent = "Actualizando…";
    try {
      const r = await api(`/api/posts/${id}/metrics`, { method: "POST" });
      if (r.tiktok) banner(esc(r.tiktok));
    } catch (err) { banner(esc(err.message), "err"); }
    loadDetail(id);
  };
  if ($("#retry")) $("#retry").onclick = async () => { await api(`/api/posts/${id}/retry`, { method: "POST" }); loadDetail(id); };
  clearInterval(state.refreshTimer);
  if (post.jobs.some((j) => ACTIVE.has(j.status))) state.refreshTimer = setTimeout(() => loadDetail(id), 3000);
}

async function jobAction(act, id, post) {
  const job = post.jobs.find((j) => j.id === id);
  try {
    if (act === "cancel") await api(`/api/jobs/${id}/cancel`, { method: "POST" });
    if (act === "reschedule") {
      const v = $(`[data-resched="${id}"]`).value;
      if (!v) return banner("Elegí la nueva fecha y hora.", "err");
      await api(`/api/jobs/${id}/reschedule`, { method: "POST", body: JSON.stringify({ scheduled_at: new Date(v).toISOString() }) });
    }
    if (act === "copy-open") {
      try { await navigator.clipboard.writeText(job.text || ""); banner("Texto copiado al portapapeles. Pegalo en TikTok.", "ok"); }
      catch { banner("No pude copiar el texto: copialo de texto.txt en la carpeta.", "err"); }
      window.open("https://www.tiktok.com/upload", "_blank", "noopener");
      return;
    }
    if (act === "metrics") {
      const b = $(`button[data-act="metrics"][data-id="${id}"]`); if (b) { b.disabled = true; b.textContent = "Actualizando…"; }
      await api(`/api/jobs/${id}/metrics`, { method: "POST" });
    }
    if (act === "link") {
      const v = $(`[data-link="${id}"]`).value.trim();
      if (!v) return banner("Pegá el link del video de TikTok (Compartir → Copiar link).", "err");
      await api(`/api/jobs/${id}/link`, { method: "POST", body: JSON.stringify({ link: v }) });
      banner("Video vinculado ✓", "ok");
    }
    if (act === "folder") { await api(`/api/jobs/${id}/open-folder`, { method: "POST" }); return; }
    if (act === "resend") {
      if (!confirm("¿Reenviar el borrador a TikTok? Si después te llegan los dos, borrá uno desde el celular.")) return;
      await api(`/api/jobs/${id}/resend`, { method: "POST" });
      banner("Reenviando a TikTok…", "ok");
    }
    if (act === "confirm") await api(`/api/jobs/${id}/confirm`, { method: "POST" });
    loadDetail(post.id);
  } catch (err) { banner(esc(err.message), "err"); }
}

// ---------- cuentas ----------
async function loadAccounts(only) { // only = redibujar una sola tarjeta, sin perder lo que estés escribiendo en las otras
  const s = await loadStatus();
  const cards = Object.entries(s.accounts).filter(([n]) => !only || n === only).map(([n, a]) => {
    let st, btn;
    if (a.missing_credentials.length) {
      st = `<span class="error-msg">Todavía no cargaste las claves de esta red.</span>`;
      btn = "";
    } else if (a.connected && a.status === "vencida") {
      st = `<span class="error-msg">Token vencido${a.account_name ? " (" + esc(a.account_name) + ")" : ""}</span>`;
      btn = `<a href="/auth/${n}/start"><button class="primary">Reconectar</button></a>`;
    } else if (a.connected) {
      st = `Conectada como <strong>${esc(a.account_name || "—")}</strong>`;
      btn = `<a href="/auth/${n}/start"><button class="secondary">Reconectar</button></a>
             <button class="secondary" data-disc="${n}">Desconectar</button>`;
    } else {
      st = "Desconectada";
      btn = `<a href="/auth/${n}/start"><button class="primary">Conectar</button></a>`;
    }
    const uri = n === "instagram" && a.redirect_uri.startsWith("http://")
      ? "Meta pide una dirección https: usá tu página puente (está en el tutorial)."
      : `Redirect URI para la consola: <code>${esc(a.redirect_uri)}</code>`;
    return `<div class="card" data-card="${n}"><h3>${NETS[n].label}</h3><p>${st}</p>${btn ? `<div class="actions">${btn}</div>` : ""}
      <p class="muted">${uri}</p>
      <details class="keys" data-keys="${n}" ${a.missing_credentials.length ? "open" : ""}>
        <summary>${a.missing_credentials.length ? "Cargar claves" : "Cambiar claves"}</summary><form></form></details></div>`;
  }).join("");
  if (only) $(`[data-card="${only}"]`).outerHTML = cards;
  else $("#accounts").innerHTML = cards;
  document.querySelectorAll("details[data-keys]").forEach((d) => {
    d.ontoggle = () => { if (d.open) loadKeys(d); };
    if (d.open) loadKeys(d);
  });
  document.querySelectorAll("[data-disc]").forEach((b) => (b.onclick = async () => {
    await api(`/api/accounts/${b.dataset.disc}/disconnect`, { method: "POST" }); loadAccounts(b.dataset.disc);
  }));
}

// ---------- claves de cada red ----------
const TUTORIAL = "https://github.com/juanmacristobo/clip-uploader/blob/main/docs/TUTORIAL.md";
const TUTORIAL_STEP = { instagram: "paso-5-instagram", youtube: "paso-4-youtube", tiktok: "paso-3-tiktok" };
async function loadKeys(box) {
  const n = box.dataset.keys, form = $("form", box);
  if (form.dataset.loaded) return;
  form.dataset.loaded = "1";
  let fields;
  try { fields = await api("/api/credentials/" + n); }
  catch (err) { delete form.dataset.loaded; return banner(esc(err.message), "err"); }
  form.innerHTML = `<p class="muted">¿De dónde salen? Seguí el <a href="${TUTORIAL}#${TUTORIAL_STEP[n]}" target="_blank" rel="noopener">tutorial</a>. Se guardan solo en esta PC.</p>
    ${fields.map((f) => `<label class="field"><span>${esc(f.label)}${f.optional ? " (opcional)" : ""}</span>
      <input type="${f.secret ? "password" : "text"}" name="${f.key}" value="${esc(f.value)}" autocomplete="${f.secret ? "new-password" : "off"}" spellcheck="false"
        ${f.optional || f.set ? "" : "required"} placeholder="${f.secret && f.set ? "Ya está guardado. Dejalo vacío para no cambiarlo" : ""}">
      <small class="muted">${esc(f.hint)}</small></label>`).join("")}
    <div class="actions"><button type="submit" class="primary">Guardar claves</button></div>`;
  form.onsubmit = async (e) => {
    e.preventDefault();
    const values = {};
    for (const f of fields) {
      const v = form.elements[f.key].value.trim();
      if (f.secret ? v : v !== f.value) values[f.key] = v;
    }
    if (!Object.keys(values).length) return banner("No cambiaste ninguna clave.");
    const btn = $("button", form); btn.disabled = true;
    try {
      const r = await api("/api/credentials/" + n, { method: "PUT", body: JSON.stringify({ values }) });
      const connected = state.status.accounts[n].connected;
      await loadAccounts(n);
      banner(!r.changed.length ? "Esas claves ya estaban guardadas."
        : `Claves guardadas ✓ Ahora tocá <strong>${connected ? "Reconectar" : "Conectar"}</strong> en ${esc(NETS[n].label)}.`, "ok");
    } catch (err) { btn.disabled = false; banner(esc(err.message), "err"); }
    window.scrollTo({ top: 0 });
  };
}

// ---------- ajustes ----------
async function loadSettings() {
  const s = await loadStatus();
  const f = $("#settings-form");
  f.querySelectorAll("input[name=tiktok_mode]").forEach((r) => (r.checked = r.value === s.settings.tiktok_mode));
  f.youtube_shorts_tag.checked = !!s.settings.youtube_shorts_tag;
  f.tiktok_metrics.checked = !!s.settings.tiktok_metrics;
  f.delete_uploads_when_done.checked = !!s.settings.delete_uploads_when_done;
  f.watch_enabled.checked = !!s.settings.watch_enabled;
  f.watch_folder.value = s.settings.watch_folder || "";
  f.watch_folder.placeholder = s.settings.watch_folder_default || "";
  paintWatchStatus();
  $("#tools").innerHTML = `
    <li>${s.tools.ffprobe ? "✓" : "✗"} ffprobe (FFmpeg) ${s.tools.ffprobe ? "" : "— no lo encuentro: ejecutá <code>instalar.bat</code>"}</li>
    <li>${s.tools.cloudflared ? "✓" : "✗"} cloudflared ${s.tools.cloudflared ? "" : "— no lo encuentro: hace falta para los clips largos de Instagram. Ejecutá <code>instalar.bat</code>"}</li>`;
}
$("#settings-form").addEventListener("submit", (e) => { e.preventDefault(); e.target.dispatchEvent(new Event("change")); });
$("#settings-form").addEventListener("change", async () => {
  const f = $("#settings-form");
  await api("/api/settings", { method: "PUT", body: JSON.stringify({
    tiktok_mode: f.querySelector("input[name=tiktok_mode]:checked")?.value,
    youtube_shorts_tag: f.youtube_shorts_tag.checked,
    tiktok_metrics: f.tiktok_metrics.checked,
    delete_uploads_when_done: f.delete_uploads_when_done.checked,
    watch_enabled: f.watch_enabled.checked,
    watch_folder: f.watch_folder.value }) });
  paintWatchStatus();
  const ok = $("#settings-saved"); ok.hidden = false; setTimeout(() => (ok.hidden = true), 1500);
});

// ---------- plantillas de texto ----------
async function loadTemplates() {
  try { state.templates = await api("/api/templates"); } catch { state.templates = []; }
  return state.templates;
}

// Botones "+ plantilla" debajo del texto base y de cada red
function renderTemplateBars() {
  document.querySelectorAll(".tpl-bar").forEach((bar) => {
    bar.innerHTML = state.templates.length
      ? `<span class="muted">Sumar plantilla:</span> ` + state.templates.map((t) =>
          `<button type="button" class="chip tpl-chip" data-tpl="${t.id}" title="${esc(t.text)}">+ ${esc(t.name)}</button>`).join("")
      : (bar.dataset.insert === "base" ? `<span class="muted">¿Usás siempre los mismos hashtags o firma? Guardalos como <a href="#ajustes">plantilla en Ajustes</a>.</span>` : "");
    bar.querySelectorAll("[data-tpl]").forEach((b) => (b.onclick = () => {
      const tpl = state.templates.find((t) => t.id === Number(b.dataset.tpl));
      const where = bar.dataset.insert;
      const el = where === "base" ? $("#base-text") : $(`#per-network [data-net=${where}][data-kind=text]`);
      if (tpl && el) insertTemplate(el, tpl.text);
    }));
  });
}

// Agrega el texto al final, separado por una línea en blanco (o donde esté el cursor, si estabas escribiendo ahí)
function insertTemplate(el, text) {
  const v = el.value;
  const focused = document.activeElement === el;
  const pos = focused ? el.selectionEnd : v.length;
  const before = v.slice(0, pos), after = v.slice(pos);
  const sep = !before ? "" : before.endsWith("\n\n") ? "" : before.endsWith("\n") ? "\n" : "\n\n";
  el.value = before + sep + text + after;
  const caret = (before + sep + text).length;
  el.focus(); el.setSelectionRange(caret, caret);
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

function renderTemplateManager() {
  $("#templates").innerHTML = state.templates.length ? state.templates.map((t) => `
    <div class="card tpl-card">
      <div class="tpl-head"><strong>${esc(t.name)}</strong>
        <span><button type="button" class="small" data-edit="${t.id}">Editar</button>
        <button type="button" class="small" data-del="${t.id}">Borrar</button></span></div>
      <div class="tpl-text">${esc(t.text)}</div>
    </div>`).join("") : `<p class="muted">Todavía no tenés plantillas.</p>`;
  document.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => {
    const t = state.templates.find((x) => x.id === Number(b.dataset.edit));
    const f = $("#template-form");
    f.tpl_id.value = t.id; f.tpl_name.value = t.name; f.tpl_text.value = t.text;
    $("#template-form-title").textContent = "Editar plantilla";
    $("#template-cancel").hidden = false;
    f.scrollIntoView({ behavior: "smooth", block: "center" }); f.tpl_name.focus();
  }));
  document.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => {
    // primer clic pide confirmación, el segundo borra
    if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "¿Seguro? Borrar"; return; }
    try { await api(`/api/templates/${b.dataset.del}`, { method: "DELETE" }); }
    catch (err) { return banner(esc(err.message), "err"); }
    if ($("#template-form").tpl_id.value === b.dataset.del) resetTemplateForm();
    await loadTemplates(); renderTemplateManager();
  }));
}

function resetTemplateForm() {
  const f = $("#template-form");
  f.reset(); f.tpl_id.value = "";
  $("#template-form-title").textContent = "Nueva plantilla";
  $("#template-cancel").hidden = true;
}
$("#template-cancel").onclick = resetTemplateForm;
$("#template-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target;
  const body = JSON.stringify({ name: f.tpl_name.value, text: f.tpl_text.value });
  try {
    if (f.tpl_id.value) await api(`/api/templates/${f.tpl_id.value}`, { method: "PUT", body });
    else await api("/api/templates", { method: "POST", body });
  } catch (err) { return banner(esc(err.message), "err"); }
  banner("Plantilla guardada ✓", "ok");
  resetTemplateForm();
  await loadTemplates(); renderTemplateManager();
};

async function paintWatchStatus() {
  const el = $("#watch-status");
  try {
    const d = await api("/api/inbox");
    if (!d.enabled) { el.textContent = "Apagada."; return; }
    el.innerHTML = d.exists ? `✓ Mirando <code>${esc(d.folder)}</code>. Si dejás el campo vacío usa la de por defecto.`
      : `<span class="error-msg">✗ No encuentro <code>${esc(d.folder)}</code>. Pegá la ruta completa de la carpeta donde exportás tus clips.</span>`;
  } catch { el.textContent = ""; }
}

// ---------- modo oscuro ----------
const themeBtn = $("#theme-toggle");
function paintThemeButton() {
  const dark = document.documentElement.dataset.theme === "dark";
  themeBtn.textContent = dark ? "☀ Modo claro" : "☾ Modo oscuro";
}
themeBtn.onclick = () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  localStorage.setItem("theme", next);
  paintThemeButton();
};
// si nunca elegiste, sigue al sistema cuando lo cambiás
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (e) => {
  if (!localStorage.getItem("theme")) { document.documentElement.dataset.theme = e.matches ? "dark" : "light"; paintThemeButton(); }
});
paintThemeButton();

route();
