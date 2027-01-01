/* Kennzeichenerkennung – test of the headlight flash with the phone in the car */
"use strict";

const root = document.getElementById("l-root"), $ = id => document.getElementById(id);
const LIGHTS = [["dark", "Dunkelheit", "abends, Scheinwerfer am Haus aus"], ["light", "Scheinwerfer", "abends, Scheinwerfer am Haus an"], ["day", "Tageslicht", "am Tag"]];
const nameOf = m => LIGHTS.find(x => x[0] === m)[1];
const ask = new URLSearchParams(location.search);
// PHONE: key of a phone that has no login (webfrontend/html/handy.php); it may test, but not change or delete anything
const pic = q => (PHONE ? `api.php?k=${PHONE}&` : "ajax.php?") + q;
let D = null, cam = "", car = 0, kind = "open", shown = "", run = null;      // run: the test that is open, {light, since, pressed}

function esc(s) { return String(s === undefined || s === null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
function toast(msg, bad) { const t = $("kz-toast"); t.textContent = msg; t.className = "show" + (bad ? " bad" : ""); clearTimeout(t._h); t._h = setTimeout(() => { t.className = ""; }, 5000); }
async function api(action, data) {
  try {
    const r = await fetch(PHONE ? "api.php" : "ajax.php", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(Object.assign({ action, k: PHONE }, data || {})) });
    const j = await r.json();
    if (!j.ok && j.error && action !== "get") toast(j.error, true);
    return j;
  } catch (e) { if (action !== "get") toast("Keine Antwort vom LoxBerry", true); return { ok: false }; }
}
// short tones, so that nobody has to look at the phone; the phone allows them only after a tap
let audio = null;
const loud = () => localStorage.getItem("kz-tone") !== "0";
function wake() { try { audio = audio || new (window.AudioContext || window.webkitAudioContext)(); audio.resume(); } catch (e) { audio = null; } }
function tone(list) {
  if (!audio || !loud()) return;
  let at = audio.currentTime + 0.05;
  list.forEach(([hz, s]) => {
    const o = audio.createOscillator(), g = audio.createGain();
    o.frequency.value = hz; o.connect(g); g.connect(audio.destination);
    g.gain.setValueAtTime(0.0001, at); g.gain.exponentialRampToValueAtTime(0.5, at + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, at + s);
    o.start(at); o.stop(at + s + 0.02); at += s + 0.05;
  });
}
const TONES = { ready: [[660, 0.15]], ok: [[660, 0.15], [880, 0.15], [1320, 0.35]], bad: [[330, 0.25], [220, 0.45]] };
const sleep = ms => new Promise(f => setTimeout(f, ms));
const clock = ts => new Date(ts * 1000).toLocaleTimeString("de-AT");
const day = ts => new Date(ts * 1000).toLocaleString("de-AT", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
const state = () => (((D || {}).state || {}).cameras || {})[cam] || {};
const site = () => state().flash_site || { lights: {}, spots: {} };
const cars = () => D.config.vehicles.filter(v => v.enabled !== false);
const access = () => (cars().find(v => v.id === car) || {}).access || {};
const values = v => `mindestens ${v.need} Stufen heller, dazwischen höchstens ${v.gap} % Restlicht`;
const photo = (m, text) => { const s = spots()[m]; return s && s.pic ? `<figure class="l-photo"><img data-photo alt="So soll das Auto stehen (${nameOf(m)})" src="${pic(`action=spot_image&id=${encodeURIComponent(cam)}&vehicle=${car}&kind=${kind}&light=${m}&t=${s.pic}`)}"><figcaption><small>${text}</small></figcaption></figure>` : ""; };
const hideBroken = el => el.querySelectorAll("[data-photo]").forEach(i => { i.onerror = () => i.closest("figure").remove(); });      // deleted meanwhile
const spots = () => site().spots[`${car} ${kind}`] || {};

// ------------------------------------------------------------------ start: who, where to, in which light
function start() {
  const s = site(), a = access(), list = cars();
  const row = ([m, name, how]) => {
    const x = s.lights[m] || { now: { need: 45, gap: 70 } }, same = x.best && x.best.need === x.now.need && x.best.gap === x.now.gap, sp = spots()[m];
    return `<section class="l-card"><div class="l-head"><h2>${name}</h2>${sp ? `<span class="kz-badge ok">bestanden</span>` : x.ts ? `<span class="kz-badge warn">getestet</span>` : `<span class="kz-badge grey">fehlt noch</span>`}</div>
      <p><small>${sp ? `Platz gemerkt am ${day(sp.ts)}` : x.ts ? `Letzter Versuch ${day(x.ts)}, noch nicht bestanden` : how}</small></p>
      ${photo(m, "So soll das Auto stehen")}
      <p><small>Zählt ab: ${values(x.now)}${x.own ? " (selbst eingestellt)" : ""}</small> ${same ? `<span class="kz-badge ok">empfohlen</span>` : ""}</p>
      ${x.best && !same ? `<p><small><b>Empfohlen nach deinen Tests:</b> ${values(x.best)}</small></p>` : ""}
      <div class="l-row"><button class="kz-btn" data-test="${m}">Testen</button>${PHONE ? "" : `<button class="kz-btn ghost" data-set="${m}" aria-expanded="${shown === m}">Einstellen</button>`}</div>
      <div ${shown === m ? "" : "hidden"}><p></p><label>Helligkeit (30–150)<input type="number" inputmode="numeric" min="30" max="150" data-need value="${x.now.need}"><small>Um so viel muss es heller werden. Höher: weniger Fehlauslöser.</small></label>
        <label>Restlicht in % (20–90)<input type="number" inputmode="numeric" min="20" max="90" data-gap value="${x.now.gap}"><small>So viel Licht darf zwischen zwei Lichtblitzen bleiben. Niedriger: weniger Fehlauslöser.</small></label>
        ${x.best ? `<div class="l-row"><button class="kz-btn ghost" data-best="${m}">Empfehlung eintragen</button></div>` : ""}
        <div class="l-row"><button class="kz-btn" data-save="${m}">Speichern</button>${x.own ? `<button class="kz-btn ghost" data-reset="${m}">Werte zurücksetzen</button>` : ""}</div></div></section>`;
  };
  root.innerHTML = `<div class="l-card">${D.config.cameras.length > 1 ? `<label>Kamera<select id="l-cam">${D.config.cameras.map(c => `<option value="${esc(c.id)}" ${c.id === cam ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></label>` : ""}
      <label>Fahrzeug<select id="l-car">${list.map(v => `<option value="${v.id}" ${v.id === car ? "selected" : ""}>${esc(v.name)}</option>`).join("")}</select></label>
      <div class="l-seg" role="group" aria-label="Was wird getestet"><button data-kind="open" aria-pressed="${kind === "open"}">Ankommen</button><button data-kind="close" aria-pressed="${kind === "close"}">Wegfahren</button></div>
      ${s.locked ? `<div class="kz-alert">Lichthupe gesperrt bis ${clock(s.locked)}: zu viele Lichter vor der Kamera. Testen kannst du trotzdem.</div>` : ""}
      <p><small>${kind === "open" ? "Lichthupe öffnet das Tor." : "Lichthupe schließt das Tor."} Beim Test wird nie ein Signal ans Tor gesendet.</small></p>
      ${!a.flash ? `<div class="kz-alert">Bei diesem Fahrzeug ist die Lichthupe ausgeschaltet. Schalte sie zuerst im Plugin ein (Reiter Fahrzeuge).</div>` : a[kind === "open" ? "output" : "close"] ? "" : `<p><small>Im Alltag ist das Signal für „${kind === "open" ? "Tor auf" : "Tor zu"}“ bei diesem Fahrzeug noch ausgeschaltet.</small></p>`}</div>
    ${LIGHTS.map(row).join("")}
    ${Object.keys(spots()).length && !PHONE ? `<div class="l-row"><button class="kz-btn ghost" id="l-forget">Gemerkten Platz löschen</button></div>` : ""}
    ${PHONE ? "<p><small>Werte ändern und den gemerkten Platz löschen kannst du nur im Plugin.</small></p>" : `<p><small><a href="index.php?tab=help#h-flash">Hilfe zur Lichthupe</a></small></p>`}`;
  hideBroken(root);
  const card = b => b.closest(".l-card"), again = async () => { await sleep(2500); await load(); if (!run) start(); };
  if ($("l-cam")) $("l-cam").onchange = e => { cam = e.target.value; start(); };
  $("l-car").onchange = e => { car = Number(e.target.value); start(); };
  root.querySelectorAll("[data-kind]").forEach(b => { b.onclick = () => { kind = b.dataset.kind; start(); }; });
  root.querySelectorAll("[data-set]").forEach(b => { b.onclick = () => { shown = shown === b.dataset.set ? "" : b.dataset.set; start(); }; });
  root.querySelectorAll("[data-best]").forEach(b => { b.onclick = () => { const v = s.lights[b.dataset.best].best; card(b).querySelector("[data-need]").value = v.need; card(b).querySelector("[data-gap]").value = v.gap; }; });
  const save = (b, v) => async () => { b.disabled = true; const r = await api("flash_own", Object.assign({ id: cam }, v())); if (r.ok) { toast("Gespeichert"); shown = ""; await again(); } else b.disabled = false; };
  root.querySelectorAll("[data-save]").forEach(b => { b.onclick = save(b, () => ({ mode: b.dataset.save, need: card(b).querySelector("[data-need]").value, gap: card(b).querySelector("[data-gap]").value })); });
  root.querySelectorAll("[data-reset]").forEach(b => { b.onclick = save(b, () => ({ mode: b.dataset.reset })); });
  root.querySelectorAll("[data-test]").forEach(b => { b.disabled = !a.flash; b.onclick = () => test(b.dataset.test); });
  if ($("l-forget")) $("l-forget").onclick = async () => { if (confirm("Gemerkten Platz und Fotos für dieses Fahrzeug löschen?" + (access().spot ? " Im Alltag zählt die Lichthupe bei diesem Fahrzeug nur am gemerkten Platz. Bis zum nächsten bestandenen Test geht dann kein Signal ans Tor." : "")) && (await api("flash_forget", { id: cam, vehicle: car, kind })).ok) await again(); };
}

// ------------------------------------------------------------------ the test itself
function goal(light) { const s = spots(); return s[light] || Object.values(s).sort((a, b) => b.ts - a.ts)[0] || null; }
function marks(f, light) {
  const plate = (p, c) => p ? `<rect class="${c}" x="${1600 * (p[0] - p[2] * 0.7)}" y="${900 * p[1] - 1600 * p[2] * 0.22}" width="${1600 * p[2] * 1.4}" height="${1600 * p[2] * 0.44}" rx="6"/>` : "";
  const lamp = (p, c) => p ? `<circle class="${c}" cx="${1600 * p[0]}" cy="${900 * p[1]}" r="55"/>` : "";
  const g = goal(light), t = (f.tries || []).slice(-1)[0];
  return (g ? plate(g.plate, "goal") + lamp(g.pos, "goal") : "") + plate((f.plate || {}).at, "mine") + (t ? lamp(t.pos, "hit") : "");
}
function checks(t, f) {
  const li = (ok, text, tip) => `<li class="${ok === null ? "open" : ok ? "yes" : "no"}"><b>${ok === null ? "…" : ok ? "✓" : "✗"}</b><span>${text}${!ok && tip ? `<br><small>${tip}</small>` : ""}</span></li>`;
  const mode = access().mode, without = ["one", "plate"].includes(mode) && kind === "open";
  const proofs = (t ? t.proofs : []) || [];
  return `<ul class="l-list">
    ${li(t ? t.bright : null, t ? `Licht gesehen: ${t.rise} Stufen heller` : "Licht gesehen", t ? `Nötig sind ${t.limit.need}. Stell dich so, dass die Scheinwerfer mehr zur Kamera zeigen, oder fahr näher.` : "")}
    ${li(t ? t.short : null, t ? `Dazwischen dunkel: ${Math.round(100 * t.dark)} % Restlicht` : "Dazwischen dunkel", t ? `Höchstens ${t.limit.gap} % sind erlaubt. Lass zwischen den beiden Blitzen kurz ganz los.` : "")}
    ${li(t ? t.place : null, "Licht kommt von deinem Auto", t ? (t.garage ? "Du stehst noch in der Garage. Fahr zuerst ganz hinaus." : t.road && kind === "open" ? "Das Licht war auf der Straße. Fahr ganz auf dein Grundstück." : "An dieser Stelle war noch kein Auto zu sehen. Tippe auf „Kennzeichen neu lesen“ und versuche es noch einmal.") : "")}
    ${li(f.plate ? true : t && !without ? false : null, `Kennzeichen gelesen${f.plate ? ` um ${clock(f.plate.ts)}` : ""}`, without ? "Bei deiner Freigabe geht es auch ohne, wenn ein Nachweis neu dazugekommen ist." : "Warte mit Abblendlicht ein paar Sekunden oder dreh das Auto etwas zur Kamera.")}
    ${li(t ? t.allowed : null, "Freigabe", t ? (proofs.filter(p => !p.ok).map(p => `${esc(p.name)}: ${esc(p.why || "nicht da")}`).join("<br>") || (t.plate ? "" : "Ohne Kennzeichen zählt ein Nachweis nur in den 5 Minuten, nachdem er dazugekommen ist.")) : "")}</ul>`;
}
function say(f, light) {
  const t = (f.tries || []).slice(-1)[0], s = site();
  if (f.error) return ["bad", esc(f.error), ""];
  if (!f.running) return ["", "Test beendet", f.fps && f.fps < 8 ? `Der Videostrom liefert nur ${esc(f.fps)} Bilder je Sekunde. Stelle in der Kamera mindestens 10 ein.` : ""];
  if (!f.ready) return ["", "Verbinde mit der Kamera …", "Du kannst schon hinfahren."];
  if (run.pressed && Date.now() - run.pressed > 7000 && !(t && t.ts * 1000 + run.shift > run.pressed - 8000)) return ["bad", "Keine Lichthupe gesehen", "Zweimal kurz aufblenden, dazwischen ganz loslassen, danach zwei Sekunden warten. Die Kamera muss das Licht sehen."];
  if (run.pressed && Date.now() - run.pressed <= 7000 && !(t && t.ts * 1000 + run.shift > run.pressed - 8000)) return ["", "Prüfe …", ""];
  if (t && t.ok) return ["ok", "Passt. Genau so stehen bleiben", `Der Platz ist für ${nameOf(t.light)} gemerkt.${t.light !== light ? ` Die Kamera zeigt gerade ${nameOf(t.light)}, nicht ${nameOf(light)}.` : ""}`];
  if (t) return ["bad", "Noch nicht", "Sieh dir die Punkte mit ✗ an und blende noch einmal auf."];
  const g = goal(light), at = (f.plate || {}).at;
  if (g && g.plate && at) {
    const d = Math.hypot(at[0] - g.plate[0], (at[1] - g.plate[1]) * 0.5625);
    return d <= 0.05 ? ["ok", "Du stehst richtig. Jetzt aufblenden", ""] : ["", "Noch nicht am gemerkten Platz", "Das Kennzeichen soll im blauen Rahmen liegen. Aufblenden kannst du trotzdem."];
  }
  return ["", "Jetzt zweimal kurz aufblenden", light === "day" && s.sky === "light" ? "Draußen ist es schon dunkel. Das Ergebnis zählt dann nicht für Tageslicht." : light !== "day" && s.sky === "day" ? "Draußen ist es noch hell. Das Ergebnis zählt dann für Tageslicht." : g ? "Der blaue Rahmen zeigt den gemerkten Platz." : ""];
}
async function test(light) {
  wake();
  const r = await api("flash_site", { id: cam, vehicle: car, kind });
  if (!r.ok) return;
  const me = run = { light, since: D.now, pressed: 0, shift: 0, told: "" };
  root.innerHTML = `<div class="l-card"><div class="l-head"><h2>${nameOf(light)}, ${kind === "open" ? "Ankommen" : "Wegfahren"}</h2><span id="l-left" class="kz-badge grey"></span></div>
      <p><small>Stell dich hin, leg das Handy weg und blende auf. Während des Tests geht kein Signal ans Tor.</small></p>
      <div class="l-pic"><img id="l-img" alt="" hidden><svg id="l-svg" viewBox="0 0 1600 900" preserveAspectRatio="none" aria-hidden="true"></svg></div>
      <div class="l-key"><span><i style="color:#4fb0ff"></i>gemerkter Platz</span><span><i style="color:#7ed321"></i>dein Kennzeichen</span><span><i style="color:#e0b400"></i>Lichthupe</span></div>
      <div role="status"><p id="l-say" class="l-say"></p><p id="l-tip"></p></div><div id="l-checks"></div><div id="l-photo"></div>
      <label class="l-tone"><input type="checkbox" id="l-tone" ${loud() ? "checked" : ""}> Ton: hoch heißt „Passt“, tief heißt „Noch nicht“</label>
      <button class="kz-btn l-go" id="l-done">Ich habe aufgeblendet</button>
      <div class="l-row"><button class="kz-btn ghost" id="l-plate">Kennzeichen neu lesen</button><button class="kz-btn ghost" id="l-stop">Beenden</button></div>
      <button class="kz-btn l-go" id="l-again" hidden>Noch einmal testen</button></div>`;
  $("l-tone").onchange = e => { localStorage.setItem("kz-tone", e.target.checked ? "1" : "0"); wake(); tone(TONES.ok); };
  $("l-done").onclick = () => { me.pressed = Date.now(); };
  $("l-plate").onclick = async () => { if ((await api("trigger", { id: cam })).ok) toast("Kennzeichen wird gelesen"); };
  $("l-again").onclick = () => test(light);
  $("l-stop").onclick = async () => { run = null; await api("flash_stop", { id: cam }); await sleep(1500); await load(); start(); };
  const img = $("l-img");
  img.onload = () => { img.hidden = false; };
  let lock = null;
  try { lock = await navigator.wakeLock.request("screen"); } catch (e) { /* only with https, the phone may switch its screen off */ }
  $("l-say").textContent = "Startet …";
  for (let i = 0; run === me; i++) {
    await sleep(1200);
    await load();
    if (run !== me) break;
    const f = state().flash || {};
    if (!f.site || f.ts < me.since - 1 || f.site.vehicle !== car) { if (i > 10) { $("l-say").textContent = "Der Dienst antwortet nicht"; $("l-again").hidden = false; break; } continue; }
    me.shift = Date.now() - D.now * 1000;                    // the clock of the phone may differ
    const [cls, head, tip] = say(f, light), last = (f.tries || []).slice(-1)[0];
    // one tone for each result; a try becomes right a little later when the plate is read only then
    const none = head === "Keine Lichthupe gesehen", now = none ? `none ${me.pressed}` : last ? `${last.ts} ${last.ok}` : f.ready ? "ready" : "";
    if (now && now !== me.told && f.running) { tone(TONES[none ? "bad" : last ? (last.ok ? "ok" : "bad") : "ready"]); me.told = now; }
    $("l-say").className = "l-say " + cls; $("l-say").innerHTML = head; $("l-tip").innerHTML = tip;
    $("l-checks").innerHTML = checks((f.tries || []).slice(-1)[0], f);
    const won = (f.tries || []).slice(-1)[0], m = won && won.ok ? won.light : light, sp = spots()[m], key = sp && sp.pic ? m + sp.pic : "";
    if ($("l-photo").dataset.key !== key) { $("l-photo").dataset.key = key; $("l-photo").innerHTML = photo(m, won && won.ok ? "Foto gespeichert: So soll das Auto stehen" : "So ist das Auto beim letzten bestandenen Test gestanden"); hideBroken($("l-photo")); }
    $("l-svg").innerHTML = marks(f, light);
    $("l-left").textContent = f.running ? `noch ${Math.max(0, f.until - D.now)} s` : "beendet";
    if (f.running) img.src = pic(`action=image&kind=live&id=${encodeURIComponent(cam)}&t=${Date.now()}`);
    else { $("l-again").hidden = false; $("l-done").hidden = true; break; }
  }
  if (lock) lock.release().catch(() => {});
}

// ------------------------------------------------------------------
async function load() { const r = await api("get"); if (r.ok) D = r; return r; }
(async () => {
  const r = await load();
  if (!D) { root.innerHTML = `<div class="kz-alert">${esc(r.error || "Keine Antwort vom LoxBerry")}</div>`; return; }
  if (!D.config.cameras.length || !cars().length) { root.innerHTML = `<div class="kz-alert">Zuerst im Plugin eine Kamera und ein Fahrzeug einrichten.</div>`; return; }
  if (!D.running) { root.innerHTML = `<div class="kz-alert">Der Dienst läuft nicht. Starte ihn im Plugin.</div>`; return; }
  cam = D.config.cameras[0].id;
  car = (cars().find(v => v.id === Number(ask.get("car"))) || cars().find(v => (v.access || {}).flash) || cars()[0]).id;
  start();
})();
