"""Test del testo SMS: targa vuota, limite 160, segnaposto, testo arretrato (dati finti).

Esecuzione dalla radice Revisioni:  .venv/bin/python -B app/tests/test_sms_testo.py
Regole verificate:
- senza targa sparisce anche la parola "targa" e non restano doppi spazi;
- se nessuna variante sta in 160 caratteri il messaggio NON parte: l'invio lo
  lascia in coda con il motivo "testo oltre 160 caratteri", l'export lo segnala;
- controlla_template segnala come errori i segnaposto malformati o sconosciuti
  elencando quelli validi ({NOME} {MODELLO} {TARGA} {MESE});
- per i veicoli in ARRETRATO la coda e l'invio automatico usano
  sms_testo_arretrato.txt se esiste, altrimenti il testo normale.
"""
import csv
import io
import json
import sys
import tempfile
import threading
import urllib.request
from datetime import date
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _finti import (TELEFONI, TESTO_OK, Esiti, apri_finto, avvia_gateway, cliente,  # noqa: E402
                    database, imm_per_scadenza, scrivi_testo, veicolo)

from revisioni import invii, modulo_sms, sms  # noqa: E402

t = Esiti()
check = t.check
oggi = date.today()


def scad(cliente_nome="ROSSI MARIO", modello="CLIO", targa="AB123CD", scadenza="2030-03-31"):
    return sms.scadenza_da_riga({"cliente": cliente_nome, "modello": modello, "targa": targa, "scadenza": scadenza})


# --- targa vuota ------------------------------------------------------------------------
TESTO = "Gentile {NOME}, la revisione della sua {MODELLO} targa {TARGA} scade entro {MESE}. Tel 02 0000000"
con = sms.componi(TESTO, scad())[0]
senza = sms.componi(TESTO, scad(targa=""))[0]
check("targa AB123CD" in con and "  " not in con, f"con targa il testo è completo: {con!r}")
check("targa" not in senza.lower() and "  " not in senza and ", " not in senza.replace("Gentile Rossi Mario, ", ""),
      f"senza targa sparisce anche la parola 'targa': {senza!r}")
check(senza == "Gentile Rossi Mario, la revisione della sua Clio scade entro marzo 2030. Tel 02 0000000",
      "senza targa: frase scorrevole, nessun doppio spazio")
check(sms.componi(TESTO, scad(targa="   "))[0] == senza, "targa fatta di soli spazi = targa vuota")
for variante in ("Targa {TARGA}", "targa: {TARGA}", "TARGA  {TARGA}"):
    r = sms.componi(f"Auto {variante} scade {{MESE}}.", scad(targa=""))[0]
    check("targa" not in r.lower() and "  " not in r and r == "Auto scade marzo 2030.",
          f"variante '{variante}' senza targa: {r!r}")
check(sms.componi("La sua {MODELLO} scade {MESE}.", scad(targa=""))[0] == "La sua Clio scade marzo 2030.",
      "testo senza segnaposto targa: invariato")
check(sms._componi(TESTO, scad()) == con, "_componi (solo testo) coerente con componi")

# --- limite 160 ---------------------------------------------------------------------------
NOME_LUNGO = "MONTEFIORITO DELLA ROVERE MARIA GRAZIA"
s_lungo = scad(NOME_LUNGO, "MEGANE E-TECH")
trovato = {}
for riempitivo in range(0, 120):
    testo = "Gentile {NOME}, revisione {MODELLO} targa {TARGA} scade {MESE}." + " x" * (riempitivo // 2)
    msg, entro, idx = sms.componi_con_variante(testo, s_lungo)
    if entro and idx not in trovato:
        trovato[idx] = (testo, msg)
check(set(trovato) >= {0, 1, 2}, f"le tre varianti (completa, senza modello, nome corto) sono tutte raggiungibili ({sorted(trovato)})")
for idx, (testo, msg) in sorted(trovato.items()):
    check(len(msg) <= 160, f"variante {idx} entro 160 caratteri ({len(msg)})")
check("Montefiorito Della Rovere Maria Grazia" in trovato[0][1] and "Megane" in trovato[0][1], "variante 0: nome intero e modello")
check("Megane" not in trovato[1][1] and "auto" in trovato[1][1], "variante 1: toglie il modello (resta la targa)")
check("Montefiorito Della" in trovato[2][1] and "Rovere" not in trovato[2][1], "variante 2: nome ridotto a due parole")

TESTO_LUNGO = TESTO_OK + " " + ("Siamo aperti dal lunedì al sabato con orario continuato per ogni esigenza di tagliando e assistenza. " * 2)
msg, entro = sms.componi(TESTO_LUNGO, s_lungo)
check(not entro and len(msg) > 160, f"nessuna variante sta in 160: entro_limite falso ({len(msg)} caratteri)")
check(sms.componi(TESTO_OK, s_lungo)[1], "il testo normale con un nome lungo sta nel limite grazie alle varianti")

# --- controlla_template -----------------------------------------------------------------------
def errori(testo):
    try:
        sms.controlla_template(testo)
        return []
    except ValueError as e:
        return str(e)


check(errori(TESTO_OK) == [], "testo valido accettato")
check(errori("Gentile {NOME}, targa {TARGA} {MODELLO} {MESE} Officina Finta 02 0000000") == [],
      "tutti e quattro i segnaposto validi accettati")
for cattivo, cosa in (("Gentile {NOME}, la targa [TARGA] scade", "[TARGA]"),
                      ("Gentile {nome}, scade {MESE}", "{nome}"),
                      ("Gentile {NOME}, targa {targa} scade {MESE}", "{targa}"),
                      ("Gentile { NOME }, scade {MESE}", "{ NOME }"),
                      ("Gentile {NOME}, scade {SCADENZA}", "{SCADENZA}"),
                      ("Gentile {NOME}, chiami {TEL_OFFICINA}", "{TEL_OFFICINA}"),
                      ("Gentile {NOME}, scade {MESE", "graffa"),
                      ("Gentile {NOME}, scade MESE}", "graffa"),
                      ("Gentile {NOME}, scade [MESE]", "[MESE]"),
                      ("", "vuoto")):
    msg = errori(cattivo)
    check(bool(msg) and cosa in msg, f"errore segnalato per {cattivo!r}")
    if msg and cattivo:
        check(all(p in msg for p in ("{NOME}", "{MODELLO}", "{TARGA}", "{MESE}")) and "160" in msg,
              f"...il messaggio elenca i segnaposto validi e il limite ({cosa})")
check(sms.problemi_template(TESTO_OK) == [] and len(sms.problemi_template("[a] {b} {NOME} {c}")) == 3,
      "problemi_template: un elemento per ogni segnaposto sbagliato")
check(sms.SEGNAPOSTO_VALIDI == ("{NOME}", "{MODELLO}", "{TARGA}", "{MESE}"), "i segnaposto validi sono esattamente quattro")

# --- coda, invio ed export con testo oltre 160 -------------------------------------------------------
with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    gw, ricevuti = avvia_gateway(tmp)
    conn = apri_finto(tmp)
    conn.execute("INSERT INTO punti_vendita (codice, descrizione, escluso) VALUES ('03', 'SEDE FINTA', 0)")
    c_ok = cliente(conn, "PIANI MARIA", TELEFONI[0], "p@example.com")
    c_lungo = cliente(conn, NOME_LUNGO, TELEFONI[1], "l@example.com")
    imm = imm_per_scadenza(oggi, 2)
    v_ok = veicolo(conn, c_ok, targa="OK111OK", imm=imm, pv="03", modello="CLIO")
    v_lungo = veicolo(conn, c_lungo, targa="LU222LU", imm=imm, pv="03", modello="MEGANE E-TECH")
    from revisioni.scadenze import calcola_scadenze
    scadenza_iso = {s.veicolo_id: s.scadenza.isoformat() for s in calcola_scadenze(conn, oggi=oggi)}
    cfg = invii.leggi_config(base / "dati" / "config_invii.txt")

    # un testo fatto apposta: il cliente corto ci sta, quello lungo no nemmeno con le varianti
    separato = False
    for n in range(0, 80):
        candidato = TESTO_OK + " x" * n
        a = sms.componi(candidato, scad("PIANI MARIA"))[1]
        b = sms.componi(candidato, scad(NOME_LUNGO, "MEGANE E-TECH"))[1]
        if a and not b:
            separato = True
            break
    check(separato, f"esiste un testo che sta in 160 per il cliente corto ma non per quello lungo (riempitivo di {n} parole)")
    scrivi_testo(tmp, "sms_testo.txt", candidato)
    testo_ok = candidato

    esito = database.aggiungi_a_coda(conn, [v_ok, v_lungo], "sms", scadenza_iso)
    check(esito["aggiunti"] == 2, "entrambi entrano in coda (il limite dei 160 non è un motivo di scarto all'inserimento)")
    testi = sms.testi_sms(base / "dati")
    tutte = database.coda_invio(conn, "sms")
    sms.annota_coda_sms(tutte, testi, blocca_oltre_limite=True)
    per = {r["veicolo_id"]: r for r in tutte}
    check(not per[v_ok]["trattenuta"] and per[v_ok]["caratteri"] <= 160, "coda: il messaggio entro 160 non è trattenuto")
    check(per[v_lungo]["trattenuta"] and per[v_lungo]["motivo"] == sms.MOTIVO_TESTO_LUNGO == "testo oltre 160 caratteri"
          and per[v_lungo]["oltre_160"], "coda: il messaggio oltre 160 è trattenuto con il motivo 'testo oltre 160 caratteri'")

    # invio diretto del modulo: un messaggio oltre 160 non parte comunque
    righe = [dict(r) for r in database.coda_invio(conn, "sms", solo_inviabili=True)]
    esito = modulo_sms.invia(righe, cfg, base / "dati")
    check(esito["inviati"] == 1 and esito["saltati_testo_lungo"] == 1 and len(ricevuti) == 1
          and ricevuti[0]["numero"] == TELEFONI[0] and len(ricevuti[0]["testo"]) <= 160,
          f"modulo_sms.invia: parte solo il messaggio entro 160 ({esito['inviati']} inviati, {esito['saltati_testo_lungo']} saltati)")
    check(all(len(m["testo"]) <= 160 for m in ricevuti), "nessun SMS spedito supera i 160 caratteri")
    ricevuti.clear()

    # export: segnala (non omette) le righe oltre il limite
    export = sms.righe_export_coda([dict(r) for r in database.coda_invio(conn, "sms")], testi)
    check([r["oltre_160"] for r in export if r["telefono"] == TELEFONI[1]] == [True]
          and [r["oltre_160"] for r in export if r["telefono"] == TELEFONI[0]] == [False],
          "export: la riga oltre 160 è segnalata, l'altra no")
    csv_path = sms.esporta_csv(export, base / "coda_prova.csv")
    righe_csv = list(csv.reader(open(csv_path, encoding="utf-8-sig"), delimiter=";"))
    avvisi = {r[0]: r[6] for r in righe_csv[1:]}
    check(righe_csv[0][6] == "Avviso" and avvisi[TELEFONI[1]] == "testo oltre 160 caratteri" and avvisi[TELEFONI[0]] == "",
          "export CSV: colonna Avviso compilata solo per la riga oltre 160")
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(sms.crea_excel_smscafe(export, testo_ok)))
    ws = wb.worksheets[0]
    intest = [c.value for c in ws[1]]
    righe_x = {r[2]: r for r in ws.iter_rows(min_row=2, values_only=True)}
    check("Avviso" in intest and righe_x[TELEFONI[1]][intest.index("Avviso")]
          and not righe_x[TELEFONI[0]][intest.index("Avviso")], "export Excel: colonna Avviso compilata solo per la riga oltre 160")

    # tramite la dashboard: l'invio automatico lascia in coda la voce oltre 160
    from revisioni.web import crea_handler
    srv = ThreadingHTTPServer(("127.0.0.1", 0), crea_handler(base / "dati" / "revisioni.db"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    BASE = f"http://127.0.0.1:{srv.server_address[1]}"

    def chiama(percorso, corpo=None, raw=False):
        data = json.dumps(corpo).encode() if corpo is not None else None
        req = urllib.request.Request(BASE + percorso, data=data,
                                     headers={"Content-Type": "application/json"} if data else {})
        with urllib.request.urlopen(req) as r:
            return r.read() if raw else json.loads(r.read())

    code = chiama("/api/code")
    sms_righe = {x["veicolo_id"]: x for x in code["sms"]}
    check(sms_righe[v_lungo]["trattenuta"] and sms_righe[v_lungo]["motivo"] == "testo oltre 160 caratteri"
          and not sms_righe[v_ok]["trattenuta"], "/api/code: la voce oltre 160 è visibile come trattenuta col motivo")
    check(sms_righe[v_ok]["messaggio"] and sms_righe[v_ok]["caratteri"] <= 160 and code["avviso_testo"] == "",
          "/api/code: messaggio e conteggio caratteri per ogni voce")
    xl = chiama("/api/coda.xlsx", raw=True)
    righe_x = {x[2]: x for x in openpyxl.load_workbook(io.BytesIO(xl)).worksheets[0].iter_rows(min_row=2, values_only=True)}
    check(set(righe_x) == {TELEFONI[0], TELEFONI[1]} and "testo oltre 160 caratteri" in (righe_x[TELEFONI[1]][6] or "")
          and not righe_x[TELEFONI[0]][6],
          "coda.xlsx: l'export non nasconde la voce oltre 160, la segnala nella colonna Avviso")
    csv_http = {r[0]: r for r in list(csv.reader(io.StringIO(chiama("/api/coda.csv?canale=sms", raw=True).decode("utf-8-sig")),
                                                  delimiter=";"))[1:]}
    check(set(csv_http) == {TELEFONI[0], TELEFONI[1]} and csv_http[TELEFONI[1]][6] == "testo oltre 160 caratteri"
          and not csv_http[TELEFONI[0]][6], "coda.csv: stessa segnalazione nella colonna Avviso")
    r = chiama("/api/coda-invia", {"canale": "sms"})
    check(r["inviati"] == 1 and r["trattenute"] == {"testo oltre 160 caratteri": 1} and len(ricevuti) == 1,
          f"/api/coda-invia: parte 1 SMS, 1 trattenuto ({r['messaggio']!r})")
    conn.close()
    conn = database.apri_db(base / "dati" / "revisioni.db")
    check(conn.execute("SELECT COUNT(*) FROM code_invio WHERE canale='sms' AND inviato_il IS NULL AND veicolo_id = ?",
                       (v_lungo,)).fetchone()[0] == 1, "la voce oltre 160 resta in coda dopo l'invio automatico")
    check(conn.execute("SELECT COUNT(*) FROM code_invio WHERE canale='sms' AND inviato_il IS NOT NULL").fetchone()[0] == 1,
          "e solo l'altra risulta inviata")
    conn.close()
    righe_x = {x[2]: x for x in openpyxl.load_workbook(io.BytesIO(chiama("/api/coda.xlsx", raw=True))).worksheets[0].iter_rows(min_row=2, values_only=True)}
    check(set(righe_x) == {TELEFONI[1]}, "coda.xlsx dopo l'invio: resta solo la voce oltre 160 (ancora in coda, segnalata)")

    # testo malformato: la dashboard blocca tutto e lo dice
    scrivi_testo(tmp, "sms_testo.txt", "Gentile {nome}, la sua targa [TARGA] scade {MESE}")
    code = chiama("/api/code")
    check("Testo SMS non valido" in code["avviso_testo"] and "{NOME}" in code["avviso_testo"],
          "/api/code: testo SMS non valido -> avviso con i segnaposto validi")
    ricevuti.clear()
    conn = database.apri_db(base / "dati" / "revisioni.db")
    conn.execute("UPDATE code_invio SET inviato_il = NULL")
    conn.commit()
    conn.close()
    r = chiama("/api/coda-invia", {"canale": "sms"})
    check(r.get("inviati", 0) == 0 and not ricevuti, f"testo non valido: nessun SMS parte ({r.get('messaggio')!r})")
    try:
        chiama("/api/sms.xlsx")
        check(False, "/api/sms.xlsx con testo non valido restituisce un errore")
    except urllib.error.HTTPError as e:
        corpo = json.loads(e.read())
        check(e.code == 400 and "Testo SMS non valido" in corpo["errore"], "/api/sms.xlsx con testo non valido: errore 400 chiaro")
    srv.shutdown()
    conn = None
    gw.shutdown()

# --- testo arretrato in coda e nell'invio automatico ------------------------------------------------------
with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    gw, ricevuti = avvia_gateway(tmp)
    conn = apri_finto(tmp)
    c_arr = cliente(conn, "ARRETRATO MARIO", TELEFONI[2], "a@example.com")
    c_nor = cliente(conn, "NORMALE LUCIA", TELEFONI[3], "n@example.com")
    v_arr = veicolo(conn, c_arr, targa="AR111AR", imm=imm_per_scadenza(oggi, -3), modello="CLIO")
    v_nor = veicolo(conn, c_nor, targa="NO222NO", imm=imm_per_scadenza(oggi, 2), modello="CAPTUR")
    from revisioni.scadenze import calcola_scadenze
    sc = {s.veicolo_id: s for s in calcola_scadenze(conn, oggi=oggi)}
    check(sc[v_arr].fase == "ARRETRATO" and sc[v_nor].fase == "SMS", "veicoli di prova: uno in ARRETRATO, uno in fase SMS")
    scadenze = {v: sc[v].scadenza.isoformat() for v in (v_arr, v_nor)}
    cfg = invii.leggi_config(base / "dati" / "config_invii.txt")
    TESTO_NORMALE = "Gentile {NOME}, la revisione della sua {MODELLO} targa {TARGA} scade entro {MESE}. Officina Finta 02 0000000"
    TESTO_ARR = "Gentile {NOME}, la revisione della targa {TARGA} risulta SCADUTA. Officina Finta 02 0000000"

    scrivi_testo(tmp, "sms_testo.txt", TESTO_NORMALE)
    testi = sms.testi_sms(base / "dati")
    check(testi["arretrato"] is None, "senza sms_testo_arretrato.txt: testo arretrato assente")
    check(sms.testo_per_scadenza(testi, scadenze[v_arr], oggi) == (TESTO_NORMALE, "normale"),
          "senza file arretrato: anche l'arretrato usa il testo normale")
    database.aggiungi_a_coda(conn, [v_arr, v_nor], "sms", scadenze)
    righe = sms.annota_coda_sms(database.coda_invio(conn, "sms"), testi)
    check(all(r["tipo_testo"] == "normale" and "SCADUTA" not in r["messaggio"] for r in righe),
          "coda senza file arretrato: tutti col testo normale")

    scrivi_testo(tmp, "sms_testo_arretrato.txt", TESTO_ARR)
    testi = sms.testi_sms(base / "dati")
    check(testi["arretrato"] == TESTO_ARR, "con il file: testo arretrato letto")
    check(sms.testo_per_scadenza(testi, scadenze[v_arr], oggi) == (TESTO_ARR, "arretrato")
          and sms.testo_per_scadenza(testi, scadenze[v_nor], oggi) == (TESTO_NORMALE, "normale")
          and sms.testo_per_scadenza(testi, None, oggi)[1] == "normale", "testo_per_scadenza sceglie per fase della scadenza")
    check(sms.scadenza_in_arretrato(date(oggi.year, oggi.month, 1).isoformat(), oggi) is False
          and sms.scadenza_in_arretrato((date(oggi.year - 1, 1, 31)).isoformat(), oggi) is True
          and sms.scadenza_in_arretrato("non una data", oggi) is False, "scadenza_in_arretrato: mese corrente no, mese passato sì")
    righe = {r["veicolo_id"]: r for r in sms.annota_coda_sms(database.coda_invio(conn, "sms"), testi)}
    check(righe[v_arr]["tipo_testo"] == "arretrato" and "SCADUTA" in righe[v_arr]["messaggio"]
          and righe[v_nor]["tipo_testo"] == "normale" and "SCADUTA" not in righe[v_nor]["messaggio"],
          "coda con file arretrato: l'ARRETRATO usa il suo testo, la fase SMS quello normale")

    esito = modulo_sms.invia([dict(r) for r in database.coda_invio(conn, "sms", solo_inviabili=True)], cfg, base / "dati")
    per_numero = {m["numero"]: m["testo"] for m in ricevuti}
    check(esito["inviati"] == 2 and "SCADUTA" in per_numero[TELEFONI[2]] and "SCADUTA" not in per_numero[TELEFONI[3]],
          "invio automatico: il veicolo ARRETRATO riceve il testo arretrato, l'altro il normale")
    check(per_numero[TELEFONI[2]].startswith("Gentile Arretrato Mario"), f"nome composto nel messaggio: {per_numero[TELEFONI[2]]!r}")

    # arretrato malformato: blocca l'invio solo se serve (c'è una voce in arretrato)
    scrivi_testo(tmp, "sms_testo_arretrato.txt", "Gentile {NOME}, scaduta la targa [TARGA]")
    ricevuti.clear()
    esito = modulo_sms.invia([dict(r) for r in database.coda_invio(conn, "sms", solo_inviabili=True)], cfg, base / "dati")
    check(esito["interrotto"] and esito["inviati"] == 0 and not ricevuti and "arretrato" in esito["errori"][0].lower(),
          "testo arretrato non valido con una voce in arretrato: invio fermo, errore che nomina il file arretrato")
    solo_normale = [dict(r) for r in database.coda_invio(conn, "sms", solo_inviabili=True) if r["veicolo_id"] == v_nor]
    esito = modulo_sms.invia(solo_normale, cfg, base / "dati")
    check(esito["inviati"] == 1, "...ma se in coda non c'è nessun arretrato, il testo arretrato sbagliato non blocca")

    # lista_sms (export smscafè) arretrato e normale: file propri
    scrivi_testo(tmp, "sms_testo_arretrato.txt", TESTO_ARR)
    righe_arr = sms.lista_sms(conn, arretrato=True, base=base, oggi=oggi)
    check([r["veicolo_id"] for r in righe_arr] == [v_arr] and "SCADUTA" in righe_arr[0]["messaggio"],
          "lista_sms(arretrato=True): campagna arretrato col testo arretrato")
    righe_n = sms.lista_sms(conn, base=base, oggi=oggi)
    check([r["veicolo_id"] for r in righe_n] == [v_nor] and "SCADUTA" not in righe_n[0]["messaggio"],
          "lista_sms(): fase SMS col testo normale")
    # export della coda con un testo campagna arretrato nel secondo foglio
    export = sms.righe_export_coda([dict(r) for r in database.coda_invio(conn, "sms")], sms.testi_sms(base / "dati"))
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(sms.crea_excel_smscafe(export, TESTO_NORMALE, TESTO_ARR)))
    celle = " ".join(str(c) for ws in wb.worksheets for riga in ws.iter_rows(values_only=True) for c in riga if c)
    check("SCADUTA" in celle, "export Excel della coda: il testo campagna arretrato compare nel file")
    conn.close()
    gw.shutdown()

# --- {MESE} del testo campagna: coda mista di voci normali e arretrate -----------------------------------------
# Regressione: il mese del testo "normale" veniva calcolato includendo anche le righe arretrate
# (6 arretrate di giugno 2026 + 2 normali di febbraio 2027 -> "scade entro giugno 2026" per le normali).
import openpyxl  # noqa: E402

CAMP_NORMALE = "Gentile {NOME}, la revisione della sua {MODELLO} targa {TARGA} scade entro {MESE}. Officina Finta 02 0000000"
CAMP_ARRETRATO = "Gentile {NOME}, la revisione risulta scaduta a {MESE}. Officina Finta 02 0000000"


def riga_coda(n, scadenza, tipo):
    return {"telefono": TELEFONI[n % len(TELEFONI)], "nome": f"COGNOME{n} NOME{n}", "targa": f"AB{n:03d}CD",
            "scadenza": scadenza, "messaggio": "", "oltre_160": False, "tipo_testo": tipo}


def testi_campagna(righe, normale=CAMP_NORMALE, arretrato=CAMP_ARRETRATO):
    """Il foglio 'Testo campagna' dell'export: (testo normale, testo arretrato o None)."""
    wb = openpyxl.load_workbook(io.BytesIO(sms.crea_excel_smscafe(righe, normale, arretrato)))
    ws = wb["Testo campagna"]
    return ws["A3"].value, ws["A13"].value


coda_mista = ([riga_coda(i, "30/06/2026", "arretrato") for i in range(6)]
              + [riga_coda(i, "28/02/2027", "normale") for i in range(6, 8)])
normale_txt, arretrato_txt = testi_campagna([dict(r) for r in coda_mista])
check("febbraio 2027" in normale_txt and "giugno" not in normale_txt,
      f"coda mista (6 arretrate giugno 2026 + 2 normali febbraio 2027): il testo normale dice febbraio 2027 ({normale_txt!r})")
check(arretrato_txt is not None and "giugno 2026" in arretrato_txt and "2027" not in arretrato_txt,
      f"...e il testo arretrato dice giugno 2026 ({arretrato_txt!r})")
# il risultato non dipende dall'ordine delle righe né dalla maggioranza
inverso = testi_campagna([dict(r) for r in reversed(coda_mista)])
check(inverso == (normale_txt, arretrato_txt), "l'ordine delle righe non cambia i due testi")
# senza testo arretrato le righe arretrate usano il testo normale: il mese è quello di tutte le righe
solo_normale = testi_campagna([dict(r) for r in coda_mista], arretrato=None)
check(solo_normale[0] is not None and "giugno 2026" in solo_normale[0] and solo_normale[1] is None,
      "senza testo arretrato il testo normale copre tutte le righe (maggioranza: giugno 2026) e non c'è il testo arretrato")
# solo righe arretrate: nessun errore, il testo arretrato ha il suo mese
solo_arr = testi_campagna([dict(r) for r in coda_mista[:6]])
check("giugno 2026" in solo_arr[1] and solo_arr[0] and "{MESE}" not in solo_arr[0],
      "coda di sole righe arretrate: il testo arretrato ha il suo mese")
# solo righe normali: il testo arretrato non compare
solo_nor = testi_campagna([dict(r) for r in coda_mista[6:]])
check("febbraio 2027" in solo_nor[0] and solo_nor[1] is None, "coda di sole righe normali: nessun testo arretrato")
# anche il budget dei nomi usa il testo giusto: il calcolo non solleva eccezioni e le colonne sono compilate
wb = openpyxl.load_workbook(io.BytesIO(sms.crea_excel_smscafe([dict(r) for r in coda_mista], CAMP_NORMALE, CAMP_ARRETRATO)))
contatti = [riga for riga in wb["Contatti"].iter_rows(min_row=2, values_only=True)]
check([c[7] for c in contatti] == ["arretrato"] * 6 + ["normale"] * 2, "colonna Testo: 6 arretrato e 2 normale")

# --- la Legenda della dashboard descrive i segnaposto e il limite -----------------------------------------------
from revisioni import web  # noqa: E402
leg = web.PAGINA
for frase in ("{NOME}", "{MODELLO}", "{TARGA}", "{MESE}", "160 caratteri", "testo oltre 160 caratteri", "🚗 Più veicoli", "⚙️ Impostazioni", "🧹 Filtri"):
    check(frase in leg, f"Legenda/dashboard contiene {frase!r}")

t.chiudi()
