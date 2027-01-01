/* Kennzeichenerkennung – page for the phone: who is there, last drives, parcel services */
"use strict";
const root = document.getElementById("l-root"), $ = id => document.getElementById(id);
const EVENTS = { arrived: ["gekommen", "ok"], left: ["weggefahren", "grey"], stopped: ["ist da", "warn"], delivered: ["zugestellt", "ok"], passed: ["vorbeigefahren", "grey"], here: ["ist da", "warn"], gone: ["war da", "ok"] };
let D = null, drawn = "", more = false, lost = 0;
function esc(s) { return String(s === undefined || s === null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
function toast(msg, bad) { const t = $("kz-toast"); t.textContent = msg; t.className = "show" + (bad ? " bad" : ""); clearTimeout(t._h); t._h = setTimeout(() => { t.className = ""; }, 4000); }
async function api(action, data) {
  try {
    const r = await fetch("api.php", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(Object.assign({ k: PHONE, action }, data || {})) });
    return Object.assign(await r.json(), { status: r.status });
  } catch (e) { return { ok: false, status: 0 }; }
}
const pic = q => `api.php?k=${PHONE}&${q}`;
const day = ts => { const a = new Date(ts * 1000), b = new Date(D.now * 1000), d = Math.round((new Date(b.toDateString()) - new Date(a.toDateString())) / 864e5); return d === 0 ? "Heute" : d === 1 ? "Gestern" : a.toLocaleDateString("de-AT", { weekday: "long", day: "numeric", month: "long" }); };
const time = ts => new Date(ts * 1000).toLocaleTimeString("de-AT", { hour: "2-digit", minute: "2-digit" });
const since = ts => !ts ? "" : day(ts) === "Heute" ? `seit ${time(ts)}` : day(ts) === "Gestern" ? `seit gestern, ${time(ts)}` : `seit ${new Date(ts * 1000).toLocaleString("de-AT", { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" })}`;

// on the iPhone and on Android the browser itself puts a page on the home screen, the page can only tell how
const app = () => navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;
function home() {
  if (app() || localStorage.getItem("kz-home") === "0") return "";
  const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  return `<div class="l-card"><h2>Als Symbol am Home-Bildschirm</h2><p>${ios ? "Unten auf <b>Teilen</b> tippen (Quadrat mit Pfeil), dann <b>„Zum Home-Bildschirm“</b>." : "Im Menü des Browsers (⋮) <b>„Zum Startbildschirm hinzufügen“</b> wählen."}</p>
    <div class="l-row"><button class="kz-btn ghost" id="m-home">Ausblenden</button></div></div>`;
}
function big(src, alt) {
  const d = document.createElement("dialog");
  d.className = "kz-big";
  d.innerHTML = `<img alt="${esc(alt)}" src="${esc(src)}"><button class="kz-btn ghost" type="button">Schließen</button>`;
  document.body.appendChild(d);
  d.onclick = () => d.close();
  d.onclose = () => d.remove();
  d.showModal();
}
function draw() {
  const rows = more ? D.rows : D.rows.slice(0, 8);
  let last = "";
  const car = c => { const on = c.present === 1, off = c.present === 0;
    return `<li><span class="m-dot ${on ? "on" : ""}" aria-hidden="true"></span><span class="m-name">${esc(c.name)}<small>${on || off ? esc(since(c.since)) : ""}</small></span><b class="${on ? "m-on" : ""}">${on ? (c.place ? esc(c.place) : "da") : off ? "weg" : "noch nicht gesehen"}</b></li>`; };
  const drive = r => { const t = EVENTS[r.event], head = day(r.ts) !== last ? `<li class="m-day">${last = day(r.ts)}</li>` : "";
    return `${head}<li><time>${time(r.ts)}</time><span class="m-name">${esc(r.vehicle)}${r.category ? `<small>${esc(r.category)}</small>` : ""}</span><span class="kz-badge ${t[1]}">${t[0]}</span>${r.pic ? `<button class="m-thumb" type="button" data-pic="${esc(r.pic)}" aria-label="Foto ${esc(r.vehicle)}, ${time(r.ts)}"><img loading="lazy" alt="" src="${pic("action=event_image&name=" + encodeURIComponent(r.pic))}"></button>` : ""}</li>`; };
  const html = `${D.running ? "" : `<div class="kz-alert">Der Dienst läuft nicht, der Stand ist veraltet. Starte ihn im Plugin.</div>`}
    <div class="l-card"><ul class="m-list">${D.cars.map(car).join("") || "<li>Noch kein Fahrzeug eingetragen.</li>"}</ul></div>
    ${D.test ? `<a class="kz-btn m-wide" href="handy.php?p=test&k=${PHONE}">Lichthupe testen</a>` : ""}
    ${D.pics ? D.cameras.map(c => `<div class="l-card"><div class="l-head"><h2>${D.cameras.length > 1 ? esc(c.name) : "Letztes Bild"}</h2><small>${c.busy ? "sieht gerade nach …" : c.ts ? `${day(c.ts) === "Heute" ? "" : day(c.ts) + ", "}${time(c.ts)}` : ""}</small></div>
      ${D.hidden ? "<p><small>Ausgeblendet, weil im Plugin das Speichern fremder Kennzeichen eingeschaltet ist.</small></p>" : c.ts ? `<button class="m-pic" type="button" data-last="${esc(c.id)}" data-ts="${c.ts}" aria-label="Bild vergrößern"><img alt="Letztes Bild der Kamera ${esc(c.name)}" src="${pic(`action=image&kind=last&id=${encodeURIComponent(c.id)}&t=${c.ts}`)}"></button>` : "<p><small>Noch kein Bild.</small></p>"}
      <div class="l-row"><button class="kz-btn ghost" data-scan="${esc(c.id)}" ${c.busy ? "disabled" : ""}>Jetzt nachsehen</button></div></div>`).join("") : ""}
    <div class="l-card"><h2>Kommen und Gehen</h2><ul class="m-list">${rows.map(drive).join("") || "<li>Noch keine Einträge.</li>"}</ul>
      ${D.rows.length > rows.length ? `<div class="l-row"><button class="kz-btn ghost" id="m-more">Mehr anzeigen</button></div>` : ""}</div>${home()}`;
  if (html === drawn) return;                                     // nothing flickers and no picture loads again
  drawn = html;
  root.innerHTML = html;
  root.querySelectorAll("img").forEach(i => { i.onerror = () => { const b = i.closest("button"); if (b) b.remove(); }; });      // deleted meanwhile
  root.querySelectorAll("[data-pic], [data-last]").forEach(b => { b.onclick = () => big(b.querySelector("img").src, "Foto"); });
  root.querySelectorAll("[data-scan]").forEach(b => { b.onclick = async () => { b.disabled = true; const r = await api("trigger", { id: b.dataset.scan }); toast(r.ok ? "Die Kamera sieht nach" : r.error || "Keine Antwort vom LoxBerry", !r.ok); if (r.ok) setTimeout(load, 1500); else b.disabled = false; }; });
  if ($("m-more")) $("m-more").onclick = () => { more = true; draw(); };
  if ($("m-home")) $("m-home").onclick = () => { localStorage.setItem("kz-home", "0"); draw(); };
}
async function load() {
  const r = await api("overview");
  if (r.ok) { D = r; lost = 0; if ($("m-lost")) $("m-lost").remove(); draw(); return; }
  if (r.status === 403) { D = null; drawn = ""; root.innerHTML = `<div class="kz-alert">${esc(r.error)}</div>`; return; }
  lost++;
  const text = r.error || "Keine Antwort vom LoxBerry. Ist das Handy im WLAN zu Hause oder über VPN verbunden?";
  if (!D) root.innerHTML = `<div class="kz-alert">${esc(text)}</div>`;
  else if (lost > 1 && !$("m-lost")) root.insertAdjacentHTML("afterbegin", `<div class="kz-alert" id="m-lost">${esc(text)} Stand von ${time(D.now)}.</div>`);
}
load();
setInterval(() => { if (!document.hidden) load(); }, 8000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
