"""Dashboard web locale per la gestione operativa dello scadenzario.

Server HTTP in sola libreria standard: gira in locale, nessun dato esce dal
computer. Avvio: python3 -m revisioni web
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import db as database
from . import impostazioni, in_arrivo, invii, sms
from .scadenze import calcola_scadenze, da_contattare, raggruppa_veicoli_cliente

_lock = threading.Lock()

PAGINA = """<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Gestione Revisioni</title>
<style>
  * { box-sizing: border-box; }
  body { font-family: -apple-system, "Segoe UI", Roboto, sans-serif; margin: 0; background: #f2f3f5; color: #1c1e21; }
  header { background: #23395d; color: #fff; padding: 12px 20px; display: flex; align-items: center; gap: 18px; flex-wrap: wrap; }
  header h1 { font-size: 17px; margin: 0; }
  .chip { background: rgba(255,255,255,.14); border-radius: 14px; padding: 4px 12px; font-size: 13px; }
  .chip b { font-size: 15px; }
  nav { background: #fff; padding: 0 20px; border-bottom: 1px solid #ddd; display: flex; gap: 4px; }
  nav button { border: none; background: none; padding: 12px 16px; font-size: 14px; cursor: pointer; border-bottom: 3px solid transparent; }
  nav button.attivo { border-bottom-color: #23395d; font-weight: 600; }
  #btn-nuovo { border: none; border-radius: 8px; padding: 8px 14px; cursor: pointer; background: #2e9d5b; color: #fff; font-weight: 700; font-size: 15px; margin-right: 8px; }
  #banner-arrivo { display:none; background:#fff8e1; border:1px solid #e8b400; border-radius:8px; margin:10px 16px; padding:10px 14px; }
  #banner-arrivo .file { display:flex; gap:10px; align-items:center; padding:6px 0; border-top:1px solid #f0e2a8; flex-wrap:wrap; }
  #banner-arrivo .file:first-of-type { border-top:none; }
  #banner-arrivo .info { flex:1; min-width:220px; }
  #banner-arrivo .avviso { color:#b3261e; font-size:12px; }
  dialog#dlg-assegna { border:none; border-radius:12px; padding:20px 24px; width:min(560px,94vw); box-shadow:0 8px 30px rgba(0,0,0,.3); }
  dialog#dlg-assegna::backdrop { background:rgba(0,0,0,.4); }
  dialog#dlg-riepilogo { border:none; border-radius:12px; padding:20px 24px; width:min(520px,94vw); box-shadow:0 8px 30px rgba(0,0,0,.3); }
  dialog#dlg-riepilogo::backdrop { background:rgba(0,0,0,.4); }
  dialog#dlg-riepilogo table { border-collapse:collapse; width:100%; margin:8px 0 14px; }
  dialog#dlg-riepilogo td { padding:5px 8px; border-bottom:1px solid #eee; }
  dialog#dlg-riepilogo td:last-child { text-align:right; font-weight:600; }
  dialog#dlg-nuovo { border: none; border-radius: 12px; padding: 20px 24px; width: min(520px, 94vw); box-shadow: 0 8px 30px rgba(0,0,0,.3); }
  dialog#dlg-nuovo::backdrop { background: rgba(0,0,0,.4); }
  dialog#dlg-nuovo h3 { margin: 0 0 12px; }
  dialog#dlg-nuovo label { display: block; font-size: 12px; color: #555; margin-top: 10px; }
  dialog#dlg-nuovo input { width: 100%; box-sizing: border-box; padding: 8px 10px; border: 1px solid #ccc; border-radius: 6px; font-size: 14px; }
  dialog#dlg-nuovo .riga { display: flex; gap: 10px; }
  dialog#dlg-nuovo .riga > div { flex: 1; }
  dialog#dlg-nuovo fieldset { border: 1px solid #ddd; border-radius: 8px; margin: 12px 0 0; padding: 4px 12px 12px; }
  dialog#dlg-nuovo legend { font-size: 12px; font-weight: 600; color: #23395d; padding: 0 6px; }
  #nuovo-esito { margin-top: 10px; font-size: 13px; min-height: 18px; }
  main { padding: 16px 20px; max-width: 1400px; margin: 0 auto; }
  .filtri { display: flex; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; align-items: center; }
  .filtri button { border: 1px solid #ccc; background: #fff; border-radius: 14px; padding: 5px 12px; cursor: pointer; font-size: 13px; }
  .filtri button.attivo { background: #23395d; color: #fff; border-color: #23395d; }
  input[type=search] { padding: 8px 12px; border: 1px solid #ccc; border-radius: 8px; font-size: 14px; min-width: 260px; }
  table { width: 100%; border-collapse: collapse; background: #fff; border-radius: 8px; overflow: hidden; box-shadow: 0 1px 3px rgba(0,0,0,.08); }
  th, td { padding: 8px 10px; text-align: left; font-size: 13px; border-bottom: 1px solid #eee; vertical-align: top; }
  th { background: #fafbfc; font-size: 12px; text-transform: uppercase; letter-spacing: .03em; color: #555; }
  tr.SCADUTA td:first-child { border-left: 4px solid #cc4125; }
  tr.IN_SCADENZA td:first-child { border-left: 4px solid #e8b400; }
  tr.PROSSIMA td:first-child { border-left: 4px solid #6aa84f; }
  tr.DATI_MANCANTI td:first-child { border-left: 4px solid #9aa4b2; }
  .stato { font-weight: 700; font-size: 11px; }
  .SCADUTA .stato { color: #cc4125; } .IN_SCADENZA .stato { color: #9c7b00; } .PROSSIMA .stato { color: #38761d; }
  .DATI_MANCANTI .stato { color: #5b6673; }
  .azioni { display: flex; gap: 4px; flex-wrap: wrap; }
  .azioni button { border: 1px solid #ccc; background: #fff; border-radius: 6px; padding: 3px 8px; font-size: 12px; cursor: pointer; }
  .azioni button:hover { background: #eef2f8; }
  .badge { display: inline-block; font-size: 11px; border-radius: 10px; padding: 1px 8px; margin-top: 2px; }
  .b-lead { background: #d0e0f0; color: #1c4587; }
  .b-avviso { background: #fce5cd; color: #b45309; }
  .b-esito { background: #e0e0e0; color: #444; }
  .b-tel { background: #f4cccc; color: #7a1f1f; }
  .b-multi { background: #ff9800; color: #1c1e21; font-weight: 800; font-size: 12px; border: 2px solid #b45309; padding: 1px 9px; cursor: pointer; }
  .b-multi:hover { background: #ffb74d; }
  .b-sms-si { background: #d9ead3; color: #274e13; }
  .b-sms-no { background: #e0e0e0; color: #555; }
  .b-trattenuta { background: #f4cccc; color: #7a1f1f; font-weight: 600; }
  tr.trattenuta td { background: #fff4f4; }
  .avviso-box { background: #fff8e1; border: 1px solid #e8b400; border-radius: 8px; padding: 8px 12px; margin: 8px 0; font-size: 13px; white-space: pre-line; }
  dialog#dlg-vetture { border: none; border-radius: 12px; padding: 20px 24px; width: min(860px, 96vw); box-shadow: 0 8px 30px rgba(0,0,0,.3); }
  dialog#dlg-vetture::backdrop { background: rgba(0,0,0,.4); }
  dialog#dlg-vetture table { margin: 10px 0 14px; box-shadow: none; }
  .imp-box { background: #fff; border-radius: 8px; padding: 14px 18px; margin-bottom: 16px; box-shadow: 0 1px 3px rgba(0,0,0,.08); }
  .imp-box h3 { margin: 0 0 4px; font-size: 15px; }
  .imp-box textarea { width: 100%; min-height: 90px; padding: 8px 10px; border: 1px solid #ccc; border-radius: 6px; font: 14px/1.4 inherit; resize: vertical; }
  .imp-box button { border: 1px solid #ccc; background: #fff; border-radius: 6px; padding: 5px 10px; font-size: 13px; cursor: pointer; }
  .imp-box button.principale { background: #23395d; color: #fff; border-color: #23395d; font-weight: 600; }
  .imp-box button:disabled { opacity: .45; cursor: not-allowed; }
  .imp-segnaposto button { font-family: monospace; margin: 2px 4px 2px 0; background: #eef2f8; }
  .imp-anteprima { background: #f7f9fc; border: 1px dashed #9aa4b2; border-radius: 8px; padding: 10px 12px; margin-top: 8px; font-size: 14px; }
  .imp-anteprima .msg { font-weight: 600; margin: 4px 0; }
  .imp-errori { color: #b3261e; font-size: 13px; margin-top: 6px; white-space: pre-line; }
  .oltre { color: #b3261e; font-weight: 700; }
  .btn-tel { border: none; background: none; cursor: pointer; font-size: 13px; padding: 0 2px; opacity: .55; }
  .btn-tel:hover { opacity: 1; }
  .cliente-card { background: #fff; border-radius: 8px; padding: 12px 16px; margin-bottom: 10px; box-shadow: 0 1px 3px rgba(0,0,0,.08); }
  .muted { color: #777; font-size: 12px; }
  #note-conteggio { color: #555; font-size: 13px; margin: 8px 0; }
  .kpi-griglia { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 16px; }
  .kpi { background: #fff; border-radius: 8px; padding: 12px 18px; box-shadow: 0 1px 3px rgba(0,0,0,.08); min-width: 150px; }
  .kpi b { display: block; font-size: 26px; margin-top: 2px; }
  .kpi .muted { font-size: 12px; }
  .grafico-card { background: #fff; border-radius: 8px; padding: 14px 18px; box-shadow: 0 1px 3px rgba(0,0,0,.08); margin-bottom: 16px; }
  .grafico-card h3 { margin: 0 0 2px; font-size: 15px; }
  .grafico { display: flex; align-items: flex-end; gap: 2px; height: 150px; margin-top: 14px; }
  .colonna { flex: 1; min-width: 3px; display: flex; flex-direction: column; justify-content: flex-end; gap: 2px; height: 100%; cursor: default; }
  .colonna div:first-child { border-radius: 4px 4px 0 0; }
  .seg-nostri { background: #2a78d6; }
  .seg-esterni { background: #eb6834; }
  .colonna:hover div { filter: brightness(1.15); }
  .mesi { display: flex; gap: 2px; margin-top: 4px; }
  .mesi span { flex: 1; min-width: 3px; font-size: 10px; color: #777; text-align: left; overflow: visible; white-space: nowrap; }
  .legenda { display: flex; gap: 16px; font-size: 12px; color: #555; margin-top: 10px; }
  .legenda i { display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 5px; vertical-align: -1px; }
</style>
</head>
<body>
<header>
  <h1>🔧 Gestione Revisioni</h1>
  <span class="chip">⏰ Scadono questo mese <b id="k-mese">–</b></span>
  <span class="chip">📞 Chiamate (+1 mese) <b id="k-chiamate">–</b></span>
  <span class="chip">✉️ SMS da inviare (+2 mesi) <b id="k-sms">–</b></span>
  <span class="chip">🧊 Cold (mai contattati) <b id="k-cold">–</b></span>
  <span class="chip">📇 Dati mancanti <b id="k-dati">–</b></span>
  <span class="chip">🔄 Da recuperare <b id="k-recupero">–</b></span>
  <span class="chip">🎯 Lead Tcar <b id="k-lead">–</b></span>
  <span style="margin-left:auto">
    <button id="btn-nuovo" title="Inserisci un nuovo cliente con il suo veicolo" onclick="apriNuovoCliente()">＋ Nuovo cliente</button>
    <button id="btn-aggiorna" style="border:none;border-radius:8px;padding:8px 14px;cursor:pointer;background:#e8b400;color:#1c1e21;font-weight:600" onclick="document.getElementById('file-aggiorna').click()">⬆️ Aggiorna dati</button>
    <input type="file" id="file-aggiorna" multiple accept=".xlsx,.xls,.pdf" style="display:none">
  </span>
</header>
<nav>
  <button data-tab="chiamate" class="attivo">📞 Da chiamare</button>
  <button data-tab="recupero">🔄 Da recuperare</button>
  <button data-tab="cerca">🔍 Cerca cliente</button>
  <button data-tab="invii">📤 Invii</button>
  <button data-tab="stat">📊 Statistiche</button>
  <button data-tab="filtri">🧹 Filtri</button>
  <button data-tab="impostazioni">⚙️ Impostazioni</button>
  <button data-tab="aiuto">❓ Legenda</button>
</nav>
<div id="banner-arrivo"></div>
<dialog id="dlg-assegna">
  <h3 id="as-titolo">Cambia intestatario</h3>
  <div id="as-auto" class="muted"></div>
  <label style="display:block;font-size:12px;color:#555;margin-top:10px">Cerca nell'anagrafica clienti</label>
  <input id="as-cerca" placeholder="Nome, telefono o targa… (min 3 caratteri)" autocomplete="off" style="width:100%;padding:8px 10px;border:1px solid #ccc;border-radius:6px">
  <div id="as-risultati" style="max-height:240px;overflow:auto;margin:8px 0"></div>
  <fieldset style="border:1px solid #ddd;border-radius:8px;padding:6px 12px 12px"><legend style="font-size:12px;font-weight:600;color:#23395d">Cliente non presente: inseriscilo</legend>
    <input id="as-nome" placeholder="Nome e cognome / ragione sociale" style="width:100%;padding:8px 10px;border:1px solid #ccc;border-radius:6px;margin-bottom:6px">
    <input id="as-tel" placeholder="Telefono (facoltativo)" style="width:100%;padding:8px 10px;border:1px solid #ccc;border-radius:6px">
    <div style="margin-top:8px"><button onclick="assegnaANuovo()">＋ Crea cliente e assegna</button></div>
  </fieldset>
  <div style="margin-top:12px"><button onclick="document.getElementById('dlg-assegna').close()">Annulla</button></div>
</dialog>
<dialog id="dlg-riepilogo"><h3>✅ Importazione completata</h3><div id="riepilogo-corpo"></div>
  <button onclick="document.getElementById('dlg-riepilogo').close()">Chiudi</button></dialog>
<dialog id="dlg-vetture">
  <h3 id="vt-titolo">🚗 Vetture del cliente</h3>
  <div class="muted">Per default negli SMS (e nelle email) entra <b>solo la vettura più recente</b> del cliente. Per ogni vettura puoi scegliere a mano: <b>Automatico</b> (regola di default), <b>Sì</b> (ricevi l'SMS anche se non è la più recente) o <b>No</b> (mai SMS). Le liste di chiamata non cambiano: tutte le vetture restano chiamabili.</div>
  <table id="vt-tabella"><thead><tr><th>Vettura</th><th>Targa</th><th>Immatricolazione</th><th>Scadenza</th><th>Stato SMS</th><th>Scelta SMS</th></tr></thead><tbody></tbody></table>
  <button onclick="document.getElementById('dlg-vetture').close()">Chiudi</button>
</dialog>
<dialog id="dlg-nuovo">
  <form method="dialog" onsubmit="return false">
    <h3>＋ Nuovo cliente revisione</h3>
    <fieldset><legend>Cliente</legend>
      <label>Nome e cognome (o ragione sociale) *</label><input id="nc-nome" autocomplete="off">
      <div class="riga">
        <div><label>Telefono</label><input id="nc-tel" type="tel" autocomplete="off"></div>
        <div><label>Email</label><input id="nc-email" type="email" autocomplete="off"></div>
      </div>
    </fieldset>
    <fieldset><legend>Veicolo</legend>
      <div class="riga">
        <div><label>Targa *</label><input id="nc-targa" autocomplete="off" style="text-transform:uppercase"></div>
        <div><label>Telaio (facoltativo)</label><input id="nc-telaio" autocomplete="off" style="text-transform:uppercase"></div>
      </div>
      <div class="riga">
        <div><label>Marca</label><input id="nc-marca" autocomplete="off"></div>
        <div><label>Modello</label><input id="nc-modello" autocomplete="off"></div>
      </div>
      <div class="riga">
        <div><label>Data immatricolazione</label><input id="nc-imm" type="date"></div>
        <div><label>Data ultima revisione</label><input id="nc-rev" type="date"></div>
      </div>
      <div class="muted" style="font-size:12px;margin-top:6px">* Serve almeno una delle due date: la prossima scadenza si calcola da lì.</div>
    </fieldset>
    <div id="nuovo-esito"></div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:12px">
      <button type="button" onclick="document.getElementById('dlg-nuovo').close()">Annulla</button>
      <button type="button" id="nc-salva" style="background:#2e9d5b;color:#fff;border:none;border-radius:6px;padding:8px 16px;font-weight:600;cursor:pointer" onclick="salvaNuovoCliente(false)">Salva</button>
    </div>
  </form>
</dialog>
<main>
  <section id="tab-chiamate">
    <div class="filtri">
      <button data-f="MESE_CORRENTE" class="attivo">⏰ Scadono questo mese</button>
      <button data-f="CHIAMATA">📞 Da chiamare (+1 mese)</button>
      <button data-f="SMS">✉️ SMS (+2 mesi)</button>
      <button data-f="COLD">🧊 Cold (mai contattati)</button>
      <button data-f="RISCALDA">♻️ Riscalda clienti</button>
      <button data-f="DATI">📇 Dati mancanti</button>
      <button data-f="LEAD">🎯 Con lead Tcar</button>
      <button data-f="MULTI" title="Clienti con più di un veicolo attivo">🚗 Più veicoli</button>
      <label style="font-size:13px">📅 Vai al mese: <input type="month" id="mese-futuro"></label>
      <input type="search" id="cerca-chiamate" placeholder="Filtra questa lista per nome, targa, telaio…">
      <span id="avviso-ricerca" class="muted" style="display:none;font-size:12px">cerca solo nella lista qui sotto — per trovare un cliente in tutto l'archivio usa <a href="#" onclick="document.querySelector('[data-tab=cerca]').click();return false">🔍 Cerca cliente</a></span>
      <span id="strumenti-sms" style="display:none">
        <button onclick="scaricaSms(false)">⬇️ Scarica lista SMS (smscafè)</button>
        <button onclick="segnaSms(false)">✔️ Segna tutti come inviati</button>
      </span>
      <span id="strumenti-arretrato" style="display:none">
        <button onclick="scaricaSms(true)">⬇️ Scarica SMS campagna arretrato</button>
        <button onclick="segnaSms(true)">✔️ Segna campagna inviata</button>
      </span>
    </div>
    <div id="note-conteggio"></div>
    <div id="barra-selezione" style="display:none;background:#23395d;color:#fff;border-radius:8px;padding:8px 14px;margin-bottom:10px">
      <b><span id="n-selezionati">0</span> selezionati</b>
      <button onclick="aggiungiACoda('sms')" style="margin-left:12px">✉️ Metti in coda SMS</button>
      <button onclick="aggiungiACoda('brevo')" style="margin-left:6px">📧 Metti in coda Brevo</button>
      <button onclick="SELEZIONE.clear(); mostraChiamate()" style="margin-left:6px">Annulla selezione</button>
    </div>
    <table id="tabella-chiamate">
      <thead><tr><th><input type="checkbox" id="sel-tutti" title="Seleziona tutti i visibili"></th><th>Stato</th><th>Scadenza</th><th>Immatricolazione</th><th>Cliente</th><th>Telefono</th><th>Veicolo</th><th>Segnalazioni</th><th>Azioni</th></tr></thead>
      <tbody></tbody>
    </table>
  </section>
  <section id="tab-recupero" style="display:none">
    <div id="note-recupero" class="muted" style="margin-bottom:8px">Clienti storici rimasti senza veicolo in scadenzario: chiedere che auto guidano ora.</div>
    <table id="tabella-recupero">
      <thead><tr><th>Cliente</th><th>Telefono</th><th>Ultimo veicolo</th><th>Targa / Telaio</th><th>Motivo</th><th>Quando / Fonte</th><th>Azioni</th></tr></thead>
      <tbody></tbody>
    </table>
  </section>
  <section id="tab-invii" style="display:none">
    <h3 style="margin:6px 0">✉️ Coda SMS (smscafè) — <span id="n-coda-sms">0</span> in coda<span id="n-trattenute-sms" class="badge b-trattenuta" style="margin-left:8px;display:none"></span></h3>
    <div id="avviso-testo-coda" class="avviso-box" style="display:none"></div>
    <div class="filtri">
      <button id="btn-invia-sms" style="display:none" onclick="inviaCoda('sms')">📨 Invia ora la coda SMS</button>
      <button id="btn-prova-sms" style="display:none" onclick="inviaProva('sms')">✉️ SMS di prova a un numero…</button>
      <button onclick="window.location='/api/coda.xlsx?canale=sms'">⬇️ Esporta Excel per smscafè</button>
      <button onclick="segnaCodaInviata('sms')">✔️ Segna coda inviata oggi</button>
      <button onclick="svuotaCoda('sms')">🗑 Svuota coda</button>
    </div>
    <table id="tabella-coda-sms" style="margin-bottom:26px"><thead><tr><th>Cliente</th><th>Telefono</th><th>Veicolo</th><th>Scadenza</th><th>In coda dal</th><th>Inviato il</th><th></th></tr></thead><tbody></tbody></table>
    <h3 style="margin:6px 0">📧 Coda Brevo (email) — <span id="n-coda-brevo">0</span> in coda<span id="n-trattenute-brevo" class="badge b-trattenuta" style="margin-left:8px;display:none"></span></h3>
    <div class="filtri">
      <button id="btn-invia-brevo" style="display:none" onclick="inviaCoda('brevo')">📧 Invia ora la coda Brevo</button>
      <button id="btn-prova-brevo" style="display:none" onclick="inviaProva('brevo')">✉️ Email di prova a un indirizzo…</button>
      <button id="btn-verifica-brevo" style="display:none" onclick="verificaBrevo()">🔌 Verifica connessione Brevo</button>
      <button onclick="window.location='/api/coda.csv?canale=brevo'">⬇️ Esporta CSV per Brevo</button>
      <button onclick="segnaCodaInviata('brevo')">✔️ Segna coda inviata oggi</button>
      <button onclick="svuotaCoda('brevo')">🗑 Svuota coda</button>
    </div>
    <table id="tabella-coda-brevo"><thead><tr><th>Cliente</th><th>Email</th><th>Veicolo</th><th>Scadenza</th><th>In coda dal</th><th>Inviato il</th><th></th></tr></thead><tbody></tbody></table>
  </section>
  <section id="tab-filtri" style="display:none">
    <h3 style="margin:6px 0">🏪 Punti vendita / segnalatori</h3>
    <div class="muted" style="margin-bottom:6px">Gli esclusi non compaiono in nessuna lista (i dati restano in archivio).</div>
    <table id="tabella-pv" style="margin-bottom:22px"><thead><tr><th>Codice</th><th>Descrizione</th><th>Veicoli</th><th>Stato</th><th>Azione</th></tr></thead><tbody></tbody></table>
    <h3 style="margin:6px 0">🚛 Flotte (clienti con 4+ veicoli attivi)</h3>
    <div class="muted" style="margin-bottom:6px">Le flotte sono escluse da SMS e liste chiamate.</div>
    <table id="tabella-flotte" style="margin-bottom:22px"><thead><tr><th>Cliente</th><th>Veicoli attivi</th><th>Stato</th><th>Azione</th></tr></thead><tbody></tbody></table>
    <h3 style="margin:6px 0">🚗 Sospetti doppioni veicolo (telaio da una fonte, targa da un'altra)</h3>
    <div class="muted" style="margin-bottom:6px">Stesso cliente (a meno di grafie diverse), stesso mese di immatricolazione: probabilmente è un veicolo solo. Unendoli, telaio, targa e telefono si ricompongono.</div>
    <table id="tabella-doppioni"><thead><tr><th>Cliente</th><th>Scheda con telaio</th><th>Scheda con targa</th><th>Azioni</th></tr></thead><tbody></tbody></table>
    <h3 style="margin:22px 0 6px">🚗 Veicoli duplicati (stessa targa o stesso telaio)</h3>
    <div class="muted" style="margin-bottom:6px">Lo stesso veicolo compare in più schede, anche con clienti diversi. Unendole resta una scheda sola: revisioni e storico seguono il veicolo, l'intestatario è quello dell'import più recente. I nuovi import li uniscono già da soli; qui trovi quelli arrivati prima.</div>
    <div style="margin-bottom:8px"><button id="btn-unisci-tutti" onclick="unisciTuttiDuplicati()">🔗 Unisci tutti i duplicati sicuri</button></div>
    <table id="tabella-conflitti"><thead><tr><th>Veicolo</th><th>Schede (intestatario — data import — file)</th><th>Azioni</th></tr></thead><tbody></tbody></table>
  </section>
  <section id="tab-cerca" style="display:none">
    <div class="filtri"><input type="search" id="cerca-cliente" placeholder="Nome, telefono, targa o telaio… (min 3 caratteri)"></div>
    <div id="risultati-cerca"></div>
  </section>
  <section id="tab-stat" style="display:none">
    <div id="stat-vuoto" class="muted" style="display:none">Nessun dato della linea revisioni: importa l'export PDF del portale Dekra con "⬆️ Aggiorna dati" (o da terminale: importa-dekra).</div>
    <div id="stat-contenuto" style="display:none">
      <div class="kpi-griglia" id="stat-kpi"></div>
      <div class="grafico-card">
        <h3>Revisioni fatte in linea, mese per mese</h3>
        <div class="muted" id="stat-mensile-nota"></div>
        <div class="grafico" id="graf-mensile"></div>
        <div class="mesi" id="mesi-mensile"></div>
        <div class="legenda"><span><i style="background:#2a78d6"></i>Parco nostro</span><span><i style="background:#eb6834"></i>Veicoli esterni</span></div>
      </div>
      <div class="grafico-card">
        <h3>Potenziale ritorni nei prossimi 12 mesi</h3>
        <div class="muted">Targhe già passate da noi la cui prossima revisione (ultima REGOLARE + 2 anni) cade nel mese indicato.</div>
        <div class="grafico" id="graf-potenziale"></div>
        <div class="mesi" id="mesi-potenziale"></div>
        <div class="legenda"><span><i style="background:#2a78d6"></i>Parco nostro</span><span><i style="background:#eb6834"></i>Veicoli esterni</span></div>
      </div>
      <details class="grafico-card"><summary style="cursor:pointer;font-size:14px">📋 Dati in tabella</summary>
        <table id="stat-tabella" style="margin-top:10px;box-shadow:none"><thead><tr><th>Mese</th><th>Revisioni fatte</th><th>di cui parco nostro</th><th>di cui esterni</th></tr></thead><tbody></tbody></table>
      </details>
    </div>
  </section>
  <section id="tab-impostazioni" style="display:none">
    <p class="muted" style="font-size:13px">Qui cambi i due testi degli SMS (normale e arretrato), con anteprima dal vivo. Credenziali e parametri degli invii e copie di sicurezza non si cambiano da qui.</p>
    <div id="imp-testo-normale" class="imp-box"></div>
    <div id="imp-testo-arretrato" class="imp-box"></div>
  </section>
  <section id="tab-aiuto" style="display:none">
    <p class="muted" style="font-size:13px">Cosa fanno i pulsanti, i filtri e i simboli della dashboard. Questa pagina è solo un promemoria: non modifica nulla.</p>

    <div class="cliente-card">
      <h3 style="margin:2px 0 8px">📞 I pulsanti "Azioni" (scheda Da chiamare)</h3>
      <p><b>Contattato</b> — registra che hai parlato col cliente. Il veicolo <b>resta</b> in lista: usalo quando richiamerai ancora.</p>
      <p><b>Appuntamento</b> — il cliente ha preso appuntamento: il veicolo <b>esce</b> dalle liste di chiamata e dagli SMS (tornerà da solo alla prossima scadenza).</p>
      <p><b>Revisione fatta</b> — chiede la data della revisione e sposta la prossima scadenza a <b>+2 anni</b>. Se il veicolo era fermo tra i "Dati mancanti", con la data rientra in scadenzario.</p>
      <p><b>Non risponde</b> — segna il tentativo a vuoto (esito "irraggiungibile"). Il veicolo <b>resta</b> in lista da richiamare.</p>
      <p><b>Auto venduta</b> — il cliente non ha più quel veicolo: esce da scadenzario e liste (lo storico resta). Se il cliente rimane senza auto, finisce nella scheda <b>Da recuperare</b> per registrare quella nuova.</p>
      <p class="muted">La colonna Azioni può chiederti delle note: sono facoltative e restano nello storico del cliente.</p>
    </div>

    <div class="cliente-card">
      <h3 style="margin:2px 0 8px">🔎 I filtri della scheda Da chiamare</h3>
      <p><b>⏰ Scadono questo mese</b> — revisioni in scadenza nel mese in corso: la priorità di oggi.</p>
      <p><b>📞 Da chiamare (+1 mese)</b> — scadenza tra circa un mese: da contattare al telefono.</p>
      <p><b>✉️ SMS (+2 mesi)</b> — scadenza tra circa due mesi: primo avviso via SMS. Compaiono i pulsanti per scaricare/segnare la lista SMS.</p>
      <p><b>🧊 Cold (mai contattati)</b> — scadenza già superata e <b>nessun</b> contatto mai registrato: recupero a freddo.</p>
      <p><b>♻️ Riscalda clienti</b> — tutti gli scaduti da tempo: revisione probabilmente fatta altrove o auto cambiata. Selezionali e mettili in coda SMS/Brevo, oppure chiama: se ha cambiato auto usa "Auto venduta" e registra la nuova.</p>
      <p><b>📇 Dati mancanti</b> — veicoli senza data di riferimento: chiedi al cliente quando ha fatto l'ultima revisione e premi "Revisione fatta", così entrano in scadenzario.</p>
      <p><b>🎯 Con lead Tcar</b> — veicoli per cui esiste un lead Tcar aperto.</p>
      <p><b>🚗 Più veicoli</b> — clienti che hanno più di un veicolo attivo (vedi il riquadro "Clienti con più veicoli" qui sotto). Le liste di chiamata non vengono filtrate: ogni vettura resta chiamabile.</p>
      <p class="muted"><b>📅 Vai al mese</b> mostra <b>tutte</b> le scadenze di un mese qualsiasi, anche futuro, ignorando i filtri qui sopra.</p>
    </div>

    <div class="cliente-card">
      <h3 style="margin:2px 0 8px">🏷️ Simboli e segnalazioni sulle righe</h3>
      <p><span class="badge b-lead">LEAD TCAR</span> il cliente ha un lead Tcar aperto su questo veicolo.</p>
      <p><span class="badge b-avviso">cambio auto?</span> il cliente ha in anagrafica un veicolo più recente: forse non usa più questo. (Resta come segnalazione per le chiamate; per gli SMS conta la regola dei "più veicoli" qui sotto.)</p>
      <p><span class="badge b-multi">🚗×3</span> il cliente ha <b>più veicoli attivi</b> (qui 3). Cliccando si apre l'elenco delle sue vetture con lo stato SMS di ciascuna e la scelta a mano.</p>
      <p><span class="badge b-sms-si">✉️ SMS sì</span> / <span class="badge b-sms-no">✉️ SMS no</span> accanto al 🚗: questo veicolo riceve (o non riceve) gli SMS e le email di Brevo.</p>
      <p><span class="badge b-avviso">♻️ possibile nuovo veicolo</span> scadenza superata da tempo: potrebbe aver cambiato auto.</p>
      <p><span class="badge b-tel">senza email</span> non ha un indirizzo email: non raggiungibile con Brevo.</p>
      <p><span class="badge b-tel">☎️ telefono mancante</span> / <span class="badge b-tel">tel. sospetto</span> / <span class="badge b-tel">tel. non valido</span> il numero in anagrafica è assente o poco affidabile: correggilo con la matita ✏️.</p>
      <p><span class="badge b-lead">📤 coda sms</span> / <span class="badge b-lead">📤 coda brevo</span> il veicolo è già nella coda di invio di quel canale.</p>
      <p><span class="badge b-esito">contattato</span> mostra l'esito dell'ultimo contatto registrato.</p>
    </div>

    <div class="cliente-card">
      <h3 style="margin:2px 0 8px">🚗 Clienti con più veicoli: a chi va l'SMS</h3>
      <p>Se un cliente ha più veicoli attivi, <b>di default l'SMS (e l'email Brevo) parte solo per il veicolo più recente</b> (la data di immatricolazione più alta). Gli altri non vengono messi in coda e non partono.</p>
      <p>Per ogni vettura puoi scegliere a mano, dal riquadro che si apre cliccando <span class="badge b-multi">🚗×N</span> (anche in <b>Cerca cliente</b>): <b>Automatico</b> = regola di default · <b>Sì</b> = riceve l'SMS anche se non è la più recente · <b>No</b> = non riceve mai SMS.</p>
      <p>La scelta si azzera da sola se il veicolo passa a un altro cliente. Un numero di cellulare riceve <b>un solo SMS per invio</b>, anche se è su più clienti.</p>
    </div>

    <div class="cliente-card">
      <h3 style="margin:2px 0 8px">🚦 Stato della scadenza (barra colorata a sinistra)</h3>
      <p><span class="stato" style="color:#cc4125">SCADUTA</span> — la scadenza è già passata.</p>
      <p><span class="stato" style="color:#9c7b00">IN SCADENZA</span> — scade nel mese in corso.</p>
      <p><span class="stato" style="color:#38761d">PROSSIMA</span> — scade entro circa due mesi.</p>
      <p><span class="stato" style="color:#5b6673">DATI MANCANTI</span> — manca la data per calcolare la scadenza.</p>
    </div>

    <div class="cliente-card">
      <h3 style="margin:2px 0 8px">📤 Come funzionano gli invii (SMS ed email Brevo)</h3>
      <p>Nella scheda Da chiamare, seleziona i clienti con le caselle e usa <b>✉️ Metti in coda SMS</b> o <b>📧 Metti in coda Brevo</b>. Le code si gestiscono nella scheda <b>📤 Invii</b>.</p>
      <p><b>⬇️ Esporta</b> — scarica il file (Excel per SMS Cafè, CSV per Brevo) da caricare a mano sul servizio. Funziona sempre.</p>
      <p><b>📨 / 📧 Invia ora</b> — invia direttamente dal programma, se le credenziali sono state inserite in <code>dati/config_invii.txt</code>. Se il file non è compilato, questi pulsanti non compaiono.</p>
      <p><b>✉️ SMS / Email di prova</b> — chiede un numero o un indirizzo e manda un solo messaggio di prova con dati fittizi, senza toccare la coda: utile per controllare template e credenziali.</p>
      <p><b>✔️ Segna coda inviata oggi</b> — segna la coda come già spedita <b>quando l'hai inviata a mano</b> dal sito del servizio: non invia niente, registra soltanto.</p>
      <p><b>🗑 Svuota coda</b> — toglie dalla coda le voci non ancora inviate (gli invii già registrati restano nello storico).</p>
      <p><span class="badge b-trattenuta">⛔ trattenuta</span> una voce già in coda che <b>non può più partire</b> (es. il punto vendita è stato escluso dopo averla inserita, il cliente è diventato flotta, non è il veicolo più recente, stesso numero di un altro SMS, testo oltre 160 caratteri). Resta in coda, visibile con il motivo, ma <b>non viene inviata né esportata</b>. Per farla partire correggi la causa (es. reincludi il punto vendita) oppure toglila con 🗑.</p>
      <p>Quando aggiungi alla coda, i veicoli non inviabili vengono scartati e il messaggio ti dice quanti e perché.</p>
    </div>

    <div class="cliente-card">
      <h3 style="margin:2px 0 8px">✉️ Il testo degli SMS</h3>
      <p>Si modifica nella scheda <b>⚙️ Impostazioni</b>, con anteprima dal vivo. Segnaposto validi, scritti esattamente così (maiuscolo, graffe): <code>{NOME}</code> <code>{MODELLO}</code> <code>{TARGA}</code> <code>{MESE}</code>. Segnaposto sconosciuti o scritti male (<code>[targa]</code>, <code>{targa}</code>) vengono segnalati come errore e il testo non si salva; <code>{TEL_OFFICINA}</code> del testo predefinito va sostituito con il numero reale.</p>
      <p><b>Limite 160 caratteri</b> (1 SMS). Se serve, il programma accorcia da solo (toglie il modello, poi accorcia il nome). Se non basta, il messaggio <b>non viene inviato</b>: resta in coda con il motivo "testo oltre 160 caratteri" e l'export lo segnala nella colonna Avviso.</p>
      <p>Se un veicolo non ha la targa, sparisce anche la parola "targa" che la precede. Per i veicoli già scaduti (arretrato) si usa il testo arretrato, se esiste; altrimenti il testo normale.</p>
    </div>

    <div class="cliente-card">
      <h3 style="margin:2px 0 8px">⚙️ Impostazioni e 🧹 Filtri</h3>
      <p><b>⚙️ Impostazioni</b> — contiene solo i due testi SMS (normale e arretrato), con anteprima e contatore dei caratteri, blocco dei testi con errori, ripristino del testo predefinito e copia di riserva (<code>.bak</code>) del testo precedente. Credenziali e parametri degli invii (<code>config_invii.txt</code>) e cartella extra per le copie di sicurezza (<code>backup_percorso.txt</code>) non si cambiano da qui.</p>
      <p><b>🧹 Filtri</b> — punti vendita esclusi, flotte, doppioni e veicoli duplicati.</p>
    </div>
  </section>
</main>
<script>
let CHIAMATE = [], FILTRO = 'MESE_CORRENTE', MESE = '', SELEZIONE = new Set();

async function api(percorso, corpo) {
  const opz = corpo ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(corpo)} : {};
  const r = await fetch(percorso, opz);
  return r.json();
}

function esc(s) { return (s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;'); }

async function carica() {
  const r = await api('/api/riepilogo');
  document.getElementById('k-sms').textContent = r.sms;
  document.getElementById('k-chiamate').textContent = r.chiamate;
  document.getElementById('k-mese').textContent = r.mese_corrente;
  document.getElementById('k-cold').textContent = r.cold;
  document.getElementById('k-dati').textContent = r.dati_mancanti;
  document.getElementById('k-recupero').textContent = r.da_recuperare;
  document.getElementById('k-lead').textContent = r.lead;
  await caricaChiamate();
  if (document.getElementById('cerca-cliente').value.trim().length >= 3) eseguiCerca();
}

async function caricaChiamate() {
  CHIAMATE = (await api('/api/chiamate' + (MESE ? '?mese=' + MESE : ''))).chiamate;
  mostraChiamate();
}

document.getElementById('file-aggiorna').addEventListener('change', async e => {
  const files = [...e.target.files];
  if (!files.length) return;
  const btn = document.getElementById('btn-aggiorna');
  btn.disabled = true; btn.textContent = '⏳ Importo…';
  const esiti = [];
  for (const f of files) {
    const b64 = await new Promise(ok => {
      const r = new FileReader();
      r.onload = () => ok(r.result.split(',')[1]);
      r.readAsDataURL(f);
    });
    try {
      const r = await api('/api/aggiorna', {nome: f.name, contenuto: b64});
      esiti.push(f.name + ': ' + (r.dettaglio || r.errore || 'ok'));
    } catch (err) {
      esiti.push(f.name + ': errore di caricamento');
    }
  }
  btn.disabled = false; btn.textContent = '⬆️ Aggiorna dati';
  e.target.value = '';
  alert('Import completato:\\n\\n' + esiti.join('\\n'));
  carica();
});

async function controllaInArrivo() {
  const box = document.getElementById('banner-arrivo');
  let r;
  try { r = await api('/api/in-arrivo'); } catch (e) { return; }
  const files = r.files || [];
  if (!files.length) { box.style.display = 'none'; box.innerHTML = ''; return; }
  box.style.display = 'block';
  box.innerHTML = '<b>📥 ' + files.length + (files.length == 1 ? ' nuovo file' : ' nuovi file') +
    ' in attesa di conferma</b>' + files.map(f => {
      const nome = JSON.stringify(f.nome).replace(/"/g, '&quot;');
      const ok = !f.errore;
      return '<div class="file"><div class="info"><b>' + esc(f.nome) + '</b><br>' +
        '<span class="muted">' + esc(f.tipo) + (ok ? ' · ' + f.righe + ' righe' : '') + ' · esportato ' + esc(f.modificato) + '</span>' +
        (f.errore ? '<div class="avviso">⚠️ ' + esc(f.errore) + '</div>' : '') +
        (f.gia_importato ? '<div class="avviso">⚠️ Un file con questo nome è già stato importato il ' + esc(f.gia_importato) + '</div>' : '') +
        '</div>' + (ok ? '<button onclick="importaInArrivo(' + nome + ')">Importa</button>' : '') +
        '<button onclick="scartaInArrivo(' + nome + ')">Scarta</button></div>';
    }).join('');
}
async function importaInArrivo(nome) {
  const r = await api('/api/in-arrivo-importa', {nome});
  if (r.errore) { alert('Import non riuscito: ' + r.errore); controllaInArrivo(); return; }
  document.getElementById('riepilogo-corpo').innerHTML = '<p><b>' + esc(r.file) + '</b><br><span class="muted">' + esc(r.tipo) +
    '</span></p><table>' + r.metriche.map(m => '<tr><td>' + esc(m[0]) + '</td><td>' + m[1] + '</td></tr>').join('') + '</table>' +
    ((r.trasferiti || []).length ? '<p><b>Passaggi di proprietà</b> <span class="muted">(il veicolo è ora intestato al nuovo cliente)</span></p><table>' +
      r.trasferiti.map(t => '<tr><td>' + esc(t.targa) + '</td><td style="text-align:left;font-weight:400">' + esc(t.da) + ' → <b>' + esc(t.a) + '</b> <button onclick="cambiaIntestatario(' + t.veicolo_id + ')">Cambia</button></td></tr>').join('') + '</table>' : '') +
    ((r.non_spostati || []).length ? '<p><b>Intestatario non cambiato</b> <span class="muted">(esiste un dato più forte)</span></p><table>' +
      r.non_spostati.map(t => '<tr><td>' + esc(t.targa) + '</td><td style="text-align:left;font-weight:400">resta ' + esc(t.da) + ' <span class="muted">(il file indica ' + esc(t.a) + ' — ' + esc(t.motivo) + ')</span></td></tr>').join('') + '</table>' : '') +
    ((r.duplicati_uniti || []).length ? '<p><b>Schede veicolo unite</b> <span class="muted">(stessa targa/telaio: lo storico è sul veicolo)</span></p><table>' +
      r.duplicati_uniti.map(t => '<tr><td>' + esc(t.targa || t.telaio) + '</td><td style="text-align:left;font-weight:400">' + esc(t.clienti.join(' / ')) + ' → <b>' + esc(t.intestatario) + '</b></td></tr>').join('') + '</table>' : '');
  document.getElementById('dlg-riepilogo').showModal();
  controllaInArrivo(); carica();
}
async function scartaInArrivo(nome) {
  if (!confirm('Scartare ' + nome + '? Il file viene messo da parte e non importato.')) return;
  await api('/api/in-arrivo-scarta', {nome});
  controllaInArrivo();
}
controllaInArrivo();
setInterval(controllaInArrivo, 60000);

function aggiornaBarra() {
  document.getElementById('barra-selezione').style.display = SELEZIONE.size ? '' : 'none';
  document.getElementById('n-selezionati').textContent = SELEZIONE.size;
}
function toggleSel(id, on) { on ? SELEZIONE.add(id) : SELEZIONE.delete(id); aggiornaBarra(); }
async function aggiungiACoda(canale) {
  const r = await api('/api/coda', {veicolo_ids: [...SELEZIONE], canale});
  alert(r.messaggio);
  SELEZIONE.clear();
  carica();
}
async function segnaCodaInviata(canale) {
  if (!confirm('Confermo: la coda ' + canale.toUpperCase() + ' è stata inviata oggi?')) return;
  const r = await api('/api/coda-inviata', {canale});
  alert(r.messaggio);
  caricaInvii(); carica();
}
async function svuotaCoda(canale) {
  if (!confirm('Svuoto la coda ' + canale.toUpperCase() + '? (le voci non ancora inviate escono dalla coda; gli invii già registrati restano nello storico)')) return;
  const r = await api('/api/coda-svuota', {canale});
  alert(r.messaggio);
  caricaInvii(); carica();
}
async function rimuoviDaCoda(id) { await api('/api/coda-rimuovi', {id}); caricaInvii(); carica(); }
async function inviaCoda(canale) {
  const n = document.getElementById('n-coda-' + canale).textContent;
  if (n === '0') { alert('La coda ' + canale.toUpperCase() + ' è vuota.'); return; }
  if (!confirm('Invio ORA ' + n + ' messaggi ' + canale.toUpperCase() + ' ai clienti in coda. Confermi?')) return;
  const btn = document.getElementById('btn-invia-' + canale);
  const testo = btn.textContent;
  btn.disabled = true; btn.textContent = '⏳ Invio in corso…';
  try {
    const r = await api('/api/coda-invia', {canale});
    alert(r.messaggio || r.errore || 'Fatto.');
  } catch (e) {
    alert('Errore di rete durante l\\'invio.');
  }
  btn.disabled = false; btn.textContent = testo;
  caricaInvii(); carica();
}
async function verificaBrevo() {
  const r = await api('/api/invii-verifica-brevo', {});
  alert(r.messaggio);
}
async function inviaProva(canale) {
  const etichetta = canale === 'brevo' ? "un indirizzo email" : 'un numero di cellulare';
  const dest = prompt('Invio un messaggio di prova ' + canale.toUpperCase() + ' a ' + etichetta + ' (dati fittizi). Destinatario:');
  if (!dest || !dest.trim()) return;
  const r = await api('/api/invii-prova', {canale, destinatario: dest.trim()});
  alert(r.messaggio || r.errore || 'Fatto.');
}
async function caricaInvii() {
  const r = await api('/api/code');
  const cfg = await api('/api/invii-config');
  document.getElementById('btn-invia-brevo').style.display = cfg.brevo ? '' : 'none';
  document.getElementById('btn-prova-brevo').style.display = cfg.brevo ? '' : 'none';
  document.getElementById('btn-verifica-brevo').style.display = cfg.brevo ? '' : 'none';
  document.getElementById('btn-invia-sms').style.display = cfg.sms ? '' : 'none';
  document.getElementById('btn-prova-sms').style.display = cfg.sms ? '' : 'none';
  const avvisoTesto = document.getElementById('avviso-testo-coda');
  avvisoTesto.style.display = r.avviso_testo ? '' : 'none';
  avvisoTesto.textContent = r.avviso_testo ? '⚠️ ' + r.avviso_testo + ' — Finché il testo non è corretto (scheda ⚙️ Impostazioni) gli invii SMS sono bloccati.' : '';
  for (const canale of ['sms', 'brevo']) {
    const righe = r[canale];
    const inCoda = righe.filter(x => !x.inviato_il);
    const trattenute = inCoda.filter(x => x.trattenuta).length;
    document.getElementById('n-coda-' + canale).textContent = inCoda.length - trattenute;
    const badgeTratt = document.getElementById('n-trattenute-' + canale);
    badgeTratt.style.display = trattenute ? '' : 'none';
    badgeTratt.textContent = trattenute ? '⛔ ' + trattenute + ' trattenute (non partono)' : '';
    document.querySelector('#tabella-coda-' + canale + ' tbody').innerHTML = righe.map(x => `
      <tr class="${x.trattenuta ? 'trattenuta' : ''}" style="${x.inviato_il ? 'opacity:.55' : ''}"><td><b>${esc(x.cliente)}</b></td>
      <td>${esc(canale === 'sms' ? x.telefono : x.email) || '<span class="badge b-tel">mancante</span>'}</td>
      <td>${esc((x.marca + ' ' + (x.modello || '')).trim())} ${esc(x.targa || x.telaio)}</td>
      <td>${x.scadenza || ''}</td><td>${(x.aggiunto_il || '').slice(0, 10)}</td>
      <td>${x.inviato_il ? '✔️ ' + x.inviato_il.slice(0, 10)
            : x.trattenuta ? '<span class="badge b-trattenuta" title="La voce resta in coda ma non viene inviata né esportata">⛔ trattenuta: ' + esc(x.motivo) + '</span>'
            : '<span class="muted">in coda</span>'}</td>
      <td>${x.inviato_il ? '' : '<button class="btn-tel" title="Togli dalla coda" onclick="rimuoviDaCoda(' + x.id + ')">🗑</button>'}</td></tr>`).join('')
      || '<tr><td colspan="7" class="muted">Coda vuota: seleziona i clienti dalla lista chiamate.</td></tr>';
  }
}

async function scaricaSms(arretrato) {
  window.location = '/api/sms.xlsx' + (arretrato ? '?arretrato=1' : '');
}
async function segnaSms(arretrato) {
  if (!confirm('Registro "sms inviato" su tutti i veicoli della lista corrente?')) return;
  const r = await api('/api/sms-segna', {arretrato});
  alert(r.messaggio);
  carica();
}

function mostraChiamate() {
  const q = document.getElementById('cerca-chiamate').value.toLowerCase();
  document.getElementById('strumenti-sms').style.display = FILTRO === 'SMS' ? '' : 'none';
  document.getElementById('strumenti-arretrato').style.display = (FILTRO === 'COLD' || FILTRO === 'RISCALDA') ? '' : 'none';
  let sel = MESE ? CHIAMATE.filter(c => c.fase !== 'DATI_MANCANTI') : CHIAMATE.filter(c =>
    FILTRO === 'LEAD' ? c.lead :
    FILTRO === 'MULTI' ? c.n_veicoli > 1 :
    FILTRO === 'COLD' ? (c.fase === 'ARRETRATO' && c.mai_contattato) :
    FILTRO === 'RISCALDA' ? c.fase === 'ARRETRATO' :
    FILTRO === 'DATI' ? c.fase === 'DATI_MANCANTI' :
    c.fase === FILTRO);
  if (q) sel = sel.filter(c => (c.cliente + c.targa + c.telaio + c.telefono).toLowerCase().includes(q));
  document.getElementById('avviso-ricerca').style.display = q ? '' : 'none';
  const clientiUnici = new Set(sel.map(c => c.cliente)).size;
  document.getElementById('note-conteggio').textContent =
    (MESE ? 'Scadenze di ' + MESE + ': ' : '') + sel.length + ' veicoli di ' + clientiUnici + ' clienti' +
    (sel.length > 400 ? ' (mostro i primi 400)' : '') +
    (FILTRO === 'DATI' && !MESE ? " — manca la data: chiedi al cliente quando ha fatto l'ultima revisione e premi \\"Revisione fatta\\", il veicolo entra in scadenzario" : '') +
    (FILTRO === 'COLD' && !MESE ? ' — scadenza superata e mai contattati finora' : '') +
    (FILTRO === 'MULTI' && !MESE ? ' — clienti con più veicoli: negli SMS entra solo il più recente, salvo tua scelta (🚗 nella colonna Segnalazioni)' : '') +
    (FILTRO === 'SMS' && !MESE ? ' — SMS previsti: ' + sel.filter(c => c.sms_ok).length + ' (i veicoli non più recenti dei clienti con più auto sono esclusi, salvo scelta a mano)' : '') +
    (FILTRO === 'RISCALDA' && !MESE ? ' — scaduti da tempo: revisione probabilmente fatta altrove o auto cambiata. Seleziona e metti in coda SMS/Brevo, oppure chiama: se ha cambiato auto usa "Auto venduta" e registra la nuova' : '');
  const tb = document.querySelector('#tabella-chiamate tbody');
  tb.innerHTML = sel.slice(0, 400).map(c => `
    <tr class="${c.stato}">
      <td><input type="checkbox" ${SELEZIONE.has(c.veicolo_id) ? 'checked' : ''} onchange="toggleSel(${c.veicolo_id}, this.checked)"></td>
      <td><span class="stato">${c.stato.replace('_',' ')}</span>
          ${c.in_coda ? c.in_coda.map(k => '<div><span class="badge b-lead">📤 coda ' + k + '</span></div>').join('') : ''}</td>
      <td>${c.scadenza || '<span class="muted">da scoprire</span>'}<div class="muted">${c.giorni === null || c.giorni === undefined ? '' : c.giorni >= 0 ? 'tra ' + c.giorni + ' gg' : Math.abs(c.giorni) + ' gg fa'}</div></td>
      <td>${c.immatricolazione || '—'}${c.fonte_data === 'presunta' ? '<div class="muted">presunta</div>' : ''}
          ${c.ultima_revisione ? '<div class="muted">ult. rev. ' + c.ultima_revisione + '</div>' : ''}</td>
      <td><b>${esc(c.cliente)}</b></td>
      <td>${esc(c.telefono)}
          <button class="btn-tel" title="Correggi telefono" onclick="modificaTelefono(${c.veicolo_id}, '${esc(c.telefono).replace(/'/g, '')}')">✏️</button>
          ${['sospetto','non_valido','mancante'].includes(c.telefono_stato)
            ? '<div><span class="badge b-tel">☎️ ' + (c.telefono_stato === 'mancante' ? 'telefono mancante' : 'tel. ' + c.telefono_stato.replace('_',' ') + (c.telefono_motivo ? ': ' + esc(c.telefono_motivo) : '')) + '</span></div>' : ''}</td>
      <td>${esc((c.marca + ' ' + c.modello).trim())} ${esc(c.targa)}<div class="muted">${esc(c.telaio)}</div>
          ${c.fonte_file ? '<div class="muted">📄 ' + esc(c.fonte_file) + '</div>' : ''}</td>
      <td>${c.lead ? '<span class="badge b-lead">LEAD TCAR</span>' : ''}
          ${c.avviso ? '<span class="badge b-avviso">cambio auto?</span>' : ''}
          ${c.n_veicoli > 1 ? badgeMulti(c) : ''}
          ${c.fase === 'ARRETRATO' ? '<span class="badge b-avviso">♻️ possibile nuovo veicolo</span>' : ''}
          ${FILTRO === 'RISCALDA' && !c.ha_email ? '<span class="badge b-tel">senza email</span>' : ''}
          ${c.ultimo_esito ? '<span class="badge b-esito">' + esc(c.ultimo_esito) + '</span>' : ''}</td>
      <td><div class="azioni">
        <button onclick="segnaEsito(${c.veicolo_id}, 'contattato')">Contattato</button>
        <button onclick="segnaEsito(${c.veicolo_id}, 'appuntamento')">Appuntamento</button>
        <button onclick="revisioneFatta(${c.veicolo_id})">Revisione fatta</button>
        <button onclick="segnaEsito(${c.veicolo_id}, 'irraggiungibile')">Non risponde</button>
        <button onclick="nonPossiede(${c.veicolo_id})">Auto venduta</button>
      </div></td>
    </tr>`).join('');
}

function badgeMulti(c) {
  const sms = c.sms_ok
    ? '<span class="badge b-sms-si" title="Questo veicolo riceve gli SMS">✉️ SMS sì' + (c.sms_scelta === 1 ? ' (scelto)' : '') + '</span>'
    : '<span class="badge b-sms-no" title="' + (c.sms_scelta === 0 ? 'Escluso a mano dagli SMS' : 'Non è il veicolo più recente: niente SMS') + '">✉️ SMS no' + (c.sms_scelta === 0 ? ' (scelto)' : '') + '</span>';
  return '<div><button class="badge b-multi" title="Il cliente ha ' + c.n_veicoli + ' veicoli: clicca per vederli e scegliere a quali veicoli mandare gli SMS" onclick="apriVetture(' + c.cliente_id + ')">🚗×' + c.n_veicoli + '</button> ' + sms + '</div>';
}
function selettoreSms(v) {
  const val = (v.sms_scelta === null || v.sms_scelta === undefined) ? '' : String(v.sms_scelta);
  return '<select onchange="scegliSms(' + v.id + ', this.value)" title="Automatico = solo il veicolo più recente del cliente">' +
    '<option value=""' + (val === '' ? ' selected' : '') + '>Automatico</option>' +
    '<option value="1"' + (val === '1' ? ' selected' : '') + '>Sì</option>' +
    '<option value="0"' + (val === '0' ? ' selected' : '') + '>No</option></select>';
}
async function scegliSms(veicoloId, valore) {
  const r = await api('/api/sms-scelta', {veicolo_id: veicoloId, valore: valore === '' ? null : parseInt(valore, 10)});
  if (r.errore) { alert(r.errore); return; }
  if (document.getElementById('dlg-vetture').open) await caricaVetture();
  carica();
}
let VETTURE_CLIENTE = null;
async function apriVetture(clienteId) {
  VETTURE_CLIENTE = clienteId;
  await caricaVetture();
  document.getElementById('dlg-vetture').showModal();
}
async function caricaVetture() {
  const r = await api('/api/veicoli-cliente?cliente_id=' + VETTURE_CLIENTE);
  if (r.errore) { alert(r.errore); return; }
  document.getElementById('vt-titolo').textContent = '🚗 Vetture di ' + r.cliente;
  document.querySelector('#vt-tabella tbody').innerHTML = r.veicoli.map(v => {
    const stato = !v.in_gestione ? '<span class="muted">' + esc(v.stato) + '</span>'
      : v.sms_ok ? '<span class="badge b-sms-si">✉️ SMS sì' + (v.sms_scelta === 1 ? ' (scelto)' : v.e_piu_recente ? ' (più recente)' : '') + '</span>'
      : '<span class="badge b-sms-no">✉️ SMS no</span><div class="muted">' + esc(v.motivo) + '</div>';
    return '<tr style="' + (v.in_gestione ? '' : 'opacity:.6') + '"><td><b>' + esc((v.marca + ' ' + v.modello).trim()) + '</b>' +
      (v.e_piu_recente ? ' <span class="badge b-lead">più recente</span>' : '') + '</td>' +
      '<td>' + esc(v.targa) + '<div class="muted">' + esc(v.telaio) + '</div></td>' +
      '<td>' + (v.immatricolazione || '—') + '</td><td>' + (v.scadenza || '—') + '</td><td>' + stato + '</td>' +
      '<td>' + (v.in_gestione ? selettoreSms(v) : '') + '</td></tr>';
  }).join('') || '<tr><td colspan="6" class="muted">Nessun veicolo.</td></tr>';
}

async function modificaTelefono(veicoloId, attuale) {
  const nuovo = prompt('Nuovo numero di telefono (quello attuale verrà sostituito):', attuale);
  if (nuovo === null) return;
  const r = await api('/api/telefono', {veicolo_id: veicoloId, telefono: nuovo.trim()});
  if (r.avvertenza && !confirm(r.avvertenza + '\\nSalvo comunque?')) return;
  if (r.avvertenza) await api('/api/telefono', {veicolo_id: veicoloId, telefono: nuovo.trim(), forza: true});
  carica();
}

async function segnaEsito(id, esito) {
  const note = prompt('Note (facoltative):', '') ?? '';
  const r = await api('/api/esito', {veicolo_id: id, esito, note});
  if (r.avviso_recupero) alert(r.avviso_recupero);
  carica();
}
let ASSEGNA = null;   // {veicolo_id} oppure {targa, telaio}
async function assegnaVeicolo(corpo, forza) {
  const r = await api('/api/assegna-veicolo', {...ASSEGNA, ...corpo, forza: !!forza});
  if (r.avvertenza) { if (confirm(r.avvertenza)) return assegnaVeicolo(corpo, true); return; }
  alert(r.messaggio || r.errore || 'Fatto.');
  if (r.errore) return;
  document.getElementById('dlg-assegna').close();
  carica();
}
function cambiaIntestatario(veicoloId, etichetta = '') {
  ASSEGNA = {veicolo_id: veicoloId};
  document.getElementById('as-titolo').textContent = 'Cambia intestatario';
  document.getElementById('as-auto').textContent = (etichetta ? 'Veicolo ' + etichetta + ': ' : '') + 'a chi lo assegni?';
  document.getElementById('as-cerca').value = ''; document.getElementById('as-risultati').innerHTML = '';
  document.getElementById('as-nome').value = ''; document.getElementById('as-tel').value = '';
  document.getElementById('dlg-assegna').showModal();
}
let timerAs;
document.getElementById('as-cerca').addEventListener('input', e => {
  clearTimeout(timerAs);
  timerAs = setTimeout(async () => {
    const q = e.target.value.trim();
    const box = document.getElementById('as-risultati');
    if (q.length < 3) { box.innerHTML = ''; return; }
    const r = await api('/api/cerca?q=' + encodeURIComponent(q));
    box.innerHTML = r.clienti.slice(0, 25).map(c => `<div style="padding:4px 0;border-bottom:1px solid #eee">
      <button onclick="assegnaVeicolo({cliente_id: ${c.id}})">Assegna</button>
      <b>${esc(c.nome)}</b> <span class="muted">${esc(c.telefono)} · ${c.veicoli.length} veicoli</span></div>`).join('')
      || '<div class="muted">Nessun cliente trovato: inseriscilo qui sotto.</div>';
  }, 300);
});
function assegnaANuovo() {
  assegnaVeicolo({nuovo_cliente: {nome: document.getElementById('as-nome').value, telefono: document.getElementById('as-tel').value}});
}
async function assegnaAuto(clienteId, nome) {
  const id = prompt('Targa o telaio dell\\'auto da assegnare a ' + nome + ':'); if (!id) return;
  const valore = id.trim().toUpperCase().replace(/\\s/g, '');
  const corpo = {cliente_id: clienteId};
  if (valore.length >= 15) corpo.telaio = valore; else corpo.targa = valore;
  let r = await api('/api/assegna-veicolo', corpo);
  if (r.avvertenza) { if (!confirm(r.avvertenza)) return; r = await api('/api/assegna-veicolo', {...corpo, forza: true}); }
  if (r.errore && r.errore.includes('indica')) return;
  alert(r.messaggio || r.errore || 'Fatto.');
  carica();
}
async function revisioneFatta(id) {
  const oggi = new Date().toISOString().slice(0,10);
  const data = prompt('Data revisione (AAAA-MM-GG):', oggi);
  if (!data) return;
  const r = await api('/api/esito', {veicolo_id: id, esito: 'revisione_fatta', data});
  alert(r.messaggio || 'Registrata.');
  carica();
}
async function nonPossiede(id) {
  if (!confirm('Confermi che il cliente non possiede più questo veicolo?')) return;
  const note = prompt('Note (es. che auto ha ora?):', '') ?? '';
  const r = await api('/api/esito', {veicolo_id: id, esito: 'non_possiede_piu', note});
  if (r.avviso_recupero) alert(r.avviso_recupero);
  carica();
}

async function caricaRecupero() {
  const r = await api('/api/recuperare');
  document.querySelector('#tabella-recupero tbody').innerHTML = r.clienti.map(c => `
    <tr><td><b>${esc(c.nome)}</b></td>
    <td>${esc(c.telefono)}
        <button class="btn-tel" title="Correggi telefono" onclick="modificaTelefonoCliente(${c.id}, '${esc(c.telefono || '').replace(/'/g, '')}')">✏️</button>
        ${['sospetto','non_valido','mancante'].includes(c.telefono_stato)
          ? '<div><span class="badge b-tel">☎️ ' + (c.telefono_stato === 'mancante' ? 'telefono mancante' : 'tel. ' + c.telefono_stato.replace('_',' ') + (c.telefono_motivo ? ': ' + esc(c.telefono_motivo) : '')) + '</span></div>' : ''}</td>
    <td>${esc(c.veicolo) || '<span class="muted">—</span>'}</td>
    <td>${c.targa ? '<b>' + esc(c.targa) + '</b>' : ''}${c.telaio ? '<div class="muted">' + esc(c.telaio) + '</div>' : ''}</td>
    <td>${c.motivo ? '<span class="badge b-avviso">' + esc(c.motivo) + '</span>' : '<span class="muted">—</span>'}</td>
    <td>${c.dismesso_il || ''}${c.fonte ? '<div class="muted">📄 ' + esc(c.fonte) + '</div>' : ''}</td>
    <td><div class="azioni"><button onclick="nuovoVeicolo(${c.id}, '${esc(c.nome).replace(/'/g, '')}')">➕ Registra nuova auto</button></div></td></tr>`).join('')
    || '<tr><td colspan="7" class="muted">Nessun cliente da recuperare.</td></tr>';
}

async function modificaTelefonoCliente(clienteId, attuale) {
  const nuovo = prompt('Nuovo numero di telefono:', attuale);
  if (nuovo === null) return;
  let r = await api('/api/telefono', {cliente_id: clienteId, telefono: nuovo.trim()});
  if (r.avvertenza) {
    if (!confirm(r.avvertenza + '\\nSalvo comunque?')) return;
    r = await api('/api/telefono', {cliente_id: clienteId, telefono: nuovo.trim(), forza: true});
  }
  caricaRecupero(); carica();
}

async function nuovoVeicolo(clienteId, nome) {
  const targa = prompt('Targa della nuova auto di ' + nome + ':'); if (!targa) return;
  const marca = prompt('Marca:', '') ?? '';
  const modello = prompt('Modello:', '') ?? '';
  const imm = prompt('Data immatricolazione (AAAA-MM-GG) — vuoto se non nota:', '') ?? '';
  const rev = imm ? '' : (prompt('Data ultima revisione (AAAA-MM-GG):', '') ?? '');
  const r = await api('/api/nuovo-veicolo', {cliente_id: clienteId, targa, marca, modello, imm, ultima_revisione: rev});
  alert(r.messaggio || r.errore || 'Fatto.');
  caricaRecupero(); carica();
}

const CAMPI_NUOVO = ['nome','tel','email','targa','telaio','marca','modello','imm','rev'];
function apriNuovoCliente() {
  CAMPI_NUOVO.forEach(k => document.getElementById('nc-' + k).value = '');
  document.getElementById('nuovo-esito').textContent = '';
  document.getElementById('nc-salva').textContent = 'Salva';
  document.getElementById('dlg-nuovo').showModal();
  document.getElementById('nc-nome').focus();
}
async function salvaNuovoCliente(forza) {
  const v = k => document.getElementById('nc-' + k).value.trim();
  const esito = document.getElementById('nuovo-esito');
  const r = await api('/api/nuovo-cliente', {
    nome: v('nome'), telefono: v('tel'), email: v('email'), targa: v('targa'), telaio: v('telaio'),
    marca: v('marca'), modello: v('modello'), imm: v('imm'), ultima_revisione: v('rev'), forza});
  if (r.avvertenza) {
    esito.style.color = '#b45f06'; esito.textContent = '⚠ ' + r.avvertenza;
    document.getElementById('nc-salva').textContent = 'Salva comunque';
    document.getElementById('nc-salva').onclick = () => salvaNuovoCliente(true);
    return;
  }
  if (!r.ok) { esito.style.color = '#c00'; esito.textContent = r.errore || 'Errore.'; return; }
  document.getElementById('nc-salva').onclick = () => salvaNuovoCliente(false);
  document.getElementById('dlg-nuovo').close();
  alert(r.messaggio);
  caricaRecupero(); carica();
}

async function caricaFiltri() {
  const r = await api('/api/filtri');
  document.querySelector('#tabella-pv tbody').innerHTML = r.punti_vendita.map(p => `
    <tr><td><b>${p.codice}</b></td><td>${esc(p.descrizione) || '<span class="muted">senza nome</span>'}</td>
    <td>${p.veicoli}</td>
    <td>${p.escluso ? '<span class="badge b-tel">ESCLUSO</span>' : '<span class="badge b-futura" style="background:#d9ead3;color:#274e13">attivo</span>'}</td>
    <td><div class="azioni"><button onclick="togglePv('${p.codice}', ${p.escluso ? 0 : 1})">${p.escluso ? 'Reincludi' : 'Escludi'}</button></div></td></tr>`).join('');
  document.querySelector('#tabella-flotte tbody').innerHTML = r.flotte.map(f => `
    <tr><td><b>${esc(f.nome)}</b></td><td>${f.veicoli}</td>
    <td>${f.flotta ? '<span class="badge b-tel">FLOTTA (esclusa)</span>' : '<span class="badge" style="background:#d9ead3;color:#274e13">nelle liste</span>'}</td>
    <td><div class="azioni"><button onclick="toggleFlotta(${f.id}, ${f.flotta ? 0 : 1})">${f.flotta ? 'Riporta nelle liste' : 'Marca come flotta'}</button></div></td></tr>`).join('')
    || '<tr><td colspan="4" class="muted">Nessun candidato.</td></tr>';
  document.querySelector('#tabella-doppioni tbody').innerHTML =
    r.doppioni.map(rigaDoppione).join('') || '<tr><td colspan="4" class="muted">Nessun sospetto doppione.</td></tr>';
  document.querySelector('#tabella-conflitti tbody').innerHTML =
    (r.conflitti || []).map(rigaConflitto).join('') || '<tr><td colspan="3" class="muted">Nessun conflitto di intestazione.</td></tr>';
}
function rigaConflitto(c) {
  const righe = c.membri.map((m, i) => '<div><b>' + esc(m.cliente) + '</b> <span class="muted">' + (i === 0 ? 'più recente · ' : '') +
    (m.importato || 'data ignota') + ' — ' + esc(m.file) + (m.attivo ? '' : ' · non attivo') + '</span></div>').join('');
  return `<tr><td><b>${esc(c.targa || c.telaio)}</b><div class="muted">${esc(c.telaio)}</div>
      ${c.conflitto_telai ? '<div><span class="badge b-tel">telai diversi: da verificare</span></div>' : ''}</td>
    <td>${righe}</td>
    <td><div class="azioni">
      ${c.conflitto_telai ? '' : `<button onclick='decidiConflitto(${JSON.stringify(c.ids)}, "unisci")'>🔗 Unisci</button>`}
      <button onclick='decidiConflitto(${JSON.stringify(c.ids)}, "ignora")'>❌ Veicoli diversi</button>
    </div></td></tr>`;
}
async function decidiConflitto(ids, azione) {
  if (azione === 'unisci' && !confirm('Unisco queste schede in un veicolo solo?')) return;
  const r = await api('/api/conflitti', {ids, azione});
  if (r.messaggio) alert(r.messaggio);
  caricaFiltri(); carica();
}
async function unisciTuttiDuplicati() {
  if (!confirm('Unisco tutte le schede con stessa targa o telaio (esclusi i casi con telai diversi)?')) return;
  const r = await api('/api/conflitti', {azione: 'tutti'});
  if (r.messaggio) alert(r.messaggio);
  caricaFiltri(); carica();
}
function rigaDoppione(d) {
  return `<tr><td><b>${esc(d.cliente_a)}</b>${d.cliente_a !== d.cliente_b ? '<div class="muted">vs ' + esc(d.cliente_b) + '</div>' : ''}</td>
    <td>${esc(d.modello_a)}<div class="muted">${esc(d.telaio)}</div><div class="muted">imm. ${d.imm_a || '?'} — 📄 ${esc(d.fonte_a)}</div></td>
    <td>${esc(d.modello_b)} <b>${esc(d.targa)}</b><div class="muted">imm. ${d.imm_b || '?'} — 📄 ${esc(d.fonte_b)}</div></td>
    <td><div class="azioni">
      <button onclick="decidiDoppione('${d.chiave}', ${d.id_telaio}, ${d.id_targa}, 'unisci')">🔗 Stesso veicolo</button>
      <button onclick="decidiDoppione('${d.chiave}', ${d.id_telaio}, ${d.id_targa}, 'ignora')">❌ Veicoli diversi</button>
    </div></td></tr>`;
}
async function decidiDoppione(chiave, idTelaio, idTarga, azione) {
  if (azione === 'unisci' && !confirm('Confermo: sono lo stesso veicolo, unisco le due schede?')) return;
  const r = await api('/api/doppioni', {chiave, id_telaio: idTelaio, id_targa: idTarga, azione});
  if (r.messaggio) alert(r.messaggio);
  caricaFiltri(); carica();
}
async function togglePv(codice, escluso) { await api('/api/pv', {codice, escluso}); caricaFiltri(); carica(); }
async function toggleFlotta(id, flotta) { await api('/api/flotta', {cliente_id: id, flotta}); caricaFiltri(); carica(); }

let timerCerca;
document.getElementById('cerca-cliente').addEventListener('input', () => {
  clearTimeout(timerCerca);
  timerCerca = setTimeout(eseguiCerca, 300);
});
async function eseguiCerca() {
  {
    const q = document.getElementById('cerca-cliente').value.trim();
    if (q.length < 3) { document.getElementById('risultati-cerca').innerHTML = ''; return; }
    const r = await api('/api/cerca?q=' + encodeURIComponent(q));
    document.getElementById('risultati-cerca').innerHTML = (r.troncato ? '<div class="muted" style="margin-bottom:8px">⚠ Troppi risultati: mostro i primi 150. Aggiungi il nome, la targa o il telefono per restringere.</div>' : '') + r.clienti.map(c => `
      <div class="cliente-card">
        <b>${esc(c.nome)}</b> <span class="muted">${esc(c.telefono)} ${esc(c.email)}</span>
        <button class="btn-tel" title="Correggi telefono" onclick="modificaTelefonoCliente(${c.id}, '${esc(c.telefono || '').replace(/'/g, '')}')">✏️</button>
        ${c.n_veicoli > 1 ? '<button class="badge b-multi" title="Il cliente ha più veicoli: clicca per scegliere a quali veicoli mandare gli SMS" onclick="apriVetture(' + c.cliente_id + ')">🚗×' + c.n_veicoli + '</button>' : ''}
        <span class="azioni" style="display:inline-flex;gap:6px;margin-left:8px">
          <button onclick="assegnaAuto(${c.id}, '${esc(c.nome).replace(/'/g, '')}')">🔁 Assegna auto (targa/telaio)</button>
          <button onclick="nuovoVeicolo(${c.id}, '${esc(c.nome).replace(/'/g, '')}')">➕ Nuova auto</button>
        </span>
        ${c.veicoli.map(v => `<div style="margin:6px 0 0 10px">
          ${v.attivo ? '🚗' : '⚪️'} ${esc((v.marca + ' ' + v.modello).trim())} ${esc(v.targa)} <span class="muted">${esc(v.telaio)}</span>
          ${v.scadenza ? '— revisione entro <b>' + v.scadenza + '</b>' : (v.archiviato ? '<span class="muted">(archiviato)</span>' : (v.attivo ? '' : '<span class="muted">(dismesso)</span>'))}
          <span class="azioni" style="display:inline-flex;gap:6px;margin-left:8px">
            <button onclick="cambiaIntestatario(${v.id}, '${esc(v.targa || v.telaio).replace(/'/g, '')}')">👤 Cambia intestatario</button>
            ${v.attivo ? `<button onclick="revisioneFatta(${v.id})">Revisione fatta</button>
            <button onclick="nonPossiede(${v.id})">Auto venduta</button>` : ''}
          </span>
          ${v.attivo ? '<span style="margin-left:8px">✉️ SMS: ' + selettoreSms(v) + (v.sms_ok ? ' <span class="badge b-sms-si">sì</span>' : ' <span class="badge b-sms-no">no</span>') + '</span>' : ''}
          ${v.eventi.map(ev => '<div class="muted" style="margin-left:22px">• ' + esc(ev) + '</div>').join('')}
        </div>`).join('')}
      </div>`).join('') + (r.lead.length ? '<h4 style="margin:14px 0 6px">🎯 Lead Tcar non nei nostri veicoli</h4>' + r.lead.map(l => `
      <div class="cliente-card">
        <b>${esc(l.nome)}</b> <span class="muted">${esc(l.telefoni)} ${esc(l.email)}</span>
        <div style="margin:6px 0 0 10px">🎯 ${esc((l.marca + ' ' + l.modello).trim())} ${esc(l.targa)} <span class="muted">${esc(l.telaio)}</span>
          <div class="muted" style="margin-left:22px">• ${esc(l.campagna)} — ${esc(l.stato)} ${l.creazione ? '(' + esc(l.creazione) + ')' : ''}</div></div>
      </div>`).join('') : '') || '<div class="muted">Nessun risultato.</div>';
  }
}

const MESI_IT = ['gen','feb','mar','apr','mag','giu','lug','ago','set','ott','nov','dic'];
function etichettaMese(iso) { return MESI_IT[parseInt(iso.slice(5,7),10)-1] + " '" + iso.slice(2,4); }

function disegnaBarre(serie, idGrafico, idMesi, passo) {
  const max = Math.max(1, ...serie.map(x => x.nostri + x.esterni));
  document.getElementById(idGrafico).innerHTML = serie.map(x => {
    const tot = x.nostri + x.esterni;
    let seg = '';
    if (x.esterni) seg += '<div class="seg-esterni" style="height:' + Math.max(1, Math.round(x.esterni / max * 100)) + '%"></div>';
    if (x.nostri) seg += '<div class="seg-nostri" style="height:' + Math.max(1, Math.round(x.nostri / max * 100)) + '%"></div>';
    return '<div class="colonna" title="' + etichettaMese(x.mese) + ' — ' + tot + ' revisioni: ' +
           x.nostri + ' parco nostro, ' + x.esterni + ' esterni">' + seg + '</div>';
  }).join('');
  document.getElementById(idMesi).innerHTML = serie.map((x, i) =>
    '<span>' + (i % passo === 0 ? etichettaMese(x.mese) : '') + '</span>').join('');
}

async function caricaStat() {
  const r = await api('/api/dekra');
  document.getElementById('stat-vuoto').style.display = r.vuoto ? '' : 'none';
  document.getElementById('stat-contenuto').style.display = r.vuoto ? 'none' : '';
  if (r.vuoto) return;
  const it = d => d.slice(8,10) + '/' + d.slice(5,7) + '/' + d.slice(0,4);
  const pctNostri = Math.round(r.passaggi_nostri / r.passaggi * 100);
  const ultimi12 = r.mensile.slice(-13, -1);
  const media12 = ultimi12.length ? Math.round(ultimi12.reduce((s, x) => s + x.nostri + x.esterni, 0) / ultimi12.length) : 0;
  const arretrati = r.arretrato.nostri + r.arretrato.esterni;
  document.getElementById('stat-kpi').innerHTML = `
    <div class="kpi"><span class="muted">Revisioni fatte in linea</span><b>${r.passaggi}</b><span class="muted">dal ${it(r.dal)} al ${it(r.al)}</span></div>
    <div class="kpi"><span class="muted">Veicoli distinti passati</span><b>${r.targhe}</b><span class="muted">media ${media12} revisioni/mese (ultimi 12)</span></div>
    <div class="kpi"><span class="muted">Dal nostro parco clienti</span><b>${r.passaggi_nostri} <small style="font-size:14px">(${pctNostri}%)</small></b><span class="muted">${r.targhe_nostre} veicoli</span></div>
    <div class="kpi"><span class="muted">Da fuori (solo revisione)</span><b>${r.passaggi_esterni} <small style="font-size:14px">(${100 - pctNostri}%)</small></b><span class="muted">${r.targhe_esterne} veicoli: candidati tagliandi</span></div>
    <div class="kpi"><span class="muted">Clienti fidelizzati</span><b>${r.fidelizzate}</b><span class="muted">targhe con 2+ revisioni da noi</span></div>
    <div class="kpi"><span class="muted">Non tornati (scaduti)</span><b>${arretrati}</b><span class="muted">${r.arretrato.nostri} parco nostro, ${r.arretrato.esterni} esterni: da richiamare</span></div>`;
  document.getElementById('stat-mensile-nota').textContent =
    'Ogni passaggio in linea documentato dal portale Dekra (esiti REGOLARI e non).';
  disegnaBarre(r.mensile, 'graf-mensile', 'mesi-mensile', 4);
  disegnaBarre(r.potenziale, 'graf-potenziale', 'mesi-potenziale', 2);
  document.querySelector('#stat-tabella tbody').innerHTML = r.mensile.map(x =>
    '<tr><td>' + etichettaMese(x.mese) + '</td><td>' + (x.nostri + x.esterni) + '</td><td>' +
    x.nostri + '</td><td>' + x.esterni + '</td></tr>').join('');
}

// ---- Scheda Impostazioni -------------------------------------------------
let IMP = null;
const TIMER_ANT = {};
const TESTI_INFO = {
  normale: {titolo: '✉️ Testo SMS normale', nota: "Primo avviso (revisione tra 2 mesi): è il testo delle liste SMS, della coda e dell'invio automatico."},
  arretrato: {titolo: '♻️ Testo SMS arretrato', nota: "Per i veicoli con revisione già scaduta. In coda e nell'invio automatico, se questo testo non esiste si usa quello normale."}
};
async function caricaImpostazioni() {
  IMP = await api('/api/impostazioni');
  ['normale', 'arretrato'].forEach(disegnaTesto);
}
function disegnaTesto(q) {
  const info = TESTI_INFO[q], t = IMP.sms.testi[q];
  const box = document.getElementById('imp-testo-' + q);
  box.innerHTML =
    '<h3>' + info.titolo + ' <span class="muted">(' + esc(t.file) + (t.esiste ? '' : ' — non ancora creato: qui c\\u0027è il predefinito') + ')</span></h3>' +
    '<div class="muted">' + info.nota + ' Massimo ' + IMP.sms.max + ' caratteri a messaggio.</div>' +
    '<div class="imp-segnaposto" style="margin:8px 0 4px">Segnaposto validi (clicca per inserire): ' +
      IMP.sms.segnaposto.map(p => '<button type="button" class="seg" data-p="' + p + '">' + p + '</button>').join('') + '</div>' +
    '<textarea id="imp-ta-' + q + '" spellcheck="false"></textarea>' +
    '<div class="muted" id="imp-conta-' + q + '"></div>' +
    '<div class="imp-anteprima"><b>Anteprima</b> <span class="muted">con un veicolo di esempio inventato: <span id="imp-esempio-' + q + '"></span></span>' +
      '<div class="msg" id="imp-msg-' + q + '"></div><div id="imp-len-' + q + '"></div>' +
      '<div class="muted" id="imp-notarga-' + q + '"></div><div class="imp-errori" id="imp-err-' + q + '"></div></div>' +
    '<div style="margin-top:8px"><button type="button" class="principale" id="imp-salva-' + q + '">💾 Salva testo</button> ' +
      '<button type="button" id="imp-ripr-' + q + '">↩️ Ripristina testo predefinito</button> <span id="imp-esito-' + q + '" class="muted"></span></div>';
  const ta = document.getElementById('imp-ta-' + q);
  ta.value = t.testo;
  ta.addEventListener('input', () => anteprimaTesto(q));
  box.querySelectorAll('.seg').forEach(b => b.addEventListener('click', () => inserisciSegnaposto(q, b.dataset.p)));
  document.getElementById('imp-salva-' + q).addEventListener('click', () => salvaTesto(q));
  document.getElementById('imp-ripr-' + q).addEventListener('click', () => ripristinaTesto(q));
  anteprimaTesto(q);
}
function inserisciSegnaposto(q, segnaposto) {
  const ta = document.getElementById('imp-ta-' + q);
  const a = ta.selectionStart, b = ta.selectionEnd;
  ta.value = ta.value.slice(0, a) + segnaposto + ta.value.slice(b);
  ta.focus();
  ta.selectionStart = ta.selectionEnd = a + segnaposto.length;
  anteprimaTesto(q);
}
function anteprimaTesto(q) {
  const ta = document.getElementById('imp-ta-' + q);
  document.getElementById('imp-conta-' + q).textContent = ta.value.length + ' caratteri nel testo (il messaggio finale, con nome, modello, targa e mese, è nell\\u0027anteprima)';
  clearTimeout(TIMER_ANT[q]);
  TIMER_ANT[q] = setTimeout(async () => {
    const r = await api('/api/impostazioni', {azione: 'anteprima', quale: q, testo: ta.value});
    const errori = r.errori || [];
    document.getElementById('imp-esempio-' + q).textContent = r.esempio || '';
    document.getElementById('imp-msg-' + q).innerHTML = r.messaggio ? esc(r.messaggio) : '<span class="muted">(correggi gli errori per vedere il messaggio)</span>';
    document.getElementById('imp-len-' + q).innerHTML = !r.messaggio ? '' :
      '<span class="' + (r.oltre_limite ? 'oltre' : '') + '">' + r.caratteri + ' caratteri su ' + r.max + '</span>' +
      (r.oltre_limite ? ' <span class="oltre">⚠️ OLTRE IL LIMITE: questo messaggio non verrebbe inviato (resterebbe in coda)</span>' : ' ✔️ entro il limite') +
      (r.variante && !r.oltre_limite ? ' <span class="muted">· per stare nel limite è stato accorciato: ' + esc(r.variante) + '</span>' : '');
    document.getElementById('imp-notarga-' + q).textContent = r.messaggio ? 'Senza targa: ' + r.messaggio_senza_targa + ' (' + r.caratteri_senza_targa + ' caratteri)' : '';
    document.getElementById('imp-err-' + q).innerHTML = errori.map(e => '⛔ ' + esc(e)).join('<br>');
    document.getElementById('imp-salva-' + q).disabled = errori.length > 0;
  }, 200);
}
async function salvaTesto(q) {
  const ta = document.getElementById('imp-ta-' + q), esito = document.getElementById('imp-esito-' + q);
  const r = await api('/api/impostazioni', {azione: 'salva_testo', quale: q, testo: ta.value});
  if (!r.ok) { esito.className = 'imp-errori'; esito.textContent = r.errore || 'Errore nel salvataggio.'; return; }
  IMP = r.impostazioni;
  esito.className = 'muted';
  esito.textContent = r.salvato ? '✔️ Salvato. Il testo precedente è nella copia di riserva ' + IMP.sms.testi[q].file + '.bak' : 'Nessuna modifica da salvare.';
  ta.value = IMP.sms.testi[q].testo;
  anteprimaTesto(q);
}
function ripristinaTesto(q) {
  document.getElementById('imp-ta-' + q).value = IMP.sms.testi[q].predefinito;
  anteprimaTesto(q);
  const esito = document.getElementById('imp-esito-' + q);
  esito.className = 'muted';
  esito.textContent = 'Caricato il testo predefinito (non ancora salvato). Se contiene {TEL_OFFICINA}, scrivi al suo posto il numero reale dell\\u0027officina prima di salvare.';
}

document.querySelectorAll('nav button').forEach(b => b.addEventListener('click', () => {
  document.querySelectorAll('nav button').forEach(x => x.classList.remove('attivo'));
  b.classList.add('attivo');
  ['chiamate','recupero','cerca','invii','stat','filtri','impostazioni','aiuto'].forEach(t => document.getElementById('tab-' + t).style.display = (t === b.dataset.tab ? '' : 'none'));
  if (b.dataset.tab === 'recupero') caricaRecupero();
  if (b.dataset.tab === 'filtri') caricaFiltri();
  if (b.dataset.tab === 'invii') caricaInvii();
  if (b.dataset.tab === 'stat') caricaStat();
  if (b.dataset.tab === 'impostazioni') caricaImpostazioni();
}));
document.querySelectorAll('.filtri button[data-f]').forEach(b => b.addEventListener('click', () => {
  document.querySelectorAll('.filtri button[data-f]').forEach(x => x.classList.remove('attivo'));
  b.classList.add('attivo'); FILTRO = b.dataset.f;
  if (MESE) { MESE = ''; document.getElementById('mese-futuro').value = ''; caricaChiamate(); }
  else mostraChiamate();
}));
document.getElementById('cerca-chiamate').addEventListener('input', mostraChiamate);
document.getElementById('sel-tutti').addEventListener('change', e => {
  document.querySelectorAll('#tabella-chiamate tbody input[type=checkbox]').forEach(cb => {
    cb.checked = e.target.checked;
    cb.dispatchEvent(new Event('change'));
  });
});
document.getElementById('mese-futuro').addEventListener('change', e => {
  MESE = e.target.value || '';
  document.querySelectorAll('.filtri button[data-f]').forEach(x => x.classList.toggle('attivo', !MESE && x.dataset.f === FILTRO));
  caricaChiamate();
});
carica();
</script>
</body>
</html>
"""


def _json(handler: BaseHTTPRequestHandler, dati, codice=200):
    corpo = json.dumps(dati, ensure_ascii=False).encode("utf-8")
    handler.send_response(codice)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(corpo)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(corpo)


def _riassunto_invio(canale: str, esito: dict) -> str:
    """Frase riassuntiva dell'esito di un invio bulk, per l'alert in dashboard."""
    fatti = "email inviate" if canale == "brevo" else "SMS inviati"
    parti = [f"{esito.get('inviati', 0)} {fatti}"]
    if esito.get("saltati_senza_email"):
        parti.append(f"{esito['saltati_senza_email']} senza indirizzo email (restano in coda)")
    if esito.get("saltati_senza_numero"):
        parti.append(f"{esito['saltati_senza_numero']} senza cellulare valido (restano in coda)")
    if esito.get("saltati_numero_doppio"):
        parti.append(f"{esito['saltati_numero_doppio']} con lo stesso numero di un altro SMS (restano in coda)")
    if esito.get("saltati_testo_lungo"):
        parti.append(f"{esito['saltati_testo_lungo']} con testo oltre 160 caratteri (restano in coda)")
    trattenute = esito.get("trattenute") or {}
    if trattenute:
        parti.append(f"{sum(trattenute.values())} trattenute, non inviabili (restano in coda): "
                     + ", ".join(f"{motivo} ({n})" for motivo, n in trattenute.items()))
    errori = esito.get("errori") or []
    if errori:
        parti.append(f"{len(errori)} errori:\n- " + "\n- ".join(errori))
    if esito.get("interrotto"):
        parti.append("invio interrotto: le voci non inviate restano in coda, riprova più tardi")
    return ". ".join(parti) + "."


def crea_handler(percorso_db: Path):
    # Connessione unica (le richieste sono serializzate da _lock) e cache dei
    # calcoli pesanti, invalidata a ogni scrittura e a ogni cambio di giorno.
    conn_condivisa = database.apri_db(percorso_db, condivisa_tra_thread=True)
    cache: dict = {}
    stato = {"giorno": date.today()}
    # Un invio bulk alla volta per canale (l'I/O di rete gira fuori da _lock).
    invio_in_corso = {"sms": False, "brevo": False}
    config_invii = percorso_db.parent / invii.NOME_FILE_CONFIG
    cartella_arrivo = percorso_db.parent.parent / "in_arrivo"
    cartella_arrivo.mkdir(exist_ok=True)

    def scadenze_cache(includi_esclusi: bool = False):
        chiave = "tutte" if includi_esclusi else "attive"
        if chiave not in cache:
            cache[chiave] = calcola_scadenze(conn_condivisa, includi_esclusi=includi_esclusi)
        return cache[chiave]

    def recupero_cache():
        if "recupero" not in cache:
            cache["recupero"] = database.clienti_senza_veicolo(conn_condivisa)
        return cache["recupero"]

    def dati_mancanti_cache():
        # Veicoli fuori gestione senza data: in lista solo se chiamabili.
        if "dati_mancanti" not in cache:
            from .telefoni import valuta_campo
            righe = []
            n_veicoli, _ = raggruppa_veicoli_cliente(conn_condivisa)
            for r in database.veicoli_dati_mancanti(conn_condivisa):
                stato_tel, _, motivo = valuta_campo(r["telefono"] or "")
                if stato_tel not in ("cellulare", "fisso"):
                    continue
                righe.append({
                    "veicolo_id": r["veicolo_id"], "stato": "DATI_MANCANTI", "fase": "DATI_MANCANTI",
                    "scadenza": "", "immatricolazione": "", "fonte_data": "",
                    "ultima_revisione": "", "giorni": None,
                    "cliente": r["cliente"], "telefono": r["telefono"] or "",
                    "targa": r["targa"] or "", "telaio": r["telaio"] or "",
                    "marca": r["marca"] or "", "modello": r["modello"] or "",
                    "lead": "", "avviso": "", "ultimo_esito": "",
                    "telefono_stato": stato_tel, "telefono_motivo": motivo,
                    "fonte_file": r["file_origine"] or "", "in_coda": [],
                    "mai_contattato": True,
                    "cliente_id": r["cliente_id"], "n_veicoli": n_veicoli.get(r["cliente_id"], 0),
                    "e_piu_recente": False, "sms_ok": False, "sms_scelta": None,
                })
            righe.sort(key=lambda x: (x["telefono_stato"] != "cellulare", x["cliente"]))
            cache["dati_mancanti"] = righe
        return cache["dati_mancanti"]

    def invalida():
        cache.clear()

    def verifica_giorno():
        """La 'fase' di ogni scadenza (SMS / CHIAMATA / MESE_CORRENTE /
        ARRETRATO) è calcolata rispetto a date.today() del momento del calcolo
        e poi tenuta in cache per tutta la vita del processo. Se la dashboard
        resta accesa oltre la mezzanotte (tipico: finestra lasciata aperta da
        un giorno all'altro o dal primo del mese) la cache va buttata, altrimenti
        continua a mostrare la classificazione del giorno in cui è stata riempita
        (es. le revisioni di settembre ancora sotto "CHIAMATA (+1 mese)")."""
        oggi = date.today()
        if oggi != stato["giorno"]:
            stato["giorno"] = oggi
            cache.clear()

    class Handler(BaseHTTPRequestHandler):

        def log_message(self, *a):
            pass

        def _conn(self) -> sqlite3.Connection:
            return conn_condivisa

        def do_GET(self):
            url = urlparse(self.path)
            if url.path == "/":
                corpo = PAGINA.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(corpo)))
                self.end_headers()
                self.wfile.write(corpo)
                return
            with _lock:
                verifica_giorno()
                conn = self._conn()
                try:
                    if url.path == "/api/riepilogo":
                        lista = da_contattare(scadenze_cache())
                        lead = conn.execute("SELECT COUNT(*) AS n FROM lead_tcar WHERE veicolo_id IS NOT NULL").fetchone()["n"]
                        _json(self, {
                            "sms": sum(1 for s in lista if s.fase == "SMS" and s.ultimo_esito != "sms_inviato" and s.sms_ok),
                            "chiamate": sum(1 for s in lista if s.fase == "CHIAMATA"),
                            "mese_corrente": sum(1 for s in lista if s.fase == "MESE_CORRENTE"),
                            "cold": sum(1 for s in lista if s.fase == "ARRETRATO" and s.mai_contattato),
                            "dati_mancanti": len(dati_mancanti_cache()),
                            "da_recuperare": len(recupero_cache()),
                            "lead": lead,
                        })
                    elif url.path == "/api/chiamate":
                        mese = parse_qs(url.query).get("mese", [""])[0]
                        if mese:
                            # Interrogazione libera: tutte le scadenze di quel mese
                            # (anche future oltre le fasi operative), esclusi i gestiti.
                            lista = [s for s in scadenze_cache()
                                     if s.scadenza and s.scadenza.strftime("%Y-%m") == mese
                                     and s.ultimo_esito not in ("appuntamento", "non_interessato")]
                            lista.sort(key=lambda s: (s.scadenza, s.cliente))
                        else:
                            lista = da_contattare(scadenze_cache())
                        in_coda: dict[int, list] = {}
                        for r in conn.execute("SELECT veicolo_id, canale FROM code_invio WHERE inviato_il IS NULL"):
                            in_coda.setdefault(r["veicolo_id"], []).append(r["canale"])
                        _json(self, {"chiamate": [{
                            "veicolo_id": s.veicolo_id, "stato": s.stato, "fase": s.fase,
                            "scadenza": s.scadenza.strftime("%d/%m/%Y") if s.scadenza else "",
                            "immatricolazione": s.data_immatricolazione.strftime("%d/%m/%Y") if s.data_immatricolazione else "",
                            "fonte_data": "presunta" if s.fonte_data in ("mese_report", "mese_intervallo") else s.fonte_data,
                            "ultima_revisione": s.ultima_revisione.strftime("%d/%m/%Y") if s.ultima_revisione else "",
                            "giorni": s.giorni_rimanenti, "cliente": s.cliente,
                            "telefono": s.telefono, "targa": s.targa, "telaio": s.telaio,
                            "marca": s.marca, "modello": s.modello,
                            "lead": s.lead_tcar, "avviso": s.avviso, "ultimo_esito": s.ultimo_esito,
                            "telefono_stato": s.telefono_stato, "telefono_motivo": s.telefono_motivo,
                            "fonte_file": s.fonte_file,
                            "in_coda": in_coda.get(s.veicolo_id, []),
                            "mai_contattato": s.mai_contattato,
                            "ha_email": bool(s.email),
                            "cliente_id": s.cliente_id, "n_veicoli": s.n_veicoli,
                            "e_piu_recente": s.e_piu_recente, "sms_ok": s.sms_ok,
                            "sms_scelta": s.sms_scelta,
                        } for s in lista] + ([] if mese else dati_mancanti_cache())})
                    elif url.path == "/api/sms.xlsx":
                        from .sms import (TESTO_ARRETRATO_PREDEFINITO, TESTO_PREDEFINITO,
                                          _testo_template, crea_excel_smscafe, lista_sms)
                        arretrato = parse_qs(url.query).get("arretrato", ["0"])[0] == "1"
                        try:
                            righe = lista_sms(conn, arretrato=arretrato, base=percorso_db.parent.parent)
                        except ValueError as e:
                            return _json(self, {"errore": str(e)}, 400)
                        if arretrato:
                            template = _testo_template(percorso_db.parent / "sms_testo_arretrato.txt", TESTO_ARRETRATO_PREDEFINITO)
                        else:
                            template = _testo_template(percorso_db.parent / "sms_testo.txt", TESTO_PREDEFINITO)
                        corpo = crea_excel_smscafe(righe, template)
                        nome = "sms_arretrato_smscafe.xlsx" if arretrato else "sms_scadenze_smscafe.xlsx"
                        self.send_response(200)
                        self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                        self.send_header("Content-Disposition", f'attachment; filename="{nome}"')
                        self.send_header("Content-Length", str(len(corpo)))
                        self.end_headers()
                        self.wfile.write(corpo)
                    elif url.path == "/api/recuperare":
                        from .telefoni import valuta_campo
                        clienti = []
                        for r in recupero_cache():
                            d = dict(r)
                            d["telefono_stato"], _, d["telefono_motivo"] = valuta_campo(d.get("telefono") or "")
                            clienti.append(d)
                        _json(self, {"clienti": clienti})
                    elif url.path == "/api/code":
                        # Le voci trattenute (veicolo non più inviabile, stesso numero,
                        # testo oltre 160 caratteri) restano visibili con il loro motivo.
                        righe_sms = database.coda_invio(conn, "sms", solo_in_coda=False)
                        avviso_testo = ""
                        try:
                            testi = sms.testi_sms(percorso_db.parent)
                            sms.controlla_testi(testi, [r["scadenza"] for r in righe_sms if not r["inviato_il"]])
                            sms.annota_coda_sms(righe_sms, testi, blocca_oltre_limite=True)
                        except ValueError as e:
                            avviso_testo = str(e)   # testo non valido: gli invii SMS sono bloccati
                        _json(self, {
                            "sms": righe_sms[:400],
                            "brevo": database.coda_invio(conn, "brevo", solo_in_coda=False)[:400],
                            "avviso_testo": avviso_testo,
                        })
                    elif url.path == "/api/coda.xlsx":
                        # Solo le voci inviabili (le trattenute restano in coda, non nel file).
                        righe_coda = database.coda_invio(conn, "sms", solo_in_coda=True, solo_inviabili=True)
                        testi = sms.testi_sms(percorso_db.parent)
                        try:
                            sms.controlla_testi(testi, [r["scadenza"] for r in righe_coda])
                        except ValueError as e:
                            return _json(self, {"errore": str(e)}, 400)
                        righe = sms.righe_export_coda(righe_coda, testi)
                        corpo = sms.crea_excel_smscafe(righe, testi["normale"], testi["arretrato"])
                        self.send_response(200)
                        self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                        self.send_header("Content-Disposition", 'attachment; filename="coda_sms_smscafe.xlsx"')
                        self.send_header("Content-Length", str(len(corpo)))
                        self.end_headers()
                        self.wfile.write(corpo)
                    elif url.path == "/api/coda.csv":
                        canale = parse_qs(url.query).get("canale", ["sms"])[0]
                        righe = database.coda_invio(conn, canale, solo_in_coda=True, solo_inviabili=True)
                        import csv as csv_mod
                        import io
                        buf = io.StringIO()
                        w = csv_mod.writer(buf, delimiter=";")
                        if canale == "sms":
                            testi = sms.testi_sms(percorso_db.parent)
                            try:
                                sms.controlla_testi(testi, [r["scadenza"] for r in righe])
                            except ValueError as e:
                                corpo = str(e).encode("utf-8")
                                self.send_response(400)
                                self.send_header("Content-Type", "text/plain; charset=utf-8")
                                self.send_header("Content-Length", str(len(corpo)))
                                self.end_headers()
                                self.wfile.write(corpo)
                                return
                            w.writerow(["Telefono", "Nome", "Targa", "Scadenza", "Messaggio", "Caratteri", "Avviso"])
                            for r in sms.righe_export_coda(righe, testi):
                                w.writerow([r["telefono"], r["nome"], r["targa"], r["scadenza"], r["messaggio"],
                                            len(r["messaggio"]), sms.MOTIVO_TESTO_LUNGO if r["oltre_160"] else ""])
                            nome_file = "coda_sms_smscafe.csv"
                        else:
                            w.writerow(["EMAIL", "NOME", "TARGA", "MODELLO", "SCADENZA_REVISIONE"])
                            for r in righe:
                                if not r["email"]:
                                    continue
                                w.writerow([r["email"], r["cliente"], r["targa"] or "",
                                            " ".join(filter(None, [r["marca"], r["modello"]])),
                                            r["scadenza"] or ""])
                            nome_file = "coda_brevo.csv"
                        corpo = ("﻿" + buf.getvalue()).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/csv; charset=utf-8")
                        self.send_header("Content-Disposition", f'attachment; filename="{nome_file}"')
                        self.send_header("Content-Length", str(len(corpo)))
                        self.end_headers()
                        self.wfile.write(corpo)
                    elif url.path == "/api/filtri":
                        _json(self, {
                            "punti_vendita": [dict(r) for r in database.elenca_punti_vendita(conn)],
                            "flotte": [{"id": r["id"], "nome": r["nome"], "veicoli": r["veicoli"],
                                        "flotta": bool(r["flotta"])}
                                       for r in database.candidati_flotta(conn, soglia=4)],
                            "doppioni": database.trova_doppioni_veicoli(conn)[:80],
                            "conflitti": database.gruppi_veicoli_duplicati(conn)[:150],
                        })
                    elif url.path == "/api/dekra":
                        _json(self, database.statistiche_dekra(conn))
                    elif url.path == "/api/cerca":
                        q = parse_qs(url.query).get("q", [""])[0].strip()
                        clienti, troncato = self._cerca(conn, q, scadenze_cache(True))
                        _json(self, {"clienti": clienti, "troncato": troncato,
                                     "lead": self._cerca_lead(conn, q)})
                    elif url.path == "/api/veicoli-cliente":
                        self._veicoli_cliente(conn, parse_qs(url.query).get("cliente_id", [""])[0],
                                              scadenze_cache(True))
                    elif url.path == "/api/impostazioni":
                        _json(self, impostazioni.leggi(percorso_db.parent))
                    elif url.path == "/api/in-arrivo":
                        _json(self, {"files": in_arrivo.elenca(cartella_arrivo, conn)})
                    elif url.path == "/api/invii-config":
                        cfg = invii.leggi_config(config_invii)
                        _json(self, invii.stato(cfg))
                    else:
                        _json(self, {"errore": "non trovato"}, 404)
                finally:
                    pass

        def do_POST(self):
            lunghezza = int(self.headers.get("Content-Length", 0))
            dati = json.loads(self.rfile.read(lunghezza) or b"{}")
            # Gli invii fanno I/O di rete: NON devono tenere _lock (la dashboard
            # resterebbe congelata per tutta la durata dell'invio).
            if self.path == "/api/invii-verifica-brevo":
                return self._verifica_brevo()
            if self.path == "/api/invii-prova":
                return self._invii_prova(dati)
            if self.path == "/api/coda-invia":
                return self._coda_invia(dati)
            with _lock:
                verifica_giorno()
                conn = self._conn()
                try:
                    if self.path == "/api/esito":
                        self._esito(conn, dati)
                    elif self.path == "/api/nuovo-cliente":
                        self._nuovo_cliente(conn, dati)
                    elif self.path == "/api/nuovo-veicolo":
                        self._nuovo_veicolo(conn, dati)
                    elif self.path == "/api/pv":
                        database.imposta_esclusione(conn, str(dati["codice"]), bool(dati["escluso"]))
                        invalida()
                        _json(self, {"ok": True})
                    elif self.path == "/api/flotta":
                        database.imposta_flotta(conn, dati["cliente_id"], bool(dati["flotta"]))
                        invalida()
                        _json(self, {"ok": True})
                    elif self.path == "/api/coda":
                        ids = [int(i) for i in dati.get("veicolo_ids", [])]
                        canale = dati.get("canale", "sms")
                        scadenze_map = {s.veicolo_id: s.scadenza.isoformat() if s.scadenza else ""
                                        for s in scadenze_cache(True) if s.veicolo_id in set(ids)}
                        esito = database.aggiungi_a_coda(conn, ids, canale, scadenze_map)
                        invalida()
                        msg = f"{esito['aggiunti']} clienti aggiunti alla coda {canale.upper()}"
                        if esito["gia_in_coda"]:
                            msg += f" ({esito['gia_in_coda']} erano già in coda)"
                        msg += "."
                        if esito["scartati"]:
                            msg += (f"\n{esito['scartati']} NON aggiunti perché non inviabili:\n- "
                                    + "\n- ".join(f"{motivo}: {quanti}" for motivo, quanti in esito["motivi"].items()))
                        _json(self, {"ok": True, "messaggio": msg, **esito})
                    elif self.path == "/api/sms-scelta":
                        valore = dati.get("valore")
                        try:
                            database.imposta_sms_scelta(conn, int(dati.get("veicolo_id", 0)), valore)
                        except (ValueError, TypeError) as e:
                            return _json(self, {"errore": str(e)}, 400)
                        invalida()
                        _json(self, {"ok": True})
                    elif self.path == "/api/impostazioni":
                        try:
                            risposta = impostazioni.applica(percorso_db.parent, dati)
                        except ValueError as e:
                            return _json(self, {"ok": False, "errore": str(e)}, 400)
                        invalida()
                        _json(self, risposta)
                    elif self.path == "/api/coda-inviata":
                        n = database.segna_coda_inviata(conn, dati.get("canale", "sms"))
                        invalida()
                        _json(self, {"ok": True, "messaggio": f"Invio registrato per {n} clienti (data di oggi)."})
                    elif self.path == "/api/coda-svuota":
                        n = database.svuota_coda(conn, dati.get("canale", "sms"))
                        invalida()
                        _json(self, {"ok": True, "messaggio": f"Coda svuotata: {n} voci rimosse."})
                    elif self.path == "/api/coda-rimuovi":
                        database.rimuovi_da_coda(conn, int(dati.get("id", 0)))
                        invalida()
                        _json(self, {"ok": True})
                    elif self.path in ("/api/in-arrivo-importa", "/api/in-arrivo-scarta"):
                        try:
                            if self.path.endswith("importa"):
                                esito = in_arrivo.importa(conn, cartella_arrivo, dati.get("nome", ""))
                                invalida()
                                _json(self, esito)
                            else:
                                in_arrivo.scarta(cartella_arrivo, dati.get("nome", ""))
                                _json(self, {"ok": True})
                        except Exception as e:
                            _json(self, {"errore": str(e)[:200]}, 400)
                    elif self.path == "/api/aggiorna":
                        self._aggiorna(conn, dati, invalida)
                    elif self.path == "/api/doppioni":
                        if dati.get("azione") == "unisci":
                            database.unisci_veicoli(conn, dati["id_telaio"], dati["id_targa"])
                            invalida()
                            _json(self, {"ok": True, "messaggio": "Schede unite: telaio, targa e storico ora sono su un veicolo solo."})
                        else:
                            database.ignora_doppione(conn, dati.get("chiave", ""))
                            _json(self, {"ok": True, "messaggio": "Registrato: sono veicoli diversi."})
                    elif self.path == "/api/assegna-veicolo":
                        self._assegna_veicolo(conn, dati)
                    elif self.path == "/api/conflitti":
                        if dati.get("azione") == "tutti":
                            unite = database.unisci_veicoli_duplicati(conn)
                            invalida()
                            _json(self, {"ok": True, "messaggio": f"Unite {len(unite)} schede duplicate."})
                        else:
                            msg = database.risolvi_duplicato(conn, [int(i) for i in dati.get("ids", [])],
                                                             dati.get("azione", ""))
                            invalida()
                            _json(self, {"ok": True, "messaggio": msg})
                    elif self.path == "/api/telefono":
                        self._telefono(conn, dati)
                    elif self.path == "/api/sms-segna":
                        from .sms import lista_sms, segna_inviati
                        righe = lista_sms(conn, arretrato=bool(dati.get("arretrato")),
                                          base=percorso_db.parent.parent)
                        n = segna_inviati(conn, righe)
                        invalida()
                        _json(self, {"ok": True, "messaggio": f"Registrato 'sms inviato' su {n} veicoli."})
                    else:
                        _json(self, {"errore": "non trovato"}, 404)
                finally:
                    pass

        # ---- Invii automatici (I/O di rete: fuori da _lock) ------------------

        def _verifica_brevo(self):
            cfg = invii.leggi_config(config_invii)
            _json(self, invii.verifica_brevo(cfg))

        def _invii_prova(self, dati):
            canale = dati.get("canale")
            destinatario = (dati.get("destinatario") or "").strip()
            if canale not in ("brevo", "sms"):
                return _json(self, {"errore": "canale non valido"}, 400)
            if not destinatario:
                return _json(self, {"errore": "indica un indirizzo email o un numero di cellulare"}, 400)
            cfg = invii.leggi_config(config_invii)
            if not invii.stato(cfg).get(canale):
                return _json(self, {"errore": f"Modulo {canale} non installato o non configurato "
                                              "(dati/config_invii.txt)."}, 400)
            _json(self, invii.prova(canale, cfg, destinatario, percorso_db.parent))

        def _coda_invia(self, dati):
            canale = dati.get("canale", "brevo")
            if canale not in ("brevo", "sms"):
                return _json(self, {"errore": "canale non valido"}, 400)

            with _lock:
                if invio_in_corso.get(canale):
                    return _json(self, {"errore": f"Invio {canale.upper()} già in corso, attendere."}, 409)
                invio_in_corso[canale] = True
            try:
                with _lock:
                    verifica_giorno()
                    conn = self._conn()
                    cfg = invii.leggi_config(config_invii)
                    if not invii.stato(cfg).get(canale):
                        return _json(self, {"errore": f"Modulo {canale} non installato o non configurato "
                                                      "(dati/config_invii.txt)."}, 400)
                    # Ricontrollo d'invio: parte solo chi è ancora inviabile adesso
                    # (punto vendita escluso dopo l'inserimento, flotta, veicolo non
                    # più il più recente, stesso numero, testo oltre 160 caratteri).
                    # Le voci trattenute NON si cancellano: restano in coda.
                    tutte = database.coda_invio(conn, canale, solo_in_coda=True)
                    if canale == "sms":
                        try:
                            testi = sms.testi_sms(percorso_db.parent)
                            sms.controlla_testi(testi, [r["scadenza"] for r in tutte])
                            sms.annota_coda_sms(tutte, testi, blocca_oltre_limite=True)
                        except ValueError:
                            pass   # testo non valido: lo segnala invii.invia, che si ferma
                    righe = [r for r in tutte if not r["trattenuta"]]
                    trattenute: dict[str, int] = {}
                    for r in tutte:
                        if r["trattenuta"]:
                            trattenute[r["motivo"]] = trattenute.get(r["motivo"], 0) + 1
                if not righe:
                    if trattenute:
                        return _json(self, {"inviati": 0, "salvati": 0, "trattenute": trattenute,
                                            "messaggio": _riassunto_invio(canale, {"trattenute": trattenute})})
                    return _json(self, {"inviati": 0, "salvati": 0, "messaggio": "Coda vuota."})

                # I/O di rete con lock rilasciato: la dashboard resta reattiva.
                esito = invii.invia(canale, righe, cfg, percorso_db.parent)
                esito["trattenute"] = trattenute

                with _lock:
                    conn = self._conn()
                    n = database.segna_righe_coda_inviate(conn, esito.get("inviati_ids", []), canale)
                    invalida()
                esito["salvati"] = n
                esito["messaggio"] = _riassunto_invio(canale, esito)
                _json(self, esito)
            finally:
                with _lock:
                    invio_in_corso[canale] = False

        def _esito(self, conn, dati):
            veicolo_id = dati.get("veicolo_id")
            esito = dati.get("esito")
            note = (dati.get("note") or "").strip()
            row = conn.execute(
                "SELECT v.id, v.cliente_id, c.nome FROM veicoli v JOIN clienti c ON c.id = v.cliente_id WHERE v.id = ?",
                (veicolo_id,),
            ).fetchone()
            if not row:
                return _json(self, {"errore": "veicolo non trovato"}, 404)
            scadenze = {s.veicolo_id: s for s in scadenze_cache(True)}
            s = scadenze.get(veicolo_id)
            scadenza_iso = s.scadenza.isoformat() if s and s.scadenza else ""
            risposta = {"ok": True}
            if esito == "revisione_fatta":
                data_rev = date.fromisoformat(dati.get("data") or date.today().isoformat())
                database.registra_revisione(conn, veicolo_id, data_rev)
                invalida()
                nuove = scadenze_cache(True)
                prossima = next((x.scadenza for x in nuove if x.veicolo_id == veicolo_id), None)
                if prossima:
                    risposta["messaggio"] = f"Revisione registrata. Prossima chiamata: scadenza {prossima.strftime('%d/%m/%Y')}."
            elif esito == "non_possiede_piu":
                database.dismetti_veicolo(conn, veicolo_id)
                attivi = conn.execute(
                    "SELECT COUNT(*) AS n FROM veicoli WHERE cliente_id = ? AND attivo = 1",
                    (row["cliente_id"],),
                ).fetchone()["n"]
                if attivi == 0:
                    risposta["avviso_recupero"] = (f"{row['nome']} è rimasto senza veicoli in scadenzario: "
                                                   f"lo trovi nella scheda 'Da recuperare' per registrare la nuova auto.")
            database.registra_contatto(conn, veicolo_id, scadenza_iso, esito, note)
            invalida()
            _json(self, risposta)

        def _aggiorna(self, conn, dati, invalida_cache):
            import base64
            nome = Path(dati.get("nome", "file.xlsx")).name
            if not nome.lower().endswith((".xlsx", ".xls", ".pdf")):
                return _json(self, {"errore": "sono accettati file Excel (.xlsx/.xls) o il PDF del portale Dekra"}, 400)
            cartella = percorso_db.parent.parent / "import"
            cartella.mkdir(parents=True, exist_ok=True)
            percorso = cartella / nome
            percorso.write_bytes(base64.b64decode(dati.get("contenuto", "")))

            maiuscolo = nome.upper()
            try:
                if nome.lower().endswith(".pdf"):
                    from .parser_dekra import leggi_pdf_dekra
                    righe = leggi_pdf_dekra(percorso)
                    if not righe:
                        return _json(self, {"errore": "il PDF non sembra un export del portale Dekra"}, 400)
                    esito = database.importa_dekra(conn, righe, nome)
                    dettaglio = (f"Dekra: {esito['righe']} passaggi letti, {esito['nuove']} nuovi, "
                                 f"{esito['revisioni']} revisioni aggiunte allo storico, "
                                 f"{esito['non_agganciate']} di veicoli esterni")
                elif "ESTRAZIONELEADS" in maiuscolo.replace(" ", ""):
                    from .parser_tcar import leggi_export_lead
                    leads = leggi_export_lead(percorso)
                    esito = database.importa_lead_tcar(conn, leads, nome)
                    dettaglio = (f"lead Tcar: {esito['lead']} letti, {esito['match']} agganciati, "
                                 f"{esito['arricchiti']} veicoli arricchiti")
                elif "AXSCCF" in maiuscolo:
                    from .parser_ccf import leggi_report_ccf
                    righe, pv = leggi_report_ccf(percorso)
                    esito = database.importa_righe(conn, righe, nome, pv)
                    dettaglio = (f"WinDrakkar CCF: {esito['righe']} righe, {esito['nuovi']} veicoli nuovi, "
                                 f"{esito['aggiornati']} aggiornati")
                    if esito["trasferiti"]:
                        dettaglio += f", {len(esito['trasferiti'])} veicoli passati a un nuovo proprietario"
                else:
                    from .parser_immatricolazioni import leggi_file_immatricolazioni
                    righe = leggi_file_immatricolazioni(percorso)
                    if righe:
                        esito = database.importa_immatricolazioni(conn, righe, nome)
                        dettaglio = (f"immatricolazioni: {esito['righe']} righe, "
                                     f"{esito['date_aggiornate']} date aggiornate, "
                                     f"{esito['nuovi']} veicoli nuovi, "
                                     f"{esito['targhe_aggiunte']} targhe aggiunte")
                        if esito["trasferiti"]:
                            dettaglio += f", {len(esito['trasferiti'])} veicoli passati a un nuovo proprietario"
                        if esito["divergenze"]:
                            dettaglio += f", {len(esito['divergenze'])} divergenze data da verificare"
                    else:
                        from .parser_storico import leggi_file_storico
                        righe_storico = leggi_file_storico(percorso)
                        if not righe_storico:
                            return _json(self, {"errore": "formato non riconosciuto: rinomina il file "
                                                "con mese e anno (es. AGOSTO 2026.xlsx) se è l'immatricolazioni "
                                                "mensile, oppure controlla le intestazioni delle colonne "
                                                "(Telaio o Targa+Cliente) se è un file storico/usato"}, 400)
                        esito = database.importa_storico(conn, righe_storico, nome)
                        dettaglio = (f"storico/usato: {esito['righe']} righe, "
                                     f"{esito['nuovi']} veicoli nuovi, {esito['aggiornati']} aggiornati, "
                                     f"{esito['revisioni']} revisioni/scadenze registrate")
                        if esito["trasferiti"]:
                            dettaglio += f", {len(esito['trasferiti'])} veicoli passati a un nuovo proprietario"
                invalida_cache()
                _json(self, {"ok": True, "dettaglio": dettaglio})
            except Exception as e:
                _json(self, {"errore": f"import fallito: {str(e)[:120]}"}, 500)

        def _telefono(self, conn, dati):
            from .telefoni import valuta_campo
            cliente_id = dati.get("cliente_id")
            if not cliente_id:
                veicolo = conn.execute(
                    "SELECT cliente_id FROM veicoli WHERE id = ?", (dati.get("veicolo_id"),)
                ).fetchone()
                if not veicolo:
                    return _json(self, {"errore": "veicolo non trovato"}, 404)
                cliente_id = veicolo["cliente_id"]
            nuovo = (dati.get("telefono") or "").strip()
            stato, numero, motivo = valuta_campo(nuovo)
            # Se il numero è ancora anomalo chiedi conferma (a meno di forzatura).
            if stato not in ("cellulare", "fisso") and not dati.get("forza"):
                dettaglio = f"{stato.replace('_', ' ')}" + (f": {motivo}" if motivo else "")
                return _json(self, {"ok": False, "avvertenza": f"Il numero sembra ancora anomalo ({dettaglio})."})
            conn.execute(
                "UPDATE clienti SET telefono = ? WHERE id = ?",
                (numero if stato in ("cellulare", "fisso") else nuovo, cliente_id),
            )
            conn.commit()
            invalida()
            _json(self, {"ok": True})

        def _nuovo_cliente(self, conn, dati):
            from .telefoni import valuta_campo
            nome = " ".join((dati.get("nome") or "").split()).upper()
            targa = (dati.get("targa") or "").strip().upper().replace(" ", "")
            telaio = (dati.get("telaio") or "").strip().upper().replace(" ", "")
            imm = dati.get("imm") or ""
            rev = dati.get("ultima_revisione") or ""
            email = (dati.get("email") or "").strip()
            if not nome:
                return _json(self, {"errore": "il nome è obbligatorio"}, 400)
            if not targa:
                return _json(self, {"errore": "la targa è obbligatoria"}, 400)
            if not imm and not rev and not database.trova_veicoli(conn, targa, telaio):
                return _json(self, {"errore": "serve la data di immatricolazione o dell'ultima revisione"}, 400)
            if email and "@" not in email:
                return _json(self, {"errore": "l'email non sembra valida"}, 400)
            try:
                data_imm = date.fromisoformat(imm) if imm else None
                data_rev = date.fromisoformat(rev) if rev else None
            except ValueError:
                return _json(self, {"errore": "data non valida"}, 400)
            telefono = None
            if (dati.get("telefono") or "").strip():
                stato, numero, motivo = valuta_campo(dati["telefono"])
                if stato not in ("cellulare", "fisso") and not dati.get("forza"):
                    return _json(self, {"avvertenza": f"Il numero sembra anomalo ({stato.replace('_', ' ')}" + (f": {motivo}" if motivo else "") + ")."})
                telefono = numero if stato in ("cellulare", "fisso") else dati["telefono"].strip()
            omonimo = conn.execute("SELECT COUNT(*) AS n FROM clienti WHERE nome = ?", (nome,)).fetchone()["n"]
            if omonimo and not dati.get("forza"):
                return _json(self, {"avvertenza": f"Esiste già un cliente con nome {nome}: se è la stessa persona, aggiungi l'auto dalla sua scheda. Se è un omonimo, salva comunque."})
            cliente_id = conn.execute(
                "INSERT INTO clienti (nome, telefono, email, chiave_nome) VALUES (?, ?, ?, ?)",
                (nome, telefono, email or None, database.chiave_nome(nome))).lastrowid
            conn.commit()
            try:
                esito = database.assegna_veicolo(
                    conn, cliente_id, targa=targa, telaio=telaio or None,
                    marca=(dati.get("marca") or "").strip().upper(),
                    modello=(dati.get("modello") or "").strip().upper(),
                    data_imm=data_imm, ultima_revisione=data_rev)
            except ValueError as e:
                return _json(self, {"errore": str(e)}, 400)
            veicolo_id = esito["veicolo_id"]
            invalida()
            s = next((x for x in scadenze_cache(True) if x.veicolo_id == veicolo_id), None)
            msg = f"Cliente {nome} registrato."
            if esito["da"]:
                msg += f" Il veicolo era intestato a {esito['da']}: ora è suo."
            if s and s.scadenza:
                msg += f" Prossima revisione entro il {s.scadenza.strftime('%d/%m/%Y')}."
            _json(self, {"ok": True, "messaggio": msg})

        def _nuovo_veicolo(self, conn, dati):
            targa = (dati.get("targa") or "").strip().upper().replace(" ", "")
            if not targa:
                return _json(self, {"errore": "targa obbligatoria"}, 400)
            imm = dati.get("imm") or ""
            rev = dati.get("ultima_revisione") or ""
            if not imm and not rev and not database.trova_veicoli(conn, targa):
                return _json(self, {"errore": "serve la data di immatricolazione o dell'ultima revisione"}, 400)
            try:
                esito = database.assegna_veicolo(
                    conn, dati["cliente_id"], targa=targa,
                    marca=(dati.get("marca") or "").upper(), modello=(dati.get("modello") or "").upper(),
                    data_imm=date.fromisoformat(imm) if imm else None,
                    ultima_revisione=date.fromisoformat(rev) if rev else None)
            except ValueError as e:
                return _json(self, {"errore": str(e)}, 400)
            invalida()
            s = next((x for x in scadenze_cache(True) if x.veicolo_id == esito["veicolo_id"]), None)
            msg = "Veicolo registrato." if esito["creato"] else f"Veicolo già in archivio (era di {esito['da'] or 'questo cliente'}): ora è intestato a questo cliente."
            if s and s.scadenza:
                msg += f" Prossima revisione entro il {s.scadenza.strftime('%d/%m/%Y')}."
            _json(self, {"ok": True, "messaggio": msg})

        def _assegna_veicolo(self, conn, dati):
            """Assegna un veicolo (id, targa o telaio) a un cliente esistente o nuovo."""
            targa = (dati.get("targa") or "").strip().upper().replace(" ", "")
            telaio = (dati.get("telaio") or "").strip().upper().replace(" ", "")
            veicolo_id = dati.get("veicolo_id")
            esistenti = database.trova_veicoli(conn, targa, telaio) if (targa or telaio) else []
            if veicolo_id:
                esistenti = esistenti or conn.execute(
                    "SELECT v.*, c.nome AS cliente_nome FROM veicoli v JOIN clienti c ON c.id = v.cliente_id WHERE v.id = ?",
                    (veicolo_id,)).fetchall()
            cliente_id = dati.get("cliente_id")
            nuovo = dati.get("nuovo_cliente") or {}
            if not cliente_id:
                nome = " ".join((nuovo.get("nome") or "").split()).upper()
                if not nome:
                    return _json(self, {"errore": "scegli un cliente o indica il nome del nuovo"}, 400)
                if conn.execute("SELECT 1 FROM clienti WHERE nome = ?", (nome,)).fetchone() and not dati.get("forza"):
                    return _json(self, {"avvertenza": f"Esiste già un cliente {nome}: cercalo e sceglilo dall'elenco. Se è un omonimo, conferma per crearne uno nuovo."})
            correnti = {e["cliente_id"] for e in esistenti}
            if esistenti and (cliente_id not in correnti) and not dati.get("forza"):
                attuale = ", ".join(sorted({e["cliente_nome"] for e in esistenti}))
                return _json(self, {"avvertenza": f"Il veicolo risulta intestato a {attuale}. Lo assegno al nuovo cliente?"})
            if not cliente_id:
                cliente_id = conn.execute(
                    "INSERT INTO clienti (nome, telefono, chiave_nome) VALUES (?, ?, ?)",
                    (nome, (nuovo.get("telefono") or "").strip() or None, database.chiave_nome(nome))).lastrowid
                conn.commit()
            try:
                imm = dati.get("imm") or ""
                rev = dati.get("ultima_revisione") or ""
                esito = database.assegna_veicolo(
                    conn, cliente_id, targa=targa or None, telaio=telaio or None, veicolo_id=veicolo_id,
                    marca=(dati.get("marca") or "").upper(), modello=(dati.get("modello") or "").upper(),
                    data_imm=date.fromisoformat(imm) if imm else None,
                    ultima_revisione=date.fromisoformat(rev) if rev else None)
            except ValueError as e:
                return _json(self, {"errore": str(e)}, 400)
            invalida()
            nome_cliente = conn.execute("SELECT nome FROM clienti WHERE id = ?", (cliente_id,)).fetchone()["nome"]
            msg = (f"Veicolo creato e intestato a {nome_cliente}." if esito["creato"]
                   else f"Veicolo intestato a {nome_cliente}" + (f" (prima: {esito['da']})." if esito["da"] else "."))
            _json(self, {"ok": True, "messaggio": msg, "veicolo_id": esito["veicolo_id"]})

        def _veicoli_cliente(self, conn, cliente_id, scadenze_tutte):
            """Tutte le vetture di un cliente con scadenza e stato SMS (riquadro "più veicoli")."""
            try:
                cid = int(cliente_id)
            except (TypeError, ValueError):
                return _json(self, {"errore": "cliente non valido"}, 400)
            cliente = conn.execute("SELECT id, nome FROM clienti WHERE id = ?", (cid,)).fetchone()
            if not cliente:
                return _json(self, {"errore": "cliente non trovato"}, 404)
            scadenze = {s.veicolo_id: s for s in scadenze_tutte}
            vecchi = conn.execute(
                "SELECT * FROM veicoli WHERE cliente_id = ? ORDER BY IFNULL(data_immatricolazione,'') DESC, id DESC",
                (cid,)).fetchall()
            inviabili = database.veicoli_inviabili(conn, [v["id"] for v in vecchi])
            veicoli = []
            for v in vecchi:
                s = scadenze.get(v["id"])
                in_gestione = bool(v["attivo"]) and not v["archiviato"]
                veicoli.append({
                    "id": v["id"], "marca": v["marca"] or "", "modello": v["modello"] or "",
                    "targa": v["targa"] or "", "telaio": v["telaio"] or "",
                    "immatricolazione": (date.fromisoformat(v["data_immatricolazione"]).strftime("%d/%m/%Y")
                                         if v["data_immatricolazione"] else ""),
                    "scadenza": s.scadenza.strftime("%d/%m/%Y") if s and s.scadenza else "",
                    "in_gestione": in_gestione,
                    "stato": ("" if in_gestione else ("archiviato" if v["attivo"] else "dismesso")),
                    "e_piu_recente": bool(s.e_piu_recente) if s else False,
                    "sms_scelta": v["sms_scelta"],
                    "sms_ok": not inviabili.get(v["id"], ""),
                    "motivo": inviabili.get(v["id"], ""),
                })
            return _json(self, {"cliente_id": cid, "cliente": cliente["nome"], "veicoli": veicoli})

        @staticmethod
        def _cerca_lead(conn, q):
            """Lead Tcar non agganciati a veicoli nostri: non hanno una scheda
            cliente, quindi la ricerca normale non li può trovare."""
            filtro = f"%{q}%"
            righe = conn.execute(
                """SELECT * FROM lead_tcar
                   WHERE veicolo_id IS NULL
                     AND (IFNULL(cognome,'') || ' ' || IFNULL(nome,'') LIKE ?
                          OR IFNULL(nome,'') || ' ' || IFNULL(cognome,'') LIKE ?
                          OR telefoni LIKE ? OR email LIKE ? OR targa LIKE ? OR telaio LIKE ?)
                   ORDER BY creazione DESC LIMIT 30""",
                (filtro,) * 6,
            ).fetchall()
            return [{"nome": f"{r['cognome'] or ''} {r['nome'] or ''}".strip(),
                     "telefoni": r["telefoni"] or "", "email": r["email"] or "",
                     "marca": r["marca"] or "", "modello": r["modello"] or "",
                     "targa": r["targa"] or "", "telaio": r["telaio"] or "",
                     "campagna": r["campagna"] or "", "stato": r["stato"] or "",
                     "creazione": (r["creazione"] or "")[:10]} for r in righe]

        @staticmethod
        def _cerca(conn, q, scadenze_tutte):
            # Tollerante: le parole del nome in qualsiasi ordine ("mario rossi" trova
            # "ROSSI MARIO"); targa, telaio e telefono anche scritti con spazi o trattini.
            parole = q.split()
            compatto = "".join(ch for ch in q if ch not in " -./")
            nome_ok = " AND ".join("c.nome LIKE ?" for _ in parole) or "0"
            def senza(col):
                return f"REPLACE(REPLACE(REPLACE(REPLACE(IFNULL({col},''), ' ', ''), '-', ''), '.', ''), '/', '')"
            clienti = conn.execute(
                f"""SELECT DISTINCT c.* FROM clienti c
                   LEFT JOIN veicoli v ON v.cliente_id = c.id
                   WHERE ({nome_ok}) OR c.telefono LIKE ? OR v.targa LIKE ? OR v.telaio LIKE ?
                      OR (? != '' AND ({senza('c.telefono')} LIKE ? OR {senza('v.targa')} LIKE ?
                                       OR {senza('v.telaio')} LIKE ?))
                   ORDER BY c.nome LIMIT 151""",
                (*[f"%{w}%" for w in parole], f"%{q}%", f"%{q}%", f"%{q}%",
                 compatto, f"%{compatto}%", f"%{compatto}%", f"%{compatto}%"),
            ).fetchall()
            scadenze = {s.veicolo_id: s for s in scadenze_tutte}
            out = []
            troncato = len(clienti) > 150
            for c in clienti[:150]:
                veicoli = []
                for v in conn.execute(
                    "SELECT * FROM veicoli WHERE cliente_id = ? ORDER BY IFNULL(data_immatricolazione,'') DESC",
                    (c["id"],),
                ):
                    s = scadenze.get(v["id"])
                    eventi = [f"revisione il {r['data_revisione']} ({r['fonte']})" for r in conn.execute(
                        "SELECT data_revisione, fonte FROM revisioni_effettuate WHERE veicolo_id = ? ORDER BY data_revisione DESC LIMIT 3",
                        (v["id"],))]
                    eventi += [f"{k['data_contatto'][:10]}: {k['esito'].lower().replace('_', ' ')}" +
                               (f" — {k['note'][:60]}" if k["note"] else "") for k in conn.execute(
                        "SELECT data_contatto, esito, note FROM contatti WHERE veicolo_id = ? ORDER BY data_contatto DESC LIMIT 4",
                        (v["id"],))]
                    if v["importato_at"]:
                        eventi.append(f"ultimo import {v['importato_at'][:10]}: {v['ultimo_file'] or v['file_origine'] or ''}")
                    elif v["file_origine"]:
                        eventi.append(f"fonte dati: {v['file_origine']}")
                    veicoli.append({
                        "id": v["id"],
                        "marca": v["marca"] or "", "modello": v["modello"] or "",
                        "targa": v["targa"] or "", "telaio": v["telaio"] or "",
                        "attivo": bool(v["attivo"]) and not v["archiviato"],
                        "archiviato": bool(v["archiviato"]),
                        "scadenza": s.scadenza.strftime("%d/%m/%Y") if s and s.scadenza and v["attivo"] and not v["archiviato"] else "",
                        "eventi": eventi,
                        "e_piu_recente": bool(s.e_piu_recente) if s else False,
                        "sms_ok": bool(s.sms_ok) if s else False,
                        "sms_scelta": v["sms_scelta"],
                    })
                n_veicoli = max((scadenze[v["id"]].n_veicoli for v in veicoli if v["id"] in scadenze), default=0)
                out.append({"id": c["id"], "cliente_id": c["id"], "nome": c["nome"],
                            "telefono": c["telefono"] or "", "email": c["email"] or "",
                            "n_veicoli": n_veicoli, "veicoli": veicoli})
            return out, troncato

    return Handler


def avvia(percorso_db: Path, porta: int = 8765, apri_browser: bool = True, rete: bool = False) -> None:
    for esito in database.esegui_backup(percorso_db):
        print(f"Backup database → {esito}")
    host = "0.0.0.0" if rete else "127.0.0.1"
    indirizzo = f"http://127.0.0.1:{porta}"
    try:
        server = ThreadingHTTPServer((host, porta), crea_handler(percorso_db))
    except OSError:
        # Porta già occupata: c'è un'altra istanza della dashboard accesa su
        # questo PC. Non ne parte una nuova: si riapre solo il browser su quella.
        import time
        lucchetto = percorso_db.parent / "in_uso.lock"
        acceso_da = ""
        try:
            testo = lucchetto.read_text(encoding="utf-8", errors="replace").strip()
            giorni = (time.time() - lucchetto.stat().st_mtime) / 86400
            acceso_da = f" ({testo})" if testo else ""
        except OSError:
            giorni = 0
        print("=" * 62)
        print(f"  La dashboard è GIÀ IN ESECUZIONE su questo PC{acceso_da}.")
        print(f"  Riapro solo il browser su {indirizzo} — non riparte.")
        if giorni >= 1:
            print("")
            print("  ⚠ È accesa da più di un giorno: le scadenze potrebbero")
            print("    mostrare la classificazione di un giorno passato.")
            print("    Meglio CHIUDERE quella finestra nera e rilanciare l'avvio,")
            print("    così i conteggi del mese in corso ripartono corretti.")
        print("=" * 62)
        if apri_browser:
            import webbrowser
            webbrowser.open(indirizzo)
        return
    # Uso da cartella condivisa: UNA postazione alla volta. Il lucchetto in
    # dati/ blocca l'apertura contemporanea da un altro PC (rischio corruzione).
    import getpass
    import socket
    import time
    lucchetto = percorso_db.parent / "in_uso.lock"
    postazione = f"{getpass.getuser()} su {socket.gethostname()}"
    if lucchetto.exists():
        try:
            eta = time.time() - lucchetto.stat().st_mtime
            occupante = lucchetto.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            eta, occupante = 9999, "?"
        stessa_postazione = socket.gethostname() in occupante
        if eta < 180 and not stessa_postazione:
            print("=" * 62)
            print(f"  ⚠ PROGRAMMA GIÀ IN USO da: {occupante}")
            print("  Si lavora UNA postazione alla volta: chiuderlo lì, poi riaprire qui.")
            print("  (Se sei certo che non sia aperto da nessuna parte, elimina il file")
            print(f"   {lucchetto} e riprova.)")
            print("=" * 62)
            server.server_close()
            return
    try:
        lucchetto.write_text(f"{postazione} dalle {time.strftime('%H:%M del %d/%m/%Y')}", encoding="utf-8")
    except OSError:
        pass

    def _batticuore():
        while True:
            time.sleep(60)
            try:
                lucchetto.touch()
            except OSError:
                pass

    threading.Thread(target=_batticuore, daemon=True).start()

    print("=" * 62)
    print(f"  Dashboard attiva su {indirizzo}  (in uso da: {postazione})")
    if rete:
        import socket
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
            print(f"  Dagli altri PC dell'ufficio: http://{ip}:{porta}")
        except Exception:
            print("  Modalità rete attiva: raggiungibile dagli altri PC su questo indirizzo IP.")
    print("  NON CHIUDERE questa finestra: tiene accesa la dashboard.")
    print("  Se chiudi il browser per sbaglio, riapri quell'indirizzo")
    print("  o rifai doppio click sull'icona di avvio.")
    print("=" * 62)
    if apri_browser:
        import webbrowser
        threading.Timer(0.5, lambda: webbrowser.open(indirizzo)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard fermata.")
    finally:
        try:
            lucchetto.unlink(missing_ok=True)
        except OSError:
            pass
