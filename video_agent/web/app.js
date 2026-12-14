"use strict";
const $ = (selector) => document.querySelector(selector);
const sheet = $("#sheet"),
  decision = $("#decision");
const escapeText = (value) =>
  String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
const e = escapeText;
const nameOf = (path) => path.split(/[\\/]/).filter(Boolean).pop() || path;
const stamp = (sec) =>
  [Math.floor(sec / 3600), Math.floor(sec / 60) % 60, Math.floor(sec) % 60]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
const span = (item) => stamp(item.start_s) + " – " + stamp(item.end_s);
const stages = {
  visual: "Visual understanding",
  speech: "Speech transcription",
  ocr: "On-screen text",
  hierarchy: "Events & video tree",
  embedding: "Semantic search",
};
const keys = Object.keys(stages);
const letters = ["V", "S", "T", "H", "E"];
const pretty = (data) => e(JSON.stringify(data, null, 2));
const options = (values, chosen) =>
  values
    .map(
      ([v, label]) =>
        `<option value="${e(v)}" ${v === chosen ? "selected" : ""}>${e(label)}</option>`,
    )
    .join("");
const action = (id, label, value = "", cls = "") =>
  `<button type="button" class="${cls}" data-do="${id}" data-val="${e(value)}">${e(label)}</button>`;
const tabs = (items, selected, id) =>
  `<div class="tabs">${Object.entries(items)
    .map(([k, v]) => action(id, v, k, k === selected ? "selected" : ""))
    .join("")}</div>`;
let state,
  resources,
  version = 0,
  revision = 0,
  activeTab = "media",
  filter = "",
  statusFilter = "",
  timer;
let searchResult = "",
  mediaLimit = 60;
const libraryPath = (id) => "/api/libraries/" + encodeURIComponent(id);
const api = async (url, body, method = body === undefined ? "GET" : "POST") => {
  const response = await fetch(url, {
    method,
    headers: { "X-Video-Agent": "local", "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response
    .json()
    .catch(() => ({ detail: "Local service error" }));
  if (!response.ok) throw Error(data.detail || response.statusText);
  return data;
};
function report(error) {
  const alert = $("[role=alert]");
  (sheet.open ? sheet : document.body).append(alert);
  alert.textContent = error.message || String(error);
  alert.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => (alert.hidden = true), 7500);
}
function modal(title, content, wide = false) {
  revision++;
  sheet.className = wide ? "wide" : "";
  document.body.append($("[role=alert]"));
  sheet.innerHTML = `<div class="row"><h2 class="grow cut">${e(title)}</h2>${action("close", "Close")}</div>${content}`;
  if (!sheet.open) sheet.showModal();
  sheet.scrollTop = 0;
}
sheet.onclose = () => {
  if (sheet.open) return;
  revision++;
  const alert = $("[role=alert]");
  if (alert) document.body.append(alert);
  sheet.replaceChildren();
};
function confirmChange(text, label) {
  decision.innerHTML = `<h2>Confirm changes</h2><p>${e(text)}</p><form method="dialog" class="row actions">
    <button value="cancel" autofocus>Cancel</button><button class="primary" value="yes">${e(label)}</button></form>`;
  decision.returnValue = "";
  decision.showModal();
  return new Promise(
    (resolve) =>
      (decision.onclose = () => resolve(decision.returnValue === "yes")),
  );
}
async function refresh(force = false) {
  const token = ++version;
  const next = await api("/api/state");
  const changed = next.active_id !== state?.active_id;
  let info = resources;
  if (
    !info ||
    changed ||
    force ||
    JSON.stringify(next.active?.config) !== JSON.stringify(state.active?.config)
  )
    info = await api("/api/models/status", {
      config: next.active?.config || {},
    });
  if (token !== version) return;
  if (changed) {
    filter = statusFilter = searchResult = "";
    mediaLimit = 60;
    activeTab = "media";
    if (sheet.open) sheet.close();
  }
  state = next;
  resources = info;
  paintQueue();
  if (
    force ||
    changed ||
    !$("#body") ||
    activeTab === "activity" ||
    state.queue.running ||
    wasRunning
  )
    paint();
  wasRunning = !!state.queue.running;
}
let wasRunning = false;
function paintQueue() {
  const q = state.queue,
    job = q.running;
  $("#task").innerHTML = job
    ? `<strong>${e(job.current_stage || job.kind)} · ${job.indexed_count}/${job.video_count}</strong>
    <div class="cut muted">${e(job.current_file || job.folder)}</div>`
    : `<strong>${q.paused ? "Queue paused" : "No tasks running"}</strong><div class="muted">Browse any library</div>`;
  $("progress").value = job?.progress.fraction || 0;
  $("#pending").textContent = q.waiting_count + " tasks pending";
  $("footer button").textContent = "Queue · " + q.jobs.length;
  if ($("#queue")) $("#queue").innerHTML = queueContent();
}
function paint() {
  const { active: a, videos, libraries } = state;
  $("nav").innerHTML = libraries
    .map(
      (lib) => `<button class="folder row ${lib.id === a?.id ? "selected" : ""}"
    title="${e(lib.path)}" data-do="select" data-val="${e(lib.path)}"><span class="cut">${e(nameOf(lib.path))}
    <br><span class="muted">${lib.id === a?.id ? "Selected library" : "Video folder"}</span></span></button>`,
    )
    .join("");
  $("#device").textContent = "Stored locally · " + resources.platform;
  if (!a) {
    $("header").innerHTML = "";
    $("#workspace").innerHTML =
      '<div class="empty" id="body"><h1>Your footage, searchable.</h1><p>Open a video folder to browse its saved index or start a new library.</p>' +
      action("add", "＋  Add folder", "", "primary") +
      "</div>";
    return;
  }
  const offline = state.folder_unavailable;
  $("header").innerHTML =
    `<div class="muted path cut">${e(a.path)}</div><small>Your footage, understood</small>
    <div class="row wrap"><h1 class="grow cut">${e(nameOf(a.path))}</h1>
    ${offline ? "" : action("refresh", "↻  Refresh folder") + action("settings", videos.length ? "Index settings" : "Set up indexing", "", "primary")}
    ${action("manage", "•••")}</div>
    <div class="stats">${[
      [videos.length, "Unique videos"],
      [
        stamp(
          videos.reduce((s, v) => s + (v.metadata.duration_ms || 0), 0) / 1000,
        ),
        "Total footage",
      ],
      [state.item_count.toLocaleString(), "Indexed observations"],
    ]
      .map(
        ([n, label]) =>
          `<span class="muted"><strong>${n}</strong> ${label}</span>`,
      )
      .join("")}</div>`;
  if (offline) {
    $("#workspace").innerHTML =
      '<p id="body">Folder unavailable. Reconnect its drive to browse this library.</p>';
    return;
  }
  if (
    !$("#columns") ||
    $("#columns").dataset.id !== a.id ||
    $("#columns").dataset.tab !== activeTab
  ) {
    $("#workspace").innerHTML =
      `<div id="columns" data-id="${e(a.id)}" data-tab="${activeTab}" class="grid"><section class="panel">
      ${tabs({ media: "Media", search: "Search", activity: "Activity" }, activeTab, "tab")}
      ${
        activeTab === "media"
          ? `<div class="row tools"><input class="grow" id="filter" placeholder="Filter by filename" value="${e(filter)}">
      <select id="status">${options(
        [
          ["", "All media"],
          ["ready", "Indexed"],
          ["todo", "Needs indexing"],
        ],
        statusFilter,
      )}</select></div>`
          : activeTab === "search"
            ? `<form id="search"><div class="row"><input class="grow" name="query" placeholder="Search scenes, speech and text" required maxlength="2000">
      <button class="primary">Search</button></div><div class="row"><select name="source">${options([["all", "All layers"], ...Object.entries(stages).slice(0, 4)])}</select>
      <label><input type="checkbox" name="words" checked> Words only</label></div></form>`
            : ""
      }
      <div id="body"></div></section><section id="coverage" class="panel"></section></div>`;
  }
  paintBody();
  const unavailable = resources.unavailable;
  const cfg = a.config;
  $("#coverage").innerHTML =
    `<h3>Index coverage</h3><p>${e(cfg.proxy.resolution)} · ${cfg.visual.frames_per_window} frames / ${cfg.visual.window_s}s</p>
    ${keys
      .map((k, i) => {
        const count = videos.filter((v) => complete(v, k)).length;
        return `<div class="layer row"><b class="${count ? "ok" : ""}">${letters[i]}</b><div><strong>${stages[k]}</strong>
      <div class="muted">${e(modelName(cfg, k))}</div><div>${count} of ${videos.length} ready</div>
      ${unavailable[k] ? `<div class="warn">${e(unavailable[k])}</div>` : ""}</div></div>`;
      })
      .join("")}
    ${keys.some((k) => unavailable[k]) ? '<p class="warn">Saved results are available. Choose local models to update this index.</p>' + action("settings", "Review local models") : ""}`;
}
function modelName(cfg, k) {
  if (k === "hierarchy")
    return cfg[k].enabled ? "Groups of " + cfg[k].group_size : "Off";
  return cfg[k].backend === "none" ? "Off" : cfg[k].model || cfg[k].backend;
}
const complete = (v, k) =>
  v.stages.some((s) => s.name === k && s.status === "complete") &&
  !v.outdated.includes(k);
function paintBody() {
  if (activeTab === "search") {
    $("#body").innerHTML = searchResult;
    return;
  }
  if (activeTab === "activity") {
    const job = state.job;
    $("#body").innerHTML = job
      ? `<h3>${e(job.kind)} · ${e(job.status)}</h3><p class="warn">${e(job.error)}</p><pre>${e(job.log || "Waiting for logs…")}</pre>`
      : "<p>No recent activity</p>";
    return;
  }
  const videos = state.videos.filter(
    (v) =>
      nameOf(v.path).toLowerCase().includes(filter.toLowerCase()) &&
      (!statusFilter || (v.needs_index ? "todo" : "ready") === statusFilter),
  );
  $("#body").innerHTML =
    `<div class="row tools"><small class="grow">Clip</small><small>Index layers　 Status</small></div>` +
    videos
      .slice(0, mediaLimit)
      .map(
        (v) => `<button class="clip row" data-do="clip" data-val="${v.id}">
    <img alt="" loading="lazy" src="/api/videos/${v.id}/thumbnail?library_id=${encodeURIComponent(state.active_id)}">
    <div class="grow cut"><strong>${e(nameOf(v.path))}</strong><div class="muted">${e(v.metadata.width)} × ${e(v.metadata.height)} · ${stamp(v.metadata.duration_ms / 1000)}</div></div>
    <div>${keys.map((k, i) => `<span class="badge ${complete(v, k) ? "ok" : ""}" title="${stages[k]}">${letters[i]}</span>`).join("")}</div>
    <span class="status ${v.needs_index ? "warn" : "ok"}">${v.error ? "Error" : v.needs_index ? "Pending" : "● Indexed"}</span></button>`,
      )
      .join("") +
    (videos.length > mediaLimit ? action("more", "Show more") : "") +
    (videos.length
      ? `<p>${state.file_count} files · ${state.duplicate_count} duplicates</p>`
      : `<div class="empty">${state.videos.length ? "No matching clips" : "No clips yet. Refresh the folder or set up indexing."}</div>`);
}
function queueContent() {
  const q = state.queue;
  return (
    q.jobs
      .map(
        (
          j,
        ) => `<div class="divider"><div class="cut">${e(j.folder)}</div><div class="row"><p class="grow">${e(j.kind)} · ${e(j.status)}</p>
    ${["queued", "interrupted", "paused"].includes(j.status) ? action("up", "↑", j.id) + action("down", "↓", j.id) + action("remove", "Remove", j.id) : ""}</div></div>`,
      )
      .join("") +
    (q.jobs.length || q.paused
      ? action("toggleQueue", q.paused ? "Resume queue" : "Pause queue")
      : "<p>No pending tasks</p>")
  );
}

let clipUrl,
  clip,
  kind,
  offset,
  readId = 0,
  itemId = 0,
  selection;
const clipTabs = {
  overview: "Overview",
  summary: "Video tree",
  window: "Visual windows",
  speech: "Speech",
  ocr: "On-screen text",
  details: "Index details",
};
function observation(item, tree = false) {
  return `<div><div class="row">${tree && ["summary", "episode", "event"].includes(item.kind) ? action("expand", "›", item.id) : ""}
    <button class="hit grow" data-do="item" data-val="${e(item.id)}"><time>${e(item.kind.toUpperCase())}　${span(item)}${item.kind === "speech" ? " · Track " + (Number(item.payload.audio_track || 0) + 1) : ""}</time>${e(item.text)}</button></div></div>`;
}
async function inspect(id, hit) {
  modal("Clip", "<p>Loading clip…</p>", true);
  const token = revision;
  clipUrl = libraryPath(state.active_id) + "/videos/" + encodeURIComponent(id);
  const data = await api(clipUrl);
  if (token !== revision) return;
  clip = data;
  modal(
    nameOf(clip.path),
    `<div id="clipTabs"></div><div class="viewer">
    <section><div id="tools"></div><div id="observations"></div></section>
    <section class="panel">${
      clip.source_available
        ? `<video controls playsinline preload="metadata" src="${clipUrl}/source"></video>
    <p hidden id="codec">Playback unavailable. Select an observation to see the source frame.</p>`
        : "<p>Original file unavailable</p>"
    }
    <div id="evidence"></div></section></div>`,
    true,
  );
  if ($("video")) $("video").onerror = () => ($("#codec").hidden = false);
  await clipTab(
    hit
      ? ["episode", "event"].includes(hit.kind)
        ? "summary"
        : hit.kind
      : "overview",
  );
  if (hit && $("#evidence")) await selectItem(hit.id);
}
function clipTab(tab) {
  kind = tab;
  offset = 0;
  readId++;
  itemId++;
  $("#clipTabs").innerHTML = tabs(clipTabs, tab, "clipTab");
  const tracks = clip.metadata.audio_tracks || [];
  $("#tools").innerHTML = ["window", "speech", "ocr"].includes(tab)
    ? `<form class="row tools" id="find">
    <input class="grow" name="q" placeholder="Find in ${clipTabs[tab]}" maxlength="2000">
    ${tab === "speech" ? `<select name="track">${options([["", "All tracks"], ...tracks.map((t) => [t.index, "Track " + (t.index + 1) + " " + (t.title || t.language || "")])])}</select>` : ""}
    <button>Find</button></form>`
    : "";
  if (tab === "overview" || tab === "details") {
    $("#observations").innerHTML =
      tab === "details"
        ? `<pre>${pretty(clip)}</pre>`
        : `<h2>Overview</h2><p>${e(clip.path)}</p><p class="warn">${e(clip.error)}</p><div class="hit">${e(clip.summary || "No summary saved")}</div>
      ${Object.entries(clip.counts)
        .map(([k, n]) =>
          action("clipTab", k + " · " + n, clipTabs[k] ? k : "summary"),
        )
        .join(" ")}
      <h3>Index layers</h3>${clip.stages.map((s) => `<details><summary>${e(s.name)} · ${e(s.status)}</summary><pre>${pretty(s)}</pre></details>`).join("")}`;
    return;
  }
  return observations();
}
async function observations() {
  const token = ++readId,
    rev = revision;
  const form = $("#find") ? new FormData($("#find")) : new FormData();
  const params = new URLSearchParams({ kind, offset, q: form.get("q") || "" });
  if (form.get("track")) params.set("audio_track", form.get("track"));
  const data = await api(clipUrl + "/observations?" + params);
  if (token !== readId || rev !== revision) return;
  $("#observations").innerHTML =
    (data.items.map((i) => observation(i, kind === "summary")).join("") ||
      "<p>No observations found</p>") +
    `<div class="row">${offset ? action("page", "Previous", offset - 30) : ""}<p>${data.total} results</p>${offset + 30 < data.total ? action("page", "Next", offset + 30) : ""}</div>`;
  $("#observations").parentElement.scrollTop = 0;
}
async function selectItem(id) {
  const token = ++itemId,
    rev = revision;
  const item = await api(clipUrl + "/items/" + encodeURIComponent(id));
  if (token !== itemId || rev !== revision) return;
  selection = item;
  const player = $("video");
  if (player && !player.error) {
    player.ontimeupdate = null;
    player.pause();
    player.currentTime = item.start_s;
  }
  $("#evidence").innerHTML =
    `<div class="row"><small class="grow">Selected observation</small>${player ? action("play", "▶ Play selection") : ""}</div>
    <div class="hit"><time>${span(item)}</time>${e(item.text)}</div>
    ${player ? `<details ${player.error ? "open" : ""}><summary>Original frame</summary><img loading="lazy" id="still" alt="Source frame" src="${clipUrl}/frame?time_s=${Number(item.start_s)}"></details>` : ""}
    <small>Overlapping speech & text</small>${item.speech_and_ocr.map((i) => observation(i)).join("")}
    <details><summary>Full observation data</summary><pre>${pretty(item)}</pre></details>`;
}
let draft,
  settingsToken = 0;
function settings() {
  const cfg = state.active.config,
    hw = resources.hardware;
  const incompatible = Object.keys(resources.unavailable).length > 0;
  draft = structuredClone(
    incompatible ||
      (!state.videos.length &&
        !state.job &&
        JSON.stringify(cfg) === JSON.stringify(state.defaults.cpu))
      ? resources.recommended
      : cfg,
  );
  if (incompatible) draft.proxy = structuredClone(cfg.proxy);
  modal(
    "Index settings",
    `<p>${e(state.active.path)}</p>
    <details ${incompatible ? "open" : ""}><summary>Saved settings</summary>${keys
      .map(
        (k) =>
          `<p>${stages[k]} · ${e(modelName(cfg, k))} <span class="warn">${e(resources.unavailable[k])}</span></p>`,
      )
      .join("")}</details>
    ${incompatible ? '<p class="warn">You can browse the saved index. Local replacements below apply only after confirmation.</p>' : ""}
    <div class="divider"><h3>This computer · ${e(hw.chip)} · ${hw.memory_gb} GB ${e(hw.gpu_name)}</h3>
    <p>Recommended · ${e(resources.recommended_preset.toUpperCase())}</p>
    ${
      resources.platform === "Darwin"
        ? action("preset", "Apple Silicon", "mac")
        : action("preset", "CPU", "cpu") +
          (hw.cuda_available ? action("preset", "NVIDIA CUDA", "cuda") : "")
    }</div>
    <div id="models"></div><div id="sampling"></div>
    <div class="actions row">${action("close", "Cancel")}${action("start", "Start indexing", "", "primary")}</div>`,
  );
  renderSampling();
  return updateModels();
}
function renderSampling() {
  const { visual: v, ocr: o, speech: s, proxy: p, hierarchy: h } = draft;
  $("#sampling").innerHTML =
    `<details><summary>Sampling, language & analysis proxy</summary>
    <div class="row">${[
      ["visual.window_s", "Window (s)", v.window_s],
      ["visual.frames_per_window", "Frames", v.frames_per_window],
      ["ocr.sample_fps", "OCR fps", o.sample_fps],
      ["hierarchy.group_size", "Group size", h.group_size],
    ]
      .map(
        ([k, label, value]) =>
          `<label class="grow">${label}<input type="number" step="any" data-field="${k}" value="${e(value)}"></label>`,
      )
      .join("")}</div>
    <div class="row"><label class="grow">Speech language<select data-field="speech.language" ${s.backend === "parakeet" ? "disabled" : ""}>
    ${options([["auto", "Automatic"], ...state.speech_options.whisper_languages.map((l) => [l.code, l.name])], s.language)}</select></label>
    <label>Proxy<select data-field="proxy.resolution">${options(
      ["original", "1080p", "720p"].map((k) => [k, k]),
      p.resolution,
    )}</select></label>
    <label>FPS cap<select data-field="proxy.max_fps">${options(
      [
        [0, "Original"],
        [30, 30],
        [15, 15],
        [5, 5],
      ],
      p.max_fps,
    )}</select></label></div>
    <label><input type="checkbox" data-field="hierarchy.enabled" ${h.enabled ? "checked" : ""} ${v.backend === "none" ? "disabled" : ""}> Build video tree</label></details>`;
}
async function updateModels() {
  const token = ++settingsToken,
    rev = revision;
  const info = await api("/api/models/status", { config: draft });
  if (rev !== revision || token !== settingsToken) return;
  $("#models").innerHTML =
    ["visual", "speech", "ocr", "embedding", "answer"]
      .map((k) => {
        const current = draft[k],
          choices = info.models.filter((m) => m.section === k);
        const model = choices.find(
          (m) => m.id === current.model && current.backend !== "none",
        );
        const available = choices.map((m) => [
          m.id,
          m.name.replace(/ · (CPU|NVIDIA|CUDA).*$/, ""),
        ]);
        if (k === "ocr")
          available.push([
            info.recommended.ocr.backend,
            info.recommended.ocr.backend,
          ]);
        if (current.backend !== "none" && !model && k !== "ocr")
          available.push([current.model, current.model]);
        const busy = ["checking", "downloading"].includes(model?.status);
        return `<div class="layer"><div class="row"><label class="grow">${stages[k] || "CLI answers (optional)"} · ${e(current.backend)} ${["transformers", "transformers-text", "faster-whisper", "easyocr", "sentence-transformers"].includes(current.backend) ? e(current.device.toUpperCase()) : ""}
      <select data-model="${k}">${options([...available, ["", "Off"]], current.backend === "none" ? "" : k === "ocr" ? current.backend : current.model)}</select></label>
      ${
        model
          ? `<span>${e(model.status)} ${busy ? Number(model.completed_files || 0) + "/" + Number(model.total_files || 0) : ""}</span>` +
            (busy
              ? ""
              : model.status === "ready"
                ? action("deleteModel", "Delete", model.id)
                : action("download", "Download", model.id))
          : ""
      }</div>
      <span class="warn">${e(model?.error || info.unavailable[k])}</span></div>`;
      })
      .join("") +
    (info.missing_dependencies.length
      ? `<p class="warn">Missing packages · ${e(info.missing_dependencies.join(", "))}</p>`
      : "");
  if (info.models.some((m) => ["checking", "downloading"].includes(m.status)))
    setTimeout(() => {
      if (rev === revision && token === settingsToken)
        updateModels().catch(report);
    }, 1700);
}
async function start() {
  const url = libraryPath(state.active_id),
    config = structuredClone(draft),
    rev = revision;

  const info = await api("/api/models/status", { config });
  if (rev !== revision) return;
  if (keys.some((k) => info.unavailable[k]))
    throw Error("Select compatible local models.");
  if (info.missing_index_dependencies.length)
    throw Error(
      "Install missing packages first · " +
        info.missing_index_dependencies.join(", "),
    );
  if (
    info.required.some(
      (id) => !info.models.some((m) => m.id === id && m.status === "ready"),
    )
  )
    throw Error("Download the required models first.");
  const impact = await api(url + "/impact", config);
  if (rev !== revision) return;
  const warning = impact.rebuild.length
    ? "This will clear and rebuild saved layers in this folder (" +
      impact.rebuild.join(", ") +
      "). Other computers using this index will see the changes. "
    : "";
  if (
    !(await confirmChange(
      warning +
        "Save these settings and queue indexing for " +
        state.active.path +
        "?",
      "Save & queue",
    ))
  )
    return;
  await api(url + "/config", config, "PUT");
  await api(url + "/jobs", { kind: "index" });
  sheet.close();
  activeTab = "activity";
  await refresh(true);
}

let hits = [],
  searchId = 0;
async function submit(form) {
  if (form.id === "folder") {
    const path = new FormData(form).get("path");
    await api("/api/libraries", { path });
    sheet.close();
    await refresh(true);
    if (!state.videos.length && !state.folder_unavailable) await settings();
  } else if (form.id === "find") {
    offset = 0;
    await observations();
  } else if (form.id === "search") {
    const request = ++searchId,
      id = state.active_id;
    const data = new FormData(form);
    const result = await api(libraryPath(id) + "/search", {
      query: data.get("query"),
      source: data.get("source"),
      lexical_only: data.has("words"),
    });
    if (request !== searchId || !form.isConnected || id !== state.active_id)
      return;
    hits = result.hits;
    searchResult =
      `<p class="warn">${e(result.warning)}</p>` +
      (hits
        .map(
          (h, i) =>
            `<button class="hit" data-do="result" data-val="${i}"><time>${e(nameOf(h.path))} · ${span(h)} · ${e(h.kind)}</time>${e(h.text)}</button>`,
        )
        .join("") || "<p>No matches</p>");
    paintBody();
  }
}
async function click(button) {
  const { do: id, val: v } = button.dataset,
    url = libraryPath(state.active_id);
  switch (id) {
    case "close":
      return sheet.close();
    case "agent":
      return modal(
        "Connect your agent",
        `<h3>Codex</h3><pre>${e(state.mcp_command)}</pre><h3>MCP configuration</h3><textarea readonly>${pretty(state.mcp_config)}</textarea>${action("copy", "Copy configuration")}`,
      );
    case "copy": {
      $("textarea").select();
      if (!document.execCommand("copy"))
        throw Error("Use your keyboard to copy the selected text.");
      button.textContent = "Copied";
      return;
    }
    case "add":
      return modal(
        "Add folder",
        `<p>Open a folder with videos and any existing .video-library index.</p>
      <form id="folder" class="row"><input class="grow" name="path" placeholder="Folder path" required>${action("browse", "Browse…")}<button class="primary">Open</button></form>`,
      );
    case "browse": {
      const { path } = await api("/api/pick-folder", {});
      if (path && $("#folder")) $("#folder input").value = path;
      return;
    }
    case "select":
      await api("/api/libraries", { path: v });
      break;
    case "settings":
      return settings();
    case "manage":
      return modal(
        "Manage library",
        `<p>${e(state.active.path)}</p><div class="row actions">${action("forget", "Remove from sidebar")}${action("reset", "Delete saved index")}</div>`,
      );
    case "forget":
    case "reset": {
      const forget = id === "forget";
      if (
        !(await confirmChange(
          forget
            ? "Remove this listing and keep all saved data?"
            : "Delete all indexed observations for this folder? Source videos will be kept.",
          forget ? "Remove" : "Delete index",
        ))
      )
        return;
      await api(
        url + (forget ? "/listing" : "/index"),
        { confirmed: true },
        "DELETE",
      );
      sheet.close();
      break;
    }
    case "refresh":
      await api(url + "/jobs", { kind: "refresh" });
      break;
    case "tab":
      activeTab = v;
      return paint();
    case "more":
      mediaLimit += 60;
      return paintBody();
    case "queue":
      return modal(
        "Processing queue",
        '<div id="queue">' + queueContent() + "</div>",
      );
    case "toggleQueue":
      await api("/api/queue/" + (state.queue.paused ? "resume" : "pause"), {});
      break;
    case "up":
    case "down":
    case "remove":
      await api(
        "/api/jobs/" +
          encodeURIComponent(v) +
          (id === "remove" ? "/remove" : "/move"),
        { direction: id },
      );
      break;
    case "clip":
      return inspect(v);
    case "result":
      return inspect(hits[v].video_id, hits[v]);
    case "clipTab":
      return clipTab(v);
    case "page":
      offset = Number(v);
      return observations();
    case "item":
      sheet
        .querySelectorAll(".hit.selected")
        .forEach((el) => el.classList.remove("selected"));
      button.classList.add("selected");
      return selectItem(v);
    case "expand": {
      const row = button.parentElement;
      if (row.nextElementSibling) {
        row.nextElementSibling.remove();
        button.textContent = "›";
        return;
      }
      const data = await api(clipUrl + "/children/" + encodeURIComponent(v));
      if (!row.isConnected) return;
      row.insertAdjacentHTML(
        "afterend",
        '<div class="branch">' +
          data.items.map((i) => observation(i, true)).join("") +
          "</div>",
      );
      button.textContent = "⌄";
      return;
    }
    case "play": {
      const player = $("video"),
        end = selection.end_s;
      player.currentTime = selection.start_s;
      player.ontimeupdate = () => {
        if (player.currentTime >= end) {
          player.pause();
          player.ontimeupdate = null;
        }
      };
      return player.play();
    }
    case "preset": {
      const proxy = draft.proxy;
      draft = structuredClone(
        v === "mac" ? resources.recommended : resources.presets[v],
      );
      draft.proxy = proxy;
      renderSampling();
      return updateModels();
    }
    case "download":
    case "deleteModel": {
      if (
        id === "deleteModel" &&
        !(await confirmChange(
          "Delete downloaded model " + v + " from this computer?",
          "Delete",
        ))
      )
        return;
      await api("/api/models/" + (id === "download" ? "download" : "delete"), {
        model: v,
        config: draft,
        confirmed: true,
      });
      if ($("#models")) return updateModels();
      return;
    }
    case "start":
      return start();
  }
  await refresh(true);
}
document.addEventListener("click", async (ev) => {
  const button = ev.target.closest("[data-do]");
  if (!button) return;
  button.disabled = true;
  try {
    await click(button);
  } catch (err) {
    report(err);
  } finally {
    button.disabled = false;
  }
});
document.addEventListener("submit", async (ev) => {
  const form = ev.target;
  if (form.method === "dialog" || form.closest("#decision")) return;
  ev.preventDefault();
  const button = ev.submitter;
  if (button) button.disabled = true;
  try {
    await submit(form);
  } catch (err) {
    report(err);
  } finally {
    if (button) button.disabled = false;
  }
});
document.addEventListener("input", (ev) => {
  if (ev.target.id === "filter") {
    filter = ev.target.value;
    mediaLimit = 60;
    paintBody();
  }
});
document.addEventListener("change", (ev) => {
  const field = ev.target;
  if (field.id === "status") {
    statusFilter = field.value;
    mediaLimit = 60;
    paintBody();
  }
  if (field.name === "track") {
    offset = 0;
    observations().catch(report);
  }
  if (field.dataset.field) {
    const [section, k] = field.dataset.field.split(".");
    const value =
      field.type === "checkbox"
        ? field.checked
        : typeof draft[section][k] === "number"
          ? Number(field.value)
          : field.value;
    draft[section][k] = value;
  }
  const k = field.dataset.model;
  if (k) {
    if (!field.value) draft[k].backend = "none";
    else {
      const defaults = resources.recommended[k];
      if (draft[k].backend === "none" && defaults.device === "cpu")
        draft[k].device = "cpu";
      draft[k].backend = defaults.backend;
      if (k !== "ocr") draft[k].model = field.value;
    }
    if (k === "visual") draft.hierarchy.enabled = !!field.value;
    renderSampling();
    updateModels().catch(report);
  }
});
async function poll() {
  try {
    await refresh();
  } catch (err) {
    report(err);
  }
  setTimeout(poll, 2300);
}
poll();
