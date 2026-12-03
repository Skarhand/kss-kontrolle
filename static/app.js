"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const state = { config: null, maschinen: [], kss: [], fachkraefte: [], zusaetze: [], optik: null };

const STERNE_TEXT = ["ganz schlecht", "schlecht", "mäßig", "ordentlich", "gut", "super gut"];

// ---------- Hilfsfunktionen ----------

const AUTH_PFADE = ["me", "login", "login-code", "erst-passwort", "passwort-vergessen", "passwort-reset"];

async function api(pfad, opts = {}) {
  const init = { method: opts.method || "GET", headers: { "X-KSS": "1" } };
  if (opts.json !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(opts.json);
  } else if (opts.body !== undefined) {
    init.headers["Content-Type"] = "text/csv";
    init.body = opts.body;
  }
  const res = await fetch("/api/" + pfad, init);
  const data = await res.json().catch(() => ({}));
  if (res.ok) state.letzteAktivitaet = Date.now();
  if (res.status === 401 && !AUTH_PFADE.includes(pfad)) zeigeLogin("login", {}, data.fehler);
  if (res.status === 403 && data.zwei_faktor_einrichten && !$("#dlg-2fa").open) zeigeZweiFaktor(true);
  if (!res.ok) {
    const err = new Error(data.fehler || `Fehler ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

function zahl(s) {
  if (s === null || s === undefined || String(s).trim() === "") return null;
  const n = Number(String(s).trim().replace(",", "."));
  return Number.isFinite(n) ? n : NaN;
}

const fmt = (n, stellen = 2) =>
  n === null || n === undefined ? "–" : Number(n).toLocaleString("de-DE", { maximumFractionDigits: stellen });

const datumDE = (iso) => (iso ? iso.split("-").reverse().join(".") : "");

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function heute() {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 10);
}

let toastTimer;
function toast(text, art = "ok") {
  const t = $("#toast");
  t.textContent = text;
  t.dataset.art = art;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), 3500);
}

function sterne(n) {
  if (n === null || n === undefined) return "–";
  return `<span class="mini-stars" title="${n} von 5 – ${STERNE_TEXT[n]}">${"★".repeat(n)}<span>${"★".repeat(5 - n)}</span></span>`;
}

function maschinenLabel(m) {
  return `${m.arbeitsplatz} – ${m.name}`;
}

// Deutsche Handynummer → internationales Format für wa.me (ohne +)
function waNummer(handy) {
  let n = String(handy || "").replace(/[^\d+]/g, "");
  if (n.startsWith("+")) n = n.slice(1);
  else if (n.startsWith("00")) n = n.slice(2);
  else if (n.startsWith("0")) n = "49" + n.slice(1);
  return n;
}

// ---------- Navigation ----------

function zeigeView(name) {
  if (name === "admin" && !state.ich?.admin) name = "messung";
  if (name === "routine" && !state.ich?.routine) name = "messung";
  // Wer die Rundgang-Messung verlässt (anderer Reiter), bekommt danach wieder das normale Formular
  if (name !== "messung" && state.rundgangMessung) verlasseRundgangMessung();
  if (name === "routine") ladeRundgang();
  $$(".tabs [role=tab]").forEach((b) => b.setAttribute("aria-selected", b.dataset.view === name));
  $$(".view").forEach((v) => (v.hidden = v.id !== "view-" + name));
  if (name === "verlauf") {
    ladeMessungen();
    if (state.ich?.berichte) {
      zeigeBerichte();
      ladePruefstatus();
      ladeFreigaben();
    }
  }
  history.replaceState(null, "", "#" + name);
}

$$(".tabs [role=tab]").forEach((b) => b.addEventListener("click", () => zeigeView(b.dataset.view)));

// ---------- Admin-Menü: Gruppe (oben) und Untermenü ----------

state.adminUnter = {}; // zuletzt gewähltes Untermenü je Gruppe

function zeigeAdminGruppe(gruppe) {
  $$("#admin-menue button").forEach((b) => b.setAttribute("aria-selected", b.dataset.gruppe === gruppe));
  const unter = $$("#admin-untermenue button").filter((b) => b.dataset.gruppe === gruppe);
  $$("#admin-untermenue button").forEach((b) => (b.hidden = b.dataset.gruppe !== gruppe));
  $("#admin-untermenue").hidden = unter.length < 2;
  zeigeAdminBereich(state.adminUnter[gruppe] || unter[0]);
}

function zeigeAdminBereich(b) {
  state.adminUnter[b.dataset.gruppe] = b;
  $$("#admin-untermenue button").forEach((x) => x.setAttribute("aria-selected", x === b));
  const bereiche = b.dataset.admin.split(" ");
  $$(".admin-pane").forEach((p) => (p.hidden = !bereiche.includes(p.dataset.pane)));
  if (b.dataset.abschnitt) {
    $$("#form-einstellungen [data-abschnitt]").forEach((el) => (el.hidden = el.dataset.abschnitt !== b.dataset.abschnitt));
    $("#einstellungen-titel").textContent = b.textContent;
  }
  if (bereiche.includes("einstellungen")) ladeEinstellungen();
  if (bereiche.includes("bemerkungen")) zeigeBemerkungenAdmin();
  if (bereiche.includes("etiketten")) zeigeEtiketten();
  if (bereiche.includes("protokoll")) ladeProtokoll();
}

$$("#admin-menue button").forEach((b) => b.addEventListener("click", () => zeigeAdminGruppe(b.dataset.gruppe)));
$$("#admin-untermenue button").forEach((b) => b.addEventListener("click", () => zeigeAdminBereich(b)));
zeigeAdminGruppe("stammdaten");

// ---------- Stammdaten laden ----------

async function ladeStammdaten() {
  const [maschinen, kss, fachkraefte, zusaetze, benutzer, sichtbar, messmittel] = await Promise.all([
    api("maschinen"), api("kss"), api("fachkraefte"), api("zusaetze"), state.ich?.admin ? api("benutzer") : [],
    api("sichtbar"), api("messmittel"),
  ]);
  const personen = state.ich?.admin ? await api("personen") : [];
  Object.assign(state, { maschinen, kss, fachkraefte, zusaetze, benutzer, personen, messmittel,
    sichtbar: sichtbar.maschinen });
  renderMessmittelAuswahl();
  // Eigene Verknüpfung aktuell halten, falls ein Admin sie gerade geändert hat
  const ichNeu = benutzer.find((b) => b.id === state.ich?.id);
  if (ichNeu) state.ich = { ...state.ich, ...ichNeu };
  fuelleMessungsAuswahl();
  renderAdmin();
}

function fuelleMessungsAuswahl() {
  const form = $("#form-messung");
  const selM = form.maschine_id;
  const alt = selM.value;
  selM.innerHTML =
    `<option value="">${state.maschinen.length ? "Bitte wählen …" : "Zuerst im Admin eine Maschine anlegen"}</option>` +
    state.maschinen
      .filter((m) => !m.ausser_betrieb || String(m.id) === alt)
      .map((m) => `<option value="${m.id}">${esc(maschinenLabel(m))}</option>`).join("");
  selM.value = alt;

  const selF = form.fachkraft;
  const altF = selF.value;
  selF.innerHTML =
    `<option value="">Bitte wählen …</option>` +
    waehlbareFachkraefte().map((f) => `<option>${esc(f.name)}</option>`).join("");
  selF.value = altF || fachkraftVon(state.ich) || "";

  const selZ = form.zusatz_id;
  const altZ = selZ.value;
  selZ.innerHTML =
    `<option value="">Kein Zusatz</option>` +
    state.zusaetze.map((z) => `<option value="${z.id}">${esc(z.name)}${z.hersteller ? ` (${esc(z.hersteller)})` : ""}</option>`).join("");
  selZ.value = altZ;
  zeigeZusatzMenge();

  const filter = $("#filter-maschine");
  const altFilter = filter.value;
  filter.innerHTML =
    `<option value="">${state.sichtbar ? "Meine Maschinen" : "Alle Maschinen"}</option>` +
    sichtbareMaschinen().map((m) => `<option value="${m.id}">${esc(maschinenLabel(m))}</option>`).join("");
  filter.value = sichtbareMaschinen().some((m) => String(m.id) === altFilter) ? altFilter : "";

  zeigeMaschinenInfo();
}

// ---------- Neue Messung ----------

// Mengenfeld nur zeigen, wenn ein Zusatz gewählt ist; Einheit aus den Stammdaten
function zeigeZusatzMenge() {
  const z = state.zusaetze.find((x) => x.id === Number($("#zusatz-auswahl").value));
  $("#zusatz-menge-feld").hidden = !z;
  $("#zusatz-einheit").textContent = z ? `(in ${z.einheit})` : "";
  if (!z) $("#form-messung").zusatz_menge.value = "";
}
$("#zusatz-auswahl").addEventListener("change", zeigeZusatzMenge);

// Versteckte Personen nicht anbieten – außer dem eigenen Eintrag (damit man selbst messen kann)
function waehlbareFachkraefte() {
  return state.fachkraefte.filter((f) => !f.versteckt || f.id === state.ich?.fachkraft_id);
}

// Name der Fachkraft, die mit einem Benutzer verknüpft ist (Vorauswahl „Ausführende Fachkraft“)
function fachkraftVon(b) {
  return state.fachkraefte.find((f) => f.id === b?.fachkraft_id)?.name || "";
}

// Unter „Messungen“: Admins alle Maschinen, sonst nur die per QR-Etikett oder Messung freigeschalteten (bis zum Abmelden)
function sichtbareMaschinen() {
  return state.sichtbar ? state.maschinen.filter((m) => state.sichtbar.includes(m.id)) : state.maschinen;
}

async function aktualisiereSichtbar() {
  state.sichtbar = (await api("sichtbar")).maschinen;
  fuelleMessungsAuswahl();
}

function aktuelleMaschine() {
  const id = Number($("#form-messung").maschine_id.value);
  return state.maschinen.find((m) => m.id === id);
}

function zeigeMaschinenInfo() {
  const m = aktuelleMaschine();
  const box = $("#maschine-info");
  if (!m) {
    box.hidden = true;
    berechne();
    return;
  }
  const kss = m.kss_name ? `${esc(m.kss_hersteller || "")} ${esc(m.kss_name)} · Refraktometerwert ${fmt(m.refraktometer_faktor, 3)}` : `<b class="warn-text">Kein KSS zugeordnet</b>`;
  const blaetter = state.kss.find((k) => k.id === m.kss_id)?.datenblaetter || [];
  box.innerHTML = `
    <span><small>Hersteller</small>${esc(m.hersteller || "–")}</span>
    <span><small>Tank</small>${m.tank_liter ? fmt(m.tank_liter, 0) + " l" : "–"}</span>
    <span><small>KSS</small>${kss}</span>
    <span><small>Zuständig</small>${esc(m.fachkraft_name || "–")}</span>
    ${m.kss_konz_min != null || m.kss_ph_min != null ? `<span><small>Sollwerte laut Datenblatt</small>${esc(sollText({
      konz_min: m.kss_konz_min, konz_max: m.kss_konz_max, ph_min: m.kss_ph_min, ph_max: m.kss_ph_max }))}</span>` : ""}
    ${blaetter.length ? `<span class="datenblatt-links"><small>Datenblätter</small>${blaetter.map(datenblattLink).join("")}</span>` : ""}`;
  box.hidden = false;
  berechne();
}

// Ampel für die errechnete Konzentration, Grenzen vom Server (KONZ_AMPEL)
function ampel(konz, a = state.config?.konz_ampel) {
  if (konz === null || konz === undefined || Number.isNaN(konz) || !a) return "keine";
  if (konz < a.rot_unter || konz >= a.rot_ab) return "rot";
  if (konz < a.gelb_unter || konz > a.gruen_bis) return "gelb";
  return "gruen";
}

// Grenzen der gewählten Maschine: Sollwerte ihres KSS, sonst die allgemeinen (wie grenzen_fuer im Server)
function aktuelleGrenzen() {
  const c = state.config;
  const m = aktuelleMaschine();
  const soll = m && m.kss_konz_min != null && m.kss_konz_max != null;
  return {
    ph_min: m?.kss_ph_min ?? c.ph_min,
    ph_max: m?.kss_ph_max ?? c.ph_max,
    ampel: soll
      ? { rot_unter: Math.max(0, Math.round((m.kss_konz_min - 1.5) * 100) / 100), gelb_unter: m.kss_konz_min,
          gruen_bis: m.kss_konz_max, rot_ab: Math.round((m.kss_konz_max + 1) * 100) / 100 }
      : c.konz_ampel,
  };
}

function sollText(k) {
  const t = [];
  if (k.konz_min != null) t.push(`Konz. ${fmt(k.konz_min)}–${fmt(k.konz_max)} %`);
  if (k.ph_min != null) t.push(`pH ${fmt(k.ph_min)}–${fmt(k.ph_max)}`);
  return t.join(" · ");
}

function berechne() {
  const form = $("#form-messung");
  const m = aktuelleMaschine();
  const brix = zahl(form.brix.value);
  const out = $("#konz-errechnet");
  const formel = $("#konz-formel");
  const box = out.closest(".computed");
  box.classList.remove("ampel-rot", "ampel-gelb", "ampel-gruen");
  if (m && m.refraktometer_faktor && brix !== null && !Number.isNaN(brix)) {
    out.textContent = fmt(brix * m.refraktometer_faktor) + " %";
    box.classList.add("ampel-" + ampel(Math.round(brix * m.refraktometer_faktor * 100) / 100, aktuelleGrenzen().ampel));
    formel.textContent = `${fmt(brix)} × ${fmt(m.refraktometer_faktor, 3)}`;
  } else {
    out.textContent = "–";
    formel.textContent = m && !m.refraktometer_faktor ? "Maschine ohne KSS / Refraktometerwert" : "Messwert × Refraktometerwert";
  }
  pruefeGrenzwerte();
}

function setHint(name, text, art) {
  const el = $(`[data-hint="${name}"]`);
  el.textContent = text;
  el.dataset.art = art || "";
  const input = $("#form-messung")[name];
  input.classList.toggle("is-warn", art === "warn");
  input.classList.toggle("is-ok", art === "ok");
}

function pruefeGrenzwerte() {
  const c = state.config;
  if (!c) return;
  const form = $("#form-messung");
  const nitrit = zahl(form.nitrit.value);
  if (nitrit === null) setHint("nitrit", `Warnung ab ${fmt(c.nitrit_grenze)} mg/l`);
  else if (Number.isNaN(nitrit)) setHint("nitrit", "Keine gültige Zahl", "warn");
  else if (nitrit >= c.nitrit_grenze) setHint("nitrit", `⚠ Grenzwert ${fmt(c.nitrit_grenze)} mg/l erreicht`, "warn");
  else setHint("nitrit", "In Ordnung", "ok");

  const g = aktuelleGrenzen();
  const ph = zahl(form.ph.value);
  if (ph === null) setHint("ph", `Gut zwischen ${fmt(g.ph_min)} und ${fmt(g.ph_max)}`);
  else if (Number.isNaN(ph)) setHint("ph", "Keine gültige Zahl", "warn");
  else if (ph < g.ph_min) setHint("ph", `⚠ Zu niedrig (unter ${fmt(g.ph_min)})`, "warn");
  else if (ph > g.ph_max) setHint("ph", `⚠ Zu hoch (über ${fmt(g.ph_max)})`, "warn");
  else setHint("ph", "Gut", "ok");

}

function renderSterne() {
  const box = $("#stars");
  box.innerHTML = "";
  for (let i = 0; i <= 5; i++) {
    const b = document.createElement("button");
    b.type = "button";
    b.setAttribute("role", "radio");
    b.setAttribute("aria-checked", state.optik === i);
    b.setAttribute("aria-label", `${i} Sterne – ${STERNE_TEXT[i]}`);
    b.className = i === 0 ? "star zero" : "star";
    if (i > 0 && state.optik !== null && i <= state.optik) b.classList.add("on");
    if (i === 0 && state.optik === 0) b.classList.add("on");
    b.textContent = i === 0 ? "0" : "★";
    b.addEventListener("click", () => {
      state.optik = i;
      renderSterne();
    });
    box.appendChild(b);
  }
  $("#stars-text").textContent =
    state.optik === null ? "Bitte bewerten (0 = ganz schlecht, 5 = super gut)" : `${state.optik} von 5 – ${STERNE_TEXT[state.optik]}`;
}

// ---------- Messmittel bei „Neue Messung“ ----------

const MESSMITTEL_SPEICHER = "kss-messmittel";

function gemerkteMessmittel() {
  try {
    return JSON.parse(localStorage.getItem(MESSMITTEL_SPEICHER) || "[]");
  } catch {
    return [];
  }
}

function merkeMessmittel() {
  try {
    localStorage.setItem(MESSMITTEL_SPEICHER, JSON.stringify($$("#messmittel-auswahl input:checked").map((i) => Number(i.value))));
  } catch {
    /* privater Modus: dann eben nicht merken */
  }
}

function renderMessmittelAuswahl() {
  const aktiv = (state.messmittel || []).filter((m) => !m.ausser_betrieb);
  $("#messmittel-feld").hidden = !aktiv.length;
  const gemerkt = gemerkteMessmittel();
  $("#messmittel-auswahl").innerHTML = aktiv
    .map((m) => `<label class="${m.status === "faellig" ? "mm-faellig" : ""}" title="${esc(`${m.art} – ${m.status_text}`)}">
      <input type="checkbox" name="messmittel" value="${m.id}" ${gemerkt.includes(m.id) ? "checked" : ""}>
      <span>${m.status === "faellig" ? "⚠ " : ""}${esc(m.bezeichnung)} <small>${esc(m.art)}</small></span></label>`)
    .join("");
  zeigeMessmittelHinweis();
}

function zeigeMessmittelHinweis() {
  const ids = $$("#messmittel-auswahl input:checked").map((i) => Number(i.value));
  const faellig = (state.messmittel || []).filter((m) => ids.includes(m.id) && m.status === "faellig");
  $("#messmittel-hinweis").textContent = faellig.length
    ? `⚠ ${faellig.map((m) => `${m.bezeichnung}: ${m.status_text}`).join("; ")} – die Messung gilt dann als Abweichung.`
    : "";
}

$("#messmittel-auswahl").addEventListener("change", () => {
  zeigeMessmittelHinweis();
  merkeMessmittel();
});

function renderSicht() {
  $("#sicht").innerHTML = state.config.sicht_merkmale
    .map((s) => `<label><input type="checkbox" name="sicht" value="${esc(s)}"><span>${esc(s)}</span></label>`)
    .join("");
}

// Ansetz-/Nachfüllwasser nur bei Gründen mit frischem Wasser; beim Neuansatz ist Nitrat Pflicht (TRGS 611)
function zeigeAnsetzwasser() {
  const form = $("#form-messung");
  const grund = form.querySelector("input[name=grund]:checked")?.value;
  const an = state.config.gruende_wasser.includes(grund);
  $("#ansetzwasser").hidden = !an;
  if (!an) {
    form.wasser_nitrit.value = "";
  }
  pruefeGrenzwerte();
}

$("#gruende").addEventListener("change", zeigeAnsetzwasser);

function renderGruende() {
  $("#gruende").innerHTML = state.config.gruende
    .map(
      (g, i) =>
        `<label><input type="radio" name="grund" value="${esc(g)}"><span>${esc(g)}</span></label>`
    )
    .join("");
}

// Standardbemerkungen: eigener Dialog mit Häkchen statt Auswahlliste. Die native Liste schließt
// sich auf Android nicht zuverlässig und kann nicht zeigen, was schon übernommen ist.
function bemerkungsZeilen() {
  return $("#form-messung").bemerkung.value.split("\n").map((z) => z.trim()).filter(Boolean);
}

function renderBemerkungen() {
  const n = bemerkungsZeilen().filter((z) => state.config.bemerkungen.includes(z)).length;
  $("#bemerkungen-status").textContent = n ? `${n} ausgewählt` : "Auswählen …";
}

$("#btn-bemerkungen").addEventListener("click", () => {
  const gewaehlt = bemerkungsZeilen();
  $("#bemerkungen-liste").innerHTML = state.config.bemerkungen
    .map((b) => `<label class="check"><input type="checkbox" value="${esc(b)}" ${gewaehlt.includes(b) ? "checked" : ""}>
      <span>${esc(b)}</span></label>`)
    .join("");
  $("#dlg-bemerkungen").showModal();
});

// Übernehmen: angehakte Standardbemerkungen in Listenreihenfolge, eigener Text bleibt dahinter erhalten
$("#form-bemerkung-auswahl").addEventListener("submit", () => {
  const angehakt = $$("#bemerkungen-liste input:checked").map((i) => i.value);
  const eigene = bemerkungsZeilen().filter((z) => !state.config.bemerkungen.includes(z));
  const zeilen = [...angehakt, ...eigene];
  const feld = $("#form-messung").bemerkung;
  feld.value = zeilen.join("\n");
  feld.rows = Math.max(2, zeilen.length);
  renderBemerkungen();
});

$("#form-messung").bemerkung.addEventListener("input", renderBemerkungen);

function resetMessung() {
  const form = $("#form-messung");
  form.reset();
  form.datum.value = heute();
  form.bemerkung.rows = 2;
  form.fachkraft.value = fachkraftVon(state.ich);
  zeigeZusatzMenge();
  if (state.config) renderBemerkungen();
  state.optik = null;
  renderSterne();
  if (state.config) zeigeAnsetzwasser();
  if (state.messmittel) renderMessmittelAuswahl();
  $("#messung-fehler").hidden = true;
  zeigeMaschinenInfo();
}

$("#form-messung").addEventListener("input", (e) => {
  if (["brix", "nitrit", "ph"].includes(e.target.name)) berechne();
});

$("#form-messung").maschine_id.addEventListener("change", () => {
  const form = $("#form-messung");
  const m = aktuelleMaschine();
  // Zuständige Fachkraft vorschlagen, wenn noch niemand gewählt ist
  if (m && m.fachkraft_name && !form.fachkraft.value) form.fachkraft.value = m.fachkraft_name;
  zeigeMaschinenInfo();
});

$("#btn-reset").addEventListener("click", resetMessung);

// ---------- Routine-Rundgang ----------

async function ladeRundgang() {
  const box = $("#rundgang-inhalt");
  try {
    const d = await api("rundgang");
    state.rundgang = d.aktiv;
    state.rundgaengeLetzte = d.letzte;
    renderRundgang();
  } catch (err) {
    box.textContent = err.message;
  }
}

const RUNDGANG_STATUS = { offen: ["chip-grau", "offen"], gemessen: ["chip-gruen", "gemessen"], ausgelassen: ["chip-gelb", "ausgelassen"] };

function renderRundgang() {
  const box = $("#rundgang-inhalt");
  box.classList.remove("muted", "small");
  const rg = state.rundgang;
  const letzte = state.rundgaengeLetzte || [];
  const historie = letzte.length
    ? `<h3>Letzte Rundgänge</h3><ul class="status-liste">${letzte.map((r) => `<li>${statusChip(r.status === "abgeschlossen" ? "ok" : "aus",
        "")} <span>${datumZeit(r.gestartet)} (${esc(r.gestartet_von)}) – ${r.gemessen} gemessen${r.ausgelassen ? `, ${r.ausgelassen} ausgelassen` : ""}
        ${r.status === "abgebrochen" ? " – <b>abgebrochen</b>" : ""}${r.mail_status ? `<br><small class="muted">${esc(r.mail_status)}</small>` : ""}</span></li>`).join("")}</ul>`
    : "";
  if (!rg) {
    const aktiv = state.maschinen.filter((m) => !m.ausser_betrieb).length;
    box.innerHTML = `<p>Beim Rundgang wird jede Maschine in Betrieb (${aktiv}) einmal gemessen oder mit Grund ausgelassen.
        Die Messungen zählen als „Wöchentliche Routinemessung“. Nach dem Abschluss bekommt der Verwalter die
        Jahreshistorie jeder Maschine als PDF, Meister und Verwalter eine Auswertung mit Auffälligkeiten.</p>
      <div class="actions"><button class="primary" id="btn-rundgang-start">Rundgang starten</button></div>${historie}`;
    return;
  }
  const erledigt = rg.gemessen + rg.ausgelassen;
  const prozent = Math.round((100 * erledigt) / rg.gesamt);
  box.innerHTML = `
    <p><b>Gestartet ${datumZeit(rg.gestartet)}</b> von ${esc(rg.gestartet_von)} ·
      <b>${erledigt} von ${rg.gesamt}</b> erledigt (${rg.gemessen} gemessen${rg.ausgelassen ? `, ${rg.ausgelassen} ausgelassen` : ""})</p>
    <div class="fortschritt" role="progressbar" aria-valuenow="${prozent}" aria-valuemin="0" aria-valuemax="100">
      <span style="width:${prozent}%"></span></div>
    <ul class="rundgang-liste">${rg.maschinen.map((z) => {
      const s = RUNDGANG_STATUS[z.status];
      const details = z.status === "gemessen"
        ? `<small><span class="ampel-text ampel-${z.konz_ampel || "keine"}">${fmt(z.konzentration)} %</span>${z.warnungen?.length
            ? ` · <span class="warn-text">${esc(z.warnungen.join("; "))}</span>` : ""} · ${esc(z.von || "")}</small>`
        : z.status === "ausgelassen" ? `<small>${esc(z.grund)} · ${esc(z.von || "")}</small>` : "";
      const knoepfe = z.status === "offen"
        ? `<button class="primary small" data-rg-messen="${z.maschine_id}">Messen</button>
           <button class="ghost small" data-rg-auslassen="${z.maschine_id}">Auslassen</button>`
        : z.status === "ausgelassen" ? `<button class="ghost small" data-rg-zurueck="${z.maschine_id}">Zurücknehmen</button>` : "";
      return `<li class="rg-${z.status}"><span class="chip ${s[0]}">${s[1]}</span>
        <span class="rg-name"><b>${esc(z.arbeitsplatz)}</b> ${esc(z.name)}${details ? "<br>" + details : ""}</span>
        <span class="rg-knoepfe">${knoepfe}</span></li>`;
    }).join("")}</ul>
    <div class="actions">
      <button class="primary" id="btn-rundgang-abschliessen" ${rg.offen ? "disabled" : ""}>Rundgang abschließen</button>
      <button class="ghost" id="btn-rundgang-abbrechen" data-nur-admin>Rundgang abbrechen</button>
    </div>
    ${rg.offen ? `<p class="muted small">Noch ${rg.offen} Maschinen offen – jede muss gemessen oder ausgelassen werden.</p>` : ""}
    ${historie}`;
}

$("#rundgang-inhalt").addEventListener("click", async (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  const rg = state.rundgang;
  try {
    if (b.id === "btn-rundgang-start") {
      if (!confirm("Wöchentlichen Routine-Rundgang jetzt starten?")) return;
      await api("rundgang", { method: "POST", json: {} });
      toast("Rundgang gestartet");
    } else if (b.dataset.rgMessen) {
      return messeImRundgang(Number(b.dataset.rgMessen));
    } else if (b.dataset.rgAuslassen) {
      const z = rg.maschinen.find((x) => x.maschine_id === Number(b.dataset.rgAuslassen));
      state.auslassenFuer = z.maschine_id;
      const form = $("#form-auslassen");
      form.reset();
      form.querySelector(".form-error").hidden = true;
      $("#auslassen-info").textContent = `${z.arbeitsplatz} ${z.name} – nur für diesen Rundgang`;
      $("#dlg-auslassen").showModal();
      return;
    } else if (b.dataset.rgZurueck) {
      await api(`rundgang/${rg.id}/zuruecknehmen`, { method: "POST", json: { maschine_id: Number(b.dataset.rgZurueck) } });
    } else if (b.id === "btn-rundgang-abschliessen") {
      if (!confirm("Rundgang abschließen? Danach gehen die Berichte und die Auswertung per Mail raus.")) return;
      await api(`rundgang/${rg.id}/abschliessen`, { method: "POST", json: {} });
      toast("Rundgang abgeschlossen – die Mails werden im Hintergrund erstellt und verschickt");
    } else if (b.id === "btn-rundgang-abbrechen") {
      if (!confirm("Rundgang abbrechen? Die bisherigen Messungen bleiben erhalten, es werden keine Mails verschickt.")) return;
      await api(`rundgang/${rg.id}/abbrechen`, { method: "POST", json: {} });
      toast("Rundgang abgebrochen");
    } else return;
  } catch (err) {
    toast(err.message, "warn");
  }
  ladeRundgang();
});

$("#auslassen-vorschlaege").addEventListener("change", (e) => {
  $("#form-auslassen").grund.value = e.target.value;
});

$("#form-auslassen").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  try {
    await api(`rundgang/${state.rundgang.id}/auslassen`, { method: "POST",
      json: { maschine_id: state.auslassenFuer, grund: form.grund.value } });
    $("#dlg-auslassen").close();
    ladeRundgang();
  } catch (err) {
    form.querySelector(".form-error").textContent = err.message;
    form.querySelector(".form-error").hidden = false;
  }
});

// Messung im Rundgang: Maschine und Grund sind fest, danach zurück zur Rundgang-Liste
function messeImRundgang(maschineId) {
  const rg = state.rundgang;
  const m = state.maschinen.find((x) => x.id === maschineId);
  resetMessung();
  state.rundgangMessung = { rundgang_id: rg.id, maschine_id: maschineId };
  const form = $("#form-messung");
  if (![...form.maschine_id.options].some((o) => Number(o.value) === maschineId)) {
    form.maschine_id.insertAdjacentHTML("beforeend", `<option value="${m.id}">${esc(maschinenLabel(m))}</option>`);
  }
  form.maschine_id.value = maschineId;
  form.maschine_id.dispatchEvent(new Event("change", { bubbles: true }));
  form.maschine_id.disabled = true;
  $("#grund-feld").hidden = true;
  const nr = rg.gemessen + rg.ausgelassen + 1;
  $("#rundgang-banner-text").innerHTML = `<b>Routine-Rundgang</b> · Maschine ${nr} von ${rg.gesamt} · ${esc(m.arbeitsplatz)} ${esc(m.name)}`;
  $("#rundgang-banner").hidden = false;
  zeigeView("messung");
  window.scrollTo(0, 0);
}

function verlasseRundgangMessung() {
  state.rundgangMessung = null;
  const form = $("#form-messung");
  form.maschine_id.disabled = false;
  $("#grund-feld").hidden = false;
  $("#rundgang-banner").hidden = true;
  resetMessung();
}

$("#btn-rundgang-verlassen").addEventListener("click", () => {
  verlasseRundgangMessung();
  zeigeView("routine");
});

$("#form-messung").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const fehler = $("#messung-fehler");
  const fehlend = [];
  if (!form.maschine_id.value) fehlend.push("Maschine");
  if (!state.rundgangMessung && !form.querySelector("input[name=grund]:checked")) fehlend.push("Grund der Messung");
  if (!form.fachkraft.value) fehlend.push("Ausführende Fachkraft");
  if (!form.datum.value) fehlend.push("Datum");
  if (zahl(form.brix.value) === null) fehlend.push("Konzentration gemessen");
  if (state.optik === null) fehlend.push("Optische Kontrolle");
  if (form.zusatz_id.value && !(zahl(form.zusatz_menge.value) > 0)) fehlend.push("Menge des Zusatzes");
  if (fehlend.length) {
    fehler.textContent = "Bitte ausfüllen: " + fehlend.join(", ");
    fehler.hidden = false;
    return;
  }
  const daten = Object.fromEntries(new FormData(form));
  daten.optik = state.optik;
  daten.sicht = $$("#sicht input:checked").map((i) => i.value);
  daten.messmittel_ids = $$("#messmittel-auswahl input:checked").map((i) => Number(i.value));
  merkeMessmittel();
  const imRundgang = state.rundgangMessung;
  if (imRundgang) Object.assign(daten, { rundgang_id: imRundgang.rundgang_id, maschine_id: imRundgang.maschine_id,
    grund: state.config.routine_grund });
  try {
    const res = await api("messungen", { method: "POST", json: daten });
    fehler.hidden = true;
    const m = aktuelleMaschine();
    const messung = { ...res.messung, maschine_name: m.name, arbeitsplatz: m.arbeitsplatz, warnungen: res.warnungen,
      zustaendig_name: m.fachkraft_name };
    const bericht = res.bericht_an?.length ? ` · Jahreshistorie ${m.arbeitsplatz} geht an ${res.bericht_an.join(", ")}` : "";
    toast((res.warnungen.length ? "Gespeichert – mit Warnungen" : "Messung gespeichert") + bericht, res.warnungen.length ? "warn" : "ok");
    resetMessung();
    // Abweichung: erst die Maßnahme festhalten (ISO 9001), dann wie gewohnt versenden
    if (res.messung.massnahme_pflicht) await oeffneMassnahme(messung);
    if (imRundgang) {
      // Im Rundgang trotzdem der Versand-Dialog (WhatsApp an die zuständige Person); die PDF-Berichte an den
      // Verwalter gehen gesammelt nach dem Abschluss raus. Nach dem Schließen weiter zur Rundgang-Liste.
      await oeffneSenden(messung, true);
      verlasseRundgangMessung();
      zeigeView("routine");
      return;
    }
    oeffneSenden(messung);
    if (state.sichtbar) aktualisiereSichtbar();
  } catch (err) {
    fehler.textContent = err.message;
    fehler.hidden = false;
  }
});

// ---------- Messungen-Liste ----------

async function ladeMessungen() {
  const q = new URLSearchParams();
  const mid = $("#filter-maschine").value;
  if (mid) q.set("maschine_id", mid);
  if ($("#filter-von").value) q.set("von", $("#filter-von").value);
  if ($("#filter-bis").value) q.set("bis", $("#filter-bis").value);
  if ($("#filter-storniert").checked) q.set("mit_storniert", "1");
  const liste = await api("messungen?" + q);
  state.messungen = liste;
  const tbody = $("#tabelle-messungen tbody");
  const c = state.config;
  tbody.innerHTML = liste
    .map((m) => {
      const g = m.grenzen || { nitrit: c.nitrit_grenze, ph_min: c.ph_min, ph_max: c.ph_max };
      const nitritWarn = m.nitrit !== null && m.nitrit >= g.nitrit;
      const phWarn = m.ph !== null && (m.ph < g.ph_min || m.ph > g.ph_max);
      return `<tr class="${m.storniert ? "row-storniert" : m.warnungen.length ? "row-warn" : ""}">
        <td>${datumDE(m.datum)}</td>
        <td><b>${esc(m.arbeitsplatz)}</b><br><small>${esc(m.maschine_name)}</small></td>
        <td>${esc(m.fachkraft)}</td>
        <td><small>${esc(m.grund)}</small></td>
        <td class="num">${fmt(m.brix)}</td>
        <td class="num ampel-${m.konz_ampel || ampel(m.konzentration)}"><b>${fmt(m.konzentration)}</b></td>
        <td class="num ${nitritWarn ? "ampel-rot wert-warn" : ""}">${fmt(m.nitrit)}</td>
        <td class="num ${phWarn ? "ampel-rot wert-warn" : ""}">${fmt(m.ph)}</td>
        <td class="num">${fmt(m.wasserhaerte)}</td>
        <td>${sterne(m.optik)}${m.sicht ? `<br><small class="warn-text">${esc(m.sicht)}</small>` : ""}</td>
        <td>${zusatzText(m) ? `<small>${esc(zusatzText(m))}</small>` : '<span class="muted small">–</span>'}</td>
        <td class="massnahme-zelle">${massnahmeChip(m)}</td>
        <td class="row-actions">${m.storniert ? "" : `
          <button class="icon" data-senden="${m.id}" title="Versenden" aria-label="Versenden">✉</button>
          <button class="icon danger" data-storno="${m.id}" data-nur-admin title="Stornieren" aria-label="Stornieren">⊘</button>`}
        </td>
      </tr>`;
    })
    .join("");
  $("#verlauf-leer").hidden = liste.length > 0;
  $("#verlauf-leer").textContent = state.sichtbar && !state.sichtbar.length
    ? "Scanne das QR-Etikett einer Maschine oder erfasse eine Messung – dann erscheinen hier ihre Messungen."
    : "Noch keine Messungen vorhanden.";
}

["#filter-maschine", "#filter-von", "#filter-bis", "#filter-storniert"].forEach((s) => $(s).addEventListener("change", ladeMessungen));

$("#btn-excel").textContent = `Excel-Bericht ${new Date().getFullYear()}`;
// Mit Maschinenfilter nur die Jahreshistorie dieser Maschine, sonst alle Maschinen
$("#btn-excel").addEventListener("click", () => {
  const q = new URLSearchParams({ jahr: new Date().getFullYear() });
  if ($("#filter-maschine").value) q.set("maschine_id", $("#filter-maschine").value);
  location.href = `/api/bericht.xlsx?${q}`;
});

$("#btn-export").addEventListener("click", () => {
  const q = new URLSearchParams();
  if ($("#filter-maschine").value) q.set("maschine_id", $("#filter-maschine").value);
  if ($("#filter-von").value) q.set("von", $("#filter-von").value);
  if ($("#filter-bis").value) q.set("bis", $("#filter-bis").value);
  location.href = "/api/export.csv?" + q;
});

$("#tabelle-messungen").addEventListener("click", async (e) => {
  const send = e.target.closest("[data-senden]");
  const storno = e.target.closest("[data-storno]");
  const massnahme = e.target.closest("[data-massnahme]");
  if (send) {
    const m = state.messungen.find((x) => x.id === Number(send.dataset.senden));
    oeffneSenden(m);
  } else if (storno) {
    const m = state.messungen.find((x) => x.id === Number(storno.dataset.storno));
    state.stornoId = m.id;
    const form = $("#form-storno");
    form.reset();
    form.querySelector(".form-error").hidden = true;
    $("#storno-info").textContent = `${datumDE(m.datum)} · ${m.arbeitsplatz} ${m.maschine_name} · ${m.fachkraft} · Konz. ${fmt(m.konzentration)} %`;
    $("#dlg-storno").showModal();
    form.grund.focus();
  } else if (massnahme) {
    oeffneMassnahme(state.messungen.find((x) => x.id === Number(massnahme.dataset.massnahme)));
  }
});

$("#form-storno").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  try {
    await api(`messungen/${state.stornoId}/stornieren`, { method: "POST", json: { grund: form.grund.value } });
    $("#dlg-storno").close();
    toast("Messung storniert");
    ladeMessungen();
    if (state.ich?.berichte) ladePruefstatus();
  } catch (err) {
    form.querySelector(".form-error").textContent = err.message;
    form.querySelector(".form-error").hidden = false;
  }
});

// ---------- Maßnahmen bei Abweichung (ISO 9001, 10.2) ----------

function datumZeit(iso) {
  return iso ? new Date(iso).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "";
}

const MASSNAHME_STATUS = {
  offen: ["chip-rot", "Maßnahme offen"],
  pruefung: ["chip-gelb", "Wirksamkeit offen"],
  wirksam: ["chip-gruen", "wirksam"],
  unwirksam: ["chip-rot", "nicht wirksam"],
};

function massnahmeChip(m) {
  if (m.storniert) {
    const t = `Storniert am ${datumZeit(m.storniert)} von ${m.storno_von}: ${m.storno_grund}`;
    return `<span class="chip chip-grau" title="${esc(t)}">storniert</span>`;
  }
  const s = MASSNAHME_STATUS[m.massnahme_status];
  if (!s) return '<span class="muted small">–</span>';
  return `<button type="button" class="chip ${s[0]}" data-massnahme="${m.id}"
    title="${esc(m.massnahme_text || "Maßnahme erfassen")}">${s[1]}</button>`;
}

function oeffneMassnahme(m) {
  state.massnahmeFuer = m;
  const form = $("#form-massnahme");
  form.reset();
  form.querySelector(".form-error").hidden = true;
  const bisher = m.massnahmen || [];
  $("#massnahme-titel").textContent = bisher.length ? "Maßnahmen zur Abweichung" : "Maßnahme bei Abweichung";
  $("#massnahme-kopf").textContent = `${datumDE(m.datum)} · ${m.arbeitsplatz} ${m.maschine_name || ""}`;
  $("#massnahme-warnungen").innerHTML = (m.warnungen || []).map((w) => `<li>${esc(w)}</li>`).join("");
  $("#massnahme-verlauf").hidden = !bisher.length;
  $("#massnahme-verlauf").innerHTML = bisher
    .map((x) => {
      const wirk = x.wirksam === 1 ? "✓ wirksam" : x.wirksam === 0 ? "✗ nicht wirksam" : "Wirksamkeit offen";
      return `<div class="massnahme-eintrag"><b>${esc(x.massnahme)}</b><br>
        <small class="muted">${datumZeit(x.zeit)} · ${esc(x.benutzer)} · ${wirk}${x.ergebnis ? " – " + esc(x.ergebnis) : ""}</small></div>`;
    })
    .join("");
  $("#massnahme-auswahl").innerHTML = state.config.massnahmen
    .map((t) => `<label class="check"><input type="checkbox" value="${esc(t)}"> <span>${esc(t)}</span></label>`)
    .join("");
  const dlg = $("#dlg-massnahme");
  dlg.showModal();
  return new Promise((fertig) => dlg.addEventListener("close", fertig, { once: true }));
}

$("#form-massnahme").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const daten = { massnahmen: $$("#massnahme-auswahl input:checked").map((i) => i.value), text: form.text.value };
  try {
    await api(`messungen/${state.massnahmeFuer.id}/massnahme`, { method: "POST", json: daten });
    $("#dlg-massnahme").close();
    toast("Maßnahme gespeichert");
    if (!$("#view-verlauf").hidden) {
      ladeMessungen();
      if (state.ich?.berichte) ladePruefstatus();
    }
  } catch (err) {
    form.querySelector(".form-error").textContent = err.message;
    form.querySelector(".form-error").hidden = false;
  }
});

// ---------- Prüfstatus: überfällige Maschinen, offene Abweichungen ----------

async function ladePruefstatus() {
  const box = $("#pruefstatus-inhalt");
  try {
    const st = await api("pruefstatus");
    state.pruefstatus = st;
    const ue = st.ueberfaellig;
    const teil1 = ue.length
      ? `<p class="warn-text"><b>${ue.length} von ${st.aktiv} Maschinen überfällig</b> – länger als ${st.intervall} Tage ohne Messung</p>
         <ul class="status-liste">${ue.map((m) => `<li><b>${esc(m.arbeitsplatz)}</b> ${esc(m.name)} –
           ${m.letzte ? `letzte Messung vor ${m.tage} Tagen (${datumDE(m.letzte)})` : "noch nie gemessen"}</li>`).join("")}</ul>`
      : `<p class="ok-text">✓ Alle ${st.aktiv} Maschinen innerhalb von ${st.intervall} Tagen geprüft</p>`;
    const ab = st.abweichungen;
    const offen = ab.filter((a) => a.massnahme_status !== "pruefung").length;
    const teil2 = ab.length
      ? `<p><b>Abweichungen:</b> ${offen} ohne wirksame Maßnahme, ${ab.length - offen} warten auf die Nachmessung</p>
         <ul class="status-liste">${ab.map((a) => `<li>${massnahmeChip(a)} <span>${datumDE(a.datum)} <b>${esc(a.arbeitsplatz)}</b>
           – ${esc(a.warnungen.join("; "))}</span></li>`).join("")}</ul>`
      : '<p class="ok-text">✓ Keine offenen Abweichungen</p>';
    const mm = st.messmittel || [];
    const teil3 = mm.length
      ? `<p><b>Messmittel:</b> ${mm.filter((m) => m.status === "faellig").length} fällig/abgelaufen,
           ${mm.filter((m) => m.status === "bald").length} bald fällig</p>
         <ul class="status-liste">${mm.map((m) => `<li>${statusChip(m.status)} <span><b>${esc(m.bezeichnung)}</b>
           – ${esc(m.status_text)}</span></li>`).join("")}</ul>`
      : "";
    const uw = st.unterweisungen || [];
    const teil4 = uw.length
      ? `<p><b>Unterweisung:</b> ${uw.filter((u) => u.unterweisung_status !== "bald").length} von ${st.personen} Personen
           ohne gültige Unterweisung (alle ${st.unterweisung_intervall} Monate)</p>
         <ul class="status-liste">${uw.map((u) => `<li>${unterweisungZelle(u)} <span>${esc(u.name)}</span></li>`).join("")}</ul>`
      : `<p class="ok-text">✓ Alle ${st.personen} Personen unterwiesen</p>`;
    box.innerHTML = teil1 + teil2 + teil3 + teil4;
    box.classList.remove("muted", "small");
  } catch (err) {
    box.textContent = err.message;
  }
}

$("#pruefstatus-inhalt").addEventListener("click", (e) => {
  const b = e.target.closest("[data-massnahme]");
  if (b) oeffneMassnahme(state.pruefstatus.abweichungen.find((x) => x.id === Number(b.dataset.massnahme)));
});

// ---------- Status-Chips, Messmittel-Prüfung, Unterweisung, Jahresfreigabe ----------

const STATUS_CHIP = { ok: ["chip-gruen", "in Ordnung"], bald: ["chip-gelb", "bald fällig"],
  faellig: ["chip-rot", "fällig"], aus: ["chip-grau", "außer Betrieb"], fehlt: ["chip-rot", "fehlt"] };

function statusChip(status, titel = "") {
  const s = STATUS_CHIP[status] || ["chip-grau", status || "–"];
  return `<span class="chip ${s[0]}" ${titel ? `title="${esc(titel)}"` : ""}>${s[1]}</span>`;
}

function unterweisungZelle(p) {
  const s = p.unterweisung_status;
  if (!s) return "–";
  if (s === "fehlt") return statusChip("fehlt", "Noch keine Unterweisung erfasst");
  return `${statusChip(s, `fällig am ${datumDE(p.unterweisung_faellig_am)}`)} <small>${datumDE(p.unterweisung_letzte)}</small>`;
}

function oeffneMmPruefung(m) {
  state.mmFuer = m;
  const form = $("#form-mm-pruefung");
  form.reset();
  form.querySelector(".form-error").hidden = true;
  form.datum.value = heute();
  form.art.innerHTML = state.config.mm_pruefarten.map((a) => `<option>${esc(a)}</option>`).join("");
  form.ergebnis.innerHTML = state.config.mm_ergebnisse.map((a) => `<option>${esc(a)}</option>`).join("");
  $("#mm-titel").textContent = `Prüfung: ${m.bezeichnung}`;
  $("#mm-info").textContent = `${m.art}${m.seriennummer ? " · Nr. " + m.seriennummer : ""} · ${m.status_text}`;
  $("#mm-verlauf").innerHTML = m.pruefungen.length
    ? `<h3>Bisherige Prüfungen</h3>${m.pruefungen.map((p) => `<div class="massnahme-eintrag">
        <b>${datumDE(p.datum)}</b> · ${esc(p.art)} · <b>${esc(p.ergebnis)}</b>${p.bemerkung ? " – " + esc(p.bemerkung) : ""}
        <br><small class="muted">erfasst von ${esc(p.von)}</small></div>`).join("")}`
    : "";
  $("#dlg-mm-pruefung").showModal();
}

$("#form-mm-pruefung").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  try {
    await api(`messmittel/${state.mmFuer.id}/pruefung`, { method: "POST", json: Object.fromEntries(new FormData(form)) });
    $("#dlg-mm-pruefung").close();
    toast("Prüfung gespeichert");
    ladeStammdaten();
  } catch (err) {
    form.querySelector(".form-error").textContent = err.message;
    form.querySelector(".form-error").hidden = false;
  }
});

$("#btn-unterweisung").addEventListener("click", () => {
  const form = $("#form-unterweisung");
  form.reset();
  form.querySelector(".form-error").hidden = true;
  form.datum.value = heute();
  form.thema.value = state.config.unterweisung_thema;
  form.unterwiesen_von.value = fachkraftVon(state.ich);
  const personen = state.personen.filter((p) => !p.versteckt);
  $("#uw-personen").innerHTML = personen
    .map((p) => `<label class="check"><input type="checkbox" value="${p.id}"> <span>${esc(p.name)}
      <small class="muted">${p.unterweisung_letzte ? "zuletzt " + datumDE(p.unterweisung_letzte) : "noch nie"}</small></span></label>`)
    .join("");
  $("#dlg-unterweisung").showModal();
});

$("#uw-alle").addEventListener("change", (e) => {
  $$("#uw-personen input").forEach((i) => (i.checked = e.target.checked));
});

$("#form-unterweisung").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const daten = { datum: form.datum.value, thema: form.thema.value, unterwiesen_von: form.unterwiesen_von.value,
    fachkraft_ids: $$("#uw-personen input:checked").map((i) => Number(i.value)) };
  try {
    const r = await api("unterweisungen", { method: "POST", json: daten });
    $("#dlg-unterweisung").close();
    toast(`Unterweisung für ${r.anzahl} Personen gespeichert`);
    ladeStammdaten();
  } catch (err) {
    form.querySelector(".form-error").textContent = err.message;
    form.querySelector(".form-error").hidden = false;
  }
});

async function herunterladen(url, ersatzname) {
  const res = await fetch(url);
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).fehler || `Fehler ${res.status}`);
  const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "")?.[1] || ersatzname;
  const link = URL.createObjectURL(await res.blob());
  Object.assign(document.createElement("a"), { href: link, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(link), 10000);
}

async function ladeFreigaben() {
  const box = $("#freigabe-liste");
  try {
    const d = await api("berichtsfreigaben");
    state.freigaben = d;
    $("#aufbewahrung-hinweis").textContent = `Aufbewahrung: ${d.aufbewahrung_jahre} Jahre nach Jahresende.`;
    box.classList.remove("muted", "small");
    box.innerHTML = d.jahre.length
      ? `<div class="table-wrap"><table class="data"><thead><tr><th>Jahr</th><th class="num">Messungen</th>
          <th>Status</th><th>Aufbewahren bis</th><th></th></tr></thead><tbody>${d.jahre.map((j) => {
          const f = j.freigaben[0];
          const status = f
            ? `<span class="chip chip-gruen" title="${esc(`SHA-256 ${f.sha256}${f.kommentar ? " – " + f.kommentar : ""}`)}">freigegeben</span>
               <small>${datumZeit(f.zeit)} · ${esc(f.benutzer)}</small>
               ${j.geaendert ? '<br><span class="chip chip-gelb" title="Nach der Freigabe wurden Messungen oder Maßnahmen dieses Jahres erfasst oder storniert">danach geändert</span>' : ""}`
            : `<span class="chip chip-grau">nicht freigegeben</span>${j.laeuft ? ' <small class="muted">Jahr läuft noch</small>' : ""}`;
          return `<tr><td><b>${j.jahr}</b></td><td class="num">${j.messungen}${j.offene ? `<br><small class="warn-text">${j.offene} offen</small>` : ""}</td>
            <td>${status}</td><td>${datumDE(j.aufbewahren_bis)}</td>
            <td class="row-actions">${f ? `<button class="ghost small" data-fg-pdf="${f.id}">PDF</button>
              <button class="ghost small" data-fg-xlsx="${f.id}">Excel</button>` : ""}
              <button class="${f ? "ghost" : "primary"} small" data-nur-admin data-fg-jahr="${j.jahr}">${f ? "Neu freigeben" : "Freigeben …"}</button></td></tr>`;
        }).join("")}</tbody></table></div>`
      : "Noch keine Messungen.";
  } catch (err) {
    box.textContent = err.message;
  }
}

$("#freigabe-liste").addEventListener("click", async (e) => {
  const pdf = e.target.closest("[data-fg-pdf]");
  const xlsx = e.target.closest("[data-fg-xlsx]");
  const jahr = e.target.closest("[data-fg-jahr]");
  try {
    if (pdf) await herunterladen(`/api/berichtsfreigaben/${pdf.dataset.fgPdf}/pdf`, "Jahresbericht.pdf");
    if (xlsx) await herunterladen(`/api/berichtsfreigaben/${xlsx.dataset.fgXlsx}/xlsx`, "Jahresbericht.xlsx");
  } catch (err) {
    toast(err.message, "warn");
  }
  if (!jahr) return;
  const j = state.freigaben.jahre.find((x) => x.jahr === Number(jahr.dataset.fgJahr));
  state.fgJahr = j.jahr;
  const form = $("#form-freigabe");
  form.reset();
  form.querySelector(".form-error").hidden = true;
  $("#fg-titel").textContent = `Jahresbericht ${j.jahr} freigeben`;
  $("#fg-info").innerHTML = `<ul class="fg-fakten">
      <li><b>${j.messungen}</b> Messungen</li>
      <li class="${j.offene ? "warn-text" : ""}"><b>${j.offene}</b> Abweichungen ohne wirksame Maßnahme</li>
      <li>Aufbewahren bis <b>${datumDE(j.aufbewahren_bis)}</b></li>
      ${j.laeuft ? '<li class="warn-text">Das Jahr läuft noch – spätere Messungen sind nicht in dieser Freigabe.</li>' : ""}
      ${j.freigaben.length ? `<li>Bereits ${j.freigaben.length}× freigegeben, zuletzt ${datumZeit(j.freigaben[0].zeit)} – die alte Fassung bleibt archiviert.</li>` : ""}
    </ul>
    <p class="small"><a href="#" id="fg-vorschau">Bericht ${j.jahr} vorher ansehen (PDF)</a></p>`;
  $("#dlg-freigabe").showModal();
});

$("#fg-info").addEventListener("click", async (e) => {
  if (e.target.id !== "fg-vorschau") return;
  e.preventDefault();
  e.target.textContent = "Wird erstellt …";
  try {
    await herunterladen(`/api/bericht.pdf?jahr=${state.fgJahr}`, `Bericht-${state.fgJahr}.pdf`);
  } catch (err) {
    toast(err.message, "warn");
  }
  e.target.textContent = `Bericht ${state.fgJahr} vorher ansehen (PDF)`;
});

$("#form-freigabe").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const knopf = form.querySelector("button[type=submit]");
  const fehler = form.querySelector(".form-error");
  if (!form.geprueft.checked) {
    fehler.textContent = "Bitte bestätigen, dass du den Bericht geprüft hast";
    fehler.hidden = false;
    return;
  }
  knopf.disabled = true;
  knopf.textContent = "Wird erstellt und archiviert …";
  try {
    await api("berichtsfreigaben", { method: "POST", json: { jahr: state.fgJahr, kommentar: form.kommentar.value, geprueft: true } });
    $("#dlg-freigabe").close();
    toast(`Jahresbericht ${state.fgJahr} freigegeben und archiviert`);
    ladeFreigaben();
  } catch (err) {
    fehler.textContent = err.message;
    fehler.hidden = false;
  } finally {
    knopf.disabled = false;
    knopf.textContent = "Freigeben und archivieren";
  }
});

// ---------- Änderungsprotokoll (Admin) ----------

const PROTOKOLL_OBJEKTE = { messmittel: "Messmittel", bericht: "Jahresbericht", messung: "Messung", maschinen: "Maschine", kss: "KSS", zusaetze: "Zusatz",
  personen: "Person", fachkraefte: "Person", benutzer: "Zugang", einstellungen: "Einstellungen" };

async function ladeProtokoll() {
  try {
    state.protokoll = await api("protokoll?limit=1000");
  } catch (err) {
    return toast(err.message, "warn");
  }
  renderProtokoll();
}

function protokollBezug(p) {
  let t = PROTOKOLL_OBJEKTE[p.objekt] || p.objekt || "";
  if (p.objekt === "benutzer") t += " " + (state.benutzer.find((b) => b.id === p.objekt_id)?.username || `#${p.objekt_id}`);
  else if (p.objekt_id) t += ` #${p.objekt_id}`;
  return t;
}

function renderProtokoll() {
  const s = $("#protokoll-suche").value.trim().toLowerCase();
  const liste = (state.protokoll || []).filter((p) => !s || `${p.zeit} ${p.benutzer} ${p.aktion} ${protokollBezug(p)} ${p.text}`
    .toLowerCase().includes(s));
  $("#tabelle-protokoll tbody").innerHTML = liste.length
    ? liste.map((p) => `<tr><td><small>${datumZeit(p.zeit)}</small></td><td>${esc(p.benutzer)}</td><td>${esc(p.aktion)}</td>
        <td><small>${esc(protokollBezug(p))}</small></td><td><small>${esc(p.text)}</small></td></tr>`).join("")
    : '<tr><td colspan="5" class="empty">Keine Einträge.</td></tr>';
}

$("#protokoll-suche").addEventListener("input", renderProtokoll);

// ---------- Versenden ----------

function zusatzText(m) {
  return m.zusatz ? `${m.zusatz}: ${fmt(m.zusatz_menge)} ${m.zusatz_einheit}` : "";
}

function messungText(m) {
  const zeilen = [
    `KSS-Messung ${datumDE(m.datum)}`,
    `Maschine: ${m.arbeitsplatz} – ${m.maschine_name}`,
    m.kss_name ? `KSS: ${m.kss_name}` : null,
    `Fachkraft: ${m.fachkraft}`,
    `Grund: ${m.grund}`,
    `Konzentration gemessen: ${fmt(m.brix)} (Faktor ${fmt(m.refraktometer_faktor, 3)})`,
    `Konzentration errechnet: ${fmt(m.konzentration)} %`,
    `Nitrit: ${m.nitrit === null ? "–" : fmt(m.nitrit) + " mg/l"}`,
    `pH: ${fmt(m.ph)}`,
    `Wasserhärte: ${m.wasserhaerte === null ? "–" : fmt(m.wasserhaerte) + " °dH"}`,
    `Optische Kontrolle: ${m.optik === null ? "–" : m.optik + "/5 (" + STERNE_TEXT[m.optik] + ")"}`,
    m.messmittel ? `Messmittel: ${m.messmittel}` : null,
    m.sicht ? `Sichtprüfung: ${m.sicht}` : null,
    m.wasser_nitrat != null ? `Nitrat im Ansetzwasser: ${fmt(m.wasser_nitrat)} mg/l` : null,
    m.wasser_nitrit != null ? `Nitrit im Ansetzwasser: ${fmt(m.wasser_nitrit)} mg/l` : null,
    m.zusatz ? `Zusatz: ${zusatzText(m)}` : null,
    m.bemerkung ? `Bemerkung: ${m.bemerkung}` : null,
  ].filter(Boolean);
  if (m.warnungen && m.warnungen.length) zeilen.push("", "⚠ WARNUNG: " + m.warnungen.join("; "));
  return zeilen.join("\n");
}

async function oeffneSenden(m, imRundgang = false) {
  const dlg = $("#dlg-senden");
  dlg.querySelector("[data-close]").textContent = imRundgang ? "Weiter zum Rundgang" : "Schließen";
  const text = messungText(m);
  dlg.dataset.text = text;
  dlg.dataset.id = m.id || "";
  dlg.dataset.betreff = `KSS-Messung ${m.arbeitsplatz} ${datumDE(m.datum)}${m.warnungen?.length ? " – WARNUNG" : ""}`;
  $("#senden-text").textContent = text;
  $("#senden-status").innerHTML = m.warnungen?.length
    ? `<div class="banner warn">⚠ ${m.warnungen.map(esc).join("<br>⚠ ")}</div>`
    : `<div class="banner ok">Alle Werte im grünen Bereich.</div>`;
  // Datenschutz: Admins und Meister sehen alle Fachkräfte, normale Benutzer nur die zuständige
  // Zuständige Person zuerst, damit WhatsApp an sie ein Tipp ist
  let empfaenger = state.fachkraefte.filter((f) => !f.versteckt)
    .sort((a, b) => (b.name === m.zustaendig_name) - (a.name === m.zustaendig_name));
  if (!state.ich.berichte) {
    const { zustaendig } = await api(`maschinen/${m.maschine_id}/kontakt`).catch(() => ({ zustaendig: null }));
    empfaenger = zustaendig ? [zustaendig] : [];
  }
  $("#senden-empfaenger").innerHTML = empfaenger.length
    ? empfaenger
        .map((f) => {
          const zust = f.name === m.zustaendig_name || !state.ich.berichte;
          const wa = f.handy
            ? `<a class="button small whatsapp" target="_blank" rel="noopener" href="https://wa.me/${waNummer(f.handy)}?text=${encodeURIComponent(text)}">WhatsApp</a>`
            : `<span class="muted small">keine Handynr.</span>`;
          return `<div class="recipient">
            <label><input type="checkbox" value="${esc(f.email)}" ${zust ? "checked" : ""} ${f.email ? "" : "disabled"}>
              <span>${esc(f.name)}${zust ? ' <em class="tag">zuständig</em>' : ""}<br><small>${esc(f.email || "keine E-Mail")}</small></span></label>
            ${wa}
          </div>`;
        })
        .join("")
    : `<p class="muted">${state.ich.berichte ? "Keine Fachkräfte angelegt." : "Für diese Maschine ist keine zuständige Fachkraft hinterlegt."}</p>`;
  dlg.showModal();
  return new Promise((fertig) => dlg.addEventListener("close", fertig, { once: true }));
}

$("#btn-mail").addEventListener("click", () => {
  const dlg = $("#dlg-senden");
  const an = $$("#senden-empfaenger input:checked").map((i) => i.value).filter(Boolean);
  if (!an.length) return toast("Bitte mindestens einen Empfänger mit E-Mail auswählen", "warn");
  location.href = `mailto:${an.join(",")}?subject=${encodeURIComponent(dlg.dataset.betreff)}&body=${encodeURIComponent(dlg.dataset.text)}`;
});

// Jahresbericht der Maschine als PDF über den Server an die angehakten Fachkräfte
$("#btn-bericht-pdf").addEventListener("click", async (e) => {
  const an = $$("#senden-empfaenger input:checked").map((i) => i.value).filter(Boolean);
  if (!an.length) return toast("Bitte mindestens einen Empfänger mit E-Mail auswählen", "warn");
  const knopf = e.target;
  knopf.disabled = true;
  knopf.textContent = "Wird gesendet …";
  try {
    const res = await api(`messungen/${$("#dlg-senden").dataset.id}/bericht-senden`, { method: "POST", json: { an } });
    toast(`Bericht als PDF an ${res.an.join(", ")} gesendet`);
  } catch (err) {
    toast(err.message, "warn");
  } finally {
    knopf.disabled = false;
    knopf.textContent = "Bericht als PDF mailen";
  }
});

$("#btn-copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("#dlg-senden").dataset.text);
    toast("Text kopiert");
  } catch {
    toast("Kopieren nicht möglich – Text bitte markieren", "warn");
  }
});

$$("dialog [data-close]").forEach((b) => b.addEventListener("click", () => b.closest("dialog").close()));

// ---------- Berichte (Admins und Meister, im Reiter Messungen) ----------

async function zeigeBerichte() {
  const f = $("#form-berichte");
  const jahre = await api("bericht-jahre");
  const altJahr = f.jahr.value;
  f.jahr.innerHTML = jahre.map((j) => `<option>${j}</option>`).join("");
  if (jahre.map(String).includes(altJahr)) f.jahr.value = altJahr;
  const altM = f.maschine_id.value;
  f.maschine_id.innerHTML = `<option value="">Alle Maschinen (mit Übersicht)</option>` +
    state.maschinen.map((m) => `<option value="${m.id}">${esc(maschinenLabel(m))}</option>`).join("");
  f.maschine_id.value = altM;
  if (!f.von.value) f.von.value = `${new Date().getFullYear()}-01-01`;
  if (!f.bis.value) f.bis.value = heute();
}

// Datumsfelder anklicken wählt automatisch „Zeitraum“, Jahresauswahl „Jahr“
$("#form-berichte").addEventListener("focusin", (e) => {
  const f = e.currentTarget;
  if (e.target === f.von || e.target === f.bis) f.art.value = "zeitraum";
  if (e.target === f.jahr) f.art.value = "jahr";
});

$("#form-berichte").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  const fehler = f.querySelector(".form-error");
  fehler.hidden = true;
  const q = new URLSearchParams();
  if (f.art.value === "zeitraum") {
    if (!f.von.value || !f.bis.value) return Object.assign(fehler, { textContent: "Bitte Von- und Bis-Datum angeben", hidden: false });
    q.set("von", f.von.value);
    q.set("bis", f.bis.value);
  } else {
    q.set("jahr", f.jahr.value);
  }
  if (f.maschine_id.value) q.set("maschine_id", f.maschine_id.value);
  const knopf = f.querySelector("button[type=submit]");
  knopf.disabled = true;
  knopf.textContent = "Wird erstellt …";
  try {
    const res = await fetch(`/api/bericht.${f.format.value}?${q}`);
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).fehler || `Fehler ${res.status}`);
    const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "")?.[1] || `KSS-Bericht.${f.format.value}`;
    const url = URL.createObjectURL(await res.blob());
    Object.assign(document.createElement("a"), { href: url, download: name }).click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  } catch (err) {
    fehler.textContent = err.message;
    fehler.hidden = false;
  } finally {
    knopf.disabled = false;
    knopf.textContent = "Bericht herunterladen";
  }
});

// ---------- QR-Etiketten (Admin) ----------

const ETIKETT_SPEICHER = "kss-etikett";

function etikettLink(m) {
  const basis = state.config.public_url || location.origin;
  return `${basis}/#messung?maschine=${encodeURIComponent(m.arbeitsplatz)}`;
}

function etikettEinstellungen() {
  const f = $("#form-etiketten");
  const mm = (v, std) => Math.min(Math.max(zahl(v) || std, 15), 300);
  const breite = mm(f.breite.value, 130), hoehe = mm(f.hoehe.value, 30);
  const rand = zahl(f.rand.value);
  return {
    breite,
    hoehe,
    // Sicherheitsrand rundum; höchstens so groß, dass noch ein Drittel der kurzen Seite übrig bleibt
    rand: Math.min(Math.max(rand === null || Number.isNaN(rand) ? 3 : rand, 0), Math.min(breite, hoehe) / 3),
    anzahl: Math.min(Math.max(parseInt(f.anzahl.value, 10) || 1, 1), 50),
    logo: f.logo.checked && state.firmenlogo,
    ids: $$("#etiketten-maschinen input:checked").map((i) => Number(i.value)),
  };
}

// Ein Etikett in mm: QR-Code an der kurzen Seite, daneben bzw. darunter Arbeitsplatz und Maschine
function etikettHtml(m, e) {
  const quer = e.breite >= e.hoehe;
  // Innen = Etikett minus Rand; QR-Code, Schrift und Logo richten sich nach dem freien Innenbereich
  const innen = Math.min(e.breite, e.hoehe) - 2 * e.rand;
  const abstand = Math.max(1, Math.min(e.breite, e.hoehe) * 0.05);
  const mm = (x) => (innen * x).toFixed(2);
  return `<div class="etikett ${quer ? "quer" : "hoch"}" style="width:${e.breite}mm;height:${e.hoehe}mm;padding:${e.rand}mm;gap:${abstand}mm;--rand:${e.rand}mm">
    <img class="etikett-qr" style="width:${mm(1)}mm;height:${mm(1)}mm" alt="" src="/api/qr.svg?text=${encodeURIComponent(etikettLink(m))}">
    <div class="etikett-text">
      <b style="font-size:${mm(0.31)}mm">${esc(m.arbeitsplatz)}</b>
      <span style="font-size:${mm(0.17)}mm">${esc(m.name)}</span>
      <small style="font-size:${mm(0.115)}mm">KSS-Messung: QR-Code scannen</small>
    </div>
    ${e.logo ? `<img class="etikett-logo" style="max-height:${mm(0.52)}mm" alt="" src="/api/logo/firma?v=${state.logoVersion}">` : ""}
  </div>`;
}

function renderEtiketten() {
  const e = etikettEinstellungen();
  try {
    localStorage.setItem(ETIKETT_SPEICHER, JSON.stringify({ breite: e.breite, hoehe: e.hoehe, rand: e.rand, logo: $("#form-etiketten").logo.checked }));
  } catch {}
  zeigeAlleHaken();
  const liste = state.maschinen.filter((m) => e.ids.includes(m.id));
  $("#etiketten-vorschau").innerHTML = liste.length
    ? liste.map((m) => etikettHtml(m, e)).join("")
    : '<p class="muted">Bitte mindestens eine Maschine auswählen.</p>';
}

async function zeigeEtiketten() {
  const f = $("#form-etiketten");
  try {
    const alt = JSON.parse(localStorage.getItem(ETIKETT_SPEICHER) || "null");
    if (alt) {
      f.breite.value = alt.breite;
      f.hoehe.value = alt.hoehe;
      if (alt.rand !== undefined) f.rand.value = String(alt.rand).replace(".", ",");
      f.logo.checked = alt.logo;
    }
  } catch {}
  if (state.firmenlogo === undefined) state.firmenlogo = (await api("einstellungen").catch(() => ({}))).firmenlogo || false;
  $(".etikett-option").hidden = !state.firmenlogo;
  const gewaehlt = new Set($$("#etiketten-maschinen input:checked").map((i) => Number(i.value)));
  $("#etiketten-maschinen").innerHTML = state.maschinen
    .map((m) => `<label class="check"><input type="checkbox" value="${m.id}" ${gewaehlt.size === 0 || gewaehlt.has(m.id) ? "checked" : ""}>
      ${esc(m.arbeitsplatz)} <small class="muted">${esc(m.name)}</small></label>`)
    .join("");
  renderEtiketten();
}

// „Alle“ hat einen eigenen Handler, sonst würde der Haken vor dem Umschalten neu berechnet
["input", "change"].forEach((typ) =>
  $("#form-etiketten").addEventListener(typ, (e) => e.target.id !== "etiketten-alle" && renderEtiketten())
);
// „Alle“: hakt alle Maschinen an oder ab; eine teilweise Auswahl zeigt das Kästchen als Strich
$("#etiketten-alle").addEventListener("change", (e) => {
  $$("#etiketten-maschinen input").forEach((i) => (i.checked = e.target.checked));
  renderEtiketten();
});

function zeigeAlleHaken() {
  const boxen = $$("#etiketten-maschinen input");
  const an = boxen.filter((i) => i.checked).length;
  $("#etiketten-alle").checked = boxen.length > 0 && an === boxen.length;
  $("#etiketten-alle").indeterminate = an > 0 && an < boxen.length;
}

// Drucken: jedes Etikett eine Seite in Etikettengröße, Rest der App ausgeblendet
$("#btn-etiketten-drucken").addEventListener("click", async () => {
  const e = etikettEinstellungen();
  const liste = state.maschinen.filter((m) => e.ids.includes(m.id));
  if (!liste.length) return toast("Bitte mindestens eine Maschine auswählen", "warn");
  const druck = $("#etiketten-druck");
  druck.innerHTML = liste.flatMap((m) => Array(e.anzahl).fill(etikettHtml(m, e))).join("");
  $("#etiketten-seite").textContent = `@page { size: ${e.breite}mm ${e.hoehe}mm; margin: 0; }`;
  await Promise.all($$("img", druck).map((i) => (i.complete ? null : new Promise((ok) => (i.onload = i.onerror = ok)))));
  document.body.classList.add("etiketten-drucken");
  window.print();
});

window.addEventListener("afterprint", () => {
  if (!document.body.classList.contains("etiketten-drucken")) return;
  document.body.classList.remove("etiketten-drucken");
  $("#etiketten-druck").innerHTML = "";
  $("#etiketten-seite").textContent = "";
});

// ---------- Admin ----------

const ADMIN = {
  maschinen: {
    titel: "Maschine",
    felder: () => [
      { name: "name", label: "Maschinenname", required: true, placeholder: "z. B. Schwenkkopf" },
      { name: "arbeitsplatz", label: "Arbeitsplatznummer", required: true, placeholder: "z. B. CNC-17013" },
      { name: "hersteller", label: "Hersteller", placeholder: "z. B. AXA Maschinenbau" },
      { name: "fachkraft_id", label: "Zuständige Fachkraft", type: "select",
        options: state.fachkraefte.map((f) => [f.id, f.versteckt ? `${f.name} (versteckt)` : f.name]) },
      { name: "tank_liter", label: "Tankgröße (Liter)", inputmode: "decimal", placeholder: "z. B. 600" },
      { name: "kss_id", label: "Kühlschmierstoff", type: "select",
        options: state.kss.map((k) => [k.id, `${k.hersteller} ${k.name} (Faktor ${fmt(k.refraktometer_faktor, 3)})`]) },
      { name: "ausser_betrieb", type: "checkbox",
        label: "Außer Betrieb – keine Fälligkeit, nicht bei „Neue Messung“ (Messungen bleiben erhalten)" },
    ],
    zeile: (m) => `<td><b>${esc(m.arbeitsplatz)}</b>${m.ausser_betrieb ? ' <em class="tag tag-grau">außer Betrieb</em>' : ""}</td><td>${esc(m.name)}</td><td>${esc(m.hersteller)}</td>
      <td>${esc(m.fachkraft_name || "–")}</td><td class="num">${m.tank_liter ? fmt(m.tank_liter, 0) + " l" : "–"}</td>
      <td>${m.kss_name ? esc(`${m.kss_hersteller} ${m.kss_name}`) : '<span class="warn-text">fehlt</span>'}</td>`,
  },
  kss: {
    titel: "Kühlschmierstoff",
    felder: () => [
      { name: "name", label: "Name", required: true, placeholder: "z. B. KSS0815" },
      { name: "hersteller", label: "Hersteller", placeholder: "z. B. Motorex" },
      { name: "refraktometer_faktor", label: "Refraktometerwert (Faktor)", required: true, inputmode: "decimal", placeholder: "z. B. 1,3" },
      { name: "konz_min", label: "Sollkonzentration von (%) – laut Datenblatt, leer = allgemein 6,5", inputmode: "decimal", placeholder: "z. B. 6" },
      { name: "konz_max", label: "Sollkonzentration bis (%) – leer = allgemein 9", inputmode: "decimal", placeholder: "z. B. 8" },
      { name: "ph_min", label: "pH-Sollbereich von – leer = allgemein 8,5", inputmode: "decimal", placeholder: "z. B. 8,8" },
      { name: "ph_max", label: "pH-Sollbereich bis – leer = allgemein 9,5", inputmode: "decimal", placeholder: "z. B. 9,3" },
    ],
    zeile: (k) => `<td class="logo-zelle">${k.hat_logo ? `<img src="/api/logo/kss/${k.id}?v=${state.logoVersion}" alt="Logo ${esc(k.hersteller)}">` : '<span class="muted small">–</span>'}</td>
      <td><b>${esc(k.name)}</b></td><td>${esc(k.hersteller)}</td><td class="num">${fmt(k.refraktometer_faktor, 3)}</td>
      <td><small>${esc(sollText(k)) || '<span class="muted">allgemein</span>'}</small></td>
      <td>${k.datenblaetter.length ? k.datenblaetter.map(datenblattLink).join("<br>") : '<span class="muted small">–</span>'}</td>`,
    extra: (k) => `<button class="icon" data-datenblaetter="${k.id}" title="Datenblätter verwalten" aria-label="Datenblätter verwalten">📄</button>
      <label class="icon file" title="Logo des Lieferanten hochladen" aria-label="Logo hochladen">🖼
        <input type="file" accept="image/png,image/jpeg" data-logo-upload="kss" data-id="${k.id}" hidden></label>`,
  },
  messmittel: {
    titel: "Messmittel",
    felder: () => [
      { name: "bezeichnung", label: "Bezeichnung (eindeutig)", required: true, placeholder: "z. B. Refraktometer RF-01" },
      { name: "art", label: "Art", type: "select", ohneLeer: true, standard: "Refraktometer",
        options: state.config.messmittel_arten.map((a) => [a, a]) },
      { name: "seriennummer", label: "Seriennummer / Inventarnummer", placeholder: "z. B. 23-0815" },
      { name: "intervall_monate", label: "Prüf-/Kalibrierintervall in Monaten (leer = keins, z. B. Teststreifen)",
        inputmode: "numeric", placeholder: "z. B. 12" },
      { name: "ablauf", label: "Haltbar bis (Teststreifen)", type: "date" },
      { name: "bemerkung", label: "Bemerkung", placeholder: "z. B. Kalibrierung mit dest. Wasser vor jeder Messreihe" },
      { name: "ausser_betrieb", type: "checkbox", label: "Außer Betrieb – nicht mehr bei „Neue Messung“ anbieten" },
    ],
    zeile: (m) => `<td><b>${esc(m.bezeichnung)}</b>${m.ausser_betrieb ? ' <em class="tag tag-grau">außer Betrieb</em>' : ""}
        ${m.bemerkung ? `<br><small class="muted">${esc(m.bemerkung)}</small>` : ""}</td>
      <td>${esc(m.art)}</td><td>${esc(m.seriennummer || "–")}</td>
      <td>${m.letzte_pruefung ? `${datumDE(m.letzte_pruefung)}<br><small>${esc(m.letztes_ergebnis)}</small>` : "–"}</td>
      <td>${statusChip(m.status, m.status_text)}<br><small class="muted">${esc(m.status_text)}</small></td>`,
    extra: (m) => `<button class="icon" data-mm-pruefung="${m.id}" title="Prüfung / Kalibrierung erfassen"
      aria-label="Prüfung erfassen">✓</button>`,
  },
  zusaetze: {
    titel: "Zusatz",
    felder: () => [
      { name: "name", label: "Name", required: true, placeholder: "z. B. Wasser-Aufhärter" },
      { name: "hersteller", label: "Hersteller", placeholder: "z. B. Motorex" },
      { name: "einheit", label: "Einheit der Menge", type: "select", ohneLeer: true, standard: "l",
        options: state.config.zusatz_einheiten.map((e) => [e, e]) },
      { name: "beschreibung", label: "Beschreibung", placeholder: "z. B. erhöht die Wasserhärte" },
    ],
    zeile: (z) => `<td><b>${esc(z.name)}</b></td><td>${esc(z.hersteller)}</td><td>${esc(z.einheit)}</td>
      <td><small>${esc(z.beschreibung)}</small></td>`,
  },
  // Fachkraft mit optionaler Anmeldung (Benutzername leer = keine Anmeldung)
  personen: {
    titel: "Person",
    felder: () => [
      { name: "name", label: "Name (wie bei den Messungen)", required: true, placeholder: "z. B. M. Muster" },
      { name: "handy", label: "Handynummer", type: "tel", placeholder: "z. B. 0170 1234567" },
      { name: "email", label: "E-Mail", type: "email", placeholder: "auch für „Passwort vergessen“" },
      { name: "username", label: "Benutzername für die Anmeldung (leer = keine Anmeldung)", placeholder: "z. B. musterm" },
      { name: "versteckt", label: "Versteckt – nicht in „Ausführende Fachkraft“ und im Versand anbieten (Anmeldung bleibt möglich)",
        type: "checkbox" },
      { name: "routine", type: "checkbox",
        label: "Darf den wöchentlichen Routine-Rundgang durchführen (Admins dürfen das immer; nur mit Benutzername)" },
      { name: "rolle", label: "Rolle", type: "select", ohneLeer: true, standard: "benutzer",
        options: [["benutzer", "Benutzer – Messungen erfassen, eigene Maschinen sehen"],
                  ["meister", "Meister – alle Maschinen, Messungen und Berichte"],
                  ["admin", "Administrator – zusätzlich Stammdaten, Personen, Einstellungen"]] },
    ],
    zeile: (p) => `<td><b>${esc(p.name)}</b>${p.benutzer_id === state.ich.id ? ' <em class="tag">du</em>' : ""}${
      p.versteckt ? ' <em class="tag tag-grau">versteckt</em>' : ""}${
      p.routine && p.benutzer_id ? ' <em class="tag">Routine</em>' : ""}</td>
      <td>${esc(p.handy || "–")}</td><td>${esc(p.email || "–")}</td>
      <td>${p.username ? esc(p.username) : '<span class="muted small">keine Anmeldung</span>'}</td>
      <td>${p.rolle ? { admin: "Administrator", meister: "Meister", benutzer: "Benutzer" }[p.rolle] : "–"}</td>
      <td>${!p.benutzer_id ? "–" : p.gesperrt ? '<em class="tag tag-rot">gesperrt</em>'
        : p.passwort_gesetzt ? "aktiv" : '<span class="warn-text">wartet auf ersten Login</span>'}</td>
      <td>${!p.benutzer_id ? "–" : p.zwei_faktor ? "aktiv"
        : p.rolle === "admin" || p.rolle === "meister" ? '<span class="warn-text">fehlt (Pflicht)</span>' : "–"}</td>
      <td>${p.letzter_login ? datumDE(p.letzter_login.slice(0, 10)) : "–"}</td>
      <td>${unterweisungZelle(p)}</td>`,
    extra: (p) =>
      (p.benutzer_id && p.benutzer_id !== state.ich.id
        ? p.gesperrt
          ? `<button class="icon" data-sperre="${p.benutzer_id}" data-wert="0" title="Zugang entsperren" aria-label="Zugang entsperren">🔓</button>`
          : `<button class="icon" data-sperre="${p.benutzer_id}" data-wert="1" title="Zugang sperren – kann sich nicht mehr anmelden" aria-label="Zugang sperren">🔒</button>`
        : "") +
      (p.benutzer_id && p.benutzer_id !== state.ich.id && p.zwei_faktor
        ? `<button class="icon" data-2fa-reset="${p.benutzer_id}" title="Zwei-Faktor zurücksetzen (z. B. Handy verloren)" aria-label="Zwei-Faktor zurücksetzen">📵</button>`
        : "") +
      (p.benutzer_id && p.benutzer_id !== state.ich.id && p.passwort_gesetzt
        ? `<button class="icon" data-pw-reset="${p.benutzer_id}" title="Passwort zurücksetzen" aria-label="Passwort zurücksetzen">⟲</button>`
        : ""),
  },
};

function renderAdmin() {
  for (const [res, def] of Object.entries(ADMIN)) {
    const tbody = $(`[data-liste="${res}"] tbody`) || $(`.admin-pane[data-pane="${res}"] tbody`);
    const liste = state[res];
    tbody.innerHTML = liste.length
      ? liste
          .map(
            (x) => `<tr>${def.zeile(x)}<td class="row-actions">${def.extra ? def.extra(x) : ""}
          <button class="icon" data-edit="${res}" data-id="${x.id}" title="Bearbeiten" aria-label="Bearbeiten">✎</button>
          <button class="icon danger" data-del="${res}" data-id="${x.id}" title="Löschen" aria-label="Löschen">✕</button>
        </td></tr>`
          )
          .join("")
      : `<tr><td colspan="9" class="empty">Noch keine Einträge.</td></tr>`;
  }
}

function oeffneEdit(res, eintrag) {
  const def = ADMIN[res];
  const dlg = $("#dlg-edit");
  dlg.dataset.res = res;
  dlg.dataset.id = eintrag?.id || "";
  $("#edit-titel").textContent = `${def.titel} ${eintrag ? "bearbeiten" : "anlegen"}`;
  $("#edit-fehler").hidden = true;
  $("#edit-felder").innerHTML = def
    .felder()
    .map((f) => {
      const wert = eintrag?.[f.name] ?? f.standard ?? "";
      if (f.type === "checkbox") {
        return `<label class="check"><input type="checkbox" name="${f.name}" ${wert ? "checked" : ""}> ${esc(f.label)}</label>`;
      }
      if (f.type === "select") {
        return `<label>${esc(f.label)}<select name="${f.name}">${f.ohneLeer ? "" : '<option value="">– keine –</option>'}${f.options
          .map(([v, t]) => `<option value="${v}" ${String(v) === String(wert) ? "selected" : ""}>${esc(t)}</option>`)
          .join("")}</select></label>`;
      }
      const anzeige = typeof wert === "number" ? String(wert).replace(".", ",") : wert;
      return `<label>${esc(f.label)}${f.required ? " *" : ""}<input name="${f.name}" type="${f.type || "text"}"
        ${f.inputmode ? `inputmode="${f.inputmode}"` : ""} placeholder="${esc(f.placeholder || "")}"
        value="${esc(anzeige)}" ${f.required ? "required" : ""}></label>`;
    })
    .join("");
  dlg.showModal();
  $("#edit-felder input")?.focus();
}

$("#view-admin").addEventListener("click", async (e) => {
  const neu = e.target.closest("[data-new]");
  const edit = e.target.closest("[data-edit]");
  const del = e.target.closest("[data-del]");
  const pwReset = e.target.closest("[data-pw-reset]");
  const zfReset = e.target.closest("[data-2fa-reset]");
  const mmPruefung = e.target.closest("[data-mm-pruefung]");
  if (mmPruefung) return oeffneMmPruefung(state.messmittel.find((x) => x.id === Number(mmPruefung.dataset.mmPruefung)));
  const sperre = e.target.closest("[data-sperre]");
  if (sperre) {
    const b = state.benutzer.find((x) => x.id === Number(sperre.dataset.sperre));
    const sperren = sperre.dataset.wert === "1";
    const frage = sperren
      ? `Zugang von „${b.username}“ sperren?\n\n${b.username} wird sofort abgemeldet und kann sich nicht mehr anmelden. Messungen und Stammdaten bleiben erhalten.`
      : `Zugang von „${b.username}“ wieder entsperren?\n\n${b.username} kann sich danach wieder mit dem bisherigen Passwort anmelden.`;
    if (!confirm(frage)) return;
    try {
      await api(`benutzer/${b.id}/sperren`, { method: "POST", json: { gesperrt: sperren } });
      toast(sperren ? `${b.username} ist gesperrt` : `${b.username} ist entsperrt`);
    } catch (err) {
      toast(err.message, "warn");
    }
    ladeStammdaten();
  } else if (zfReset) {
    const b = state.benutzer.find((x) => x.id === Number(zfReset.dataset["2faReset"]));
    if (!confirm(`Zwei-Faktor-Anmeldung von „${b.username}“ zurücksetzen?\n\n${b.username} wird abgemeldet und meldet sich danach nur mit Passwort an. Admins und Meister müssen die App dann neu einrichten.`)) return;
    try {
      await api(`benutzer/${b.id}/2fa-zuruecksetzen`, { method: "POST", json: {} });
      toast("Zwei-Faktor zurückgesetzt");
    } catch (err) {
      toast(err.message, "warn");
    }
    ladeStammdaten();
  } else if (pwReset) {
    const b = state.benutzer.find((x) => x.id === Number(pwReset.dataset.pwReset));
    if (!confirm(`Passwort von „${b.username}“ zurücksetzen?\n\nEs wird ein Einmal-Passwort erzeugt. ${b.username} wird abgemeldet und muss damit bei der nächsten Anmeldung ein neues Passwort vergeben.`)) return;
    try {
      const res = await api(`benutzer/${b.id}/passwort-zuruecksetzen`, { method: "POST", json: {} });
      $("#einmal-name").textContent = b.username;
      $("#einmal-passwort").textContent = res.einmal_passwort;
      $("#dlg-einmal").showModal();
    } catch (err) {
      toast(err.message, "warn");
    }
    ladeStammdaten();
  } else if (neu) oeffneEdit(neu.dataset.new);
  else if (edit) oeffneEdit(edit.dataset.edit, state[edit.dataset.edit].find((x) => x.id === Number(edit.dataset.id)));
  else if (del) {
    const res = del.dataset.del;
    if (!confirm(`${ADMIN[res].titel} wirklich löschen?`)) return;
    try {
      await api(`${res}/${del.dataset.id}`, { method: "DELETE" });
    } catch (err) {
      if (err.status !== 409) return toast(err.message, "warn");
      if (!confirm(err.message + "\n\nTrotzdem löschen?")) return;
      await api(`${res}/${del.dataset.id}?force=1`, { method: "DELETE" });
    }
    toast("Gelöscht");
    ladeStammdaten();
  }
});

$("#form-edit").addEventListener("submit", async (e) => {
  e.preventDefault();
  const dlg = $("#dlg-edit");
  const daten = Object.fromEntries(new FormData(e.target));
  const { res, id } = dlg.dataset;
  try {
    await api(id ? `${res}/${id}` : res, { method: id ? "PUT" : "POST", json: daten });
    dlg.close();
    toast("Gespeichert");
    ladeStammdaten();
  } catch (err) {
    $("#edit-fehler").textContent = err.message;
    $("#edit-fehler").hidden = false;
  }
});

// ---------- Einstellungen und Logos ----------

state.logoVersion = Date.now();

async function ladeEinstellungen() {
  const e = await api("einstellungen");
  const form = $("#form-einstellungen");
  for (const k of ["firma_name", "firma_anschrift", "bericht_empfaenger", "feedback_empfaenger",
                   "backup_ziel", "backup_zeit", "backup_tage", "smtp_host", "smtp_port", "smtp_user",
                   "smtp_absender", "pruef_intervall", "erinnerung_wochentag", "erinnerung_zeit",
                   "unterweisung_intervall", "aufbewahrung_jahre"]) form.elements[k].value = e[k] || "";
  form.elements.smtp_tls.value = e.smtp_tls || "starttls";
  form.elements.smtp_passwort.value = "";
  form.elements.smtp_passwort.placeholder = e.smtp_passwort_gesetzt ? "••••••••" : "";
  $("#smtp-pw-hinweis").textContent = e.smtp_passwort_gesetzt ? "(gespeichert – leer lassen = unverändert)" : "(wird verschlüsselt gespeichert)";
  zeigeBackupStatus(e.backup_status);
  form.querySelector(".form-error").hidden = true;
  state.firmenlogo = e.firmenlogo;
  const img = $("#firmenlogo-vorschau");
  img.hidden = !e.firmenlogo;
  if (e.firmenlogo) img.src = `/api/logo/firma?v=${state.logoVersion}`;
  $("#firmenlogo-leer").hidden = e.firmenlogo;
  $("#btn-firmenlogo-weg").hidden = !e.firmenlogo;
  $("#mail-hinweis").textContent = !e.mail_eingerichtet
    ? "Achtung: Der E-Mail-Versand ist nicht eingerichtet, es werden keine Berichte verschickt."
    : e.mail_quelle === "app"
      ? "E-Mail-Versand ist eingerichtet (Werte unten)."
      : "E-Mail-Versand ist über die .env-Datei des Servers eingerichtet. Werte unten eintragen, um sie hier zu verwalten.";
}

$("#form-einstellungen").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  try {
    await api("einstellungen", { method: "PUT", json: Object.fromEntries(new FormData(form)) });
    form.querySelector(".form-error").hidden = true;
    toast("Einstellungen gespeichert");
    ladeEinstellungen().catch(() => {});
  } catch (err) {
    form.querySelector(".form-error").textContent = err.message;
    form.querySelector(".form-error").hidden = false;
  }
});

// ---------- Erinnerung testen ----------

$("#btn-erinnerung").addEventListener("click", async (e) => {
  const knopf = e.currentTarget;
  const form = $("#form-einstellungen");
  knopf.disabled = true;
  try {
    await api("einstellungen", { method: "PUT", json: Object.fromEntries(new FormData(form)) });
    const r = await api("erinnerung-senden", { method: "POST", json: {} });
    form.querySelector(".form-error").hidden = true;
    toast(`Übersicht an ${r.an.join(", ")} gesendet`);
  } catch (err) {
    form.querySelector(".form-error").textContent = err.message;
    form.querySelector(".form-error").hidden = false;
  } finally {
    knopf.disabled = false;
  }
});

// ---------- Mailserver testen ----------

$("#btn-mail-test").addEventListener("click", async (e) => {
  const knopf = e.currentTarget;
  const form = $("#form-einstellungen");
  knopf.disabled = true;
  knopf.textContent = "Teste …";
  try {
    const r = await api("mail-test", { method: "POST", json: Object.fromEntries(new FormData(form)) });
    form.querySelector(".form-error").hidden = true;
    toast(`Verbindung zu ${r.server} klappt – Speichern nicht vergessen`);
  } catch (err) {
    form.querySelector(".form-error").textContent = err.message;
    form.querySelector(".form-error").hidden = false;
  } finally {
    knopf.disabled = false;
    knopf.textContent = "Verbindung testen";
  }
});

// ---------- Tägliches Backup ----------

function zeigeBackupStatus(s) {
  const box = $("#backup-status");
  if (!s) { box.innerHTML = ""; return; }
  const l = s.letztes;
  const letztes = l
    ? `Letztes Backup: ${new Date(l.zeit).toLocaleString("de-DE", { dateStyle: "medium", timeStyle: "short" })}
       – ${esc(l.datei)} (${Math.max(1, Math.round(l.groesse / 1024))} KB, ${esc(l.anlass)})`
    : "Noch kein Backup erstellt.";
  box.innerHTML = `
    <p class="${s.ok ? "ok" : "warn"}">${s.ok ? "✓" : "⚠"} ${esc(s.text)}</p>
    <p class="muted small">${letztes}</p>
    ${s.fehler ? `<p class="warn small">Letzter Fehler: ${esc(s.fehler)}</p>` : ""}`;
  $("#btn-backup-einrichten").hidden = !s.kann_einrichten;
}

async function backupAktion(pfad, knopf, meldung) {
  const form = $("#form-einstellungen");
  knopf.disabled = true;
  try {
    // Erst speichern, damit ein gerade geändertes Ziel gilt
    await api("einstellungen", { method: "PUT", json: Object.fromEntries(new FormData(form)) });
    const r = await api(pfad, { method: "POST" });
    zeigeBackupStatus(r.status);
    form.querySelector(".form-error").hidden = true;
    toast(meldung(r));
  } catch (err) {
    form.querySelector(".form-error").textContent = err.message;
    form.querySelector(".form-error").hidden = false;
    api("einstellungen").then((e) => zeigeBackupStatus(e.backup_status)).catch(() => {});
  } finally {
    knopf.disabled = false;
  }
}

$("#btn-backup-jetzt").addEventListener("click", (e) =>
  backupAktion("backup", e.currentTarget, (r) => `Backup erstellt: ${r.backup.datei}`));

$("#btn-backup-einrichten").addEventListener("click", (e) => {
  const ziel = $("#form-einstellungen").elements.backup_ziel.value;
  if (!confirm(`${ziel} als Backup-Ziel einrichten?\n\nNur bestätigen, wenn das Netzlaufwerk dort wirklich eingebunden ist – sonst landen die Backups auf der lokalen Platte.`)) return;
  backupAktion("backup/ziel-einrichten", e.currentTarget, () => "Backup-Ziel eingerichtet");
});

// ---------- Standardbemerkungen (Admin) ----------

function zeigeBemerkungenAdmin() {
  const form = $("#form-bemerkungen");
  form.bemerkungen.value = state.config.bemerkungen.join("\n");
  form.querySelector(".form-error").hidden = true;
}

$("#form-bemerkungen").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  try {
    const res = await api("bemerkungen", { method: "PUT", json: { bemerkungen: form.bemerkungen.value.split("\n") } });
    state.config.bemerkungen = res.bemerkungen;
    renderBemerkungen();
    zeigeBemerkungenAdmin();
    toast(`${res.bemerkungen.length} Standardbemerkungen gespeichert`);
  } catch (err) {
    form.querySelector(".form-error").textContent = err.message;
    form.querySelector(".form-error").hidden = false;
  }
});

$("#btn-bericht-test").addEventListener("click", async (e) => {
  const knopf = e.target;
  knopf.disabled = true;
  try {
    const res = await api("bericht-senden", { method: "POST", json: {} });
    toast(`Testmail mit Jahresbericht an ${res.an.join(", ")} gesendet`);
  } catch (err) {
    toast(err.message, "warn");
  } finally {
    knopf.disabled = false;
  }
});

$("#btn-firmenlogo-weg").addEventListener("click", async () => {
  if (!confirm("Firmenlogo entfernen?")) return;
  await api("logo/firma", { method: "DELETE" });
  ladeEinstellungen();
});

const leseAlsDataUrl = (datei) =>
  new Promise((ok, fehler) => {
    const r = new FileReader();
    r.onload = () => ok(r.result);
    r.onerror = () => fehler(new Error("Datei konnte nicht gelesen werden"));
    r.readAsDataURL(datei);
  });

document.addEventListener("change", async (e) => {
  const input = e.target.closest("[data-logo-upload]");
  if (!input || !input.files[0]) return;
  const datei = input.files[0];
  input.value = "";
  const pfad = input.dataset.logoUpload === "kss" ? `logo/kss/${input.dataset.id}` : "logo/firma";
  try {
    await api(pfad, { method: "PUT", json: { daten: await leseAlsDataUrl(datei) } });
    state.logoVersion = Date.now();
    toast("Logo gespeichert");
    if (input.dataset.logoUpload === "kss") ladeStammdaten();
    else ladeEinstellungen();
  } catch (err) {
    toast(err.message, "warn");
  }
});

// ---------- Datenblätter ----------

function groesse(bytes) {
  return bytes >= 1024 * 1024 ? `${fmt(bytes / 1024 / 1024, 1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} kB`;
}

function datenblattLink(d) {
  return `<a href="/api/datenblaetter/${d.id}" target="_blank" rel="noopener" class="datenblatt-link">📄 ${esc(d.dateiname)}</a>`;
}

function renderDatenblaetter() {
  const dlg = $("#dlg-datenblaetter");
  const k = state.kss.find((x) => x.id === Number(dlg.dataset.kss));
  if (!k) return dlg.close();
  $("#datenblaetter-titel").textContent = `Datenblätter ${[k.hersteller, k.name].filter(Boolean).join(" ")}`;
  $("#datenblaetter-liste").innerHTML = k.datenblaetter.length
    ? k.datenblaetter
        .map(
          (d) => `<li>${datenblattLink(d)}
        <span class="muted small">${groesse(d.groesse)} · ${datumDE(d.hochgeladen.slice(0, 10))}${d.von ? ` · ${esc(d.von)}` : ""}</span>
        <button class="icon danger" data-datenblatt-weg="${d.id}" title="Löschen" aria-label="Datenblatt löschen">✕</button></li>`
        )
        .join("")
    : '<li class="empty">Noch keine Datenblätter.</li>';
}

document.addEventListener("click", async (e) => {
  const oeffnen = e.target.closest("[data-datenblaetter]");
  if (oeffnen) {
    $("#dlg-datenblaetter").dataset.kss = oeffnen.dataset.datenblaetter;
    renderDatenblaetter();
    $("#dlg-datenblaetter").showModal();
    return;
  }
  const weg = e.target.closest("[data-datenblatt-weg]");
  if (weg) {
    if (!confirm("Datenblatt löschen?")) return;
    try {
      await api(`datenblaetter/${weg.dataset.datenblattWeg}`, { method: "DELETE" });
      await ladeStammdaten();
      renderDatenblaetter();
      toast("Datenblatt gelöscht");
    } catch (err) {
      toast(err.message, "warn");
    }
  }
});

$("#datenblatt-upload").addEventListener("change", async (e) => {
  const dateien = [...e.target.files];
  e.target.value = "";
  const kssId = $("#dlg-datenblaetter").dataset.kss;
  let ok = 0;
  for (const datei of dateien) {
    try {
      const res = await fetch(`/api/datenblaetter?kss_id=${kssId}&name=${encodeURIComponent(datei.name)}`, {
        method: "POST", headers: { "X-KSS": "1", "Content-Type": "application/pdf" }, body: datei,
      });
      if (!res.ok) throw new Error((await res.json().catch(() => ({}))).fehler || `Fehler ${res.status}`);
      ok++;
    } catch (err) {
      toast(`${datei.name}: ${err.message}`, "warn");
    }
  }
  await ladeStammdaten();
  renderDatenblaetter();
  if (ok) toast(ok === 1 ? "Datenblatt gespeichert" : `${ok} Datenblätter gespeichert`);
});

// ---------- Import ----------

async function leseDatei(datei) {
  const buf = await datei.arrayBuffer();
  // Excel speichert CSV oft als Windows-1252; UTF-8 zuerst versuchen
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(buf);
  } catch {
    return new TextDecoder("windows-1252").decode(buf);
  }
}

$("#import-datei").addEventListener("change", async (e) => {
  const datei = e.target.files[0];
  e.target.value = "";
  if (!datei) return;
  const box = $("#import-ergebnis");
  box.hidden = false;
  try {
    const inhalt = await leseDatei(datei);
    const probe = await api("import?probelauf=1", { method: "POST", body: inhalt });
    const fehlerListe = probe.fehler.length
      ? `<details open><summary>${probe.fehler.length} Zeile(n) mit Fehlern – werden übersprungen</summary><ul>${probe.fehler
          .slice(0, 50)
          .map((f) => `<li>Zeile ${f.zeile}: ${esc(f.fehler)}</li>`)
          .join("")}</ul>${probe.fehler.length > 50 ? "<p>…</p>" : ""}</details>`
      : "";
    box.innerHTML = `<p><b>${esc(datei.name)}</b>: ${probe.importiert} Messung(en) bereit zum Import.</p>${fehlerListe}
      <div class="actions">${probe.importiert ? '<button class="primary" id="btn-import-ok">Jetzt importieren</button>' : ""}
      <button class="ghost" id="btn-import-abbruch">Abbrechen</button></div>`;
    $("#btn-import-abbruch").onclick = () => (box.hidden = true);
    const ok = $("#btn-import-ok");
    if (ok)
      ok.onclick = async () => {
        const res = await api("import", { method: "POST", body: inhalt });
        box.innerHTML = `<div class="banner ok">${res.importiert} Messung(en) importiert.</div>`;
        toast("Import abgeschlossen");
      };
  } catch (err) {
    box.innerHTML = `<div class="banner warn">${esc(err.message)}</div>`;
  }
});

// ---------- Anmeldung ----------

function zeigeLogin(form, werte = {}, hinweis = "") {
  $("#app").hidden = true;
  $("#login-screen").hidden = false;
  $$("#user-popup, dialog[open]").forEach((d) => (d.close ? d.close() : (d.hidden = true)));
  $$("[data-login]").forEach((f) => (f.hidden = f.dataset.login !== form));
  const f = $(`[data-login="${form}"]`);
  f.querySelector(".form-error").hidden = true;
  const erfolg = f.querySelector("[data-erfolg]");
  if (erfolg) erfolg.hidden = true;
  for (const [k, v] of Object.entries(werte)) {
    if (f.elements[k]) f.elements[k].value = v;
    const el = f.querySelector(`[data-feld="${k}"]`);
    if (el) el.textContent = v;
  }
  if (hinweis && hinweis !== "Bitte anmelden") {
    f.querySelector(".form-error").textContent = hinweis;
    f.querySelector(".form-error").hidden = false;
  }
  f.querySelector("input:not([type=hidden]):not([value])")?.focus();
}

// Nach der Inaktivitätszeit die offene App von selbst auf die Anmeldung schalten,
// damit keine Daten auf einem liegengelassenen Gerät sichtbar bleiben (der Server meldet ebenfalls ab)
setInterval(() => {
  const grenze = (state.config?.inaktiv_minuten || 180) * 60000;
  if (state.ich && !$("#app").hidden && Date.now() - (state.letzteAktivitaet || Date.now()) > grenze) {
    api("me").catch((err) => zeigeLogin("login", {}, err.message));
  }
}, 60000);

// Nach Zurücksetzen durch einen Admin: neues Passwort ist Pflicht, vorher sperrt der Server alles andere
function zeigePasswortPflicht() {
  const dlg = $("#dlg-pw");
  dlg.dataset.pflicht = "1";
  $("#pw-titel").textContent = "Neues Passwort vergeben";
  $("#pw-alt-label").textContent = "Einmal-Passwort";
  $("#pw-pflicht-hinweis").hidden = false;
  $("#pw-abbrechen").hidden = true;
  $("#form-pw").reset();
  $("#form-pw .form-error").hidden = true;
  dlg.showModal();
}
$("#dlg-pw").addEventListener("cancel", (e) => {
  if (e.currentTarget.dataset.pflicht) e.preventDefault();  // Escape schließt den Pflicht-Dialog nicht
});
$("#btn-einmal-kopieren").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("#einmal-passwort").textContent);
    toast("Einmal-Passwort kopiert");
  } catch {
    toast("Kopieren nicht möglich – bitte abschreiben", "warn");
  }
});

// ---------- Fehler melden / Verbesserungsvorschlag ----------

$("#btn-feedback").addEventListener("click", () => {
  $("#user-popup").hidden = true;
  const form = $("#form-feedback");
  form.querySelector(".form-error").hidden = true;
  $("#dlg-feedback").showModal();
  form.titel.focus();
});

$("#form-feedback").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const fehler = form.querySelector(".form-error");
  const knopf = form.querySelector("button[type=submit]");
  const daten = { art: form.art.value, titel: form.titel.value, text: form.text.value };
  if (!daten.titel.trim() || !daten.text.trim()) {
    fehler.textContent = "Bitte Titel und Beschreibung ausfüllen";
    fehler.hidden = false;
    return;
  }
  if (form.technik.checked) {
    daten.technik = {
      Ansicht: location.hash || "#messung",
      Bildschirm: `${window.innerWidth}×${window.innerHeight}`,
      "Als App installiert": matchMedia("(display-mode: standalone)").matches ? "ja" : "nein",
    };
  }
  knopf.disabled = true;
  try {
    await api("feedback", { method: "POST", json: daten });
    form.reset();
    $("#dlg-feedback").close();
    toast("Danke! Deine Meldung wurde gesendet.");
  } catch (err) {
    fehler.textContent = err.message;
    fehler.hidden = false;
  } finally {
    knopf.disabled = false;
  }
});

// ---------- Zwei-Faktor-Anmeldung ----------

async function zeigeZweiFaktor(pflicht = false) {
  const dlg = $("#dlg-2fa");
  dlg.dataset.pflicht = pflicht ? "1" : "";
  $("#zf-pflicht").hidden = !pflicht;
  dlg.dataset.fertig = "";
  // Im Pflicht-Modus statt „Schließen“ nur „Abmelden“, damit man nicht festhängt
  $("#zf-schliessen").textContent = pflicht ? "Abmelden" : "Schließen";
  ["#zf-status", "#zf-einrichten", "#zf-notfall"].forEach((s) => ($(s).hidden = true));
  if (!dlg.open) dlg.showModal();
  if (pflicht) return starteZweiFaktorEinrichtung();
  const s = await api("2fa");
  $("#zf-status").hidden = false;
  $("#zf-status-text").innerHTML = s.aktiv
    ? `Die Zwei-Faktor-Anmeldung ist <b>aktiv</b>. Übrige Notfall-Codes: ${s.notfallcodes_uebrig}.`
    : "Die Zwei-Faktor-Anmeldung ist <b>nicht eingerichtet</b>. Beim Anmelden wird dann zusätzlich ein Code aus einer Authenticator-App abgefragt.";
  $("#form-2fa-aus").hidden = !s.aktiv || s.pflicht;
  $("#btn-2fa-starten").hidden = s.aktiv;
}

async function starteZweiFaktorEinrichtung() {
  try {
    const r = await api("2fa/start", { method: "POST", json: {} });
    $("#zf-status").hidden = true;
    $("#zf-einrichten").hidden = false;
    $("#zf-qr").innerHTML = r.qr;
    $("#zf-geheimnis").textContent = r.geheimnis;
    $("#form-2fa-bestaetigen").reset();
    $("#form-2fa-bestaetigen .form-error").hidden = true;
    $("#form-2fa-bestaetigen").code.focus();
  } catch (err) {
    toast(err.message, "warn");
  }
}

$("#btn-2fa").addEventListener("click", () => {
  $("#user-popup").hidden = true;
  zeigeZweiFaktor(false);
});
$("#btn-2fa-starten").addEventListener("click", starteZweiFaktorEinrichtung);
$("#zf-schliessen").addEventListener("click", async () => {
  const dlg = $("#dlg-2fa");
  if (dlg.dataset.pflicht && dlg.dataset.fertig) return location.reload();
  if (dlg.dataset.pflicht) {
    await api("logout", { method: "POST", json: {} }).catch(() => {});
    return location.replace(location.pathname);
  }
  dlg.close();
});
$("#dlg-2fa").addEventListener("cancel", (e) => {
  if (e.currentTarget.dataset.pflicht) e.preventDefault();
});

$("#form-2fa-bestaetigen").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fehler = e.target.querySelector(".form-error");
  try {
    const r = await api("2fa/bestaetigen", { method: "POST", json: { code: e.target.code.value } });
    $("#zf-einrichten").hidden = true;
    $("#zf-notfall").hidden = false;
    $("#zf-codes").textContent = r.notfallcodes.join("\n");
    $("#dlg-2fa").dataset.fertig = "1";
    $("#zf-schliessen").textContent = "Fertig";
  } catch (err) {
    fehler.textContent = err.message;
    fehler.hidden = false;
  }
});

$("#btn-2fa-codes-kopieren").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("#zf-codes").textContent);
    toast("Notfall-Codes kopiert");
  } catch {
    toast("Kopieren nicht möglich – bitte abschreiben", "warn");
  }
});

$("#form-2fa-aus").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("2fa/aus", { method: "POST", json: { passwort: e.target.passwort.value } });
    e.target.reset();
    toast("Zwei-Faktor-Anmeldung ausgeschaltet");
    zeigeZweiFaktor(false);
  } catch (err) {
    toast(err.message, "warn");
  }
});

async function starteApp(ich) {
  state.ich = ich;
  if (ich.muss_aendern || ich.zwei_faktor_fehlt) {
    $("#user-chip").textContent = ich.username;
    $("#login-screen").hidden = true;
    $("#app").hidden = false;
    return ich.muss_aendern ? zeigePasswortPflicht() : zeigeZweiFaktor(true);
  }

  document.body.classList.toggle("ist-admin", ich.admin);
  document.body.classList.toggle("darf-berichte", ich.berichte);
  document.body.classList.toggle("darf-routine", ich.routine);
  $("#user-chip").textContent = ich.username;
  $("#login-screen").hidden = true;
  $("#app").hidden = false;
  if (!state.config) {
    state.config = await api("config");
    renderGruende();
    renderSicht();
    renderBemerkungen();
    resetMessung();
  }
  await ladeStammdaten();
  if (ich.routine) await ladeRundgang().catch(() => {});
  oeffneZiel();
}

// Ziel aus der Adresse, z. B. vom QR-Etikett: #messung?maschine=CNC-17013
function oeffneZiel() {
  const [ziel, abfrage] = location.hash.slice(1).split("?");
  zeigeView(["messung", "verlauf", "admin", "routine"].includes(ziel) ? ziel : "messung");
  const ap = new URLSearchParams(abfrage || "").get("maschine");
  if (!ap) return;
  const m = state.maschinen.find((x) => x.arbeitsplatz.toLowerCase() === ap.trim().toLowerCase());
  if (!m) return toast(`Maschine ${ap} ist nicht angelegt`, "warn");
  // Läuft ein Rundgang und ist die Maschine darin noch offen: direkt als Routinemessung erfassen
  if (state.ich?.routine && state.rundgang?.maschinen.some((x) => x.maschine_id === m.id && x.status === "offen")) {
    return messeImRundgang(m.id);
  }
  zeigeView("messung");
  if (state.sichtbar && !state.sichtbar.includes(m.id)) {
    api("freischalten", { method: "POST", json: { maschine_id: m.id } }).then(aktualisiereSichtbar).catch(() => {});
  }
  const sel = $("#form-messung").maschine_id;
  sel.value = m.id;
  sel.dispatchEvent(new Event("change", { bubbles: true }));
  toast(`Neue Messung für ${m.arbeitsplatz} – ${m.name}`);
}

// QR-Code gescannt, während die App schon offen ist
window.addEventListener("hashchange", () => {
  if (state.ich && location.hash.includes("?maschine=")) oeffneZiel();
});

async function meldeAn() {
  const { benutzer, version } = await api("me");
  pruefeVersion(version);
  await starteApp(benutzer);
}

// Läuft noch eine ältere Oberfläche aus dem Cache, einmal neu laden
function pruefeVersion(version) {
  const geladen = document.documentElement.dataset.version;
  if (!version || version === geladen) return;
  try {
    if (sessionStorage.getItem("kss-neu-geladen") === version) return;
    sessionStorage.setItem("kss-neu-geladen", version);
  } catch {
    return;
  }
  location.reload();
}

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
}

// Gemeinsame Fehlerbehandlung der Anmelde-Formulare
function loginForm(id, aktion) {
  const form = $(id);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fehler = form.querySelector(".form-error");
    const knopf = form.querySelector("button[type=submit]");
    fehler.hidden = true;
    knopf.disabled = true;
    try {
      await aktion(Object.fromEntries(new FormData(form)), form);
    } catch (err) {
      fehler.textContent = err.message;
      fehler.hidden = false;
    } finally {
      knopf.disabled = false;
    }
  });
}

loginForm("#form-login", async (daten, form) => {
  const res = await api("login", { method: "POST", json: daten });
  form.passwort.value = "";
  if (res.erst_passwort) return zeigeLogin("erst", { username: res.username });
  if (res.zweiter_faktor) return zeigeLogin("code", { token: res.token, code: "" });
  await starteApp(res.benutzer);
});

loginForm("#form-code", async (daten, form) => {
  const res = await api("login-code", { method: "POST", json: daten });
  form.reset();
  await starteApp(res.benutzer);
});

loginForm("#form-erst", async (daten, form) => {
  await api("erst-passwort", { method: "POST", json: daten });
  form.reset();
  await meldeAn();
  toast("Passwort gespeichert – willkommen!");
});

loginForm("#form-vergessen", async (daten, form) => {
  await api("passwort-vergessen", { method: "POST", json: daten });
  form.querySelector("[data-erfolg]").hidden = false;
});

loginForm("#form-reset", async (daten, form) => {
  const res = await api("passwort-reset", { method: "POST", json: daten });
  form.reset();
  history.replaceState(null, "", location.pathname);
  // Mit Zwei-Faktor reicht der Mail-Link nicht: normal mit Passwort und Code anmelden
  if (res.anmelden) return zeigeLogin("login", {}, "Passwort gespeichert. Bitte jetzt mit Passwort und Code aus der App anmelden.");
  await meldeAn();
  toast("Neues Passwort gespeichert");
});

$$("[data-zu]").forEach((b) =>
  b.addEventListener("click", () => {
    const kennung = $("#form-login").username.value;
    zeigeLogin(b.dataset.zu, b.dataset.zu === "vergessen" ? { kennung } : {});
  })
);

$("#user-chip").addEventListener("click", (e) => {
  e.stopPropagation();
  const popup = $("#user-popup");
  popup.hidden = !popup.hidden;
  $("#user-chip").setAttribute("aria-expanded", !popup.hidden);
});
document.addEventListener("click", () => ($("#user-popup").hidden = true));

$("#btn-logout").addEventListener("click", async () => {
  await api("logout", { method: "POST", json: {} }).catch(() => {});
  location.replace(location.pathname);
});

$("#btn-pw-aendern").addEventListener("click", () => {
  const form = $("#form-pw");
  form.reset();
  form.querySelector(".form-error").hidden = true;
  $("#dlg-pw").showModal();
});

$("#form-pw").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  try {
    await api("passwort-aendern", { method: "POST", json: Object.fromEntries(new FormData(form)) });
    if ($("#dlg-pw").dataset.pflicht) return location.reload();  // jetzt mit neuem Passwort normal starten
    $("#dlg-pw").close();
    toast("Passwort geändert");
  } catch (err) {
    form.querySelector(".form-error").textContent = err.message;
    form.querySelector(".form-error").hidden = false;
  }
});

// ---------- Start ----------

(async function start() {
  const reset = location.hash.match(/^#reset=([\w-]+)/);
  if (reset) return zeigeLogin("reset", { token: reset[1] });
  try {
    await meldeAn();
  } catch (err) {
    if (err.status === 401) return zeigeLogin("login", {}, err.message);
    document.body.insertAdjacentHTML("afterbegin", `<div class="banner warn">Server nicht erreichbar: ${esc(err.message)}</div>`);
  }
})();
