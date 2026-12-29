/* Veldra Upload — interface « bureau ».
 *
 * Toute la logique (analyse, publication, création, mises à jour, connexion)
 * vit en Python : cette page affiche et transmet. Le pont est QWebChannel,
 * l'objet `backend` (voir veldra_desktop.py). */
"use strict";

/**
 * Le mode guidé n'est pas livré : il lui manque trop de ce que le bureau
 * sait faire, et une version incomplète coûte plus à ses utilisateurs
 * qu'elle ne leur épargne. Le travail continue sur la branche `mode-guide` ;
 * ici, tout ce qui y mène est éteint, code compris — passer ce drapeau à
 * `true` le rallume d'un bloc.
 */
const GUIDE_LIVRE = true;

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (text) => String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const icon = (name, cls = "") => `<svg class="${cls}"><use href="#i-${name}"/></svg>`;

let B = null;          // objet Python
let S = {};            // état initial + réglages courants
const ui = {
    screen: "boot",
    connected: false,
    username: "",
    role: "",
    site: "",
    blocked: "",
    rows: new Map(),
    order: [],
    filter: "all",
    selected: null,
    status: {},
    autoState: "idle",
    autoDeclined: false,
    siteSession: "",
    siteWindow: false,
    modalDepth: 0,
    explorer: { path: "", back: [], forward: [], entries: [], selected: null, filter: "", data: null },
    logUnread: 0,
    pendingUpdate: null,
    bootDone: false,
};

function call(name, ...args) {
    return new Promise((resolve) => B[name](...args, resolve));
}
function send(name, ...args) { B[name](...args); }
function parse(text) { try { return JSON.parse(text || "{}"); } catch { return {}; } }

/* ------------------------------------------------------------------ Démarrage */

document.addEventListener("DOMContentLoaded", () => {
    new QWebChannel(qt.webChannelTransport, async (channel) => {
        B = channel.objects.backend;
        B.event.connect((json) => onEvent(parse(json)));
        S = parse(await call("initialState"));
        start();
    });
});

function start() {
    ui.site = S.site;
    $("#version").textContent = S.version;
    $("#system").textContent = S.system;
    $("#storage-label").textContent = S.storage.charAt(0).toUpperCase() + S.storage.slice(1);
    $("#sitewin-title").textContent = `Site Veldra : ${hostOf(S.site)}`;
    $("#remember").checked = S.remember_token;
    $("#autoconnect").checked = S.auto_connect;
    $("#saved-box").hidden = !S.has_saved_token;
    applyTheme(S.theme);
    setFolder(S.folder);
    modeLine();
    document.documentElement.style.setProperty("--left", `${Math.round((S.split || 0.46) * 100)}%`);
    tickClock();

    wireWindow();
    wireLogin();
    wireDesk();
    wireExplorer();
    wireTaskbar();

    if (S.auto_connect && S.has_saved_token) {
        setBootStatus(`Connexion à ${hostOf(S.site)}…`);
        call("connectSaved");
    } else {
        setBootStatus(S.first_run ? "Premier démarrage" : "Prêt");
    }
    requestAnimationFrame(endBoot);
    if (S.seedbox?.auto_connect && S.seedbox.has_password) setTimeout(() => send("seedboxConnectSaved"), 250);
    if (S.check_updates) setTimeout(() => send("checkUpdate", false), 4000);
}

function setBootStatus(text) { $("#boot-status").textContent = text; }

function endBoot() {
    if (ui.bootDone) return;
    ui.bootDone = true;
    const boot = $("#boot");
    boot.remove();
    document.body.classList.remove("is-booting");
    showScreen(ui.connected ? homeScreen() : "login");
    if (S.first_run) {
        setTimeout(() => toast("Veldra Upload s'ouvre en grande fenêtre. Voulez-vous qu'il démarre en plein écran la prochaine fois ?", "info", [
            ["Oui, en plein écran", () => setPref("fullscreen_on_start", true, "Il démarrera en plein écran. Modifiable dans Paramètres.")],
            ["Non merci", () => setPref("fullscreen_on_start", false)],
        ], 0), 1400);
    }
}

function showScreen(name) {
    const enteringGuide = name === "guide" && ui.screen !== "guide";
    ui.screen = name;
    $("#login").hidden = name !== "login";
    $("#desk").hidden = name !== "desk";
    $("#guide").hidden = name !== "guide";
    $("#taskbar").hidden = name !== "desk";
    if (name === "guide") renderGuide();
    if (enteringGuide) {
        setTimeout(() => {
            if (ui.screen !== "guide" || G.phase !== "open") return;
            send("probeClient");
            checkGuideFolder();
        }, 250);
    }
    document.body.classList.toggle("on-login", name === "login");
    document.body.classList.toggle("on-guide", name === "guide");
    $("#task-guide").hidden = !GUIDE_LIVRE || name !== "desk" || S.ui_mode !== "expert";
    if (name === "desk" && !ui.explorer.path) openDir(S.explorer_path);
    if (name !== "desk") closeSiteWindow();
    refreshChip();
    syncSite();
    setTimeout(syncSite, 600);
}

/* ------------------------------------------------------------------ Fenêtre */

function wireWindow() {
    $$("[data-win]").forEach((b) => b.addEventListener("click", () => {
        const action = b.dataset.win;
        if (action === "close") send("close");
        else if (action === "minimize") send("minimize");
        else if (action === "maximize") send("toggleMaximize");
        else if (action === "fullscreen") send("toggleFullscreen");
    }));
    const bar = $("#titlebar");
    bar.addEventListener("mousedown", (e) => {
        if (e.button !== 0 || e.target.closest("button, .session-chip")) return;
        send("startMove");
    });
    bar.addEventListener("dblclick", (e) => { if (!e.target.closest("button")) send("toggleMaximize"); });
    $$(".edges i").forEach((edge) => edge.addEventListener("mousedown", (e) => {
        if (e.button === 0) { e.preventDefault(); send("startResize", edge.dataset.edge); }
    }));
    new ResizeObserver(() => syncSite()).observe(document.body);
    window.addEventListener("resize", syncSite);
    document.addEventListener("mousedown", (e) => {
        if (!e.target.closest("#start-menu, #start, #g-menu")) closeMenu();
        if (!e.target.closest("#ctx")) $("#ctx").hidden = true;
    });
}

function tickClock() {
    const now = new Date();
    $("#clock").textContent = now.toLocaleDateString("fr-FR", { weekday: "short", day: "numeric", month: "short" }) + "  " +
        now.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
}

function refreshChip() {
    const chip = $("#session-chip");
    if (ui.screen === "boot") { chip.hidden = true; return; }
    chip.hidden = ui.screen === "login" && !ui.connected;
    chip.classList.toggle("is-offline", !ui.connected);
    chip.textContent = ui.connected ? (ui.username || "Connecté") : "Hors ligne";
}

/* --------------------------------------------- Vue du site (widget natif) */

/* Le site est une vue native posée par-dessus la page : on lui donne la
 * place du cadre « navigateur » visible, et on la cache dès qu'une fenêtre
 * de dialogue s'ouvre (elle la recouvrirait). */
function syncSite() {
    if (!B || document.documentElement.classList.contains("native-webview")) return;
    let viewport = null;
    if (ui.bootDone && ui.modalDepth === 0) {
        if (ui.siteWindow) viewport = $("#sitewin [data-viewport]");
        else if (ui.screen === "login") viewport = $("#login [data-viewport]");
    }
    if (!viewport) { send("setSiteRect", 0, 0, 0, 0, false); return; }
    const r = viewport.getBoundingClientRect();
    send("setSiteRect", Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height), true);
}

function wireBrowserBars() {
    $$("[data-site]").forEach((b) => b.addEventListener("click", () => send("siteCommand", b.dataset.site)));
}

function showSiteUrl(url) {
    let host = "", path = "";
    try { const u = new URL(url); host = u.host; path = u.pathname + (u.pathname.startsWith("/application/autorisee") ? "" : u.search); } catch { host = url; }
    $$("[data-host]").forEach((el) => { el.textContent = host; });
    $$("[data-spath]").forEach((el) => { el.textContent = path === "/" ? "" : path; });
    const plain = url.startsWith("http://");
    $$("[data-lock]").forEach((el) => { el.classList.toggle("is-plain", plain); el.parentElement.title = plain ? "Connexion non chiffrée (site local de test)" : "Connexion chiffrée"; });
}

function hostOf(url) { try { return new URL(url).host; } catch { return url; } }

/* ------------------------------------------------------------------ Connexion */

function wireLogin() {
    wireBrowserBars();
    $("#token-form").addEventListener("submit", (e) => {
        e.preventDefault();
        const token = $("#token").value.trim();
        if (!token) { loginError("Collez votre jeton API, ou connectez-vous sur le site à droite."); return; }
        loginError("");
        $("#token-submit").disabled = true;
        send("connectToken", token, $("#remember").checked, $("#autoconnect").checked);
    });
    $("#token-eye").addEventListener("click", () => {
        const input = $("#token");
        input.type = input.type === "password" ? "text" : "password";
    });
    $("#remember").addEventListener("change", () => { if (!$("#remember").checked) $("#autoconnect").checked = false; });
    $("#autoconnect").addEventListener("change", () => { if ($("#autoconnect").checked) $("#remember").checked = true; });
    $("#show-token").addEventListener("click", () => {
        ui.tokenFormForced = true;
        $("#token-form").hidden = false;
        $("#show-token").hidden = true;
        $("#token").focus();
    });
    $("#use-saved").addEventListener("click", () => { loginError(""); call("connectSaved"); });
    $("#forget-saved").addEventListener("click", () => send("forgetToken"));
    $("#offline").addEventListener("click", () => showScreen("desk"));
    $("#site-edit").addEventListener("click", siteAddressModal);
}

function loginError(message) {
    const box = $("#login-error");
    box.textContent = message;
    box.hidden = !message;
}

function renderAuto() {
    const box = $("#auto-box"), body = $("#auto-body");
    const state = ui.autoState;
    const loggedOnSite = ui.siteSession === "connecte";
    if (ui.connected || (state === "idle" && (!loggedOnSite || ui.autoDeclined))) {
        box.hidden = true;
        $("#token-form").hidden = false;
        $("#show-token").hidden = true;
        syncSite();
        return;
    }
    box.hidden = false;
    // L'invitation remplace le formulaire : un seul chemin à la fois.
    if (!ui.tokenFormForced) { $("#token-form").hidden = true; $("#show-token").hidden = false; }
    if (state === "idle") {
        body.innerHTML = `<h3>Vous êtes connecté sur le site.</h3>
            <p>Se connecter automatiquement ? Le site vous demandera de confirmer la création d'un jeton « Publier des torrents ».</p>
            <div class="row"><button class="btn btn--primary btn--sm" id="auto-yes">Oui, me connecter</button>
            <button class="btn btn--ghost btn--sm" id="auto-no">Non, je saisis mon jeton</button></div>`;
        $("#auto-yes").onclick = () => {
            ui.autoState = "starting";
            send("autoLoginStart", $("#remember").checked, $("#autoconnect").checked);
            renderAuto();
        };
        $("#auto-no").onclick = () => { ui.autoDeclined = true; renderAuto(); $("#token").focus(); };
    } else if (state === "consent" || state === "starting") {
        body.innerHTML = `<h3>Confirmez sur le site</h3>
            <p>À droite, cliquez sur « Autoriser Veldra Upload ». Le jeton arrive ici tout seul : rien à copier.</p>
            <div class="row"><button class="btn btn--ghost btn--sm" id="auto-cancel">Annuler</button></div>`;
        $("#auto-cancel").onclick = () => { send("autoLoginCancel"); ui.autoDeclined = true; };
    } else if (state === "exchanging" || state === "connected") {
        body.innerHTML = `<h3><span class="spinner"></span>Connexion en cours…</h3><p>Le site a donné son accord.</p>`;
    } else if (state === "denied" || state === "error") {
        body.innerHTML = `<h3>${state === "denied" ? "Autorisation refusée" : "Connexion automatique impossible"}</h3>
            <p>${esc(ui.autoMessage || "Aucun jeton n'a été créé. Vous pouvez réessayer, ou coller un jeton à la main.")}</p>
            <div class="row"><button class="btn btn--primary btn--sm" id="auto-retry">Réessayer</button>
            <button class="btn btn--ghost btn--sm" id="auto-close">Fermer</button></div>`;
        $("#auto-retry").onclick = () => { ui.autoState = "starting"; send("autoLoginStart", $("#remember").checked, $("#autoconnect").checked); renderAuto(); };
        $("#auto-close").onclick = () => { ui.autoState = "idle"; ui.autoDeclined = true; renderAuto(); };
    }
    syncSite();
}

function siteAddressModal() {
    if (ui.connected) { toast("Déconnectez-vous avant de changer de site.", "warn"); return; }
    modal({
        title: "Adresse du site",
        body: `<p>Veldra Upload se connecte à <strong>${esc(ui.site)}</strong>. Ne changez cette adresse que si le staff vous l'a demandé.</p>
               <input class="input" id="m-site" value="${esc(ui.site)}" spellcheck="false">`,
        actions: [["Annuler"], ["Enregistrer", () => { send("setSite", $("#m-site").value.trim()); }, "primary"]],
    });
}

/* ------------------------------------------------------------------ Bureau */

function wireDesk() {
    $("#pick-folder").addEventListener("click", async () => {
        const chosen = await call("pickFolder", "Dossier contenant les fichiers .torrent", S.folder || "");
        if (chosen) { setFolder(chosen, true); await openDir(chosen); }
    });
    $("#scan").addEventListener("click", () => startScan(ui.explorer.path || S.folder));
    $("#open-options").addEventListener("click", optionsModal);
    $$(".tab").forEach((tab) => tab.addEventListener("click", () => {
        $$(".tab").forEach((t) => t.classList.toggle("is-on", t === tab));
        ui.filter = tab.dataset.filter;
        renderRows();
    }));
    $("#rows").addEventListener("click", (e) => {
        const li = e.target.closest(".r");
        if (li) selectRow(Number(li.dataset.id));
    });
    $("#rows").addEventListener("dblclick", (e) => {
        const li = e.target.closest(".r");
        if (li) editRow(Number(li.dataset.id));
    });
    $("#sheet-close").addEventListener("click", closeSheet);
    $("#sheet-edit").addEventListener("click", () => ui.selected && editRow(ui.selected));
    $("#sheet-show").addEventListener("click", () => {
        const row = ui.rows.get(ui.selected);
        if (row && ui.sheetPath) revealInExplorer(ui.sheetPath);
    });
    $("#publish-btn").addEventListener("click", publish);
    $("#stop-btn").addEventListener("click", () => send(ui.status.scanning ? "scanCancel" : "publishStop"));
    $("#client-btn").addEventListener("click", () => clientModal());
    $("#sheet-client").addEventListener("click", () => ui.selected && clientModal(ui.selected));
    $("#tools-btn").addEventListener("click", () => {
        const r = $("#tools-btn").getBoundingClientRect();
        const busy = ui.status.scanning || ui.status.publishing || ui.status.tool;
        const actions = [
            { label: "Créer un NFO (rapport FFmpeg)", icon: "text", run: () => nfoModal({}) },
            { label: S.seedbox?.connected ? `Seedbox : ${S.seedbox.label}` : "Connecter une seedbox", icon: "server", run: () => (S.seedbox?.connected ? openDir(S.seedbox.home) : seedboxModal()) },
            ...(!busy && S.system === "Windows" ? [{ label: "Renommer les médias…", icon: "text", run: () => renameModal() }] : []),
            ...(busy ? [] : [{ label: "Exporter le CSV", icon: "export", run: () => send("exportCsv") }]),
            { label: S.theme === "light" ? "Thème sombre" : "Thème clair", icon: "theme", run: () => applyTheme(S.theme === "light" ? "dark" : "light", true) },
        ];
        openCtx(actions, r.left, r.top - actions.length * 36 - 16);
    });
    $("#create-btn").addEventListener("click", () => createModal({}));

    const drop = $("#drop-folder");
    drop.addEventListener("dragover", (e) => { if (e.dataTransfer.types.includes("text/x-veldra-path")) { e.preventDefault(); drop.classList.add("is-over"); } });
    drop.addEventListener("dragleave", () => drop.classList.remove("is-over"));
    drop.addEventListener("drop", (e) => {
        e.preventDefault();
        drop.classList.remove("is-over");
        const payload = parse(e.dataTransfer.getData("text/x-veldra-path"));
        if (!payload.path) return;
        const folder = payload.dir ? payload.path : parentOf(payload.path);
        setFolder(folder, true);
        if (folder !== ui.explorer.path) openDir(folder);
    });

    const splitter = $("#splitter"), split = $("#split");
    splitter.addEventListener("mousedown", (e) => {
        e.preventDefault();
        const rect = split.getBoundingClientRect();
        const move = (ev) => {
            const ratio = Math.min(.68, Math.max(.32, (ev.clientX - rect.left) / rect.width));
            document.documentElement.style.setProperty("--left", `${(ratio * 100).toFixed(1)}%`);
            S.split = ratio;
        };
        const up = () => { removeEventListener("mousemove", move); removeEventListener("mouseup", up); setPref("split", S.split); };
        addEventListener("mousemove", move);
        addEventListener("mouseup", up);
    });
}

function setFolder(path, save = false) {
    S.folder = path || "";
    $("#folder-path").textContent = S.folder ? displayPath(S.folder) : "Aucun dossier choisi";
    $("#folder-path").title = S.folder;
    if (save) setPref("folder", S.folder);
}

function parentOf(path) {
    if (isRemote(path)) { const p = path.slice(5).replace(/\/+$/, ""); return "sftp:" + (p.slice(0, p.lastIndexOf("/")) || "/"); }
    const sep = path.includes("\\") && !path.includes("/") ? "\\" : "/";
    const parts = path.split(sep);
    parts.pop();
    if (parts.length === 1 && /^[a-z]:$/i.test(parts[0])) return parts[0] + sep;
    return parts.join(sep) || sep;
}

function setPref(key, value, message) {
    S[key] = value;
    send("setPref", key, JSON.stringify(value));
    if (message) toast(message, "ok");
}

function scanOptions() {
    return {
        folder: S.folder, data_dir: S.data_dir, csv: S.csv, seed_mode: S.seed_mode, tmdb_mode: S.tmdb_mode,
        tmdb_key: S.tmdb_key_input || "", tmdb_remember: S.tmdb_remember, visibility: S.visibility,
        category: S.category || "", recursive: S.recursive, limit: S.limit, pack_kind: S.pack_kind || "",
    };
}

function startScan(folder = S.folder, overrides = {}) {
    if (!folder) { toast("Choisissez d'abord le dossier qui contient vos .torrent.", "warn"); return false; }
    const dataFolder = overrides.data_dir || (S.data_dir_manual ? S.data_dir : folder);
    if ((isRemote(folder) || isRemote(dataFolder)) && !S.seedbox?.connected) {
        toast("Ce dossier est sur la seedbox : connectez-la d'abord.", "warn", [["Connecter", () => seedboxModal()]]);
        return false;
    }
    const guided = ui.screen === "guide";
    const options = scanOptions();
    if (guided) options.pack_kind = "";
    send("startScan", JSON.stringify({ ...options, ...overrides, folder, data_dir: dataFolder, guided }));
    S.tmdb_key_input = "";
    return true;
}

function modeLine() {
    const line = $("#mode-line");
    if (ui.connected) {
        line.innerHTML = `Connecté en tant que <b>${esc(ui.username || "?")}</b>${ui.role ? ` (${esc(ui.role)})` : ""} sur ${esc(hostOf(ui.site))}. ${esc(ui.connStatus || "")}`;
    } else {
        line.innerHTML = `Hors ligne : simulation, rien n'est envoyé. <button class="link" id="go-login">Se connecter pour publier</button>`;
        $("#go-login").onclick = () => showScreen("login");
    }
    const blocked = $("#blocked");
    blocked.hidden = !(ui.connected && ui.blocked);
    blocked.textContent = ui.blocked;
}

/* ---------------------------------------------------------------- Lignes */

function rowBucket(row) {
    if (row.status === "sent") return "done";
    if (row.status === "ok" && !row.place_taken) return "ready";
    return "fix";
}

function rowHtml(row) {
    const sub = row.warning || [row.attrs, row.seed].filter(Boolean).join(" ; ") || row.file;
    return `<li class="r r--${row.status}${ui.selected === row.id ? " is-sel" : ""}" data-id="${row.id}" title="${esc(row.file)}">
        <span class="r__dot"></span>
        <span class="r__main"><span class="r__title">${esc(row.title)}</span><span class="r__sub">${esc(sub)}</span></span>
        <span class="r__cat${row.private ? "" : " is-public"}" title="${row.private ? "Torrent privé" : "Torrent public"}">${esc(row.category || "sans catégorie")}</span>
        <span class="r__size">${esc(row.size)}</span></li>`;
}

function renderRows() {
    const list = $("#rows");
    const rows = ui.order.map((id) => ui.rows.get(id)).filter((r) => ui.filter === "all" || rowBucket(r) === ui.filter);
    list.innerHTML = rows.map(rowHtml).join("");
    $("#empty").hidden = ui.order.length > 0;
    updateCounts();
}

function appendRows(rows) {
    const visible = [];
    for (const row of rows) {
        ui.rows.set(row.id, row);
        ui.order.push(row.id);
        if (ui.filter === "all" || rowBucket(row) === ui.filter) visible.push(row);
    }
    $("#rows").insertAdjacentHTML("beforeend", visible.map(rowHtml).join(""));
    $("#empty").hidden = ui.order.length > 0;
    updateCounts();
}

function updateRow(row) {
    ui.rows.set(row.id, row);
    const li = $(`#rows .r[data-id="${row.id}"]`);
    if (li) {
        if (ui.filter !== "all" && rowBucket(row) !== ui.filter) li.remove();
        else li.outerHTML = rowHtml(row);
    }
    updateCounts();
    if (ui.selected === row.id && !$("#sheet").hidden) selectRow(row.id);
}

function updateCounts() {
    const counts = { all: ui.order.length, ready: 0, fix: 0, done: 0 };
    for (const id of ui.order) counts[rowBucket(ui.rows.get(id))] += 1;
    for (const key of Object.keys(counts)) $(`#count-${key}`).textContent = counts[key];
}

async function selectRow(id) {
    ui.selected = id;
    $$("#rows .r").forEach((li) => li.classList.toggle("is-sel", Number(li.dataset.id) === id));
    const d = parse(await call("detail", id));
    if (!d.row) return;
    ui.sheetPath = d.path;
    $("#sheet-title").textContent = d.row.title;
    const tags = [d.row.category || "sans catégorie", d.row.private ? "privé" : "public", d.row.size, d.row.manual ? "corrigé à la main" : ""].filter(Boolean);
    $("#sheet-body").innerHTML = `
        ${d.error ? `<div class="err">${esc(d.error)}</div>` : ""}
        ${["sent", "failed", "refused", "blocked", "own_duplicate"].includes(d.row.status) ? `<div class="${d.row.status !== "sent" ? "err" : "pill"}">${esc(d.row.warning)}</div>` : ""}
        <div class="tag-line">${tags.map((t) => `<span class="pill">${esc(t)}</span>`).join("")}</div>
        ${d.lines.length ? `<ul>${d.lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>` : ""}
        ${d.row.editable ? `<button type="button" class="btn btn--ghost" id="sheet-content">Voir les ${d.row.files} fichiers du torrent</button>` : ""}
        <div><div class="field__label" style="margin-bottom:6px">Description envoyée</div><pre>${esc(d.description)}</pre></div>
        ${d.info_hash ? `<div class="hash">info_hash ${esc(d.info_hash)}</div>` : ""}
        <div class="hash">${esc(d.path)}</div>`;
    $("#sheet-edit").hidden = !d.row.editable;
    if ($("#sheet-content")) $("#sheet-content").onclick = () => torrentContentsModal([id]);
    $("#sheet").hidden = false;
}

function closeSheet() {
    $("#sheet").hidden = true;
    ui.selected = null;
    $$("#rows .r.is-sel").forEach((li) => li.classList.remove("is-sel"));
}

/* ------------------------------------------------------------- Correction */

const nfoAudioSuggestions = new Map();

async function editRow(id, question = "") {
    const data = parse(await call("editor", id));
    if (data.error) { alertModal("Correction impossible", data.error); return; }
    const guided = ui.screen === "guide";
    const state = { category: data.categories.find((c) => c.id === data.category_id)?.slug || "", chosen: new Set(data.chosen) };
    const catOptions = [`<option value="">Choisir une catégorie…</option>`]
        .concat(data.categories.map((c) => `<option value="${esc(c.slug)}"${c.slug === state.category ? " selected" : ""}>${esc(c.label)}</option>`)).join("");
    const m = modal({
        wide: true,
        title: question || `Corriger « ${data.file} »`,
        body: `${data.connected ? "" : `<p class="notice notice--warn" style="margin:0">Connectez-vous pour voir les catégories et attributs réels du site.</p>`}
            <label class="field"><span class="field__label">Titre</span><input class="input" id="e-title" value="${esc(data.title)}"></label>
            <label class="field"><span class="field__label">Catégorie</span><select class="input" id="e-cat">${catOptions}</select></label>
            <div class="groups" id="e-groups"></div>
            ${S.tmdb_mode !== "off" ? `<button type="button" class="link" id="e-tmdb-search">Choisir la fiche TMDB</button>` : ""}
            ${guided && S.tmdb_mode !== "off" ? `<details id="e-tmdb-details">
                <summary>Choisir la fiche TMDB (facultatif)</summary>
                <label class="field"><span class="field__label">Identifiant numérique de la fiche TMDB</span>
                    <input class="input" id="e-tmdb" inputmode="numeric" value="${esc(data.tmdb_id || "")}">
                </label></details>` : ""}
            ${guided && data.season ? '<label class="check"><input type="checkbox" id="e-share-season"><span>Réutiliser la fiche et la langue choisies pour les épisodes de cette saison qui en ont besoin</span></label>' : ""}
            <label class="field"><span class="field__label">Description (laissez-la telle quelle pour garder l'automatique)</span><textarea class="input" id="e-desc">${esc(data.description)}</textarea></label>
            <label class="check"><input type="checkbox" id="e-rule"><span>Appliquer ces attributs à l'avenir aux titres contenant :</span></label>
            <input class="input" id="e-rule-text" placeholder="ex. MULTi.1080p" disabled>
            <p class="form-error" id="e-error" hidden></p>`,
        actions: [
            ...(data.has_manual ? [["Revenir à l'automatique", () => { send("resetEdit", id); }, "ghost left"]] : []),
            ["Annuler"],
            ["Enregistrer", async () => {
                const tokens = [];
                const cat = data.categories.find((c) => c.slug === $("#e-cat", m).value);
                for (const group of cat?.groups || []) for (const v of group.values) if (state.chosen.has(v.id)) tokens.push(`${group.slug}:${v.slug}`);
                const payload = {
                    title: $("#e-title").value, category: $("#e-cat").value, tokens,
                    description: $("#e-desc").value, rule: $("#e-rule").checked ? $("#e-rule-text").value : "",
                    tmdb_id: ["series", "films"].includes(cat?.slug) ? $("#e-tmdb", m)?.value : undefined,
                    share_season: $("#e-share-season", m)?.checked,
                };
                const error = await call("applyEdit", id, JSON.stringify(payload));
                if (error) { const box = $("#e-error", m); box.textContent = error; box.hidden = false; return false; }
                toast("Correction enregistrée.", "ok");
                return true;
            }, "primary"],
        ],
    });
    m.dataset.editRow = String(id);
    const tmdbSearch = $("#e-tmdb-search", m);
    if (tmdbSearch) tmdbSearch.onclick = () => chooseGuideTmdb(id);
    let audioEdited = false;
    const audioGroup = (group) => group.slug === 'langue-audio' || group.label === 'Langue audio';
    const renderGroups = () => {
        const cat = data.categories.find((c) => c.slug === $("#e-cat").value);
        const host = $("#e-groups", m);
        if (!cat || !cat.groups.length) { host.innerHTML = `<p style="margin:0">Aucun attribut pour cette catégorie.</p>`; return; }
        host.innerHTML = cat.groups.map((g, gi) => `<div><div class="group__label">${esc(g.label)}${g.required ? " <i>obligatoire</i>" : ""}${g.multiple ? "" : " <small style='color:var(--faint)'>(un seul choix)</small>"}</div>
            <div class="chips">${g.values.map((v) => `<button type="button" class="chip${state.chosen.has(v.id) ? " is-on" : ""}" data-g="${gi}" data-v="${v.id}">${esc(v.name)}</button>`).join("")}</div></div>`).join("");
        const groupIndex = cat.groups.findIndex(audioGroup);
        if (ui.screen === "guide" && groupIndex >= 0) {
            const group = cat.groups[groupIndex];
            const existing = ui.rows.get(id)?.existing_nfo;
            const live = nfoAudioSuggestions.get(id);
            const suggestion = live?.audio ? live : existing?.audio ? existing : null;
            const value = suggestion && group.values.find((v) =>
                v.name.toLowerCase() === suggestion.audio.toLowerCase());
            const notice = document.createElement("div");
            notice.innerHTML = suggestion
                ? `<p>Audio de « ${esc(suggestion.episode)} » · <strong>${esc(suggestion.audio)}</strong></p>
                   ${value && !state.chosen.has(value.id) ? '<button type="button" class="btn btn--ghost btn--sm">Utiliser pour ce torrent</button>' : ""}`
                : `${existing?.episode ? '<p>Un NFO existe déjà. Il ne permet pas de proposer une langue avec certitude.</p>' : ''}
                   <button type="button" class="btn btn--ghost btn--sm">Créer un rapport NFO (facultatif)</button>`;
            host.children[groupIndex].append(notice);
            const button = $("button", notice);
            if (button) button.onclick = () => {
                if (!suggestion) {
                    nfoModal({ source: ui.rows.get(id)?.nfo_source || "" });
                    return;
                }
                for (const option of group.values) state.chosen.delete(option.id);
                state.chosen.add(value.id);
                audioEdited = true;
                renderGroups();
            };
        }
        const subtitleIndex = cat.groups.findIndex((group) => group.slug === "sous-titres" || group.label === "Sous-titres");
        const liveTracks = nfoAudioSuggestions.get(id);
        const existingTracks = ui.rows.get(id)?.existing_nfo;
        const tracks = liveTracks?.subtitles?.length ? liveTracks : existingTracks;
        if (ui.screen === "guide" && subtitleIndex >= 0 && tracks?.subtitles?.length) {
            const note = document.createElement("p");
            note.textContent = `Sous-titres de « ${tracks.episode} » · ${tracks.subtitles.join(", ")}`;
            host.children[subtitleIndex].append(note);
        }
        $$(".chip", host).forEach((chip) => chip.addEventListener("click", () => {
            const g = cat.groups[Number(chip.dataset.g)], v = Number(chip.dataset.v);
            if (audioGroup(g)) audioEdited = true;
            if (state.chosen.has(v)) state.chosen.delete(v);
            else {
                if (!g.multiple) g.values.forEach((x) => state.chosen.delete(x.id));
                state.chosen.add(v);
            }
            renderGroups();
        }));
    };
    const preselectTrackSuggestions = () => {
        if (ui.screen !== "guide") return;
        const cat = data.categories.find((entry) => entry.slug === $("#e-cat", m).value);
        const live = nfoAudioSuggestions.get(id);
        const current = ui.rows.get(id);
        const existing = current?.existing_nfo;
        const audio = live?.audio || existing?.audio;
        const subtitles = live?.subtitles?.length ? live.subtitles : existing?.subtitles;
        const suggestions = [
            [cat?.groups.find(audioGroup), audio ? [audio] : []],
            [cat?.groups.find((group) => group.slug === "sous-titres" || group.label === "Sous-titres"), subtitles || []],
        ];
        for (const [slug, label] of [["codec-video", "Codec vidéo"], ["codec-audio", "Codec audio"]]) {
            const group = cat?.groups.find((entry) => entry.slug === slug || entry.label === label);
            suggestions.push([group, live?.[slug]?.length ? live[slug] : existing?.[slug] || []]);
        }
        for (const [group, labels] of suggestions) {
            if (!group || (audioGroup(group) && audioEdited)) continue;
            const values = group.values.filter((option) => labels.some((label) => option.name.toLowerCase() === label.toLowerCase()));
            const selected = group.values.filter((value) => state.chosen.has(value.id));
            if (selected.length) {
                const replaceAutoVo = audioGroup(group) && !current?.manual
                    && selected.length === 1 && selected[0].name.toLowerCase() === "vo"
                    && /(?:^|, )VO \(auto(?:[,)]|$)/i.test(current?.attrs || "")
                    && values.length === 1 && values[0].name.toLowerCase() === "multi";
                if (!replaceAutoVo) continue;
                state.chosen.delete(selected[0].id);
            }
            if (group.multiple || values.length === 1) for (const value of values) state.chosen.add(value.id);
        }
    };
    m.addEventListener("nfo-audio", () => {
        preselectTrackSuggestions();
        renderGroups();
    });
    preselectTrackSuggestions();
    $("#e-cat", m).addEventListener("change", renderGroups);
    $("#e-rule", m).addEventListener("change", () => { $("#e-rule-text", m).disabled = !$("#e-rule", m).checked; });
    renderGroups();
    if (question === "Choisir la langue audio") {
        $("#e-groups .group__label", m)?.parentElement.scrollIntoView({ block: "nearest" });
        const category = data.categories.find((entry) => entry.slug === state.category);
        const index = category?.groups.findIndex(audioGroup);
        $("#e-groups", m).children[index]?.querySelector("button")?.focus();
    }
}

function tmdbIdentifier(value, type) {
    const text = value.trim();
    if (/^[1-9][0-9]{0,9}$/.test(text)) return text;
    const match = /^https:\/\/(?:www\.)?themoviedb\.org\/(movie|tv)\/([1-9][0-9]{0,9})(?=$|[-/?#])/i.exec(text);
    return match?.[1].toLowerCase() === type ? match[2] : "";
}

async function chooseGuideTmdb(id) {
    const data = parse(await call("editor", id));
    const category = data.categories?.find((entry) => entry.id === data.category_id);
    if (!category || !["films", "series"].includes(category.slug)) {
        return alertModal("Fiche TMDB indisponible", data.error || "Choisissez d’abord la catégorie Films ou Séries.");
    }
    const type = category.slug === "series" ? "tv" : "movie";
    const panel = modal({
        title: "Choisir la fiche TMDB",
        body: `<p>${esc(data.file)}</p>
            <label class="field"><span class="field__label">Titre à rechercher</span>
                <input class="input" id="tmdb-query" value="${esc(data.tmdb_query || data.title || "")}">
            </label>
            <button type="button" class="btn btn--ghost" id="tmdb-search">Rechercher sur TMDB</button>
            <p id="tmdb-search-status" role="status"></p><div id="tmdb-search-results"></div>
            <label class="field"><span class="field__label">Lien ou identifiant TMDB</span>
                <input class="input" id="tmdb-reference" value="${esc(data.tmdb_id || "")}">
            </label><p class="form-error" id="tmdb-reference-error" hidden></p>`,
        actions: [["Annuler"], ["Enregistrer la fiche", async () => {
            const input = $("#tmdb-reference", panel);
            const error = $("#tmdb-reference-error", panel);
            const tmdbId = tmdbIdentifier(input.value, type);
            if (!tmdbId) {
                error.textContent = category.slug === "series" ? "Saisis le lien d’une série TMDB ou son identifiant."
                    : "Saisis le lien d’un film TMDB ou son identifiant.";
                error.hidden = false;
                input.focus();
                return false;
            }
            const chosen = new Set(data.chosen);
            const tokens = category.groups.flatMap((group) => group.values
                .filter((value) => chosen.has(value.id)).map((value) => `${group.slug}:${value.slug}`));
            const button = $(".btn--primary", panel);
            button.disabled = true;
            const message = await call("applyEdit", id, JSON.stringify({category: category.slug, tokens, tmdb_id: tmdbId}));
            if (!message) return true;
            button.disabled = false;
            error.textContent = message;
            error.hidden = false;
            return false;
        }, "primary"]],
    });
    const query = $("#tmdb-query", panel);
    const searchButton = $("#tmdb-search", panel);
    const status = $("#tmdb-search-status", panel);
    const results = $("#tmdb-search-results", panel);
    const search = async () => {
        if (searchButton.disabled || !query.value.trim()) return;
        searchButton.disabled = true;
        status.textContent = "Recherche en cours…";
        results.replaceChildren();
        const requestId = ++nextDirectoryRequest;
        const response = await new Promise((resolve) => {
            pendingContents.set(requestId, resolve);
            send("searchGuideTmdb", requestId, id, query.value);
        });
        if (!panel.isConnected) return;
        searchButton.disabled = false;
        status.textContent = response.error || (response.results?.length ? "Choisis la bonne fiche." : "Aucune fiche trouvée.");
        for (const match of response.results || []) {
            const button = document.createElement("button");
            button.type = "button";
            button.className = "btn btn--ghost";
            button.textContent = [match.title, match.year, match.original !== match.title ? match.original : ""].filter(Boolean).join(" · ");
            button.onclick = () => {
                $("#tmdb-reference", panel).value = String(match.id);
                status.textContent = `Fiche sélectionnée · ${button.textContent}`;
            };
            results.append(button);
        }
    };
    searchButton.onclick = search;
    query.onkeydown = (event) => {
        if (event.key === "Enter") { event.preventDefault(); search(); }
    };
    search();
}

/* ------------------------------------------------------------- Publication */

function existingVersionsHtml(versions, row = {}) {
    if (!Array.isArray(versions)) return "";
    const place = row.place || {};
    const occupied = versions.filter(version => ["active", "pending"].includes(version.status));
    const axis = (group) => {
        const labels = new Map((place[group] || []).map(value => [value, value]));
        for (const version of occupied) {
            (version.attributes?.[group] || []).forEach((value, i) => {
                labels.set(value, version.labels?.[group]?.[i] || value);
            });
        }
        return [...labels];
    };
    const resolutions = axis("resolution");
    const sources = axis("source");
    const conflict = row.place_taken;
    return `<section class="field">
        <strong>Grille des places</strong>
        ${conflict ? `<p class="warn" role="status">Place prise : ${esc(conflict.title)} (fiche n° ${esc(String(conflict.id))})</p>` : ""}
        ${resolutions.length && sources.length ? `<div class="place-grid"><table>
            <thead><tr><th scope="col">Résolution</th>${sources.map(([, label]) => `<th scope="col">${esc(label)}</th>`).join("")}</tr></thead>
            <tbody>${resolutions.map(([resolution, label]) => `<tr><th scope="row">${esc(label)}</th>${sources.map(([source]) => {
                const entries = occupied.filter(v => v.attributes?.resolution?.includes(resolution) && v.attributes?.source?.includes(source));
                const selected = place.resolution?.includes(resolution) && place.source?.includes(source);
                return `<td class="${selected ? conflict ? "place-grid__selected place-grid__taken" : "place-grid__selected" : ""}">
                    ${selected ? "<strong>Votre place</strong>" : ""}
                    ${entries.length ? entries.map(v => `<div>${esc(v.labels?.["langue-audio"]?.join(", ") || v.attributes?.["langue-audio"]?.join(", ") || "Langue inconnue")}
                        · ${humanSize(Number(v.size_bytes) || 0)} · ${Number(v.seeders) || 0} seeder(s)
                        ${v.status === "pending" ? " · En attente" : ""}</div>`).join("") : "Libre"}
                </td>`;
            }).join("")}</tr>`).join("")}</tbody>
        </table></div>` : "<p>Renseignez la résolution et la source pour situer cette version.</p>"}
    </section>`;
}

const requestFulfilment = "La demande sera remplie et la prime versée quand votre torrent sera mis en ligne par le staff.";

async function loadPublicationRequests() {
    const data = parse(await call("publicationRequests"));
    return Array.isArray(data) ? data : [];
}

function requestSelect(id, requests, item = {}, selected = undefined) {
    if (!requests.length) return "";
    const value = requestChoice(item, requests, selected);
    return `<label class="field"><span class="field__label">Répondre à une demande</span>
        <select class="input" id="${id}"><option value="0">Aucune</option>
        ${requests.map((entry) => `<option value="${entry.id}"${entry.id === value ? " selected" : ""}>${esc([
            entry.title + (entry.year ? ` (${entry.year})` : ""), entry.resolution,
            `prime ${entry.bounty || 0} pts`,
        ].filter(Boolean).join(" · "))}</option>`).join("")}</select></label>`;
}

function requestChoice(item, requests, selected) {
    if (selected !== undefined) return selected;
    const match = item.tmdb_id && requests.find((entry) =>
        String(entry.tmdb_id) === String(item.tmdb_id) && entry.tmdb_type === item.tmdb_type);
    return match?.id ?? 0;
}

async function offerRequestRetry(closed) {
    const item = closed[0];
    if (!item) return;
    const requests = (await loadPublicationRequests()).filter((entry) => entry.id !== item.request_id);
    const dialog = modal({
        title: "La demande choisie n’est plus ouverte",
        body: `<p>${esc(item.file)}. La saisie du dépôt a été conservée.</p>${requestSelect("retry-request", requests)}`,
        actions: [["Fermer"], [requests.length ? "Renvoyer avec ce choix" : "Renvoyer sans demande", async () => {
            const button = $(".btn--primary", dialog);
            button.disabled = true;
            const error = await call("retryPublicationRequest", item.id, Number($("#retry-request", dialog)?.value || 0));
            if (!error) return true;
            button.disabled = false;
            alertModal("Publication impossible", error);
            return false;
        }, "primary"]],
    });
}

async function publish() {
    const p = parse(await call("publishPrepare"));
    if (p.error && ui.screen === "guide") return guideError("Publication impossible", p.error);
    if (p.error) { alertModal("Publication impossible pour l'instant", p.error); return; }
    if (!Number.isInteger(p.to_send)) {
        alertModal("Aperçu indisponible", "L’application n’a pas pu préparer l’aperçu de publication. Consultez le journal.");
        return;
    }
    if (!p.to_send && !p.drafts.length) {
        alertModal("Rien à publier", "Aucun fichier valide à publier" + (p.already ? ` (${p.already} déjà traité(s) d'après state.json).` : "."));
        return;
    }
    const facts = [
        ui.screen === "guide"
            ? "Le dépôt attend la confirmation du seed. Selon les droits du compte, Veldra le met en ligne automatiquement ou le transmet au staff."
            : "Si une validation est requise, Veldra attend de voir votre client partager le torrent.",
        p.already ? `${p.already} fichier(s) déjà publié(s) seront ignorés.` : "",
        p.blocked ? `${p.blocked} fichier(s) à corriger ne seront pas envoyés.` : "",
        p.tmdb_site ? `Fiches TMDB cherchées par le site : un peu plus long.` : "",
        `Durée estimée : ${p.minutes || "moins d'une"} minute(s).`,
    ].filter(Boolean);
    const requests = await loadPublicationRequests();
    const m = modal({
        wide: true,
        title: `Publier ${p.to_send} torrent${p.to_send > 1 ? "s" : ""} ?`,
        body: `<p>Sur <strong>${esc(hostOf(p.site))}</strong>${p.username ? `, avec le compte <strong>${esc(p.username)}</strong>` : ""}.</p>
            <ul class="facts">${facts.map((f) => `<li>${esc(f)}</li>`).join("")}
            ${p.seed_checked ? "" : `<li class="warn">Vérification des fichiers désactivée. Vous pouvez choisir le dossier parent dans les réglages de l’analyse.</li>`}</ul>
            ${ui.screen === "guide" ? "" : `<label class="check">
                <input type="checkbox" id="publish-pending">
                <span>Déposer en attente <em>Le torrent reste hors du catalogue jusqu’à la confirmation du seed et à la validation.</em></span>
            </label>`}
            <button type="button" class="btn btn--ghost" id="publish-content">Vérifier les fichiers inclus avant publication</button>
            ${p.drafts.map((draft) => `
                <div class="field">
                    ${existingVersionsHtml(draft.existing_versions, draft)}
                    ${draft.place_taken ? `<label class="check"><input type="checkbox" disabled> Envoyer cette version</label><button type="button" class="link" data-place-edit="${draft.id}">Modifier les attributs</button>` : ""}
                    ${S.tmdb_mode !== "off" && ["films", "series"].includes(draft.category) ? `<button type="button" class="link" data-place-tmdb="${draft.id}">Choisir la fiche TMDB</button>` : ""}
                    ${draft.category ? `<span class="field__help">Catégorie · ${esc(draft.category)}</span>` : ""}
                    ${requestSelect(`publish-request-${draft.id}`, requests, draft)}
                    <label class="field__label" for="publish-title-${draft.id}">Titre sur Veldra · ${esc(draft.file)}</label>
                    <div class="inline-pick">
                        <input class="input" id="publish-title-${draft.id}" data-title-id="${draft.id}" value="${esc(ui.screen === "guide" ? draft.original_title ?? draft.title : draft.title)}" maxlength="255" spellcheck="false">
                        ${draft.suggested ? `<button type="button" class="btn btn--ghost btn--sm" data-suggest-id="${draft.id}">Proposer le titre Veldra</button>` : ""}
                    </div>
                    <label class="field__label" for="publish-desc-${draft.id}">Description sur Veldra</label>
                    <textarea class="input" id="publish-desc-${draft.id}" rows="5" maxlength="${p.description_max}" placeholder="Description complétée par le site si TMDB est activé">${esc(draft.description)}</textarea>
                    ${ui.screen === "guide" ? `
                        <label class="field__label" for="publish-note-${draft.id}">Complément de description (facultatif)</label>
                        <textarea class="input" id="publish-note-${draft.id}" rows="3" maxlength="${p.description_max}" placeholder="Ex. Certains épisodes sont au format MP4, les autres en MKV.">${esc(draft.description_note || "")}</textarea>
                        <p class="field__help">Cette note est ajoutée sous la description.</p>
                    ` : ""}
                    ${draft.report_inserted ? '<p class="field__help">Rapport technique inséré automatiquement.</p>' : ''}
                    ${draft.report_warning ? `<p class="field__help">${esc(draft.report_warning)}</p>` : ''}
                    ${!draft.has_nfo ? `<button type="button" class="btn btn--ghost btn--sm" data-report-id="${draft.id}" data-generate="true">Générer le rapport technique</button>` : ""}
                    <button type="button" class="btn btn--ghost btn--sm" data-report-id="${draft.id}">${draft.has_nfo ? "Insérer le rapport détecté" : "Importer un rapport technique…"}</button>
                </div>`).join("")}
            <p class="form-error" id="publish-error" hidden></p>`,
        actions: [["Annuler"], [`Publier ${p.to_send} torrent${p.to_send > 1 ? "s" : ""}`, async () => {
            const button = $(".btn--primary", m);
            button.disabled = true;
            const drafts = Object.fromEntries($("[data-title-id]", m).filter(input => !p.drafts.find(draft => String(draft.id) === input.dataset.titleId)?.place_taken).map((input) => {
                const id = input.dataset.titleId;
                return [id, {
                    title: input.value,
                    description: $(`#publish-desc-${id}`, m).value,
                    description_note: $(`#publish-note-${id}`, m)?.value,
                    force_pending: ui.screen === "guide" || Boolean($("#publish-pending", m)?.checked),
                    generated_report: m._generatedReports?.[id] || "",
                    request_id: Number($(`#publish-request-${id}`, m)?.value || 0),
                }];
            }));
            const error = await call("publishStart", JSON.stringify(drafts));
            if (!error) return true;
            const box = $("#publish-error", m);
            box.textContent = error;
            box.hidden = false;
            button.disabled = false;
            return false;
        }, "primary"]],
    });
    if (!p.to_send) $(".btn--primary", m).disabled = true;
    $("[data-place-edit]", m).forEach(button => { button.onclick = () => { closeModal(m); editRow(Number(button.dataset.placeEdit)); }; });
    $("[data-place-tmdb]", m).forEach(button => { button.onclick = () => { closeModal(m); chooseGuideTmdb(Number(button.dataset.placeTmdb)); }; });
    $("#publish-content", m).onclick = () => torrentContentsModal(p.drafts.map(d => d.id));
    $$("[data-suggest-id]", m).forEach((button) => {
        button.onclick = () => {
            const draft = p.drafts.find((entry) => String(entry.id) === button.dataset.suggestId);
            const input = $(`#publish-title-${draft.id}`, m);
            input.value = draft.suggested;
            input.focus();
        };
    });
    const reportButtons = $$("[data-report-id]", m);
    reportButtons.forEach((button) => {
        button.onclick = async () => {
            const id = Number(button.dataset.reportId);
            const box = $("#publish-error", m);
            const submit = $(".btn--primary", m);
            reportButtons.forEach(control => { control.disabled = true; });
            submit.disabled = true;
            box.hidden = true;
            try {
                const generated = button.dataset.generate === "true";
                const result = generated ? await new Promise(resolve => {
                    const requestId = ++nextDirectoryRequest;
                    pendingContents.set(requestId, resolve);
                    send("generateTechnicalReport", requestId, id);
                }) : parse(await call("publishTechnicalReport", id));
                if (result.error) { box.textContent = result.error; box.hidden = false; return; }
                if (!result.report || !m.isConnected) return;
                if (generated) {
                    (m._generatedReports ||= {})[id] = result.report;
                    button.textContent = "Rapport généré";
                    toast("Le rapport sera joint à la fiche technique.", "ok");
                    return;
                }
                const editor = $(`#publish-desc-${id}`, m);
                const heading = "## Données techniques";
                const block = result.report.startsWith(heading) ? result.report : heading + "\n" + result.report;
                let description = editor.value.trim() || result.intro;
                if (description.includes(block)) return;
                description = [description, block].filter(Boolean).join("\n\n");
                if (description.length > p.description_max) {
                    box.textContent = "Le rapport dépasse la longueur maximale de la description.";
                    box.hidden = false;
                    return;
                }
                editor.value = description;
                editor.focus();
            } finally {
                reportButtons.forEach(control => { control.disabled = false; });
                submit.disabled = false;
            }
        };
    });
}

/* ------------------------------------------------------------ Réglages analyse */

async function optionsModal() {
    const seeds = Object.entries(S.seed_modes).map(([k, v]) => `<option value="${k}"${k === S.seed_mode ? " selected" : ""}>${esc(v)}</option>`).join("");
    const tmdb = Object.entries(S.tmdb_modes).map(([k, v]) => `<option value="${k}"${k === S.tmdb_mode ? " selected" : ""}>${esc(v)}</option>`).join("");
    const vis = Object.entries(S.visibilities).map(([k, v]) => `<option value="${k}"${k === S.visibility ? " selected" : ""}>${esc(v)}</option>`).join("");
    const cats = `<option value="">Automatique (règles)</option>` + (S.categories || []).map((c) => `<option value="${esc(c.slug)}"${c.slug === S.category ? " selected" : ""}>${esc(c.label)}</option>`).join("");
    const suggestion = !S.data_dir && S.suggested_data_dir
        ? `<button type="button" class="link" id="o-suggest">Utiliser ${esc(S.suggested_data_dir)} (dossier de votre client torrent)</button>` : "";
    const m = modal({
        wide: true,
        title: "Réglages de l'analyse",
        body: `
        <label class="field"><span class="field__label">Dossier des données (celui où votre client torrent a les fichiers)</span>
            <span class="inline-pick"><input class="input" id="o-data" value="${esc(S.data_dir_manual ? S.data_dir : S.folder || S.data_dir)}" spellcheck="false"><button type="button" class="btn btn--ghost btn--sm" id="o-data-pick">Choisir…</button><button type="button" class="btn btn--ghost btn--sm" id="o-data-remote">${icon("server")}Seedbox…</button></span>
            <span class="field__help">Sert à vérifier que vous partagez bien chaque torrent avant de le publier. ${suggestion}</span></label>
        <label class="check"><input type="checkbox" id="o-data-manual"${S.data_dir_manual ? " checked" : ""}><span>Utiliser un dossier des données différent</span></label>
        <div class="grid2">
            <label class="field"><span class="field__label">Vérification du seed</span><select class="input" id="o-seed">${seeds}</select></label>
            <label class="field"><span class="field__label">Type de torrents</span><select class="input" id="o-vis">${vis}</select></label>
        </div>
        <div class="grid2">
            <label class="field"><span class="field__label">Catégorie</span><select class="input" id="o-cat">${cats}</select></label>
            <label class="field"><span class="field__label">Nombre maximum de fichiers (0 = tous)</span><input class="input" id="o-limit" type="number" min="0" step="100" value="${Number(S.limit) || 0}"></label>
        </div>
        ${ui.screen === "guide" ? "" : `<label class="field"><span class="field__label">Découpage des packs de séries</span><select class="input" id="o-pack">${Object.entries(S.pack_kinds || {}).map(([k, v]) => `<option value="${esc(k)}"${k === (S.pack_kind || "") ? " selected" : ""}>${esc(v)}</option>`).join("")}</select>
            <span class="field__help">Automatique : épisode, saison ou intégrale d'après le contenu du torrent, confirmé par TMDB quand c'est possible.</span></label>`}
        <label class="field"><span class="field__label">Fiches TMDB (affiche, résumé)</span><select class="input" id="o-tmdb">${tmdb}</select>
            <span class="field__help" id="o-tmdb-help"></span></label>
        <div id="o-tmdb-key" hidden>
            <label class="field"><span class="field__label">Ma clé TMDB</span><input class="input" id="o-key" type="password" placeholder="${S.has_tmdb_key ? "Clé mémorisée" : "Collez votre clé"}" spellcheck="false"></label>
            <label class="check" style="margin-top:10px"><input type="checkbox" id="o-key-remember"${S.tmdb_remember ? " checked" : ""}><span>Mémoriser la clé <em>(${esc(S.storage)})</em></span></label>
        </div>
        <label class="field"><span class="field__label">Fichier CSV de réglages (facultatif : titre, catégorie, description, attributs)</span>
            <span class="inline-pick"><input class="input" id="o-csv" value="${esc(S.csv)}" spellcheck="false"><button type="button" class="btn btn--ghost btn--sm" id="o-csv-pick">Choisir…</button></span></label>
        <div class="toggle-row"><div><b>Inclure les sous-dossiers</b><small>Cherche aussi les .torrent rangés plus bas.</small></div>
            <label class="switch"><input type="checkbox" id="o-rec"${S.recursive ? " checked" : ""}><i></i></label></div>`,
        actions: [["Annuler"], ["Enregistrer", () => {
            const values = {
                data_dir: $("#o-data-manual").checked ? $("#o-data").value.trim() : S.folder,
                data_dir_manual: $("#o-data-manual").checked, seed_mode: $("#o-seed").value, visibility: $("#o-vis").value,
                tmdb_mode: $("#o-tmdb").value, csv: $("#o-csv").value.trim(), recursive: $("#o-rec").checked,
                limit: Math.max(0, parseInt($("#o-limit").value, 10) || 0),
                ...($("#o-pack") ? { pack_kind: $("#o-pack").value } : {}),
            };
            for (const [k, v] of Object.entries(values)) setPref(k, v);
            S.category = $("#o-cat").value;
            S.tmdb_remember = $("#o-key-remember").checked;
            S.tmdb_key_input = $("#o-key").value.trim();
            toast("Réglages enregistrés. Ils servent à la prochaine analyse.", "ok");
        }, "primary"]],
    });
    const helps = { off: "Aucune fiche : description tirée du NFO ou du titre.", own: "Votre clé gratuite (themoviedb.org › Paramètres › API).", site: "Le site cherche la fiche avec sa propre clé. Plus lent : un appel par torrent." };
    const sync = () => { $("#o-tmdb-key", m).hidden = $("#o-tmdb", m).value !== "own"; $("#o-tmdb-help", m).textContent = helps[$("#o-tmdb", m).value] || ""; };
    $("#o-tmdb", m).addEventListener("change", sync);
    sync();
    $("#o-data", m).addEventListener("input", () => { $("#o-data-manual", m).checked = true; });
    $("#o-data-pick", m).onclick = async () => { const c = await call("pickFolder", "Dossier des données téléchargées", $("#o-data").value); if (c) { $("#o-data").value = c; $("#o-data-manual").checked = true; } };
    $("#o-data-remote", m).onclick = async () => { const c = await pickRemote("Seedbox : dossier des données à seeder", isRemote($("#o-data").value) ? $("#o-data").value : ""); if (c) { $("#o-data").value = c; $("#o-data-manual").checked = true; } };
    $("#o-csv-pick", m).onclick = async () => { const c = await call("pickFile", "CSV de réglages", "CSV (*.csv);;Tous les fichiers (*)"); if (c) $("#o-csv").value = c; };
    const sug = $("#o-suggest", m);
    if (sug) sug.onclick = () => { $("#o-data").value = S.suggested_data_dir; $("#o-data-manual").checked = true; sug.remove(); };
}

/* ------------------------------------------------------------- Création */

function createModal({ source = "", each = false, output = "", integral = false }) {
    if (ui.status.creating) { toast("Une création est déjà en cours.", "warn"); return; }
    const remote = isRemote(source);
    const sb = S.seedbox || {};
    const methods = [["local", "Sur ce PC"], ["audiobooks", "Livres audio en lot"], ["qbittorrent", "Sur la seedbox avec qBittorrent"], ["seedbox", "Sur la seedbox (SFTP)"], ["rutorrent", "Sur la seedbox avec ruTorrent"]];
    const m = modal({
        wide: true,
        title: "Créer des .torrent",
        body: `
        <div class="segmented" id="c-method">${methods.map(([k, l]) => `<button type="button" data-m="${k}">${esc(l)}</button>`).join("")}</div>
        <p class="field__help" id="c-method-help"></p>
        <div id="c-piece-row" hidden>
            <label class="field"><span class="field__label">Taille des pièces ruTorrent</span>
                <select class="input" id="c-piece-size">
                    <option value="auto">Auto</option>
                    <option value="8">8 Mio</option>
                    <option value="16">16 Mio</option>
                    <option value="32">32 Mio</option>
                </select>
            </label>
        </div>
        <label class="field"><span class="field__label">Contenu à partager</span>
            <span class="inline-pick"><input class="input" id="c-src" value="${esc(source || (remote ? "" : S.data_dir || ""))}" spellcheck="false">
            <button type="button" class="btn btn--ghost btn--sm" id="c-file">Fichier…</button><button type="button" class="btn btn--ghost btn--sm" id="c-dir">Dossier…</button></span></label>
        <label class="check" id="c-each-row"><input type="checkbox" id="c-each"${each ? " checked" : ""}><span>Un .torrent pour chaque fichier ou sous-dossier de ce dossier</span></label>
        <label class="check"><input type="checkbox" id="c-integral"${integral ? " checked" : ""}><span>Ce dossier contient une série intégrale (tous les épisodes)</span></label>
        <label class="field"><span class="field__label">Enregistrer les .torrent dans</span>
            <span class="inline-pick"><input class="input" id="c-out" value="${esc(output || (remote ? parentOf(source) : (isRemote(S.folder) ? "" : S.folder || "")))}" spellcheck="false"><button type="button" class="btn btn--ghost btn--sm" id="c-out-pick">Choisir…</button></span></label>
        <label class="check" id="c-private-row"><input type="checkbox" id="c-private" checked><span>Torrent privé (recommandé pour Veldra)</span></label>
        <div id="c-announce-row" hidden><label class="field"><span class="field__label">Adresse d'annonce (vous n'êtes pas connecté)</span><input class="input" id="c-announce" type="password" spellcheck="false" placeholder="https://…/announce"></label></div>
        <label class="field" id="c-client-source-row" hidden><span class="field__label">Chemin vu par qBittorrent (facultatif, pour Docker)</span><input class="input" id="c-client-source" spellcheck="false" placeholder="/downloads/Livre"></label>
        <p id="c-announce-note">${ui.connected ? "Adresse d'annonce : celle de votre compte (elle n'est jamais affichée)." : "Vous n'êtes pas connecté : le .torrent n'aura pas d'adresse d'annonce."}</p>
        <button type="button" class="btn btn--ghost" id="c-client-setup" hidden>Connecter le client maintenant</button>
        <div id="c-progress" hidden><div class="bigbar"><i id="c-bar"></i></div><p id="c-text" style="margin-top:8px"></p></div>`,
        actions: [["Fermer", () => { if (m._creating) { send("createCancel"); return false; } }], ["Aperçu avant création", () => { go(false); return false; }, "primary"]],
    });
    m.dataset.kind = "create";
    m._integral = integral;
    $("#c-integral", m).onchange = () => { m._integral = $("#c-integral", m).checked; if (m._integral) $("#c-each", m).checked = false; };
    $("#c-each", m).onchange = () => { if ($("#c-each", m).checked) { $("#c-integral", m).checked = false; m._integral = false; } };
    let method = remote ? "seedbox" : "local";
    const helps = () => ({
        local: "Les fichiers sont lus sur cet ordinateur.",
        audiobooks: "Sélectionnez la racine Audiobooks. Un torrent par dossier de livre, avec les chemins auteur et série conservés.",
        qbittorrent: (S.client?.type === "qbittorrent" && S.client?.configured)
            ? "Utilise votre connexion qBittorrent mémorisée et calcule le torrent sur la seedbox."
            : (S.client?.configured
                ? `Une connexion ${esc((S.client.types || {})[S.client.type] || S.client.type)} est mémorisée : ce mode a besoin de qBittorrent.`
                : "Mémorisez d'abord votre connexion qBittorrent, ci-dessous."),
        seedbox: sb.connected ? `Le .torrent est calculé en lisant les fichiers sur ${sb.label} : rien n'est téléchargé.` : "Connectez d'abord la seedbox (explorateur, à droite).",
        rutorrent: (S.client?.type === "rutorrent" && S.client?.configured)
            ? "ruTorrent calcule le .torrent sur la Seedbox pour un fichier ou un dossier."
            : (S.client?.configured
                ? `Une connexion ${esc((S.client.types || {})[S.client.type] || S.client.type)} est mémorisée : ce mode a besoin de ruTorrent.`
                : "Mémorisez d'abord votre connexion ruTorrent, ci-dessous."),
    });
    const sync = () => {
        $$("#c-method button", m).forEach((b) => b.classList.toggle("is-on", b.dataset.m === method));
        $("#c-method-help", m).textContent = helps()[method];
        const local = ["local", "audiobooks"].includes(method);
        $("#c-each-row", m).hidden = method !== "local";
        $("#c-client-source-row", m).hidden = method !== "qbittorrent";
        $("#c-piece-row", m).hidden = method !== "rutorrent";
        const c = S.client || {};
        $("#c-client-setup", m).hidden = !(["rutorrent", "qbittorrent"].includes(method) && (c.type !== method || !c.configured));
        $("#c-integral", m).closest("label").hidden = method === "audiobooks";
        $("#c-private-row", m).hidden = !local;
        $("#c-announce-row", m).hidden = local || ui.connected;
        $("#c-announce-note", m).hidden = !local && !ui.connected;
        if (!local && !isRemote($("#c-src", m).value)) $("#c-src", m).value = "";
        if (!local && !isRemote($("#c-out", m).value)) $("#c-out", m).value = "";
        if (local && isRemote($("#c-src", m).value)) $("#c-src", m).value = "";
        if (local && isRemote($("#c-out", m).value)) $("#c-out", m).value = "";
    };
    $$("#c-method button", m).forEach((b) => b.onclick = () => { method = b.dataset.m; sync(); });
    $("#c-client-setup", m).onclick = () => clientModal(undefined, method);
    m._sync = sync;
    sync();
    const go = async (withoutAnnounce) => {
        if (!["local", "audiobooks"].includes(method) && !sb.connected) { seedboxModal(); return; }

        // Sans connexion mémorisée, la création sur la seedbox échouerait sur
        // une alerte : autant ouvrir directement la fenêtre qui la règle.
        const c = S.client || {};

        if (["rutorrent", "qbittorrent"].includes(method) && (c.type !== method || !c.configured)) {
            m._needsClient = true;
            clientModal(undefined, method);
            return;
        }

        m._needsClient = false;
        const options = {
            method, source: $("#c-src").value.trim(), each: !m._integral && $("#c-each").checked, output: $("#c-out").value.trim(),
            client_source: $("#c-client-source", m).value.trim(),
            piece_size_mib: method === "rutorrent" ? $("#c-piece-size", m).value : "auto",
            private: $("#c-private").checked, without_announce: withoutAnnounce, announce: $("#c-announce").value.trim(),
        };
        if (ui.screen === "guide" && isRemote(options.source)) options.guided_scan = { ...scanOptions(), pack_kind: "", visibility: "all" };
        if (withoutAnnounce) { send("createStart", JSON.stringify(options)); return; }
        const button = $(".btn--primary", m);
        button.disabled = true;
        try {
            const inventory = await previewContent(options.source, method, options.each && method === "local");
            if (!m.isConnected) return;
            if (inventory.error) { alertModal("Aperçu impossible", inventory.error); return; }
            contentModal(inventory, "Vérifier le contenu avant création", [["Retour"], ["Confirmer la création", () => send("createStart", JSON.stringify(options)), "primary"]]);
        } finally { if (m.isConnected) button.disabled = false; }
    };
    m._go = go;
    $("#c-file", m).onclick = async () => {
        const c = ["local", "audiobooks"].includes(method) ? await call("pickFile", "Fichier à partager", "") : await pickRemote("Seedbox : fichier à partager", $("#c-src").value, true);
        if (c) $("#c-src").value = c;
    };
    $("#c-dir", m).onclick = async () => {
        const c = ["local", "audiobooks"].includes(method) ? await call("pickFolder", "Dossier à partager", $("#c-src").value) : await pickRemote("Seedbox : dossier à partager", $("#c-src").value);
        if (c) $("#c-src").value = c;
    };
    $("#c-out-pick", m).onclick = async () => {
        const c = ["local", "audiobooks"].includes(method) ? await call("pickFolder", "Dossier des .torrent", $("#c-out").value) : await pickRemote("Seedbox : où enregistrer le .torrent", $("#c-out").value || parentOf($("#c-src").value || sb.home));
        if (c) $("#c-out").value = c;
    };
}

/* ------------------------------------------------------------- Outils avancés */

function isRemote(path) { return typeof path === "string" && path.startsWith("sftp:/"); }
function displayPath(path) { return isRemote(path) ? `${S.seedbox?.label || "Seedbox"} : ${path.slice(5)}` : path; }

function applyTheme(theme, save = false) {
    S.theme = theme === "light" ? "light" : "dark";
    document.documentElement.dataset.theme = S.theme;
    const label = $("#menu-theme");
    if (label) label.textContent = S.theme === "light" ? "Thème sombre" : "Thème clair";
    if (save) setPref("theme", S.theme);
}

function refreshSeedbox(state) {
    if (state) S.seedbox = state;
    setFolder(S.folder);
    const label = $("#menu-seedbox");
    if (label) label.textContent = S.seedbox?.connected ? `Seedbox : ${S.seedbox.label}` : "Connecter une seedbox";
    renderPlaces();
    // L'écran guidé propose le dossier distant selon cet état : sans ce
    // redessin, on venait de connecter la seedbox et il ne restait que le
    // sélecteur de dossiers Windows.
    if (ui.screen === "guide") renderGuide();
}

function seedboxModal(onConnected, nas = false) {
    if (typeof onConnected !== "function") onConnected = null;
    const sb = nas ? {} : (S.seedbox || {});
    const m = modal({
        title: nas ? "Connexion SFTP au NAS" : "Connecter une seedbox",
        body: `<p style="margin-top:0">Renseignez l’accès SFTP (SSH) ${nas ? "de votre NAS" : "de votre seedbox"} pour parcourir ses dossiers et y créer des .torrent.</p>
        ${nas && S.seedbox?.connected ? "<p>Pour parcourir le serveur déjà connecté, cliquez sur « Utiliser la connexion actuelle ».</p>" : ""}
        <div class="grid2" style="grid-template-columns:1fr 110px">
            <label class="field"><span class="field__label">Serveur</span><input class="input" id="s-host" value="${esc(sb.host || "")}" placeholder="${nas ? "nas.exemple.local" : "seedbox.exemple.com"}" spellcheck="false"></label>
            <label class="field"><span class="field__label">Port</span><input class="input" id="s-port" type="number" min="1" max="65535" value="${Number(sb.port) || 22}"></label>
        </div>
        <div class="grid2">
            <label class="field"><span class="field__label">Identifiant</span><input class="input" id="s-user" value="${esc(sb.user || "")}" spellcheck="false"></label>
            <label class="field"><span class="field__label">Mot de passe</span><input class="input" id="s-pass" type="password" placeholder="${sb.has_password ? "Mot de passe mémorisé" : ""}"></label>
        </div>
        <label class="field"><span class="field__label">Empreinte du serveur (SHA256)</span><input class="input mono" id="s-fp" value="${esc(sb.fingerprint || "")}" placeholder="Remplie à la première connexion, après votre confirmation" spellcheck="false">
            <span class="field__help">${nas ? "Comparez cette empreinte avec celle de votre serveur SFTP." : "Elle garantit que vous parlez bien à votre seedbox. Comparez-la avec celle donnée par votre hébergeur."}</span></label>
        <label class="check"><input type="checkbox" id="s-remember"${sb.remember ? " checked" : ""}><span>Mémoriser cette connexion <em>${esc(S.storage)}</em></span></label>
        <label class="check"><input type="checkbox" id="s-auto"${sb.auto_connect ? " checked" : ""}${sb.remember ? "" : " disabled"}><span>${nas ? "Ouvrir cette connexion SFTP au démarrage" : "Connecter la Seedbox au démarrage"}</span></label>
        <p class="form-error" id="s-error" hidden></p>`,
        actions: [
            ...(sb.host ? [["Oublier", () => { send("seedboxForget"); }, "ghost left"]] : []),
            ...(nas && S.seedbox?.connected ? [["Utiliser la connexion actuelle", onConnected]] : []),
            ["Annuler"],
            ["Se connecter", () => { connect(); return false; }, "primary"],
        ],
    });
    m.dataset.kind = "seedbox";
    m._onConnected = onConnected;
    $("#s-remember", m).addEventListener("change", (event) => {
        $("#s-auto", m).disabled = !event.target.checked;
    });
    const connect = (fingerprint) => {
        $("#s-error", m).hidden = true;
        const btn = $(".btn--primary", m);
        btn.disabled = true;
        btn.innerHTML = `<span class="spinner"></span>Connexion…`;
        send("seedboxConnect", JSON.stringify({
            host: $("#s-host", m).value.trim(), port: Number($("#s-port", m).value) || 22, user: $("#s-user", m).value.trim(),
            password: $("#s-pass", m).value, fingerprint: fingerprint ?? $("#s-fp", m).value.trim(), remember: $("#s-remember", m).checked, auto_connect: $("#s-auto", m).checked,
        }));
    };
    m._connect = connect;
    $$("input", m).forEach((i) => i.addEventListener("keydown", (ev) => { if (ev.key === "Enter") connect(); }));
}

function seedboxEvent(e) {
    const m = $$("#modal-host .modal").find((x) => x.dataset.kind === "seedbox");
    const reset = () => { if (m) { const b = $(".btn--primary", m); b.disabled = false; b.textContent = "Se connecter"; } };
    if (e.state === "fingerprint") {
        reset();
        modal({
            title: "Première connexion à ce serveur",
            body: `<p>Empreinte présentée par <strong>${esc(e.values.host)}</strong> :</p><p class="mono fp">${esc(e.fingerprint)}</p>
                <p>Vérifiez qu'elle correspond à celle de votre hébergeur. Si oui, elle sera retenue : une empreinte différente bloquera la connexion avant l'envoi du mot de passe.</p>`,
            actions: [["Annuler"], ["Elle est correcte, se connecter", () => { if (m) { $("#s-fp", m).value = e.fingerprint; m._connect(e.fingerprint); } }, "primary"]],
        });
    } else if (e.state === "error") {
        reset();
        if (m) { const box = $("#s-error", m); box.textContent = e.message; box.hidden = false; }
        else if (e.automatic) toast(`Connexion automatique à la Seedbox impossible : ${e.message}`, "warn");
        else alertModal("Seedbox", e.message);
    } else if (e.state === "connected") {
        closeModal(m);
        refreshSeedbox(e.seedbox);
        toast(`${m?._onConnected ? "Connexion SFTP établie" : "Seedbox connectée"} : ${e.seedbox.label}.`, "ok");
        if (m?._onConnected && !e.automatic) m._onConnected();
        else if (!e.automatic || isRemote(ui.explorer.path)) openDir(e.seedbox.home);
    } else if (e.state === "disconnected" || e.state === "forgotten") {
        refreshSeedbox(e.seedbox);
        if (isRemote(ui.explorer.path)) openDir(S.explorer_local || "");
        if (e.state === "forgotten") toast("Connexion à la seedbox oubliée.", "ok");
    }
}

/* Petit explorateur distant pour choisir un dossier (ou un fichier) de la seedbox. */
function pickRemote(title, start, files = false) {
    const both = files === "both";
    return new Promise((resolve) => {
        if (!S.seedbox?.connected) { seedboxModal(); resolve(""); return; }
        let path = isRemote(start) ? start : S.seedbox.home;
        let chosen = "";
        const m = modal({
            wide: true,
            title,
            body: `<div class="rpick"><div class="rpick__bar"><button type="button" class="icon-btn" id="r-up" title="Dossier parent">${icon("up")}</button><select class="input rpick__path" id="r-location" aria-label="Naviguer vers un dossier parent"></select></div>
                <span class="rpick__path" id="r-path"></span>
                <ul class="rpick__list" id="r-list"></ul></div>`,
            actions: [["Annuler"], [files && !both ? "Choisir ce fichier" : "Choisir ce dossier", () => {
                if (btn.disabled) return false;
                resolve(both ? { path: chosen || path, file: Boolean(chosen) } : files ? chosen : path);
            }, "primary"]],
        });
        const btn = $(".btn--primary", m);
        const load = async (target) => {
            btn.disabled = true;
            const data = await listDirectory(target);
            if (!m.isConnected) return;
            path = data.path || target;
            chosen = "";
            $("#r-path", m).textContent = path.slice(5);
            const locations = $("#r-location", m);
            const crumbs = data.crumbs?.length ? data.crumbs : [{ path, label: path.slice(5) }];
            locations.innerHTML = crumbs.map((crumb) =>
                `<option value="${esc(crumb.path)}"${crumb.path === path ? " selected" : ""}>${esc(crumb.label)}</option>`).join("");
            locations.onchange = () => load(locations.value);
            btn.disabled = (files && !both) || Boolean(data.error);
            if (both) btn.textContent = "Choisir ce dossier";
            const entries = (data.entries || []).filter((x) => x.dir || files);
            $("#r-list", m).innerHTML = data.error ? `<li class="files__empty">${esc(data.error)}</li>` :
                entries.length ? entries.map((x, i) => `<li class="f f--${x.kind}" data-i="${i}">${icon(x.dir ? "folder" : x.kind)}<span>${esc(x.name)}</span><small>${x.dir ? "" : humanSize(x.size)}</small></li>`).join("")
                : `<li class="files__empty">${files ? "Dossier vide." : "Aucun sous-dossier."}</li>`;
            if (/seedbox d[ée]connect[ée]e/i.test(data.error || "")) {
                const reconnect = document.createElement("button");
                reconnect.type = "button";
                reconnect.className = "btn btn--ghost";
                reconnect.textContent = "Reconnecter la seedbox";
                reconnect.onclick = () => { resolve(""); closeModal(m); seedboxModal(); };
                $(".files__empty", m).append(document.createElement("br"), reconnect);
            }
            $$("#r-list .f", m).forEach((li) => {
                const x = entries[Number(li.dataset.i)];
                li.onclick = () => {
                    if (x.dir && files && !both) return;
                    $$("#r-list .f", m).forEach((o) => o.classList.toggle("is-sel", o === li));
                    if (x.dir) {
                        chosen = "";
                        path = x.path;
                        $("#r-path", m).textContent = path.slice(5);
                    } else {
                        chosen = x.path;
                        btn.disabled = false;
                    }
                    if (both) btn.textContent = chosen ? "Choisir ce fichier" : "Choisir ce dossier";
                };
                li.ondblclick = () => { if (x.dir) load(x.path); };
            });
            $("#r-up", m).disabled = !data.parent;
            $("#r-up", m).onclick = () => data.parent && load(data.parent);
        };
        $("[data-close]", m).addEventListener("click", () => resolve(""));
        $(".btn--ghost", m).addEventListener("click", () => resolve(""));
        load(path);
    });
}

function clientModal(onlyId, typeImpose, submittedIds, configureOnly = false, beforePublish = false) {
    if (ui.status.tool || ui.status.scanning || ui.status.publishing) { toast("Une opération est en cours : attendez sa fin.", "warn"); return; }
    const rows = submittedIds ? submittedIds.map((id) => ui.rows.get(id)).filter(Boolean) : [...ui.rows.values()];
    const ready = rows.filter((r) => r.status === "ok" || r.status === "sent").map((r) => r.id);
    const readable = rows.filter((r) => r.editable).map((r) => r.id);
    const selected = submittedIds ? null : onlyId ?? ui.selected;
    // Sans dossier analyse, la fenetre sert encore a memoriser la connexion :
    // creer un .torrent sur la seedbox l'exige avant tout envoi.
    const setup = configureOnly || !readable.length;
    const c = S.client || {};
    // Le type choisi ici doit être celui que l'on s'apprête à utiliser : une
    // adresse ruTorrent mémorisée sous « qBittorrent » n'est jamais retrouvée,
    // et la demande de connexion revient sans fin, sans rien expliquer.
    const typeVoulu = typeImpose || c.type || "qbittorrent";
    const types = Object.entries(c.types || {}).map(([k, v]) => `<option value="${k}"${k === typeVoulu ? " selected" : ""}>${esc(v)}</option>`).join("");
    const data = S.data_dir || "";
    const m = modal({
        wide: true,
        title: setup ? "Connexion au client BitTorrent" : beforePublish ? "Préparer le partage avant publication" : "Envoyer au client BitTorrent",
        body: `<p style="margin-top:0">${setup
            ? "Mémorisez ici l'accès à votre client (sur ce PC ou sur la seedbox). Il servira à envoyer les .torrent, et à les faire calculer par la seedbox."
            : submittedIds ? "Veldra ajoute les torrents au client, vérifie les données et démarre le partage lorsque les fichiers sont complets."
                : "Les .torrent sont ajoutés <strong>à l'arrêt</strong> dans votre client (sur ce PC ou sur la seedbox), pointés sur le dossier des données : il ne reste qu'à vérifier puis démarrer."}</p>
        ${beforePublish ? "<p>Après la vérification des fichiers, revenez à cet écran et cliquez sur <strong>Publier</strong>. Le tracker pourra reconnaître le torrent dès que le dépôt sera enregistré.</p>" : ""}
        <div class="segmented" id="k-scope"${setup || submittedIds ? " hidden" : ""}>
            ${selected != null && ui.rows.get(selected)?.editable ? `<button type="button" data-s="one">Ligne sélectionnée</button>` : ""}
            <button type="button" data-s="ready">Les ${ready.length} prêt(s)</button>
            <button type="button" data-s="all">Tous les ${readable.length} lisibles</button>
        </div>
        <button type="button" class="btn btn--ghost" id="k-content"${setup ? " hidden" : ""}>Vérifier les fichiers à envoyer</button>
        <div id="k-content-summary" class="field__help"></div>
        <div class="grid2">
            <label class="field"><span class="field__label">Client</span><select class="input" id="k-type">${types}</select>
                ${typeImpose ? `<span class="field__help">Le mode choisi utilise ${esc((c.types || {})[typeImpose] || typeImpose)}.</span>` : ""}</label>
            <label class="field"><span class="field__label">Adresse de l'interface Web</span><input class="input" id="k-addr" value="${esc(c.address || "")}" placeholder="https://… ou http://localhost:8080" spellcheck="false"></label>
        </div>
        <div class="grid2">
            <label class="field"><span class="field__label">Identifiant</span><input class="input" id="k-user" value="${esc(c.username || "")}" spellcheck="false"></label>
            <label class="field"><span class="field__label">Mot de passe</span><input class="input" id="k-pass" type="password" placeholder="${c.has_password ? "Mot de passe mémorisé" : ""}"></label>
        </div>
        <label class="check"${setup ? " hidden" : ""}><input type="checkbox" id="k-auto" checked><span>Détecter automatiquement le dossier de chaque torrent</span></label>
        <label class="field"${setup ? " hidden" : ""}><span class="field__label">Dossier parent des données, tel que le client le voit</span>
            <span class="inline-pick"><input class="input" id="k-folder" value="${esc(data)}" spellcheck="false"><button type="button" class="btn btn--ghost btn--sm" id="k-pick">Ce PC…</button><button type="button" class="btn btn--ghost btn--sm" id="k-remote">${icon("server")}Seedbox…</button></span>
            <span class="field__help">Exemple : si les épisodes sont dans D:\\Séries\\Friends, choisissez D:\\Séries. Pour un torrent avec un seul fichier, choisissez le dossier qui contient ce fichier. Utilisez le chemin accessible au client Windows ou à la seedbox.</span></label>
        <label class="check"><input type="checkbox" id="k-remember"${c.remember ? " checked" : ""}><span>Mémoriser cette connexion <em>${esc(S.storage)}</em></span></label>
        <div id="k-progress" hidden><div class="bigbar"><i id="k-bar"></i></div><p id="k-text" role="status" style="margin-top:8px">Envoi au client BitTorrent…</p>
        <p>Veldra attend la réponse du client, notamment pendant la vérification des fichiers. Pour suivre la progression, ouvre ton client BitTorrent.</p></div>`,
        actions: [
            ...(c.address ? [["Oublier la connexion", () => { send("clientForget"); }, "ghost left"]] : []),
            ["Fermer"],
            ...(setup ? [["Mémoriser la connexion", () => {
                send("clientSave", JSON.stringify({
                    type: $("#k-type", m).value, address: $("#k-addr", m).value.trim(),
                    username: $("#k-user", m).value.trim(), password: $("#k-pass", m).value,
                }));
                return false;
            }, "primary"]] : []),
            ...(setup ? [] : [["Envoyer", () => {
                const ids = scope === "one" ? [selected] : scope === "ready" ? ready : readable;
                if (!ids.length) { toast("Aucun torrent prêt : choisissez « Tous les lisibles ».", "warn"); return false; }
                send("clientSend", JSON.stringify({
                    ids, after_publish: Boolean(submittedIds), type: $("#k-type", m).value, address: $("#k-addr", m).value.trim(), username: $("#k-user", m).value.trim(),
                    password: $("#k-pass", m).value, folder: $("#k-folder", m).value.trim(), automatic: $("#k-auto", m).checked, remember: $("#k-remember", m).checked,
                }));
                return false;
            }, "primary"]]),
        ],
    });
    m.dataset.kind = "client";
    m.dataset.beforePublish = String(beforePublish);
    if (setup) { $("#k-remember", m).closest("label").hidden = true; }
    let scope = submittedIds ? "all" : selected != null && onlyId != null ? "one" : "ready";
    const syncFolder = () => {
        const automatic = $("#k-auto", m).checked;
        const field = $("#k-folder", m);
        field.readOnly = automatic;
        $("#k-pick", m).disabled = automatic;
        $("#k-remote", m).disabled = automatic;
        if (automatic) {
            const ids = scope === "one" ? [selected] : scope === "ready" ? ready : readable;
            const folders = new Set(ids.map(id => ui.rows.get(id)?.client_data_dir || ""));
            field.value = folders.size === 1 ? [...folders][0] : "";
            field.placeholder = folders.size > 1 ? "Dossier propre à chaque torrent" : "Dossier à vérifier automatiquement";
        } else if (!field.value) field.value = data;
    };
    const syncScope = () => {
        $$("#k-scope button", m).forEach((b) => b.classList.toggle("is-on", b.dataset.s === scope)); syncFolder();
        const ids = scope === "one" ? [selected] : scope === "ready" ? ready : readable;
        const count = ids.reduce((n, id) => n + Number(ui.rows.get(id)?.files || 0), 0);
        $("#k-content-summary", m).textContent = `${ids.length} torrent(s) · ${count} fichier(s) inclus, disponibles dans l’aperçu.`;
    };
    $("#k-content", m).onclick = () => torrentContentsModal(scope === "one" ? [selected] : scope === "ready" ? ready : readable);
    $("#k-auto", m).onchange = syncFolder;
    $$("#k-scope button", m).forEach((b) => b.onclick = () => { scope = b.dataset.s; syncScope(); });
    if (!$(`#k-scope [data-s="${scope}"]`, m)) scope = "ready";
    syncScope();
    $("#k-pick", m).onclick = async () => { const x = await call("pickFolder", "Dossier des données", $("#k-folder", m).value); if (x) $("#k-folder", m).value = x; };
    $("#k-remote", m).onclick = async () => { const x = await pickRemote("Seedbox : dossier des données", $("#k-folder", m).value); if (x) $("#k-folder", m).value = x; };
}

function nfoModal({ source = "" }) {
    if (ui.status.tool || ui.status.scanning || ui.status.publishing) { toast("Une opération est en cours : attendez sa fin.", "warn"); return; }
    if (!S.has_node) { alertModal("Node.js nécessaire", "La création de NFO utilise Node.js 22 ou plus récent et FFmpeg (ffprobe). Installez-les puis relancez Veldra Upload."); return; }
    const name = (p) => p.split(/[\\/]/).pop();
    const m = modal({
        wide: true,
        title: "Créer un NFO",
        body: `<p style="margin-top:0">Rapport technique de la vidéo (FFmpeg : codec, résolution, langues, sous-titres), à joindre à la publication.</p>
        <label class="field"><span class="field__label">Vidéo</span>
            <span class="inline-pick"><input class="input" id="n-src" value="${esc(source)}" spellcheck="false"><button type="button" class="btn btn--ghost btn--sm" id="n-pick">Ce PC…</button><button type="button" class="btn btn--ghost btn--sm" id="n-remote">${icon("server")}Seedbox…</button></span></label>
        <label class="field"><span class="field__label">Enregistrer le NFO sous</span>
            <span class="inline-pick"><input class="input" id="n-out" value="" spellcheck="false"><button type="button" class="btn btn--ghost btn--sm" id="n-out-pick">Ce PC…</button><button type="button" class="btn btn--ghost btn--sm" id="n-out-remote">${icon("server")}Seedbox…</button></span>
            <span class="field__help">Par défaut, le rapport est enregistré à côté de la vidéo. Vous pouvez choisir une autre destination.</span></label>
        <div id="n-name-row" hidden><label class="field"><span class="field__label">Nom du NFO sur la seedbox</span>
            <input class="input" id="n-name" type="text" spellcheck="false"></label></div>
        <div id="n-progress" hidden><div class="bigbar is-busy"><i></i></div><p style="margin-top:8px">Analyse de la vidéo…</p></div>`,
        actions: [["Fermer"], ["Créer le NFO", () => {
            let target = $("#n-out", m).value.trim();
            if (isRemote(target)) {
                const filename = $("#n-name", m).value.trim();
                if (!filename || /[\\/]/.test(filename) || filename === "." || filename === "..") {
                    $("#n-name", m).focus();
                    toast("Saisissez un nom de fichier NFO, sans chemin.", "warn");
                    return false;
                }
                target = parentOf(target).replace(/\/+$/, "") + "/" + (/\.nfo$/i.test(filename) ? filename : filename + ".nfo");
            }
            send("nfoCreate", JSON.stringify({ source: $("#n-src", m).value.trim(), target }));
            return false;
        }, "primary"]],
    });
    m.dataset.kind = "nfo";
    const output = $("#n-out", m);
    const syncName = () => {
        const remote = isRemote(output.value.trim());
        $("#n-name-row", m).hidden = !remote;
        if (remote) $("#n-name", m).value = name(output.value.trim());
    };
    output.addEventListener("input", syncName);
    const suggest = () => {
        const src = $("#n-src", m).value.trim();
        output.value = src ? src + ".nfo" : "";
        syncName();
    };
    $("#n-src", m).addEventListener("change", suggest);
    $("#n-pick", m).onclick = async () => { const x = await call("pickFile", "Vidéo à analyser", "Vidéos (*.mkv *.mp4 *.avi *.m2ts *.ts *.mov *.wmv *.webm);;Tous les fichiers (*)"); if (x) { $("#n-src", m).value = x; suggest(); } };
    $("#n-remote", m).onclick = async () => { const x = await pickRemote("Seedbox : vidéo à analyser", $("#n-src", m).value ? parentOf($("#n-src", m).value) : isRemote(ui.explorer.path) ? ui.explorer.path : S.seedbox?.home || "", true); if (x) { $("#n-src", m).value = x; suggest(); } };
    suggest();
    $("#n-out-pick", m).onclick = async () => {
        const x = await call("pickSave", "Enregistrer le NFO", isRemote(output.value) ? name(output.value) : output.value);
        if (x) { output.value = x; syncName(); }
    };
    $("#n-out-remote", m).onclick = async () => {
        if (!S.seedbox?.connected) {
            alertModal("Seedbox déconnectée", "Connectez la seedbox pour enregistrer le rapport.");
            return;
        }
        const src = $("#n-src", m).value.trim();
        const start = isRemote(output.value) ? parentOf(output.value) : isRemote(src) ? parentOf(src) : S.seedbox.home;
        const folder = await pickRemote("Seedbox : dossier où enregistrer le NFO", start);
        if (folder) {
            const filename = (isRemote(output.value) && $("#n-name", m).value.trim()) || (src ? name(src) : "rapport") + ".nfo";
            output.value = folder.replace(/\/+$/, "") + "/" + (src ? name(src) : "rapport") + ".nfo";
            syncName();
            $("#n-name", m).value = filename;
            $("#n-name", m).focus();
            $("#n-name", m).select();
        }
    };
}

function toolEvent(e) {
    const m = $$("#modal-host .modal").find((x) => x.dataset.kind === e.tool);
    if (e.type === "tool_started") {
        if (e.tool === "client" && m?.dataset.beforePublish === "true") G.preparingClient = true;
        if (m) { const p = $(`#${e.tool === "client" ? "k" : "n"}-progress`, m); if (p) p.hidden = false; $(".btn--primary", m).disabled = true; }
    } else if (e.type === "tool_progress") {
        if (m && e.tool === "client") { $("#k-bar", m).style.width = `${(100 * (e.index - 1)) / e.total}%`; $("#k-text", m).textContent = `${e.index} / ${e.total} : ${e.name}`; }
    } else if (e.type === "tool_done") {
        const prepared = m?.dataset.beforePublish === "true" || (e.tool === "client" && G.preparingClient);
        closeModal(m);
        if (e.tool === "client" && prepared) {
            G.preparingClient = false;
            G.preseedResult = e.message;
            if (ui.screen === "guide" && G.phase === "report") renderGuide();
        }
        if (e.tool === "client" && ui.screen === "guide" && G.phase === "done") {
            G.clientResult = e.message;
            G.clientNeedsAttention = !e.ok;
            renderGuide();
        }
        for (const suggestion of e.suggestions || []) nfoAudioSuggestions.set(suggestion.id, suggestion);
        const editor = $("#modal-host [data-edit-row]");
        if (editor) editor.dispatchEvent(new Event("nfo-audio"));
        toast(e.message, e.ok ? "ok" : "warn", e.ok ? [] : [["Voir le journal", () => toggleJournal(true)]], 8000);
        if (e.tool === "nfo" && ui.explorer.path) openDir(ui.explorer.path, false);
    }
}

/* ------------------------------------------------------------- Explorateur */

function wireExplorer() {
    $("#fx-back").onclick = () => { const p = ui.explorer.back.pop(); if (p) { ui.explorer.forward.push(ui.explorer.path); openDir(p, false); } };
    $("#fx-forward").onclick = () => { const p = ui.explorer.forward.pop(); if (p) { ui.explorer.back.push(ui.explorer.path); openDir(p, false); } };
    $("#fx-up").onclick = () => { if (ui.explorer.data?.parent) openDir(ui.explorer.data.parent); };
    $("#fx-reload").onclick = () => openDir(ui.explorer.path, false);
    $("#fx-search").addEventListener("input", (e) => { ui.explorer.filter = e.target.value.toLowerCase(); renderFiles(); });
    const list = $("#fx-list");
    list.addEventListener("click", (e) => {
        const li = e.target.closest(".f");
        if (li) selectFile(Number(li.dataset.i));
    });
    list.addEventListener("dblclick", (e) => {
        const li = e.target.closest(".f");
        if (!li) return;
        const entry = visibleEntries()[Number(li.dataset.i)];
        if (entry.dir) openDir(entry.path);
        else if (entry.kind === "torrent") askScanFolder(parentOf(entry.path));
    });
    list.addEventListener("contextmenu", (e) => {
        e.preventDefault();
        const li = e.target.closest(".f");
        if (li) selectFile(Number(li.dataset.i));
        else { ui.explorer.selected = null; renderActions(); }
        openCtx(fileActions(), e.clientX, e.clientY);
    });
    list.addEventListener("dragstart", (e) => {
        const li = e.target.closest(".f");
        if (!li) return;
        const entry = visibleEntries()[Number(li.dataset.i)];
        e.dataTransfer.setData("text/x-veldra-path", JSON.stringify({ path: entry.path, dir: entry.dir }));
        e.dataTransfer.effectAllowed = "copy";
    });
    list.addEventListener("keydown", (e) => {
        const entries = visibleEntries();
        if (!entries.length) return;
        let i = ui.explorer.selected ?? -1;
        if (e.key === "ArrowDown") i = Math.min(entries.length - 1, i + 1);
        else if (e.key === "ArrowUp") i = Math.max(0, i - 1);
        else if (e.key === "Enter" && i >= 0 && entries[i].dir) { openDir(entries[i].path); return; }
        else if (e.key === "Backspace") { $("#fx-up").click(); return; }
        else return;
        e.preventDefault();
        selectFile(i);
        $(`#fx-list .f[data-i="${i}"]`)?.scrollIntoView({ block: "nearest" });
    });
    renderPlaces();
}

function openCtx(actions, x, y) {
    if (!actions.length) return;
    const ctx = $("#ctx");
    ctx.innerHTML = actions.map((a, i) => `<button data-i="${i}">${icon(a.icon)}${esc(a.label)}</button>`).join("");
    ctx.hidden = false;
    const w = 270, h = actions.length * 36 + 12;
    ctx.style.left = `${Math.max(8, Math.min(x, innerWidth - w - 8))}px`;
    ctx.style.top = `${Math.max(8, Math.min(y, innerHeight - h - 8))}px`;
    $$("button", ctx).forEach((b) => b.onclick = () => { ctx.hidden = true; actions[Number(b.dataset.i)].run(); });
}

function renderPlaces() {
    const groups = [["Raccourcis", ["home", "desktop", "downloads", "documents", "videos"]], ["Clients torrent", ["client"]], [S.system === "Windows" ? "Lecteurs" : "Disques", ["drive", "mount"]]];
    const iconFor = { home: "home", desktop: "desktop", downloads: "downloads", documents: "documents", videos: "videos", client: "client", drive: "drive", mount: "mount" };
    $("#places").innerHTML = groups.map(([title, kinds]) => {
        const items = S.places.filter((p) => kinds.includes(p.kind));
        if (!items.length) return "";
        return `<div class="places__title">${esc(title)}</div>` + items.map((p) =>
            `<button class="place place--${p.kind}" data-path="${esc(p.path)}" title="${esc(p.path)}">${icon(iconFor[p.kind] || "folder")}<span>${esc(p.label)}</span>${p.detail && p.kind !== "client" ? `<small>${esc(p.detail)}</small>` : ""}</button>`).join("");
    }).join("");
    const sb = S.seedbox || {};
    $("#places").insertAdjacentHTML("beforeend", `<div class="places__title">Seedbox</div>` + (sb.connected
        ? `<button class="place place--seedbox" data-path="${esc(sb.home)}" title="${esc(sb.label)}">${icon("server")}<span>${esc(sb.label)}</span><small>SFTP</small></button>
           <button class="place place--action" id="sb-off">${icon("x")}<span>Déconnecter</span></button>`
        : `<button class="place place--action" id="sb-on">${icon("server")}<span>${sb.host ? `Reconnecter ${esc(sb.host)}` : "Connecter une seedbox…"}</span></button>`));
    $$(".place[data-path]").forEach((b) => b.onclick = () => openDir(b.dataset.path));
    const on = $("#sb-on"), off = $("#sb-off");
    if (on) on.onclick = () => seedboxModal();
    if (off) off.onclick = () => send("seedboxDisconnect");
}

const pendingDirectories = new Map();
const pendingContents = new Map();
let nextDirectoryRequest = 0;
let explorerRequest = 0;

async function listDirectory(path) {
    const requestId = ++nextDirectoryRequest;
    return new Promise(resolve => {
        pendingDirectories.set(requestId, resolve);
        send("listDirectory", requestId, path);
    });
}

function previewContent(path, method = isRemote(path) ? "seedbox" : "local", each = false) {
    const requestId = ++nextDirectoryRequest;
    return new Promise(resolve => {
        pendingContents.set(requestId, resolve);
        send("previewContent", requestId, path, method, each);
    });
}

function renderContent(container, data) {
    if (data.error) { container.textContent = data.error; return; }
    const entries = data.entries || [];
    container.innerHTML = `<p><b>${data.count} fichier(s) · ${esc(humanSize(data.size))}</b> · ${data.torrents || 1} torrent(s)</p>
        ${data.estimated ? `<p class="field__help">Inventaire du dossier : ruTorrent détermine le contenu final. Vérifiez le torrent obtenu avant envoi.</p>` : ""}
        <input type="search" class="input" data-content-filter placeholder="Filtrer les fichiers et dossiers…">
        <div data-content-rows style="max-height:46vh;overflow:auto"></div>
        <div class="row"><button type="button" class="btn btn--ghost btn--sm" data-content-prev>Précédent</button><span data-content-page></span><button type="button" class="btn btn--ghost btn--sm" data-content-next>Suivant</button></div>`;
    let page = 0;
    const pageSize = 100;
    const filter = $("[data-content-filter]", container);
    const redraw = () => {
        const query = filter.value.toLocaleLowerCase();
        const visible = entries.filter(e => e.path.toLocaleLowerCase().includes(query));
        const pages = Math.max(1, Math.ceil(visible.length / pageSize));
        page = Math.min(page, pages - 1);
        const group = visible.slice(page * pageSize, (page + 1) * pageSize);
        let last = null;
        $("[data-content-rows]", container).innerHTML = group.map(e => {
            const parts = e.path.split("/");
            const name = parts.pop();
            const parent = parts.join("/") || "Racine";
            const heading = last !== parent ? `<div class="field__label" style="margin-top:12px">📁 ${esc(parent)}</div>` : "";
            last = parent;
            return `${heading}<div class="row" style="justify-content:space-between;gap:12px;padding:5px 0"><span style="overflow-wrap:anywhere">${esc(name)}${e.padding ? " (remplissage)" : ""}</span><small style="white-space:nowrap">${esc(humanSize(e.size))}</small></div>`;
        }).join("") || "Aucun fichier correspondant.";
        $("[data-content-page]", container).textContent = `${page + 1}/${pages} · ${visible.length} fichier(s)`;
        $("[data-content-prev]", container).disabled = page === 0;
        $("[data-content-next]", container).disabled = page + 1 >= pages;
    };
    filter.oninput = () => { page = 0; redraw(); };
    $("[data-content-prev]", container).onclick = () => { page--; redraw(); };
    $("[data-content-next]", container).onclick = () => { page++; redraw(); };
    redraw();
}

function contentModal(data, title = "Contenu du dossier", actions = [["Fermer"]]) {
    const m = modal({title, wide: true, body: `<p>${esc(data.name || "")}</p>${existingVersionsHtml(data.existing_versions)}<div data-content-body></div>`, actions});
    renderContent($("[data-content-body]", m), data);
    return m;
}

async function folderContentsModal(path) {
    if (!path) return;
    const m = modal({title: "Fichiers du dossier et des sous-dossiers", wide: true, body: `<p>${esc(displayPath(path))}</p><div data-content-body>Lecture du dossier…</div>`});
    const data = await previewContent(path);
    if (m.isConnected) renderContent($("[data-content-body]", m), data);
}

function torrentContentsModal(ids) {
    if (!ids.length) { toast("Aucun torrent à vérifier.", "warn"); return; }
    const m = modal({title: "Fichiers inclus dans les torrents", wide: true,
        body: `<label class="field"><span class="field__label">Torrent</span><select class="input" data-content-torrent>${ids.map(id => `<option value="${id}">${esc(ui.rows.get(id)?.title || String(id))}</option>`).join("")}</select></label><div data-content-body>Lecture du contenu…</div>`});
    const select = $("[data-content-torrent]", m);
    let request = 0;
    const load = async () => {
        const current = ++request;
        const data = parse(await call("torrentContent", Number(select.value)));
        if (m.isConnected && current === request) renderContent($("[data-content-body]", m), data);
    };
    select.onchange = load;
    load();
}

async function openDir(path, remember = true) {
    const requested = ++explorerRequest;
    const data = await listDirectory(path || "");
    if (requested !== explorerRequest) return;
    if (data.error && !data.entries.length && data.error === "Dossier introuvable.") {
        toast(`Dossier introuvable : ${path}`, "warn");
        if (!ui.explorer.path) openDir("");
        return;
    }
    if (remember && ui.explorer.path && ui.explorer.path !== data.path) { ui.explorer.back.push(ui.explorer.path); ui.explorer.forward = []; }
    ui.explorer.path = data.path;
    ui.explorer.data = data;
    ui.explorer.selected = null;
    ui.explorer.filter = "";
    $("#fx-search").value = "";
    if (isRemote(data.path)) { if (data.error && !data.entries.length && !S.seedbox?.connected) { refreshSeedbox(); } }
    else { setPref("explorer_path", data.path); S.explorer_local = data.path; }
    $(".files").classList.toggle("is-remote", isRemote(data.path));
    $("#crumbs").innerHTML = data.crumbs.map((c, i) => `${i ? `<span class="crumb-sep">›</span>` : ""}<button class="crumb" data-path="${esc(c.path)}">${esc(c.label)}</button>`).join("");
    $$(".crumb").forEach((b) => b.onclick = () => openDir(b.dataset.path));
    const crumbs = $("#crumbs");
    crumbs.scrollLeft = crumbs.scrollWidth;
    $("#fx-back").disabled = !ui.explorer.back.length;
    $("#fx-forward").disabled = !ui.explorer.forward.length;
    $("#fx-up").disabled = !data.parent;
    $$(".place").forEach((b) => b.classList.toggle("is-on", b.dataset.path === data.path || (b.classList.contains("place--seedbox") && isRemote(data.path))));
    renderFiles();
}

function visibleEntries() {
    const all = ui.explorer.data?.entries || [];
    return ui.explorer.filter ? all.filter((e) => e.name.toLowerCase().includes(ui.explorer.filter)) : all;
}

function humanSize(bytes) {
    if (!bytes) return "";
    const units = ["o", "Ko", "Mo", "Go", "To"];
    let i = 0, n = bytes;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
    return `${n.toFixed(n < 10 && i ? 1 : 0).replace(".", ",")} ${units[i]}`;
}

function renderFiles() {
    const data = ui.explorer.data;
    const entries = visibleEntries();
    const list = $("#fx-list");
    if (data.error) list.innerHTML = `<li class="files__empty">${esc(data.error)}</li>`;
    else if (!entries.length) list.innerHTML = `<li class="files__empty">${ui.explorer.filter ? "Aucun élément ne correspond." : "Ce dossier est vide."}</li>`;
    else {
        const formatter = new Intl.DateTimeFormat("fr-FR", { day: "2-digit", month: "short", year: "numeric" });
        const date = (t) => t ? formatter.format(new Date(t * 1000)) : "";
        list.innerHTML = entries.map((e, i) => `<li class="f f--${e.kind}${ui.explorer.selected === i ? " is-sel" : ""}" data-i="${i}" draggable="true" title="${esc(e.name)}">
            <span class="f__name">${icon(e.kind === "folder" ? "folder" : e.kind)}<span>${esc(e.name)}</span></span>
            <span class="f__size">${e.dir ? "" : humanSize(e.size)}</span><span class="f__date">${date(e.modified)}</span></li>`).join("")
            + (data.truncated ? `<li class="files__empty">Dossier très grand : seuls les premiers éléments sont affichés.</li>` : "");
    }
    renderActions();
}

function selectFile(i) {
    ui.explorer.selected = i;
    $$("#fx-list .f").forEach((li) => li.classList.toggle("is-sel", Number(li.dataset.i) === i));
    renderActions();
}

function fileManagerName() {
    return S.system === "Windows" ? "l'Explorateur Windows" : S.system === "macOS" ? "le Finder" : "le gestionnaire de fichiers";
}

function fileActions() {
    const entry = ui.explorer.selected != null ? visibleEntries()[ui.explorer.selected] : null;
    const here = ui.explorer.path;
    const remote = isRemote(here);
    const where = remote ? "sur la seedbox" : "";
    const actions = [];
    const video = (e) => e && !e.dir && e.kind === "video";
    if (!entry) {
        if (here && !ui.explorer.data?.error) actions.push({ label: "Analyser ce dossier", icon: "upload", primary: true, run: () => scanHere(here) });
        if (here && !ui.explorer.data?.error) actions.push({ label: "Voir tous les fichiers", icon: "folder", run: () => folderContentsModal(here) });
        if (here && !ui.explorer.data?.error) actions.push({ label: "Créer un .torrent du dossier complet", icon: "hammer", run: () => createModal({ source: here, output: here, integral: S.pack_kind === "Série complète" }) });
        if (!remote) actions.push({ label: "Créer un .torrent par élément", icon: "hammer", run: () => createModal({ source: here, each: true }) });
        actions.push({ label: "En faire le dossier des données", icon: "data", run: () => setData(here) });
        if (remote) actions.push({ label: "Déconnecter la seedbox", icon: "x", run: () => send("seedboxDisconnect") });
        else actions.push({ label: `Ouvrir dans ${fileManagerName()}`, icon: "open", run: () => send("openInSystem", here) });
        return actions;
    }
    if (entry.dir) {
        actions.push({ label: "Analyser ce dossier", icon: "upload", primary: true, run: () => scanHere(entry.path) });
        actions.push({ label: "Voir tous les fichiers", icon: "folder", run: () => folderContentsModal(entry.path) });
        actions.push({ label: `Créer un .torrent ${where}`.trim(), icon: "hammer", run: () => createModal({ source: entry.path }) });
        actions.push({ label: "En faire le dossier des données", icon: "data", run: () => setData(entry.path) });
    } else if (entry.kind === "torrent") {
        actions.push({ label: "Analyser son dossier", icon: "upload", primary: true, run: () => scanHere(parentOf(entry.path)) });
    } else {
        if (ui.explorer.data?.torrents) actions.push({ label: "Analyser ce dossier", icon: "upload", primary: true, run: () => scanHere(here) });
        actions.push({ label: `Créer un .torrent ${where}`.trim(), icon: "hammer", primary: !ui.explorer.data?.torrents, run: () => createModal({ source: entry.path }) });
        if (video(entry)) actions.push({ label: "Créer un NFO", icon: "text", run: () => nfoModal({ source: entry.path }) });
    }
    if (!remote) actions.push({ label: `Montrer dans ${fileManagerName()}`, icon: "open", run: () => send("openInSystem", entry.path) });
    return actions;
}

function renderActions() {
    const bar = $("#fx-actions");
    const entry = ui.explorer.selected != null ? visibleEntries()[ui.explorer.selected] : null;
    const data = ui.explorer.data || {};
    const label = entry ? `<b>${esc(entry.name)}</b>` :
        (data.torrents ? `Ce dossier contient <b>${data.torrents} .torrent</b>` : `${(data.entries || []).length} élément(s)`);
    const actions = fileActions();
    const shown = actions.slice(0, 2);
    bar.innerHTML = `<span class="sel">${label}</span>` + shown.map((a, i) =>
        `<button class="btn btn--sm ${a.primary ? "btn--primary" : "btn--ghost"}" data-i="${i}">${icon(a.icon)}${esc(a.label)}</button>`).join("")
        + (actions.length > shown.length ? `<button class="btn btn--sm btn--ghost" data-more title="Autres actions">Plus…</button>` : "");
    $$("button[data-i]", bar).forEach((b) => b.onclick = () => actions[Number(b.dataset.i)].run());
    const more = $("[data-more]", bar);
    if (more) more.onclick = () => { const r = more.getBoundingClientRect(); openCtx(actions.slice(shown.length), r.left, r.top - (actions.length - shown.length) * 36 - 16); };
}

function scanHere(path) {
    startScan(path);
}

function askScanFolder(path) {
    modal({
        title: "Analyser ce dossier ?",
        body: `<p>Les .torrent de <strong>${esc(path)}</strong> seront analysés. Rien n'est envoyé.</p>`,
        actions: [["Annuler"], ["Analyser", () => scanHere(path), "primary"]],
    });
}

function setData(path) {
    setPref("data_dir_manual", true);
    setPref("data_dir", path, isRemote(path) ? "Dossier des données sur la seedbox : le seed sera vérifié par SFTP." : "Dossier des données enregistré : il sert à vérifier le seed.");
}

function revealInExplorer(path) {
    openDir(parentOf(path)).then(() => {
        const name = path.split(/[\\/]/).pop();
        const i = visibleEntries().findIndex((e) => e.name === name);
        if (i >= 0) { selectFile(i); $(`#fx-list .f[data-i="${i}"]`)?.scrollIntoView({ block: "center" }); }
    });
}

/* ---------------------------------------------------------- Barre des tâches */

function wireTaskbar() {
    $("#start").onclick = () => openStartMenu($("#start"));
    $$("#start-menu [data-action]").forEach((b) => b.onclick = () => { closeMenu(); menuAction(b.dataset.action); });
    $("#task-upload").onclick = () => { closeSiteWindow(); $("#journal").hidden = true; };
    $("#task-site").onclick = () => (ui.siteWindow ? closeSiteWindow() : openSiteWindow());
    $("#task-log").onclick = () => toggleJournal();
    // Le retour au guide vivait dans le menu Veldra : personne ne l'y
    // trouvait. Il est maintenant sur la barre des tâches, visible en
    // permanence tant qu'on est en mode expert.
    $("#task-guide").onclick = () => { setPref("ui_mode", "guide"); enterGuide(); };
    $("#journal-close").onclick = () => toggleJournal(false);
    $("#sitewin-close").onclick = closeSiteWindow;
    $("#update-pill").onclick = () => ui.pendingUpdate && updateModal(ui.pendingUpdate);
}

function closeMenu() { $("#start-menu").hidden = true; $("#start").classList.remove("is-on"); }

/** Ouvre le menu Veldra, d'où qu'on l'appelle (barre des tâches ou guide). */
function openStartMenu(anchor) {
    const menu = $("#start-menu");
    if (!menu.hidden) { closeMenu(); return; }
    $("#menu-who").innerHTML = ui.connected
        ? `<b>${esc(ui.username)}</b>${esc(hostOf(ui.site))}` : `<b>Hors ligne</b>Simulation : rien n'est envoyé`;
    $("#menu-logout").innerHTML = ui.connected ? `${icon("logout")}Se déconnecter` : `${icon("logout")}Se connecter`;
    // Proposer de revenir au guide n'a de sens que depuis le bureau.
    $("#menu-guide").hidden = !GUIDE_LIVRE || ui.screen === "guide";
    menu.hidden = false;
    if (anchor) anchor.classList.add("is-on");
}

function menuAction(action) {
    if (action === "guide") { setPref("ui_mode", "guide"); enterGuide(); }
    else if (action === "site") openSiteWindow();
    else if (action === "pending") openSiteWindow("pending");
    else if (action === "journal") toggleJournal(true);
    else if (action === "settings") settingsModal();
    else if (action === "help") helpModal();
    else if (action === "seedbox") { if (S.seedbox?.connected) openDir(S.seedbox.home); else seedboxModal(); }
    else if (action === "theme") applyTheme(S.theme === "light" ? "dark" : "light", true);
    else if (action === "about") aboutModal();
    else if (action === "update") { toast("Recherche d'une mise à jour…"); send("checkUpdate", true); }
    else if (action === "logout") { if (ui.connected) send("disconnect"); else showScreen("login"); }
    else if (action === "quit") send("close");
}

function openSiteWindow(section = "") {
    if (section === "pending" && document.documentElement.classList.contains("native-webview")) {
        if (hostOf(S.site) === "veldra.cc") window.chrome.webview.postMessage("open-pending");
        else send("openUrl", new URL("/upload#mes-envois", S.site).href);
        return;
    }
    ui.pendingSitePage = section === "pending" && ui.siteSession !== "connecte";
    if (section === "pending") send("siteCommand", "pending");
    send("retrySiteSession");
    ui.siteWindow = true;
    $("#sitewin").hidden = false;
    $("#task-site").classList.add("is-on");
    $("#task-upload").classList.remove("is-on");
    requestAnimationFrame(syncSite);
}

function closeSiteWindow() {
    ui.pendingSitePage = false;
    ui.siteWindow = false;
    $("#sitewin").hidden = true;
    $("#task-site").classList.remove("is-on");
    $("#task-upload").classList.add("is-on");
    syncSite();
}

function toggleJournal(force) {
    const j = $("#journal");
    j.hidden = force === undefined ? !j.hidden : !force;
    $("#task-log").classList.toggle("is-on", !j.hidden);
    if (!j.hidden) { ui.logUnread = 0; $("#log-badge").hidden = true; const list = $("#journal-list"); list.scrollTop = list.scrollHeight; }
}

function addLog({ message, level, time }) {
    const list = $("#journal-list");
    const li = document.createElement("li");
    li.className = level;
    li.innerHTML = `<time>${esc(time)}</time><span>${esc(message)}</span>`;
    list.append(li);
    while (list.children.length > 3000) list.firstChild.remove();
    if ($("#journal").hidden) {
        if (level === "error" || level === "warn") { ui.logUnread += 1; $("#log-badge").textContent = ui.logUnread; $("#log-badge").hidden = false; }
    } else list.scrollTop = list.scrollHeight;
}

/* ------------------------------------------------------------- Paramètres */

function settingsModal() {
    const row = (id, title, help, checked, disabled = false) => `<div class="toggle-row"><div><b>${title}</b><small>${help}</small></div>
        <label class="switch"><input type="checkbox" id="${id}"${checked ? " checked" : ""}${disabled ? " disabled" : ""}><i></i></label></div>`;
    const m = modal({
        title: "Paramètres",
        body: `<div>
            ${row("p-full", "Démarrer en plein écran", "Sinon, Veldra Upload s'ouvre en grande fenêtre.", S.fullscreen_on_start)}
            ${row("p-auto", "Me connecter tout seul au démarrage", S.remember_token ? "Avec le jeton mémorisé sur cet ordinateur." : "Mémorisez d'abord un jeton à la connexion.", S.auto_connect, !S.remember_token)}
            ${row("p-upd", "Chercher les mises à jour au démarrage", "Rien n'est installé sans votre accord.", S.check_updates)}
            ${row("p-hidden", "Afficher les fichiers cachés", "Dans l'explorateur.", S.show_hidden)}
            ${row("p-theme", "Thème clair", "Sinon, le thème sombre « Nuit Veldra ».", S.theme === "light")}
            </div>
            <div class="row"><button class="btn btn--ghost btn--sm" id="p-forget"${S.remember_token ? "" : " disabled"}>Oublier le jeton mémorisé</button>
            <button class="btn btn--ghost btn--sm" id="p-site">Adresse du site…</button></div>`,
        actions: [["Fermer", null, "primary"]],
    });
    $("#p-full", m).onchange = (e) => setPref("fullscreen_on_start", e.target.checked);
    $("#p-auto", m).onchange = (e) => setPref("auto_connect", e.target.checked);
    $("#p-upd", m).onchange = (e) => setPref("check_updates", e.target.checked);
    $("#p-hidden", m).onchange = (e) => { setPref("show_hidden", e.target.checked); openDir(ui.explorer.path, false); };
    $("#p-theme", m).onchange = (e) => applyTheme(e.target.checked ? "light" : "dark", true);
    $("#p-forget", m).onclick = () => { send("forgetToken"); closeModal(m); };
    $("#p-site", m).onclick = () => { closeModal(m); siteAddressModal(); };
}

function helpModal() {
    modal({
        wide: true,
        title: "Mode d'emploi",
        body: `<ol class="facts" style="list-style:none">
            <li>Dans l'explorateur, à droite, ouvrez le dossier qui contient vos .torrent, puis « Analyser ce dossier ». Ou glissez-le sur « Dossier des .torrent ».</li>
            <li>L'analyse ne publie rien. Les lignes rouges sont à corriger : cliquez dessus puis « Corriger » (titre, catégorie, attributs, description).</li>
            <li>« Réglages de l'analyse » : dossier des données pour vérifier le seed, fiches TMDB, CSV de réglages, type, catégorie imposée.</li>
            <li>Connecté, « Publier » envoie les lignes prêtes après une confirmation. Les fichiers déjà publiés sont notés dans state.json et ne sont jamais renvoyés.</li>
            <li>« Créer des .torrent » fabrique les .torrent à partir de vos fichiers, avec l'adresse d'annonce de votre compte : sur ce PC, ou directement sur la seedbox (SFTP ou ruTorrent).</li>
            <li>Seedbox : « Connecter une seedbox » dans l'explorateur. Ses dossiers s'ouvrent comme ceux du PC : analyse, vérification du seed par SFTP, création de .torrent sans rien télécharger.</li>
            <li>« Envoyer au client » ajoute les .torrent à qBittorrent, Transmission ou ruTorrent, à l'arrêt, pointés sur vos données. « Créer un NFO » produit le rapport technique d'une vidéo (FFmpeg).</li>
            <li>Les quatre boutons en haut à gauche : fermer, réduire, agrandir, et plein écran total (Échap ou F11 pour en sortir).</li>
        </ol>
        <p>Le jeton n'est jamais affiché ni écrit dans un fichier en clair : il est mémorisé ${esc(S.storage)}, seulement si vous le demandez.</p>`,
        actions: [["Compris", null, "primary"]],
    });
}

function aboutModal() {
    const clients = (S.clients || []).map((c) => c.name).join(", ") || "aucun détecté";
    modal({
        title: "Veldra Upload",
        body: `<p><strong>Version ${esc(S.version)}</strong> pour ${esc(S.system)}.</p>
            <ul class="facts"><li>Clients torrent trouvés sur cet ordinateur : ${esc(clients)}.</li>
            <li>Jeton : ${esc(S.storage)}.</li>
            <li>Le site s'affiche dans un navigateur privé et isolé : Veldra Upload ne lit ni vos identifiants ni vos cookies.</li>
            <li>Code source libre (GPL v3) : github.com/Veldra-opensource/veldra-upload.</li></ul>`,
        actions: [["Page du projet", () => send("openUrl", "https://github.com/Veldra-opensource/veldra-upload"), "ghost left"], ["Fermer", null, "primary"]],
    });
}

function updateModal(u) {
    const m = modal({
        title: `Version ${u.version} disponible`,
        body: `<p>Vous avez la version ${esc(u.current)}. ${u.installable
            ? `La version pour ${esc(u.system)} sera téléchargée depuis GitHub, son empreinte SHA-256 vérifiée, puis elle remplacera celle-ci.`
            : u.quick_start ? "Téléchargez et extrayez le ZIP complet de démarrage rapide." : "Téléchargez-la sur la page du projet."}</p>
            ${u.notes ? `<pre class="notes">${esc(u.notes)}</pre>` : ""}
            <div id="u-progress" hidden><div class="bigbar"><i id="u-bar"></i></div><p id="u-text" style="margin-top:8px">Téléchargement…</p></div>`,
        actions: u.installable
            ? [["Plus tard"], ["Installer la mise à jour", () => { send("installUpdate"); $("#u-progress").hidden = false; return false; }, "primary"]]
            : [["Plus tard"], ["Ouvrir la page", () => send("openUrl", u.page), "primary"]],
    });
    m.dataset.kind = "update";
}

/* ------------------------------------------------------------------ Modales */

async function renameModal() {
    const m = modal({
        title: "Renommer les médias", wide: true,
        body: `<div class="rename-head"><span id="rename-status">Sélection du dossier…</span><progress id="rename-progress"></progress></div><div class="row"><span id="rename-tmdb-status">TMDB : vérification…</span><input class="input" type="password" id="rename-tmdb-key" placeholder="Clé TMDB (facultatif si mémorisée)"></div>
          <div class="rename-workspace"><div class="rename-files">
            <input class="input" id="rename-filter" placeholder="Filtrer les fichiers">
            <div class="row"><button class="btn btn--ghost btn--sm" id="rename-all">Tout sélectionner</button><button class="btn btn--ghost btn--sm" id="rename-none">Tout désélectionner</button></div>
            <div id="rename-list"></div></div>
          <div class="rename-editor" id="rename-editor">Sélectionnez un fichier.</div></div>
          <div class="row"><button class="btn btn--ghost" id="rename-bulk">Appliquer les champs communs à la sélection</button><button class="btn btn--primary" id="rename-apply" disabled>Vérifier et appliquer</button></div>`,
        actions: [["Fermer"]],
    });
    m.classList.add("rename-modal");
    m.dataset.kind = "rename";
    m._renamePhase = "working";
    m._rows = new Map(); m._selected = new Set(); m._current = null;
    const list = $("#rename-list", m);
    const format = row => {
        const f = row.fields;
        const part = value => String(value || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").match(/[A-Za-z0-9]+/g)?.join(".") || "";
        const parts = f.kind === "video"
            ? [part(f.title), f.marker || f.year, f.language, f.resolution, f.platform, f.source, f.audio, f.codec]
            : [part(f.author), part(f.title), f.marker, f.year, f.language, f.kind === "audio" ? "AUDIOBOOK" : "", row.extension.slice(1).toUpperCase()];
        return parts.filter(Boolean).join(".") + (f.group ? "-" + f.group : "") + row.extension;
    };
    const complete = row => row.fields.title.trim() && (row.fields.kind === "video"
        ? (row.fields.marker || row.fields.year) && row.fields.language && row.fields.source && row.fields.resolution && row.fields.codec
        : row.fields.author && row.fields.language);
    function renderList() {
        const filter = $("#rename-filter",m).value.toLowerCase();
        list.innerHTML = [...m._rows.values()].filter(row => row.original.toLowerCase().includes(filter)).map(row =>
            `<div class="rename-file${m._current === row.id ? " is-sel" : ""}" data-rename-id="${esc(row.id)}">
              <input type="checkbox" aria-label="Sélectionner" ${m._selected.has(row.id) ? "checked" : ""}>
              <button type="button" class="rename-file-name"><b>${esc(row.original)}</b><small>${esc(row.proposed)}</small><small>${complete(row) ? "Champs renseignés" : "À compléter"}</small></button></div>`).join("");
        $$(".rename-file",list).forEach(el => {
            const id=el.dataset.renameId;
            $("input",el).onchange = e => { if(e.target.checked) m._selected.add(id); else m._selected.delete(id); updateButton(); };
            $("button",el).onclick = () => { m._current=id; renderEditor(); renderList(); };
        });
        updateButton();
    }
    function updateButton() {
        const count=m._selected.size;
        const button=$("#rename-apply",m);
        button.disabled=m._renamePhase!=="ready" || !count;
        button.textContent=`Vérifier et appliquer (${count})`;
    }
    function renderEditor() {
        const row=m._rows.get(m._current);
        if (!row) return;
        const f=row.fields, panel=$("#rename-editor",m);
        const fields=f.kind==="video" ? [["title","Titre"],["year","Année"],["marker","Saison / épisode"],["language","Langue"],["resolution","Résolution"],["platform","Plateforme"],["source","Source"],["audio","Codec audio"],["codec","Codec vidéo"],["group","Groupe"]]
            : [["author","Auteur"],["title","Titre"],["marker","Tome / intégrale"],["year","Année"],["language","Langue"],["group","Groupe"]];
        panel.innerHTML=`<h4>${esc(row.original)}</h4><p class="field__help">${esc(row.note || "Informations à contrôler")}</p>
          <label class="field">Type<select class="input" id="rename-kind">${[["video","Film / série"],["book","Livre"],["comic","BD"],["audio","Livre audio"]].map(([id,label])=>`<option value="${id}" ${id===f.kind?"selected":""}>${label}</option>`).join("")}</select></label>
          <div class="rename-fields">${fields.map(([key,label])=>`<label class="field">${label}<input class="input" data-field="${key}" value="${esc(f[key])}"></label>`).join("")}</div>
          ${f.kind==="video"?'<div class="row"><button class="btn btn--ghost" id="rename-tmdb-search">Rechercher sur TMDB</button>' + (f.tmdb_candidates?.length ? '<button class="btn btn--ghost" id="rename-tmdb-candidates">Voir les résultats TMDB</button>' : "") + '</div>':""}
          ${f.kind==="video"?`<p class="field__help" id="rename-source-status">Source : ${esc(f.source_status || "à renseigner")}</p><div class="row"><button class="btn btn--ghost" id="rename-source-save">Confirmer et mémoriser la source</button><button class="btn btn--ghost" id="rename-source-bulk">Source pour la sélection</button></div>`:""}
          <label class="field">Nom final (modifiable)<input class="input" id="rename-final" value="${esc(row.proposed)}" maxlength="255"></label>`;
        const saveSource=$("#rename-source-save",panel);
        if(saveSource) saveSource.onclick=async()=>{
            if(!f.source.trim() || m._renamePhase!=="ready")return;
            if(await call("renameRememberSource",row.id,f.source)){
                f.source_status="confirmée par l'utilisateur";renderEditor();
            }else alertModal("Source","Impossible de mémoriser cette source. Vérifiez sa valeur.");
        };
        const bulkSource=$("#rename-source-bulk",panel);
        if(bulkSource) bulkSource.onclick=()=>{
            if(!f.source.trim() || !m._selected.size)return;
            modal({title:"Appliquer la source",body:`<p>Appliquer ${esc(f.source)} aux vidéos sélectionnées ? Les sources existantes seront remplacées.</p>`,actions:[["Annuler"],["Appliquer",()=>{for(const id of m._selected){const target=m._rows.get(id);if(target.fields.kind!=="video")continue;target.fields.source=f.source;target.fields.source_status="choisie manuellement";target.proposed=format(target);}renderEditor();renderList();},"primary"]]});
        };
        const cached=$("#rename-tmdb-candidates",panel);
        if(cached) cached.onclick=()=>{if(m._renamePhase==="ready")renameEvent({type:"tmdb_results",id:row.id,results:f.tmdb_candidates});};
        const search=$("#rename-tmdb-search",panel);
        if(search) search.onclick=async()=>{
            if(m._renamePhase!=="ready")return;
            m._renamePhase="searching";updateButton();search.disabled=true;
            if(!await call("renameSearch",row.id,f.title,f.marker?"tv":"movie",$("#rename-tmdb-key",m).value)){
                m._renamePhase="ready";search.disabled=false;updateButton();
            }
        };
        $("#rename-kind",panel).onchange=e=>{f.kind=e.target.value;row.proposed=format(row);renderEditor();renderList();};
        $$("[data-field]",panel).forEach(input=>input.oninput=()=>{f[input.dataset.field]=input.value;if(input.dataset.field==="source"){f.source_status="choisie manuellement";$("#rename-source-status",panel).textContent="Source : choisie manuellement";}row.proposed=format(row);$("#rename-final",panel).value=row.proposed;renderList();});
        $("#rename-final",panel).oninput=e=>{row.proposed=e.target.value;renderList();};
    }
    m._renderList=renderList; m._renderEditor=renderEditor;
    m._selectTmdb=(row, match)=>{row.fields.title=match.title;if(match.year)row.fields.year=match.year;row.note="Titre TMDB sélectionné"+(match.year?" — année "+match.year:" — année absente de la fiche");row.proposed=format(row);renderEditor();renderList();};
    $("#rename-filter",m).oninput=renderList;
    $("#rename-all",m).onclick=()=>{for(const id of m._rows.keys())m._selected.add(id);renderList();};
    $("#rename-none",m).onclick=()=>{m._selected.clear();renderList();};
    $("#rename-bulk",m).onclick=()=>{
        const src=m._rows.get(m._current); if(!src)return;
        for(const id of m._selected){const row=m._rows.get(id);if(row.fields.kind!==src.fields.kind)continue;
            for(const key of ["language","source","platform","group"])row.fields[key]=src.fields[key];if(row.fields.kind==="video")row.fields.source_status="choisie manuellement";
            row.proposed=format(row);
        }renderEditor();renderList();
    };
    $("#rename-apply",m).onclick=()=>{
        const rows=[...m._selected].map(id=>m._rows.get(id));
        const incomplete=rows.filter(row=>!complete(row));
        if(incomplete.length){alertModal("Informations manquantes", `${incomplete.length} fichier(s) à compléter avant de renommer. Vérifiez les champs ou désélectionnez-les.`);return;}
        modal({title:"Confirmer le renommage",wide:true,body:`<p>${rows.length} fichier(s). Vérifiez les noms et assurez-vous qu’ils ne sont pas utilisés par un torrent en cours de partage.</p><div class="rename-preview">${rows.map(row=>`<p>${esc(row.original)}<br><b>${esc(row.proposed)}</b></p>`).join("")}</div>`,
            actions:[["Annuler"],["Appliquer",async()=>{
                m._renamePhase="applying";updateButton();
                $(".rename-workspace",m).inert=true;
                if(!await call("renameReply",JSON.stringify(Object.fromEntries(rows.map(row=>[row.id,row.proposed]))))){m._renamePhase="ready";$(".rename-workspace",m).inert=false;updateButton();}
            },"primary"]]});
    };
    const started=await call("renameLocalMedia",isRemote(ui.explorer.path)?"":(ui.explorer.path||""),S.tmdb_key_input||"");
    if(!started){m.dataset.kind="";closeModal(m);}
}

function renameEvent(event) {
    const m=$$("#modal-host .modal").find(el=>el.dataset.kind==="rename");
    if(!m)return;
    const status=$("#rename-status",m), progress=$("#rename-progress",m);
    if(event.type==="tmdb_status"){ $("#rename-tmdb-status",m).textContent=event.text; }
    else if(event.type==="tmdb_results"){
        m._renamePhase="ready";m._renderEditor();m._renderList();
        const row=m._rows.get(event.id);
        if(row && event.results?.length){row.fields.tmdb_candidates=event.results;m._renderEditor();}
        if(event.error || !event.results?.length){alertModal("TMDB",event.error||"Aucun résultat.");return;}
        const choice=modal({title:"Choisir la fiche TMDB",body:event.results.map((match,i)=>`<label class="field"><input type="radio" name="rename-match" value="${i}" ${i===0?"checked":""}> ${esc(match.title)} (${esc(match.year||"?")}) — ${esc(match.original)}</label>`).join(""),actions:[["Annuler"],["Utiliser",()=>{m._selectTmdb(row,event.results[Number($("input:checked",choice).value)]);},"primary"]]});
    }
    else if(event.type==="row"){
        m._rows.set(event.row.id,event.row);
        progress.max=event.total;progress.value=event.done;status.textContent=`Analyse ${event.done} / ${event.total}`;
        if(m._current===null){m._current=event.row.id;m._renderEditor();}
        m._renderList();
    }else if(event.type==="empty"){
        m._emptyText=event.text;
    }else if(event.type==="ready"){
        m._renamePhase="ready";progress.hidden=true;
        status.textContent=m._rows.size
            ? `${m._rows.size} fichier(s) — sélectionnez les fichiers à renommer.`
            : (m._emptyText || "Aucun média à renommer dans ce dossier.");
        m._renderList();
    }else if(event.type==="error"){
        m._renamePhase="ready";status.textContent=event.text;$(".rename-workspace",m).inert=false;m._renderList();
    }else if(event.type==="complete"){
        status.textContent=event.text;
    }else if(event.type==="done"){
        m._renamePhase="done";$("#rename-apply",m).disabled=true;
        if(ui.explorer.path&&!isRemote(ui.explorer.path))openDir(ui.explorer.path,false);
    }
}

function modal({ title, body, actions = [["Fermer"]], wide = false }) {
    const host = $("#modal-host");
    const el = document.createElement("div");
    el.className = `modal${wide ? " modal--wide" : ""}`;
    el.setAttribute("role", "dialog");
    el.setAttribute("aria-modal", "true");
    el.innerHTML = `<header class="modal__head"><h3>${esc(title)}</h3><button class="icon-btn" data-close title="Fermer">${icon("x")}</button></header>
        <div class="modal__body">${body}</div>
        <footer class="modal__foot">${actions.map(([label, , kind = "ghost"], i) => `<button class="btn btn--${kind.split(" ")[0]} ${kind.includes("left") ? "left" : ""}" data-a="${i}">${esc(label)}</button>`).join("")}</footer>`;
    host.append(el);
    ui.modalDepth += 1;
    $("#scrim").hidden = false;
    syncSite();
    $("[data-close]", el).onclick = () => closeModal(el);
    $$("[data-a]", el).forEach((b) => b.onclick = async () => {
        const fn = actions[Number(b.dataset.a)][1];
        const keep = fn ? await fn() === false : false;
        if (!keep) closeModal(el);
    });
    setTimeout(() => ($("input:not([type=checkbox]), select, textarea", el) || $(".btn--primary", el))?.focus(), 30);
    return el;
}

function closeModal(el) {
    if (!el || !el.isConnected) return;
    if (el.dataset.kind === "create" && el._creating) { send("createCancel"); return; }
    if (el.dataset.kind === "rename") {
        if (el._renamePhase === "applying") return;
        if (el._renamePhase !== "done") send("renameAbort");
    }
    el.remove();
    ui.modalDepth = Math.max(0, ui.modalDepth - 1);
    if (!ui.modalDepth) $("#scrim").hidden = true;
    syncSite();
    if (ui.screen === "guide" && el.dataset.editRow) offerGuideClientPreparation();
}

function topModal() { const all = $$("#modal-host .modal"); return all[all.length - 1]; }

function alertModal(title, message) {
    modal({ title, body: `<p style="white-space:pre-line">${esc(message)}</p>`, actions: [["OK", null, "primary"]] });
}

function toast(message, level = "info", buttons = [], timeout = 5200) {
    const el = document.createElement("div");
    el.className = `toast toast--${level}`;
    const name = level === "ok" ? "check" : level === "warn" || level === "error" ? "warn" : "spark";
    el.innerHTML = `${icon(name)}<div class="toast__body"><span>${esc(message)}</span>${buttons.length ? `<div class="row">${buttons.map(([l], i) => `<button class="btn btn--sm ${i ? "btn--ghost" : "btn--primary"}" data-b="${i}">${esc(l)}</button>`).join("")}</div>` : ""}</div>`;
    const remove = () => { el.classList.add("is-out"); setTimeout(() => el.remove(), 260); };
    $$("[data-b]", el).forEach((b) => b.onclick = () => { buttons[Number(b.dataset.b)][1]?.(); remove(); });
    $("#toasts").append(el);
    if (timeout) setTimeout(remove, timeout);
}

/* ------------------------------------------------------------------ Événements */

function onEvent(e) {
    if (e.type === "publish_done") {
        if (e.fulfilled_request && ui.screen !== "guide") toast(requestFulfilment);
        if (e.closed_requests?.length) offerRequestRetry(e.closed_requests);
    }
    // Le mode guidé suit les mêmes événements que le bureau ; il en traite
    // quelques-uns à sa façon et laisse passer tous les autres.
    if (e.type === "scan_started") nfoAudioSuggestions.clear();
    if (ui.screen === "guide" && guideEvent(e)) return;
    switch (e.type) {
    case "log": addLog(e); break;
    case "rename_event": renameEvent(e.event); break;
    case "toast": toast(e.message, e.level); break;
    case "alert": alertModal(e.title, e.message); break;
    case "window_state":
        document.body.classList.toggle("is-max", e.maximized);
        document.body.classList.toggle("is-full", e.fullscreen);
        setTimeout(syncSite, 50);
        break;
    case "escape": {
        const m = topModal();
        if (m) closeModal(m);
        else if (!$("#ctx").hidden) $("#ctx").hidden = true;
        else if (!$("#start-menu").hidden) closeMenu();
        else if (!$("#journal").hidden) toggleJournal(false);
        else if (ui.siteWindow) closeSiteWindow();
        else if (!$("#sheet").hidden) closeSheet();
        break;
    }
    case "site_url": showSiteUrl(e.url); break;
    case "site_loading": $$("[data-load]").forEach((el) => el.classList.toggle("is-on", e.loading)); break;
    case "site_session":
        ui.siteSession = e.state;
        if (e.state === "connecte" && ui.pendingSitePage) {
            ui.pendingSitePage = false;
            send("siteCommand", "pending");
        }
        if (e.state !== "connecte" && ui.autoState === "idle") ui.autoDeclined = false;
        renderAuto();
        break;
    case "site_scope_missing":
        toast("Le site n'a pas pu être connecté avec ce jeton. Sur le site, dans Paramètres › Accès, cliquez sur « Autoriser l'ouverture du site » pour ce jeton, ou utilisez la connexion automatique.", "warn", [], 12000);
        break;
    case "site_changed": ui.site = e.site; S.site = e.site; $("#sitewin-title").textContent = `Site Veldra : ${hostOf(e.site)}`; toast(`Site : ${e.site}`, "ok"); break;
    case "autologin":
        ui.autoState = e.state;
        ui.autoMessage = e.message || "";
        renderAuto();
        break;
    case "connecting":
        $("#token-submit").disabled = true;
        $("#token-submit").innerHTML = `<span class="spinner"></span>Connexion…`;
        break;
    case "connected":
        ui.connected = true;
        ui.username = e.username;
        ui.role = e.role;
        ui.site = e.site;
        ui.blocked = e.blocked;
        ui.connStatus = e.status;
        S.categories = e.categories;
        ui.autoState = "idle";
        $("#token").value = "";
        $("#token-submit").disabled = false;
        $("#token-submit").textContent = "Se connecter";
        modeLine();
        refreshChip();
        if (ui.bootDone && ui.screen === "login") {
            showScreen(homeScreen());
            toast(`Bienvenue ${e.username || ""}.`.replace(" .", "."), "ok");
        }
        if (e.blocked) toast(e.blocked, "warn", [], 9000);
        break;
    case "connect_failed":
        $("#token-submit").disabled = false;
        $("#token-submit").textContent = "Se connecter";
        if (ui.autoState !== "idle") { ui.autoState = "error"; ui.autoMessage = e.message; renderAuto(); }
        if (ui.bootDone) { if (ui.screen === "login") loginError(e.message); else alertModal("Connexion impossible", e.message); }
        else setTimeout(() => loginError(e.message), 900);
        break;
    case "disconnected":
        ui.connected = false;
        ui.username = "";
        ui.blocked = "";
        S.categories = e.categories;
        S.has_saved_token = S.remember_token;
        modeLine();
        refreshChip();
        showScreen("login");
        break;
    case "token_forgotten":
        S.remember_token = false; S.auto_connect = false; S.has_saved_token = false;
        $("#saved-box").hidden = true;
        $("#remember").checked = false;
        $("#autoconnect").checked = false;
        break;
    case "scan_started":
        ui.scanPack = e.pack_kind || "";
        S.pack_kind = ui.scanPack;
        setFolder(e.folder);
        S.data_dir = e.data_dir;
        ui.scanFolder = e.folder;
        $("#empty-message").textContent = "Analyse en cours…";
        $("#empty-create").hidden = true;
        $("#empty-content").hidden = true;
        ui.rows.clear(); ui.order = []; closeSheet(); renderRows();
        $("#scan-progress").hidden = false;
        $("#scan-progress i").style.width = "4%";
        break;
    case "scan_progress": $("#scan-progress i").style.width = `${Math.max(4, (100 * e.done) / Math.max(1, e.total))}%`; break;
    case "rows": appendRows(e.rows); break;
    case "row_updated": updateRow(e.row); break;
    case "scan_done":
        $("#scan-progress").hidden = true;
        $("#empty-message").textContent = e.cancelled ? "Analyse arrêtée." : "Aucun résultat pour cette analyse.";
        if (!e.cancelled && (e.total === 0 || (ui.scanPack === "Série complète" && e.total === e.filtered)) && ui.scanFolder) {
            const folder = ui.scanFolder;
            const name = displayPath(folder).split(/[\\/]/).filter(Boolean).pop() || displayPath(folder);
            $("#empty-message").textContent = ui.scanPack === "Série complète" ? `Aucun torrent intégral dans « ${name} ». Créez un seul torrent contenant toutes les saisons.` : `Aucun .torrent dans « ${name} ».`;
            $("#empty-create").hidden = false;
            $("#empty-content").hidden = false;
            $("#empty-content").onclick = () => folderContentsModal(folder);
            if (ui.scanPack === "Série complète") folderContentsModal(folder);
            $("#empty-create").onclick = () => createModal({ source: folder, output: folder, integral: ui.scanPack === "Série complète" });
        }
        if (e.cancelled) { toast(`Analyse arrêtée : ${e.done} fichier(s) analysé(s).`, "warn"); break; }
        toast(e.ready ? `${e.ready} torrent(s) prêt(s)${e.errors + e.invalid ? `, ${e.errors + e.invalid} à corriger` : ""}.` :
            `Analyse terminée : ${e.done} fichier(s), aucun prêt à publier.`, e.ready ? "ok" : "warn");
        break;
    case "status": {
        ui.status = e;
        const btn = $("#publish-btn");
        btn.disabled = !e.can_publish;
        $("#publish-label").textContent = e.sendable ? `Publier ${e.sendable} torrent${e.sendable > 1 ? "s" : ""}` : "Publier";
        btn.title = !e.connected ? "Connectez-vous pour publier" : e.blocked ? e.blocked : "";
        $("#scan").disabled = e.scanning || e.publishing;
        $("#scan").textContent = e.scanning ? "Analyse…" : "Analyser";
        $("#stop-btn").hidden = !(e.publishing || e.scanning);
        $("#stop-btn").textContent = e.scanning ? "Arrêter l'analyse" : "Arrêter";
        $("#client-btn").disabled = Boolean(e.scanning || e.publishing || e.tool);
        $("#status-line").textContent = e.publishing ? "Publication en cours…" : e.scanning ? "Analyse en cours…" :
            e.tool === "client" ? "Envoi au client…" : e.tool === "nfo" ? "Création du NFO…" : e.tool === "create" ? "Création sur la seedbox…" :
            e.total ? `${e.sendable} prêt(s) sur ${e.total}` : (ui.connected ? `Connecté à ${hostOf(ui.site)}` : "Hors ligne : simulation");
        if (e.blocked !== undefined && ui.connected) { ui.blocked = e.blocked; modeLine(); }
        break;
    }
    case "publish_started":
        $("#publish-progress").hidden = false;
        $("#publish-progress .progress i").style.width = "2%";
        $("#publish-text").textContent = `0 / ${e.total}`;
        break;
    case "publish_progress":
        $("#publish-progress .progress i").style.width = `${(100 * (e.index - 1)) / e.total}%`;
        $("#publish-text").textContent = `${e.index} / ${e.total} : ${e.name}`;
        break;
    case "publish_done":
        $("#publish-progress .progress i").style.width = "100%";
        setTimeout(() => { $("#publish-progress").hidden = true; }, 1200);
        modal({
            title: e.stopped ? "Publication arrêtée" : "Publication terminée",
            body: `<p>${esc(e.summary.charAt(0).toUpperCase() + e.summary.slice(1))}.</p><p>Rapport : <strong>${esc(e.report)}</strong></p>`,
            actions: [["Voir le journal", () => toggleJournal(true), "ghost left"], ["OK", null, "primary"]],
        });
        break;
    case "create_needs_confirm": {
        const m = $$("#modal-host .modal").find((x) => x.dataset.kind === "create");
        modal({
            title: "Sans adresse d'annonce ?",
            body: `<p>${ui.connected ? "Le site n'a pas fourni d'adresse d'annonce pour votre compte" : "Vous n'êtes pas connecté"} : le .torrent n'en aura pas. Continuer quand même ?</p>`,
            actions: [["Annuler"], ["Continuer", () => m?._go(true), "primary"]],
        });
        break;
    }
    case "create_started": {
        const m = $$("#modal-host .modal").find((x) => x.dataset.kind === "create");
        if (m) { m._creating = true; $("#c-progress", m).hidden = false; $(".btn--primary", m).disabled = true; $("[data-a='0']", m).textContent = "Annuler la création"; $$(".modal__body input, .modal__body button", m).forEach(b => b.disabled = true); }
        break;
    }
    case "create_cancelling": {
        const m = $$("#modal-host .modal").find(x => x.dataset.kind === "create");
        if (m) { $("[data-a='0']", m).disabled = true; $("#c-text", m).textContent = "Annulation en cours…"; }
        break;
    }
    case "create_progress": {
        const m = $$("#modal-host .modal").find((x) => x.dataset.kind === "create");
        if (m) {
            const bar = $("#c-bar", m);
            // Taille inconnue : une barre qui va et vient dit « ça travaille »,
            // là où une barre à zéro dit « c'est planté ».
            bar.parentElement.classList.toggle("is-busy", Boolean(e.busy));
            bar.style.width = e.busy ? "" : `${e.percent}%`;
            $("#c-text", m).textContent = `${e.index}/${e.count} : ${e.name}${e.text ? ` — ${e.text}` : ""}`;
        }
        break;
    }
    case "create_done": {
        const m = $$("#modal-host .modal").find((x) => x.dataset.kind === "create");
        const integral = Boolean(m?._integral);
        if (m) m._creating = false;
        closeModal(m);
        if (e.cancelled) toast("Création annulée. Les fichiers médias sont conservés.", "ok");
        if (e.errors.length) alertModal("Certains .torrent n'ont pas été créés", e.errors.join("\n"));
        if (e.made && !e.auto_scan) modal({
            title: `${e.made} .torrent créé${e.made > 1 ? "s" : ""}`,
            body: `<p>Dans <strong>${esc(displayPath(e.output))}</strong>. Les analyser maintenant ?</p>`,
            actions: [["Plus tard"], ["Analyser", () => {
                startScan(e.output, { data_dir: e.data_parent || e.output, created_files: e.files || [], recursive: false, ...(integral ? { pack_kind: "Série complète", category: "series" } : {}) });
            }, "primary"]],
        });
        if (ui.explorer.path === e.output) openDir(e.output, false);
        break;
    }
    case "update_available":
        ui.pendingUpdate = e;
        $("#update-pill").hidden = false;
        $("#update-pill").textContent = `Version ${e.version} disponible`;
        toast(`La version ${e.version} de Veldra Upload est disponible.`, "info", [["Voir", () => updateModal(e)]], 9000);
        break;
    case "update_none": toast(`Vous avez la dernière version (${e.version}).`, "ok"); break;
    case "update_progress": {
        const bar = $("#u-bar");
        if (bar) { bar.style.width = `${e.percent}%`; $("#u-text").textContent = `Téléchargement… ${e.percent} %`; }
        break;
    }
    case "update_error":
        $$("#modal-host .modal").filter((x) => x.dataset.kind === "update").forEach(closeModal);
        alertModal("Mise à jour", e.message);
        break;
    case "update_installed":
        $$("#modal-host .modal").filter((x) => x.dataset.kind === "update").forEach(closeModal);
        $("#update-pill").hidden = true;
        modal({
            title: `Version ${e.version} installée`,
            body: "<p>Son empreinte a été vérifiée. Redémarrer Veldra Upload maintenant ?</p>",
            actions: [["Plus tard"], ["Redémarrer", () => send("restartApp"), "primary"]],
        });
        break;
    case "directory_result": {
        const resolve = pendingDirectories.get(e.request_id);
        if (resolve) {
            pendingDirectories.delete(e.request_id);
            resolve(e.data);
        }
        break;
    }
    case "content_result": {
        const resolve = pendingContents.get(e.request_id);
        if (resolve) { pendingContents.delete(e.request_id); resolve(e.data); }
        break;
    }
    case "seedbox":
        seedboxEvent(e);
        if (e.state === "connected" && ui.screen === "guide") checkGuideFolder();
        break;
    case "client_health":
        G.clientHealth = e.state;
        if (ui.screen === "guide" && G.phase === "open") renderGuide();
        break;
    case "client_state": {
        S.client = e.client;
        if (ui.screen === "guide" && !e.quiet) send("probeClient");
        if (!S.client.type) { toast("Connexion au client oubliée.", "ok"); break; }

        // Les fenêtres ouvertes se remettent à jour : le bouton « Connecter le
        // client » disparaît, l'aide passe au client désormais joignable.
        $$("#modal-host .modal").forEach((el) => el._sync?.());

        // Un envoi en cours a sa propre fenêtre, qui affiche sa progression :
        // on ne la referme pas sous ses pieds.
        if (e.quiet) break;

        $$("#modal-host .modal").forEach((el) => { if (el.dataset.kind === "client") closeModal(el); });

        // La connexion venait d'être demandée pour aller plus loin : reprendre
        // là où l'on en était, sinon l'écran reste muet et l'on croit que rien
        // ne s'est passé.
        const creation = $$("#modal-host .modal").find((el) => el.dataset.kind === "create");

        if (creation && creation._go && creation._needsClient) creation._go(false);

        break;
    }
    case "tool_started": case "tool_progress": case "tool_done": toolEvent(e); break;
    case "confirm_quit":
        modal({
            title: "Quitter maintenant ?",
            body: "<p>Une opération est en cours. Elle sera arrêtée si possible ; l’application se fermera après la fin de l’opération, sans interrompre brutalement la connexion.</p>",
            actions: [["Continuer le travail", null, "primary"], ["Quitter quand même", () => send("forceQuit"), "danger"]],
        });
        break;
    case "quit_waiting":
        modal({title: "Fermeture en cours", body: "<p>Attente de l’arrêt des opérations et de la fermeture sécurisée de la Seedbox…</p>", actions: []});
        break;
    default: break;
    }
}


/* ------------------------------------------------------------- Mode guidé
   Le guide réutilise le moteur d'analyse, de création et de publication du bureau. */

const G = { phase: "open", busy: "", progress: 0, label: "", summary: null, createdScan: "",
    source: "", createOptions: null, titles: new Map(), excluded: new Set(), submitting: false };

/** Accord simple : « 1 fichier analysé », « 3 fichiers analysés ». */
function plural(n, one, many) { return `${n} ${n > 1 ? many : one}`; }


function homeScreen() { return (GUIDE_LIVRE && S.ui_mode !== "expert") ? "guide" : "desk"; }

function enterGuide(reset = true) {
    if (reset) { G.phase = ui.order.length ? "report" : "open"; G.summary = null; }
    showScreen("guide");
}

function guideCounts() {
    const counts = { ready: 0, fix: 0, sent: 0, ignored: 0, already: 0, total: ui.order.length };
    for (const id of ui.order) {
        const bucket = guideBucket(ui.rows.get(id));
        counts[bucket === "done" ? "sent" : bucket] += 1;
    }
    return counts;
}

function guideQuestions() {
    return ui.order.map((id) => ui.rows.get(id)).filter((row) => guideBucket(row) === "fix" && row.category_error);
}

function guideBucket(row) {
    if (row.status === "sent") return "done";
    if (row.status === "own_duplicate" || ui.status.already?.includes(row.id)) return "already";
    if (!row.editable || G.excluded.has(row.id)) return "ignored";
    return rowBucket(row);
}

function guideQuestion(row) {
    if (row.missing_audio) return "Choisir la langue audio";
    if (row.missing_technical?.length === 1) return `Renseigner « ${row.missing_technical[0]} »`;
    if (!row.category && row.video) return "Film ou série ?";
    if (!row.category) return "Choisir la catégorie";
    return row.category_error ? "Compléter les attributs obligatoires" : "Vérifier le blocage";
}

/** Événements traités à part en mode guidé. true = ne pas laisser passer. */
function guideEvent(e) {
    switch (e.type) {
    case "alert":
        if (G.phase !== "work") return false;
        if (G.createdScan) {
            const output = G.createdScan;
            G.createdScan = "";
            guideError(e.title, `${e.message}\nTorrent créé dans ${displayPath(output)}.`);
        } else {
            guideError(e.title, e.message);
        }
        return true;
    case "scan_started":
        ui.rows.clear(); ui.order = [];
        ui.status.already = [];
        ui.status.already_published = [];
        G.sourceIsFile = false;
        G.titles.clear(); G.excluded.clear();
        G.requestChoices = new Map();
        G.requests = [];
        G.preseedResult = "";
        G.offeredPreparation = false;
        setFolder(e.folder);
        S.data_dir = e.data_dir;
        ui.scanFolder = e.folder;
        G.phase = "work"; G.busy = "scan"; G.progress = 4; G.label = "Lecture des fichiers…";
        renderGuide();
        return true;
    case "scan_progress":
        G.progress = Math.max(4, (100 * e.done) / Math.max(1, e.total));
        G.label = `${e.done} fichier(s) sur ${e.total}`;
        guideProgress();
        return true;
    case "rows": case "row_updated":
        for (const row of (e.rows || [e.row])) {
            if (!ui.rows.has(row.id)) ui.order.push(row.id);
            ui.rows.set(row.id, row);
        }
        if (G.phase === "report") renderGuide();
        return true;
    case "scan_done":
        G.busy = "";
        if (G.createdScan) {
            const output = G.createdScan;
            G.createdScan = "";
            if (!e.cancelled && e.total === 0) {
                guideError("Torrent introuvable à l’analyse",
                    `Vérifiez que le fichier .torrent est toujours dans ${displayPath(output)}.`);
                return true;
            }
        }
        if (ui.order.length === 0 && (e.cancelled || e.total > 0)) {
            guideError(e.cancelled ? "Analyse arrêtée" : "Aucun torrent retenu",
                e.cancelled ? "Relancez l’analyse pour reprendre la préparation."
                    : "Vérifiez les filtres dans les réglages de l’analyse et choisissez le dossier qui contient les fichiers .torrent.");
            return true;
        }
        // Aucun .torrent : le dossier contient sans doute les médias eux-mêmes.
        // On propose de les créer plutôt que d'annoncer un échec.
        G.source = !e.cancelled && e.total === 0 ? ui.scanFolder : "";
        G.phase = G.source ? "create" : "report";
        renderGuide();
        if (G.phase === "report" && ui.connected) {
            const selection = G.requestChoices;
            loadPublicationRequests().then((requests) => {
                if (G.requestChoices !== selection) return;
                G.requests = requests;
                if (ui.screen === "guide" && G.phase === "report" && requests.length) renderGuide();
            });
        }
        return true;
    case "create_needs_confirm":
        if (!G.createOptions) return false;
        G.phase = "create"; G.busy = "";
        renderGuide();
        modal({
            title: "Créer un torrent sans adresse d’annonce ?",
            body: "<p>Connectez-vous à Veldra pour utiliser l’adresse d’annonce de votre compte.</p>",
            actions: [["Annuler"], ["Créer sans adresse d’annonce", () =>
                startGuideCreate({ ...G.createOptions, without_announce: true }), "primary"]],
        });
        return true;
    case "create_progress":
        if (G.busy !== "create") return false;
        G.progress = e.percent;
        G.label = `${e.index}/${e.count} · ${e.name} · ${e.text}`;
        guideProgress();
        return true;
    case "create_done": {
        const expected = G.expectedTorrent;
        G.expectedTorrent = "";
        G.createOptions = null;
        // La fermeture de la fenêtre vit dans la branche générale, que le mode
        // guidé n'atteint jamais : sans cela l'écran suivant s'affiche
        // derrière, et il faut fermer à la main pour le découvrir.
        const fenetre = $$("#modal-host .modal").find((x) => x.dataset.kind === "create");

        if (fenetre) {
            fenetre._creating = false;
            closeModal(fenetre);
        }

        if (!e.made && !e.cancelled && e.errors?.length) {
            guideError("Création impossible", e.errors.join("\n"));
            return true;
        }
        if (e.errors && e.errors.length) alertModal("Certains .torrent n'ont pas été créés", e.errors.join("\n"));
        if (e.made && expected && (e.files?.length !== 1 || e.files[0] !== expected)) {
            guideError("Le torrent créé ne correspond pas au fichier choisi",
                `Attendu : ${expected}\nReçu : ${(e.files || []).join(", ")}`);
            return true;
        }
        if (e.made) {
            G.createdScan = e.output;
            G.phase = "work";
            G.busy = "scan";
            G.progress = 0;
            G.label = "Ouverture du torrent créé…";
            renderGuide();
            if (!e.auto_scan && !startScan(e.output, { data_dir: e.data_parent || e.output, created_files: e.files || [], recursive: false, limit: 0, visibility: "all" })) {
                G.createdScan = "";
                guideError("Torrent créé, analyse indisponible",
                    `Le torrent est dans ${displayPath(e.output)}. Ouvrez-le pour reprendre la préparation.`);
            }
        } else {
            G.phase = G.source ? "create" : "open";
            G.busy = "";
            renderGuide();
        }

        return true;
    }
    case "publish_started":
        G.summary = null;
        G.clientResult = "";
        G.phase = "work"; G.busy = "publish"; G.progress = 2; G.label = `0 sur ${e.total}`;
        renderGuide();
        return true;
    case "publish_progress":
        G.progress = (100 * (e.index - 1)) / Math.max(1, e.total);
        G.label = `${e.index} sur ${e.total} : ${e.name}`;
        guideProgress();
        return true;
    case "publish_done":
        // Le bilan arrive aussi après un refus du site.
        if (G.phase !== "error") G.phase = "done";
        G.busy = "";
        G.summary = e;
        renderGuide();
        return true;
    case "status": {
        // Laissé passer : le bureau tient ses propres boutons à jour, pour
        // qu'un passage en mode expert ne trouve pas un écran figé.
        const changedAlready = ["already", "already_published"].some(key =>
            (ui.status[key] || []).join(",") !== (e[key] || []).join(","));
        ui.status = e;
        if (G.phase === "report") {
            if (changedAlready) renderGuide();
            else { guideFoot(); guideWire(); }
            offerGuideClientPreparation();
        } else if (G.phase === "done" || G.phase === "open") {
            renderGuide();
        }
        return false;
    }
    default:
        return false;
    }
}

function guideProgress() {
    const bar = $("#g-progress i");
    if (bar) bar.style.width = `${G.progress}%`;
    const label = $("#g-label");
    if (label) label.textContent = G.label;
}

function renderGuide() {
    const who = $("#g-who");
    if (who) {
        who.textContent = ui.connected
            ? `${ui.username || ""}${S.seedbox?.connected ? " · seedbox connectée" : ""}`
            : "Hors ligne : simulation, rien n'est envoyé";
    }
    const disconnect = $("#g-seedbox-off");
    if (disconnect) disconnect.hidden = !S.seedbox?.connected;
    guideSteps();
    const main = $("#g-main");
    if (!main) return;
    if (main.dataset.phase !== G.phase) main.scrollTop = 0;
    main.dataset.phase = G.phase;
    if (G.phase === "error") main.innerHTML = guideErrorHtml();
    else if (G.phase === "open") main.innerHTML = guideOpenHtml();
    else if (G.phase === "work") main.innerHTML = guideWorkHtml();
    else if (G.phase === "create") main.innerHTML = guideCreateHtml();
    else if (G.phase === "done") main.innerHTML = guideDoneHtml();
    else main.innerHTML = guideReportHtml();
    guideFoot();
    guideWire();
}

function guideSteps() {
    const steps = $("#g-steps");
    if (!steps) return;
    const at = G.phase === "open" || G.phase === "create" ? 0 : G.phase === "done" ? 2 : 1;
    const labels = ["Ouvrir et créer", "Préparer", "Publier"];
    steps.innerHTML = labels.map((label, i) =>
        `${i ? `<li class="guide__bar" aria-hidden="true"></li>` : ""}<li class="guide__step${i === at ? " is-on" : i < at ? " is-done" : ""}">${i + 1} · ${label}</li>`).join("");
}

async function checkGuideFolder() {
    const folder = S.data_dir || S.folder;
    if (!folder) G.folderHealth = "À choisir";
    else if (isRemote(folder) && !S.seedbox?.connected) G.folderHealth = "Seedbox à connecter";
    else {
        G.folderHealth = "Vérification en cours";
        const result = await listDirectory(folder);
        if (folder !== (S.data_dir || S.folder)) return;
        G.folderHealth = result.error ? "Dossier inaccessible" : "Dossier accessible";
    }
    if (ui.screen === "guide" && G.phase === "open") renderGuide();
}

function guideOpenHtml() {
    const clientHealth = { absent: "À configurer", checking: "Vérification en cours", connected: "Connexion vérifiée",
        unavailable: "Connexion à vérifier" };
    const health = [
        ["Site Veldra", ui.connected ? hostOf(ui.site) + " · connecté" : "À connecter"],
        ["Droits de publication", ui.connected ? ui.blocked || "Publication autorisée" : "À vérifier à la connexion"],
        ["Client BitTorrent", clientHealth[G.clientHealth] || "À vérifier"],
        ["Dossier de données", G.folderHealth || "À choisir"],
    ];
    return `<div>
            <h1 class="guide__title">Ouvrez un fichier ou un dossier.</h1>
            <p class="guide__lead">Choisissez une vidéo, un fichier .torrent ou un dossier contenant les fichiers à publier.</p>
        </div>
        <button type="button" class="guide__drop" id="g-pick">
            ${icon("folder")}
            <b>Choisir le dossier…</b>
            <span>Veldra reconnaît les .torrent comme les fichiers vidéo</span>
        </button>
        <div class="guide__row">
            <button type="button" class="btn btn--ghost" id="g-file">Fichier sur ce PC…</button>
            <button type="button" class="btn btn--ghost" id="g-nas">${icon("server")}Ouvrir un dossier NAS</button>
            ${S.seedbox?.connected
                ? `<button type="button" class="btn btn--ghost" id="g-remote">${icon("server")}Fichier ou dossier sur la seedbox…</button>
                   <span class="guide__hint">${esc(S.seedbox.label || "Seedbox")} connectée.</span>`
                : `<button type="button" class="btn btn--ghost" id="g-seedbox">${icon("server")}Connecter une seedbox</button>
                   <span class="guide__hint">Pour publier depuis un serveur distant plutôt que depuis ce PC.</span>`}
            ${S.client?.type
                ? `<span class="guide__hint">Client BitTorrent : ${esc((S.client.types || {})[S.client.type] || S.client.type)}.</span>`
                : `<button type="button" class="btn btn--ghost" id="g-client">${icon("download")}Connecter un client BitTorrent</button>
                   <span class="guide__hint">Pour la mise en seed, et pour faire calculer les .torrent par la seedbox.</span>`}
        </div>
        <div class="guide__card">
            <span class="guide__kicker">État de la préparation</span>
            <div class="guide__auto">${health.map(([label, note]) =>
                `<span class="guide__line">${esc(label)} <em>${esc(note)}</em></span>`).join("")}</div>
        </div>`;
}

function guideWorkHtml() {
    const title = { publish: "Publication en cours…", create: "Création des torrents…", scan: "Analyse des publications…" };
    return `<div>
            <h1 class="guide__title">${title[G.busy] || title.scan}</h1>
        </div>
        <div class="guide__card">
            <div class="guide__progress" id="g-progress"><i style="width:${G.progress}%"></i></div>
            <span class="guide__hint" id="g-label">${esc(G.label)}</span>
        </div>`;
}

function guideCreateHtml() {
    const client = S.client;
    const clientMethod = isRemote(G.source) && client?.configured && ["qbittorrent", "rutorrent"].includes(client.type);
    return `<div>
            <h1 class="guide__title">Créer les torrents</h1>
            <p class="guide__lead">L’analyse démarre après la création.</p>
        </div>
        <div class="guide__card">
            <span>${esc(displayPath(G.source))}</span>
            ${clientMethod ? `<label class="field"><span class="field__label">Créer avec</span>
                <select class="input" id="g-create-method">
                    <option value="seedbox"${G.createMethod !== client.type ? " selected" : ""}>Seedbox (SFTP)</option>
                    <option value="${client.type}"${G.createMethod === client.type ? " selected" : ""}>${esc(client.types?.[client.type] || client.type)}</option>
                </select>
            </label>` : ""}
            ${G.sourceIsFile ? "" : `<label class="check"><input type="checkbox" id="g-create-whole"><span>Créer un seul .torrent pour tout le dossier (saisons incluses)</span></label>`}
            <button type="button" class="link" id="g-create-settings">Options avancées de création</button>
        </div>`;
}

function startGuideCreate(options) {
    G.createOptions = options;
    G.expectedTorrent = options.expected_torrent || "";
    G.phase = "work"; G.busy = "create"; G.progress = 0; G.label = "Préparation des fichiers…";
    renderGuide();
    send("createStart", JSON.stringify(options));
}

function suggestedMovieFile(entries) {
    const videos = entries.filter(({ dir, name }) => !dir && /\.(mkv|mp4|m4v|avi|mov|wmv|webm|mpg|mpeg|ts|m2ts)$/i.test(name));
    const features = videos.filter(({ name }) => !/(?:^|[. _-])(?:sample|trailer|teaser)(?=[. _-])/i.test(name));
    if (features.length !== 1) return "";
    const [file] = features;
    return /(?:^|[. _-])(?:S\d{1,3}[. _-]*E\d+|\d{1,3}x\d{2,3})/i.test(file.name) ? "" : file.path;
}

function shouldCreateSeparately(entries) {
    const payload = entries.filter(({ name }) => !name.startsWith(".") &&
        !/\.(?:torrent(?:\.tmp)?|nfo|srt|ass|sub|jpg|jpeg|png)$/i.test(name));
    if (payload.length < 2) return false;
    const seasons = payload.map(({ dir, name }) => {
        const episode = !dir && /^(.*?)[. _-]+(?:S(\d{1,3})[. _-]*E\d+|(\d{1,3})x\d{2,3})/i.exec(name);
        return episode ? episode[1].toLowerCase().replace(/[. _-]+/g, " ") + "/" + Number(episode[2] || episode[3]) : "";
    });
    return !seasons[0] || seasons.some((season) => season !== seasons[0]);
}

function guideGroup(row) {
    if (row.category === "films") return "Films";
    if (row.category === "series") return "Séries";
    if (row.category === "livres-bd") return "Livres et BD";
    return !row.category && row.video ? "Films ou séries à identifier" : "Autres";
}

function guideError(title, message) {
    G.error = { title, message };
    G.summary = null;
    G.phase = "error";
    G.busy = "";
    renderGuide();
}

function guideErrorHtml() {
    return `<div role="alert">
            <h1 class="guide__title">${esc(G.error.title)}</h1>
            <p class="guide__lead guide__message">${esc(G.error.message)}</p>
        </div>
        <div class="guide__card">
            ${G.summary ? `<b>${esc(G.summary.summary)}</b>` : ""}
            ${G.summary?.report ? `<span class="guide__hint">Rapport : ${esc(G.summary.report)}</span>` : ""}
            <span>Consultez le journal pour vérifier les opérations effectuées avant de réessayer.</span>
        </div>`;
}

function guideReportHtml() {
    const c = guideCounts();
    const rows = ui.order.map((id) => ui.rows.get(id));
    const groups = [
        ["fix", "À compléter", true],
        ["ready", "Prêts à publier", true],
        ["done", "Déjà traitées", ""],
    ];
    const ignored = rows.filter((row) => ["ignored", "already"].includes(guideBucket(row)));
    return `<div>
            <h1 class="guide__title">Relisez vos publications.</h1>
            <p class="guide__lead">${plural(c.ready, "publication prête", "publications prêtes")} · ${c.fix} à compléter · ${ignored.length} ignoré(s).</p>
            ${ui.status.blocked ? `<p class="notice notice--warn">${esc(ui.status.blocked)}</p>` : ""}
            <p class="guide__hint">${ui.connected ? `Les torrents seront déposés en attente sur ${esc(hostOf(ui.site))}.` : "Connectez-vous à Veldra pour publier."}</p>
            ${G.preseedResult ? `<p class="guide__hint" role="status">${esc(G.preseedResult)}</p>` : ""}
        </div>
        ${ignored.length ? `<details class="guide__card"><summary>${plural(ignored.length, "torrent ignoré", "torrents ignorés")}</summary>
            ${ignored.map((row) => `<div class="guide__q"><div><b>${esc(row.file)}</b><small>${esc(
                guideBucket(row) === "already" ? "Déjà traité" : row.editable ? "Groupe écarté pour cet envoi" : row.warning || "Fichier illisible"
            )}</small></div>
                ${guideBucket(row) === "already" && row.editable && ui.status.already_published?.includes(row.id) ? `<button type="button" class="btn btn--ghost btn--sm" data-seed-existing="${row.id}">Envoyer au client BitTorrent</button>` : ""}
            </div>`).join("")}</details>` : ""}
        <div class="guide__row">${[...new Set(rows.filter((row) => row.editable).map(guideGroup))].map((group) => {
            const members = rows.filter((row) => guideGroup(row) === group &&
                ["ready", "fix", "ignored"].includes(guideBucket(row)) && row.editable);
            if (!members.length) return "";
            const excluded = members.every((row) => G.excluded.has(row.id));
            return `<label class="check"><input type="checkbox" data-guide-group="${esc(group)}"${excluded ? "" : " checked"}>
                <span>${esc(group)} (${members.length})</span></label>`;
        }).join("")}</div>
        ${groups.map(([bucket, label, action]) => {
            const items = rows.filter((row) => guideBucket(row) === bucket);
            if (!items.length) return "";
            return `<section class="guide__card${bucket === "fix" ? " guide__card--todo" : ""}">
                <span class="guide__kicker">${label} (${items.length})</span>
                ${Object.entries(Object.groupBy(items, guideGroup)).map(([group, members]) => `
                    <h3>${esc(group)} (${members.length})</h3>${members.map((row) => {
                    const details = [row.file, row.category, row.attrs, row.size, row.seed].filter(Boolean).join(" · ");
                    const title = guideConfirmedTitle(row) || row.title;
                    return `<div class="guide__q">
                        <div><b>${esc(title || row.file)}</b><small>${esc(details)}</small>
                            ${row.warning ? `<span>${esc(row.warning)}</span>` : ""}
                            ${row.tmdb_note ? `<small>${esc(row.tmdb_note)}</small>` : ""}
                            ${bucket === "ready" ? requestSelect(`g-request-${row.id}`, G.requests || [], row, G.requestChoices?.get(row.id)) : ""}
                            ${existingVersionsHtml(row.existing_versions, row)}
                            ${bucket === "ready" && row.suggested ? `
                                <small>Titre actuel · ${esc(row.title)}</small><small>Titre proposé · ${esc(row.suggested)}</small>
                                ${row.suggested === row.title ? "<small>Le titre actuel correspond à la proposition Veldra.</small>"
                                    : `<button type="button" class="link" data-title="${row.id}">${title === row.suggested ? "Garder le titre actuel" : "Utiliser le titre proposé"}</button>`}` : ""}
                        </div>
                        ${action ? `<div>${bucket === "ready" || row.category_error || row.place_taken
                            ? `<button type="button" class="btn btn--ghost btn--sm" data-fix="${row.id}">${bucket === "fix" ? esc(guideQuestion(row)) : "Modifier"}</button>` : ""}
                            ${S.tmdb_mode !== "off" && ["films", "series"].includes(row.category) ?
                                `<button type="button" class="link" data-tmdb="${row.id}">Choisir la fiche TMDB</button>` : ""}</div>` : ""}
                    </div>`;
                }).join("")}`).join("")}
            </section>`;
        }).join("")}
        <details class="guide__card"><summary>Rapport technique (facultatif)</summary>
            <button type="button" class="link" id="g-nfo">Créer un rapport NFO</button>
        </details>`;
}

function guideDoneHtml() {
    const e = G.summary || {};
    const c = guideCounts();
    const seed = G.clientResult ? "" : S.client?.configured
        ? `Envoyez les torrents publiés à ${(S.client.types || {})[S.client.type] || S.client.type} pour démarrer le partage.`
        : "Choisissez votre client BitTorrent pour partager les torrents publiés.";
    return `<div>
            <h1 class="guide__title">${e.stopped ? "Publication arrêtée" : "Bilan de la publication"}</h1>
            <p class="guide__lead">${esc(e.summary || "Aucun envoi confirmé.")}</p>
            ${e.own_duplicates?.length ? `<ul class="facts">${e.own_duplicates.map(label => `<li>${esc(label)}</li>`).join("")}</ul>` : ""}
            ${e.fulfilled_request ? `<p>${requestFulfilment}</p>` : ""}
            ${e.submitted_ids?.length && seed ? `<p class="guide__lead">${esc(seed)}</p>` : ""}
            ${e.submitted_ids?.length ? '<p class="guide__hint">Si la publication est en attente, le tracker doit voir votre compte en seed avant que le staff puisse la valider. La première annonce peut prendre un moment.</p>' : ""}
            ${G.clientResult ? `<p class="guide__hint" role="status">${esc(G.clientResult)}</p>` : ""}
        </div>
        <div class="guide__card">
            <span class="guide__kicker">Ce qui s'est passé</span>
            <div class="guide__stats">
                <span class="guide__stat"><b>${c.sent}</b><span>envoyées</span></span>
                <span class="guide__stat"><b>${c.ready}</b><span>encore prêtes</span></span>
                <span class="guide__stat"><b>${c.fix}</b><span>à compléter</span></span>
                <span class="guide__stat"><b>${c.total}</b><span>au total</span></span>
            </div>
            ${e.report ? `<span class="guide__hint">Rapport : ${esc(e.report)}</span>` : ""}
        </div>`;
}

function guideFoot() {
    const foot = $("#g-foot");
    if (!foot) return;
    const c = guideCounts();
    const sendable = c.ready;
    if (G.phase === "open") {
        foot.innerHTML = `<span class="guide__hint">Rien n'est envoyé tant que vous n'avez pas confirmé.</span>
            <span class="grow"></span>
            <button type="button" class="link" id="g-options">Réglages de l’analyse</button>
            <button type="button" class="link" id="g-hand">Créer un .torrent à la main</button>`;
    } else if (G.phase === "work") {
        foot.innerHTML = `<button type="button" class="btn btn--danger" id="g-stop">Arrêter</button>
            <span class="grow"></span><span class="guide__hint">${esc(G.label)}</span>`;
    } else if (G.phase === "create") {
        foot.innerHTML = `<button type="button" class="btn btn--primary" id="g-create">Créer les .torrent</button>
            <button type="button" class="btn btn--ghost" id="g-other">Choisir un autre dossier</button>
            <span class="grow"></span>`;
    } else if (G.phase === "error") {
        foot.innerHTML = `<button type="button" class="btn btn--primary" id="g-back">Retour</button>
            <button type="button" class="btn btn--ghost" id="g-other">Changer de dossier</button>
            <button type="button" class="link" id="g-options">Réglages de l’analyse</button>
            <span class="grow"></span><button type="button" class="link" id="g-journal">Journal</button>`;
    } else if (ui.status.tool === "client" && (G.phase === "report" || G.phase === "done")) {
        foot.innerHTML = `<span class="guide__hint" role="status"><span class="spinner" aria-hidden="true"></span>
            Envoi et vérification dans le client BitTorrent en cours. Les gros torrents peuvent prendre plusieurs minutes.</span>
            <span class="grow"></span><button type="button" class="link" id="g-journal">Journal</button>`;
    } else if (G.phase === "done") {
        const submitted = G.summary?.submitted_ids?.length;
        const manual = submitted && (!G.clientResult || G.clientNeedsAttention);
        foot.innerHTML = `${manual ? `<button type="button" class="btn btn--primary" id="g-client"${ui.status.tool ? " disabled" : ""}>Envoyer au client BitTorrent</button>` : ""}
            ${submitted ? `<button type="button" class="btn btn--ghost" id="g-check-seed">Mes dépôts en attente</button>` : ""}
            <button type="button" class="btn ${manual ? "btn--ghost" : "btn--primary"}" id="g-again"${ui.status.tool ? " disabled" : ""}>Publier un autre dossier</button>
            <span class="grow"></span><button type="button" class="link" id="g-journal">Journal</button>`;
    } else {
        const [question] = guideQuestions();
        const busy = ui.status.publishing || ui.status.scanning || ui.status.creating || ui.status.tool;
        const ready = sendable && !busy && !ui.status.blocked && !G.submitting;
        foot.innerHTML = `${sendable
            ? ui.connected ? `<button type="button" class="btn btn--primary" id="g-publish"${ready ? "" : " disabled"}>Publier ${plural(sendable, "torrent", "torrents")}</button>`
                : '<button type="button" class="btn btn--primary" id="g-login">Se connecter pour publier</button>'
            : question ? `<button type="button" class="btn btn--primary" id="g-answer">${esc(guideQuestion(question))}</button>` : ""}
            ${sendable && ui.connected ? `<button type="button" class="btn btn--ghost" id="g-prepare-client"${busy || G.submitting ? " disabled" : ""}>Préparer le partage dans le client</button>` : ""}
            <span class="grow"></span>
            <button type="button" class="link" id="g-client">${S.client?.type ? "Réglages du client" : "Connecter un client BitTorrent"}</button>
            ${c.already ? '<button type="button" class="link" id="g-check-seed">Mes dépôts en attente</button>' : ""}
            <button type="button" class="link" id="g-options">Réglages de l'analyse</button>
            <button type="button" class="link" id="g-other">Changer de dossier</button>`;
    }
}

function guideSendToClient() {
    const ids = G.summary?.submitted_ids;
    if (ids?.length) clientModal(undefined, undefined, ids);
}

function prepareGuideClient() {
    const ids = [...ui.rows.values()].filter((row) => guideBucket(row) === "ready").map((row) => row.id);
    if (ids.length) clientModal(undefined, undefined, ids, false, true);
}

function offerGuideClientPreparation() {
    if (G.offeredPreparation || G.phase !== "report" || !ui.status.can_publish ||
        ui.status.tool || ui.modalDepth || !guideCounts().ready) return;
    G.offeredPreparation = true;
    const prompt = modal({
        title: "Préparer le partage avant de publier ?",
        body: "<p>Veldra peut envoyer les torrents prêts à ton client BitTorrent et lui faire vérifier les fichiers. Tu pourras ensuite confirmer la publication.</p>",
        actions: [["Continuer sans préparer"], ["Préparer le partage", () => {
            closeModal(prompt);
            prepareGuideClient();
            return false;
        }, "primary"]],
    });
}

function guideNfo() {
    const rows = ui.order.map((id) => ui.rows.get(id));
    const row = rows.find((item) => item.nfo_source && item.warning?.includes("Langue audio"))
        || rows.find((item) => item.nfo_source);
    nfoModal({ source: row?.nfo_source || "" });
}

function guideConfirmedTitle(row) {
    const choice = G.titles.get(row.id);
    return choice === row.title || choice === row.suggested ? choice : undefined;
}

function guideTitleChoices(rows) {
    return rows.filter((row) => row.suggested && row.suggested !== row.title && !guideConfirmedTitle(row));
}

function guidePublish() {
    if (G.submitting) return;
    const rows = [...ui.rows.values()].filter((row) => guideBucket(row) === "ready");
    const requestIds = new Map(rows.map((row) => [row.id,
        requestChoice(row, G.requests || [], G.requestChoices?.get(row.id))]));
    const choices = guideTitleChoices(rows);
    if (!choices.length) return sendGuidedPublication(rows, new Map(), requestIds);
    const panel = modal({
        title: "Quel titre veux-tu publier ?",
        body: choices.map((row) => `<div class="field" data-title-choice="${row.id}">
            <label for="g-title-choice-${row.id}">Titre pour ${esc(row.file)}</label>
            <select class="input" id="g-title-choice-${row.id}">
                <option value="suggested" selected>Proposition Veldra · ${esc(row.suggested)}</option>
                <option value="current">Titre actuel · ${esc(row.title)}</option>
                <option value="custom">Autre titre…</option>
            </select>
            <input class="input" aria-label="Autre titre pour ${esc(row.file)}" maxlength="255" hidden>
        </div>`).join("") + '<p class="form-error" id="g-title-error" hidden></p>',
        actions: [["Annuler"], ["Publier", async () => {
            if (G.submitting) return false;
            const titles = new Map();
            for (const row of choices) {
                const field = $(`[data-title-choice="${row.id}"]`, panel);
                const select = $("select", field), input = $("input", field);
                const title = { suggested: row.suggested, current: row.title, custom: input.value.trim() }[select.value];
                if (!title) {
                    const error = $("#g-title-error", panel);
                    error.textContent = "Choisis ou saisis un titre pour chaque torrent.";
                    error.hidden = false;
                    (select.value === "custom" ? input : select).focus();
                    return false;
                }
                titles.set(row.id, title);
            }
            return await sendGuidedPublication(rows, titles, requestIds);
        }, "primary"]],
    });
    $$("[data-title-choice]", panel).forEach((field) => {
        const select = $("select", field), input = $("input", field);
        select.onchange = () => {
            input.hidden = select.value !== "custom";
            if (!input.hidden) input.focus();
        };
    });
}

async function sendGuidedPublication(rows, titles, requestIds) {
    G.submitting = true;
    guideFoot(); guideWire();
    try {
        const selection = Object.fromEntries(rows.map((row) => [row.id, {
            title: titles.get(row.id) || guideConfirmedTitle(row) || row.title,
            request_id: requestIds.get(row.id),
        }]));
        const error = await call("publishGuided", JSON.stringify(selection));
        if (error) alertModal("Publication impossible", error);
        return !error;
    } finally {
        G.submitting = false;
        if (G.phase === "report") { guideFoot(); guideWire(); }
    }
}

function guideWire() {
    const on = (sel, fn) => { const el = $(sel); if (el) el.onclick = fn; };
    const scanChosenFolder = (chosen) => {
        if (!chosen) return;
        if (ui.status.scanning || ui.status.publishing || ui.status.tool) {
            alertModal("Opération en cours", "Attendez la fin de l’opération avant de sélectionner un autre dossier.");
            return;
        }
        setFolder(chosen, true);
        startScan(chosen);
    };
    const pickLocal = async () => {
        const chosen = await call("pickFolder", "Dossier à publier", "");
        scanChosenFolder(chosen);
    };
    const pickSeedbox = async () => {
        const chosen = await pickRemote("Seedbox : fichier ou dossier à publier", S.seedbox?.home || "", "both");
        if (chosen?.file) await prepareFile(chosen.path);
        else scanChosenFolder(chosen?.path);
    };
    const prepareFile = async (file, directory) => {
        if (!file) return;
        const folder = parentOf(file);
        const name = file.split(/[\\/]/).pop();
        const isTorrent = /\.torrent$/i.test(name);
        let torrentName = isTorrent ? name : "";
        if (!isTorrent) {
            const data = directory || await listDirectory(folder);
            if (data.error) {
                alertModal("Dossier inaccessible", data.error);
                return;
            }
            const expected = name.toLowerCase() + ".torrent";
            torrentName = (data.entries || []).find((entry) => !entry.dir && entry.name.toLowerCase() === expected)?.name;
            if (!torrentName && data.truncated) {
                alertModal("Liste de fichiers incomplète", "Ouvrez directement le fichier .torrent existant pour l’analyser.");
                return;
            }
        }
        if (!torrentName) {
            G.source = file; G.sourceIsFile = true; G.phase = "create";
            renderGuide();
            return;
        }
        const options = { created_files: [torrentName], recursive: false, limit: 0 };
        if (!isTorrent) options.data_dir = folder;
        if (startScan(folder, options)) {
            G.createdScan = folder;
        }
    };
    on("#g-pick", pickLocal);
    on("#g-file", async () => prepareFile(await call("pickFile", "Fichier à publier", "Tous les fichiers (*)")));
    on("#g-other", () => {
        const open = (pick) => {
            closeModal(chooser);
            pick();
            return false;
        };
        const chooser = modal({
            title: "Changer de fichier ou de dossier",
            body: "<p>Où se trouve le contenu à publier ?</p>",
            actions: [["Annuler"], ["Ce PC…", () => open(pickLocal)], ["Seedbox…", () => open(pickSeedbox), "primary"]],
        });
    });
    on("#g-create", async (event) => {
        const button = event.currentTarget;
        const whole = Boolean($("#g-create-whole")?.checked);
        const folder = G.sourceIsFile ? parentOf(G.source) : G.source;
        button.disabled = true;
        try {
            const data = G.sourceIsFile ? {} : await listDirectory(folder);
            if (!button.isConnected) return;
            if (data.error || data.truncated) {
                alertModal("Création indisponible", data.error || "Choisissez un sous-dossier pour créer les torrents.");
                return;
            }
            const entries = data.entries || [];
            const each = !whole && !G.sourceIsFile && shouldCreateSeparately(entries);
            const movie = whole || G.sourceIsFile || each ? "" : suggestedMovieFile(entries);
            const source = movie || G.source;
            const output = G.sourceIsFile ? parentOf(source) : folder;
            const method = isRemote(source) ? ($("#g-create-method")?.value || "seedbox") : "local";
            if (each && method !== "seedbox" && isRemote(source)) {
                alertModal("Création en lot", "Choisis Seedbox (SFTP) pour créer un torrent par contenu, ou sélectionne un fichier à créer avec le client.");
                return;
            }
            const expected_torrent = G.sourceIsFile || movie ? source.split(/[\\/]/).pop() + ".torrent" : "";
            startGuideCreate({
                method, source, output, each, expected_torrent, private: true,
                guided_scan: expected_torrent ? undefined : { ...scanOptions(), pack_kind: "", visibility: "all" },
            });
        } finally {
            button.disabled = false;
        }
    });
    const creationMethod = $("#g-create-method");
    if (creationMethod) creationMethod.onchange = () => { G.createMethod = creationMethod.value; };
    on("#g-create-settings", () => createModal({ source: G.source, output: G.sourceIsFile ? parentOf(G.source) : G.source }));
    on("#g-stop", () => send({ publish: "publishStop", create: "createCancel", scan: "scanCancel" }[G.busy]));
    on("#g-answer", () => { const [first] = guideQuestions(); if (first) editRow(first.id, guideQuestion(first)); });
    on("#g-publish", guidePublish);
    on("#g-prepare-client", prepareGuideClient);
    on("#g-login", () => showScreen("login"));
    on("#g-back", () => enterGuide());
    on("#g-again", () => { G.phase = "open"; renderGuide(); });
    on("#g-journal", () => toggleJournal(true));
    on("#g-options", () => optionsModal());
    on("#g-nfo", guideNfo);
    on("#g-remote", pickSeedbox);
    on("#g-nas", () => {
        const pickNasSftp = async () => {
            const chosen = await pickRemote("Choisir un dossier sur le NAS", S.seedbox?.home || "");
            scanChosenFolder(chosen);
        };
        const dialog = modal({
            title: "Ouvrir un dossier NAS",
            body: `<p>Choisissez « Dossier réseau Windows » pour un partage accessible dans l’Explorateur, ou « Connexion SFTP » si votre NAS propose un accès SSH.</p>
            <label class="field"><span class="field__label">Chemin du partage Windows (facultatif)</span>
                <input class="input" id="g-nas-path" placeholder="\\\\MonNAS\\Vidéos" spellcheck="false">
                <span class="field__help">Laissez le champ vide pour parcourir les dossiers dans Windows.</span></label>`,
            actions: [
                ["Annuler"],
                ["Dossier réseau Windows", async () => {
                    const path = $("#g-nas-path", dialog).value.trim();
                    scanChosenFolder(path || await call("pickFolder", "Choisir un dossier réseau", ""));
                }, "primary"],
                ["Connexion SFTP", () => seedboxModal(pickNasSftp, true)],
            ],
        });
    });
    on("#g-seedbox", () => seedboxModal());
    on("#g-seedbox-off", () => {
        if (S.seedbox?.connected) send("seedboxDisconnect");
    });
    on("#g-client", () => G.phase === "done" ? guideSendToClient() : clientModal(undefined, undefined, undefined, true));
    on("#g-check-seed", () => send("openUrl", new URL("/upload#mes-envois", ui.site).href));
    on("#g-hand", () => createModal({ source: S.folder || "", output: S.folder || "" }));
    $$("#g-main [data-fix]").forEach((b) => { b.onclick = () => {
        const row = ui.rows.get(Number(b.dataset.fix));
        editRow(row.id, guideBucket(row) === "fix" ? guideQuestion(row) : "");
    }; });
    $$("#g-main [data-tmdb]").forEach((b) => { b.onclick = () => chooseGuideTmdb(Number(b.dataset.tmdb)); });
    $$('#g-main select[id^="g-request-"]').forEach((select) => {
        select.onchange = () => (G.requestChoices ||= new Map()).set(Number(select.id.slice("g-request-".length)), Number(select.value));
    });
    $$("#g-main [data-seed-existing]").forEach((b) => {
        b.onclick = () => clientModal(undefined, undefined, [Number(b.dataset.seedExisting)]);
    });
    $$("#g-main [data-guide-group]").forEach((control) => { control.onchange = () => {
        for (const row of ui.rows.values()) {
            if (!row.editable || guideGroup(row) !== control.dataset.guideGroup) continue;
            if (control.checked) G.excluded.delete(row.id);
            else G.excluded.add(row.id);
        }
        renderGuide();
    }; });
    $$("#g-main [data-title]").forEach((b) => { b.onclick = () => {
        const id = Number(b.dataset.title);
        const row = ui.rows.get(id);
        G.titles.set(id, guideConfirmedTitle(row) === row.suggested ? row.title : row.suggested);
        renderGuide();
    }; });
}

document.addEventListener("DOMContentLoaded", () => {
    const expert = $("#g-expert");
    if (expert) expert.onclick = () => { setPref("ui_mode", "expert", "Mode expert. Le bouton « Mode guidé » de la barre des tâches vous ramène."); showScreen("desk"); };
    const menu = $("#g-menu");
    if (menu) menu.onclick = () => openStartMenu(menu);
});
