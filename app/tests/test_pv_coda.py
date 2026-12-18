"""Test punti vendita e inviabilità della coda (dati finti, DB temporaneo).

Esecuzione dalla radice Revisioni:  .venv/bin/python -B app/tests/test_pv_coda.py
Verifica: normalizzazione dei codici PV ("6" = "06"), PV 06 e 28 esclusi, PV
vuoto incluso, migrazione idempotente, codici sconosciuti censiti, e che una voce
messa in coda PRIMA dell'esclusione non parte (né in invio né in export) ma
resta visibile in coda con il motivo.
"""
import csv
import io
import json
import sys
import tempfile
import threading
import urllib.request
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _finti import (TELEFONI, TESTO_OK, Esiti, apri_finto, cliente, database,  # noqa: E402
                    imm_per_scadenza, scrivi_testo, veicolo)

from revisioni.parser_ccf import RigaVeicolo  # noqa: E402
from revisioni.scadenze import calcola_scadenze  # noqa: E402

t = Esiti()
check = t.check
oggi = date.today()

# --- norm_pv ---------------------------------------------------------------
check(database.norm_pv("6") == "06" and database.norm_pv(" 06 ") == "06" and database.norm_pv("006") == "06",
      "norm_pv: '6', ' 06 ', '006' -> '06'")
check(database.norm_pv("28") == "28" and database.norm_pv("0") == "00" and database.norm_pv("100") == "100",
      "norm_pv: 28 -> 28, 0 -> 00, 100 -> 100")
check(database.norm_pv("") == "" and database.norm_pv(None) == "" and database.norm_pv(" AB ") == "AB",
      "norm_pv: vuoto resta vuoto, non numerico resta com'è (senza spazi)")


def riga_ccf(telaio, cliente_nome, pv, telefono="", ordine=date(2026, 1, 10)):
    return RigaVeicolo(
        punto_vendita=pv, marca="RENAULT", modello="CLIO", versione="", serie="", telaio=telaio,
        data_garanzia=None, ragione_sociale=cliente_nome, telefono=telefono, anno_ordine="26",
        numero_ordine="1", tipo_contratto="", data_ordine=ordine, documento_acquisto="",
        data_acquisto=None, listino="", data_riferimento=imm_per_scadenza(oggi, 0), fonte_data="data_garanzia")


with tempfile.TemporaryDirectory() as tmp:
    conn = apri_finto(tmp)

    # --- import CCF: codici grezzi normalizzati, codici nuovi censiti ----------
    righe = [
        riga_ccf("VF1TEST0000000001", "VERDONI MARCO", " 6 ", TELEFONI[0]),      # 06 = escluso
        riga_ccf("VF1TEST0000000002", "CASTELBIANCO ANNA", "28", TELEFONI[1]),   # 28 = escluso
        riga_ccf("VF1TEST0000000003", "MARLENGHI LUCA", "3", TELEFONI[2]),       # 03 = incluso
        riga_ccf("VF1TEST0000000004", "FERRUZZO SARA", "35", TELEFONI[3]),       # 35 = escluso (non nostro)
        riga_ccf("VF1TEST0000000005", "PANDOLINI IVO", "", TELEFONI[4]),         # vuoto = incluso
    ]
    database.importa_righe(conn, righe, "S0_A_axsccf_prova.xlsx", {"6": "CASTIGLIONE FINTA", "03": "SEDE FINTA"})
    pv = {r["telaio"]: r["punto_vendita"] for r in conn.execute("SELECT telaio, punto_vendita FROM veicoli")}
    check(pv["VF1TEST0000000001"] == "06" and pv["VF1TEST0000000003"] == "03" and pv["VF1TEST0000000002"] == "28",
          f"CCF: codici PV normalizzati ({pv})")
    check(pv["VF1TEST0000000005"] == "", "CCF: PV vuoto resta vuoto")
    tab = {r["codice"]: (r["escluso"], r["descrizione"]) for r in conn.execute("SELECT * FROM punti_vendita")}
    check(tab.get("06", (None,))[0] == 1 and tab.get("28", (None,))[0] == 1 and tab.get("35", (None,))[0] == 1,
          f"06, 28 e 35 esclusi di default (anche se il 28/35 non erano nell'intestazione): {tab}")
    check(tab.get("03", (None,))[0] == 0 and "" not in tab, "03 incluso; nessuna riga per il PV vuoto")
    check(tab["06"][1] == "CASTIGLIONE FINTA", "descrizione dell'intestazione '6' va sul codice '06'")

    # --- scadenzario: esclusi fuori, vuoto dentro ------------------------------
    visibili = {s.telaio for s in calcola_scadenze(conn, oggi=oggi)}
    check(visibili == {"VF1TEST0000000003", "VF1TEST0000000005"},
          f"scadenzario: solo PV 03 e PV vuoto ({sorted(visibili)})")
    check(len(calcola_scadenze(conn, oggi=oggi, includi_esclusi=True)) == 5, "con includi_esclusi tutti e 5")

    # --- inviabilità unica -----------------------------------------------------
    ids = {r["telaio"]: r["id"] for r in conn.execute("SELECT id, telaio FROM veicoli")}
    inv = database.veicoli_inviabili(conn, list(ids.values()))
    check(inv[ids["VF1TEST0000000003"]] == "" and inv[ids["VF1TEST0000000005"]] == "",
          "veicoli_inviabili: PV 03 e PV vuoto inviabili")
    check(inv[ids["VF1TEST0000000001"]] == database.MOTIVO_PV_ESCLUSO
          and inv[ids["VF1TEST0000000002"]] == database.MOTIVO_PV_ESCLUSO,
          "veicoli_inviabili: PV 06 e 28 -> 'punto vendita escluso'")
    esito = database.aggiungi_a_coda(conn, list(ids.values()), "sms", {})
    check(esito["aggiunti"] == 2 and esito["scartati"] == 3
          and esito["motivi"] == {database.MOTIVO_PV_ESCLUSO: 3},
          f"aggiungi_a_coda scarta i 3 esclusi e dice perché: {esito}")
    check(conn.execute("SELECT COUNT(*) FROM code_invio").fetchone()[0] == 2, "in coda solo le 2 voci inviabili")

    # --- altri motivi: dismesso, archiviato, flotta ----------------------------
    cf = cliente(conn, "TRASPORTI FINTI SRL", TELEFONI[5], flotta=1)
    vf = veicolo(conn, cf, targa="FF111FF", imm=imm_per_scadenza(oggi, 0))
    cd = cliente(conn, "DISMESSI FINTI", TELEFONI[6])
    vd = veicolo(conn, cd, targa="DD222DD", imm=imm_per_scadenza(oggi, 0), attivo=0)
    ca = cliente(conn, "ARCHIVIATI FINTI", TELEFONI[7])
    va = veicolo(conn, ca, targa="AA333AA", imm=imm_per_scadenza(oggi, 0), archiviato=1)
    inv = database.veicoli_inviabili(conn, [vf, vd, va, 99999])
    check(inv[vf] == database.MOTIVO_FLOTTA and inv[vd] == database.MOTIVO_NON_ATTIVO
          and inv[va] == database.MOTIVO_ARCHIVIATO and inv[99999] == database.MOTIVO_NON_TROVATO,
          f"flotta / dismesso / archiviato / inesistente: {inv}")

    # --- migrazione: codici grezzi già nel DB ------------------------------------
    c9 = cliente(conn, "MIGRAZIONE FINTA", TELEFONI[0])
    v9 = veicolo(conn, c9, targa="MM444MM", imm=imm_per_scadenza(oggi, 0), pv=" 6")
    v10 = veicolo(conn, c9, targa="MM555MM", imm=imm_per_scadenza(oggi, 0), pv="5")
    v11 = veicolo(conn, c9, targa="MM666MM", imm=imm_per_scadenza(oggi, 0), pv="61")   # codice mai censito
    conn.close()
    conn = database.apri_db(Path(tmp) / "dati" / "revisioni.db")   # _migra a ogni apertura
    p = {r["id"]: r["punto_vendita"] for r in conn.execute("SELECT id, punto_vendita FROM veicoli")}
    check(p[v9] == "06" and p[v10] == "05" and p[v11] == "61", f"migrazione normalizza i PV esistenti: {p[v9]!r} {p[v10]!r} {p[v11]!r}")
    tab = {r["codice"]: r["escluso"] for r in conn.execute("SELECT * FROM punti_vendita")}
    check(tab.get("61") == 1 and tab.get("05") == 0, f"codice 61 mai visto creato ed escluso, 05 incluso: {tab}")
    foto = [tuple(r) for r in conn.execute("SELECT id, punto_vendita FROM veicoli ORDER BY id")]
    foto_pv = [tuple(r) for r in conn.execute("SELECT * FROM punti_vendita ORDER BY codice")]
    conn.close()
    conn = database.apri_db(Path(tmp) / "dati" / "revisioni.db")
    check(foto == [tuple(r) for r in conn.execute("SELECT id, punto_vendita FROM veicoli ORDER BY id")]
          and foto_pv == [tuple(r) for r in conn.execute("SELECT * FROM punti_vendita ORDER BY codice")],
          "migrazione idempotente: una seconda apertura non cambia niente")
    conn.close()

# --- 'Da recuperare' con il filtro PV ---------------------------------------------
with tempfile.TemporaryDirectory() as tmp:
    conn = apri_finto(tmp)
    conn.execute("INSERT INTO punti_vendita (codice, descrizione, escluso) VALUES ('03', 'SEDE FINTA', 0)")
    conn.execute("INSERT INTO punti_vendita (codice, descrizione, escluso) VALUES ('28', 'RIVENDITORE FINTO', 1)")
    for nome, pv_ in (("RECUPERO NOSTRO", "03"), ("RECUPERO ESCLUSO", "28"), ("RECUPERO VUOTO", None)):
        c = cliente(conn, nome, TELEFONI[0])
        veicolo(conn, c, targa="RR" + str(abs(hash(nome)) % 900 + 100) + "RR", imm=imm_per_scadenza(oggi, 0),
                pv=pv_, attivo=0)
    nomi = {r["nome"] for r in database.clienti_senza_veicolo(conn)}
    check(nomi == {"RECUPERO NOSTRO", "RECUPERO VUOTO"},
          f"Da recuperare: stesso filtro PV dello scadenzario ({sorted(nomi)})")
    conn.close()

# --- riga in coda, poi PV escluso: non parte, ma resta visibile -----------------------
with tempfile.TemporaryDirectory() as tmp:
    conn = apri_finto(tmp)
    conn.execute("INSERT INTO punti_vendita (codice, descrizione, escluso) VALUES ('03', 'SEDE FINTA', 0)")
    ca = cliente(conn, "CODA UNO", TELEFONI[0], "uno@example.com")
    cb = cliente(conn, "CODA DUE", TELEFONI[1], "due@example.com")
    va = veicolo(conn, ca, targa="CA111AA", imm=imm_per_scadenza(oggi, 2), pv="03")
    vb = veicolo(conn, cb, targa="CB222BB", imm=imm_per_scadenza(oggi, 2), pv=None)
    scad = {va: "2030-01-31", vb: "2030-01-31"}
    for canale in ("sms", "brevo"):
        e = database.aggiungi_a_coda(conn, [va, vb], canale, scad)
        check(e["aggiunti"] == 2 and e["scartati"] == 0, f"{canale}: entrambi in coda prima dell'esclusione")
    database.imposta_esclusione(conn, "03", True)          # esclusione DOPO l'inserimento in coda

    for canale in ("sms", "brevo"):
        tutte = database.coda_invio(conn, canale, solo_in_coda=True)
        inv = database.coda_invio(conn, canale, solo_in_coda=True, solo_inviabili=True)
        check(len(tutte) == 2 and len(inv) == 1 and inv[0]["veicolo_id"] == vb,
              f"{canale}: la voce del PV escluso non è inviabile ma resta in coda (tutte {len(tutte)}, inviabili {len(inv)})")
        held = [r for r in tutte if r["veicolo_id"] == va][0]
        check(held["trattenuta"] and held["motivo"] == database.MOTIVO_PV_ESCLUSO,
              f"{canale}: motivo mostrato = {held['motivo']!r}")
    check(conn.execute("SELECT COUNT(*) FROM code_invio WHERE inviato_il IS NULL").fetchone()[0] == 4,
          "nessuna voce cancellata dall'esclusione")
    n = database.segna_coda_inviata(conn, "sms")
    check(n == 1, f"'segna coda inviata' registra solo la voce inviabile ({n})")
    check(conn.execute("SELECT COUNT(*) FROM code_invio WHERE canale='sms' AND inviato_il IS NULL").fetchone()[0] == 1,
          "la voce trattenuta resta in coda non inviata")
    database.imposta_esclusione(conn, "03", False)         # reinclusione: torna inviabile
    check(not [r for r in database.coda_invio(conn, "brevo") if r["trattenuta"]], "reincluso il PV: nessuna trattenuta")
    database.imposta_esclusione(conn, "03", True)
    conn.close()

# --- end to end con la dashboard e un gateway SMS finto -------------------------------
with tempfile.TemporaryDirectory() as tmp:
    chiamate_sms = []

    class Gateway(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            chiamate_sms.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "5")
            self.end_headers()
            self.wfile.write(b"OK ok")

    gw = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    threading.Thread(target=gw.serve_forever, daemon=True).start()

    conn = apri_finto(tmp)
    conn.execute("INSERT INTO punti_vendita (codice, descrizione, escluso) VALUES ('03', 'SEDE FINTA', 0)")
    ca = cliente(conn, "CODA UNO", TELEFONI[0], "uno@example.com")
    cb = cliente(conn, "CODA DUE", TELEFONI[1], "due@example.com")
    va = veicolo(conn, ca, targa="CA111AA", imm=imm_per_scadenza(oggi, 2), pv="03", modello="CLIO")
    vb = veicolo(conn, cb, targa="CB222BB", imm=imm_per_scadenza(oggi, 2), pv=None, modello="CAPTUR")
    conn.close()
    dbfile = Path(tmp) / "dati" / "revisioni.db"
    scrivi_testo(tmp, "sms_testo.txt", TESTO_OK)
    (Path(tmp) / "dati" / "config_invii.txt").write_text(
        "sms_url = http://127.0.0.1:%d/sms\nsms_metodo = GET\nsms_param_utente = u\nsms_param_password = p\n"
        "sms_param_numero = n\nsms_param_testo = t\nsms_utente = xx\nsms_password = yy\nsms_ok_contiene = OK\n"
        % gw.server_address[1], encoding="utf-8")

    from revisioni.web import crea_handler
    srv = ThreadingHTTPServer(("127.0.0.1", 0), crea_handler(dbfile))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    BASE = f"http://127.0.0.1:{srv.server_address[1]}"

    def chiama(percorso, corpo=None, raw=False):
        data = json.dumps(corpo).encode() if corpo is not None else None
        req = urllib.request.Request(BASE + percorso, data=data,
                                     headers={"Content-Type": "application/json"} if data else {})
        with urllib.request.urlopen(req) as r:
            return r.read() if raw else json.loads(r.read())

    r = chiama("/api/coda", {"veicolo_ids": [va, vb], "canale": "sms"})
    check(r["aggiunti"] == 2 and "2 clienti aggiunti" in r["messaggio"], f"POST /api/coda: {r['messaggio']!r}")
    chiama("/api/pv", {"codice": "03", "escluso": 1})
    r = chiama("/api/coda", {"veicolo_ids": [va], "canale": "brevo"})
    check(r["scartati"] == 1 and "punto vendita escluso" in r["messaggio"],
          f"aggiungere un veicolo di un PV escluso: scartato e spiegato ({r['messaggio']!r})")

    code = chiama("/api/code")
    sms_righe = {x["veicolo_id"]: x for x in code["sms"]}
    check(sms_righe[va]["trattenuta"] and sms_righe[va]["motivo"] == "punto vendita escluso"
          and not sms_righe[vb]["trattenuta"], "/api/code: la voce del PV escluso risulta trattenuta col motivo")

    import openpyxl
    xlsx = chiama("/api/coda.xlsx", raw=True)
    ws = openpyxl.load_workbook(io.BytesIO(xlsx)).worksheets[0]
    celle = [[c for c in riga] for riga in ws.iter_rows(min_row=2, values_only=True)]
    check(len(celle) == 1 and celle[0][2] == TELEFONI[1], f"coda.xlsx: solo la voce inviabile ({len(celle)} righe)")
    righe_csv = list(csv.reader(io.StringIO(chiama("/api/coda.csv?canale=sms", raw=True).decode("utf-8-sig")), delimiter=";"))
    check(len(righe_csv) == 2 and righe_csv[1][0] == TELEFONI[1], f"coda.csv sms: intestazione + 1 riga ({len(righe_csv)})")
    righe_csv = list(csv.reader(io.StringIO(chiama("/api/coda.csv?canale=brevo", raw=True).decode("utf-8-sig")), delimiter=";"))
    check(len(righe_csv) == 1, f"coda.csv brevo: la voce del PV escluso non c'è ({len(righe_csv)} righe)")

    r = chiama("/api/coda-invia", {"canale": "sms"})
    check(r["inviati"] == 1 and len(chiamate_sms) == 1, f"invio SMS: parte solo 1 messaggio ({r['inviati']}, gateway {len(chiamate_sms)})")
    check(r["trattenute"] == {"punto vendita escluso": 1} and "trattenut" in r["messaggio"], f"riepilogo: {r['messaggio']!r}")
    conn = database.apri_db(dbfile)
    check(conn.execute("SELECT COUNT(*) FROM code_invio WHERE canale='sms' AND inviato_il IS NULL AND veicolo_id = ?",
                       (va,)).fetchone()[0] == 1, "la voce trattenuta è ancora in coda dopo l'invio")
    conn.close()

    chiama("/api/pv", {"codice": "03", "escluso": 0})      # reinclusione: ora può partire
    r = chiama("/api/coda-invia", {"canale": "sms"})
    check(r["inviati"] == 1 and len(chiamate_sms) == 2, f"reincluso il PV: la voce parte ({r['inviati']})")
    srv.shutdown()
    gw.shutdown()

t.chiudi()
