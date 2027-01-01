/* Kennzeichenerkennung – web frontend */
"use strict";

let D = null;          // last answer of "get"
const root = document.getElementById("kz-root");
let view = root;       // where a tab draws itself: the page or the body of the wizard
let dirty = false;     // something typed, but not saved
root.addEventListener("input", () => { dirty = true; });
const $ = id => document.getElementById(id);

function esc(s) { return String(s === undefined || s === null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
function toast(msg, bad) {
  const t = $("kz-toast");
  t.textContent = msg; t.className = "show" + (bad ? " bad" : "");
  clearTimeout(t._h); t._h = setTimeout(() => { t.className = ""; }, bad ? 7000 : 3500);
}
async function api(action, data) {
  try {
    const r = await fetch("ajax.php", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(Object.assign({ action }, data || {})) });
    const j = await r.json();
    if (!j.ok && j.error && !(j.updating && action === "get")) toast(j.error, true);
    if (j.ok && action.startsWith("save_")) dirty = false;
    return j;
  } catch (e) { toast("Keine Antwort vom LoxBerry: " + e, true); return { ok: false }; }
}
function copy(text) {
  const done = () => toast("Kopiert");
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done);
  else { const ta = document.createElement("textarea"); ta.value = text; document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove(); done(); }
}
function cbtn(text) { return `<button class="kz-copy" data-copy="${esc(text)}" title="Kopieren">📋</button>`; }
document.addEventListener("click", e => { const b = e.target.closest("[data-copy]"); if (b) { e.preventDefault(); copy(b.dataset.copy); } });
function ago(ts) {
  if (!ts) return "noch nie";
  const s = Math.max(0, D.now - ts);
  return s < 60 ? `vor ${s} s` : s < 3600 ? `vor ${Math.floor(s / 60)} min` : new Date(ts * 1000).toLocaleString("de-AT");
}
const check = (id, on, label) => `<label class="kz-check"><input type="checkbox" id="${id}" ${on ? "checked" : ""}> ${label}</label>`;
async function busy(btn, fn) { btn.disabled = true; try { return await fn(); } finally { btn.disabled = false; } }

// ------------------------------------------------------------------ status bar
function statusBar() {
  const st = D.state || {}, c = D.config, m = st.mqtt || {}, u = st.udp || {};
  const fresh = st.ts && D.now - st.ts < 30;
  const dienst = D.running && fresh ? ["läuft", "ok"] : D.stopped_by_user ? ["angehalten", "grey"] : ["läuft nicht", "bad"];
  const erk = D.setup_running ? ["wird installiert", "grey"] : !st.installed ? ["fehlt", "bad"] : st.worker_error ? ["Fehler", "bad"] : ["bereit", "ok"];
  const mq = !c.mqtt.enabled ? ["aus", "grey"] : m.connected ? ["verbunden", "ok"] : ["getrennt", "bad"];
  const ud = !c.udp.enabled ? ["aus", "grey"] : u.error ? ["Fehler", "bad"] : ["an", "ok"];
  const tile = (n, v, t) => `<div class="kz-tile ${v[1]}" title="${esc(t || "")}"><b>${n}</b><span>${esc(v[0])}</span></div>`;
  $("kz-status").innerHTML = `<div class="kz-tiles">
    ${tile("Dienst", dienst)}${tile("Erkennung", erk, st.worker_error)}${tile("MQTT", mq, m.error)}${tile("UDP", ud, u.error)}${tile("Version", [PLUGIN_VERSION, ""])}
    <div class="kz-tile-actions">${CHAPTER[TAB] ? `<a class="kz-btn small ghost" href="index.php?tab=help#h-${CHAPTER[TAB]}">Hilfe zu dieser Seite</a>` : ""}<button class="kz-btn small" id="kz-restart">Dienst neu starten</button><button class="kz-btn small ghost" id="kz-stop">anhalten</button></div></div>
    ${st.worker_error ? `<div class="kz-alert">${esc(st.worker_error)}</div>` : ""}`;
  $("kz-restart").onclick = async () => { const r = await api("daemon", { what: "restart" }); if (r.ok) toast("Dienst: " + r.message); load(); };
  $("kz-stop").onclick = async () => { const r = await api("daemon", { what: "stop" }); if (r.ok) toast("Dienst angehalten"); load(); };
}

// ------------------------------------------------------------------ overview
const RESULT = { erkannt: ["bekanntes Fahrzeug", "ok"], unbekannt: ["unbekanntes Fahrzeug", "warn"], unsicher: ["Kennzeichen nicht sicher lesbar", "warn"], nichts: ["kein Kennzeichen gesehen", "grey"], wetter: ["keine Auswertung, Sicht zu schlecht", "warn"] };
const since = ts => { const d = new Date(ts * 1000), same = new Date(D.now * 1000).toDateString() === d.toDateString(); return d.toLocaleString("de-AT", same ? { hour: "2-digit", minute: "2-digit" } : { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }); };
// the picture elements stay the same between two refreshes, so nothing flickers or loads again
const PICS = {};
function lastPicture(cam, s, box) {
  const p = PICS[cam.id] = PICS[cam.id] || {}, ts = s.picture_ts || 0;
  if (!p.el || p.ts !== ts) {
    p.ts = ts;
    p.el = document.createElement("div");
    const img = (src, text) => { p.el.innerHTML = `<div class="kz-pic"><img src="${src}" alt="${text}"></div><div><small>${text}</small></div>`; };
    if (ts) img(`ajax.php?action=image&kind=last&id=${encodeURIComponent(cam.id)}&t=${ts}`, `Bild der letzten Erkennung, ${new Date(ts * 1000).toLocaleString("de-AT")}`);
    else {
      p.el.innerHTML = "<small>Hole aktuelles Bild …</small>";
      fetch("ajax.php", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: "picture", id: cam.id, recognize: false }) }).then(r => r.json())
        .then(r => { if (p.ts) return; if (r.ok) img(picUrl(cam.id), "Aktuelles Bild, noch keine Erkennung"); else p.el.innerHTML = `<div class="kz-alert">${esc(r.error || "Kein Bild")}</div>`; })
        .catch(() => { p.el.innerHTML = "<small>Kein Bild verfügbar</small>"; });
    }
  }
  box.replaceWith(p.el);
}
const bindSame = el => {
  el.querySelectorAll("[data-same]").forEach(b => { b.onclick = async () => { if (!confirm("Passt die Grenze wirklich noch? Vergleiche zuerst das Bild unter „Kameras“ → „Öffentliche Grenze festlegen“.\n\nWurde die Kamera geschwenkt, zeigen neue Bilder sonst Straße oder Nachbargrund, und sie werden gespeichert.")) return; const id = b.dataset.same, r = await api("save_hide", { id, same: true, view: stateOf(id).turned.view }); if (r.ok) { toast("Gemerkt, gilt ab der nächsten Erkennung"); b.closest(".kz-alert").remove(); api("trigger", { id }); } }; });
};
function overview() {
  const c = D.config, st = (D.state || {}).cameras || {};
  if (!c.cameras.length || !c.vehicles.length) {
    root.innerHTML = `<div class="kz-card kz-info"><h3>Willkommen</h3>
      <p>Das Plugin liest Kennzeichen aus dem Bild einer Kamera und meldet dem Miniserver, welches deiner Fahrzeuge da ist. Die Auswertung läuft auf dem LoxBerry.</p>
      <p><a class="kz-btn" href="index.php?tab=wizard">Assistent starten</a> Er führt Schritt für Schritt durch alles. Oder einzeln:</p>
      <ol><li>${c.cameras.length ? "✔ " : ""}<a href="index.php?tab=cameras&edit=area">Kamera eintragen</a> und den Bereich markieren, in dem Autos stehen</li>
      <li>${c.vehicles.length ? "✔ " : ""}<a href="index.php?tab=vehicles">Eigene Fahrzeuge eintragen</a></li>
      <li><a href="index.php?tab=loxone">In Loxone einbinden</a>: Auslöser (Bewegung) und Rückmeldung</li></ol></div>`;
    return;
  }
  root.innerHTML = (wasteText() ? `<div class="kz-card"><b>Müllabfuhr</b> ${wasteText()}</div>` : "") + c.cameras.map(cam => {
    const s = st[cam.id] || {}, v = s.values || {}, l = s.last_scan || {}, r = RESULT[l.result] || ["noch keine Erkennung", "grey"];
    const now = v.busy ? ["Erkennung läuft …", "warn"] : v.known ? [(s.texts || {}).vehicle, "ok"] : v.unknown ? ["unbekanntes Fahrzeug", "warn"] : ["wartet auf Auslösung", "grey"];
    return `<div class="kz-card"><div class="kz-ups-head"><h3>${esc(cam.name)}</h3><span class="kz-badge ${now[1]}">${esc(now[0])}</span></div>
      ${s.error ? `<div class="kz-alert">${esc(s.error)}</div>` : ""}${turnedNote(cam, s)}
      <p>Letzte Erkennung ${ago(l.ts)}: <span class="kz-badge ${r[1]}">${esc(r[0])}</span>${l.frames ? ` <small>${l.frames} Bilder, ${l.seconds} s, ${l.ms} ms Rechenzeit je Bild</small>` : ""}</p>
      <p>${c.vehicles.filter(x => x.enabled).map(x => { const p = (s.presence || {})[x.id] || {}, on = p.present === 1;
        return `<span class="kz-badge ${on ? "ok" : "grey"}">${esc(x.name)}: ${on ? (p.place && !["-", "Grundstück", "da"].includes(p.place) ? "da, " + esc(p.place) : p.hidden ? "in der Garage" : "da") : p.present === 0 ? "weg" : "noch nicht gesehen"}${p.since && p.present !== null ? ` seit ${since(p.since)}` : ""}</span>`; }).join(" ")}</p>
      ${c.courier.enabled ? `<p>Heute: ${v.courier ? `<span class="kz-badge warn">${esc((s.texts || {}).courier_name)} ist gerade da</span> ` : ""}${services(c.courier).filter(x => v["courier_day_" + x[0]]).map(x => { const d = v["courier_day_" + x[0]] === 2; return `<span class="kz-badge ${d ? "ok" : "grey"}">${x[2] === "visit" && x[3] !== x[1] ? esc(x[3]) + " " : ""}${esc(x[1])}: ${x[2] === "visit" ? (d ? "war da" : "vorbeigefahren") : d ? "zugestellt" : "vorbeigefahren, nichts dabei"}</span>`; }).concat(services(c.courier).filter(x => x[2] === "visit" && v["seen_" + x[0]]).map(x => `<span class="kz-badge warn">${esc(x[1])} erkannt</span>`)).join(" ") || (v.courier ? "" : "noch keine")}</p>` : ""}
      <button class="kz-btn" data-scan="${esc(cam.id)}" ${v.busy ? "disabled" : ""}>Jetzt erkennen</button><div data-last="${esc(cam.id)}"></div></div>`;
  }).join("") + `<div class="kz-card"><h3>Verlauf</h3>${c.keep_unknown ? plateNote() : ""}${D.events.length ? `<table class="kz-table"><tr><th>Zeit</th><th>Fahrzeug</th><th>Ereignis</th><th>Erkannt</th><th>Kamera</th></tr>
    ${D.events.map(e => `<tr><td>${new Date(e.ts * 1000).toLocaleString("de-AT")}</td><td>${esc(e.vehicle)}${!e.id && e.plate ? ` <code>${esc(e.plate)}</code>` : ""}</td><td>${e.id ? `<span class="kz-badge ${(EVENTS[e.event] || MOVED)[1]}">${(EVENTS[e.event] || MOVED)[0]}</span>` : ""}</td><td>${e.id && (e.how || e.by) ? driveText(e) : ""}${e.conf ? ` ${e.conf} %` : !e.how && !e.by ? "–" : ""}</td><td>${esc(e.camera)}</td></tr>`).join("")}</table>
    <p><small>Neueste zuerst. Autos, die nur dastehen, bekommen keinen Eintrag.</small></p>` : "<p>Noch nichts erkannt.</p>"}</div>`;
  root.querySelectorAll("[data-last]").forEach(b => { const cam = c.cameras.find(x => x.id === b.dataset.last); lastPicture(cam, st[cam.id] || {}, b); });
  bindSame(root);
  root.querySelectorAll("[data-scan]").forEach(b => { b.onclick = async () => { const r = await api("trigger", { id: b.dataset.scan }); if (r.ok) { toast("Erkennung gestartet"); setTimeout(load, 1200); } }; });
}

// ------------------------------------------------------------------ cameras
function camerasTab() {
  const list = D.config.cameras;
  view.innerHTML = `<div class="kz-card kz-hint">Das Kennzeichen muss im Bild mindestens <b>60 Punkte breit</b> sein, sicher ab etwa 80. Bei der INSTAR hilft der optische Zoom:
      eine eigene Position auf die Einfahrt richten und heranzoomen. Nachts überstrahlt das Infrarotlicht Kennzeichen oft; dann Belichtung verkürzen oder Licht einschalten.</div>
    ${list.map(c => camCard(c)).join("")}<div id="kz-new"></div>
    <div class="kz-row"><button class="kz-btn ghost" id="kz-add">Kamera hinzufügen</button></div><div id="kz-search"></div>`;
  bindSame(view);
  list.forEach(c => bindCam(c.id));
  const add = draft => { $("kz-new").innerHTML = camCard(draft); bindCam(""); $("kz-add").disabled = true; };
  $("kz-add").onclick = () => add(newCam());
  searchBox($("kz-search"), (url, dev, login) => { add(newCam(url, dev, login)); $("kz-new").scrollIntoView({ behavior: "smooth" }); });
  if (!list.length) $("kz-add").click();
  // links from other pages lead straight into the drawing tool, once
  const q = new URLSearchParams(location.search), edit = q.get("edit"), c = list.find(x => x.id === q.get("cam")) || list[0];
  if (!edit || !c) return;
  history.replaceState(null, "", "index.php?tab=cameras");
  const out = $("cam-" + c.id).querySelector("[data-out]");
  if (edit === "hide") hideTool(c.id, out); else fetchPic(c.id, out, false, ["roi", "zone", "ground"].includes(edit) ? edit : missing(c));
}
// a new camera has no "id" yet, only a proposal
function newCam(url, dev, login) {
  const used = D.config.cameras.map(c => c.id), slug = String((dev && dev.model) || "kamera").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 16) || "kamera";
  let id = used.includes("einfahrt") ? slug : "einfahrt";
  for (let i = 2, base = id; used.includes(id); i++) id = base + "_" + i;
  return { id: "", proposal: id, name: id === "einfahrt" ? "Einfahrt" : (dev && dev.model) || "", url: url || "", user: (login || {}).user || "", password: (login || {}).password || "" };
}
function searchBox(el, pick, use) {
  el.innerHTML = `<div class="kz-card"><h3>Kamera im Netz suchen</h3><p>Sucht nur im eigenen Netz des LoxBerry, ohne Anmeldung und ohne Passwörter auszuprobieren. Dauert etwa 5 Sekunden.</p>
    <div class="kz-row"><button class="kz-btn" data-find>Kameras suchen</button></div><div data-found></div></div>`;
  const btn = el.querySelector("[data-find]"), out = el.querySelector("[data-found]");
  btn.onclick = () => busy(btn, async () => {
    out.innerHTML = "<p>Suche läuft …</p>";
    const r = await api("discover");
    if (!r.ok) { out.innerHTML = `<div class="kz-alert">${esc(r.error || "Suche nicht möglich")}</div>`; return; }
    if (!r.cameras.length) { out.innerHTML = `<div class="kz-alert">Keine Kamera in ${esc(r.network)} gefunden. Ist sie eingeschaltet und im selben Netz? In der Kamera ONVIF oder RTSP einschalten, oder die Adresse von Hand eintragen.</div>`; return; }
    out.innerHTML = `<table class="kz-table"><tr><th>Gerät</th><th>IP-Adresse</th><th>Bildadresse</th></tr>${r.cameras.map((c, i) => {
      const name = [c.vendor, c.model].filter(Boolean).join(" "), urls = c.urls.length ? c.urls : [{ label: "Videostrom", url: `rtsp://${c.ip}:554/` }];
      const acts = c.camera === false ? `<span class="kz-badge grey">keine Kamera</span>`
        : c.known ? `<span class="kz-badge ok">schon eingetragen</span>${use ? ` <button class="kz-btn small" data-use="${i}">Verwenden</button>` : ""}`
        : urls.map((u, k) => `<div class="kz-row"><input data-url="${i}_${k}" value="${esc(u.url)}" title="${esc(u.label)}" style="flex:1;min-width:16em"><button class="kz-btn small" data-try="${i}_${k}">Testbild</button><button class="kz-btn small ghost" data-pick="${i}_${k}">Eintragen</button></div>`).join("")
          + (c.vendor === "eufy" ? `<small>In der eufy-App bei der Kamera „NAS (RTSP)“ einschalten. Dort steht auch die genaue Adresse. Akku-Kameras können das oft nicht oder nur bei Bewegung.</small>` : c.urls.length ? "" : `<small>Der Pfad hinter der IP-Adresse steht in der Anleitung der Kamera.</small>`)
          + `<div data-res="${i}"></div>`;
      return `<tr><td>${esc(name || "unbekanntes Gerät mit Videostrom")}${c.guess ? " (vermutlich)" : ""}</td><td>${c.web ? `<a href="${esc(c.web)}" target="_blank" rel="noopener noreferrer"><code>${esc(c.ip)}</code></a>` : `<code>${esc(c.ip)}</code>`}</td><td>${acts}</td></tr>`; }).join("")}</table>
      <p><small>Netz ${esc(r.network)}, ${esc(r.seconds)} s. „Testbild“ zeigt, wo die Kamera hängt, und trägt noch nichts ein. Einzelbilder (http) brauchen auf dem LoxBerry am wenigsten Rechenzeit. Ein Klick auf die IP-Adresse öffnet die Weboberfläche des Geräts.</small></p>`;
    const url = k => out.querySelector(`[data-url="${k}"]`).value.trim(), logins = {};
    out.querySelectorAll("[data-pick]").forEach(b => { const k = b.dataset.pick, i = k.split("_")[0]; b.onclick = () => pick(url(k), r.cameras[i], logins[i]); });
    const attempt = async (k, i, res) => {
      res.innerHTML = "<p>Hole Bild …</p>";
      const l = logins[i] || {}, a = await api("try", { url: url(k), user: l.user || "", password: l.password || "" });
      if (a.ok) { res.innerHTML = `<p>${esc(a.size[0])} × ${esc(a.size[1])} Punkte</p><img src="ajax.php?action=image&id=_test&t=${Date.now()}" alt="Testbild ${esc(r.cameras[i].ip)}" style="max-width:100%">`; return; }
      res.innerHTML = `<div class="kz-alert">${esc(a.error || "Kein Bild")}</div><div class="kz-row"><label>Benutzer <input data-lu autocomplete="off" value="${esc(l.user || "")}"></label><label>Passwort <input data-lp type="password" autocomplete="new-password"></label><button class="kz-btn small" data-again>Mit Anmeldung testen</button></div>`;
      const again = res.querySelector("[data-again]");
      again.onclick = () => busy(again, () => { logins[i] = { user: res.querySelector("[data-lu]").value, password: res.querySelector("[data-lp]").value }; return attempt(k, i, res); });
    };
    out.querySelectorAll("[data-try]").forEach(b => { const k = b.dataset.try, i = k.split("_")[0]; b.onclick = () => busy(b, () => attempt(k, i, out.querySelector(`[data-res="${i}"]`))); });
    out.querySelectorAll("[data-use]").forEach(b => { b.onclick = () => use(r.cameras[b.dataset.use].known); });
  });
}
function camCard(c) {
  const k = c.id || "_neu";
  return `<div class="kz-card" id="cam-${k}"><h3>${esc(c.name || "Neue Kamera")}</h3><div class="kz-form">
    <label>Name<input data-f="name" value="${esc(c.name)}" placeholder="Einfahrt"></label>
    <label>Kennung<input data-f="id" value="${esc(c.id || c.proposal)}" placeholder="einfahrt" maxlength="20"><small>a–z, 0–9, _ ; Teil der Loxone-Befehle</small></label>
    <label>Adresse<input data-f="url" value="${esc(c.url)}" placeholder="http://192.168.1.20/snap.cgi"><small>INSTAR 2K+: <code>http://&lt;IP&gt;/snap.cgi?chn=11</code> oder <code>rtsp://&lt;IP&gt;:554/livestream/11</code></small></label>
    <label>Benutzer<input data-f="user" value="${esc(c.user)}" autocomplete="off"></label>
    <label>Passwort<input data-f="password" type="password" value="${esc(c.password)}" autocomplete="new-password"></label></div>
    <div class="kz-row"><button class="kz-btn" data-a="save">Speichern</button>${c.id ? `<button class="kz-btn ghost" data-a="area">Bereiche festlegen</button><button class="kz-btn ghost" data-a="hide">Öffentliche Grenze festlegen</button><button class="kz-btn ghost" data-a="test">Bild holen und erkennen</button><button class="kz-btn danger" data-a="del">Kamera löschen</button>` : ""}</div>
    ${!c.id ? "" : undecided(c) ? hideNote(c) : (c.hide || []).length ? (c.hide_show ? `<p><span class="kz-badge warn">Grenze gilt, öffentlicher Bereich ist sichtbar</span> <button class="kz-btn small ghost" type="button" data-show="0" data-cam="${esc(c.id)}">Wieder schwärzen</button></p>` : `<p><span class="kz-badge ok">Öffentlicher Bereich ausgesperrt</span> <button class="kz-btn small ghost" type="button" data-show="1" data-cam="${esc(c.id)}">Schwärzung aufheben</button></p>`) + turnedNote(c, stateOf(c.id)) : `<p><span class="kz-badge warn">Keine öffentliche Grenze, von dir bestätigt</span></p>`}
    ${!c.id || c.zone && c.ground ? "" : `<div class="kz-card kz-hint"><b>Für Autos in der Garage:</b> ${!c.ground && !c.zone ? "Grundstück und Garage sind" : c.ground ? "Die Garage ist" : "Das Grundstück ist"} noch nicht eingezeichnet. Damit erkennt das Plugin, ob ein Auto hineinfährt oder wegfährt. <button class="kz-btn small" type="button" data-draw="${missing(c)}">Jetzt einzeichnen</button></div>`}
    <div data-motion></div><div data-onvif></div><div data-watch></div><div data-focus></div><div data-tune></div><div data-out></div></div>`;
}
// the plugin itself looks for movement: works with every camera that delivers a picture
const camOf = id => D.config.cameras.find(c => c.id === id) || {}, stateOf = id => (((D.state || {}).cameras || {})[id] || {});
function motionBox(id, el) {
  const cam = camOf(id), m = cam.motion || {}, s = m.on ? stateOf(id).look || {} : {};
  el.innerHTML = `<h4>Selbst nach Bewegung suchen <a class="kz-helplink" href="index.php?tab=help#h-motion">Hilfe</a></h4><p>Das Plugin holt alle 2 Sekunden ein Bild und startet die Erkennung, wenn sich etwas bewegt. Die Kamera muss dafür nichts melden.</p>
    <div class="kz-form"><label class="kz-check"><input type="checkbox" data-mon ${m.on ? "checked" : ""}> Selbst nach Bewegung suchen</label>
    <label>Empfindlichkeit<select data-mlevel><option value="1">niedrig: nur Großes</option><option value="2">normal: Autos und Personen</option><option value="3">hoch: auch weit entfernte Autos</option></select></label></div>
    ${s.text ? `<p><span class="kz-badge ${s.ok ? "ok" : "warn"}">${esc(s.text)}</span>${s.last ? ` Letzte Bewegung: ${esc(since(s.last))}` : s.ok ? " Noch keine Bewegung" : ""}</p>` : ""}`;
  const on = el.querySelector("[data-mon]"), level = el.querySelector("[data-mlevel]");
  level.value = m.level || 2;
  on.onchange = level.onchange = async () => {
    if (on.checked && !m.on && !cam.ground && !(cam.hide || []).length && !confirm("Achtung, Datenschutz: Für diese Kamera ist weder die öffentliche Grenze noch das Grundstück eingezeichnet. Ist eine öffentliche Straße im Bild, wertet das Plugin sie dann laufend aus. Die Bilder werden dabei nicht gespeichert.\n\nTrotzdem einschalten?")) { on.checked = false; return; }
    const r = await api("save_motion", { id, on: on.checked, level: Number(level.value) });
    if (r.ok) { D.config = r.config; toast("Gespeichert"); }
    motionBox(id, el);
  };
}
// sharpness: watch it, let the camera focus, own access if the user for the pictures may not control the camera
function focusBox(id, el) {
  const f = camOf(id).focus || {}, s = stateOf(id).focus || {};
  el.innerHTML = `<h4>Bildschärfe <a class="kz-helplink" href="index.php?tab=help#h-focus">Hilfe</a></h4><p>Ein unscharfes Bild macht Kennzeichen unlesbar. Das Plugin kann die Schärfe überwachen und die Kamera selbst scharfstellen.</p>
    <div data-fstate></div>
    <div class="kz-form"><label class="kz-check"><input type="checkbox" data-ff="watch" ${f.watch ? "checked" : ""}> Schärfe überwachen (alle 10 Minuten)</label>
    <label class="kz-check"><input type="checkbox" data-ff="auto" ${f.auto ? "checked" : ""}> Selbst scharfstellen: bei unscharfem Bild und wenn sich die Kamera bewegt hat</label></div>
    <details ${f.user || f.how || s.refused ? "open" : ""}><summary>Zugang zum Steuern und für ONVIF</summary><p>Leer lassen, wenn der Benutzer der Kamera alles darf. Sonst hier den Benutzer eintragen, der die Kamera steuern und ONVIF verwenden darf. Er gilt auch für den Alarm über ONVIF.</p>
    <div class="kz-form"><label>Weg<select data-ff="how"><option value="">automatisch</option><option value="instar">INSTAR</option><option value="onvif">ONVIF</option><option value="url">eigene Adresse</option></select></label>
    <label>Benutzer<input data-ff="user" value="${esc(f.user || "")}" autocomplete="off"></label>
    <label>Passwort<input data-ff="password" type="password" value="${esc(f.password || "")}" autocomplete="new-password"></label>
    <label data-furl>Eigene Adresse<input data-ff="url" value="${esc(f.url || "")}" placeholder="http://192.168.1.20/autofocus"><small>Aufruf, der den Autofokus dieser Kamera startet</small></label></div></details>
    <div class="kz-row"><button class="kz-btn small" type="button" data-fsave>Speichern</button><button class="kz-btn small ghost" type="button" data-ftest>Zugang testen</button><button class="kz-btn small ghost" type="button" data-fnow>Jetzt scharfstellen</button><button class="kz-btn small ghost" type="button" data-fok>Bild ist scharf</button></div><div data-fres></div>`;
  const q = n => el.querySelector(`[data-ff=${n}]`), res = el.querySelector("[data-fres]"), btn = n => el.querySelector(`[data-f${n}]`);
  const show = x => { el.querySelector("[data-fstate]").innerHTML = x.busy ? `<p><span class="kz-badge warn">Kamera wird scharfgestellt …</span></p>` : x.value || x.text ? `<p>${x.value ? `<span class="kz-badge ${x.bad ? "warn" : "ok"}">${x.bad ? "unscharf" : x.ref ? "scharf" : "Schärfe " + esc(x.value)}</span> ${x.ref ? `Wert ${esc(x.value)}, üblich ${esc(x.ref)}` : "Das Plugin lernt noch, was bei dir üblich ist"}` : ""}${x.text ? `<br>${esc(x.text)}` : ""}</p>` : ""; };
  const urlRow = () => { el.querySelector("[data-furl]").style.display = q("how").value === "url" ? "" : "none"; };
  q("how").value = f.how || ""; q("how").onchange = urlRow; urlRow(); show(s);
  q("auto").onchange = () => { if (q("auto").checked) q("watch").checked = true; };
  q("watch").onchange = () => { if (!q("watch").checked) q("auto").checked = false; };
  const save = async () => {
    const r = await api("save_focus", { id, focus: { watch: q("watch").checked, auto: q("auto").checked, how: q("how").value, user: q("user").value, password: q("password").value, url: q("url").value } });
    if (r.ok) D.config = r.config;
    return r.ok;
  };
  btn("save").onclick = () => busy(btn("save"), async () => { if (await save()) { toast("Gespeichert"); focusBox(id, el); } });
  btn("test").onclick = () => busy(btn("test"), async () => {
    if (!await save()) return;
    const r = await api("focus_test", { id });
    res.innerHTML = r.ok ? `<p><span class="kz-badge ok">${esc(r.message)}</span></p>` : `<div class="kz-alert">${esc(r.error || "Kein Zugang")}</div>`;
  });
  btn("now").onclick = () => busy(btn("now"), async () => {
    if (!await save()) return;
    res.innerHTML = "";
    const r = await api("focus", { id });
    if (!r.ok) { res.innerHTML = `<div class="kz-alert">${esc(r.error || "Nicht möglich")}</div>`; return; }
    show({ busy: true });
    for (let i = 0; i < 40; i++) {                         // the camera needs its time, up to a minute
      await new Promise(f2 => setTimeout(f2, 3000));
      if (!el.isConnected) return;
      const g = await api("get");
      if (g.ok) { D.state = g.state; const x = stateOf(id).focus || {}; if (!x.busy) { show(x); return; } }
    }
    show({ text: "Dauert länger als erwartet, siehe Log" });
  });
  btn("ok").onclick = () => busy(btn("ok"), async () => { const r = await api("focus", { id, ok: true }); if (r.ok) { toast("Das Plugin lernt die Schärfe neu"); show({}); } });
}
// picture settings of the camera for reading plates at night: test, look at the result, apply or go back
function tuneBox(id, el) {
  const NAMES = { wdr: "WDR", ir: "Infrarot-Stärke", iso: "ISO-Obergrenze", dwdr: "WDR", diso: "ISO-Obergrenze" }, val = (k, n) => k === "wdr" || k === "dwdr" ? (n ? "ein" : "aus") : n;
  const list = v => Object.keys(v || {}).map(k => `${NAMES[k] || esc(k)} ${esc(val(k, v[k]))}`).join(", "), pct = x => Math.round(100 * x) + " %";
  const same = (a, b) => Object.keys(a).every(k => a[k] === b[k]), REC = '<span class="kz-badge ok">empfohlen</span>';
  // rows of the night name only the value that was changed: marked when it is part of the recommendation
  const table = (rows, rec, found) => `<table class="kz-table"><tr><th>Einstellung</th><th>Sicher gelesen</th></tr>${rows.map((r, i) => `<tr><td>${esc(r.text)}${i || r.text === "wie bisher" ? "" : " (wie bisher)"} ${(r.values ? rec && same(r.values, rec) : i ? list(found).split(", ").includes(r.text.replace(" bei Nacht", "")) : !Object.keys(found || {}).length) ? REC : ""}</td><td>${pct(r.score)}</td></tr>`).join("")}</table>`;
  const LIMIT = { ir: [0, 100, "Infrarot-Stärke (0–100)", "Weniger hilft, wenn Kennzeichen nachts überstrahlen."], iso: [1, 32, "ISO-Obergrenze (1–32)", "Höher: helleres Bild, mehr Rauschen."], wdr: [0, 1, "WDR", "Gleicht helle und dunkle Stellen aus."] };
  LIMIT.diso = LIMIT.iso; LIMIT.dwdr = LIMIT.wdr;
  const KEYS = { dark: ["wdr", "ir", "iso"], light: ["dwdr", "diso"], day: ["dwdr", "diso"] };
  let shown = "";                                        // light whose values are open
  const draw = (x, error) => {
    const n = x.night || {}, d = x.day || {}, m = d.modes || {}, off = x.busy || x.testing ? "disabled" : "";
    // values for one light: own ones, else those of the camera
    const cur = m => { const v = Object.assign({}, x.now, (x.base || {})[m === "dark" ? "night" : "day"], (x.own || {})[m]); return Object.fromEntries(KEYS[m].filter(k => k in v).map(k => [k, v[k]])); };
    const best = m => (x.best || {})[m] || null;
    const hint = (k, n) => n === undefined ? "" : `<br><b>Empfohlen: ${esc(val(k, n))}</b>`;
    const form = (name, key) => { const v = cur(key); return `<tr ${shown === key ? "" : "hidden"} data-form="${key}"><td colspan="4"><div class="kz-form">${Object.keys(v).map(k => `<label>${LIMIT[k][2]}${LIMIT[k][1] === 1
      ? `<select data-v="${k}"><option value="1" ${v[k] ? "selected" : ""}>ein${(best(key) || {})[k] === 1 ? " (empfohlen)" : ""}</option><option value="0" ${v[k] ? "" : "selected"}>aus${(best(key) || {})[k] === 0 ? " (empfohlen)" : ""}</option></select>` : `<input type="number" data-v="${k}" min="${LIMIT[k][0]}" max="${LIMIT[k][1]}" value="${esc(v[k])}">`}<small>${LIMIT[k][3]}${hint(k, (best(key) || {})[k])}</small></label>`).join("")}</div>
      <div class="kz-row"><button class="kz-btn small" type="button" data-own="${key}" ${off}>Speichern</button>${best(key) ? `<button class="kz-btn small ghost" type="button" data-best="${key}">Empfehlung eintragen</button>` : ""}${(x.own || {})[key] ? `<button class="kz-btn small ghost" type="button" data-ownoff="${key}" ${off}>Werte zurücksetzen</button>` : ""}</div></td></tr>`; };
    const line = (name, key, rows, ts, how) => `<tr><td>${name}</td><td>${rows ? `<span class="kz-badge ok">getestet</span> ${ts ? esc(since(ts)) : ""}` : `<span class="kz-badge grey">fehlt noch</span> ${how}`}</td><td>${list(cur(key)) || "–"}${(x.own || {})[key] ? '<br><span class="kz-badge ok">selbst eingestellt</span>' : ""}${!best(key) ? "" : same(best(key), cur(key)) ? `<br>${REC}` : `<br><b>Empfohlen:</b> ${list(best(key))} <button class="kz-btn small" type="button" data-take="${key}" ${off}>Übernehmen</button>`}</td><td><button class="kz-btn small ghost" type="button" data-do="${key}" aria-label="${name} testen" ${off}>Testen</button> <button class="kz-btn small ghost" type="button" data-set="${key}" aria-label="${name} einstellen" aria-expanded="${shown === key}" ${Object.keys(cur(key)).length ? "" : "disabled"}>Einstellen</button></td></tr>${form(name, key)}`;
    // one set of values of the camera: result, proposal, buttons
    const set = (name, found, applied, old, a, b, note) => found ? `<p><b>${name}, ${applied ? "übernommen" : "Vorschlag"}:</b> ${list(found)}${applied && old ? `<br>Vorher: ${list(old)}` : ""}${note}</p>
      <div class="kz-row"><button class="kz-btn small" type="button" data-do="${applied ? b : a}" ${off}>${applied ? "Werte zurücksetzen" : "Übernehmen"}</button></div>` : "";
    const tested = Object.keys(m).length;
    el.innerHTML = `<h4>Kamera für Kennzeichen einstellen <a class="kz-helplink" href="index.php?tab=help#h-tune">Hilfe</a></h4>
      <p>Für INSTAR 2K+. Testet an deinen geparkten Autos, mit welchen Werten die Kamera Kennzeichen am sichersten liest. Teste bei jedem Licht einmal. Nach dem Test gelten wieder die alten Werte, bis du zustimmst. Mit „Einstellen“ gibst du die Werte für jedes Licht selbst vor.</p>
      <table class="kz-table"><tr><th>Licht</th><th>Test</th><th>Werte</th><th></th></tr>${line("Dunkelheit", "dark", n.rows, n.ts, "abends, Scheinwerfer am Haus aus")}${line("Scheinwerfer", "light", m.light, (m.light || {}).ts, "abends, Scheinwerfer am Haus an")}${line("Tageslicht", "day", m.day, (m.day || {}).ts, "am Tag")}</table>
      ${Object.keys(x.now || {}).length || x.busy ? "" : `<p>Die Werte der Kamera sind noch nicht gelesen. <button class="kz-btn small ghost" type="button" data-do="read">Werte lesen</button></p>`}
      ${(x.own || {}).light || (x.own || {}).day ? "<p><small>Die Kamera hat für Scheinwerfer und Tageslicht nur einen gemeinsamen Speicher. Das Plugin stellt die Werte deshalb bei Einbruch der Dunkelheit und am Morgen selbst um. Dafür muss es laufen.</small></p>" : ""}
      ${x.busy ? `<p><span class="kz-badge warn">${esc(x.text || "Läuft")} …</span></p>` : x.text ? (x.ok ? `<p><span class="kz-badge ok">${esc(x.text)}</span></p>` : `<div class="kz-alert">${esc(x.text)}</div>`) : ""}
      ${error ? `<div class="kz-alert">${esc(error)}</div>` : ""}
      ${set("Dunkelheit", n.applied && n.found, n.applied, n.old, "set", "undo", "")}
      ${set("Scheinwerfer und Tageslicht", d.applied && d.found, d.applied, d.old, "dayset", "dayundo", "")}
      ${n.rows || tested ? `<details><summary>Messwerte</summary>${n.rows ? "<p><b>Dunkelheit</b></p>" + table(n.rows, null, n.found) : ""}${m.light ? "<p><b>Scheinwerfer</b></p>" + table(m.light.rows, best("light")) : ""}${m.day ? "<p><b>Tageslicht</b></p>" + table(m.day.rows, best("day")) : ""}</details>` : ""}`;
    const send = async (mode, values) => {
      const r = await api("tune", { id, do: "own", mode, values });
      if (!r.ok) return;
      shown = ""; dirty = false;
      wait(Object.assign({}, x, { busy: true, text: "Werte werden übernommen" }));
    };
    const box = k => el.querySelector(`[data-form=${k}]`);
    el.querySelectorAll("[data-set]").forEach(b => { b.onclick = () => { shown = shown === b.dataset.set ? "" : b.dataset.set; draw(x); }; });
    el.querySelectorAll("[data-best]").forEach(b => { b.onclick = () => { const v = best(b.dataset.best); Object.keys(v).forEach(k => { const i = box(b.dataset.best).querySelector(`[data-v=${k}]`); if (i) i.value = v[k]; }); dirty = true; }; });
    el.querySelectorAll("[data-own]").forEach(b => { b.onclick = () => busy(b, () => { const v = {}; box(b.dataset.own).querySelectorAll("[data-v]").forEach(i => { v[i.dataset.v] = i.value; }); return send(b.dataset.own, v); }); });
    el.querySelectorAll("[data-take]").forEach(b => { b.onclick = () => busy(b, () => send(b.dataset.take, best(b.dataset.take))); });
    el.querySelectorAll("[data-ownoff]").forEach(b => { b.onclick = () => busy(b, () => send(b.dataset.ownoff, {})); });
    el.querySelectorAll("[data-do]").forEach(b => { b.onclick = () => busy(b, async () => {
      if (["dark", "light", "day"].includes(b.dataset.do) && !confirm("Der Test dauert zwei bis drei Minuten. Dabei wird das Bild der Kamera mehrmals heller und dunkler, und Bewegungsalarme werden erst danach ausgewertet. Das Garagentor bricht den Test ab. Das Licht soll währenddessen gleich bleiben. Starten?")) return;
      const r = await api("tune", { id, do: b.dataset.do });
      if (!r.ok) return draw(x, r.error || "Nicht möglich");
      wait(Object.assign({}, x, { busy: true, text: "Startet" }));
    }); });
  };
  const wait = async first => {
    draw(first);
    for (let i = 0; i < 160; i++) {
      await new Promise(f => setTimeout(f, 3000));
      if (!el.isConnected) return;
      const g = await api("get");
      if (g.ok) { D.state = g.state; const x = stateOf(id).tune || {}; draw(x); if (!x.busy) return; }
    }
  };
  const now = stateOf(id).tune || {};
  now.busy ? wait(now) : draw(now);
}
// alarms of the camera itself: the plugin fetches them, nothing has to be entered in the camera except switching ONVIF on
function onvifBox(id, el) {
  const on = (D.config.cameras.find(c => c.id === id) || {}).onvif, s = on ? (((D.state || {}).cameras || {})[id] || {}).onvif : null;
  el.innerHTML = `<h4>Alarm der Kamera über ONVIF <a class="kz-helplink" href="index.php?tab=help#h-onvif">Hilfe</a></h4><p>Meldet die Kamera Bewegung, eine Person oder ein Fahrzeug, startet die Erkennung. Dafür muss in der Kamera ONVIF eingeschaltet sein.</p>
    <div class="kz-form"><label class="kz-check"><input type="checkbox" data-oon ${on ? "checked" : ""}> Alarm über ONVIF verwenden</label></div>
    ${s ? `<p><span class="kz-badge ${s.ok ? "ok" : "warn"}">${esc(s.text)}</span>${s.last ? ` Letzter Alarm: ${esc(since(s.last))}, ${esc(s.kind)}` : s.ok ? " Noch kein Alarm" : ""}</p>` : ""}
    <div class="kz-row"><button class="kz-btn small ghost" type="button" data-otest>Verbindung testen</button></div><div data-ores></div>`;
  const box = el.querySelector("[data-oon]"), b = el.querySelector("[data-otest]"), res = el.querySelector("[data-ores]");
  box.onchange = async () => { const r = await api("save_onvif", { id, on: box.checked }); if (r.ok) { D.config = r.config; toast("Gespeichert"); } onvifBox(id, el); };
  b.onclick = () => busy(b, async () => {
    res.innerHTML = "<p>Verbinde …</p>";
    const r = await api("onvif_test", { id });
    if (!r.ok) { res.innerHTML = `<div class="kz-alert">${esc(r.error || "Keine Verbindung")}</div>`; return; }
    const use = r.topics.filter(t => t.kind);
    res.innerHTML = `<p><span class="kz-badge ok">Verbindung klappt</span> Port ${esc(r.port)}</p>` + (use.length ? `<p>Diese Meldungen starten die Erkennung: ${[...new Set(use.map(t => t.kind))].map(esc).join(", ")}</p>`
      : `<p>Die Kamera hat gerade keine passende Meldung geschickt. Manche melden sich erst beim nächsten Alarm: einschalten und durch das Bild gehen.</p>`)
      + (r.topics.length ? `<details><summary>Alle Meldungen (${r.topics.length})</summary><ul>${r.topics.map(t => `<li><code>${esc(t.topic)}</code>${t.kind ? " – " + esc(t.kind) : ""}</li>`).join("")}</ul></details>` : "");
  });
}
// what else may start a recognition: contact of the garage door, a button; everything that arrives by MQTT
let TRIGGERS = null;
async function watchBox(id, el) {
  const cam = () => D.config.cameras.find(c => c.id === id) || {}, put = async list => { const r = await api("save_watch", { id, list }); if (r.ok) { D.config = r.config; toast("Gespeichert"); watchBox(id, el); } };
  const list = cam().watch || [];
  el.innerHTML = `<h4>Zusätzliche Auslöser</h4><p>Startet die Erkennung auch, wenn sich das Garagentor bewegt oder ein Taster gedrückt wird. Sie läuft dann mindestens 40 s und schaut später noch zweimal nach. So geht kein Auto verloren, wenn die Kamera selbst nicht auslöst.</p>
    ${list.length ? `<table class="kz-table"><tr><th>Auslöser</th><th>Wann</th><th></th></tr>${list.map((w, i) => `<tr><td>${esc(w.name)}</td><td>${w.kind === "alarm" ? "bei jedem Alarm der Kamera" : w.kind === "event" ? "bei Tastendruck" : "bei jeder Änderung, also auf und zu"}</td><td><button class="kz-btn small ghost" type="button" data-wdel="${i}">Entfernen</button></td></tr>`).join("")}</table>` : ""}
    <div class="kz-form"><label>Auslöser hinzufügen<select data-wadd><option value="">${D.config.mqtt.enabled ? "wird geladen …" : "Dafür MQTT einschalten (Reiter Loxone)"}</option></select></label></div>`;
  el.querySelectorAll("[data-wdel]").forEach(b => { b.onclick = () => busy(b, () => put(list.filter((w, i) => i !== Number(b.dataset.wdel)))); });
  if (!D.config.mqtt.enabled) return;
  if (!TRIGGERS) { const r = await api("triggers"); TRIGGERS = r.ok ? r.list : []; }
  const sel = el.querySelector("[data-wadd]");
  if (!sel) return;
  sel.innerHTML = `<option value="">${TRIGGERS.length ? "Bitte wählen" : "Nichts Passendes in MQTT gefunden"}</option>` + [...new Set(TRIGGERS.map(t => t.group))].map(g => `<optgroup label="${esc(g)}">${TRIGGERS.map((t, i) => t.group === g ? `<option value="${i}">${esc(t.name)}</option>` : "").join("")}</optgroup>`).join("");
  sel.onchange = () => {
    const t = TRIGGERS[sel.value];
    sel.value = "";
    if (t) list.some(w => w.topic === t.topic && w.field === t.field) ? toast("Ist schon in der Liste", true) : put(list.concat([t]));
  };
}
function bindCam(id, saved) {
  const box = $("cam-" + (id || "_neu")), out = box.querySelector("[data-out]"), on = (a, f) => { const b = box.querySelector(`[data-a=${a}]`); if (b) b.onclick = () => busy(b, f); };
  on("save", async () => {
    const camera = { orig_id: id };
    box.querySelectorAll("[data-f]").forEach(i => { camera[i.dataset.f] = i.value; });
    const r = await api("save_camera", { camera });
    if (r.ok) { D.config = r.config; toast("Gespeichert"); saved ? saved(camera.id.trim().toLowerCase()) : camerasTab(); }
  });
  on("del", async () => { if (!confirm(`Die ganze Kamera „${camOf(id).name || id}“ löschen?\n\nAdresse, Zugangsdaten, öffentliche Grenze, Bereiche und Auslöser gehen verloren, und die Erkennung stoppt. Einen einzelnen Bereich löschst du unter „Bereiche festlegen“.`)) return; const r = await api("delete_camera", { id }); if (r.ok) { D.config = r.config; saved ? saved("") : camerasTab(); } });
  if (id) { motionBox(id, box.querySelector("[data-motion]")); focusBox(id, box.querySelector("[data-focus]")); tuneBox(id, box.querySelector("[data-tune]")); onvifBox(id, box.querySelector("[data-onvif]")); watchBox(id, box.querySelector("[data-watch]")); }
  on("area", () => fetchPic(id, out, false, missing(camOf(id))));
  box.querySelectorAll("[data-draw]").forEach(b => { b.onclick = () => busy(b, () => b.dataset.draw === "hide" ? hideTool(id, out) : fetchPic(id, out, false, b.dataset.draw)); });
  on("test", () => fetchPic(id, out, true));
  on("hide", () => hideTool(id, out));
}
async function fetchPic(id, out, recognize, first) {
  if (first) out.scrollIntoView({ block: "center" });
  out.innerHTML = `<p>${recognize ? "Hole Bild und lese Kennzeichen (bis zu 30 s) …" : "Hole Bild …"}</p>`;
  const r = await api("picture", { id, recognize });
  if (!r.ok) out.innerHTML = `<div class="kz-alert">${esc(r.error || "Kein Bild")}</div>`;
  else showPic(id, r, out, recognize, first);
  return r;
}
const picUrl = id => `ajax.php?action=image&id=${encodeURIComponent(id)}&t=${Date.now()}`;
function showPic(id, r, out, recognize, first) {
  let res = "";
  if (recognize) res = r.plates.length ? `<table class="kz-table"><tr><th>Gelesen</th><th>Fahrzeug</th><th>Sicherheit</th><th>Breite im Bild</th></tr>${r.plates.map(p =>
    `<tr><td><code>${esc(p.text)}</code></td><td>${p.vehicle ? `<span class="kz-badge ok">${esc(p.vehicle)}</span>` : "unbekannt"}</td><td>${Math.round(p.conf * 100)} %${p.enough ? "" : " – zu unsicher, wird nicht gezählt"}</td><td>${p.width} Punkte${p.width < 60 ? " – zu klein, näher heranzoomen" : ""}</td></tr>`).join("")}</table>`
    : `<div class="kz-alert">Kein Kennzeichen gefunden. Steht ein Auto im markierten Bereich und ist das Kennzeichen groß genug?</div>`;
  const cam = () => D.config.cameras.find(c => c.id === id) || {};
  out.innerHTML = `${res}<div class="kz-edit" data-edit><h3>Bereiche festlegen</h3>
    <div class="kz-row"><button class="kz-btn small ghost" data-what="roi">Suchbereich</button><button class="kz-btn small ghost" data-what="zone">Garage</button><span data-areas></span><button class="kz-btn small ghost" data-what="ground">Grundstück</button><button class="kz-btn small ghost" data-what="new">Bereich hinzufügen</button><button class="kz-btn small ghost" data-border>Öffentliche Grenze</button></div>
    <div data-aform hidden></div>
    <p class="kz-hint" data-tip role="status"></p>
    <div class="kz-row"><button class="kz-btn small" data-t="done">Fertig</button><button class="kz-btn small ghost" data-t="back">Letzte Ecke zurück</button><button class="kz-btn small ghost" data-t="stop">Abbrechen</button><button class="kz-btn small ghost" data-t="corner">Ecke löschen</button><button class="kz-btn small ghost" data-t="redo">Neu zeichnen</button><button class="kz-btn small danger" data-t="del"></button></div>
    <div class="kz-pic draw"><div class="kz-clip" style="position:relative"><img src="${picUrl(id)}" alt="Kamerabild" draggable="false"><svg class="kz-shapes" viewBox="0 0 100 100" preserveAspectRatio="none"></svg><div data-names></div></div></div>
    <p><b>Suchbereich</b> (grün): Stelle, an der Kennzeichen zu sehen sind. Je kleiner, desto schneller. Fremder Grund und die Straße gehören nicht hinein. Steht dort kein eigenes Fahrzeug, etwa nach einem Kameraschwenk, sucht das Plugin deine Fahrzeuge im ganzen Bild.<br><b>Garage</b> (blau): Stelle, an der ein Auto hinter einem Tor oder im Dunkeln verschwinden kann, samt der Einfahrt davor. Verschwindet ein Kennzeichen dort, gilt das Fahrzeug weiter als da, bis das Plugin es wegfahren sieht.<br><b>Weitere Bereiche</b> (violett) mit eigenem Namen, zum Beispiel Carport oder Stellplatz: Das Plugin zeigt dann, wo ein Fahrzeug steht.<br><b>Grundstück</b> (gelb): Alles außerhalb gilt als Straße. Ein eigenes Auto ist dort nicht zu Hause, und fremde Kennzeichen werden dort nie gespeichert. Zeichne entlang der Grenze und dann um den Teil herum, der dir gehört, ruhig bis an den Bildrand.</p>
    <p><small>${r.size[0]} × ${r.size[1]} Punkte${r.ms ? `, ${r.ms} ms Rechenzeit` : ""}. Name und Uhrzeit, die die Kamera am Rand einblendet, werden übergangen.</small></p></div>`;
  const pic = out.querySelector(".kz-pic"), svg = out.querySelector(".kz-shapes"), tool = k => out.querySelector(`[data-t=${k}]`);
  const areas = () => cam().areas || [], areaOf = w => areas().find(a => "a" + a.id === w);
  // every area has free corners; older settings only know a rectangle
  const corners = a => !a ? null : Array.isArray(a) ? (a.length ? a : null) : a.poly || [[a.x, a.y], [a.x + a.w, a.y], [a.x + a.w, a.y + a.h], [a.x, a.y + a.h]];
  const shapeOf = w => w === "new" ? null : corners(w[0] === "a" ? areaOf(w) : cam()[w]);
  const nameOf = w => w === "roi" ? "Suchbereich" : w === "zone" ? "Garage" : w === "ground" ? "Grundstück" : w === "new" ? "Bereich" : areaOf(w).name;
  let what = "roi", line = null, shape = null, sel = -1, drag = null, fresh = null;      // line: being drawn; shape: finished, may be changed; fresh: name and kind of a new area
  const show = () => {
    const all = ["ground", "roi", "zone", ...areas().map(a => "a" + a.id)].map(w => [w, w === what ? shape : shapeOf(w)]).filter(x => x[1]).sort((x, y) => (x[0] === what) - (y[0] === what));
    const pts = p => p.map(q => `${q[0] * 100},${q[1] * 100}`).join(" "), dot = (q, c) => `<path class="${c}" d="M${q[0] * 100} ${q[1] * 100}h0"/>`, kind = w => w[0] === "a" || w === "new" ? "extra" : w;
    svg.innerHTML = all.map(([w, p]) => (w === "roi" && what === "roi" ? `<path class="dim" fill-rule="evenodd" d="M0 0H100V100H0ZM${p.map(q => `${q[0] * 100} ${q[1] * 100}`).join("L")}Z"/>` : "") + `<polygon class="${kind(w)} ${w === what ? "act" : ""}" points="${pts(p)}"/>`).join("")
      + (shape ? middles(shape).map(q => dot(q, "mid")).join("") + shape.map((q, i) => dot(q, i === sel ? "dot sel" : "dot")).join("") : "")
      + (line ? `<polyline class="${kind(what)} act" points="${pts(line)}"/>${line.map((q, i) => dot(q, i ? "dot" : "dot first")).join("")}` : "");
    out.querySelector("[data-names]").innerHTML = all.filter(x => x[0] !== "ground" && x[0] !== "roi").map(([w, p]) => `<span class="kz-name" style="left:${p.reduce((t, q) => t + q[0], 0) / p.length * 100}%;top:${p.reduce((t, q) => t + q[1], 0) / p.length * 100}%">${esc(nameOf(w))}</span>`).join("");
    tool("done").hidden = !line; tool("done").disabled = !line || line.length < 3; tool("back").hidden = !line || !line.length; tool("stop").hidden = !line || !shapeOf(what) && !line.length;
    tool("corner").hidden = !shape || sel < 0 || shape.length < 4; tool("redo").hidden = !shape; tool("del").hidden = !shape;
    tool("del").textContent = what === "roi" ? "Ganzes Bild verwenden" : nameOf(what) + " löschen";
    out.querySelector("[data-tip]").innerHTML = line ? (what === "new" && !(fresh && fresh.name) ? "Zuerst den Namen eingeben, dann im Bild die Ecken anklicken." : `<b>${esc(what === "new" ? fresh.name : nameOf(what))} zeichnen:</b> Klicke im Bild die Ecken der Reihe nach an, so viele du brauchst. Zum Schluss wieder auf die erste Ecke oder auf „Fertig“.${what === "roi" ? " Ohne Suchbereich gilt das ganze Bild." : ""}`)
      : `<b>${esc(nameOf(what))} ändern:</b> Ecke ziehen. Einen kleinen Punkt in der Mitte einer Linie ziehen, dann entsteht dort eine neue Ecke. In der Fläche anfassen, um alles zu verschieben. Gespeichert wird beim Loslassen.`;
  };
  const pick = (w, redo) => {
    what = w; sel = -1; drag = null;
    const p = redo ? null : shapeOf(w), a = areaOf(w), form = out.querySelector("[data-aform]");
    shape = p && p.map(q => q.slice()); line = shape ? null : [];
    out.querySelectorAll("[data-what]").forEach(x => x.classList.toggle("ghost", x.dataset.what !== w));
    form.hidden = !a && w !== "new"; form.innerHTML = a ? areaForm(a, true) : w === "new" ? areaForm(fresh || { name: "", kind: "open" }) : "";
    if (a) form.querySelector("[data-asave]").onclick = e => busy(e.target, () => store(shapeOf(w), formArea(form)));
    if (w === "new") form.oninput = () => { fresh = formArea(form); show(); };
    show();
  };
  const formArea = form => ({ name: form.querySelector("[data-aname]").value.trim(), kind: form.querySelector("[data-akind]").value });
  const areaForm = (a, save) => `<div class="kz-form"><label>Name<input data-aname maxlength="30" value="${esc(a.name)}" placeholder="Carport"></label>
    <label>Art<select data-akind><option value="open" ${a.kind === "open" ? "selected" : ""}>offen, z. B. Carport oder Stellplatz</option><option value="garage" ${a.kind === "garage" ? "selected" : ""}>mit Tor, z. B. zweite Garage</option></select><small>Offen: Verschwindet das Auto, ist es weggefahren. Mit Tor: Es gilt weiter als da.</small></label></div>
    ${save ? '<div class="kz-row"><button class="kz-btn small" type="button" data-asave>Name und Art speichern</button></div>' : ""}`;
  const showAreas = () => {
    out.querySelector("[data-areas]").innerHTML = areas().map(a => `<button class="kz-btn small ghost" data-what="a${a.id}">${esc(a.name)}</button> `).join("");
    out.querySelector("[data-what=new]").disabled = areas().length >= 6;
    out.querySelectorAll("[data-what]").forEach(b => { b.onclick = () => { if (b.dataset.what === "new") fresh = { name: "", kind: "open" }; pick(b.dataset.what); if (b.dataset.what === "new") out.querySelector("[data-aname]").focus({ preventScroll: true }); }; });
  };
  // p: corners, null = delete. After an error the drawing stays as it is
  const store = async (p, more) => {
    const w = what, name = w === "new" ? fresh.name : nameOf(w), a = areaOf(w);
    const r = w === "ground" ? await api("save_ground", { id, points: p || [] }) : w === "roi" || w === "zone" ? await api("save_roi", { id, what: w, roi: p && { poly: p } })
      : await api("save_area", p ? { id, area: Object.assign({}, w === "new" ? fresh : a, more, { poly: p }) } : { id, del: true, area: { id: a.id } });
    if (!r.ok) { if (what === w && shape) pick(w); return; }
    D.config = r.config;
    toast(p ? `${(more && more.name) || name} gespeichert` : w === "roi" ? "Ganzes Bild wird verwendet" : `${name} gelöscht`);
    showAreas();
    const l = areas().slice(-1)[0];
    pick(w === "new" && l ? "a" + l.id : p || w[0] !== "a" ? w : "roi");
  };
  const finish = () => {
    if (!line || line.length < 3) return toast("Mindestens 3 Ecken anklicken", true);
    const x = line.map(q => q[0]), y = line.map(q => q[1]);
    if (Math.max(...x) - Math.min(...x) < 0.02 || Math.max(...y) - Math.min(...y) < 0.02) return toast("Der Bereich ist zu klein", true);
    return busy(tool("done"), () => store(line.slice()));
  };
  tool("done").onclick = finish;
  tool("back").onclick = () => { line.pop(); show(); };
  tool("stop").onclick = () => pick(what);
  tool("redo").onclick = () => pick(what, true);
  tool("corner").onclick = () => store(shape.filter((q, i) => i !== sel));
  tool("del").onclick = () => { if (what === "roi" || confirm(`${nameOf(what)} löschen?`)) store(null); };
  out.querySelector("[data-border]").onclick = () => hideTool(id, out);
  const pos = e => picPos(pic, e), snap = p => { const q = toEdge(p); return px(pic, p, q) < 10 ? q : p; };
  pic.onpointerdown = e => {
    e.preventDefault();
    const p = pos(e);
    if (line) {
      if (what === "new" && !(fresh && fresh.name)) return toast("Zuerst einen Namen eingeben", true);
      if (line.length > 2 && px(pic, p, line[0]) < 16) return finish();
      if (line.length >= 40) return toast("Höchstens 40 Ecken", true);
      line.push(snap(p));
      return show();
    }
    const g = grabShape(pic, p, shape);
    sel = g && g.k >= 0 && !g.add ? g.k : -1;
    drag = g && { g, from: p, base: g.add ? shape.slice(0, g.k).concat([p], shape.slice(g.k)) : shape };
    if (drag) pic.setPointerCapture(e.pointerId);
    show();
  };
  pic.onpointermove = e => {
    const p = pos(e);
    if (!drag) { pic.style.cursor = line ? "" : cursorOf(grabShape(pic, p, shape)); return; }
    if (!drag.on && !moved(pic, p, drag.from)) return;
    drag.on = true;
    shape = drag.g.k >= 0 ? dragArea(drag.base, drag.g, drag.from, snap(p)) : what === "ground" ? dragArea(drag.base, drag.g, drag.from, p) : shift(drag.base, [p[0] - drag.from[0], p[1] - drag.from[1]]);
    show();
  };
  pic.onpointerup = () => { const d = drag; drag = null; if (d && d.on) store(shape); };
  pic.onpointercancel = () => { if (drag) pick(what); };
  showAreas(); pick(first || "roi");
  if (first) jumpTo(out.querySelector("[data-edit]"));
}
// brings the drawing tool onto the screen and keeps it there while the picture and the parts above are still loading, until the user does something
function jumpTo(el) {
  const go = () => el.isConnected ? el.scrollIntoView({ block: "start" }) : end(), watch = new ResizeObserver(go), ends = ["wheel", "pointerdown", "touchstart", "keydown"];
  const end = () => { watch.disconnect(); ends.forEach(t => removeEventListener(t, end, true)); };
  ends.forEach(t => addEventListener(t, end, true));
  watch.observe(document.body); watch.observe(view);
  go();
  setTimeout(end, 3000);
}
// which area is missing, for opening the tool with it
const missing = c => !c.ground ? "ground" : !c.zone ? "zone" : "roi";

// ------------------------------------------------------------------ public area: the user draws the border, the plugin blackens it
const inPoly = (p, a) => a.reduce((hit, q, i) => { const r = a[(i + 1) % a.length]; return (q[1] > p[1]) !== (r[1] > p[1]) && p[0] < (r[0] - q[0]) * (p[1] - q[1]) / (r[1] - q[1]) + q[0] ? !hit : hit; }, false);
const EDGE = [p => p[1], p => 1 - p[0], p => 1 - p[1], p => p[0]];                 // distance to top, right, bottom, left
const toEdge = p => { const d = EDGE.map(f => f(p)), i = d.indexOf(Math.min(...d)); return i === 0 ? [p[0], 0] : i === 1 ? [1, p[1]] : i === 2 ? [p[0], 1] : [0, p[1]]; };
const along = p => p[1] === 0 ? p[0] : p[0] === 1 ? 1 + p[1] : p[1] === 1 ? 3 - p[0] : 4 - p[1];       // way round the picture, 0 to 4
// moving with mouse or finger: a point, a line or the inside may be taken hold of
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const picPos = (pic, e) => { const b = pic.getBoundingClientRect(); return [clamp((e.clientX - b.left) / b.width, 0, 1), clamp((e.clientY - b.top) / b.height, 0, 1)]; };
const px = (pic, p, q) => { const b = pic.getBoundingClientRect(); return Math.hypot((p[0] - q[0]) * b.width, (p[1] - q[1]) * b.height); };
const moved = (pic, p, q) => px(pic, p, q) > 4;
const edgesOf = p => EDGE.map((f, i) => f(p) < 0.001 ? i : -1).filter(i => i >= 0);
const cursorOf = g => !g ? "" : g.cursor || "move";
function lineDist(pic, p, a, b) {
  const r = pic.getBoundingClientRect(), v = [(b[0] - a[0]) * r.width, (b[1] - a[1]) * r.height], w = [(p[0] - a[0]) * r.width, (p[1] - a[1]) * r.height];
  const t = clamp((v[0] * w[0] + v[1] * w[1]) / (v[0] * v[0] + v[1] * v[1] || 1), 0, 1);
  return Math.hypot(w[0] - t * v[0], w[1] - t * v[1]);
}
function grabArea(pic, p, a) {
  const d = a.map(q => px(pic, p, q)), k = d.indexOf(Math.min(...d));
  if (d[k] < 16) return { k, cursor: "grab" };
  return inPoly(p, a) || a.some((q, i) => lineDist(pic, p, q, a[(i + 1) % a.length]) < 12) ? { k: -1 } : null;
}
const dragArea = (a, g, from, to) => g.k >= 0 ? a.map((q, i) => i === g.k ? to : q) : moveArea(a, [to[0] - from[0], to[1] - from[1]]);
// whole area: corners of the picture stay, ends at the edge of the picture slide along it, so the border keeps its direction and leaves no gap
function moveArea(a, d) {
  const free = a.filter(p => !edgesOf(p).length);
  const s = [0, 1].map(k => free.length ? clamp(d[k], Math.min(0, 0.003 - Math.min(...free.map(p => p[k]))), Math.max(0, 0.997 - Math.max(...free.map(p => p[k])))) : d[k]);
  return a.map((p, i) => {
    const e = edgesOf(p);
    if (e.length > 1) return p.slice();
    if (!e.length) return [p[0] + s[0], p[1] + s[1]];
    const k = e[0] % 2 ? 0 : 1, o = 1 - k, n = [a[(i + a.length - 1) % a.length], a[(i + 1) % a.length]].filter(q => !edgesOf(q).includes(e[0])), r = p.slice();
    r[o] += s[o];
    if (n.length === 1 && Math.abs(p[k] - n[0][k]) > 0.01) r[o] -= s[k] * (p[o] - n[0][o]) / (p[k] - n[0][k]);
    r[o] = clamp(r[o], 0.003, 0.997);
    return r;
  });
}
// free areas: also the middle of a line may be taken hold of, there a new corner appears
const middles = a => a.length < 40 ? a.map((q, i) => { const r = a[(i + 1) % a.length]; return [(q[0] + r[0]) / 2, (q[1] + r[1]) / 2]; }) : [];
function grabShape(pic, p, a) {
  const g = grabArea(pic, p, a), d = middles(a).map(q => px(pic, p, q)), k = d.indexOf(Math.min(...d));
  return g && g.k >= 0 || !d.length || d[k] >= 12 ? g : { k: k + 1, add: true, cursor: "copy" };
}
const shift = (a, d) => { const s = [0, 1].map(k => clamp(d[k], -Math.min(...a.map(p => p[k])), 1 - Math.max(...a.map(p => p[k])))); return a.map(p => [p[0] + s[0], p[1] + s[1]]); };
// a line from edge to edge cuts the picture in two parts -> both as polygons
function halves(line) {
  const l = line.map(p => p.slice()), corner = [[0, 0], [1, 0], [1, 1], [0, 1]];
  l[0] = toEdge(l[0]); l[l.length - 1] = toEdge(l[l.length - 1]);
  const a = along(l[0]) % 4, b = along(l[l.length - 1]) % 4, cw = [], ccw = [];
  for (let k = Math.floor(b) + 1; k < (a > b ? a : a + 4); k++) cw.push(corner[k % 4]);
  for (let k = Math.ceil(b) - 1; k > (a < b ? a : a - 4); k--) ccw.push(corner[(k + 4) % 4]);
  return [l.concat(cw), l.concat(ccw)];
}
async function hideTool(id, out, done) {
  const cam = () => D.config.cameras.find(c => c.id === id) || {}, run = W.run;
  out.innerHTML = "<p>Hole Bild …</p>";
  if (!done) out.scrollIntoView({ block: "center" });
  const r = await api("picture", { id, recognize: false, raw: true });
  if (run !== W.run) return;
  if (!r.ok) { out.innerHTML = `<div class="kz-alert">${esc(r.error || "Kein Bild")}</div>`; return; }
  let areas = (cam().hide || []).map(a => a.map(p => p.slice())), line = null, parts = null, sel = -1, drag = null, changed = false;
  out.innerHTML = `<h3 class="kz-edit" data-top>Öffentliche Grenze</h3><p>${cam().hide_show ? "Trenne Straße, Gehsteig und Nachbargrund von deinem Grundstück. <b>Du hast die Schwärzung aufgehoben</b>, der Bereich bleibt deshalb sichtbar und wird ausgewertet." : "Schließe Straße, Gehsteig und Nachbargrund aus. Der Bereich wird sofort nach dem Holen des Bildes geschwärzt: Das Plugin erkennt, zeigt und speichert dort nichts, auch keine Personen."} Die Aufnahmen der Kamera selbst ändert das nicht.</p>
    <div class="kz-row"><button class="kz-btn" data-h="new">Grenze zeichnen</button><button class="kz-btn" data-h="end">Grenze fertig</button><button class="kz-btn ghost" data-h="back">Letzten Punkt zurück</button><button class="kz-btn ghost" data-h="stop">Abbrechen</button><button class="kz-btn danger" data-h="del">Bereich löschen</button></div>
    <p class="kz-hint" data-help role="status"></p>
    <div class="kz-pic draw kz-hide ${cam().hide_show ? "open" : ""}"><div class="kz-clip" style="position:relative"><img src="ajax.php?action=image&kind=raw&id=${encodeURIComponent(id)}&t=${Date.now()}" alt="Kamerabild" draggable="false"><svg viewBox="0 0 100 100" preserveAspectRatio="none"></svg></div></div>
    <div class="kz-row"><button class="kz-btn" data-h="save">Speichern</button><button class="kz-btn ghost" data-h="none">Ohne Grenze fortfahren</button></div>
    <div class="kz-alert" data-warn hidden><b>Ohne öffentliche Grenze fortfahren?</b>${HIDE_WARN}
      ${check("h-sure", false, "Ich habe das gelesen und möchte ohne Grenze fortfahren")}
      <div class="kz-row"><button class="kz-btn danger" data-h="sure" disabled>Ohne Grenze fortfahren</button><button class="kz-btn ghost" data-h="no">Zurück zum Zeichnen</button></div></div>
    <p><small>Lass über deinem Grundstück etwas Platz: Ein Auto an der Grenze ragt im Bild nach oben über sie hinaus. Zusteller, die nur auf der Straße vorbeifahren, sieht das Plugin danach nicht mehr. Nach einem Kameraschwenk passt die Grenze nicht mehr. Das Plugin merkt das und speichert dann keine Bilder, bis du sie neu zeichnest.</small></p>`;
  const pic = out.querySelector(".kz-hide"), svg = pic.querySelector("svg"), btn = k => out.querySelector(`[data-h=${k}]`);
  const pts = a => a.map(p => `${p[0] * 100},${p[1] * 100}`).join(" "), dots = a => a.map(p => `<path d="M${p[0] * 100} ${p[1] * 100}h0"/>`).join("");
  const show = () => {
    svg.innerHTML = areas.map((a, i) => `<polygon class="${i === sel ? "sel" : ""}" points="${pts(a)}"/>`).join("") + areas.map(dots).join("")
      + (parts ? parts.map((a, i) => `<polygon class="ask${i}" points="${pts(a)}"/>`).join("") : "") + (line ? `<polyline points="${pts(line)}"/>${dots(line)}` : "");
    btn("new").hidden = !!line || !!parts || areas.length >= 6;
    btn("end").hidden = btn("back").hidden = !line || !!parts; btn("end").disabled = !line || line.length < 2;
    btn("stop").hidden = !(line && line.length) && !parts; btn("del").hidden = sel < 0 || !!line;
    btn("save").disabled = !!line || !areas.length && !(cam().hide || []).length || !changed && !cam().hide_ask;
    btn("none").hidden = areas.length > 0 || !!line && line.length > 0;
    out.querySelector("[data-help]").textContent = parts ? `Jetzt auf die öffentliche Seite tippen.${cam().hide_show ? "" : " Sie wird schwarz."}`
      : line ? "Klicke die Grenze Punkt für Punkt an, von einem Bildrand zum anderen, dann „Grenze fertig“. Für eine Fläche mitten im Bild klickst du zum Schluss wieder auf den ersten Punkt."
      : areas.length ? "Verschieben: Linie oder Fläche anfassen und ziehen, dann bewegt sich die ganze Grenze. Ziehst du an einem Punkt, bewegt sich nur er. Danach „Speichern“. Zum Löschen einen Bereich antippen." : "Klicke auf „Grenze zeichnen“.";
  };
  const pos = e => picPos(pic, e), near = (p, q) => px(pic, p, q) < 16;
  const snap = p => { const q = toEdge(p); return near(p, q) ? q : p; };
  const add = a => { areas.push(a); line = parts = null; sel = -1; changed = true; dirty = true; };
  pic.onpointerdown = e => {
    e.preventDefault();
    const p = pos(e);
    if (parts) { const a = parts.find(x => inPoly(p, x)); if (a) add(a); return show(); }
    if (line) {
      if (line.length > 2 && near(p, line[0])) add(line);
      else if (line.length < 40) line.push(snap(p));
      return show();
    }
    sel = -1; drag = null;
    for (let i = areas.length - 1; i >= 0 && !drag; i--) { const g = grabArea(pic, p, areas[i]); if (g) { sel = i; drag = { g, from: p, base: areas[i] }; pic.setPointerCapture(e.pointerId); } }
    show();
  };
  pic.onpointermove = e => {
    const p = pos(e);
    if (!drag) { pic.style.cursor = line || parts ? "" : cursorOf(areas.map(a => grabArea(pic, p, a)).find(g => g)); return; }
    if (!drag.on && !moved(pic, p, drag.from)) return;
    drag.on = changed = dirty = true;
    areas[sel] = dragArea(drag.base, drag.g, drag.from, drag.g.k >= 0 ? snap(p) : p);
    show();
  };
  pic.onpointerup = pic.onpointercancel = () => { drag = null; };
  btn("new").onclick = () => { warn(false); line = []; sel = -1; show(); };
  btn("back").onclick = () => { line.pop(); show(); };
  btn("stop").onclick = () => { line = parts = null; show(); };
  btn("end").onclick = () => { parts = halves(line); show(); };
  btn("del").onclick = () => { areas.splice(sel, 1); sel = -1; changed = dirty = true; show(); };
  const store = async list => {
    const first = list.length && !(cam().hide || []).length && !cam().hide_ask, a = await api("save_hide", { id, areas: list, view: r.view });
    if (!a.ok) return;
    D.config = a.config; dirty = false;
    toast(list.length && !cam().hide_show ? "Öffentlicher Bereich ausgesperrt" : "Gespeichert");
    if (first && confirm("Ältere Bilder im Protokoll zeigen den Bereich noch. Alle bisherigen Bilder löschen? Die Einträge selbst bleiben.")) { const x = await api("pictures_clear"); if (x.ok) toast(`${x.n} Bilder gelöscht`); }
    if (done) done();
    out.innerHTML = "<p>Hole Bild …</p>";
    const n = await api("picture", { id, recognize: false });
    if (run !== W.run) return;
    out.innerHTML = `<div class="kz-okbox">${list.length ? "Gespeichert. So sieht das Plugin das Bild ab jetzt:" : "Gespeichert. Es wird nichts geschwärzt."}</div>${n.ok ? `<div class="kz-pic"><img src="${picUrl(id)}" alt="Kamerabild"></div>` : `<div class="kz-alert">${esc(n.error || "Kein Bild")}</div>`}<div class="kz-row"><button class="kz-btn ghost" data-again>Grenze ändern</button></div>`;
    out.querySelector("[data-again]").onclick = () => hideTool(id, out, done);
  };
  const warn = on => { out.querySelector("[data-warn]").hidden = !on; $("h-sure").checked = false; btn("sure").disabled = true; if (on) out.querySelector("[data-warn]").scrollIntoView({ block: "center" }); };
  btn("save").onclick = () => areas.length ? busy(btn("save"), () => store(areas)) : warn(true);
  btn("none").onclick = () => { line = null; show(); warn(true); };
  btn("no").onclick = () => warn(false);
  $("h-sure").onchange = e => { btn("sure").disabled = !e.target.checked; };
  btn("sure").onclick = () => busy(btn("sure"), () => store([]));
  if (!areas.length) line = [];                          // nothing there yet: the first click already counts
  show();
  if (!done) jumpTo(out.querySelector("[data-top]"));
}
// neither drawn nor skipped: also cameras from before 0.9.3; only new ones keep no pictures until then
const undecided = cam => !(cam.hide || []).length && !cam.hide_skip;
const hideNote = (cam, link) => `<div class="kz-alert"><b>Datenschutz: Öffentliche Grenze fehlt noch.</b> ${cam.hide_ask ? "Bis dahin speichert das Plugin von dieser Kamera keine Bilder." : "Bilder können Straße, Gehsteig oder Nachbargrund zeigen."} ${link ? `<a class="kz-btn small" href="index.php?tab=cameras&edit=hide&cam=${encodeURIComponent(cam.id)}">Grenze festlegen</a>` : '<button class="kz-btn small" type="button" data-draw="hide">Grenze festlegen</button>'} oder <button class="kz-btn small" type="button" data-ignore="hide" data-cam="${esc(cam.id)}">Ignorieren</button></div>`;
const turnedNote = (cam, s) => (s.weather ? `<div class="kz-alert"><b>Keine Auswertung möglich, vermutlich wegen Schlechtwetter</b> (seit ${esc(since(s.weather))}). Bei Nebel, starkem Regen oder Schnee sind Kennzeichen nicht lesbar. Geparkte Autos bleiben solange „da“. Das Plugin prüft alle 10 Minuten neu. Bleibt die Meldung bei gutem Wetter, sieh nach, ob die Kamera verschmutzt ist.</div>` : "") + viewNote(cam, s);
const viewNote = (cam, s) => undecided(cam) ? hideNote(cam, true) : !s.turned || s.turned.why === "ask" ? ""
  : `<div class="kz-alert"><b>Die Kamera zeigt etwas anderes als beim Festlegen der öffentlichen Grenze.</b> Deshalb werden keine Bilder gespeichert oder verschickt. Hast du sie geschwenkt, <a href="index.php?tab=cameras&edit=hide&cam=${encodeURIComponent(cam.id)}">zeichne die Grenze neu</a>. Liegt es nur am Licht, etwa bei Nacht: <button class="kz-btn small" data-same="${esc(cam.id)}">Grenze passt noch</button></div>`;

// ------------------------------------------------------------------ vehicles
// words on many company cars (the same list is in lettering.py): they never count alone
const COMMON = new Set("aller alles angebot at auf aus bei beratung com das dein deine dem den der die dienst dienste ein eine elektro elektrotechnik energie euch euer fax firma fuer für gas gmbh gut handel haus heizung ihr ihre info installation internet ist kundendienst lieferservice mehr meister meisterbetrieb mit montage netz neu notdienst office online partner planung qualität reparatur sanitär service sie solar strom team technik tel telefon transport transporte und uns unser unsere verkauf vermietung vom von wasser web wir www zum zur".split(" "));
const generic = t => (String(t).toLowerCase().match(/[\p{L}\p{N}]+/gu) || []).every(w => w.length < 3 || COMMON.has(w));
async function suggestBox(el) {
  const r = await api("suggestions");
  if (!r.ok || !r.rows.length) { el.innerHTML = ""; return; }
  const name = id => (D.config.vehicles.find(v => v.id === id) || {}).name || "?";
  el.innerHTML = `<div class="kz-alert"><b>Vorschläge für die Aufschrift</b><p>Diese Texte hat das Plugin auf deinen Fahrzeugen gelesen, während das Kennzeichen sicher erkannt war. Übernimm nur, was wirklich auf dem Auto steht.</p>
    <table class="kz-table">${r.rows.map((x, i) => `<tr><td>${esc(name(x.id))}</td><td><b>${esc(x.text)}</b></td><td>bei ${esc(x.n)} Fahrten</td><td><button class="kz-btn small" data-yes="${i}">Übernehmen</button> <button class="kz-btn small ghost" data-never="${i}">Nicht mehr vorschlagen</button></td></tr>`).join("")}</table></div>`;
  const act = (b, i, action) => busy(b, async () => {
    const x = r.rows[i], a = await api(action, { id: x.id, words: [x.text] });
    if (a.ok) { D.config = a.config; toast(action === "add_words" ? `Bei ${name(x.id)} übernommen` : "Wird nicht mehr vorgeschlagen"); redraw(vehiclesTab, wVehicles); }
  });
  el.querySelectorAll("[data-yes]").forEach(b => { b.onclick = () => act(b, b.dataset.yes, "add_words"); });
  el.querySelectorAll("[data-never]").forEach(b => { b.onclick = () => act(b, b.dataset.never, "skip_words"); });
}
function vehiclesTab() {
  const row = v => `<tr data-id="${v.id}"><td>${v.id || "neu"}</td><td><input data-f="name" value="${esc(v.name)}" placeholder="Enyaq" maxlength="40"></td><td><input data-f="plate" value="${esc(v.plate)}" placeholder="RI-123AB" maxlength="15"></td>
    <td><input data-f="words" value="${esc((v.words || []).join(", "))}" placeholder="z. B. Firmenname, Werbespruch" maxlength="700"></td>
    <td><input type="checkbox" data-f="street" aria-label="Auch auf der Straße" ${v.street ? "checked" : ""}></td><td><input type="checkbox" data-f="enabled" aria-label="Aktiv" ${v.enabled ? "checked" : ""}></td><td><button class="kz-btn small" data-a="save">Speichern</button> ${v.id ? `<button class="kz-btn small danger" data-a="del">Löschen</button>` : ""}</td></tr>`;
  view.innerHTML = `<div class="kz-card"><h3>Bekannte Fahrzeuge</h3>
    <table class="kz-table kz-form-table"><tr><th>Nr.</th><th>Name</th><th>Kennzeichen</th><th>Aufschrift (freiwillig)</th><th>Auch auf der Straße</th><th>Aktiv</th><th></th></tr>${D.config.vehicles.map(row).join("")}${row({ id: 0, name: "", plate: "", enabled: true })}</table>
    <p>Bindestrich, Leerzeichen und Wappen spielen keine Rolle. Die Nummer bleibt gleich, solange das Fahrzeug eingetragen ist; Loxone bekommt sie als <code>vehicle_id</code>.</p>
    <p><b>Auch auf der Straße:</b> Für Autos, die auch vor dem Grundstück parken, zum Beispiel Besuch. Das Auto gilt dann auch dort als eingetroffen und weggefahren. Vorbeifahren allein zählt nicht. Ist die Straße geschwärzt, sieht das Plugin dort nichts.</p>
    <p><b>Aufschrift:</b> Texte auf dem Auto, mit Beistrich getrennt. Ab zwei Texten müssen mindestens zwei davon passen. Das Auto steht dann nicht mehr als fremdes Fahrzeug im Protokoll. Ist das Kennzeichen nur unsicher lesbar, hilft die Aufschrift bei Ankunft und Abfahrt. Allein genügt sie dafür nicht, denn Firmenautos sehen oft gleich aus. Für ein Tor zählt sie nie.</p>
    ${D.config.vehicles.filter(v => (v.words || []).some(generic)).map(v => `<p><small><b>${esc(v.name)}:</b> ${v.words.filter(generic).map(w => `„${esc(w)}“`).join(", ")} ${v.words.filter(generic).length === 1 ? "steht" : "stehen"} auf vielen Firmenautos und ${v.words.filter(generic).length === 1 ? "zählt" : "zählen"} nur zusammen mit einem eindeutigen Text.</small></p>`).join("")}
    <div id="v-suggest"></div>
    <p><small><b>Datenschutzhinweis:</b> Hier gehören nur eigene Fahrzeuge hinein. Kennzeichen von Familie oder Besuch trage nur mit deren Einverständnis ein, denn ihr Kommen und Gehen wird protokolliert.</small></p></div>
    <div class="kz-card kz-hint"><b>Kein Schlüssel:</b> Ein Kennzeichen lässt sich mit einem Ausdruck fälschen. Tor oder Garage deshalb nie nur damit öffnen, sondern zusammen mit einem zweiten Merkmal, zum Beispiel dem BLE-Anhänger im Auto.</div><div id="v-access"></div><div id="v-unknown"></div>`;
  if ($("v-access")) accessCard($("v-access"));
  if ($("v-suggest")) suggestBox($("v-suggest"));
  if ($("v-unknown")) unknownBox($("v-unknown"));
  view.querySelectorAll("tr[data-id]").forEach(tr => {
    const id = Number(tr.dataset.id);
    tr.querySelector("[data-a=save]").onclick = async () => {
      const f = k => tr.querySelector(`[data-f=${k}]`);
      const r = await api("save_vehicle", { vehicle: { id, name: f("name").value, plate: f("plate").value, words: f("words").value, street: f("street").checked, enabled: f("enabled").checked } });
      if (r.ok) { D.config = r.config; toast("Gespeichert"); redraw(vehiclesTab, wVehicles); }
    };
    const del = tr.querySelector("[data-a=del]");
    if (del) del.onclick = async () => { if (!confirm("Fahrzeug löschen?")) return; const r = await api("delete_vehicle", { id }); if (r.ok) { D.config = r.config; redraw(vehiclesTab, wVehicles); } };
  });
}

// ------------------------------------------------------------------ headlight flash and proofs
const proofBadge = p => `<span class="kz-badge ${p.ok ? "ok" : "warn"}">${esc(p.name)}: ${p.ok ? "ja" : esc(p.why || "nein")}</span>`;
const flashText = e => `${e.n}× aufgeblendet${e.grey ? ", Graubild" : ""}<br>${proofBadge({ name: "Kennzeichen", ok: e.plate })} ${(e.proofs || []).map(proofBadge).join(" ")} <b>${e.sent ? `Auslöser gesendet${e.close ? ": Tor zu" : ""}` : e.allowed ? "Freigabe, nichts gesendet" : "keine Freigabe"}${!e.sent && e.why ? ": " + esc(e.why) : ""}</b>`;
const accessOf = v => Object.assign({ flash: false, output: false, close: false, spot: false, mode: "all", proofs: [] }, v.access || {});
// a tag that lies in the car tells about leaving and arriving (the same rule as proofs.in_car)
const plain = t => String(t || "").replace(/[^\p{L}\p{N}_]/gu, "").toLowerCase();
const inCar = (p, v) => p.kind !== "event" && (typeof p.car === "boolean" ? p.car : p.field === "is_online" && !!plain(p.name) && plain(p.name) === plain(v.name));
const MODES = [
  ["all", "Kennzeichen und alle Nachweise", "Am sichersten: Das Kennzeichen wurde gelesen, und alle gewählten Nachweise sind da."],
  ["any", "Kennzeichen und einer der Nachweise", "Empfohlen: Das Kennzeichen wurde gelesen, dazu ist zum Beispiel der Taster oder das iPhone da."],
  ["one", "einer der Nachweise, auch ohne Kennzeichen", "Hilft bei Nacht oder verschmutztem Kennzeichen. Ohne Kennzeichen zählt ein Nachweis nur in den 5 Minuten, nachdem er dazugekommen ist, sonst würde der Anhänger im geparkten Auto jede Lichthupe freigeben."],
  ["plate", "Kennzeichen allein oder einer der Nachweise", "<b>Unsicher:</b> Ein Kennzeichen lässt sich ausdrucken, und aufblenden kann jeder. Wer dein Kennzeichen kennt, käme damit in die Garage.", true]];
let PROOFS = null;                                       // what exists on this LoxBerry
// places the test with the phone has remembered for this car
const placesOf = id => { const s = new Set(); Object.values((D.state || {}).cameras || {}).forEach(c => Object.keys((c.flash_site || {}).spots || {}).forEach(k => { if (k.startsWith(id + " ")) s.add(k.endsWith("close") ? "Wegfahren" : "Ankommen"); })); return [...s]; };
const LIGHT = { dark: "Dunkelheit", light: "Scheinwerfer", day: "Tageslicht" };
// lights that looked like a headlight flash but did not count
function seenLights(cams) {
  return cams.map(c => {
    const s = (((D.state || {}).cameras || {})[c.id] || {}).flash_site || {}, rows = s.seen || [];
    return `${s.locked ? `<div class="kz-alert"><b>${esc(c.name)}: Lichthupe gesperrt bis ${esc(since(s.locked))}.</b> Es gab zu viele Lichter an verschiedenen Stellen. Jedes weitere verlängert die Sperre. Das Tor lässt sich mit dem Taster öffnen.</div>` : ""}
      ${rows.length ? `<details><summary>Verworfene Lichter${cams.length > 1 ? " " + esc(c.name) : ""} (${rows.length === 30 ? "die letzten 30" : rows.length})</summary><p><small>Sah aus wie eine Lichthupe, hat aber nicht gezählt. Fotos und Einträge werden nach 3 Tagen gelöscht.</small></p>
        <table class="kz-table"><tr><th>Zeit</th><th>Grund</th><th>Messwerte</th><th>Foto</th></tr>${rows.map(r => `<tr><td>${esc(since(r.ts))}</td><td>${esc(r.why)}</td><td>${esc(LIGHT[r.light] || "")}, ${esc(r.rise)} Stufen heller, ${Math.round(100 * r.dark)} % Restlicht</td><td>${r.pic ? `<button class="kz-thumb" type="button" data-seen="${esc(r.k)}" aria-label="Foto vergrößern"><img loading="lazy" alt="" src="ajax.php?action=seen_image&k=${encodeURIComponent(r.k)}"></button>` : "–"}</td></tr>`).join("")}</table>
        <div class="kz-row"><button class="kz-btn small ghost" type="button" data-seenclear="${esc(c.id)}">Alle löschen</button></div></details>` : ""}`;
  }).join("");
}
async function accessCard(el, open) {
  const cars = D.config.vehicles, cams = D.config.cameras;
  if (!cars.length || !cams.length) { el.innerHTML = ""; return; }
  const car = cars.find(v => v.id === open), a = car ? accessOf(car) : null, draft = car ? a.proofs.map(p => Object.assign({}, p)) : [];
  const short = v => { const x = accessOf(v), m = MODES.find(y => y[0] === x.mode); return `<tr class="${v === car ? "kz-sel" : ""}"><td>${esc(v.name)}${v.enabled ? "" : " <small>(nicht aktiv)</small>"}</td>
    <td><span class="kz-badge ${x.flash ? "ok" : "grey"}">${x.flash ? "ein" : "aus"}</span></td><td>${x.flash ? esc(m[1]) : ""}</td><td>${x.flash ? x.proofs.map(p => { const st = (((D.state || {}).proofs || {})[v.id] || []).find(y => y.name === p.name); return `<span class="kz-badge ${st && st.ok ? "ok" : "grey"}">${esc(p.name)}</span>`; }).join(" ") || "keine" : ""}</td>
    <td>${x.flash ? (x.output ? "<b>ja</b>" : "nein, nur Protokoll") : ""}</td><td>${x.flash ? (x.close ? "<b>ja</b>" : "nein") : ""}</td><td><button class="kz-btn small ${x.flash ? "ghost" : ""}" data-car="${v.id}">${x.flash ? "Ändern" : "Einrichten"}</button></td></tr>`; };
  el.innerHTML = `<div class="kz-card"><h3>Garagentor mit der Lichthupe <a class="kz-helplink" href="index.php?tab=help#h-flash">Hilfe</a></h3>
    <p>Das Plugin prüft, wer da ist: am Kennzeichen, am Shelly-Taster, am iPhone oder an einer anderen Anwesenheit. Blendest du dann zweimal kurz auf, sendet es den <b>Auslöser für das Tor</b> an Loxone. Jeder Versuch steht mit Bild im Protokoll.</p>
    <table class="kz-table"><tr><th>Fahrzeug</th><th>Lichthupe</th><th>Freigabe durch</th><th>Nachweise</th><th>Öffnet das Tor</th><th>Schließt beim Wegfahren</th><th></th></tr>${cars.map(short).join("")}</table>
    <p><small>Weitere Fahrzeuge trägst du oben unter „Bekannte Fahrzeuge“ ein, danach stehen sie hier.${cars.some(v => accessOf(v).flash && accessOf(v).output) ? " Für das Tor genügt in Loxone ein Eingang: <code>open</code> gilt für alle Fahrzeuge, <code>open_N</code> nur für das mit der Nummer N." : ""}${cars.some(v => accessOf(v).flash && accessOf(v).close) ? " Zum Schließen gibt es <code>close</code> und <code>close_N</code>." : ""}</small></p>
    ${seenLights(cams)}
    ${car ? `<div class="kz-edit"><h4>${esc(car.name)} einrichten</h4><div class="kz-form">
      ${check("a-flash", a.flash || !car.access, "Bei diesem Fahrzeug auf Lichthupe achten")}
      <label>Freigabe durch<select id="a-mode">${MODES.map(m => `<option value="${m[0]}" ${(car.access ? a.mode : "any") === m[0] ? "selected" : ""}>${m[1]}</option>`).join("")}</select></label>
      ${check("a-output", a.output, "Auslöser fürs Tor an Loxone senden")}
      ${check("a-close-door", a.close, "Beim Wegfahren das Tor mit der Lichthupe schließen")}
      ${check("a-spot", a.spot, "Lichthupe nur am gemerkten Platz zählen lassen")}</div>
    <p id="a-place"><small>${placesOf(car.id).length ? `Gemerkt beim Test am Handy: ${placesOf(car.id).join(", ")}.` : "Noch kein Platz gemerkt. Mach zuerst den Test am Handy, sonst geht mit diesem Haken kein Signal ans Tor."} Hält die meisten falschen Auslöser ab.</small></p>
    <div id="a-closing" class="kz-alert" ${a.close ? "" : "hidden"}><b>Nur mit Lichtschranke oder Hinderniserkennung am Tor.</b> Die Kamera sieht nicht, ob jemand im Tor steht. Verbinde <code>close</code> in Loxone nur mit „Zu“, nie mit einem Taster zum Umschalten.</div>
    <div id="a-risk"></div>
    <div id="a-list"></div>
    <div class="kz-form"><label>Nachweis hinzufügen<select id="a-add"><option value="">wird geladen …</option></select></label></div>
    <div id="a-own" class="kz-form" hidden><label>Name<input id="a-name" maxlength="60" placeholder="Handy Alex"></label><label>MQTT-Thema<input id="a-topic" maxlength="200"></label>
      <label>Feld<input id="a-field" maxlength="60"><small>nur bei JSON-Meldungen, sonst leer</small></label><label>Wert, wenn da<input id="a-value" maxlength="60" value="1"></label>
      <label>Art<select id="a-kind"><option value="state">Zustand (da oder nicht da)</option><option value="event">Tastendruck (gilt 60 s)</option></select></label><button class="kz-btn small" id="a-take" type="button" style="align-self:center;justify-self:start">Übernehmen</button></div>
    <div class="kz-row"><button class="kz-btn" id="a-save">Speichern</button><button class="kz-btn ghost" id="a-close">Schließen</button></div></div>` : ""}
    <p><small>Am besten ist ein Tastendruck oder ein Anhänger, der im Auto liegt. iPhone, „Person anwesend“ und „zu Hause laut Hersteller“ melden oft erst später, und das iPhone ist auch da, wenn du schon im Haus bist. Unverschlüsselte BLE-Signale lassen sich aufzeichnen und nachmachen.</small></p>
    <p><small><b>In Loxone:</b> Mit <code>open</code> nur „Auf“ ansteuern, nie umschalten. Und nur, wenn der Torkontakt „zu“ meldet und die Alarmanlage unscharf ist. Für jedes Fahrzeug gibt es höchstens einen Auslöser je Minute.</small></p>
    <h4>Mit dem Handy testen</h4>
    <p>Zeigt im Auto das Kamerabild, erklärt jeden Versuch und merkt sich, wo du stehen sollst. Getrennt für Dunkelheit, Scheinwerfer und Tageslicht.</p>
    <div class="kz-row"><a class="kz-btn" href="lichthupe.php${car ? "?car=" + car.id : ""}" target="_blank" rel="noopener">Testseite öffnen</a> <span><code>${esc(new URL("lichthupe.php", location.href).href)}</code>${cbtn(new URL("lichthupe.php", location.href).href)}</span></div>
    <p><small>Ohne Anmeldung am Handy: <a href="index.php?tab=settings#s-phones">QR-Code anlegen</a> und dabei den Lichthupen-Test erlauben.</small></p>
    <h4>Schnelltest</h4>
    <div class="kz-form">${cams.length > 1 ? `<label>Kamera<select id="a-cam">${cams.map(c => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join("")}</select></label>` : ""}
      <label>Videostrom<input id="a-video" placeholder="leer = selbst wählen (INSTAR, Shelly)"><small>rtsp://…, am besten der kleine Strom. Benutzer und Passwort kommen von der Kamera.</small></label></div>
    ${D.mail ? check("a-mail", localStorage.getItem("kz-mail") !== "0", "Ergebnis mit Bild per E-Mail schicken, an die im LoxBerry eingetragene Adresse") : `<p><small>Für eine E-Mail mit dem Ergebnis zuerst im LoxBerry unter „Mailserver“ den Versand einrichten.</small></p>`}
    <div class="kz-row"><button class="kz-btn ghost" id="a-vsave">Videostrom speichern</button><button class="kz-btn" id="a-test">Test starten (60 s)</button></div>
    <p>Stell das Auto in die Einfahrt, starte den Test am Handy und blende zweimal kurz auf. Der Test sendet nie einen Auslöser. Warte vor dem nächsten Versuch drei Sekunden.</p><div id="a-out" role="status"></div></div>`;
  const cam = () => cams.find(c => c.id === ($("a-cam") ? $("a-cam").value : cams[0].id));
  const video = () => { $("a-video").value = cam().video || ""; };
  video();
  if ($("a-cam")) $("a-cam").onchange = video;
  el.querySelectorAll("[data-seen]").forEach(b => { b.onclick = () => { const d = document.createElement("dialog"); d.className = "kz-big"; d.innerHTML = `<img alt="Foto zum verworfenen Licht" src="${b.querySelector("img").src}"><button class="kz-btn small" type="button">Schließen</button>`; document.body.appendChild(d); d.querySelector("button").onclick = () => d.close(); d.onclose = () => d.remove(); d.showModal(); }; });
  el.querySelectorAll("[data-seenclear]").forEach(b => { b.onclick = () => busy(b, async () => { if (!confirm("Alle verworfenen Lichter mit Fotos löschen?") || !(await api("flash_clear", { id: b.dataset.seenclear })).ok) return; b.closest("details").remove(); toast("Gelöscht"); }); });
  const same = () => !car || JSON.stringify([$("a-flash").checked, $("a-output").checked, $("a-close-door").checked, $("a-spot").checked, $("a-mode").value, draft]) === before;
  const leave = id => { if (same() || confirm("Änderungen verwerfen?")) accessCard(el, id); };
  let before = "";
  el.querySelectorAll("[data-car]").forEach(b => { b.onclick = () => leave(Number(b.dataset.car)); });
  $("a-vsave").onclick = async () => { const r = await api("save_video", { id: cam().id, video: $("a-video").value.trim() }); if (r.ok) { D.config = r.config; toast("Gespeichert"); } };
  $("a-test").onclick = () => busy($("a-test"), async () => {
    const id = cam().id, begin = D.now, out = $("a-out");
    const mail = !!($("a-mail") && $("a-mail").checked);
    if ($("a-mail")) localStorage.setItem("kz-mail", mail ? "1" : "0");
    if (!(await api("flash_test", { id, mail })).ok) return;
    out.textContent = "Verbinde mit dem Videostrom …";
    for (let i = 0; i < 90 && $("a-out") === out; i++) {
      await new Promise(f => setTimeout(f, 1500));
      const r = await api("get"), f = r.ok ? ((r.state.cameras || {})[id] || {}).flash || {} : {};
      if (!f.ts || f.ts < begin - 1 || !f.test) { if (i > 8) { out.innerHTML = `<div class="kz-alert">Der Dienst antwortet nicht.</div>`; return; } continue; }
      const hits = (f.hits || []).map(x => `<span class="kz-badge ok">${new Date(x.ts * 1000).toLocaleTimeString("de-AT")}: ${x.n}× aufgeblendet${x.grey ? ", Graubild" : ""}${x.road ? ", auf der Straße (zählt nur zum Schließen)" : ""}</span>`).join(" ");
      const weak = (f.weak || []).reduce((a, x) => !a || x.rise > a.rise ? x : a, null);
      const none = weak ? `Ein Licht war zu schwach: ${esc(weak.rise)} Stufen heller, nötig sind ${esc(weak.need)}.` : f.running ? "" : "Keine Lichthupe erkannt.";
      out.innerHTML = f.error ? `<div class="kz-alert">${esc(f.error)}</div>` : `<p><b>${f.running ? (f.ready ? "Jetzt aufblenden." : "Verbinde mit dem Videostrom …") : `Fertig, ${esc(f.fps)} Bilder je Sekunde.`}</b> ${hits || none}</p>${!f.running && f.fps < 8 ? `<div class="kz-alert">Der Videostrom liefert zu wenige Bilder. Stelle in der Kamera mindestens 10, besser 15 Bilder je Sekunde ein.</div>` : ""}`;
      if (!f.running && f.mail) out.innerHTML += f.mail === "sent" ? `<p>E-Mail mit dem Ergebnis gesendet.</p>` : f.mail === "error" ? `<div class="kz-alert">${esc(f.mail_error)}</div>` : `<p>E-Mail wird gesendet …</p>`;
      if (!f.running && f.mail !== "wait") return;
    }
  });
  if (!car) return;
  const state = p => (((D.state || {}).proofs || {})[car.id] || []).find(x => x.name === p.name);
  const risk = () => { const m = MODES.find(x => x[0] === $("a-mode").value); $("a-risk").innerHTML = `<div class="${m[3] ? "kz-alert" : ""}">${m[2]}</div>`; };
  $("a-mode").onchange = risk;
  $("a-close-door").onchange = () => { $("a-closing").hidden = !$("a-close-door").checked; };
  risk();
  const list = () => {
    $("a-list").innerHTML = draft.length ? `<table class="kz-table"><tr><th>Nachweis</th><th>Jetzt</th><th>Liegt im Auto</th><th></th></tr>${draft.map((p, i) => { const s = state(p); return `<tr><td>${esc(p.name)} <small>${p.kind === "event" ? "Tastendruck" : ""}</small></td><td>${s ? `<span class="kz-badge ${s.ok ? "ok" : "grey"}">${s.ok ? "ja" : esc(s.why)}</span>` : "nach dem Speichern"}</td><td>${p.kind === "event" ? "" : `<input type="checkbox" data-incar="${i}" aria-label="${esc(p.name)} liegt im Auto" ${inCar(p, car) ? "checked" : ""}>`}</td><td><button class="kz-btn small ghost" data-out="${i}">Entfernen</button></td></tr>`; }).join("")}</table><p><small><b>Liegt im Auto:</b> Bewegt sich das Garagentor und der Sender verschwindet, gilt das Auto als weggefahren. Taucht er mit dem Tor wieder auf, als eingetroffen. Das klappt auch, wenn das Kennzeichen nicht lesbar ist. Nicht für Handy oder Uhr.</small></p>`
      : `<p>Noch kein Nachweis gewählt.</p>`;
    $("a-list").querySelectorAll("[data-incar]").forEach(b => { b.onchange = () => { draft[Number(b.dataset.incar)].car = b.checked; }; });
    $("a-list").querySelectorAll("[data-out]").forEach(b => { b.onclick = () => { draft.splice(Number(b.dataset.out), 1); list(); }; });
  };
  const put = p => {
    if (draft.length >= 6) return toast("Höchstens 6 Nachweise", true);
    if (draft.some(x => x.topic === p.topic && x.field === p.field)) return toast("Ist schon in der Liste", true);
    draft.push({ name: p.name, topic: p.topic, field: p.field, value: p.value, kind: p.kind });
    list();
  };
  const options = () => {
    const groups = [...new Set(PROOFS.map(p => p.group))];
    $("a-add").innerHTML = `<option value="">Bitte wählen</option>${groups.map(g => `<optgroup label="${esc(g)}">${PROOFS.map((p, i) => p.group === g ? `<option value="${i}">${esc(p.name)}${p.now ? " (gerade da)" : p.kind === "state" && p.days > 0 ? ` (letzte Meldung vor ${p.days} ${p.days === 1 ? "Tag" : "Tagen"})` : ""}</option>` : "").join("")}</optgroup>`).join("")}<option value="own">Eigenes MQTT-Thema …</option>`;
  };
  list();
  before = car.access ? JSON.stringify([$("a-flash").checked, $("a-output").checked, $("a-close-door").checked, $("a-spot").checked, $("a-mode").value, draft]) : "";
  if (!car.access) before = JSON.stringify([true, false, false, false, "any", []]);
  $("a-close").onclick = () => leave(0);
  $("a-add").onchange = e => {
    const v = e.target.value;
    $("a-own").hidden = v !== "own";
    if (v !== "" && v !== "own") { const p = PROOFS[v]; put(Object.assign({}, p, { name: p.kind === "event" ? `${p.name}: Taste` : p.name })); e.target.value = ""; }
  };
  $("a-take").onclick = () => {
    const p = { name: $("a-name").value.trim(), topic: $("a-topic").value.trim(), field: $("a-field").value.trim(), value: $("a-value").value.trim() || "1", kind: $("a-kind").value };
    if (!p.name || !p.topic) return toast("Name und MQTT-Thema angeben", true);
    put(p);
  };
  $("a-save").onclick = async () => {
    const r = await api("save_access", { id: car.id, flash: $("a-flash").checked, mode: $("a-mode").value, output: $("a-output").checked, close: $("a-close-door").checked, spot: $("a-spot").checked, proofs: draft });
    if (r.ok) { D.config = r.config; toast("Gespeichert"); accessCard(el, 0); setTimeout(async () => { if (el.isConnected) { await load(); if (el.isConnected && !$("a-list") && !$("a-test").disabled) accessCard(el, 0); } }, 2500); }
  };
  if (!PROOFS) { const r = await api("proofs"); PROOFS = r.ok ? r.list : []; }
  if ($("a-add")) options();
}

// foreign plates are personal data: the notice stands wherever they appear, switching on needs a confirmation
const agreed = what => !!(D.config.consent || {})[what];
const plateNote = () => { const on = D.config.keep_unknown, ask = on && !agreed("unknown"); return `<div class="${ask ? "kz-alert" : "kz-hint"}"><b>Datenschutzhinweis:</b> Fremde Kennzeichen sind personenbezogene Daten (DSGVO). Speichere sie nur mit gutem Grund, nur auf deinem eigenen Grund und nur so lange wie nötig. Gib sie nicht weiter und weise mit einem Schild auf die Kamera hin. ${on ? "<b>Das Speichern ist gerade eingeschaltet.</b>" : "Das Speichern ist ausgeschaltet."} <a href="index.php?tab=help#h-privacy">Mehr dazu</a>${ask ? ' <button class="kz-btn small" type="button" data-ignore="unknown">Ignorieren</button>' : ""}</div>`; };
// a warning that has to be confirmed; it hangs outside of kz-root, which is drawn again every few seconds
function askDialog(title, text, agree, yes) {
  return new Promise(done => {
    const d = document.createElement("dialog");
    d.className = "kz-ask";
    d.innerHTML = `<h3>${title}</h3>${text}${check("p-sure", false, agree)}
      <div class="kz-row"><button class="kz-btn danger" data-p="yes" disabled>${yes}</button><button class="kz-btn ghost" data-p="no">Abbrechen</button></div>`;
    $("kz-app").appendChild(d);
    const b = k => d.querySelector(`[data-p=${k}]`), end = v => { d.remove(); done(v); };
    $("p-sure").onchange = e => { b("yes").disabled = !e.target.checked; };
    b("yes").onclick = () => end(true);
    b("no").onclick = () => end(false);
    d.oncancel = () => end(false);
    d.showModal();
  });
}
const askPlates = () => askDialog("Fremde Kennzeichen speichern?", `<p>Das sind personenbezogene Daten. Für ihre Verarbeitung bist du selbst verantwortlich.</p>
      <ul><li>Gespeichert werden Kennzeichen, Aufschrift und Zeitpunkt: in der Liste 7 Tage lang, im Verlauf bei den letzten 100 Erkennungen.</li>
      <li>Du brauchst einen guten Grund, zum Beispiel einen eigenen Eintrag für einen Handwerker anzulegen.</li>
      <li>Gib die Kennzeichen nicht weiter. Verlangt jemand Auskunft oder Löschung, musst du dem in der Regel nachkommen.</li>
      <li>Beim Ausschalten löscht das Plugin sie in Liste und Verlauf. Als Eintrag übernommene bleiben, bis du den Eintrag löschst.</li></ul>
      ${D.config.cameras.some(c => !(c.ground || []).length && !(c.hide || []).length) ? `<div class="kz-alert">Bei mindestens einer Kamera ist weder das Grundstück noch die öffentliche Grenze eingezeichnet. Dann werden auch Kennzeichen von der Straße gespeichert. <a href="index.php?tab=cameras&edit=ground">Jetzt einzeichnen</a></div>` : ""}`,
  "Ich habe das gelesen und möchte fremde Kennzeichen speichern", D.config.keep_unknown ? "Ignorieren" : "Einschalten");
const askEntries = () => askDialog("Fremde Kennzeichen eintragen?", `<p>Ein fremdes Kennzeichen gehört zu einer Person und ist geschützt (DSGVO). Für den Eintrag bist du selbst verantwortlich.</p>
      <ul><li>Es bleibt gespeichert, bis du den Eintrag löschst.</li>
      <li>Jedes Kommen und Gehen dieses Fahrzeugs steht im Protokoll. So lässt sich verfolgen, wann jemand da war.</li>
      <li>Der Text auf dem Fahrzeug genügt meistens, zum Beispiel „DPD“ oder der Firmenname.</li>
      <li>Bei Privatpersonen hole vorher das Einverständnis ein.</li></ul>`,
  "Ich habe das gelesen und möchte trotzdem Kennzeichen eintragen", "Ignorieren");
const HIDE_WARN = `<p>Alles im Bild wird dann ausgewertet, und Bilder davon werden gespeichert, auch von Passanten, Nachbarn und fremden Autos. Öffentlichen Raum zu filmen ist meist nicht oder nur eingeschränkt erlaubt. Dafür bist du selbst verantwortlich.</p>`;
const SHOW_WARN = `<p>Straße, Gehsteig und Nachbargrund werden dann ausgewertet und sind auf Bildern zu sehen, auch auf gespeicherten und verschickten. <b>Passanten macht das Plugin nicht unkenntlich</b>, nur gelesene fremde Kennzeichen, und auch die nicht sicher.</p>
  <p>Öffentlichen Raum zu filmen ist meist nicht oder nur eingeschränkt erlaubt. Dafür bist du selbst verantwortlich.</p>
  <p>Deine Grenze bleibt: Sie trennt weiter Grundstück und Straße. Kennzeichen von der Straße werden nicht gespeichert.</p>`;
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-show]");
  if (!b) return;
  const on = b.dataset.show === "1";
  if (dirty && !confirm("Nicht gespeicherte Änderungen auf dieser Seite gehen verloren. Fortfahren?")) return;
  if (on && !(await askDialog("Schwärzung aufheben?", SHOW_WARN, "Ich habe das gelesen und möchte den öffentlichen Bereich auswerten", "Schwärzung aufheben"))) return;
  if (!(await api("save_hide_show", { id: b.dataset.cam, on })).ok) return;
  if (!on && confirm("Der Bereich wird wieder geschwärzt. Ältere Bilder im Protokoll zeigen ihn noch. Alle bisherigen Bilder löschen? Die Einträge selbst bleiben.")) await api("pictures_clear");
  dirty = false;
  location.reload();
});
async function agree(what) {
  const r = await api("save_consent", { what });
  if (r.ok) D.config = r.config;
  return r.ok;
}
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-ignore]");
  if (!b) return;
  const what = b.dataset.ignore, held = dirty;                // other fields of the page may still be unsaved
  if (what === "hide") {
    if (!(await askDialog("Ohne öffentliche Grenze fortfahren?", HIDE_WARN, "Ich habe das gelesen und möchte ohne Grenze fortfahren", "Ignorieren"))) return;
    const r = await api("save_hide", { id: b.dataset.cam, areas: [] });
    if (!r.ok) return;
    D.config = r.config;
  } else if (!(await (what === "unknown" ? askPlates() : askEntries())) || !(await agree(what))) return;
  dirty = held;
  toast("Gespeichert");
  if (what === "plates") unlockPlates(); else b.closest(".kz-alert").remove();
});
async function unknownBox(el) {
  const r = await api("unknown");
  if (!r.ok) return;
  const on = D.config.keep_unknown;
  el.innerHTML = `<div class="kz-card"><h3>Unbekannte Fahrzeuge</h3>
    <p>Kennzeichen und Beschriftung fremder Fahrzeuge der letzten 7 Tage. Ist es dein eigenes Auto, ordnest du ihm mit „Mein Fahrzeug“ die Aufschrift zu. Sonst übernimmst du es als eigenen Eintrag mit Kategorie oder als Paketdienst. Beides bekommt in Loxone einen eigenen Wert.</p>
    <label class="kz-check"><input type="checkbox" id="u-on" ${on ? "checked" : ""}> Fremde Kennzeichen speichern</label>
    ${plateNote()}
    <p><small>Ist bei der Kamera dein Grundstück markiert, werden sie nur dort gespeichert, nie auf der Straße. Schalte das nur so lange ein, wie du es zum Übernehmen brauchst. Beim Ausschalten werden sie hier und im Verlauf gelöscht. Beschriftungen stehen auch ohne diesen Schalter hier.</small></p>
    ${r.rows.length ? `<table class="kz-table"><tr><th>Zuletzt</th><th>Kennzeichen</th><th>Beschriftung</th><th>Gesehen</th><th></th></tr>${r.rows.map((x, i) => `<tr><td>${new Date(x.ts * 1000).toLocaleString("de-AT")}</td><td>${x.plate ? `<code>${esc(x.plate)}</code>` : on ? "nicht gelesen" : "nicht gespeichert"}</td><td>${esc(x.text || "keine")}</td><td>${esc(x.count)}×</td><td>${x.text && D.config.vehicles.length ? `<button class="kz-btn small" data-mine="${i}">Mein Fahrzeug</button> ` : ""}<button class="kz-btn small ghost" data-take="${i}">Eigener Eintrag</button> <button class="kz-btn small ghost" data-take="${i}" data-as="courier">Paketdienst</button></td></tr>`).join("")}</table>
      <div class="kz-row"><button class="kz-btn small danger" id="u-clear">Liste löschen</button></div>` : "<p>Noch kein fremdes Fahrzeug gelesen.</p>"}</div>`;
  $("u-on").onchange = async e => { if (e.target.checked && !(await askPlates())) { e.target.checked = false; return; } const a = await api("save_unknown", { on: e.target.checked }); if (a.ok) { D.config = a.config; toast("Gespeichert"); setTimeout(() => unknownBox(el), 1000); } };
  el.querySelectorAll("[data-mine]").forEach(b => { b.onclick = () => adopt(r.rows[b.dataset.mine], () => vehiclesTab()); });
  el.querySelectorAll("[data-take]").forEach(b => { b.onclick = () => { const x = r.rows[b.dataset.take]; sessionStorage.setItem("kz-take", JSON.stringify({ text: x.text, plate: x.plate, courier: b.dataset.as === "courier" })); location.href = "index.php?tab=settings"; }; });
  if ($("u-clear")) $("u-clear").onclick = async () => { if (confirm("Liste der unbekannten Fahrzeuge löschen?") && (await api("unknown_clear")).ok) unknownBox(el); };
}

// a lettering that was read: it belongs to an own vehicle, or becomes an entry of its own
function adopt(x, done) {
  const other = courier => { sessionStorage.setItem("kz-take", JSON.stringify({ text: x.text, plate: x.plate, courier })); location.href = "index.php?tab=settings"; };
  const cars = D.config.vehicles, parts = [...new Set(String(x.text || "").split(",").map(t => t.trim().replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, "")).filter(t => t.length >= 3))];
  if (!cars.length || !parts.length) return other(false);
  const d = document.createElement("dialog");
  d.className = "kz-ask";
  d.innerHTML = `<h3>Zu welchem Fahrzeug gehört die Aufschrift?</h3>
    <p><b>Mein Fahrzeug:</b> Die Texte kommen als zusätzliches Merkmal dazu. Lass nur Texte angehakt, die wirklich auf dem Auto stehen und vollständig gelesen wurden.</p>
    <label>Fahrzeug <select data-car><option value="">Bitte wählen</option>${cars.map(v => `<option value="${v.id}">${esc(v.name)}</option>`).join("")}</select></label>
    ${parts.map((t, i) => `<p><label class="kz-check"><input type="checkbox" data-word="${i}" ${t.length >= 5 && !generic(t) ? "checked" : ""}> ${esc(t)}${generic(t) ? " <small>steht auf vielen Firmenautos</small>" : ""}</label></p>`).join("")}
    <div class="kz-row"><button class="kz-btn" type="button" data-ok disabled>Übernehmen</button><button class="kz-btn ghost" type="button" data-no>Abbrechen</button></div>
    <p><b>Fremdes Fahrzeug?</b> <button class="kz-btn small ghost" type="button" data-other>Eigener Eintrag mit Kategorie</button> <button class="kz-btn small ghost" type="button" data-courier>Paketdienst</button></p>`;
  const q = s => d.querySelector(s), words = () => [...d.querySelectorAll("[data-word]:checked")].map(b => parts[b.dataset.word]);
  d.onchange = () => { q("[data-ok]").disabled = !q("[data-car]").value || !words().length; };
  q("[data-ok]").onclick = () => busy(q("[data-ok]"), async () => {
    const car = cars.find(v => v.id === Number(q("[data-car]").value)), a = await api("add_words", { id: car.id, words: words() });
    if (a.ok) { D.config = a.config; d.remove(); toast(`Aufschrift bei ${car.name} übernommen`); done(); }
  });
  q("[data-no]").onclick = () => d.remove();
  q("[data-other]").onclick = () => other(false);
  q("[data-courier]").onclick = () => other(true);
  d.onclose = () => d.remove();
  $("kz-app").appendChild(d);
  d.showModal();
}

// ------------------------------------------------------------------ journal
const EVENTS = { arrived: ["eingetroffen", "ok", "war weg"], left: ["weggefahren", "warn", "war da"], stopped: ["Zusteller ist da", "warn", ""], delivered: ["Zustellung erfolgt", "ok", "war da"],
  passed: ["vorbeigefahren, nichts dabei", "grey", ""], here: ["ist da", "warn", ""], gone: ["war da", "ok", "Dauer"], by: ["vorbeigefahren", "grey", ""], lettering: ["Aufschrift gelesen", "grey", ""], flash: ["Lichthupe erkannt", "grey", ""] };
const MOVED = ["gefahren", "grey", ""];
const SERVICES = ["Post", "DHL", "DPD", "GLS", "UPS", "Amazon", "FedEx", "Hermes"];
const isCourier = o => /^zusteller$/i.test(o.category || "Zusteller");
const services = k => SERVICES.map((n, i) => [i + 1, n, "courier", "Zusteller"]).filter(x => !k.off.includes(x[0])).concat(k.own.map((o, i) => [o.no || 21 + i, o.name, isCourier(o) ? "courier" : "visit", o.category || "Zusteller"]));
function duration(s) { const m = Math.round(s / 60), h = Math.floor(m / 60), d = Math.floor(h / 24); return d ? `${d} T ${h % 24} h` : h ? `${h} h ${m % 60} min` : `${m} min`; }
function statsCard(s) {
  if (!s || !s.weeks.some(w => w.n)) return "";
  const day = ts => new Date(ts * 1000).toLocaleDateString("de-AT", { day: "2-digit", month: "2-digit" }), v = n => n || "–", old = s.weeks.some(w => w.old), pers = s.weeks.some(w => w.person);
  const cells = x => `<td>${v(x.n)}</td><td>${v(x.plate)}</td><td>${v(x.soft)}</td><td>${v(x.gone)}</td><td>${v(x.tag)}</td>${pers ? `<td>${v(x.person)}</td>` : ""}${old ? `<td>${v(x.old)}</td>` : ""}<td>${x.wrong ? `<b>${x.wrong}</b>` : "–"}</td>`;
  const head = `<th>Fahrten</th><th>Kennzeichen sicher</th><th>unsicher</th><th>nur am Fehlen</th><th>Sender im Auto</th>${pers ? "<th>Wo ist?</th>" : ""}${old ? "<th>ohne Angabe</th>" : ""}<th>falsch</th>`;
  const lights = [["day", "Tageslicht"], ["light", "Scheinwerfer"], ["dark", "Dunkelheit"]].filter(l => s.light[l[0]].n);
  return `<div class="kz-card"><h3>Wie gut klappt die Erkennung?</h3><p>Ankünfte und Abfahrten deiner Fahrzeuge, nach Wochen.</p>
    <table class="kz-table"><tr><th>Woche ab</th>${head}</tr>${s.weeks.map((w, i) => `<tr><td>${day(w.from)}${i ? "" : " <small>(läuft)</small>"}</td>${cells(w)}</tr>`).join("")}</table>
    ${lights.length ? `<h4>Nach Licht, alle Wochen zusammen</h4><table class="kz-table"><tr><th>Licht</th>${head}</tr>${lights.map(l => `<tr><td>${l[1]}</td>${cells(s.light[l[0]])}</tr>`).join("")}</table>` : ""}
    <p><small><b>Unsicher:</b> Kennzeichen kaum lesbar, mehrere Merkmale zusammen haben gereicht. <b>Nur am Fehlen:</b> Die Abfahrt wurde nicht gesehen, das Auto war danach weg. <b>Falsch:</b> von dir mit „Falsch erkannt“ markiert.${pers ? " <b>Wo ist?:</b> Die Kamera hat die Fahrt nicht erkannt, der Adapter hat sie nachgetragen." : ""}${old ? " <b>Ohne Angabe:</b> ältere Einträge." : ""} Eine Fahrt, die das Plugin gar nicht bemerkt hat, fehlt hier.</small></p></div>`;
}
// the plate decides, everything else confirms it; without a plate at least two sensors besides the garage door have to agree
function driveText(e) {
  const plate = e.plate || e.how === "plate", person = e.person || e.how === "person", by = e.how === "person" ? "" : e.by, weak = e.how === "soft" || e.how === "gone";
  const fits = e.way && (e.way === "near") === (e.event === "arrived"), against = e.way && !fits;
  const more = [by ? `Sender „${esc(by)}“` : "", person ? "„Wo ist?“" : "", fits ? "Fahrtrichtung" : ""].filter(Boolean);
  const read = plate ? "Kennzeichen gelesen" : e.how === "soft" ? "Kennzeichen undeutlich gelesen" : e.how === "gone" ? "stand nicht mehr am Platz" : "Kennzeichen nicht lesbar";
  const sure = plate ? ["ok", by || person ? "sicher erkannt" : "erkannt"] : !against && weak && (by || person) ? ["ok", "erkannt"] : !against && more.length > 1 ? ["ok", "über Sensoren erkannt"] : ["warn", "nicht bestätigt"];
  if (!plate && !weak) more.push("Garagentor");
  const way = e.way ? `<br><small>${e.way === "near" ? "nähert sich" : "entfernt sich"}: ${esc(e.area || "Garage")}${against ? " (passt nicht zum Eintrag)" : ""}</small>` : "";
  return `<span class="kz-badge ${sure[0]}">${sure[1]}</span> <small>${read}${more.length ? `, dazu ${more.join(", ")}` : ""}</small>${way}`;
}
async function journalTab(name) {
  const r = await api("journal");
  if (!r.ok) return;
  const wrong = r.wrong || {}, week = r.journal.filter(e => e.k && r.now - e.ts < 7 * 86400), bad = week.filter(e => wrong[e.k]).length;
  const names = [...new Set(r.journal.flatMap(e => e.category ? [e.vehicle, e.category] : [e.vehicle]))].sort(), list = r.journal.filter(e => !name || e.vehicle === name || e.category === name);
  view.innerHTML = `<div class="kz-card"><h3>Kommen und Gehen</h3>
    <div class="kz-row"><label>Fahrzeug oder Kategorie <select id="j-name"><option value="">alle</option>${names.map(n => `<option ${n === name ? "selected" : ""}>${esc(n)}</option>`).join("")}</select></label>
    <a class="kz-btn small ghost" href="ajax.php?action=journal_csv">Als CSV herunterladen</a><button class="kz-btn small ghost" id="j-load">Aktualisieren</button><button class="kz-btn small danger kz-wend" id="j-clear" ${r.journal.length ? "" : "disabled"}>Protokoll löschen</button></div>
    ${week.length ? `<p>Letzte 7 Tage: ${week.length} ${week.length === 1 ? "Ereignis" : "Ereignisse"}, davon <b>${bad} als falsch markiert</b>.</p>` : ""}
    ${list.length ? `<table class="kz-table kz-journal"><tr><th>Bild</th><th>Zeit</th><th>Fahrzeug</th><th>Ereignis</th><th>Dauer</th><th>Aufschrift, Nachweise</th><th>Kamera</th><th></th></tr>${list.map(e => `<tr class="${wrong[e.k] ? "kz-wrong" : ""}"><td>${e.pic ? `<button type="button" class="kz-thumb" data-pic="${esc(e.pic)}" title="Bild vergrößern"><img loading="lazy" src="ajax.php?action=event_image&name=${encodeURIComponent(e.pic)}" alt="Bild zum Ereignis"></button>` : ""}</td><td>${new Date(e.ts * 1000).toLocaleString("de-AT")}</td><td>${esc(e.vehicle)}${e.category && e.category !== e.vehicle ? ` <small>${esc(e.category)}</small>` : ""}</td>
      <td><span class="kz-badge ${(EVENTS[e.event] || EVENTS.lettering)[1]}">${(EVENTS[e.event] || EVENTS.lettering)[0]}</span>${e.where ? ` <small>${e.where === "own" ? "auf deinem Grundstück" : "auf der Straße"}</small>` : ""}</td><td>${e.seconds ? `${(EVENTS[e.event] || EVENTS.lettering)[2]}: ${duration(e.seconds)}` : ""}</td><td>${e.event === "flash" ? flashText(e) : ["arrived", "left"].includes(e.event) && (e.how || e.by) ? driveText(e) : esc(e.text || "")}${e.event === "lettering" && !e.id ? ` <a href="index.php?tab=settings" data-take="${esc(e.text || "")}">übernehmen</a>` : ""}</td><td>${esc(e.camera)}</td><td>${!e.k ? "" : wrong[e.k] ? `<small>falsch${wrong[e.k].note ? `: ${esc(wrong[e.k].note)}` : ""}</small> <button class="kz-btn small ghost" data-wrong="${esc(e.k)}" data-off>Zurücknehmen</button>` : `<button class="kz-btn small ghost" data-wrong="${esc(e.k)}">Falsch erkannt</button>`}</td></tr>`).join("")}</table>` : "<p>Noch kein Eintrag.</p>"}
    <p><small>Eigene Fahrzeuge, Zusteller und gelesene Aufschriften, keine fremden Kennzeichen; auf den Bildern sind sie unkenntlich, soweit sie gefunden wurden. Bilder werden nach ${D.config.pictures.days} Tagen gelöscht, als falsch markierte nach 30 Tagen. Ein falscher Eintrag zählt nicht mehr für den Tagesstand, und die Anwesenheit wird berichtigt. Die letzten 5000 Einträge bleiben gespeichert, hier stehen die neuesten 1000.</small></p></div>
    ${statsCard(r.stats)}
    <div class="kz-card kz-hint"><b>So wird entschieden:</b> Bei jeder Auslösung verfolgt das Plugin, wo ein Kennzeichen zuerst und zuletzt zu sehen ist. Taucht es auf und bleibt, ist das Fahrzeug eingetroffen. Bewegt es sich und verschwindet, ist es weggefahren.
      Verschwindet es im Garagenbereich, gilt es weiter als da, denn dort kann das Tor es verdecken. Den Garagenbereich legst du bei der <a href="index.php?tab=cameras&edit=zone">Kamera</a> fest. Steht ein Fahrzeug bei der ersten Erkennung schon da, gibt es dafür keinen Eintrag.<br>
      <b>Das Kennzeichen entscheidet.</b> Ist keines lesbar, helfen Sender im Auto, „Wo ist?“, Garagentor und Fahrtrichtung. Passen zum Tor mindestens zwei davon zusammen, steht <b>über Sensoren erkannt</b> im Protokoll, sonst <b>nicht bestätigt</b>.<br>
      <b>Zusteller</b> erkennt das Plugin am Text auf dem Fahrzeug. Hält eines an und fährt wieder weg, gilt das als <b>Zustellung erfolgt</b>. Fährt es nur durch das Bild, war der Zusteller heute schon da und hatte nichts dabei. Das setzt voraus, dass auch das Vorbeifahren eine Erkennung auslöst.</div>`;
  $("j-name").onchange = e => journalTab(e.target.value);
  view.querySelectorAll("[data-take]").forEach(a => { a.onclick = e => { e.preventDefault(); adopt({ text: a.dataset.take, plate: "" }, () => setTimeout(() => journalTab(name), 2500)); }; });
  view.querySelectorAll(".kz-thumb img").forEach(i => { i.onerror = () => i.parentNode.remove(); });          // already deleted
  view.querySelectorAll("[data-pic]").forEach(b => { b.onclick = () => {
    const d = document.createElement("dialog");
    d.className = "kz-big";
    d.innerHTML = `<img src="ajax.php?action=event_image&name=${encodeURIComponent(b.dataset.pic)}" alt="Bild zum Ereignis"><button class="kz-btn small">Schließen</button>`;
    d.onclick = () => d.remove();
    d.onclose = () => d.remove();
    document.body.append(d);
    d.showModal();
  }; });
  view.querySelectorAll("[data-wrong]").forEach(b => { b.onclick = async () => {
    const off = "off" in b.dataset, note = off ? "" : prompt("Was war es wirklich? (kann leer bleiben)", "");
    if (note === null) return;
    const a = await api("journal_wrong", { k: b.dataset.wrong, on: !off, note });
    if (a.ok) { toast(off ? "Zurückgenommen" : "Als falsch markiert"); const y = scrollY; await journalTab(name); scrollTo(0, y); }
  }; });
  $("j-load").onclick = () => journalTab(name);
  $("j-clear").onclick = async () => { if (!confirm(`Alle ${r.journal.length} angezeigten und älteren Einträge endgültig löschen?`)) return; if ((await api("journal_clear")).ok) { toast("Gelöscht"); journalTab(); } };
}

// ------------------------------------------------------------------ loxone
const VALS = [["known", "Bekanntes Fahrzeug erkannt", "0/1"], ["unknown", "Unbekanntes Fahrzeug erkannt", "0/1"], ["vehicle_id", "Nummer des Fahrzeugs", "0 keines, -1 unbekannt"],
  ["busy", "Erkennung läuft", "0/1"], ["confidence", "Sicherheit der letzten Erkennung", "%"], ["counter", "Zähler, steigt bei jeder Erkennung", "0–999"], ["camera_ok", "Kamera liefert Bilder", "0/1"],
  ["courier", "Zusteller steht gerade da", "0/1"], ["delivered", "Zustellung erfolgt", "Impuls 0/1"], ["passed", "Zusteller vorbeigefahren, nichts dabei", "Impuls 0/1"], ["courier_id", "Nummer des Zustellers", "0 keiner"]];
function loxoneTab() {
  const c = D.config, p = c.mqtt.prefix, id0 = (c.cameras[0] || { id: "einfahrt" }).id;
  const vals = VALS.concat(wasteText() ? [["waste_tomorrow", "Müllabfuhr morgen", "0/1"], ["waste_today", "Müllabfuhr heute", "0/1"], ["waste_done", "Müllabfuhr war da, Tonne kann herein", "0/1 bis Mitternacht"]] : [], c.courier.enabled ? services(c.courier).flatMap(([n, name, kind]) => [["courier_day_" + n, `${name} heute (Nr. ${n})`, kind === "visit" ? "0 noch nicht, 1 vorbeigefahren, 2 war da" : "0 noch nicht, 1 nichts dabei, 2 zugestellt"], ["seen_" + n, name + " erkannt", "0/1, 1 solange er da steht"]]) : [],
    c.vehicles.some(v => accessOf(v).flash && accessOf(v).output) ? [["open", "Lichthupe mit Freigabe, alle Fahrzeuge (Tor auf)", "Impuls, 3 s lang 1"]] : [],
    c.vehicles.some(v => accessOf(v).flash && accessOf(v).close) ? [["close", "Lichthupe beim Wegfahren, alle Fahrzeuge (Tor zu)", "Impuls, 3 s lang 1"]] : [],
    c.vehicles.some(v => accessOf(v).flash) ? [["flash_why", "Was aus der Lichthupe wurde", "0 nichts, 1 auf, 2 zu, ab 10 kein Signal (siehe Hilfe)"]] : [],
    c.vehicles.map(v => ["vehicle_" + v.id, v.name + " erkannt", "0/1"]).concat(c.vehicles.flatMap(v => [["arrived_" + v.id, v.name + " eingetroffen", "Impuls 0/1"], ["left_" + v.id, v.name + " weggefahren", "Impuls 0/1"], ["present_" + v.id, v.name + " anwesend", "0/1, bleibt stehen"], ["place_" + v.id, v.name + " steht wo", "Text, nur MQTT: Name des Bereichs, „Grundstück“ oder „weg“"]].concat(accessOf(v).flash && accessOf(v).output ? [["open_" + v.id, v.name + ": Lichthupe mit Freigabe (Tor auf)", "Impuls, 3 s lang 1"]] : [], accessOf(v).flash && accessOf(v).close ? [["close_" + v.id, v.name + ": Lichthupe beim Wegfahren (Tor zu)", "Impuls, 3 s lang 1"]] : []))));
  const url = `${TRIGGER_BASE}?key=${c.trigger_key}&camera=${id0}`;
  view.innerHTML = `<div class="kz-card"><h3>1. Auslösen</h3>
    <p>Die Erkennung läuft nur, wenn sie ausgelöst wird, zum Beispiel durch den Bewegungsmelder der Einfahrt oder den Alarm der Kamera. Dann liest sie ${esc(c.recognition.seconds)} s lang Bilder.</p>
    <p>Adresse: <code>${esc(url)}</code> ${cbtn(url)}</p>
    <p>Per MQTT: Thema <code>${esc(p)}/${esc(id0)}/cmd/scan</code> mit Wert 1 (nicht retained).</p>
    <div class="kz-row"><a class="kz-btn small ghost" href="ajax.php?action=template&kind=out">Vorlage Virtueller Ausgang</a>
    <button class="kz-btn small ghost" id="s-key">Neuen Schlüssel erzeugen</button></div></div>
  <div class="kz-card"><h3>2. Rückmeldung</h3><div class="kz-form">
      ${check("s-udp", c.udp.enabled, "Zahlen per UDP an den Miniserver senden")}
      <label>Miniserver<select id="s-udpms">${Object.entries(MINISERVERS).map(([n, m]) => `<option value="${esc(n)}" ${n === String(c.udp.ms) ? "selected" : ""}>${esc(m.name)} (${esc(m.ip)})</option>`).join("") || '<option value="1">Miniserver 1</option>'}</select></label>
      <label>UDP-Port<input id="s-udpport" type="number" min="1" max="65535" value="${esc(c.udp.port)}"></label>
      ${check("s-mqtt", c.mqtt.enabled, "Werte per MQTT veröffentlichen")}
      <label>MQTT-Präfix<input id="s-prefix" value="${esc(p)}"></label></div>
    <div class="kz-row"><button class="kz-btn" id="s-save">Speichern</button><button class="kz-btn small ghost" id="s-udpcheck">Port prüfen</button><span id="s-udpres"></span></div>
    <div class="kz-row"><a class="kz-btn small ghost" href="ajax.php?action=template&kind=udp">Vorlage UDP-Eingang</a><a class="kz-btn small ghost" href="ajax.php?action=template&kind=mqtt">Vorlage MQTT-Gateway</a></div>
    <p>Vorlage in Loxone Config: Rechtsklick auf <i>Virtuelle Eingänge</i> bzw. <i>Virtuelle Ausgänge</i> → Vorlage importieren. Es reicht einer der beiden Wege. Beim MQTT-Gateway V2 das Abo <code>${esc(p)}/#</code> ${cbtn(p + "/#")} selbst anlegen.</p>
    <table class="kz-table"><tr><th>Wert</th><th>Bedeutung</th><th></th><th>UDP-Befehlserkennung</th></tr>${vals.map(v => { const r = `${id0} ${v[0]}=\\v`; return `<tr><td><code>${esc(v[0])}</code></td><td>${esc(v[1])}</td><td>${esc(v[2])}</td><td><code>${esc(r)}</code> ${cbtn(r)}</td></tr>`; }).join("")}
    <tr class="kz-text"><td><code>vehicle</code></td><td>Name des Fahrzeugs</td><td>Text</td><td>nur MQTT</td></tr><tr class="kz-text"><td><code>flash_text</code></td><td>Ergebnis der letzten Lichthupe, z. B. „Enyaq: Kennzeichen fehlt“</td><td>Text</td><td>nur MQTT</td></tr><tr class="kz-text"><td><code>last_event</code></td><td>Letztes Kommen oder Gehen, z. B. „Enyaq eingetroffen“</td><td>Text</td><td>nur MQTT</td></tr><tr class="kz-text"><td><code>last_delivery</code></td><td>Letzte Zustellung, z. B. „Post 28.12. 10:20“</td><td>Text</td><td>nur MQTT</td></tr><tr class="kz-text"><td><code>courier_today</code></td><td>Alle Zusteller und Beschriftungen von heute</td><td>Text</td><td>nur MQTT</td></tr><tr class="kz-text"><td><code>last_visit</code></td><td>Letzte eigene Beschriftung, z. B. „Müllabfuhr: Huber war da 28.12. 07:10“</td><td>Text</td><td>nur MQTT</td></tr><tr class="kz-text"><td><code>lettering</code></td><td>Zuletzt gelesene Aufschrift</td><td>Text</td><td>nur MQTT</td></tr><tr class="kz-text"><td><code>event_ts</code></td><td>Zeit der letzten Erkennung</td><td>Text</td><td>nur MQTT</td></tr></table>
    <p>Erkennungen stehen ${esc(c.hold_seconds)} s lang an und gehen dann auf 0 zurück.</p></div>`;
  const collect = extra => Object.assign({ mqtt_enabled: $("s-mqtt").checked, mqtt_prefix: $("s-prefix").value, udp_enabled: $("s-udp").checked, udp_ms: $("s-udpms").value, udp_port: Number($("s-udpport").value) }, extra);
  const store = async extra => { const r = await api("save_settings", { settings: collect(extra) }); if (r.ok) { D.config = r.config; toast("Gespeichert"); redraw(loxoneTab, wLoxone); } };
  $("s-save").onclick = () => store({});
  $("s-key").onclick = () => { if (confirm("Neuen Schlüssel erzeugen? Die alte Adresse funktioniert danach nicht mehr.")) store({ new_key: true }); };
  $("s-udpcheck").onclick = async () => {
    const out = $("s-udpres"); out.textContent = "prüfe …";
    const r = await api("udp_ports"); if (!r.ok) { out.textContent = ""; return; }
    const port = Number($("s-udpport").value), hits = r.known.filter(k => k.port === port && k.side === "miniserver" && !/kennzeichen/i.test(k.what));
    out.innerHTML = hits.length ? `<span class="kz-badge bad">Port ${port} ist belegt: ${esc(hits.map(k => k.source + " – " + k.what).join("; "))}</span> Vorschlag: <b>${esc(r.suggest)}</b>` : `<span class="kz-badge ok">Port ${port} ist auf dem LoxBerry nicht vergeben</span>`;
  };
}

// ------------------------------------------------------------------ spoken messages
const SAY = [["arrived", "Eigenes Fahrzeug eingetroffen", "{name} ist eingetroffen"], ["left", "Eigenes Fahrzeug weggefahren", "{name} ist weggefahren"],
  ["stopped", "Zusteller ist gerade da", "{name} ist da"], ["delivered", "Zustellung erfolgt", "{name} hat etwas zugestellt"], ["passed", "Zusteller vorbeigefahren", "{name} ist vorbeigefahren, heute ist nichts dabei"],
  ["here", "Eigener Eintrag ist da", "{kategorie}: {name} ist da"], ["gone", "Eigener Eintrag war da", "{kategorie}: {name} war da"], ["unknown", "Unbekanntes Fahrzeug", "Ein unbekanntes Fahrzeug ist in der Einfahrt"],
  ["blocked", "Lichthupe, aber das Tor bleibt zu", "Das Tor bleibt zu. {grund}"], ["waste", "Morgen Müllabfuhr", "Morgen wird abgeholt: {name}. Bitte hinausstellen"], ["waste_done", "Müllabfuhr war da", "Die Müllabfuhr war da. Die Tonne kann herein"]];
const DAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"];
const askSpeech = () => askDialog("Sprachausgabe einschalten?", `<p>Loxone wandelt den Text im Internet in Sprache um. <b>Jeder angesagte Text verlässt dabei dein Haus</b>, zum Beispiel „Enyaq ist weggefahren“.</p>
    <ul><li>Daraus lässt sich ablesen, wer wann kommt und geht. Verwende bei Fahrzeugen keine vollen Personennamen.</li>
    <li>Kennzeichen sagt das Plugin nie an.</li>
    <li>Wer im Raum ist, hört mit, auch Besuch.</li></ul>`, "Ich habe das gelesen und möchte die Sprachausgabe verwenden", "Einschalten");
function speechTab() {
  const t = JSON.parse(JSON.stringify(D.config.tts)), st = (D.state || {}).speech || {};           // draft: saved with the button
  const ev = k => t.events.find(e => e.event === k) || (t.events.push({ event: k, zones: [], text: "" }), t.events[t.events.length - 1]);
  const collect = () => {
    if (!$("t-on")) return;
    t.enabled = $("t-on").checked; t.ms = $("t-ms").value; t.quiet.enabled = $("t-quiet").checked;
    view.querySelectorAll("[data-z]").forEach(r => Object.assign(t.zones[r.dataset.z], { name: r.querySelector("[data-n]").value.trim(), input: r.querySelector("[data-i]").value.trim() }));
    view.querySelectorAll("[data-e]").forEach(r => Object.assign(ev(r.dataset.e), { text: r.querySelector("[data-t]").value.trim(), zones: [...r.querySelectorAll("[data-ez]:checked")].map(b => Number(b.dataset.ez)) }));
    view.querySelectorAll("[data-q]").forEach(r => Object.assign(t.quiet.times[r.dataset.q], { from: r.querySelector("[data-from]").value, to: r.querySelector("[data-to]").value, days: [...r.querySelectorAll("[data-d]:checked")].map(b => Number(b.dataset.d)) }));
    t.skip = [...view.querySelectorAll("[data-car]")].filter(b => !b.checked).map(b => Number(b.dataset.car));
  };
  const store = async () => {
    collect();
    if (t.enabled && !agreed("tts") && (!(await askSpeech()) || !(await agree("tts")))) return false;
    const r = await api("save_tts", { tts: t });
    if (r.ok) { D.config = r.config; toast("Gespeichert"); speechTab(); }
    return r.ok;
  };
  const save = `<div class="kz-row"><button class="kz-btn" data-tsave>Speichern</button></div>`;
  const draw = () => {
    view.innerHTML = `<div class="kz-card"><h3>Sprachmitteilungen über den Audioserver</h3>
      ${st.error ? `<div class="kz-alert">Letzte Mitteilung nicht möglich: ${esc(st.error)}</div>` : ""}
      ${t.enabled && st.quiet ? `<p><span class="kz-badge warn">Gerade Sperrzeit, es wird nichts angesagt</span></p>` : ""}
      ${st.ts && !st.error ? `<p>Zuletzt gesendet ${ago(st.ts)}: „${esc(st.text)}“</p>` : ""}
      <div class="kz-form">${check("t-on", t.enabled, "Sprachmitteilungen einschalten")}
      <label>Miniserver<select id="t-ms">${Object.entries(MINISERVERS).map(([n, m]) => `<option value="${esc(n)}" ${n === String(t.ms) ? "selected" : ""}>${esc(m.name || "Miniserver " + n)}</option>`).join("") || '<option value="1">Miniserver 1</option>'}</select></label></div>
      <h4>Audiozonen</h4>
      ${t.zones.length ? `<table class="kz-table"><tr><th>Raum</th><th>Virtueller Texteingang in Loxone</th><th></th></tr>${t.zones.map((z, i) => `<tr data-z="${i}"><td><input data-n maxlength="40" value="${esc(z.name)}" placeholder="Büro" aria-label="Raum"></td><td><input data-i maxlength="80" value="${esc(z.input)}" placeholder="TTS Büro" aria-label="Virtueller Texteingang"></td><td><button class="kz-btn small ghost" type="button" data-ztest="${z.id}">Testansage</button> <button class="kz-btn small danger" type="button" data-zdel="${i}">Entfernen</button></td></tr>`).join("")}</table>` : "<p>Noch keine Audiozone eingetragen.</p>"}
      <div class="kz-row"><button class="kz-btn small ghost" id="t-zadd" type="button">Audiozone hinzufügen</button></div>
      <p><b>In Loxone Config:</b> Je Audiozone einen <i>Virtuellen Texteingang</i> anlegen und mit dem Eingang <b>TTS</b> des Audio Players verbinden. Hier dessen genauen Namen eintragen. Die Lautstärke stellst du dort mit dem Parameter <b>Vtts</b> ein. <a href="index.php?tab=help#h-speech">Hilfe</a></p>${save}</div>
    <div class="kz-card"><h3>Was wird wo angesagt?</h3>
      ${t.zones.length ? `<div style="overflow-x:auto"><table class="kz-table"><tr><th>Meldung</th>${t.zones.map(z => `<th>${esc(z.name || z.input || "neu")}</th>`).join("")}<th>Text (leer = Vorschlag)</th></tr>
      ${SAY.map(([k, label, text]) => `<tr data-e="${k}"><td>${label}</td>${t.zones.map(z => `<td><input type="checkbox" data-ez="${z.id}" ${ev(k).zones.includes(z.id) ? "checked" : ""} aria-label="${esc(label + ": " + (z.name || z.input || "neu"))}"></td>`).join("")}<td><input data-t maxlength="160" style="width:100%;min-width:16em" value="${esc(ev(k).text)}" placeholder="${esc(text)}" aria-label="Text: ${esc(label)}"></td></tr>`).join("")}</table></div>
      <p><small>Platzhalter: <code>{name}</code> Fahrzeug, Zusteller oder Müllart, <code>{kategorie}</code> Kategorie des eigenen Eintrags, <code>{grund}</code> warum das Tor zu bleibt, <code>{zeit}</code> Uhrzeit. Ein Name, der selbst ein Kennzeichen ist, wird durch „Ein eingetragenes Fahrzeug“ ersetzt.</small></p>
      ${D.config.vehicles.length ? `<h4>Diese Fahrzeuge ansagen</h4><div class="kz-row">${D.config.vehicles.map(v => `<label class="kz-check"><input type="checkbox" data-car="${v.id}" ${t.skip.includes(v.id) ? "" : "checked"}> ${esc(v.name)}</label>`).join("")}</div>` : ""}${save}` : "<p>Trage zuerst oben eine Audiozone ein.</p>"}</div>
    <div class="kz-card"><h3>Sperrzeiten</h3><div class="kz-form">${check("t-quiet", t.quiet.enabled, "In diesen Zeiten nichts ansagen")}</div>
      ${t.quiet.times.length ? `<table class="kz-table"><tr><th>Tage</th><th>Von</th><th>Bis</th><th></th></tr>${t.quiet.times.map((q, i) => `<tr data-q="${i}"><td>${DAYS.map((d, n) => `<label class="kz-check" style="display:inline-block;margin-right:8px"><input type="checkbox" data-d="${n}" ${q.days.includes(n) ? "checked" : ""}> ${d}</label>`).join("")}</td><td><input type="time" data-from value="${esc(q.from)}" aria-label="Von"></td><td><input type="time" data-to value="${esc(q.to)}" aria-label="Bis"></td><td><button class="kz-btn small danger" type="button" data-qdel="${i}">Entfernen</button></td></tr>`).join("")}</table>` : "<p>Keine Sperrzeit eingetragen.</p>"}
      <div class="kz-row"><button class="kz-btn small ghost" id="t-qadd" type="button">Sperrzeit hinzufügen</button></div>
      <p><small>Geht eine Zeit über Mitternacht, zählt der Tag, an dem sie beginnt: „Fr 22:00 bis 08:00“ endet am Samstag um 8 Uhr. Gleiche Zeit bei „von“ und „bis“ sperrt den ganzen Tag. Mitteilungen aus der Sperrzeit werden nicht nachgeholt, sie stehen im Protokoll. Die Testansage kommt immer.</small></p>${save}</div>`;
    const change = f => () => { collect(); f(); dirty = true; draw(); };
    $("t-zadd").onclick = change(() => {
      const id = Math.max(0, ...t.zones.map(z => z.id)) + 1;
      t.zones.push({ id, name: "", input: "" });
      if (id === 1) ["arrived", "left", "delivered", "waste"].forEach(k => { if (!ev(k).zones.length) ev(k).zones = [1]; });
    });
    $("t-qadd").onclick = change(() => t.quiet.times.push({ days: [5, 6], from: "21:00", to: "09:00" }));
    view.querySelectorAll("[data-zdel]").forEach(b => { b.onclick = change(() => t.zones.splice(Number(b.dataset.zdel), 1)); });
    view.querySelectorAll("[data-qdel]").forEach(b => { b.onclick = change(() => t.quiet.times.splice(Number(b.dataset.qdel), 1)); });
    view.querySelectorAll("[data-tsave]").forEach(b => { b.onclick = () => busy(b, store); });
    view.querySelectorAll("[data-ztest]").forEach(b => { b.onclick = () => busy(b, async () => {
      if (dirty) return toast("Zuerst speichern", true);
      if (!agreed("tts") && (!(await askSpeech()) || !(await agree("tts")))) return;
      const r = await api("speech_test", { zone: Number(b.dataset.ztest) });
      if (r.ok) toast(r.message + ". Hörst du nichts, prüfe in Loxone die Verbindung zum Eingang TTS.");
    }); });
  };
  draw();
}

// ------------------------------------------------------------------ settings
const isTruck = o => /m(ü|ue)ll|abfall|entsorg|altpapier|gelber sack|biotonne/i.test(o.category || "");
const wastePlaces = () => { const p = ((D.state || {}).waste || {}).places || []; return p.length ? p : [{ id: D.config.waste.place, name: D.config.waste.place || "Zuhause" }]; };
const wasteDay = d => new Date(d + "T12:00:00").toLocaleDateString("de-AT", { weekday: "short", day: "numeric", month: "numeric" });
function wasteText() {
  const w = (D.state || {}).waste || {}, out = [];
  if (!D.config.waste.enabled || !(w.places || []).length) return "";
  if (w.today.length) out.push(`<span class="kz-badge ${w.done ? "ok" : "warn"}">Heute: ${esc(w.today.join(", "))}${w.done ? ` – war um ${new Date(w.done * 1000).toLocaleTimeString("de-AT", { hour: "2-digit", minute: "2-digit" })} da, Tonne kann herein` : ""}</span>`);
  if (w.tomorrow.length) out.push(`<span class="kz-badge warn">Morgen: ${esc(w.tomorrow.join(", "))}</span>`);
  if (!out.length && w.next) out.push(`<span class="kz-badge grey">Nächste Abholung ${wasteDay(w.next)}: ${esc(w.next_names.join(", "))}</span>`);
  return out.join(" ");
}
function wasteInfo() {
  const c = D.config, w = (D.state || {}).waste || {};
  if (c.waste.enabled && !(w.places || []).length) return `<p>Keine Termine gefunden. Dafür muss das Plugin „Abfallkalender“ auf diesem LoxBerry eingerichtet sein.</p>`;
  return `<p>${wasteText()}</p>${c.courier.own.some(isTruck) ? `<p>Hält ein Fahrzeug der Kategorie Müllabfuhr am Abholtag an und fährt wieder weg, meldet das Plugin „Tonne kann herein“. Kommen an einem Tag mehrere Müllautos, gilt das schon nach dem ersten.</p>`
    : `<div class="kz-alert">Das Plugin kennt dein Müllauto noch nicht: Die Erinnerung geht schon, „Tonne kann herein“ noch nicht. <button class="kz-btn small" id="s-wadd" type="button">Müllauto eintragen</button><br>Oder nach der nächsten Abholung bei <a href="index.php?tab=vehicles">Fahrzeuge</a> übernehmen und als Kategorie „Müllabfuhr“ wählen.</div>`}`;
}
const plateGate = () => `<div data-gate>${agreed("plates") ? "" : `<div class="kz-alert"><b>Datenschutz: Die Spalte „Kennzeichen“ ist gesperrt.</b> Fremde Kennzeichen sind personenbezogene Daten. Verwende wenn möglich nur den Text auf dem Fahrzeug. <button class="kz-btn small" type="button" data-ignore="plates">Ignorieren</button></div>`}</div>`;
function unlockPlates() {
  document.querySelectorAll("[data-gate]").forEach(g => { g.innerHTML = plateGate(); });
  document.querySelectorAll("[data-o=plate]").forEach(i => { i.disabled = false; i.placeholder = "wenn bekannt"; });
}
function consentTable() {
  const c = D.config, k = c.consent, when = t => t > 1 ? new Date(t * 1000).toLocaleString("de-AT") : "ja";
  const rows = [["Datenschutzerklärung", k.info.ts, `${k.info.user ? `Benutzer ${esc(k.info.user)}` : ""}${k.info.version ? `${k.info.user ? ", " : ""}Version ${esc(k.info.version)}` : ""}${k.info.mail ? ", per E-Mail gesendet" : ""}`, "info"],
    ["Fremde Kennzeichen speichern", k.unknown, "", "unknown"], ["Kennzeichen bei Paketdiensten und eigenen Einträgen", k.plates, "", "plates"], ["Sprachausgabe über das Internet", k.tts, "", "tts"], ["Handy-Seite ohne Anmeldung", k.phones, "", "phones"]]
    .concat(c.cameras.filter(x => x.hide_skip).map(x => [`Ohne öffentliche Grenze: ${esc(x.name)}`, Number(x.hide_skip), "", "hide", x.id]))
    .concat(c.cameras.filter(x => x.hide_show && (x.hide || []).length).map(x => [`Öffentlicher Bereich sichtbar: ${esc(x.name)}`, Number(x.hide_show), "", "show", x.id]));
  return `<p>Gespeichert auf diesem LoxBerry, bleibt bei Updates erhalten.</p><table class="kz-table"><tr><th>Hinweis</th><th>Bestätigt</th><th></th><th></th></tr>${rows.map(r => `<tr><td>${r[0]}</td><td>${r[1] ? when(r[1]) : "nein"}</td><td>${r[2]}</td><td>${r[1] ? `<button class="kz-btn small ghost" type="button" data-undo="${r[3]}" data-cam="${esc(r[4] || "")}">Zurücknehmen</button>` : ""}</td></tr>`).join("")}</table>`;
}
const UNDO = { info: "Datenschutzerklärung zurücknehmen? Das Plugin holt dann keine Kamerabilder mehr und erkennt nichts, bis du sie wieder bestätigst.",
  unknown: "Zurücknehmen? Das Speichern fremder Kennzeichen wird ausgeschaltet, gespeicherte werden aus Liste und Verlauf gelöscht.",
  plates: "Zurücknehmen? Neue Kennzeichen lassen sich dann nicht mehr eintragen. Schon eingetragene bleiben, bis du sie löschst.",
  tts: "Zurücknehmen? Die Sprachmitteilungen werden ausgeschaltet. Audiozonen und Texte bleiben eingetragen.",
  phones: "Zurücknehmen? Alle Handys sind dann gesperrt. Sie bleiben eingetragen und gehen wieder, sobald du den Zugang einschaltest.",
  show: "Zurücknehmen? Der öffentliche Bereich wird wieder geschwärzt. Ältere Bilder im Protokoll zeigen ihn noch.",
  hide: "Zurücknehmen? Die Übersicht erinnert dich dann wieder an die fehlende öffentliche Grenze." };
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-undo]");
  if (!b || !confirm(UNDO[b.dataset.undo] + (dirty ? "\n\nNicht gespeicherte Änderungen auf dieser Seite gehen verloren." : ""))) return;
  const what = b.dataset.undo, r = what === "hide" ? await api("save_hide", { id: b.dataset.cam, areas: [], undo: true }) : what === "show" ? await api("save_hide_show", { id: b.dataset.cam, on: false }) : await api("save_consent", { what, off: true });
  if (r.ok) location.reload();
});
// cameras that are in the last backup of the LoxBerry, but no longer in the settings: offer to bring them back, also before the first setup
async function lostCameras() {
  const old = $("kz-lost");
  if (old) old.remove();
  const r = await api("auto_backups"), now = D.config.cameras.map(c => c.id);
  const x = r.ok && r.rows.find(b => b.cameras.length);
  if (!x) return;
  const gone = x.cameras.filter((n, i) => !now.includes(x.ids[i])), key = "kz-lost-" + x.name + "-" + gone.join();
  let no = null;
  try { no = localStorage.getItem(key); } catch (e) { }
  if (!gone.length || no) return;
  const el = document.createElement("div"), when = new Date(x.ts * 1000).toLocaleString("de-AT", { dateStyle: "short", timeStyle: "short" });
  el.id = "kz-lost";
  el.className = "kz-alert";
  el.innerHTML = `<b>${now.length ? "Kamera fehlt: " + esc(gone.join(", ")) : "Es ist keine Kamera eingetragen."}</b> Im letzten Backup vom ${esc(when)} ${x.cameras.length === 1 ? "ist die Kamera" : "sind die Kameras"} ${esc(x.cameras.join(", "))} mit ${x.vehicles} ${x.vehicles === 1 ? "Fahrzeug" : "Fahrzeugen"} gespeichert.
    <div class="kz-row"><button class="kz-btn small" type="button" data-l="yes">Backup einspielen</button><button class="kz-btn small ghost" type="button" data-l="no">Nicht mehr vorschlagen</button></div>`;
  $("kz-status").after(el);
  el.querySelector("[data-l=yes]").onclick = e => busy(e.target, async () => {
    if (!confirm(`Backup vom ${when} einspielen?\n\nKameras: ${x.cameras.join(", ")}\nFahrzeuge: ${x.vehicles}\n\nDie jetzigen Einstellungen werden ersetzt. Das lässt sich 7 Tage lang rückgängig machen (Einstellungen → Sicherung).`)) return;
    if ((await api("auto_restore", { name: x.name })).ok) location.reload();
  });
  el.querySelector("[data-l=no]").onclick = () => { try { localStorage.setItem(key, "1"); } catch (e) { } el.remove(); };
}
// the backups that preupgrade.sh makes on the LoxBerry
async function autoBackups(el) {
  const r = await api("auto_backups");
  if (!el.isConnected) return;
  if (!r.ok) { el.innerHTML = "<small>Nicht abrufbar</small>"; return; }
  const when = x => new Date(x.ts * 1000).toLocaleString("de-AT", { dateStyle: "short", timeStyle: "short" });
  el.innerHTML = r.rows.length ? `<table class="kz-table"><tr><th>Datum</th><th>Version</th><th>Inhalt</th><th></th></tr>${r.rows.map((x, i) => `<tr><td>${esc(when(x))}</td><td>${esc(x.version)}</td>
      <td>${x.cameras.length ? "Kamera " + esc(x.cameras.join(", ")) : "keine Kamera"}, ${x.vehicles} ${x.vehicles === 1 ? "Fahrzeug" : "Fahrzeuge"}</td><td><button class="kz-btn small ghost" type="button" data-auto="${i}">Zurückholen</button></td></tr>`).join("")}</table>
    <p><small><b>Datenschutzhinweis:</b> Diese Backups enthalten Kennzeichen, Kamerapasswörter und Schlüssel. Sie bleiben auf dem LoxBerry.</small> <button class="kz-btn small ghost" type="button" data-autoclear>Alle löschen</button></p>`
    : "<p><small>Noch keines vorhanden. Das erste entsteht beim nächsten Update.</small></p>";
  el.querySelectorAll("[data-auto]").forEach(b => { b.onclick = () => busy(b, async () => {
    const x = r.rows[+b.dataset.auto];
    if (!confirm(`Backup vom ${when(x)} zurückholen?\n\nKameras: ${x.cameras.join(", ") || "keine"}\nFahrzeuge: ${x.vehicles}\n\nDie jetzigen Einstellungen werden ersetzt. Das lässt sich 7 Tage lang rückgängig machen.`)) return;
    const a = await api("auto_restore", { name: x.name });
    if (!a.ok) return;
    D = Object.assign(D, await api("get"));
    settingsTab();
    backupBox(document.getElementById("s-backup"), '<p><span class="kz-badge ok">Backup zurückgeholt, Kameras und Fahrzeuge sind wieder da</span></p>');
    document.getElementById("s-backup").scrollIntoView({ block: "center" });
  }); });
  const clear = el.querySelector("[data-autoclear]");
  if (clear) clear.onclick = () => busy(clear, async () => {
    if (!confirm("Alle automatischen Backups endgültig löschen? Das lässt sich nicht rückgängig machen. Das nächste Update legt wieder eines an.")) return;
    if ((await api("auto_clear")).ok) autoBackups(el);
  });
}
// backup of the settings as a file on the computer of the user, and back
function backupBox(el, note) {
  el.innerHTML = `<h3>Sicherung <a class="kz-helplink" href="index.php?tab=help#h-backup">Hilfe</a></h3>${note || ""}
    <p>Sichert alle Einstellungen in eine Datei auf deinem Gerät: Kameras, Fahrzeuge, Bereiche, Zusteller, Sprachausgabe.</p>
    <div class="kz-form">${check("b-journal", true, "Protokoll „Kommen & Gehen“ mitsichern (ohne Bilder)")}${check("b-secrets", false, "Kamerapasswörter, Schlüssel für Loxone und Links der Handys mitsichern")}</div>
    <p><small><b>Datenschutzhinweis:</b> Die Datei enthält Kennzeichen und auf Wunsch, wann welches Auto da war. Bewahre sie sicher auf und gib sie nicht weiter. Passwörter stehen darin unverschlüsselt, wenn du sie mitsicherst.</small></p>
    <div class="kz-row"><button class="kz-btn" type="button" data-b="save">Sicherung herunterladen</button><button class="kz-btn ghost" type="button" data-b="pick">Sicherung einspielen</button><input type="file" accept=".json,application/json" hidden></div>
    ${D.restore_ts ? `<p>Zuletzt eingespielt: ${esc(since(D.restore_ts))} <button class="kz-btn small ghost" type="button" data-b="undo">Einspielen rückgängig</button><br><small>Stellt die Einstellungen von vorher wieder her, 7 Tage lang möglich.</small></p>` : ""}
    <h4>Automatische Backups am LoxBerry</h4><p>Vor jedem Update legt das Plugin selbst ein Backup an und behält die letzten fünf.</p><div id="b-auto"><small>Lade …</small></div>`;
  autoBackups(el.querySelector("#b-auto"));
  const file = el.querySelector("input[type=file]"), b = n => el.querySelector(`[data-b=${n}]`), bad = t => { backupBox(el, `<div class="kz-alert">${esc(t)}</div>`); };
  b("save").onclick = () => busy(b("save"), async () => {
    const r = await api("backup", { journal: document.getElementById("b-journal").checked, secrets: document.getElementById("b-secrets").checked });
    if (!r.ok) return bad(r.error || "Nicht möglich");
    const d = new Date(r.backup.ts * 1000), two = n => String(n).padStart(2, "0"), a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(r.backup)], { type: "application/json" }));
    a.download = `Kennzeichen_Sicherung_${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}.json`;
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  });
  b("pick").onclick = () => { file.value = ""; file.click(); };
  file.onchange = async () => {
    const f = file.files[0];
    if (!f) return;
    if (f.size > 5e6) return bad("Die Datei ist zu groß für eine Sicherung dieses Plugins");
    let x;
    try { x = JSON.parse(await f.text()); } catch (e) { x = null; }
    if (!x || x.type !== "kennzeichen-sicherung" || !x.config) return bad("Das ist keine Sicherung dieses Plugins");
    const n = k => Array.isArray(x.config[k]) ? x.config[k].length : 0, j = Array.isArray(x.journal) ? x.journal.length : 0;
    if (!confirm(`Sicherung vom ${new Date(x.ts * 1000).toLocaleString("de-AT")}\n\nKameras: ${n("cameras")}\nFahrzeuge: ${n("vehicles")}\nProtokoll: ${j ? j + " Einträge, werden ergänzt" : "nicht enthalten"}\n\nDie jetzigen Einstellungen werden ersetzt. Einspielen?`)) return;
    const r = await api("restore", { backup: x });
    if (!r.ok) return bad(r.error || "Nicht möglich");
    D = Object.assign(D, await api("get"));
    settingsTab();
    backupBox(document.getElementById("s-backup"), `<p><span class="kz-badge ok">Sicherung eingespielt</span></p>${(r.missing || []).length ? `<div class="kz-alert">Passwort fehlt, bitte bei „Kameras“ neu eintragen: ${esc(r.missing.join(", "))}</div>` : ""}`);
    document.getElementById("s-backup").scrollIntoView({ block: "center" });
  };
  if (b("undo")) b("undo").onclick = () => busy(b("undo"), async () => {
    if (!confirm("Einstellungen von vor dem Einspielen wiederherstellen? Ergänzte Einträge im Protokoll bleiben.")) return;
    const r = await api("restore_undo");
    if (!r.ok) return bad(r.error || "Nicht möglich");
    D = Object.assign(D, await api("get"));
    settingsTab();
    backupBox(document.getElementById("s-backup"), '<p><span class="kz-badge ok">Frühere Einstellungen gelten wieder</span></p>');
  });
}

// adapters: other plugins on the same LoxBerry, each with its own switch
// plugins that are missing: the plugin administration opens with the address filled in, the user only enters the SecurePIN
const REPOS = { woist: "LoxBerry-Plugin-WoIst", shelly: "LoxBerry-Plugin-Shelly" };
function getPlugin(key, name) {
  if (!REPOS[key]) return `<div class="kz-hint">Das Plugin „${name}“ ist nicht installiert. Auf GitHub ist es noch nicht verfügbar.</div>`;
  const repo = "https://github.com/alealdata/" + REPOS[key];
  return `<div class="kz-hint">Das Plugin „${name}“ ist nicht installiert. „Installieren“ öffnet die Plugin-Verwaltung mit fertig eingetragener Adresse, dort gibst du nur noch deine SecurePIN ein.
    <div class="kz-row"><a class="kz-btn small" href="/admin/system/plugininstall.cgi?url=${encodeURIComponent(repo + "/archive/refs/heads/main.zip")}">Installieren</a><a class="kz-btn small ghost" href="${repo}" target="_blank" rel="noopener noreferrer">Auf GitHub ansehen</a></div></div>`;
}
async function adaptersTab() {
  const c = D.config, w = c.woist, sh = c.shelly;
  view.innerHTML = "<p>Lade …</p>";
  const r = await api("adapters");
  if (!r.ok) { view.innerHTML = `<div class="kz-alert">Die anderen Plugins ließen sich nicht abfragen: ${esc(r.error || "keine Antwort")}</div>`; return; }
  const st = () => (D.state || {}).adapters || {}, cap = k => k.charAt(0).toUpperCase() + k.slice(1).replace(/_/g, " ");
  const badge = (key, on) => !r.installed[key] ? '<span class="kz-badge grey">Plugin nicht installiert</span>' : on ? '<span class="kz-badge ok">eingeschaltet</span>' : '<span class="kz-badge grey">ausgeschaltet</span>';
  const who = [...new Set(r.persons.concat(w.drivers.flatMap(d => d.who)))].sort(), of = id => (w.drivers.find(d => d.id === id) || {}).who;
  const plain = t => t.toLowerCase().replace(/ä/g, "ae").replace(/ö/g, "oe").replace(/ü/g, "ue").replace(/ß/g, "ss");
  // first setup: a car that is called like a person probably belongs to that person
  const ticked = (v, k) => w.drivers.length ? (of(v.id) || []).includes(k) : plain(v.name).split(/[^a-z0-9]+/).includes(k);
  const starts = r.start.concat(sh.start.filter(s => !r.start.some(x => x.topic === s.topic)).map(s => Object.assign({ group: "Nicht mehr gefunden" }, s)));
  const door = c.cameras.some(k => (k.watch || []).length), garage = c.cameras.some(k => k.zone || (k.areas || []).some(a => a.kind === "garage"));
  const places = r.waste.length ? r.waste : wastePlaces();
  view.innerHTML = `<div class="kz-card"><h3>Adapter</h3><p>Verbindet die Kennzeichenerkennung mit anderen Plugins auf diesem LoxBerry. Jeder Adapter lässt sich einzeln einschalten. Ein Tor wird dadurch nie geöffnet.</p>
    ${c.mqtt.enabled ? "" : '<div class="kz-alert">MQTT ist ausgeschaltet. „Wo ist?“ und Shelly brauchen es. Einschalten bei <a href="index.php?tab=loxone">Loxone</a>.</div>'}</div>
  <div class="kz-card"><h3>Wo ist? ${badge("woist", w.enabled)}</h3>${r.installed.woist ? "" : getPlugin("woist", "Wo ist?")}
    <p>Kommt jemand nach Hause, achtet das Plugin genauer auf das Auto dieser Person. Fahrten aus der Garage, die die Kamera nicht erkannt hat, trägt es nach.</p>
    <div class="kz-form">${check("a-woist", w.enabled, "Adapter „Wo ist?“ verwenden")}${check("a-book", w.book, "Nicht erkannte Garagenfahrten nachtragen")}</div>
    ${!c.vehicles.length ? "<p>Trage zuerst deine Fahrzeuge ein.</p>" : !who.length ? !r.installed.woist ? "" : `<div class="kz-alert">Keine Personen gefunden. Lege sie im Plugin „Wo ist?“ beim Reiter Anwesenheit an und schalte dort MQTT ein.</div>`
      : `<p><b>Wer fährt welches Auto?</b></p><table class="kz-table"><tr><th>Fahrzeug</th>${who.map(k => `<th>${esc(cap(k))}</th>`).join("")}</tr>${c.vehicles.map(v => `<tr data-car="${v.id}"><td>${esc(v.name)}</td>${who.map(k => `<td><input type="checkbox" data-who="${esc(k)}" aria-label="${esc(v.name + ", " + cap(k))}" ${ticked(v, k) ? "checked" : ""}></td>`).join("")}</tr>`).join("")}</table>
      <div id="a-people"></div>`}
    ${w.book && !(door && garage) ? '<p><small>Zum Nachtragen fehlt noch: eine eingezeichnete Garage und der Kontakt am Garagentor als zusätzlicher Auslöser (<a href="index.php?tab=cameras">Kameras</a>).</small></p>' : ""}
    <p><small><b>Datenschutzhinweis:</b> Das Plugin liest nur, ob eine Person zu Hause oder auf dem Heimweg ist, keine Positionen. Ein nachgetragener Eintrag im Protokoll zeigt, wann ein Auto gefahren ist. Informiere die Personen darüber.</small></p>
    <div class="kz-row"><button class="kz-btn" data-asave>Speichern</button></div></div>
  <div class="kz-card"><h3>Abfallkalender ${badge("waste", c.waste.enabled)}</h3>${r.installed.waste ? wasteInfo() : getPlugin("waste", "Abfallkalender")}<div class="kz-form">
    ${check("a-waste", c.waste.enabled, "Termine aus dem Plugin Abfallkalender verwenden")}
    <label>Ort<select id="a-wplace">${places.map(p => `<option value="${esc(p.id)}" ${p.id === c.waste.place ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select></label>
    <label>Am Vortag erinnern ab (Uhr)<input id="a-whour" type="number" min="0" max="23" step="1" value="${esc(c.waste.hour)}"></label>
    ${check("a-nwaste", c.notify.waste, "LoxBerry-Benachrichtigung: morgen Abholung, Tonne kann herein")}</div>
    <div class="kz-row"><button class="kz-btn" data-asave>Speichern</button></div></div>
  <div class="kz-card"><h3>Shelly ${badge("shelly", sh.enabled)}</h3>${r.installed.shelly ? "" : getPlugin("shelly", "Shelly Manager")}
    <p>Solange dein Garagentor laut Shelly-Kontakt offen ist, zählen auch schlecht lesbare Kennzeichen beim Herausfahren. Das Plugin überwacht außerdem Batterie und Empfang der Shellys, die du als Auslöser oder Nachweis verwendest.</p>
    <div class="kz-form">${check("a-shelly", sh.enabled, "Adapter Shelly verwenden")}</div>
    <div id="a-devices"></div>
    ${starts.length ? `<details ${sh.start.length ? "open" : ""}><summary>Erkennung zusätzlich starten, wenn sich ein Shelly einschaltet</summary><p>Zum Beispiel ein Bewegungsmelder an der Einfahrt oder der Schalter der Scheinwerfer. Höchstens 10. Kontakte und Taster wählst du wie bisher bei <a href="index.php?tab=cameras">Kameras</a> unter „Zusätzliche Auslöser“.</p>
      ${[...new Set(starts.map(s => s.group))].map(g => `<p><b>${esc(g)}</b></p><div class="kz-form">${starts.map((s, i) => s.group === g ? check("a-start" + i, sh.start.some(x => x.topic === s.topic), esc(s.name)) : "").join("")}</div>`).join("")}</details>` : "<p>Keine Bewegungsmelder oder Schalter gefunden.</p>"}
    <div class="kz-row"><button class="kz-btn" data-asave>Speichern</button></div></div>`;
  const live = () => {
    const p = $("a-people"), d = $("a-devices"), x = st();
    if (p) p.innerHTML = !D.config.woist.enabled || !x.woist ? "" : !x.woist.online ? '<div class="kz-alert">Der Dienst von „Wo ist?“ läuft nicht, der Adapter wartet.</div>'
      : `<p>${x.woist.persons.map(q => `<span class="kz-badge ${q.minutes !== null ? "warn" : q.home === 1 ? "ok" : "grey"}">${esc(cap(q.key))}: ${q.minutes === 0 ? "gerade gekommen" : q.minutes !== null ? q.minutes >= 60 ? "auf dem Heimweg" : `kommt in ${q.minutes} min` : q.home === 1 ? "zu Hause" : q.home === 0 ? "nicht zu Hause" : "unbekannt"}</span>`).join(" ")}</p>`;
    if (d) d.innerHTML = !D.config.shelly.enabled || !x.shelly ? "" : x.shelly.length ? `<table class="kz-table"><tr><th>Verwendeter Shelly</th><th>Batterie</th><th>Zustand</th></tr>${x.shelly.map(q => `<tr><td>${esc(q.name)}${q.door ? " <small>Garagentor</small>" : ""}</td><td>${q.battery === null ? "–" : q.battery + " %"}</td><td>${q.trouble ? `<span class="kz-badge bad">${esc(q.trouble)}</span>` : `<span class="kz-badge ok">in Ordnung</span>${q.heard ? ` <small>zuletzt ${esc(ago(q.heard))}</small>` : ""}`}</td></tr>`).join("")}</table>`
      : "<p>Noch kein Shelly als Auslöser oder Nachweis eingetragen.</p>";
  };
  live();
  clearInterval(adaptersTab.timer);
  adaptersTab.timer = setInterval(live, 5000);
  if ($("s-wadd")) $("s-wadd").onclick = () => { location.href = "index.php?tab=settings&add=truck"; };
  view.querySelectorAll("[data-asave]").forEach(b => { b.onclick = () => busy(b, async () => {               // each button saves all of these cards
    const drivers = who.length ? [...view.querySelectorAll("[data-car]")].map(t => ({ id: Number(t.dataset.car), who: [...t.querySelectorAll("[data-who]:checked")].map(i => i.dataset.who) })).filter(d => d.who.length) : w.drivers;
    const start = starts.filter((s, i) => $("a-start" + i).checked).map(s => ({ topic: s.topic, name: s.name }));
    if (start.length > 10) return toast("Höchstens 10 Shellys als Auslöser", true);
    const a = await api("save_adapters", { adapters: { woist: { enabled: $("a-woist").checked, book: $("a-book").checked, prefix: r.persons.length ? r.prefix : w.prefix, drivers },
      shelly: { enabled: $("a-shelly").checked, start }, waste: { enabled: $("a-waste").checked, place: $("a-wplace").value, hour: Number($("a-whour").value), notify: $("a-nwaste").checked } } });
    if (a.ok) { D.config = a.config; toast("Gespeichert"); adaptersTab(); }
  }); });
}
const askPhones = () => askDialog("Handy-Seite ohne Anmeldung einschalten?", `<p>Der QR-Code enthält einen geheimen Link. <b>Wer den Link kennt und in deinem Netz ist, sieht ohne Passwort, wer wann kommt und geht.</b></p>
    <ul><li>Gib den Link nicht weiter und fotografiere den QR-Code nicht. Jedes Handy bekommt einen eigenen.</li>
    <li>Geht ein Handy verloren, sperre es hier mit „Löschen“ oder „Neuer Link“.</li>
    <li>Sag es den Personen im Haushalt, deren Autos zu sehen sind.</li>
    <li>Der Link ist nicht verschlüsselt (http). Mach den LoxBerry dafür nicht im Internet erreichbar, verwende unterwegs ein VPN.</li></ul>
    <p>Das Tor lässt sich von der Handy-Seite aus nicht bewegen. Fremde Kennzeichen stehen dort nie in der Liste.</p>`, "Ich habe das gelesen und möchte die Handy-Seite verwenden", "Einschalten");
// phones with a secret link of their own
function phonesBox(el) {
  const p = D.config.phones, may = (x, k, text) => `<label class="kz-check" style="white-space:nowrap"><input type="checkbox" data-may="${k}" ${x[k] ? "checked" : ""}> ${text}</label>`;
  el.innerHTML = `<h3>Handys <a class="kz-helplink" href="index.php?tab=help#h-phone">Hilfe</a></h3>
    <p>Die Seite „Meine Autos“ zeigt am Handy, wer da ist, die letzten Fahrten und die Zusteller. QR-Code scannen, fertig, ohne LoxBerry-Anmeldung. Das Tor bewegt sie nie.</p>
    ${p.list.length ? `<div class="kz-form">${check("f-on", p.enabled, "Zugang für die Handys eingeschaltet")}</div>${p.enabled ? "" : `<p><span class="kz-badge warn">Alle Handys sind gesperrt</span></p>`}
    <div style="overflow-x:auto"><table class="kz-table"><tr><th>Name</th><th>Erlaubt</th><th>Zuletzt benutzt</th><th></th></tr>${p.list.map(x => `<tr data-phone="${x.id}"><td><input data-name maxlength="40" value="${esc(x.name)}" aria-label="Name des Handys"></td><td>${may(x, "pics", "Fotos")}<br>${may(x, "test", "Lichthupen-Test")}</td><td>${x.used ? esc(since(x.used)) : "noch nie"}</td>
      <td><div class="kz-row"><button class="kz-btn small" type="button" data-qr>QR-Code</button><button class="kz-btn small ghost" type="button" data-renew>Neuer Link</button><button class="kz-btn small danger" type="button" data-del>Löschen</button></div></td></tr>`).join("")}</table></div>
    <p><small>Änderungen gelten sofort. Ohne „Fotos“ zeigt das Handy nur Namen und Zeiten. Der Lichthupen-Test zeigt das Livebild der Kamera, darauf können auch Personen und fremde Kennzeichen zu sehen sein.</small></p>` : ""}
    <h4>Handy hinzufügen</h4><div class="kz-form"><label>Name<input id="f-name" maxlength="40" placeholder="z. B. Handy 1"></label>${check("f-pics", false, "Fotos zeigen")}${check("f-test", false, "Lichthupen-Test erlauben (mit Livebild)")}</div>
    <div class="kz-row"><button class="kz-btn" type="button" id="f-add">Anlegen und QR-Code zeigen</button></div>`;
  el.oninput = e => e.stopPropagation();                        // saved at once, so it does not count as an unsaved change of the page
  const done = r => { if (r.ok) { D.config = r.config; phonesBox(el); } return r.ok; };
  const ready = async () => agreed("phones") || ((await askPhones()) && (await agree("phones")));
  const show = async (id, renew) => {
    const r = await api("phone_link", { id, renew });
    if (!done(r)) return;
    const d = document.createElement("dialog"), name = (D.config.phones.list.find(x => x.id === id) || {}).name;
    d.className = "kz-ask";
    d.innerHTML = `<h3>QR-Code für ${esc(name)}</h3>${r.svg ? `<img alt="QR-Code mit dem Link für ${esc(name)}" style="display:block;width:min(260px,70vw);margin:0 auto;background:#fff" src="data:image/svg+xml;base64,${esc(r.svg)}">` : `<div class="kz-alert">Der QR-Code ließ sich nicht erzeugen (Paket „qrencode“ fehlt). Öffne den Link am Handy.</div>`}
      <ol><li>Handy mit dem WLAN verbinden.</li><li>Kamera-App öffnen, auf den Code halten und den Link antippen.</li><li>Auf der Seite steht, wie sie als Symbol auf den Home-Bildschirm kommt.</li></ol>
      <p><small>Der Link ist wie ein Schlüssel, gib ihn nicht weiter: <code>${esc(r.url)}</code></small></p>${D.config.phones.enabled ? "" : `<div class="kz-alert">Der Zugang für die Handys ist ausgeschaltet. Der Link geht erst, wenn du ihn einschaltest.</div>`}
      <div class="kz-row"><button class="kz-btn" type="button" data-close>Fertig</button></div>`;
    $("kz-app").appendChild(d);
    d.querySelector("[data-close]").onclick = () => d.close();
    d.onclose = () => d.remove();
    d.showModal();
  };
  if ($("f-on")) $("f-on").onchange = async e => { const on = e.target.checked; if (on && !(await ready())) { e.target.checked = false; return; } if (!done(await api("phones_on", { on }))) e.target.checked = !on; else toast(on ? "Eingeschaltet" : "Alle Handys gesperrt"); };
  el.querySelectorAll("[data-phone]").forEach(t => {
    const id = Number(t.dataset.phone), x = p.list.find(q => q.id === id), q = s => t.querySelector(s);
    const save = async () => { if (!(await ready())) return phonesBox(el); if (done(await api("save_phone", { id, name: q("[data-name]").value, pics: q("[data-may=pics]").checked, test: q("[data-may=test]").checked }))) toast("Gespeichert"); else phonesBox(el); };
    q("[data-name]").onchange = save;
    t.querySelectorAll("[data-may]").forEach(b => { b.onchange = save; });
    q("[data-qr]").onclick = () => show(id);
    q("[data-renew]").onclick = () => { if (confirm(`Neuen Link für „${x.name}“ erzeugen? Der bisherige gilt dann sofort nicht mehr, das Handy muss den QR-Code neu scannen.`)) show(id, true); };
    q("[data-del]").onclick = async () => { if (confirm(`„${x.name}“ löschen? Der Link gilt dann sofort nicht mehr.`) && done(await api("delete_phone", { id }))) toast("Gelöscht"); };
  });
  $("f-add").onclick = async () => {
    const name = $("f-name").value.trim(), pics = $("f-pics").checked, test = $("f-test").checked;
    if (!name) { toast("Gib dem Handy einen Namen", true); $("f-name").focus(); return; }
    if (!(await ready())) return;
    const r = await api("save_phone", { id: 0, name, pics, test });
    if (done(r)) { await show(Math.max(...r.config.phones.list.map(x => x.id))); }
  };
}
function settingsTab() {
  const c = D.config, r = c.recognition, n = c.notify;
  const numf = (id, label, v, min, max, step, small) => `<label>${label}<input id="${id}" type="number" min="${min}" max="${max}" step="${step}" value="${esc(v)}">${small ? `<small>${small}</small>` : ""}</label>`;
  view.innerHTML = `<div class="kz-card"><h3>Erkennung</h3><div class="kz-form">
    ${check("s-enabled", c.enabled, "Plugin eingeschaltet")}
    ${numf("s-seconds", "Dauer je Auslösung (s)", r.seconds, 2, 60, 1, "Läuft bis zu 30 s länger, solange sich ein eigenes Fahrzeug bewegt.")}
    ${numf("s-interval", "Abstand der Bilder (s)", r.interval, 0.3, 10, 0.1)}
    ${numf("s-hits", "Nötige Übereinstimmungen", r.min_hits, 1, 10, 1, "So viele Bilder müssen dasselbe Kennzeichen zeigen.")}
    ${numf("s-conf", "Mindestsicherheit (%)", Math.round(r.min_conf * 100), 50, 100, 1)}
    ${numf("s-threads", "Prozessorkerne (ab 3 deutlich schneller)", r.threads, 1, 4, 1)}
    ${numf("s-hold", "Rückmeldung steht an (s)", c.hold_seconds, 1, 600, 1)}
    ${numf("s-repeat", "Dasselbe Fahrzeug erst wieder melden nach (min)", c.repeat_minutes, 0, 1440, 1)}
    ${numf("s-pictures", "Bilder im Protokoll aufheben (Tage)", c.pictures.days, 0, 30, 1, "0 = keine Bilder. Richtwert der Datenschutzbehörde: 3 Tage. Als falsch markierte bleiben 30 Tage.")}
    ${numf("s-journal", "Protokoll aufheben (Tage)", c.journal.days, 0, 3650, 1, "0 = ohne Ablauf. Ältere Einträge werden endgültig gelöscht.")}
    ${check("s-tolerant", r.tolerant, "Ähnliche Zeichen gleich behandeln (O/0, I/1, B/8, S/5 …)")}
    ${check("s-film", r.film !== false, "Während der Fahrt viele Bilder aus dem Videostrom sammeln und das Kennzeichen darin nachlesen")}
    ${check("s-whole", r.whole !== false, "Ganzes Bild absuchen, wenn im Bereich kein eigenes Fahrzeug ist (nach einem Kameraschwenk)")}
    ${check("s-unknown", c.keep_unknown, "Fremde Kennzeichen speichern (Verlauf und Liste der unbekannten Fahrzeuge)")}</div>
    ${plateNote()}
    <p><small>Ausgeschaltet zeigt der Verlauf nur „unbekannt“. Gelesene fremde Kennzeichen sind dann auch im Bild der letzten Erkennung unkenntlich. Kamerabilder werden nicht laufend aufgezeichnet; nur zu jedem Eintrag im Protokoll wird ein kleines Bild gespeichert, auf dem auch Personen zu sehen sein können.</small></p>
    <div class="kz-row"><button class="kz-btn" data-ssave>Speichern</button></div></div>
  <div class="kz-card"><h3>Post und Paketdienste <a class="kz-helplink" href="index.php?tab=help#h-courier">Hilfe</a></h3>${(D.state || {}).installed && D.state.lettering === false ? `<div class="kz-alert">Die Texterkennung ist noch nicht geladen. Unten auf „Erkennung installieren“ klicken.</div>` : ""}<div class="kz-form">
    ${check("k-on", c.courier.enabled, "Fahrzeuge an Text oder Kennzeichen erkennen (auch die eigenen Einträge unten)")}</div>
    <p>Meldet nach dem Wegfahren „Zustellung erfolgt“, beim Vorbeifahren „nichts dabei“. Eingebaute Dienste kannst du um weitere Texte oder ein Kennzeichen ergänzen, fehlende fügst du hinzu.</p>
    ${plateGate()}
    <table class="kz-table"><thead><tr><th>Nr.</th><th>Paketdienst</th><th>Text auf dem Fahrzeug</th><th>Kennzeichen</th><th></th></tr></thead><tbody id="k-couriers"></tbody></table><datalist id="k-known">${["Express One", "Gebrüder Weiss", "Gurkerl", "Schenker", "TNT", "Veloce"].map(n => `<option value="${n}">`).join("")}</datalist>
    <div class="kz-row"><button class="kz-btn small ghost" id="k-addc">Paketdienst hinzufügen</button></div>
    <div class="kz-row"><button class="kz-btn" data-ksave>Speichern</button></div></div>
  <div class="kz-card"><h3>Eigene Einträge</h3>
    <p>Für alle anderen Fahrzeuge: Müllabfuhr, Rauchfangkehrer, Handwerker … Meldet „ist da“ und „war da“, keine Zustellung. Die Kategorie wählst du aus oder schreibst eine neue hinein. Gelesene Fahrzeuge kannst du bei <a href="index.php?tab=vehicles">Fahrzeuge</a> übernehmen.</p>
    ${plateGate()}
    <table class="kz-table"><thead><tr><th>Nr.</th><th>Name</th><th>Text auf dem Fahrzeug</th><th>Kennzeichen</th><th>Kategorie</th><th></th></tr></thead><tbody id="k-own"></tbody></table><datalist id="k-cats">${[...new Set(["Müllabfuhr", "Rauchfangkehrer", "Handwerker", "Besuch"].concat(c.courier.own.filter(o => !isCourier(o)).map(o => o.category)))].map(n => `<option value="${esc(n)}">`).join("")}</datalist>
    <div class="kz-row"><button class="kz-btn small ghost" id="k-add">Eintrag hinzufügen</button></div>
    <div class="kz-form">${check("k-text", c.courier.lettering, "Aufschriften unbekannter Fahrzeuge ins Protokoll schreiben (z. B. Firmenname)")}</div>
    <div class="kz-row"><button class="kz-btn" data-ksave>Speichern</button></div>
    <p><small>Für beide Listen: Alle Wörter eines Textes müssen auf dem Fahrzeug stehen, egal in welcher Zeile. Mehrere mögliche Texte mit Komma trennen. Es genügt, wenn Text oder Kennzeichen passt. Telefonnummern und Kennzeichen in Aufschriften werden nicht gespeichert.</small></p>
    <div class="kz-hint"><b>Datenschutzhinweis:</b> Trägst du hier ein fremdes Kennzeichen ein, bleibt es gespeichert, bis du den Eintrag löschst, und jedes Kommen steht im Protokoll. Verwende wenn möglich nur den Text auf dem Fahrzeug. Bei Privatpersonen hole vorher das Einverständnis ein.</div></div>
  <div class="kz-card"><h3>Andere Plugins</h3><p>Abfallkalender, „Wo ist?“ und Shelly schaltest du bei <a href="index.php?tab=adapters">Adapter</a> ein.</p></div>
  <div class="kz-card"><h3>Benachrichtigungen (LoxBerry)</h3><div class="kz-form">${check("s-n", n.enabled, "Benachrichtigungen senden")}${check("s-ncam", n.camera, "Kamera nicht erreichbar")}${check("s-nwork", n.worker, "Erkennung gestört")}</div>
    <div class="kz-row"><button class="kz-btn" data-ssave>Speichern</button><button class="kz-btn small ghost" id="s-ntest">Testmeldung senden</button></div></div>
  <div class="kz-card" id="s-phones"></div>
  <div class="kz-card" id="s-backup"></div>
  <div class="kz-card"><h3>Erkennung installieren</h3><p>Lädt rund 350 MB aus dem Internet und dauert einige Minuten. Geschieht bei der Installation des Plugins von selbst; hier nur nötig, wenn oben „fehlt“ oder „Fehler“ steht.</p>
    <div class="kz-row"><button class="kz-btn small ghost" id="s-setup" ${D.setup_running ? "disabled" : ""}>Erkennung installieren</button></div></div>
  <div class="kz-card"><h3>Datenschutz-Bestätigungen</h3>${consentTable()}</div>
  <div class="kz-card"><h3>Protokoll</h3><div class="kz-row"><button class="kz-btn small ghost" id="s-log">Dienst</button><button class="kz-btn small ghost" id="s-slog">Installation</button></div><pre id="s-logtxt" class="kz-log">…</pre></div>`;
  const v = id => Number($(id).value), on = id => $(id).checked;
  let unknownOk = agreed("unknown");
  $("s-unknown").onchange = async e => { if (e.target.checked && !unknownOk && !(unknownOk = await askPlates())) $("s-unknown").checked = false; };
  view.querySelectorAll("[data-ssave]").forEach(b => { b.onclick = async () => {              // each button saves all of these cards
    const a = await api("save_settings", { settings: { enabled: on("s-enabled"), seconds: v("s-seconds"), interval: v("s-interval"), min_hits: v("s-hits"), min_conf: v("s-conf"), threads: v("s-threads"),
      hold_seconds: v("s-hold"), repeat_minutes: v("s-repeat"), tolerant: on("s-tolerant"), whole: on("s-whole"), film: on("s-film"), keep_unknown: on("s-unknown"), unknown_ok: unknownOk || agreed("unknown"), notify_enabled: on("s-n"), notify_camera: on("s-ncam"), notify_worker: on("s-nwork"),
      picture_days: v("s-pictures"), journal_days: v("s-journal") } });
    if (a.ok) { D.config = a.config; toast("Gespeichert"); }
  }; });
  const addTruck = () => { const t = row({ name: "Müllabfuhr", category: "Müllabfuhr" }); t.scrollIntoView({ block: "center" }); t.querySelector("[data-o=text]").focus(); toast("Text vom Müllauto eintragen und speichern"); };
  const texts = (o, hint) => `<td><input data-o="text" maxlength="400" style="width:100%" value="${esc((o.words || []).join(", "))}" placeholder="${hint}"></td><td><input data-o="plate" maxlength="15" size="10" value="${esc(o.plate || "")}" ${agreed("plates") || o.plate ? 'placeholder="wenn bekannt"' : 'placeholder="gesperrt" disabled'}></td>`;
  const row = (o, courier) => {                             // courier: list of parcel services, otherwise the own entries
    const t = document.createElement("tr");
    t.dataset.no = o.no || 0;
    t.innerHTML = `<td>${o.no || "neu"}</td><td><input data-o="name" maxlength="40" value="${esc(o.name)}" ${courier ? `list="k-known" placeholder="Gurkerl"` : `placeholder="Huber"`}></td>${texts(o, courier ? "wie der Name" : "Rauchfangkehrer Huber")}
      ${courier ? "" : `<td><input data-o="category" list="k-cats" maxlength="30" value="${esc(o.category || "")}" placeholder="Müllabfuhr"></td>`}<td><button class="kz-btn small danger" type="button">Entfernen</button></td>`;
    t.querySelector("button").onclick = () => t.remove();
    $(courier ? "k-couriers" : "k-own").append(t);
    return t;
  };
  const fill = k => {
    $("k-couriers").innerHTML = SERVICES.map((n, i) => `<tr data-built="${i + 1}"><td>${i + 1}</td><td>${check("k-" + (i + 1), !k.off.includes(i + 1), n)}</td>${texts((k.more || []).find(m => m.no === i + 1) || {}, "weitere Texte")}<td></td></tr>`).join("");
    $("k-own").innerHTML = "";
    k.own.forEach((o, i) => row(Object.assign({ no: 21 + i }, o), isCourier(o)));
  };
  fill(c.courier);
  if (new URLSearchParams(location.search).get("add") === "truck" && !c.courier.own.some(isTruck)) addTruck();
  $("k-addc").onclick = () => row({ name: "" }, true).querySelector("input").focus();
  $("k-add").onclick = () => row({ name: "" }).querySelector("input").focus();
  const take = JSON.parse(sessionStorage.getItem("kz-take") || "null");         // from the journal or the unknown vehicles
  if (take) {
    sessionStorage.removeItem("kz-take");
    const word = (take.text || "").split(",")[0].trim();
    const t = row({ name: (word || take.plate).slice(0, 40), words: word ? [word.slice(0, 60)] : [], plate: take.plate }, take.courier);
    t.scrollIntoView({ block: "center" });
    toast(take.courier ? "Prüfen und speichern" : "Kategorie eintragen, prüfen und speichern");
  }
  const get = (t, k) => t.querySelector(`[data-o=${k}]`).value, read = (t, category) => ({ no: Number(t.dataset.no), name: get(t, "name"), text: get(t, "text"), plate: get(t, "plate"), category: category || get(t, "category") });
  view.querySelectorAll("[data-ksave]").forEach(b => { b.onclick = async () => {              // both lists are saved together
    const had = D.config.courier.own.concat(D.config.courier.more || []).map(o => o.plate), fresh = [...view.querySelectorAll("[data-o=plate]")].some(i => i.value.trim() && !had.includes(i.value.trim().toUpperCase()));
    if (fresh && !agreed("plates")) { if (!(await askEntries()) || !(await agree("plates"))) return; unlockPlates(); }
    const a = await api("save_courier", { courier: { enabled: on("k-on"), lettering: on("k-text"), off: SERVICES.map((n, i) => i + 1).filter(i => !on("k-" + i)),
      more: [...$("k-couriers").querySelectorAll("[data-built]")].map(t => ({ no: Number(t.dataset.built), text: get(t, "text"), plate: get(t, "plate") })),
      own: [...$("k-couriers").querySelectorAll("[data-no]")].map(t => read(t, "Zusteller")).concat([...$("k-own").children].map(t => read(t))) } });
    if (a.ok) { D.config = a.config; toast("Gespeichert"); fill(a.config.courier); }
  }; });
  backupBox($("s-backup"));
  phonesBox($("s-phones"));
  if (location.hash === "#s-phones") $("s-phones").scrollIntoView();
  $("s-ntest").onclick = async () => { const a = await api("notify_test"); if (a.ok) toast(a.message); };
  const log = async name => { const a = await api("log", { name }); if (a.ok) { const p = $("s-logtxt"); p.textContent = a.log || "(leer)"; p.scrollTop = p.scrollHeight; } };
  $("s-setup").onclick = async () => { const a = await api("setup"); if (a.ok) { $("s-setup").disabled = true; toast("Installation gestartet"); setTimeout(() => log("setup"), 3000); } };
  $("s-log").onclick = () => log("");
  $("s-slog").onclick = () => log("setup");
  log("");
}

// ------------------------------------------------------------------ wizard: the tabs above, one after the other
const W = { step: Number(sessionStorage.getItem("kz-step")) || 0, cam: sessionStorage.getItem("kz-cam") || "", draft: null, plates: [], run: 0 };   // plates only in memory: personal data
const STEPS = [["Erkennung", wInstall], ["Kamera", wCamera], ["Testbild", wLogin], ["Datenschutz", wHide], ["Bereiche", wArea], ["Probe", wProbe], ["Fahrzeuge", wVehicles], ["Loxone", wLoxone], ["Abschluss", wFinish]];
const wCam = () => D.config.cameras.find(c => c.id === W.cam);
function wizard() {
  if (!wCam()) W.cam = D.config.cameras.length ? D.config.cameras[0].id : "";
  if (!(D.state || {}).installed) W.step = 0;
  else if (!W.cam && !W.draft && W.step > 1) W.step = 1;
  else if ((!W.cam || W.draft) && W.step > 2) W.step = 2;
  else if (W.step > 3 && wCam().hide_ask) W.step = 3;
  W.step = Math.min(Math.max(W.step, 0), STEPS.length - 1);
  go(W.step);
}
function go(n) {
  if (dirty && !confirm("Es gibt Eingaben, die noch nicht gespeichert sind. Trotzdem weiter?")) return;
  dirty = false; W.step = n; W.run++;                    // answers for an earlier step are ignored
  sessionStorage.setItem("kz-step", n); sessionStorage.setItem("kz-cam", W.cam);
  const last = n === STEPS.length - 1;
  root.innerHTML = `<ol class="kz-steps">${STEPS.map((s, i) => `<li class="${i === n ? "now" : i < n ? "done" : ""}" ${i === n ? 'aria-current="step"' : ""}>${i < n ? `<button data-step="${i}">${i + 1}. ${s[0]}</button>` : `<span>${i + 1}. ${s[0]}</span>`}</li>`).join("")}</ol>
    <div id="kz-wbody"></div>
    <div class="kz-row kz-wnav">${n ? '<button class="kz-btn ghost" id="w-back">Zurück</button>' : ""}<button class="kz-btn" id="w-next">${last ? "Fertig" : "Weiter"}</button><span id="w-why"></span>
    <a class="kz-btn small ghost kz-wend" href="index.php">Assistent beenden</a></div>`;
  view = $("kz-wbody");
  root.querySelectorAll("[data-step]").forEach(b => { b.onclick = () => go(Number(b.dataset.step)); });
  if (n) $("w-back").onclick = () => go(n - 1);
  $("w-next").onclick = () => { if (!last) go(n + 1); else { sessionStorage.removeItem("kz-step"); location.href = "index.php"; } };
  allow(true);
  STEPS[n][1]();
}
function allow(ok, why) { $("w-next").disabled = !ok; $("w-why").textContent = ok ? "" : why || ""; }
const redraw = (tab, step) => (TAB === "wizard" ? step : tab)();
const intro = html => `<div class="kz-card kz-hint">${html}</div>`;

function wInstall() {
  const st = D.state || {}, up = D.running && st.ts && D.now - st.ts < 30, ok = st.installed && !D.setup_running;
  view.innerHTML = `<div class="kz-card"><h3>Ist alles bereit?</h3>
    <p><span class="kz-badge ${up ? "ok" : "bad"}">Dienst ${up ? "läuft" : "läuft nicht"}</span> <span class="kz-badge ${ok ? "ok" : D.setup_running ? "warn" : "bad"}">Erkennung ${D.setup_running ? "wird installiert …" : ok ? "installiert" : "fehlt"}</span></p>
    ${up ? "" : "<p>Oben auf „Dienst neu starten“ klicken.</p>"}
    ${ok || D.setup_running ? "" : '<p>Lädt rund 350 MB aus dem Internet und dauert einige Minuten.</p><button class="kz-btn" id="w-inst">Erkennung installieren</button>'}
    <p>Der Assistent richtet Kamera, Bereich, Fahrzeuge und Loxone ein. Jeder Schritt wird gleich gespeichert; du kannst jederzeit aufhören und später weitermachen.</p></div>`;
  if ($("w-inst")) $("w-inst").onclick = () => busy($("w-inst"), async () => { const r = await api("setup"); if (r.ok) { toast("Installation gestartet"); load(); } });
  allow(up && ok, "Weiter geht es, sobald Dienst und Erkennung bereit sind.");
}
function wCamera() {
  const list = D.config.cameras, use = id => { W.cam = id; W.draft = null; go(2); }, draft = (url, dev, login) => { W.draft = newCam(url, dev, login); go(2); };
  view.innerHTML = `${list.length ? `<div class="kz-card"><h3>Eingetragene Kamera verwenden</h3><div class="kz-row">${list.map(c => `<button class="kz-btn ghost" data-cam="${esc(c.id)}">${esc(c.name)}</button>`).join("")}</div></div>` : ""}
    <div id="w-search"></div><div class="kz-card"><h3>Nicht gefunden?</h3><button class="kz-btn ghost" id="w-manual">Von Hand eintragen</button></div>`;
  view.querySelectorAll("[data-cam]").forEach(b => { b.onclick = () => use(b.dataset.cam); });
  searchBox($("w-search"), draft, use);
  $("w-manual").onclick = () => draft();
  allow(W.cam || W.draft, "Zuerst eine Kamera wählen.");
}
function wLogin() {
  const c = W.draft || wCam();
  view.innerHTML = intro("Benutzer und Passwort der Kamera eintragen und speichern. Am besten in der Kamera einen eigenen Benutzer anlegen, der nur Bilder ansehen darf. Danach kommt das Testbild von selbst.") + camCard(c) + '<div id="w-pic"></div>';
  bindCam(c.id, async id => {
    W.cam = id; W.draft = null; sessionStorage.setItem("kz-cam", id);
    if (!id) return go(1);
    go(2);
    wTestPic();
  });
  allow(wCam() && !W.draft, "Zuerst die Kamera speichern.");
}
async function wTestPic() {
  const run = W.run, out = $("w-pic");
  out.innerHTML = '<div class="kz-card"><p>Hole Testbild …</p></div>';
  allow(false, "Testbild wird geholt …");
  const r = await api("picture", { id: W.cam, recognize: false });
  if (run !== W.run) return;
  out.innerHTML = r.ok ? `<div class="kz-okbox">Die Kamera liefert ein Bild mit ${r.size[0]} × ${r.size[1]} Punkten.${r.size[0] < 1280 ? " Das ist wenig; einen Videostrom oder ein Bild mit höherer Auflösung wählen." : ""}</div><div class="kz-pic"><img src="${picUrl(W.cam)}" alt="Kamerabild"></div>`
    : `<div class="kz-alert">${esc(r.error || "Kein Bild")}. Oben Adresse, Benutzer und Passwort prüfen und noch einmal speichern.</div>`;
  allow(r.ok, "Ohne Bild kann die Erkennung nicht arbeiten.");
}
async function wHide() {
  view.innerHTML = '<div class="kz-card" id="w-out"></div>';
  const ready = () => allow(!wCam().hide_ask, "Zuerst die Grenze zeichnen oder „Ohne Grenze fortfahren“ bestätigen.");
  ready();
  await hideTool(W.cam, $("w-out"), ready);
}
async function wArea() {
  view.innerHTML = intro("<b>Suchbereich:</b> die Ecken rund um die Stelle anklicken, an der Kennzeichen zu sehen sind, ohne Straße und fremden Grund, dann „Fertig“. Dann auf <b>Garage</b> umschalten und die Garage samt Einfahrt davor markieren; das braucht das Plugin für Eintreffen und Wegfahren. Beides wird sofort gespeichert.") + '<div class="kz-card" id="w-out"></div>';
  await fetchPic(W.cam, $("w-out"), false);
}
function wProbe() {
  view.innerHTML = intro("Ein Auto so hinstellen, wie es später erkannt werden soll, dann das Bild prüfen. Am besten am Tag und noch einmal in der Nacht.") +
    '<div class="kz-card"><div class="kz-row"><button class="kz-btn" id="w-test">Bild holen und erkennen</button></div><div id="w-verdict"></div><div id="w-out"></div></div>';
  $("w-test").onclick = () => busy($("w-test"), async () => {
    const run = W.run;
    $("w-verdict").innerHTML = "";
    const r = await fetchPic(W.cam, $("w-out"), true);
    if (run !== W.run || !r.ok) return;
    W.plates = r.plates;
    const best = r.plates.slice().sort((a, b) => b.width - a.width)[0];
    if (best) $("w-verdict").innerHTML = best.width < 60 ? `<div class="kz-alert"><b>Zu klein:</b> Das Kennzeichen ist nur ${best.width} Punkte breit, nötig sind 60, besser 80. Näher heranzoomen.</div>`
      : !best.enough ? `<div class="kz-alert"><b>Zu unsicher gelesen</b> (${Math.round(best.conf * 100)} %). Auf Schärfe, Blickwinkel und Licht achten.</div>`
      : best.width < 80 ? `<div class="kz-okbox"><b>Lesbar, aber knapp:</b> ${best.width} Punkte breit. Ab etwa 80 ist es zuverlässig.</div>`
      : `<div class="kz-okbox"><b>Gut lesbar:</b> ${best.width} Punkte breit, ${Math.round(best.conf * 100)} % sicher.</div>`;
  });
}
function wVehicles() {
  vehiclesTab();
  const norm = t => t.toUpperCase().replace(/[^A-Z0-9]/g, ""), have = D.config.vehicles.map(v => norm(v.plate));
  const fresh = W.plates.filter(p => !p.vehicle && !have.includes(norm(p.text))), box = document.createElement("div");
  box.className = "kz-card";
  box.innerHTML = fresh.length ? `<h3>Eben gelesen</h3><p>Nur eigene Fahrzeuge übernehmen, dann Name eintragen und speichern.</p><div class="kz-row">${fresh.map((p, i) => `<button class="kz-btn ghost" data-plate="${i}"><code>${esc(p.text)}</code> übernehmen</button>`).join("")}</div>`
    : "<p>Kennzeichen eintragen, Name dazu und in der Zeile speichern. Ein in der Probe gelesenes Kennzeichen lässt sich hier per Klick übernehmen.</p>";
  view.prepend(box);
  box.querySelectorAll("[data-plate]").forEach(b => { b.onclick = () => {
    const row = view.querySelector('tr[data-id="0"]');
    row.querySelector("[data-f=plate]").value = fresh[b.dataset.plate].text;
    row.querySelector("[data-f=name]").focus(); dirty = true;
  }; });
}
function wLoxone() {
  loxoneTab();
  const box = document.createElement("div");
  box.className = "kz-card kz-hint";
  box.innerHTML = "<b>Ein Weg reicht:</b> UDP ist am einfachsten (Häkchen setzen, Port prüfen, speichern, Vorlage UDP-Eingang laden). MQTT passt, wenn das MQTT-Gateway schon in Betrieb ist. Für den Auslöser die Vorlage Virtueller Ausgang laden.";
  view.prepend(box);
}
function wFinish() {
  const c = D.config, u = c.udp.enabled, m = c.mqtt.enabled;
  view.innerHTML = `<div class="kz-card"><h3>Probeauslösung</h3>
    <p>Startet die Erkennung genau so, wie es später der Bewegungsmelder tut (dauert rund ${esc(c.recognition.seconds + 8)} s), und meldet das Ergebnis ${u && m ? "per UDP und MQTT" : u ? "per UDP" : m ? "per MQTT" : "noch nirgends hin (UDP und MQTT sind aus)"}.</p>
    ${c.enabled ? "" : '<div class="kz-alert">Das Plugin ist in den Einstellungen ausgeschaltet.</div>'}
    ${c.vehicles.length ? "" : '<div class="kz-alert">Noch kein Fahrzeug eingetragen: Jedes Auto gilt als unbekannt.</div>'}
    <div class="kz-row"><button class="kz-btn" id="w-run" ${c.enabled ? "" : "disabled"}>Jetzt auslösen</button></div><div id="w-res"></div></div>`;
  $("w-run").onclick = () => busy($("w-run"), async () => {
    const run = W.run, out = $("w-res"), cam = () => (((D.state || {}).cameras || {})[W.cam]) || {}, scan = () => cam().last_scan || {};
    out.innerHTML = "<p>Erkennung läuft …</p>";
    await load();
    const before = scan().ts || 0;
    if (!(await api("trigger", { id: W.cam })).ok) { out.innerHTML = ""; return; }
    for (const end = Date.now() + (c.recognition.seconds + 100) * 1000; Date.now() < end;) {
      await new Promise(f => setTimeout(f, 1500));
      if (run !== W.run) return;
      await load();
      if (run !== W.run) return;
      if ((scan().ts || 0) === before || (cam().values || {}).busy) continue;
      const l = scan(), r = RESULT[l.result] || [l.result, "grey"], err = cam().error || (D.state || {}).worker_error;
      out.innerHTML = err ? `<div class="kz-alert">${esc(err)}</div>`
        : `<p><span class="kz-badge ${r[1]}">${esc(r[0])}</span> ${l.result === "erkannt" ? esc((cam().texts || {}).vehicle || "") : ""} <small>${esc(l.frames)} Bilder in ${esc(l.seconds)} s</small></p>
          ${l.result === "erkannt" ? `<div class="kz-okbox">${(cam().values || {}).known ? `Fertig. In Loxone müsste jetzt <code>known</code> für ${esc(c.hold_seconds)} s auf 1 stehen.` : "Erkannt, aber nicht noch einmal gemeldet, weil das Fahrzeug schon da steht oder eben erst gemeldet wurde."} Dasselbe Fahrzeug wird erst nach ${esc(c.repeat_minutes)} min wieder gemeldet.</div>` : "<p>Steht das Auto im markierten Bereich? Sonst zurück zu „Probe“.</p>"}`;
      return;
    }
    out.innerHTML = '<div class="kz-alert">Kein Ergebnis. Läuft der Dienst? Das Protokoll steht unter „Einstellungen“.</div>';
  });
}

// ------------------------------------------------------------------ main
// ---------------------------------------------------------------- help: one file, chapters with an id
const CHAPTER = { overview: "overview", wizard: "start", cameras: "cameras", vehicles: "vehicles", journal: "journal", loxone: "loxone", speech: "speech", adapters: "adapters", settings: "settings" };
async function helpTab() {
  let html = "";
  try { const r = await fetch("hilfe.html?v=" + encodeURIComponent(PLUGIN_VERSION)); if (r.ok) html = await r.text(); } catch (e) { /* message below */ }
  if (!html) { view.innerHTML = `<div class="kz-alert">Die Hilfe ließ sich nicht laden.</div>`; return; }
  view.innerHTML = `<div class="kz-help"><nav class="kz-card" aria-label="Inhalt"><label>Hilfe durchsuchen<input id="h-find" type="search" placeholder="z. B. Lichthupe"></label><div id="h-toc"></div></nav><div id="h-text">${html}<p id="h-none" hidden>Nichts gefunden.</p></div></div>`;
  const parts = [...view.querySelectorAll("#h-text > section")];
  parts.forEach(s => s.classList.add("kz-card"));
  $("h-toc").innerHTML = parts.map(s => `<a href="#${s.id}">${esc(s.querySelector("h3").firstChild.textContent.trim())}</a>`).join("");
  const links = [...$("h-toc").children];
  $("h-find").oninput = e => {
    const words = e.target.value.toLowerCase().split(/\s+/).filter(Boolean), has = x => words.every(w => x.textContent.toLowerCase().includes(w));
    parts.forEach((s, i) => { s.hidden = links[i].hidden = !has(s); s.querySelectorAll("details").forEach(d => { d.open = words.length > 0 && has(d); }); });
    $("h-none").hidden = parts.some(s => !s.hidden);
  };
  const jump = () => { const t = document.getElementById(location.hash.slice(1)); if (t) t.scrollIntoView(); };
  $("h-toc").onclick = e => { if (e.target.hash) { e.preventDefault(); history.replaceState(null, "", e.target.hash); jump(); } };
  jump();
}
function render() { ({ overview, wizard, cameras: camerasTab, vehicles: vehiclesTab, journal: () => journalTab(), loxone: loxoneTab, speech: speechTab, adapters: adaptersTab, settings: settingsTab, help: helpTab }[TAB] || overview)(); }
// the privacy information comes before everything else; what was confirmed is kept in the plugin's configuration on the LoxBerry
function infoGate() {
  if ($("g-sure")) return;                                    // the overview is drawn again every few seconds
  root.innerHTML = `<div class="kz-card"><h3>Datenschutzerklärung</h3>
    <p>${D.config.consent.ask ? "Bitte lies das vor der ersten Verwendung. Bis zur Bestätigung holt das Plugin keine Kamerabilder." : "Bitte lies und bestätige das einmal. Die Erkennung läuft inzwischen weiter."}</p>
    ${D.info}
    <p><a href="index.php?tab=help#h-privacy">Mehr dazu in der Hilfe</a></p>
    ${D.mail ? "" : `<div class="kz-alert"><b>Im LoxBerry ist noch kein E-Mail-Versand eingerichtet.</b> Die Datenschutzerklärung muss per E-Mail verschickt werden. Richte ihn zuerst im LoxBerry unter <a href="/admin/system/mailserver.cgi">Mailserver</a> ein und lade diese Seite dann neu.</div>`}
    <div class="kz-alert" id="g-err" hidden></div>
    ${check("g-sure", false, "Ich habe das gelesen und verstanden")}
    <div class="kz-row"><button class="kz-btn" id="g-yes" disabled>Bestätigen und per E-Mail senden</button></div></div>`;
  $("g-sure").onchange = e => { $("g-yes").disabled = !e.target.checked || !D.mail; };
  $("g-yes").onclick = () => busy($("g-yes"), async () => { const r = await api("save_consent", { what: "info" }); if (r.ok) { toast("Bestätigt, E-Mail gesendet"); setTimeout(() => location.reload(), 1200); } else { $("g-err").textContent = r.error || "Keine Antwort vom LoxBerry"; $("g-err").hidden = false; } });
}
let updating = false;
async function load() {
  const r = await api("get");
  if (r.updating) {
    if (updating) return;
    updating = true;
    dirty = false;
    $("kz-status").innerHTML = "";
    root.innerHTML = `<div class="kz-card"><h3>Das Plugin wird gerade aktualisiert</h3><p><b>Deine Kameras, Fahrzeuge und Einstellungen sind gesichert</b> und kommen am Ende des Updates zurück. Das dauert meist ein bis zwei Minuten.</p><p>Die Seite lädt danach von selbst neu.</p></div>`;
    return;
  }
  if (r.ok && updating) { location.reload(); return; }
  if (!r.ok) { if (!D) root.textContent = "Fehler beim Laden."; return; }
  const first = !D, cfg = D && D.config;
  D = r;
  if (!first && TAB !== "overview") D.config = cfg;       // an open form keeps its data
  statusBar();
  if (first) lostCameras();
  if (!D.info_ok && TAB !== "help") infoGate();
  else if (first || TAB === "overview") render();
  else if (TAB === "wizard" && W.step === 0) wInstall();          // shows the progress of the installation
}
load();
setInterval(() => { if (!document.hidden) load(); }, 5000);
