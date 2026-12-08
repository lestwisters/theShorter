"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc =(s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtT = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!r.ok) {
    let msg = r.statusText;
    try {
      const d = (await r.json()).detail;
      msg = typeof d === "string" ? d : Array.isArray(d) ? d.map((x) => x.msg || JSON.stringify(x)).join(" ; ") : msg;
    } catch {}
    throw new Error(msg);
  }
  return r.json();
}

let state = { current: null, platforms: [], social: {}, pollTimer: null, status: null };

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
$("#schedule-many").onclick = async () => {
  const jobs = (await api("/api/jobs")).filter((j) => j.n_clips > 0);
  if (!jobs.length) return alert("Aucun projet avec des clips rendus.");
  scheduleMany(state.current && jobs.some((j) => j.id === state.current) ? [state.current] : jobs.map((j) => j.id));
};

async function loadJobs() {
  const jobs = await api("/api/jobs");
  $("#jobs").innerHTML = jobs.map((j) => `
    <li data-id="${j.id}" class="${state.current === j.id ? "active" : ""}">
      <span class="name">${esc(j.name)}</span>
      <span class="muted">${j.status === "done" ? j.n_clips + " clips" : j.resumable && j.status !== "error" && j.status !== "cancelled" ? "⏸ interrompu" : j.status === "error" ? "erreur" : j.status === "cancelled" ? "annulé" : j.status === "queued" ? "en file" : Math.round(j.progress * 100) + " %"}</span>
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
  const busy = !job.resumable && (job.status === "running" || job.status === "queued" || job.clips.some((c) => c.status === "running" || c.status === "queued"));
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
      ${job.resumable ? `<button class="small primary" id="resume-job">▶ Reprendre</button>` : ""}
      ${!busy && job.clips.length ? `<select class="small" id="rerender-style" title="Style des sous-titres pour le re-rendu">
        <option value="__keep">Sous-titres : style du projet</option>
        ${stylePresets.map((p) => `<option value="${esc(p.id)}"${p.id === "" ? " selected" : ""}>Sous-titres : ${esc(p.label)}</option>`).join("")}
      </select><button class="small" id="rerender-all">↻ Tout re-générer</button>` : ""}
      ${!busy && job.clips.some((c) => c.status === "done") ? `<button class="small" id="upload-all">⏫ Envoyer maintenant</button><button class="small" id="schedule-all">📅 Tout programmer</button>` : ""}
      <button class="small" id="del-job">Supprimer</button>
    </div>
    ${job.status === "queued"
      ? `<div class="queue">⏳ En file d'attente : ${job.queue_ahead} projet(s) à traiter avant celui-ci${job.queue_current ? ` — en cours : <b>${esc(job.queue_current)}</b>` : ""}. Il démarrera automatiquement.</div>`
      : busy ? `<div class="muted">${esc(job.step)} — ${Math.round(job.progress * 100)} %</div><div class="progress"><div style="width:${job.progress * 100}%"></div></div>` : ""}
    ${job.resumable && (job.status === "running" || job.status === "queued") ? `<div class="queue">⏸ Traitement interrompu à l'étape « ${esc(job.step)} » (${Math.round(job.progress * 100)} %). Cliquez sur <b>Reprendre</b> : la transcription déjà faite et les clips déjà rendus sont conservés.</div>` : ""}
    ${job.status === "cancelled" ? `<div class="muted">Projet annulé.${job.resumable ? " Cliquez sur <b>Reprendre</b> pour le relancer là où il s'était arrêté." : ""}</div>` : ""}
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
            ${c.status === "done" ? `<button class="small" data-up="${i}">Envoyer</button> <button class="small" data-sched="${i}">Programmer</button>` : ""}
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
  const resumeBtn = $("#resume-job");
  if (resumeBtn) resumeBtn.onclick = async () => {
    resumeBtn.disabled = true;
    try { await api(`/api/jobs/${job.id}/resume`, { method: "POST" }); } catch (e) { alert(e.message); }
    lastRender = "";
    clearTimeout(state.pollTimer);
    refreshJob();
    loadJobs();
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
  const schAll = $("#schedule-all");
  if (schAll) schAll.onclick = () => scheduleAll(job);
  const upAll = $("#upload-all");
  if (upAll) upAll.onclick = () => uploadClips(job);
  $$("[data-up]", v).forEach((b) => (b.onclick = () => uploadClips(job, [+b.dataset.up])));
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
// cibles de publication : un compte (« youtube:<id> », « tiktok:<id> ») ou une plateforme sans compte
function targets() {
  const out = [];
  for (const p of state.platforms) {
    if (p.multi) {
      for (const a of p.accounts || []) out.push({ id: `${p.id}:${a.id}`, platform: p.id, label: `${p.label} · ${a.label}`, configured: a.configured, mode: "api" });
      if (p.id === "tiktok" || p.id === "instagram") out.push({ id: p.id, platform: p.id, label: `${p.id === "tiktok" ? "TikTok" : "Instagram"} (à la main)`, configured: true, mode: "outbox" });
    } else out.push({ id: p.id, platform: p.id, label: p.label, configured: p.configured, mode: p.mode });
  }
  return out;
}
const postTarget = (p) => (p.account_id ? `${p.platform}:${p.account_id}` : p.platform);
const targetLabel = (id) => (targets().find((t) => t.id === id) || {}).label || id;
const isNative = (p) => !!p.account_id && ["youtube", "tiktok", "instagram"].includes(p.platform);
const SITE = { youtube: "YouTube", tiktok: "TikTok", instagram: "Instagram" };
const STUDIO = { youtube: "YouTube Studio", tiktok: "TikTok Studio", instagram: "Meta Business Suite" };

function targetChecks(name, checked) {
  const ts = targets();
  const def = checked || ts.filter((t) => t.mode === "api" && t.configured).slice(0, 1).map((t) => t.id);
  return ts.map((t) => {
    const off = t.mode === "api" && !t.configured;
    return `<label class="check${off ? " bt-off" : ""}" title="${off ? "Compte à (re)connecter dans l'onglet Planification" : ""}"><input type="checkbox"${name ? ` name="${name}"` : ""} value="${esc(t.id)}"${off ? " disabled" : def.includes(t.id) ? " checked" : ""}> ${esc(t.label)}${t.mode === "outbox" ? " 📥" : off ? " (à connecter)" : " ✅"}</label>`;
  }).join("") + (ts.some((t) => t.mode === "api" && t.platform !== "facebook") ? "" : `<p class="muted small">Ajoutez vos chaînes YouTube et comptes TikTok / Instagram dans l'onglet Planification.</p>`);
}

// même règle que le serveur : « fyp, #PourToi » → ["#fyp", "#PourToi"]
const normTags = (raw) => [...new Map(raw.split(/[\s,;]+/).map((w) => w.replace(/^#+/, "").replace(/[^\p{L}\p{N}_]/gu, "").slice(0, 50))
  .filter(Boolean).map((w) => [w.toLowerCase(), "#" + w])).values()].slice(0, 30);

async function loadPlatforms() {
  [state.platforms, state.social] = await Promise.all([api("/api/platforms"), api("/api/social-settings").catch(() => ({}))]);
  $("#platforms").innerHTML = state.platforms.map((p) => p.multi ? `
    <div class="platform platform-multi">
      <b>${esc(p.label)}</b>
      <p>${esc(p.help)}</p>
      <ul class="acc-list">${(p.accounts || []).map((a) => `
        <li data-acc="${esc(a.id)}">
          <span class="acc-name">${a.configured ? "✅" : "⚠️"} <b>${esc(a.label)}</b>${a.configured ? "" : ` <span class="muted small">non connecté</span>`}</span>
          <span class="acc-actions">
            <button class="small" data-acc-connect="${esc(a.id)}">${a.configured ? "Reconnecter" : "Connecter"}</button>
            <button class="small" data-acc-rename="${esc(a.id)}" title="Renommer">✏️</button>
            <button class="small" data-acc-del="${esc(a.id)}" title="Retirer ce compte">✕</button>
          </span>
          <div class="acc-state muted small" id="acc-state-${esc(a.id)}"></div>
        </li>`).join("") || `<li class="muted small">Aucun compte pour l'instant.</li>`}</ul>
      <div class="acc-add">
        <input placeholder="${p.id === "youtube" ? "Nom de la chaîne (ex. Ma chaîne gaming)" : "Nom du compte (ex. @moncompte)"}" data-acc-new="${p.id}">
        <button class="small" data-acc-add="${p.id}">+ Ajouter ${p.id === "youtube" ? "une chaîne" : "un compte"}</button>
      </div>
      ${SITE[p.id] ? `
      <div class="tags-global">
        <label for="tags-${p.id}"><b>Hashtags par défaut pour ${SITE[p.id]}</b></label>
        <div class="acc-add"><input id="tags-${p.id}" data-tags="${p.id}" placeholder="${{ youtube: "ex. #shorts #gaming", tiktok: "ex. #fyp #pourtoi #gaming", instagram: "ex. #reels #gaming" }[p.id]}" value="${esc((state.social[p.id + "_tags"] || []).join(" "))}">
          <button class="small" data-tags-save="${p.id}">Enregistrer</button></div>
        <div class="tag-chips" data-tags-chips="${p.id}"></div>
        ${p.id === "tiktok" ? `<label class="check tt-music"><input type="checkbox" id="tt-music"${state.social.tiktok_music !== false ? " checked" : ""}>
          Ajouter un son proposé par TikTok (choisi au hasard) sous la voix, à
          <input type="number" id="tt-music-db" min="-60" max="0" step="1" value="${state.social.tiktok_music_db ?? -20}"> dB</label>` : ""}
        <p class="muted small">Proposés automatiquement dans les fenêtres « Programmer » (modifiables à ce moment-là), en plus des hashtags du clip.${p.id === "youtube" ? " YouTube ignore tout au-delà de 15 hashtags." : ""}</p>
      </div>` : ""}
    </div>` : `
    <div class="platform">
      <b>${esc(p.label)} ${p.mode === "api" ? (p.configured ? "✅" : "⚪") : "📥"}</b>
      <p>${esc(p.help)}</p>
    </div>`).join("");

  const music = $("#tt-music"), musicDb = $("#tt-music-db");
  if (music) {
    const saveMusic = async () => {
      try {
        state.social = await api("/api/social-settings", { method: "PUT", body: JSON.stringify({ tiktok_music: music.checked, tiktok_music_db: +musicDb.value || -20 }) });
        musicDb.value = state.social.tiktok_music_db;
      } catch (e) { alert(e.message); }
    };
    music.onchange = saveMusic;
    musicDb.onchange = saveMusic;
  }
  $$("[data-tags]").forEach((tagsIn) => {
    const key = tagsIn.dataset.tags + "_tags";
    const btn = $(`[data-tags-save="${tagsIn.dataset.tags}"]`);
    const chips = () => {
      const tags = normTags(tagsIn.value);
      const saved = (state.social[key] || []).join(" ") === tags.join(" ");
      $(`[data-tags-chips="${tagsIn.dataset.tags}"]`).innerHTML = tags.map((t) => `<span class="tag-chip">${esc(t)}</span>`).join("") +
        (tags.length ? "" : `<span class="muted small">Aucun hashtag par défaut.</span>`);
      btn.textContent = saved ? "Enregistré ✓" : "Enregistrer";
      btn.disabled = saved;
    };
    const save = async () => {
      try {
        state.social = await api("/api/social-settings", { method: "PUT", body: JSON.stringify({ [key]: normTags(tagsIn.value) }) });
        tagsIn.value = state.social[key].join(" ");
        chips();
      } catch (e) { alert(e.message); }
    };
    tagsIn.oninput = chips;
    tagsIn.onkeydown = (e) => { if (e.key === "Enter") save(); };
    btn.onclick = save;
    chips();
  });
  $$("[data-acc-add]").forEach((b) => (b.onclick = async () => {
    const input = $(`[data-acc-new="${b.dataset.accAdd}"]`);
    try {
      const r = await api("/api/accounts", { method: "POST", body: JSON.stringify({ platform: b.dataset.accAdd, label: input.value }) });
      input.value = "";
      await loadPlatforms();
      watchConnect(r.account.id, r.message);
    } catch (e) { alert(e.message); }
  }));
  $$("[data-acc-new]").forEach((i) => (i.onkeydown = (e) => { if (e.key === "Enter") $(`[data-acc-add="${i.dataset.accNew}"]`).click(); }));
  $$("[data-acc-connect]").forEach((b) => (b.onclick = async () => {
    try {
      const r = await api(`/api/accounts/${b.dataset.accConnect}/connect`, { method: "POST" });
      watchConnect(b.dataset.accConnect, r.message);
    } catch (e) { alert(e.message); }
  }));
  $$("[data-acc-rename]").forEach((b) => (b.onclick = () => {
    const li = b.closest("li");
    const name = li.querySelector(".acc-name b");
    const input = document.createElement("input");
    input.value = name.textContent;
    input.className = "acc-rename";
    name.replaceWith(input);
    input.focus();
    input.select();
    const save = async () => {
      if (input.value.trim() && input.value.trim() !== name.textContent) {
        await api(`/api/accounts/${b.dataset.accRename}`, { method: "PATCH", body: JSON.stringify({ label: input.value }) }).catch((e) => alert(e.message));
      }
      loadPlatforms();
    };
    input.onkeydown = (e) => { if (e.key === "Enter") save(); if (e.key === "Escape") loadPlatforms(); };
    input.onblur = save;
  }));
  $$("[data-acc-del]").forEach((b) => (b.onclick = async () => {
    const li = b.closest("li");
    const label = li.querySelector(".acc-name b").textContent;
    if (!confirm(`Retirer « ${label} » de theShorter ?\nLa connexion est oubliée sur ce PC (la chaîne / le compte en ligne ne sont pas touchés). Ses publications pas encore envoyées passeront en erreur.`)) return;
    try { await api(`/api/accounts/${b.dataset.accDel}`, { method: "DELETE" }); } catch (e) { alert(e.message); }
    loadSchedule();
  }));
}

async function watchConnect(accId, msg) {
  const el = () => $(`#acc-state-${accId}`);
  if (el()) el().textContent = "⏳ " + msg;
  for (let k = 0; k < 900; k++) {
    await new Promise((r) => setTimeout(r, 2000));
    const s = await api(`/api/accounts/${accId}/connect`).catch(() => ({}));
    if (s.state === "done") { await loadPlatforms(); if (el()) el().textContent = "✅ Connecté."; return; }
    if (s.state === "error") { await loadPlatforms(); if (el()) el().textContent = "❌ " + s.error; return; }
  }
}

async function scheduleClip(job, i) {
  if (!state.platforms.length) await loadPlatforms();
  const c = job.clips[i];
  const f = $("#schedule-form");
  $("#sch-platforms").innerHTML = targetChecks("", JSON.parse(localStorage.getItem("batchSchedule") || "{}").platforms);
  const d = new Date(Date.now() + 3600e3);
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  f.when.value = d.toISOString().slice(0, 16);
  f.title.value = c.title || "";
  f.description.value = shortText(c.description);
  f.yt_tags.value = normTags([...(c.hashtags || []), ...(state.social.youtube_tags || [])].join(" ")).join(" ");
  f.tt_tags.value = normTags([...(c.hashtags || []), ...(state.social.tiktok_tags || [])].join(" ")).join(" ");
  f.ig_tags.value = normTags([...(c.hashtags || []), ...(state.social.instagram_tags || [])].join(" ")).join(" ");
  const showTags = () => {
    const on = $$("#sch-platforms input:checked").map((x) => x.value.split(":")[0]);
    $("#sch-yt-tags").style.display = on.includes("youtube") ? "" : "none";
    $("#sch-tt-tags").style.display = on.includes("tiktok") ? "" : "none";
    $("#sch-ig-tags").style.display = on.includes("instagram") ? "" : "none";
  };
  $$("#sch-platforms input").forEach((x) => (x.onchange = showTags));
  showTags();
  const dlg = $("#dlg-schedule");
  dlg.returnValue = "";
  dlg.showModal();
  dlg.onclose = async () => {
    if (dlg.returnValue !== "ok") return;
    const platforms = $$("#sch-platforms input:checked").map((x) => x.value);
    if (!platforms.length) return alert("Choisissez au moins une plateforme.");
    try {
      const posts = await api("/api/schedule", { method: "POST", body: JSON.stringify({
        job_id: job.id, clip_index: i, platforms, when: f.when.value, title: f.title.value,
        description: f.description.value, privacy: f.privacy.value,
        youtube_tags: normTags(f.yt_tags.value), tiktok_tags: normTags(f.tt_tags.value), instagram_tags: normTags(f.ig_tags.value),
      }) });
      showUploadProgress(posts.map((x) => x.id), () => `/media/${job.id}/clips/${c.thumb}`,
        targetLabel);
    } catch (e) { alert(e.message); }
  };
}

// description de publication : les deux premières phrases (comme le serveur)
function shortText(text, sentences = 2, limit = 300) {
  const t = (text || "").replace(/\s+/g, " ").trim();
  let out = t.split(/(?<=[.!?…])\s+/).slice(0, sentences).join(" ");
  if (out.length > limit) out = out.slice(0, limit).replace(/\s+\S*$/, "").replace(/[,;:]$/, "") + "…";
  return out;
}

// programmation groupée : tous les clips, 1 ou 2 par jour aux heures choisies
const pad2 = (n) => String(n).padStart(2, "0");
const isoLocal = (d) => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;

function batchSlots(startDate, times, count, taken = new Set()) {
  // créneaux successifs à partir du jour choisi, en sautant ceux déjà passés ou déjà occupés
  const out = [];
  const [y, m, d] = startDate.split("-").map(Number);
  const minTs = Date.now() + 5 * 60e3;
  for (let day = 0; out.length < count && day < 3660; day++) {
    for (const t of times) {
      const [hh, mm] = t.split(":").map(Number);
      const dt = new Date(y, m - 1, d + day, hh, mm);
      if (dt.getTime() >= minTs && !taken.has(Math.round(dt.getTime() / 60e3)) && out.length < count) out.push(dt);
    }
  }
  return out;
}

// un projet (bouton du projet) ou plusieurs (bouton « Programmer plusieurs projets ») : 1 ou 2 clips par jour
const scheduleAll = (job) => scheduleMany([job.id], job);

async function scheduleMany(jobIds, preloaded) {
  if (!state.platforms.length) await loadPlatforms();
  const f = $("#batch-form");
  const saved = JSON.parse(localStorage.getItem("batchSchedule") || "{}");
  $("#bt-platforms").innerHTML = targetChecks("", saved.platforms);
  const tomorrow = new Date(Date.now() + 86400e3);
  f.start.value = `${tomorrow.getFullYear()}-${pad2(tomorrow.getMonth() + 1)}-${pad2(tomorrow.getDate())}`;
  for (const k of ["per_day", "t1", "t2", "order", "privacy"]) if (saved[k]) f[k].value = saved[k];
  f.yt_tags.value = (state.social.youtube_tags || []).join(" ");
  f.tt_tags.value = (state.social.tiktok_tags || []).join(" ");
  f.ig_tags.value = (state.social.instagram_tags || []).join(" ");
  f.clip_tags.checked = saved.clip_tags !== false;
  const showTags = () => {
    const on = $$("#bt-platforms input:checked").map((x) => x.value.split(":")[0]);
    $("#bt-yt-tags").style.display = on.includes("youtube") ? "" : "none";
    $("#bt-tt-tags").style.display = on.includes("tiktok") ? "" : "none";
    $("#bt-ig-tags").style.display = on.includes("instagram") ? "" : "none";
  };
  $$("#bt-platforms input").forEach((x) => (x.onchange = () => { showTags(); draw(); }));
  showTags();

  // projets : ceux qui ont des clips rendus ; on les charge au fur et à mesure qu'on les coche
  const multi = !preloaded;
  const loaded = new Map(preloaded ? [[preloaded.id, preloaded]] : []);
  const chosen = new Set(jobIds);
  const all = multi ? (await api("/api/jobs")).filter((j) => j.n_clips > 0) : [];
  $("#bt-heading").textContent = multi ? "Programmer plusieurs projets" : "Programmer tous les clips";
  $("#bt-projects").style.display = multi ? "" : "none";
  $("#bt-alt").hidden = $("#bt-par").hidden = !multi;
  if (!multi && (f.order.value === "alternate" || f.order.value === "parallel")) f.order.value = "score";
  const loadJob = async (id) => { if (!loaded.has(id)) loaded.set(id, await api(`/api/jobs/${id}`)); return loaded.get(id); };
  await Promise.all([...chosen].map(loadJob));

  let already = new Set(), busy = new Map();  // minute → comptes déjà occupés à cette minute
  try {
    const posts = (await api("/api/schedule")).filter((p) => p.status !== "error");
    already = new Set(posts.map((p) => `${p.job_id}:${p.clip_index}`));
    for (const p of posts.filter((p) => p.scheduled_at * 1000 > Date.now())) {
      const m = Math.round(p.scheduled_at / 60);
      if (!busy.has(m)) busy.set(m, new Set());
      busy.get(m).add(postTarget(p));
    }
  } catch {}
  const takenFor = (targets) => new Set([...busy].filter(([, t]) => targets.some((x) => t.has(x))).map(([m]) => m));
  const excluded = new Set();
  const fmt = (d) => d.toLocaleString("fr-FR", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

  const drawProjects = () => {
    if (!multi) return;
    $("#bt-projects").innerHTML = `<div class="bt-proj-head"><b>Projets</b>
        <button type="button" class="small" id="bt-all">Tout cocher</button><button type="button" class="small" id="bt-none">Tout décocher</button></div>
      <div class="bt-proj-list">${all.map((j) => `<label class="check"><input type="checkbox" data-proj="${esc(j.id)}"${chosen.has(j.id) ? " checked" : ""}>
        ${esc(j.name)} <span class="muted small">(${j.n_clips} clip${j.n_clips > 1 ? "s" : ""})</span></label>`).join("") || `<p class="muted small">Aucun projet avec des clips.</p>`}</div>`;
    const setAll = async (on) => { chosen.clear(); if (on) all.forEach((j) => chosen.add(j.id)); await Promise.all([...chosen].map(loadJob)); drawProjects(); draw(); };
    $("#bt-all").onclick = () => setAll(true);
    $("#bt-none").onclick = () => setAll(false);
    $$("[data-proj]").forEach((x) => (x.onchange = async () => {
      if (x.checked) { chosen.add(x.dataset.proj); await loadJob(x.dataset.proj); } else chosen.delete(x.dataset.proj);
      draw();
    }));
  };

  const draw = () => {
    $("#bt-t2").style.display = f.per_day.value === "2" ? "" : "none";
    // clés « projet:numéro » ; ordre : meilleurs scores, ordre des vidéos (projet après projet) ou en alternant les projets
    const groups = all.length ? all.filter((j) => chosen.has(j.id)).map((j) => loaded.get(j.id)).filter(Boolean)
      : [...chosen].map((id) => loaded.get(id)).filter(Boolean);
    const byJob = groups.map((job) => job.clips.map((c, i) => ({ key: `${job.id}:${i}`, job, i, c }))
      .filter((x) => x.c.status === "done").sort((a, b) => (f.order.value === "video" ? a.c.start - b.c.start : (b.c.score || 0) - (a.c.score || 0))));
    let items;
    if (f.order.value === "alternate" || f.order.value === "parallel") {
      items = [];
      for (let k = 0; byJob.some((l) => k < l.length); k++) byJob.forEach((l) => { if (k < l.length) items.push(l[k]); });
    } else {
      items = byJob.flat();
      if (f.order.value === "score") items.sort((a, b) => (b.c.score || 0) - (a.c.score || 0));
    }
    const skipped = (x) => f.skip.checked && already.has(x.key);
    const active = items.filter((x) => !excluded.has(x.key) && !skipped(x));
    let times = [f.t1.value || "18:00"];
    if (f.per_day.value === "2") times.push(f.t2.value || "12:00");
    times = [...new Set(times)].sort();
    const taken = takenFor($$("#bt-platforms input:checked").map((x) => x.value));
    let when;
    if (f.order.value === "parallel") {  // chaque projet démarre le même jour, sur les mêmes créneaux
      when = new Map();
      for (const l of byJob) {
        const mine = active.filter((x) => l.includes(x));
        const s = f.start.value ? batchSlots(f.start.value, times, mine.length, taken) : [];
        mine.forEach((x, k) => s[k] && when.set(x.key, s[k]));
      }
    } else {
      const slots = f.start.value ? batchSlots(f.start.value, times, active.length, taken) : [];
      when = new Map(active.map((x, k) => [x.key, slots[k]]).filter((x) => x[1]));
    }
    const several = groups.length > 1;
    $("#bt-plan").innerHTML = items.map((x) => {
      const on = when.has(x.key);
      return `<label class="bt-row${on ? "" : " bt-off"}"><input type="checkbox" data-bt="${esc(x.key)}"${on ? " checked" : ""}${skipped(x) ? " disabled" : ""}>
        <span class="bt-when">${on ? fmt(when.get(x.key)) : skipped(x) ? "déjà programmé" : "exclu"}</span><span class="bt-title">${several ? `<span class="bt-proj">${esc(x.job.name)}</span>` : ""}${esc(x.c.title || `Clip ${x.i + 1}`)}</span><span class="score ${scoreClass(x.c.score)}">${x.c.score ?? ""}</span></label>`;
    }).join("") || `<p class="muted small" style="padding:10px">${groups.length ? "Aucun clip rendu." : "Cochez au moins un projet."}</p>`;
    $$("[data-bt]").forEach((b) => (b.onchange = () => { if (b.checked) excluded.delete(b.dataset.bt); else excluded.add(b.dataset.bt); draw(); }));
    const n = when.size;
    const nProj = new Set(active.filter((x) => when.has(x.key)).map((x) => x.job.id)).size;
    $("#bt-ok").textContent = n ? `Programmer ${n} clip${n > 1 ? "s" : ""}${nProj > 1 ? ` (${nProj} projets)` : ""}` : "Programmer";
    f._plan = active.filter((x) => when.has(x.key)).map((x) => ({ job_id: x.job.id, clip_index: x.i, when: isoLocal(when.get(x.key)) }));
  };
  for (const k of ["start", "per_day", "t1", "t2", "order", "skip"]) f[k].oninput = f[k].onchange = draw;
  drawProjects();
  draw();

  const dlg = $("#dlg-batch");
  dlg.returnValue = "";
  dlg.showModal();
  dlg.onclose = async () => {
    if (dlg.returnValue !== "ok") return;
    const platforms = $$("#bt-platforms input:checked").map((x) => x.value);
    if (!platforms.length) { alert("Choisissez au moins une plateforme."); return; }
    if (!f._plan.length) { alert("Aucun clip à programmer."); return; }
    localStorage.setItem("batchSchedule", JSON.stringify({ platforms, per_day: f.per_day.value, t1: f.t1.value, t2: f.t2.value, order: f.order.value, privacy: f.privacy.value, clip_tags: f.clip_tags.checked }));
    try {
      const posts = await api("/api/schedule/batch", { method: "POST", body: JSON.stringify({
        platforms, items: f._plan, privacy: f.privacy.value,
        youtube_tags: normTags(f.yt_tags.value), tiktok_tags: normTags(f.tt_tags.value), instagram_tags: normTags(f.ig_tags.value),
        clip_tags: f.clip_tags.checked,
      }) });
      state.social = { ...state.social, youtube_tags: normTags(f.yt_tags.value), tiktok_tags: normTags(f.tt_tags.value), instagram_tags: normTags(f.ig_tags.value) };
      showUploadProgress(posts.map((x) => x.id), (x) => {
        const j = loaded.get(x.job_id);
        return j && j.clips[x.clip_index] ? `/media/${j.id}/clips/${j.clips[x.clip_index].thumb}` : "";
      }, targetLabel);
    } catch (e) { alert(e.message); }
  };
}

const STATUS_FR = { scheduled: "Programmé", publishing: "Envoi…", published: "Publié", manual: "Prêt (outbox)", error: "Erreur" };
let schedTimer = null;
const postThumb = (p) => `/media/${p.job_id}/clips/clip_${pad2(p.clip_index + 1)}.jpg`;
async function loadSchedule() {
  await loadPlatforms();
  const posts = await api("/api/schedule");
  const label = targetLabel;
  $("#posts").innerHTML = posts.map((p) => {
    const l = postLine(p, label(postTarget(p)));
    return `<tr>
      <td>${new Date(p.scheduled_at * 1000).toLocaleString("fr-FR")}</td>
      <td>${esc(l.label)}</td><td>${esc(p.title)}</td>
      <td class="st-${p.status}">${l.icon} ${esc(l.text)}${p.status === "publishing" ? `<div class="progress"><div style="width:${l.pct}%"></div></div>` : ""}
        ${l.extra ? `<div class="up-extra">${l.extra}</div>` : ""}</td>
      <td>${p.status === "scheduled" ? `<button class="small" data-now="${p.id}">Publier maintenant</button> ` : ""}${p.status === "scheduled" || p.status === "error" ? `<button class="small" data-del="${p.id}">✕</button>` : ""}</td>
    </tr>`;
  }).join("") || `<tr><td colspan="5" class="muted">Aucune publication programmée.</td></tr>`;
  const open = (ids) => showUploadProgress(ids, postThumb, label);
  $$("#posts [data-now]").forEach((b) => (b.onclick = async () => {
    await api("/api/schedule/publish", { method: "POST", body: JSON.stringify({ ids: [+b.dataset.now] }) });
    open([+b.dataset.now]);
  }));
  $$("#posts [data-retry]").forEach((b) => (b.onclick = async () => {
    await api("/api/schedule/retry", { method: "POST", body: JSON.stringify({ ids: [+b.dataset.retry] }) });
    open([+b.dataset.retry]);
  }));
  $$("#posts [data-outbox]").forEach((b) => (b.onclick = () => api(`/api/outbox/${b.dataset.outbox}/open`, { method: "POST" })));
  $$("#posts [data-del]").forEach((b) => (b.onclick = async () => { await api(`/api/schedule/${b.dataset.del}`, { method: "DELETE" }); loadSchedule(); }));
  // rafraîchissement automatique tant qu'un envoi est en cours ou imminent
  clearTimeout(schedTimer);
  const busy = posts.some((p) => p.status === "publishing" || (p.status === "scheduled" && p.scheduled_at * 1000 < Date.now() + 60e3));
  if ($("#tab-schedule").classList.contains("active") && !$("#dlg-upload").open) schedTimer = setTimeout(loadSchedule, busy ? 1500 : 30000);
}

// ------------------------------------------------------------------ envoi immédiat, pas à pas
const POST_DONE = new Set(["published", "manual", "error"]);
const isWaiting = (p) => (p.retry_at || 0) * 1000 > Date.now() && (p.error || "").startsWith("En attente");
const fmtDate = (ts) => new Date(ts * 1000).toLocaleString("fr-FR", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
// fini du point de vue de la fenêtre d'envoi (rien ne bougera avant longtemps)
const postSettled = (p) => POST_DONE.has(p.status) || (p.status === "scheduled" && ((p.retry_at || 0) * 1000 > Date.now() || (!isNative(p) && p.scheduled_at * 1000 > Date.now() + 60e3)));

function postLine(p, label) {
  let res = {};
  try { res = JSON.parse(p.result || "{}"); } catch {}
  const pct = Math.round((p.progress || 0) * 100);
  let icon, text, extra = "";
  if (p.status === "published" && res.publish_at && res.publish_at * 1000 > Date.now()) {
    const site = SITE[p.platform] || p.platform;
    icon = "📅"; text = `Envoyé sur ${site} · mise en ligne programmée le ${fmtDate(res.publish_at)}`;
    if (res.studio) extra += `<a href="${esc(res.studio)}" target="_blank">Voir dans ${STUDIO[p.platform] || site} ↗</a>`;
    if (res.warning) extra += `<div class="up-warn">⚠ ${esc(res.warning)}</div>`;
  } else if (p.status === "published") {
    icon = "✅"; text = res.publish_at ? `En ligne depuis le ${fmtDate(res.publish_at)}` : "Publié";
    if (res.url) extra += `<a href="${esc(res.url)}" target="_blank">Voir la vidéo ↗</a>`;
    if (res.warning) extra += `<div class="up-warn">⚠ ${esc(res.warning)}</div>`;
  } else if (p.status === "manual") {
    icon = "📥"; text = "Prêt à publier à la main (copié dans le dossier outbox)";
    extra = `<button class="small" data-outbox="${esc(p.platform)}">Ouvrir le dossier</button>`;
  } else if (p.status === "error") {
    icon = "❌"; text = "Échec";
    extra = `<div class="up-err">${esc(p.error || "Erreur inconnue")}</div><button class="small" data-retry="${p.id}">Réessayer</button>`;
  } else if (p.status === "publishing") {
    icon = "⏫"; text = p.step || "Envoi…";
  } else if (isWaiting(p)) {
    icon = "🗓"; text = p.error.replace(/^En attente : /, "");
  } else if ((p.retry_at || 0) * 1000 > Date.now()) {
    icon = "⏸"; text = p.error || "Nouvel essai plus tard";
    extra = `<button class="small" data-retry="${p.id}">Réessayer maintenant</button>`;
  } else if (isNative(p) && p.scheduled_at * 1000 > Date.now() + 60e3) {
    icon = "⏳"; text = `En attente d'envoi sur ${SITE[p.platform] || p.platform} (mise en ligne le ${fmtDate(p.scheduled_at)})`;
  } else if (p.scheduled_at * 1000 > Date.now() + 60e3) {
    const auto = p.platform === "facebook";
    icon = "🕒"; text = `Programmé le ${fmtDate(p.scheduled_at)} ${auto ? "(publié automatiquement à cette heure-là, laissez theShorter ouvert)" : "(copié dans le dossier à cette heure-là)"}`;
  } else {
    icon = "⏳"; text = "En attente (envoi l'un après l'autre)";
  }
  return { icon, text, extra, pct, label };
}

async function uploadClips(job, preselect) {
  if (!state.platforms.length) await loadPlatforms();
  const dlg = $("#dlg-upload");
  const body = $("#up-body");
  const saved = JSON.parse(localStorage.getItem("uploadNow") || "{}");
  const done = job.clips.map((c, i) => i).filter((i) => job.clips[i].status === "done");
  const pre = new Set(preselect || done);
  const thumb = (i) => `/media/${job.id}/clips/${job.clips[i].thumb}?v=${job.clips[i].version || 0}`;
  const platLabel = targetLabel;

  // ---- étape 1 : choisir
  $("#up-title").textContent = "Envoyer les clips maintenant";
  body.innerHTML = `
    <p class="muted small">Les clips sont envoyés <b>un par un</b> ; vous voyez l'avancement de chacun.</p>
    <div class="up-section">1. Où publier ?</div>
    <div class="checks">${targetChecks("up-plat", saved.platforms)}</div>
    <p class="muted small">📥 = pas d'envoi automatique : la vidéo et sa légende sont copiées dans un dossier, prêtes à publier à la main.</p>
    <label>Visibilité (YouTube)<select id="up-privacy"><option value="public">Public</option><option value="unlisted">Non répertorié</option><option value="private">Privé</option></select></label>
    <div class="up-section">2. Quels clips ? <button type="button" class="small" id="up-all">Tout cocher</button> <button type="button" class="small" id="up-none">Tout décocher</button></div>
    <div class="up-list">${done.map((i) => `
      <label class="up-pick"><input type="checkbox" name="up-clip" value="${i}"${pre.has(i) ? " checked" : ""}>
        <img src="${thumb(i)}" alt=""><span class="up-name"><b>${esc(job.clips[i].title || `Clip ${i + 1}`)}</b><span class="muted small">Clip ${i + 1} · ${Math.round(job.clips[i].duration || job.clips[i].end - job.clips[i].start)} s · score ${job.clips[i].score ?? "–"}</span></span></label>`).join("")}</div>`;
  $("#up-privacy").value = saved.privacy || "public";
  const count = () => {
    const n = $$("input[name=up-clip]:checked").length;
    $("#up-go").textContent = n ? `Envoyer ${n} clip${n > 1 ? "s" : ""}` : "Envoyer";
    $("#up-go").disabled = !n;
  };
  $$("input[name=up-clip]").forEach((x) => (x.onchange = count));
  $("#up-all").onclick = () => { $$("input[name=up-clip]").forEach((x) => (x.checked = true)); count(); };
  $("#up-none").onclick = () => { $$("input[name=up-clip]").forEach((x) => (x.checked = false)); count(); };
  $("#up-go").style.display = "";
  $("#up-close").textContent = "Annuler";
  count();
  dlg.showModal();

  $("#up-close").onclick = () => dlg.close();
  $("#up-go").onclick = async () => {
    const platforms = $$("input[name=up-plat]:checked").map((x) => x.value);
    const clip_indexes = $$("input[name=up-clip]:checked").map((x) => +x.value);
    if (!platforms.length) return alert("Choisissez au moins une plateforme.");
    const privacy = $("#up-privacy").value;
    localStorage.setItem("uploadNow", JSON.stringify({ platforms, privacy }));
    let posts;
    try {
      posts = await api("/api/publish-now", { method: "POST", body: JSON.stringify({ job_id: job.id, platforms, clip_indexes, privacy }) });
    } catch (e) { return alert(e.message); }
    showUploadProgress(posts.map((p) => p.id), (p) => thumbFor(p), platLabel);
  };
  const thumbFor = (p) => (p.job_id === job.id && job.clips[p.clip_index] ? thumb(p.clip_index) : "");
}

// ---- étape 2 : suivre l'envoi (aussi utilisé depuis l'onglet Planification)
let upTimer = null;
function showUploadProgress(ids, thumbFor, platLabel) {
  const dlg = $("#dlg-upload");
  const body = $("#up-body");
  if (!dlg.open) dlg.showModal();
  $("#up-title").textContent = "Envoi en cours";
  $("#up-go").style.display = "none";
  $("#up-close").textContent = "Fermer";
  $("#up-close").onclick = () => dlg.close();
  dlg.onclose = () => { clearTimeout(upTimer); upTimer = null; if ($("#tab-schedule").classList.contains("active")) loadSchedule(); };
  const want = new Set(ids);

  const tick = async () => {
    let posts = [];
    try { posts = (await api("/api/schedule")).filter((p) => want.has(p.id)); } catch {}
    posts.sort((a, b) => a.scheduled_at - b.scheduled_at || a.id - b.id);
    const nDone = posts.filter(postSettled).length;
    const nErr = posts.filter((p) => p.status === "error" || ((p.retry_at || 0) * 1000 > Date.now() && !isWaiting(p))).length;
    const all = nDone === posts.length;
    const overall = posts.length ? posts.reduce((s, p) => s + (postSettled(p) ? 1 : p.progress || 0), 0) / posts.length : 1;
    $("#up-title").textContent = all ? (nErr ? `Terminé · ${nErr} envoi${nErr > 1 ? "s" : ""} à reprendre` : "Tout est envoyé ✅") : `Envoi en cours… ${nDone}/${posts.length}`;
    body.innerHTML = `
      <div class="up-overall"><div class="progress"><div style="width:${overall * 100}%"></div></div>
        <span>${nDone} / ${posts.length} terminé${nDone > 1 ? "s" : ""}</span></div>
      <ol class="up-steps">${posts.map((p) => {
        const l = postLine(p, platLabel(postTarget(p)));
        const th = thumbFor(p);
        return `<li class="up-step st-${p.status}">
          ${th ? `<img src="${th}" alt="">` : `<div class="up-noimg"></div>`}
          <div class="up-info">
            <div class="up-head"><b>${esc(p.title)}</b><span class="up-plat">${esc(l.label)}</span></div>
            <div class="up-state">${l.icon} ${esc(l.text)}</div>
            ${p.status === "publishing" ? `<div class="progress"><div style="width:${l.pct}%"></div></div>` : ""}
            ${l.extra ? `<div class="up-extra">${l.extra}</div>` : ""}
          </div></li>`;
      }).join("")}</ol>
      ${all ? "" : `<p class="muted small">Vous pouvez fermer cette fenêtre : l'envoi continue en arrière-plan (suivi dans l'onglet Planification). Laissez theShorter ouvert jusqu'à la fin.</p>`}`;
    $$("[data-retry]", body).forEach((b) => (b.onclick = async () => { await api("/api/schedule/retry", { method: "POST", body: JSON.stringify({ ids: [+b.dataset.retry] }) }); tick(); }));
    $$("[data-outbox]", body).forEach((b) => (b.onclick = () => api(`/api/outbox/${b.dataset.outbox}/open`, { method: "POST" })));
    clearTimeout(upTimer);
    if (dlg.open && !all) upTimer = setTimeout(tick, 1000);
  };
  tick();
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
