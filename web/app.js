"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc =(s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtT = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return r.json();
}

let state = { current: null, platforms: [], pollTimer: null, status: null };

// ------------------------------------------------------------------ onglets
$$(".tab").forEach((b) => b.addEventListener("click", () => {
  $$(".tab").forEach((x) => x.classList.toggle("active", x === b));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === "tab-" + b.dataset.tab));
  if (b.dataset.tab === "schedule") loadSchedule();
}));

// ------------------------------------------------------------------ statut
async function loadStatus() {
  const s = await api("/api/status");
  state.status = s;
  $("#status").innerHTML = `
    <span class="pill ${s.claude ? "ok" : "warn"}" title="${s.claude ? s.claude_model : "Lancez « ant auth login » ou définissez ANTHROPIC_API_KEY"}">IA : ${s.claude ? "Claude" : "heuristique"}</span>
    <span class="pill">Whisper ${esc(s.whisper_model)}</span>
    <span class="pill ${s.face_detector === "yunet" ? "ok" : ""}" title="Détecteur de visages">Visages : ${s.face_detector === "yunet" ? "YuNet" : "Haar"}</span>`;
  if (!s.claude) $("#o-ai").checked = false;
}

// ------------------------------------------------------------------ import
let selectedFile = null;
const drop = $("#drop");
$("#file").addEventListener("change", (e) => pickFile(e.target.files[0]));
["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => pickFile(e.dataTransfer.files[0]));
// Dans la fenêtre du logiciel : vrai sélecteur de fichiers Windows, la vidéo est lue sur place (aucune copie)
drop.addEventListener("click", async (e) => {
  if (!window.pywebview || !window.pywebview.api) return;
  e.preventDefault();
  const p = await window.pywebview.api.pick_video();
  if (!p) return;
  selectedFile = null;
  $("#path").value = p;
  $("#drop-label").innerHTML = `<b>${esc(p.split(/[\\/]/).pop())}</b><br><small>lue sur place, sans copie</small>`;
});
function pickFile(f) {
  if (!f) return;
  selectedFile = f;
  $("#drop-label").innerHTML = `<b>${esc(f.name)}</b><br><small>${(f.size / 1e6).toFixed(0)} Mo</small>`;
}

function uploadFile(file) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const fd = new FormData();
    fd.append("file", file);
    xhr.upload.onprogress = (e) => { $("#upload-progress").textContent = `Envoi : ${Math.round((e.loaded / e.total) * 100)} %`; };
    xhr.onload = () => (xhr.status < 300 ? resolve(JSON.parse(xhr.responseText)) : reject(new Error(xhr.responseText)));
    xhr.onerror = () => reject(new Error("Échec de l'envoi"));
    xhr.open("POST", "/api/upload");
    xhr.send(fd);
  });
}

$("#go").addEventListener("click", async () => {
  const path = $("#path").value.trim();
  if (!selectedFile && !path) return alert("Choisissez une vidéo ou indiquez un chemin.");
  const btn = $("#go");
  btn.disabled = true;
  try {
    const body = {
      options: {
        n_clips: nAuto() ? 0 : +$("#o-n").value, min_score: +$("#o-score").value, style_preset: $("#o-style").value,
        min_dur: +$("#o-min").value, max_dur: +$("#o-max").value,
        language: $("#o-lang").value, whisper_model: $("#o-whisper").value, layout: "auto",
        resolution: +$("#o-res").value, translate_to: $("#o-translate").value,
        use_ai: $("#o-ai").checked, teaser: $("#o-teaser").checked, instructions: $("#o-instr").value,
      },
    };
    if (selectedFile) {
      const up = await uploadFile(selectedFile);
      body.upload_id = up.upload_id;
      body.name = up.name;
    } else body.path = path;
    const job = await api("/api/jobs", { method: "POST", body: JSON.stringify(body) });
    $("#upload-progress").textContent = "";
    selectedFile = null;
    $("#drop-label").innerHTML = "Glissez une vidéo ici<br><small>ou cliquez pour choisir</small>";
    await loadJobs();
    openJob(job.id);
  } catch (e) {
    alert("Erreur : " + e.message);
  } finally {
    btn.disabled = false;
  }
});

// ------------------------------------------------------------------ projets
async function loadJobs() {
  const jobs = await api("/api/jobs");
  $("#jobs").innerHTML = jobs.map((j) => `
    <li data-id="${j.id}" class="${state.current === j.id ? "active" : ""}">
      <span class="name">${esc(j.name)}</span>
      <span class="muted">${j.status === "done" ? j.n_clips + " clips" : j.status === "error" ? "erreur" : j.status === "cancelled" ? "annulé" : j.status === "queued" ? "en file" : Math.round(j.progress * 100) + " %"}</span>
    </li>`).join("") || `<li class="muted">Aucun projet</li>`;
  $$("#jobs li[data-id]").forEach((li) => li.addEventListener("click", () => openJob(li.dataset.id)));
}

async function openJob(id) {
  state.current = id;
  clearTimeout(state.pollTimer);
  $$("#jobs li").forEach((li) => li.classList.toggle("active", li.dataset.id === id));
  await refreshJob();
}

let lastRender = "";
async function refreshJob() {
  const id = state.current;
  if (!id) return;
  let job;
  try { job = await api(`/api/jobs/${id}`); } catch { return; }
  if (id !== state.current) return;
  const busy = job.status === "running" || job.status === "queued" || job.clips.some((c) => c.status === "running" || c.status === "queued");
  const sig = JSON.stringify([job.status, job.step, job.queue_ahead, job.queue_current, Math.round(job.progress * 100), job.clips.map((c) => [c.status, c.version, Math.round((c.progress || 0) * 20)])]);
  if (sig !== lastRender) {
    lastRender = sig;
    renderJob(job, busy);
  }
  if (busy) state.pollTimer = setTimeout(refreshJob, 1500);
  else loadJobs();
}

function scoreClass(s) { return s >= 75 ? "hi" : s >= 50 ? "mid" : "lo"; }

function renderJob(job, busy) {
  const v = $("#job-view");
  const head = `
    <div class="job-head">
      <h2>${esc(job.name)}</h2>
      ${job.clips.some((c) => c.status === "done") ? `<button class="small" id="open-job">📂 Ouvrir le dossier</button>` : ""}
      ${busy ? `<button class="small" id="cancel-job">Annuler</button>` : ""}
      ${!busy && job.clips.length ? `<select class="small" id="rerender-style" title="Style des sous-titres pour le re-rendu">
        <option value="__keep">Sous-titres : style du projet</option>
        ${stylePresets.map((p) => `<option value="${esc(p.id)}"${p.id === "" ? " selected" : ""}>Sous-titres : ${esc(p.label)}</option>`).join("")}
      </select><button class="small" id="rerender-all">↻ Tout re-générer</button>` : ""}
      <button class="small" id="del-job">Supprimer</button>
    </div>
    ${job.status === "queued"
      ? `<div class="queue">⏳ En file d'attente : ${job.queue_ahead} projet(s) à traiter avant celui-ci${job.queue_current ? ` — en cours : <b>${esc(job.queue_current)}</b>` : ""}. Il démarrera automatiquement.</div>`
      : busy ? `<div class="muted">${esc(job.step)} — ${Math.round(job.progress * 100)} %</div><div class="progress"><div style="width:${job.progress * 100}%"></div></div>` : ""}
    ${job.status === "cancelled" ? `<div class="muted">Projet annulé.</div>` : ""}
    ${job.error ? `<div class="error">⚠ ${esc(job.error)}</div>` : ""}
    <div class="note">${esc(job.note || "")}${job.meta ? ` · Source ${job.meta.width}×${job.meta.height}, ${fmtT(job.meta.duration)}` : ""}${job.language ? ` · langue : ${esc(job.language)}` : ""}</div>`;
  const clips = job.clips.map((c, i) => {
    const base = `/media/${job.id}/clips/`;
    const ver = `?v=${c.version || 0}`;
    const media = c.status === "done"
      ? `<video src="${base}${c.video}${ver}" poster="${base}${c.thumb}${ver}" controls preload="none" playsinline></video>`
      : `<span>${c.status === "running" ? "Rendu… " + Math.round((c.progress || 0) * 100) + " %" : "En attente"}</span>`;
    const bd = c.breakdown || {};
    const bars = ["hook", "flow", "value", "trend"].filter((k) => k in bd)
      .map((k) => `<span>${{ hook: "Accroche", flow: "Rythme", value: "Valeur", trend: "Tendance" }[k]}</span><div class="bar"><div style="width:${(bd[k] / 25) * 100}%"></div></div>`).join("");
    return `
      <div class="clip">
        <div class="media">${media}<div class="score ${scoreClass(c.score)}">${c.score}</div></div>
        <div class="body">
          <div class="title">${esc(c.title)}</div>
          <div class="muted">${fmtT(c.start)} → ${fmtT(c.end)} · ${(c.end - c.start).toFixed(0)} s${c.teaser ? " · teaser" : ""}${c.layout ? " · " + ({ fill: "recadrage serré", zoom: "cadrage élargi", fit: "plan entier", mixte: "cadrage automatique (mixte)" }[c.layout] || c.layout) : ""}${c.shots ? ` · ${c.shots.length} plan(s)` : ""}</div>
          ${bars ? `<div class="bars">${bars}</div>` : ""}
          <div class="why">${esc(c.justification)}</div>
          ${c.warning ? `<div class="error">${esc(c.warning)}</div>` : ""}
          <div class="tags">${(c.keywords || []).map((k) => `<span class="tag">${esc(k)}</span>`).join("")}</div>
          <div class="actions">
            ${c.status === "done" ? `<a class="button" href="${base}${c.video}" download><button class="small">⬇ MP4</button></a>
            <a href="${base}${c.srt}" download><button class="small">SRT</button></a>` : ""}
            <button class="small" data-edit="${i}">Modifier</button>
            ${c.status === "done" ? `<button class="small" data-sched="${i}">Programmer</button>` : ""}
          </div>
        </div>
      </div>`;
  }).join("");
  v.innerHTML = head + `<div class="clips">${clips}</div>`;
  $("#del-job").onclick = async () => {
    if (!confirm("Supprimer ce projet et ses clips ?")) return;
    await api(`/api/jobs/${job.id}`, { method: "DELETE" });
    state.current = null;
    v.innerHTML = "";
    loadJobs();
  };
  const openBtn = $("#open-job");
  if (openBtn) openBtn.onclick = () => api(`/api/jobs/${job.id}/open`, { method: "POST" }).catch((e) => alert(e.message));
  const allBtn = $("#rerender-all");
  if (allBtn) allBtn.onclick = async () => {
    if (!confirm("Re-générer tous les clips (recadrage et sous-titres recalculés) ?")) return;
    const pick = $("#rerender-style").value;
    const preset = stylePresets.find((p) => p.id === pick);
    const body = pick !== "__keep" && preset ? { style: preset.style } : {};
    for (let i = 0; i < job.clips.length; i++) {
      await api(`/api/jobs/${job.id}/clips/${i}/render`, { method: "POST", body: JSON.stringify(body) });
    }
    lastRender = "";
    refreshJob();
  };
  const cancelBtn = $("#cancel-job");
  if (cancelBtn) cancelBtn.onclick = async () => {
    if (!confirm("Annuler ce projet ? Les clips déjà rendus sont conservés.")) return;
    await api(`/api/jobs/${job.id}/cancel`, { method: "POST" });
    lastRender = "";
    refreshJob();
  };
  $$("[data-edit]", v).forEach((b) => (b.onclick = () => editClip(job, +b.dataset.edit)));
  $$("[data-sched]", v).forEach((b) => (b.onclick = () => scheduleClip(job, +b.dataset.sched)));
}

// ------------------------------------------------------------------ édition
function editClip(job, i) {
  const c = job.clips[i];
  const f = $("#edit-form");
  f.start.value = c.start; f.end.value = c.end; f.title.value = c.title; f.hook_text.value = c.hook_text;
  f.keywords.value = (c.keywords || []).join(", "); f.layout.value = c.layout_req || "";
  const pos = c.style && c.style.position;
  f.zone.value = [...f.zone.options].some((o) => o.value && Math.abs(+o.value - pos) < 0.015) ? [...f.zone.options].find((o) => o.value && Math.abs(+o.value - pos) < 0.015).value : "";
  f.preset.value = (c.style && c.style.preset) || ""; f.teaser.checked = !!c.teaser; f.teaser.disabled = !c.teaser;
  const dlg = $("#dlg-edit");
  dlg.returnValue = "";
  dlg.showModal();
  dlg.onclose = async () => {
    if (dlg.returnValue !== "ok") return;
    const body = {
      start: +f.start.value, end: +f.end.value, title: f.title.value, hook_text: f.hook_text.value,
      keywords: f.keywords.value.split(",").map((s) => s.trim()).filter(Boolean),
      layout: f.layout.value, teaser: c.teaser ? f.teaser.checked : null,
    };
    if (f.preset.value) body.style = { ...(c.style || job.options.style || {}), preset: f.preset.value };
    if (f.zone.value) body.style = { ...(body.style || c.style || job.options.style || {}), position: +f.zone.value };
    try {
      await api(`/api/jobs/${job.id}/clips/${i}/render`, { method: "POST", body: JSON.stringify(body) });
      lastRender = "";
      refreshJob();
    } catch (e) { alert(e.message); }
  };
}

// ------------------------------------------------------------------ planification
async function loadPlatforms() {
  state.platforms = await api("/api/platforms");
  $("#platforms").innerHTML = state.platforms.map((p) => `
    <div class="platform">
      <b>${esc(p.label)} ${p.mode === "api" ? (p.configured ? "✅" : "⚪") : "📥"}</b>
      <p>${esc(p.help)}</p>
      ${p.id === "youtube" && !p.configured ? `<button class="small" id="yt-connect">Connecter</button>` : ""}
    </div>`).join("");
  const yt = $("#yt-connect");
  if (yt) yt.onclick = async () => {
    try { alert((await api("/api/platforms/youtube/connect", { method: "POST" })).message); } catch (e) { alert(e.message); }
  };
}

function scheduleClip(job, i) {
  const c = job.clips[i];
  const f = $("#schedule-form");
  $("#sch-platforms").innerHTML = state.platforms.map((p) =>
    `<label class="check"><input type="checkbox" value="${p.id}"> ${esc(p.label)}${p.mode === "outbox" ? " 📥" : p.configured ? "" : " (non connecté)"}</label>`).join("");
  const d = new Date(Date.now() + 3600e3);
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  f.when.value = d.toISOString().slice(0, 16);
  f.title.value = c.title || "";
  f.description.value = [c.description, (c.hashtags || []).map((h) => (h.startsWith("#") ? h : "#" + h)).join(" ")].filter(Boolean).join("\n\n");
  const dlg = $("#dlg-schedule");
  dlg.returnValue = "";
  dlg.showModal();
  dlg.onclose = async () => {
    if (dlg.returnValue !== "ok") return;
    const platforms = $$("#sch-platforms input:checked").map((x) => x.value);
    if (!platforms.length) return alert("Choisissez au moins une plateforme.");
    try {
      await api("/api/schedule", { method: "POST", body: JSON.stringify({
        job_id: job.id, clip_index: i, platforms, when: f.when.value, title: f.title.value,
        description: f.description.value, privacy: f.privacy.value,
      }) });
      alert(`Programmé sur ${platforms.length} plateforme(s).`);
    } catch (e) { alert(e.message); }
  };
}

const STATUS_FR = { scheduled: "Programmé", publishing: "Envoi…", published: "Publié", manual: "Prêt (outbox)", error: "Erreur" };
async function loadSchedule() {
  await loadPlatforms();
  const posts = await api("/api/schedule");
  $("#posts").innerHTML = posts.map((p) => {
    let res = {};
    try { res = JSON.parse(p.result || "{}"); } catch {}
    const label = (state.platforms.find((x) => x.id === p.platform) || {}).label || p.platform;
    return `<tr>
      <td>${new Date(p.scheduled_at * 1000).toLocaleString("fr-FR")}</td>
      <td>${esc(label)}</td><td>${esc(p.title)}</td>
      <td class="st-${p.status}" title="${esc(p.error || res.path || "")}">${STATUS_FR[p.status] || p.status}${res.url ? ` · <a href="${esc(res.url)}" target="_blank">voir</a>` : ""}${p.error ? " — " + esc(p.error.slice(0, 80)) : ""}</td>
      <td>${p.status === "scheduled" || p.status === "error" ? `<button class="small" data-now="${p.id}">Publier maintenant</button> <button class="small" data-del="${p.id}">✕</button>` : ""}</td>
    </tr>`;
  }).join("") || `<tr><td colspan="5" class="muted">Aucune publication programmée.</td></tr>`;
  $$("[data-now]").forEach((b) => (b.onclick = async () => { await api(`/api/schedule/${b.dataset.now}/now`, { method: "POST" }); setTimeout(loadSchedule, 1000); }));
  $$("[data-del]").forEach((b) => (b.onclick = async () => { await api(`/api/schedule/${b.dataset.del}`, { method: "DELETE" }); loadSchedule(); }));
}

// ------------------------------------------------------------------ charte graphique
const brandForm = $("#brand-form");
const PRESET_NAMES = { karaoke: "Karaoké", pop: "Mot à mot", box: "Bloc glissant", neon: "Néon", bounce: "Rebond", minimal: "Minimal" };
const PALETTES = [
  { name: "Jaune pop", text_color: "#FFFFFF", highlight_color: "#FFE600", keyword_color: "#2BE07A", box_color: "#7C3AED", stroke_color: "#000000" },
  { name: "Vert fluo", text_color: "#FFFFFF", highlight_color: "#39FF14", keyword_color: "#FFE600", box_color: "#16A34A", stroke_color: "#000000" },
  { name: "Néon", text_color: "#FFFFFF", highlight_color: "#00F0FF", keyword_color: "#FF3DD8", box_color: "#0EA5E9", stroke_color: "#0B0B2B" },
  { name: "Rose bonbon", text_color: "#FFFFFF", highlight_color: "#FF4FA3", keyword_color: "#FFD400", box_color: "#FF2D87", stroke_color: "#000000" },
  { name: "Rouge feu", text_color: "#FFFFFF", highlight_color: "#FF3B30", keyword_color: "#FFD400", box_color: "#E11D48", stroke_color: "#000000" },
  { name: "Bleu électrique", text_color: "#FFFFFF", highlight_color: "#3BA7FF", keyword_color: "#FFE600", box_color: "#2563EB", stroke_color: "#000000" },
  { name: "Orange", text_color: "#FFFFFF", highlight_color: "#FF9F0A", keyword_color: "#FFFFFF", box_color: "#F97316", stroke_color: "#000000" },
  { name: "Sobre", text_color: "#FFFFFF", highlight_color: "#FFFFFF", keyword_color: "#E5E5E5", box_color: "#111111", stroke_color: "#000000" },
  { name: "Noir sur blanc", text_color: "#111111", highlight_color: "#7C3AED", keyword_color: "#E11D48", box_color: "#FFE600", stroke_color: "#FFFFFF" },
];

function setField(name, value) {
  const el = brandForm.elements[name];
  if (!el) return;
  if (el.type === "checkbox") el.checked = !!value; else el.value = value;
}
function markSelected() {
  const b = brandValues();
  $$("#preset-list button").forEach((x) => x.classList.toggle("sel", x.dataset.v === b.preset));
  $$("#font-list button").forEach((x) => x.classList.toggle("sel", x.dataset.v === b.font));
  $$("#palettes button").forEach((x) => {
    const p = PALETTES[+x.dataset.i];
    x.classList.toggle("sel", ["text_color", "highlight_color", "keyword_color", "stroke_color"].every((k) => p[k].toLowerCase() === (b[k] || "").toLowerCase()));
  });
}
async function buildBrandPickers() {
  const info = await api("/api/fonts");
  $("#preset-list").innerHTML = Object.entries(info.presets).map(([k, d]) =>
    `<button type="button" data-v="${k}"><b>${PRESET_NAMES[k] || k}</b>${esc(d.split(" : ")[1] || d)}</button>`).join("");
  $("#font-list").innerHTML = `<button type="button" data-v="" title="Police automatique">Auto${info.default ? " (" + esc(info.default) + ")" : ""}</button>` +
    info.fonts.map((f) => `<button type="button" data-v="${esc(f.id)}" title="${esc(f.label)}"><img alt="${esc(f.label)}" src="/api/fonts/${encodeURIComponent(f.id)}/sample.png"></button>`).join("");
  $("#palettes").innerHTML = PALETTES.map((p, i) =>
    `<button type="button" data-i="${i}"><i style="background:${p.highlight_color}"></i><i style="background:${p.keyword_color}"></i>${p.name}</button>`).join("");
  $$("#preset-list button").forEach((b) => (b.onclick = () => { setField("preset", b.dataset.v); brandChanged(); }));
  $$("#font-list button").forEach((b) => (b.onclick = () => { setField("font", b.dataset.v); brandChanged(); }));
  $$("#palettes button").forEach((b) => (b.onclick = () => {
    const p = PALETTES[+b.dataset.i];
    for (const k of ["text_color", "highlight_color", "keyword_color", "box_color", "stroke_color"]) setField(k, p[k]);
    brandChanged();
  }));
}
let brandLoaded = false;
async function loadBrand() {
  // les valeurs d'abord : si les sélecteurs (polices…) échouent, le formulaire reste complet
  const b = await api("/api/brand");
  for (const [k, v] of Object.entries(b)) setField(k, v);
  brandLoaded = true;
  try { await buildBrandPickers(); } catch (e) { console.warn("sélecteurs de style indisponibles", e); }
  updatePreview();
}
function brandValues() {
  const o = {};
  for (const el of brandForm.elements) {
    if (!el.name) continue;
    o[el.name] = el.type === "checkbox" ? el.checked : el.type === "number" || el.type === "range" ? +el.value : el.value;
  }
  return o;
}
// aperçu : petit clip rendu par le moteur d'export (débounce pour ne pas rendre à chaque frappe)
let pvTimer = null, pvSeq = 0, pvUrl = null;
function updatePreview() {
  markSelected();
  placeZone();
  clearTimeout(pvTimer);
  pvTimer = setTimeout(async () => {
    const seq = ++pvSeq;
    $("#pv-loading").classList.add("on");
    try {
      const r = await fetch("/api/brand/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(brandValues()) });
      if (!r.ok || seq !== pvSeq) return;
      const url = URL.createObjectURL(await r.blob());
      const v = $("#pv-video");
      v.muted = true;
      v.src = url;
      v.play().catch(() => {});
      if (pvUrl) URL.revokeObjectURL(pvUrl);
      pvUrl = url;
    } finally {
      if (seq === pvSeq) $("#pv-loading").classList.remove("on");
    }
  }, 450);
}
function brandChanged() { updatePreview(); }

// zone des sous-titres : cadre pointillé sur l'aperçu, déplaçable à la souris
function placeZone() {
  const b = brandValues();
  const box = $("#zone-box");
  box.style.top = (b.position * 100).toFixed(1) + "%";
  box.style.width = (b.zone_width * 100).toFixed(0) + "%";
  box.style.height = Math.max(6, (b.font_size * 2.3) / 1920 * 100).toFixed(1) + "%";  // ~2 lignes
  box.hidden = !b.enabled;
  $("#pos-val").textContent = Math.round(b.position * 100) + " %";
  $("#zw-val").textContent = Math.round(b.zone_width * 100) + " %";
  $$(".zone-bar button").forEach((x) => x.classList.toggle("sel", Math.abs(+x.dataset.pos - b.position) < 0.015));
}
(() => {
  const box = $("#zone-box"), screen = $("#preview");
  let dragging = false;
  box.addEventListener("pointerdown", (e) => { dragging = true; box.setPointerCapture(e.pointerId); box.classList.add("drag"); e.stopPropagation(); });
  box.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const r = screen.getBoundingClientRect();
    const pos = Math.min(0.95, Math.max(0.1, (e.clientY - r.top) / r.height));
    setField("position", pos.toFixed(2));
    placeZone();
  });
  const end = () => { if (!dragging) return; dragging = false; box.classList.remove("drag"); updatePreview(); };
  box.addEventListener("pointerup", end);
  box.addEventListener("pointercancel", end);
  box.addEventListener("click", (e) => e.stopPropagation());  // ne relance pas la vidéo
  $$(".zone-bar button").forEach((x) => (x.onclick = () => { setField("position", x.dataset.pos); updatePreview(); }));
})();
$("#preview").addEventListener("click", () => { const v = $("#pv-video"); v.currentTime = 0; v.play().catch(() => {}); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) $("#pv-video").play().catch(() => {}); });
brandForm.addEventListener("input", updatePreview);
brandForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!brandLoaded) return alert("La charte n'est pas encore chargée : relancez le logiciel puis réessayez.");
  const vals = brandValues();
  if (!vals.enabled && !confirm("Les sous-titres sont désactivés : les prochains clips n'en auront pas. Enregistrer quand même ?")) return;
  await api("/api/brand", { method: "PUT", body: JSON.stringify(vals) });
  $("#brand-saved").textContent = "Charte enregistrée — appliquée aux prochains projets.";
  loadStylePresets();
  setTimeout(() => ($("#brand-saved").textContent = ""), 3000);
});

// ------------------------------------------------------------------ presets de sous-titres
let stylePresets = [];
async function previewInto(video, style) {
  const r = await fetch("/api/brand/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(style) });
  if (!r.ok) return;
  if (video.src.startsWith("blob:")) URL.revokeObjectURL(video.src);
  video.muted = true;
  video.src = URL.createObjectURL(await r.blob());
  video.play().catch(() => {});
}
async function loadStylePresets(selectId) {
  stylePresets = await api("/api/style-presets");
  const groups = { brand: "", builtin: "Presets intégrés", user: "Mes presets" };
  for (const sel of [$("#o-style"), $("#b-preset")]) {
    const cur = selectId !== undefined && sel.id === "b-preset" ? selectId : sel.value;
    let html = "";
    for (const kind of ["brand", "builtin", "user"]) {
      const items = stylePresets.filter((p) => p.kind === kind);
      if (!items.length) continue;
      const opts = items.map((p) => `<option value="${esc(p.id)}">${esc(p.label)}</option>`).join("");
      html += groups[kind] ? `<optgroup label="${groups[kind]}">${opts}</optgroup>` : opts;
    }
    sel.innerHTML = html;
    if ([...sel.options].some((o) => o.value === cur)) sel.value = cur;
  }
  if (localStorage.getItem("ts_style") !== null && !selectId) {
    const v = localStorage.getItem("ts_style");
    if ([...$("#o-style").options].some((o) => o.value === v)) $("#o-style").value = v;
  }
  onStylePick();
  $("#b-del-preset").hidden = !$("#b-preset").value.startsWith("user-");
}
function onStylePick() {
  const p = stylePresets.find((x) => x.id === $("#o-style").value);
  if (!p) return;
  $("#o-style-desc").textContent = p.description;
  previewInto($("#o-style-pv"), p.style);
}
$("#o-style").addEventListener("change", onStylePick);
$("#b-preset").addEventListener("change", () => {
  const p = stylePresets.find((x) => x.id === $("#b-preset").value);
  $("#b-del-preset").hidden = !(p && p.kind === "user");
  if (!p) return;
  for (const [k, v] of Object.entries(p.style)) setField(k, v);
  updatePreview();
});
$("#b-save-preset").addEventListener("click", async () => {
  const label = prompt("Nom du preset :", "Mon style");
  if (!label) return;
  const r = await api("/api/style-presets", { method: "POST", body: JSON.stringify({ label, style: brandValues() }) });
  await loadStylePresets(r.id);
  $("#brand-saved").textContent = `Preset « ${label} » enregistré : il est proposé dans les options des nouveaux projets.`;
  setTimeout(() => ($("#brand-saved").textContent = ""), 4000);
});
$("#b-del-preset").addEventListener("click", async () => {
  const id = $("#b-preset").value;
  if (!id.startsWith("user-") || !confirm("Supprimer ce preset ?")) return;
  await api(`/api/style-presets/${encodeURIComponent(id)}`, { method: "DELETE" });
  await loadStylePresets("");
});

// nombre de clips : valeur maximale, ou « Auto » (selon la durée de la vidéo et la qualité des passages)
const nAuto = () => $("#o-n-auto").classList.contains("on");
function setNAuto(on) {
  $("#o-n-auto").classList.toggle("on", on);
  $("#o-n").disabled = on;
  $("#o-n-hint").textContent = on ? "tous les bons passages" : "au maximum";
  localStorage.setItem("ts_n_auto", on ? "1" : "0");
}
$("#o-n-auto").addEventListener("click", () => setNAuto(!nAuto()));
setNAuto(localStorage.getItem("ts_n_auto") === "1");

// options du dernier projet mémorisées (nombre de clips, score, style…)
const OPT_IDS = ["o-n", "o-score", "o-lang", "o-min", "o-max", "o-res", "o-whisper", "o-translate", "o-style"];
for (const id of OPT_IDS) {
  const v = localStorage.getItem("ts_" + id);
  if (v !== null && id !== "o-style" && $("#" + id)) $("#" + id).value = v;
  $("#" + id)?.addEventListener("change", () => {
    localStorage.setItem("ts_" + id, $("#" + id).value);
    if (id === "o-style") localStorage.setItem("ts_style", $("#o-style").value);
  });
}

// ------------------------------------------------------------------ démarrage
loadStatus();
loadJobs();
loadBrand();
loadStylePresets();
loadPlatforms();
