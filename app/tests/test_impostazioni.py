"""Test della scheda Impostazioni (dati finti, cartelle temporanee, nessun file reale).

Esecuzione dalla radice Revisioni:  .venv/bin/python -B app/tests/test_impostazioni.py
La scheda contiene SOLO i due testi SMS (normale e arretrato). Verifica:
- testi SMS: salvataggio valido, rifiuto dei testi non validi (file intatto),
  testo oltre 160 segnalato in anteprima, copia di riserva .bak, scrittura atomica;
- config_invii.txt e backup_percorso.txt NON sono più esposti né scrivibili da
  /api/impostazioni: la GET non li restituisce, le vecchie azioni salva_config e
  salva_backup danno 400, i campi extra sono ignorati, nessuno dei due file viene
  letto, creato o modificato (e nessun segreto compare mai nelle risposte);
- API GET/POST /api/impostazioni;
- il JavaScript della dashboard supera `node --check` (se node è installato).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _finti import TESTO_OK, Esiti, apri_finto  # noqa: E402

from revisioni import impostazioni, invii, sms  # noqa: E402

t = Esiti()
check = t.check

SEGRETO_API = "chiave-api-finta-Zk81Qx"
SEGRETO_SMS = "password-finta-Hd42Lp"
CONFIG = (
    "# Configurazione di prova (dati finti)\r\n"
    "# questa riga di commento deve restare\r\n"
    "\r\n"
    f"brevo_api_key        = {SEGRETO_API}\r\n"
    "brevo_mittente_email = vecchia@example.com      # indirizzo verificato\r\n"
    "brevo_mittente_nome  = Officina Finta\r\n"
    "brevo_reply_to       =\r\n"
    "brevo_template_id    = 7\r\n"
    "# gateway SMS\r\n"
    "sms_url            = http://127.0.0.1:9/sms?tipo=1\r\n"
    "sms_metodo         = GET\r\n"
    "sms_utente         = utente-finto\r\n"
    f"sms_password       = {SEGRETO_SMS}\r\n"
    "sms_mittente       = OFFFINTA\r\n"
    "sms_ok_contiene    = OK\r\n"
    "sms_pausa_ms       = 0\r\n"
)


def scrivi_config(cartella: Path, contenuto: str = CONFIG) -> Path:
    p = cartella / invii.NOME_FILE_CONFIG
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(contenuto)
    return p


def byte(p: Path) -> bytes:
    return p.read_bytes()


# --- anteprima -------------------------------------------------------------------------------
a = impostazioni.anteprima(TESTO_OK, "normale")
check(a["errori"] == [] and a["messaggio"].startswith("Gentile Montefiorito Della Rovere Maria Grazia")
      or a["messaggio"].startswith("Gentile Montefiorito Della") and a["caratteri"] == len(a["messaggio"]) <= 160,
      f"anteprima valida: messaggio con il veicolo di esempio ({a['caratteri']} caratteri)")
check("AB123CD" in a["messaggio"] and a["max"] == 160 and not a["oltre_limite"], "anteprima: targa di esempio e limite 160")
check("targa" not in a["messaggio_senza_targa"].lower() and "AB123CD" not in a["messaggio_senza_targa"],
      "anteprima: simulazione senza targa (sparisce anche la parola 'targa')")
check("Megane" in a["esempio"] or "MEGANE" in a["esempio"].upper(), "anteprima: descrive il veicolo di esempio")
lungo = TESTO_OK + " " + "Aperti dal lunedì al sabato con orario continuato per ogni esigenza di assistenza e tagliando. " * 2
a = impostazioni.anteprima(lungo, "normale")
check(a["errori"] == [] and a["oltre_limite"] and a["caratteri"] > 160, f"testo troppo lungo: anteprima lo segnala ({a['caratteri']} caratteri)")
a = impostazioni.anteprima("Gentile {nome}, targa [TARGA] {SCADENZA}", "normale")
check(len(a["errori"]) == 3 and a["messaggio"] == "" and not a["oltre_limite"], f"testo malformato: errori elencati ({len(a['errori'])}) e nessun messaggio")
check(any("{NOME}" in e and "{MESE}" in e for e in a["errori"]), "...con i segnaposto validi")
a = impostazioni.anteprima(sms.TESTO_PREDEFINITO, "normale")
check(any("TEL_OFFICINA" in e for e in a["errori"]), "il testo predefinito ({TEL_OFFICINA}) risulta non salvabile finché non si scrive il numero")
a_arr = impostazioni.anteprima("Gentile {NOME}, targa {TARGA}: revisione scaduta ({MESE}). Officina Finta 02 0000000", "arretrato")
check(a_arr["errori"] == [] and "scaduta" in a_arr["messaggio"], "anteprima del testo arretrato")
check(re.search(r"\b(gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre) \d{4}\b", a_arr["messaggio"]),
      "anteprima: il mese dell'esempio arretrato è un mese vero")
check(impostazioni.anteprima("  Ciao   {NOME}\n\n {MESE}  ", "normale")["caratteri_testo"] == len("Ciao {NOME} {MESE}"),
      "il testo è normalizzato su una riga (spazi e a capo)")
try:
    impostazioni.anteprima("x", "sconosciuto")
    check(False, "anteprima rifiuta un testo sconosciuto")
except ValueError:
    check(True, "anteprima rifiuta un testo sconosciuto")

# --- salvataggio dei testi ----------------------------------------------------------------------
with tempfile.TemporaryDirectory() as tmp:
    dati = Path(tmp) / "dati"
    r = impostazioni.leggi_testo(dati, "normale")
    check(not r["esiste"] and r["testo"] == sms.TESTO_PREDEFINITO and not (dati / "sms_testo.txt").exists(),
          "leggere un testo non ancora creato restituisce il predefinito senza creare il file")

    r = impostazioni.salva_testo(dati, "normale", TESTO_OK)
    f = dati / "sms_testo.txt"
    check(r["salvato"] and f.read_text(encoding="utf-8") == TESTO_OK and not r["copia_riserva"] and not (dati / "sms_testo.txt.bak").exists(),
          "primo salvataggio: file scritto, nessuna copia di riserva (non c'era niente prima)")
    nuovo = TESTO_OK.replace("Officina Finta", "Autofficina Finta")
    r = impostazioni.salva_testo(dati, "normale", nuovo)
    check(r["salvato"] and r["copia_riserva"] and f.read_text(encoding="utf-8") == nuovo
          and (dati / "sms_testo.txt.bak").read_text(encoding="utf-8").strip() == TESTO_OK,
          "secondo salvataggio: il testo precedente è nel .bak")
    check(impostazioni.salva_testo(dati, "normale", nuovo) == {"salvato": False, "motivo": "invariato", "caratteri_testo": len(nuovo)},
          "salvare lo stesso testo: 'invariato', nessuna scrittura")
    check((dati / "sms_testo.txt.bak").read_text(encoding="utf-8").strip() == TESTO_OK, "...e il .bak non viene sovrascritto con lo stesso testo")
    check(not [p for p in dati.iterdir() if p.name.endswith(".tmp")], "nessun file temporaneo rimasto")
    check(sms.testi_sms(dati)["normale"] == nuovo, "il testo salvato è quello che l'invio legge (sms.testi_sms)")

    prima = byte(f)
    for cattivo in ("Gentile {nome}, targa {TARGA}", "Gentile {NOME}, [TARGA]", "Gentile {NOME}, chiami {TEL_OFFICINA}", "   ", "Gentile {NOME}, {FOO}"):
        try:
            impostazioni.salva_testo(dati, "normale", cattivo)
            check(False, f"testo non valido rifiutato: {cattivo!r}")
        except ValueError as e:
            check("Testo SMS non valido" in str(e) and "{NOME}" in str(e), f"testo non valido rifiutato con messaggio chiaro: {cattivo!r}")
    check(byte(f) == prima, "dopo i rifiuti il file del testo è identico a prima")

    r = impostazioni.salva_testo(dati, "normale", lungo)
    check(r["salvato"] and impostazioni.anteprima(lungo)["oltre_limite"],
          "un testo oltre 160 caratteri si può salvare (l'anteprima avvisa e l'invio lo tratterrà)")
    r = impostazioni.salva_testo(dati, "arretrato", "Gentile {NOME}, la revisione di {TARGA} risulta scaduta. Officina Finta 02 0000000")
    check(r["salvato"] and (dati / "sms_testo_arretrato.txt").exists() and sms.testi_sms(dati)["arretrato"].startswith("Gentile"),
          "testo arretrato salvato nel suo file e letto dall'invio")
    try:
        impostazioni.salva_testo(dati, "altro", TESTO_OK)
        check(False, "salva_testo rifiuta un testo sconosciuto")
    except ValueError:
        check(True, "salva_testo rifiuta un testo sconosciuto")
    check(impostazioni.leggi_testo(dati, "normale")["esiste"] and impostazioni.leggi_testo(dati, "arretrato")["esiste"],
          "leggi_testo: i file ora esistono")

    # scrittura atomica: se os.replace fallisce il file originale non cambia e il temporaneo sparisce
    prima = byte(f)
    vero_replace = os.replace
    def replace_rotto(*a, **k):
        raise OSError("disco pieno (simulato)")
    os.replace = replace_rotto
    try:
        impostazioni.salva_testo(dati, "normale", TESTO_OK)
        check(False, "errore di scrittura propagato")
    except OSError:
        check(True, "errore di scrittura propagato")
    finally:
        os.replace = vero_replace
    check(byte(f) == prima and not [p for p in dati.iterdir() if p.name.endswith(".tmp")],
          "scrittura atomica: con un errore a metà il file originale è intatto e non restano temporanei")

# --- config e backup non fanno più parte del modulo -------------------------------------------------------------
for nome in ("leggi_config_pubblica", "salva_config", "aggiorna_righe_config", "leggi_backup", "salva_backup",
             "CAMPI_CONFIG", "SEGRETI", "NOME_BACKUP"):
    check(not hasattr(impostazioni, nome), f"impostazioni.{nome} non esiste più")
with tempfile.TemporaryDirectory() as tmp:
    dati = Path(tmp) / "dati"          # cartella dati inesistente: leggere non deve crearla né creare file
    pub = impostazioni.leggi(dati)
    check(set(pub) == {"sms"} and set(pub["sms"]) == {"max", "segnaposto", "testi"} and set(pub["sms"]["testi"]) == {"normale", "arretrato"},
          "leggi(): solo la sezione sms (testi normale e arretrato), niente config né backup")
    for azione in ("salva_config", "salva_backup"):
        try:
            impostazioni.applica(dati, {"azione": azione, "campi": {"sms_mittente": "X"}, "segreti": {"sms_password": "p"}, "percorso": "/x"})
            check(False, f"applica({azione}) rifiutata")
        except ValueError as e:
            check("solo i testi SMS" in str(e), f"applica({azione}) rifiutata con messaggio chiaro")
    check(not dati.exists(), "nessun file né cartella creati da leggi() e dalle azioni rifiutate")

# --- API --------------------------------------------------------------------------------------------------------
from revisioni.web import crea_handler  # noqa: E402

SEGRETO_NUOVO = "password-finta-nuova-55"
BACKUP_FINTO = "/percorso/finto/copie_extra"
NOMI_RIMOSSI = ("config_invii", "backup_percorso", "brevo", "sms_password", "sms_mittente", "segreti", "campi", "config", "backup")


def avvia(dati: Path):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), crea_handler(dati / "revisioni.db"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def chiama(percorso, corpo=None):
        data = json.dumps(corpo).encode() if corpo is not None else None
        req = urllib.request.Request(base + percorso, data=data, headers={"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(req) as r:
                grezzo = r.read().decode("utf-8")
                return r.status, json.loads(grezzo), grezzo
        except urllib.error.HTTPError as e:
            grezzo = e.read().decode("utf-8")
            return e.code, json.loads(grezzo), grezzo
    return srv, chiama


def foto(dati: Path) -> dict:
    """Nome -> contenuto di tutti i file della cartella dati, tranne il database."""
    return {p.name: p.read_bytes() for p in dati.iterdir() if p.is_file() and not p.name.startswith("revisioni.db")}


# 1) cartella dati con config_invii.txt (segreti finti) e backup_percorso.txt già presenti: restano identici
with tempfile.TemporaryDirectory() as tmp:
    conn = apri_finto(tmp)
    conn.close()
    dati = Path(tmp) / "dati"
    cfgp = scrivi_config(dati)
    bkp = dati / "backup_percorso.txt"
    bkp.write_text(BACKUP_FINTO, encoding="utf-8")
    (dati / "sms_testo.txt").write_text(TESTO_OK, encoding="utf-8")
    config_prima, backup_prima = byte(cfgp), byte(bkp)
    srv, chiama = avvia(dati)

    st, imp, grezzo = chiama("/api/impostazioni")
    check(st == 200 and set(imp) == {"sms"}, "GET /api/impostazioni: solo la sezione sms (niente config, niente backup)")
    check(SEGRETO_API not in grezzo and SEGRETO_SMS not in grezzo and BACKUP_FINTO not in grezzo
          and not any(n in grezzo for n in NOMI_RIMOSSI),
          "GET: nessun segreto, nessun percorso di backup, nessun nome di campo di config/backup nella risposta")
    check(imp["sms"]["max"] == 160 and imp["sms"]["segnaposto"] == ["{NOME}", "{MODELLO}", "{TARGA}", "{MESE}"]
          and imp["sms"]["testi"]["normale"]["testo"] == TESTO_OK and imp["sms"]["testi"]["normale"]["esiste"]
          and not imp["sms"]["testi"]["arretrato"]["esiste"] and imp["sms"]["testi"]["arretrato"]["predefinito"],
          "GET: testi, file esistenti, segnaposto validi, predefiniti")

    st, r, _ = chiama("/api/impostazioni", {"azione": "anteprima", "quale": "normale", "testo": "Ciao {NOME} targa [TARGA]"})
    check(st == 200 and r["errori"] and r["messaggio"] == "", "POST anteprima: errori per un segnaposto malformato")
    st, r, _ = chiama("/api/impostazioni", {"azione": "anteprima", "quale": "normale", "testo": lungo})
    check(st == 200 and r["oltre_limite"] and r["caratteri"] > 160, "POST anteprima: segnala l'oltre 160")

    st, r, _ = chiama("/api/impostazioni", {"azione": "salva_testo", "quale": "normale", "testo": "Gentile {nome}, ciao"})
    check(st == 400 and r["ok"] is False and "Testo SMS non valido" in r["errore"]
          and (dati / "sms_testo.txt").read_text(encoding="utf-8") == TESTO_OK, "POST salva_testo non valido: 400 e file intatto")
    nuovo = TESTO_OK.replace("Officina Finta", "Officina Prova")
    st, r, grezzo = chiama("/api/impostazioni", {"azione": "salva_testo", "quale": "normale", "testo": nuovo})
    check(st == 200 and r["ok"] and r["salvato"] and r["impostazioni"]["sms"]["testi"]["normale"]["testo"] == nuovo
          and (dati / "sms_testo.txt.bak").read_text(encoding="utf-8") == TESTO_OK, "POST salva_testo valido: salvato, riletto, .bak")
    check(set(r["impostazioni"]) == {"sms"} and not any(n in grezzo for n in NOMI_RIMOSSI),
          "POST salva_testo: la risposta riporta solo i testi (niente config né backup)")
    st, r, _ = chiama("/api/impostazioni", {"azione": "salva_testo", "quale": "arretrato",
                                            "testo": "Gentile {NOME}, targa {TARGA} scaduta. Officina Prova 02 0000000"})
    check(st == 200 and r["salvato"] and (dati / "sms_testo_arretrato.txt").exists(), "POST salva_testo arretrato")

    # le vecchie azioni sulla configurazione e sui backup sono rifiutate con un 400 chiaro, senza toccare i file
    for corpo in ({"azione": "salva_config", "campi": {"sms_mittente": "PROVA", "brevo_mittente_nome": "Officina Prova"},
                   "segreti": {"brevo_api_key": "", "sms_password": SEGRETO_NUOVO}},
                  {"azione": "salva_config", "campi": {"brevo_mittente_email": "xx"}},
                  {"azione": "salva_backup", "percorso": str(Path(tmp) / "extra")},
                  {"azione": "salva_backup", "percorso": ""}):
        st, r, grezzo = chiama("/api/impostazioni", corpo)
        check(st == 400 and r["ok"] is False and "solo i testi SMS" in r["errore"] and SEGRETO_NUOVO not in grezzo
              and SEGRETO_API not in grezzo and SEGRETO_SMS not in grezzo, f"POST {corpo['azione']}: 400 con messaggio chiaro, nessun segreto nella risposta")
    check(byte(cfgp) == config_prima and byte(bkp) == backup_prima,
          "dopo salva_config/salva_backup: config_invii.txt e backup_percorso.txt identici byte per byte")

    # campi di config/backup allegati a un'azione valida: ignorati
    extra = {"campi": {"sms_mittente": "PROVA"}, "segreti": {"sms_password": SEGRETO_NUOVO}, "config": {"sms_pausa_ms": "1"},
             "percorso": str(Path(tmp) / "extra"), "backup": str(Path(tmp) / "extra")}
    st, r, grezzo = chiama("/api/impostazioni", {"azione": "anteprima", "quale": "normale", "testo": TESTO_OK, **extra})
    check(st == 200 and not r["errori"], "anteprima con campi config/backup allegati: ignorati")
    st, r, grezzo = chiama("/api/impostazioni", {"azione": "salva_testo", "quale": "normale", "testo": nuovo + " ", **extra})
    check(st == 200 and r["ok"] and set(r["impostazioni"]) == {"sms"} and SEGRETO_NUOVO not in grezzo,
          "salva_testo con campi config/backup allegati: ignorati e mai restituiti")
    check(byte(cfgp) == config_prima and byte(bkp) == backup_prima and not (Path(tmp) / "extra").exists(),
          "...config_invii.txt e backup_percorso.txt intatti, la cartella extra non viene creata")
    st, _, grezzo = chiama("/api/impostazioni")
    check(SEGRETO_NUOVO not in grezzo and SEGRETO_API not in grezzo and SEGRETO_SMS not in grezzo, "GET dopo le prove: ancora nessun segreto")

    check(chiama("/api/impostazioni", {"azione": "boh"})[0] == 400, "azione sconosciuta: 400")
    check(chiama("/api/impostazioni", {})[0] == 400, "richiesta senza azione: 400")
    check(byte(cfgp) == config_prima and byte(bkp) == backup_prima, "config e backup ancora identici a fine prove")
    # unici file cambiati o creati: i due testi SMS e la copia di riserva del normale
    dopo = foto(dati)
    cambiati = {n for n in dopo if n not in {cfgp.name, bkp.name} and dopo[n] != {cfgp.name: config_prima, bkp.name: backup_prima}.get(n)}
    check(cambiati == {"sms_testo.txt", "sms_testo.txt.bak", "sms_testo_arretrato.txt"}, f"file cambiati o creati: solo i testi SMS e il .bak ({sorted(cambiati)})")
    check(not [n for n in dopo if n.endswith(".tmp")], "nessun temporaneo rimasto")
    srv.shutdown()

# 2) cartella dati SENZA config_invii.txt né backup_percorso.txt: l'API non li crea
with tempfile.TemporaryDirectory() as tmp:
    conn = apri_finto(tmp)
    conn.close()
    dati = Path(tmp) / "dati"
    check(not (dati / invii.NOME_FILE_CONFIG).exists() and not (dati / "backup_percorso.txt").exists(), "partenza: né config né backup")
    srv, chiama = avvia(dati)
    chiama("/api/impostazioni")
    chiama("/api/impostazioni", {"azione": "anteprima", "quale": "arretrato", "testo": TESTO_OK})
    chiama("/api/impostazioni", {"azione": "salva_testo", "quale": "normale", "testo": TESTO_OK})
    chiama("/api/impostazioni", {"azione": "salva_config", "campi": {"sms_mittente": "PROVA"}, "segreti": {"sms_password": SEGRETO_NUOVO}})
    chiama("/api/impostazioni", {"azione": "salva_backup", "percorso": str(Path(tmp) / "extra")})
    chiama("/api/impostazioni", {"azione": "salva_testo", "quale": "arretrato", "testo": TESTO_OK, "campi": {"sms_mittente": "PROVA"}, "percorso": "/x"})
    check(not (dati / invii.NOME_FILE_CONFIG).exists() and not (dati / "backup_percorso.txt").exists() and not (Path(tmp) / "extra").exists(),
          "GET/POST /api/impostazioni (anche salva_config/salva_backup): config_invii.txt e backup_percorso.txt non vengono creati")
    check({p.name for p in dati.iterdir() if p.is_file() and not p.name.startswith("revisioni.db")} == {"sms_testo.txt", "sms_testo_arretrato.txt"},
          "in cartella dati compaiono solo i due file dei testi SMS")
    srv.shutdown()

# --- pagina: struttura e JavaScript ------------------------------------------------------------------------------
from revisioni import web  # noqa: E402

pag = web.PAGINA
check('data-tab="impostazioni"' in pag and "⚙️ Impostazioni" in pag and 'id="tab-impostazioni"' in pag, "dashboard: scheda ⚙️ Impostazioni presente")
check("⚙️ Filtri" not in pag and "🧹 Filtri" in pag, "il pulsante dei filtri è stato rinominato in 🧹 Filtri")
scheda = pag[pag.index('id="tab-impostazioni"'):pag.index('id="tab-aiuto"')]
for ident in ("imp-testo-normale", "imp-testo-arretrato"):
    check(f'id="{ident}"' in scheda, f"markup: elemento #{ident}")
for ident in ("imp-config", "imp-segreti", "imp-esito-config", "imp-backup", "imp-backup-stato", "imp-esito-backup"):
    check(f'id="{ident}"' not in pag, f"markup: #{ident} rimosso")
check("config_invii" not in scheda and "backup_percorso" not in scheda and "<input" not in scheda and "password" not in scheda.lower(),
      "la scheda non contiene sezioni, campi o password per config_invii.txt / backup_percorso.txt")
for funzione in ("caricaImpostazioni", "disegnaTesto", "anteprimaTesto", "salvaTesto", "ripristinaTesto", "inserisciSegnaposto"):
    check(re.search(rf"(async )?function {funzione}\(", pag) is not None, f"JS: funzione {funzione}")
for funzione in ("disegnaConfig", "salvaConfig", "salvaBackup"):
    check(re.search(rf"function {funzione}\(", pag) is None and f"{funzione}(" not in pag, f"JS: funzione {funzione} rimossa")
check("ripristina" in pag.lower() and "Ripristina testo predefinito" in pag, "pulsante 'Ripristina testo predefinito'")
check('type="password"' not in pag and "vuoto = non cambiare" not in pag and "imp-cfg-" not in pag and "imp-seg-" not in pag,
      "nessun campo password né campo di configurazione nella dashboard")
check("'salva_config'" not in pag and "'salva_backup'" not in pag and "salva_testo" in pag and "'anteprima'" in pag,
      "JS: usa solo le azioni anteprima e salva_testo")
leg = pag[pag.index('id="tab-aiuto"'):]
check("⚙️ Impostazioni" in leg and "solo i due testi SMS" in leg and "non si cambiano da qui" in leg
      and "anteprima" in leg and "ripristino del testo predefinito" in leg and ".bak" in leg
      and "parametri non segreti" not in leg and "si possono solo sostituire" not in leg,
      "Legenda: la scheda contiene solo i due testi SMS (anteprima, contatore, ripristino, .bak), il resto non si cambia da lì")
# gli escape: nel JS servito non devono restare sequenze rotte per backslash singoli
m = re.search(r"<script>(.*)</script>", pag, re.S)
js = m.group(1)
check(m is not None and "\\u0027" in js and "Finché" in js, "JS: escape \\u0027 passati correttamente")

node = shutil.which("node") or ("/opt/homebrew/bin/node" if Path("/opt/homebrew/bin/node").exists() else None)
if node:
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "pagina.js"
        f.write_text(js, encoding="utf-8")
        r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
        check(r.returncode == 0, "node --check sul JavaScript della dashboard" + (": " + r.stderr[:300] if r.returncode else ""))
else:
    print("SALTATO: node non installato, JavaScript non verificato")

t.chiudi()
