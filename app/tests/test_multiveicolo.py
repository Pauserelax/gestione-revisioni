"""Test clienti con più veicoli e regola "un numero = un SMS" (dati finti, DB temporaneo).

Esecuzione dalla radice Revisioni:  .venv/bin/python -B app/tests/test_multiveicolo.py
Regole verificate:
- con più veicoli attivi per cliente, in automatico gli SMS (lista, coda, invio)
  riguardano solo il più recente; sms_scelta 1 = sì, 0 = no;
- le liste di chiamata NON sono filtrate;
- un cellulare riceve un solo SMS per invio (coda, invio, export);
- la scelta si azzera quando il veicolo passa a un altro cliente e segue il
  cliente finale quando due schede vengono unite;
- API /api/sms-scelta con cache invalidata; /api/chiamate e /api/cerca
  restituiscono cliente_id, n_veicoli, e_piu_recente, sms_ok, sms_scelta.
"""
import json
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _finti import (TELEFONI, TESTO_OK, Esiti, apri_finto, cliente, database,  # noqa: E402
                    imm_per_scadenza, scrivi_testo, veicolo)

from revisioni import invii, modulo_sms  # noqa: E402
from revisioni.scadenze import calcola_scadenze, da_contattare  # noqa: E402
from revisioni.sms import lista_sms  # noqa: E402

t = Esiti()
check = t.check
oggi = date.today()


def scadenza_sms(n_anni_prima=0):
    """(imm, ultima revisione) tali che la scadenza cada nella fase SMS (+2 mesi).
    Con n_anni_prima la vettura è più vecchia ma ha fatto la revisione da poco,
    così il veicolo vecchio e quello nuovo hanno la stessa scadenza."""
    imm = imm_per_scadenza(oggi, 2)
    rev = date(imm.year + 2, imm.month, imm.day)
    if n_anni_prima:
        return date(imm.year - n_anni_prima, imm.month, imm.day), rev
    return imm, None


def auto(conn, cid, targa, anni_prima=0, modello="CLIO", **kw):
    """Veicolo in fase SMS; più vecchio di `anni_prima` anni e con revisione registrata."""
    imm, rev = scadenza_sms(anni_prima)
    vid = veicolo(conn, cid, targa=targa, imm=imm, modello=modello, **kw)
    if rev:
        database.registra_revisione(conn, vid, rev)
    return vid


def sms_ok(conn):
    return {s.veicolo_id: s for s in calcola_scadenze(conn, oggi=oggi)}


with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    conn = apri_finto(tmp)
    scrivi_testo(tmp, "sms_testo.txt", TESTO_OK)
    solo = cliente(conn, "SINGOLI FINTI", TELEFONI[0], "singolo@example.com")
    multi = cliente(conn, "MULTIPLI FINTI", TELEFONI[1], "multi@example.com")
    v_solo = auto(conn, solo, "SS111SS")
    v_vecchia = auto(conn, multi, "MV111AA", anni_prima=4, modello="TWINGO")
    v_media = auto(conn, multi, "MV222BB", anni_prima=2, modello="CAPTUR")
    v_nuova = auto(conn, multi, "MV333CC", modello="MEGANE")

    # --- scadenzario: n_veicoli, e_piu_recente, sms_ok ---------------------------
    s = sms_ok(conn)
    check(s[v_solo].n_veicoli == 1 and s[v_solo].e_piu_recente and s[v_solo].sms_ok,
          "cliente con un veicolo: n=1, più recente, SMS ok")
    check(all(s[v].n_veicoli == 3 and s[v].cliente_id == multi for v in (v_vecchia, v_media, v_nuova)),
          "cliente con 3 veicoli: n_veicoli=3 e cliente_id su ognuno")
    check([s[v].e_piu_recente for v in (v_vecchia, v_media, v_nuova)] == [False, False, True],
          "è 'più recente' solo la vettura con l'immatricolazione più alta")
    check([s[v].sms_ok for v in (v_vecchia, v_media, v_nuova)] == [False, False, True],
          "in automatico sms_ok solo per la più recente")
    check(all(s[v].fase == "SMS" for v in (v_vecchia, v_media, v_nuova, v_solo)), "tutte le vetture di prova sono in fase SMS")

    # --- liste di chiamata NON filtrate -----------------------------------------
    chiamare = {x.veicolo_id for x in da_contattare(calcola_scadenze(conn, oggi=oggi))}
    check({v_vecchia, v_media, v_nuova, v_solo} <= chiamare, "liste di chiamata: tutte le vetture, nessun filtro 'più veicoli'")

    # --- lista SMS: solo la più recente -------------------------------------------
    righe = lista_sms(conn, base=base, oggi=oggi)
    ids = [r["veicolo_id"] for r in righe]
    check(sorted(ids) == sorted([v_solo, v_nuova]), f"lista_sms: solo il singolo e la più recente dei 3 ({ids})")
    check(not any(r["oltre_160"] for r in righe), "testo di prova entro 160 caratteri")

    # --- scelte a mano ------------------------------------------------------------
    database.imposta_sms_scelta(conn, v_vecchia, 1)
    s = sms_ok(conn)
    check(s[v_vecchia].sms_ok and s[v_nuova].sms_ok and s[v_vecchia].sms_scelta == 1,
          "scelta 1 su una vettura vecchia: sms_ok anche per lei (e per la più recente)")
    ids = [r["veicolo_id"] for r in lista_sms(conn, base=base, oggi=oggi)]
    check(sorted(ids) == sorted([v_solo, v_nuova]) or sorted(ids) == sorted([v_solo, v_vecchia]),
          f"lista_sms: stesso cellulare = un solo SMS anche con due vetture abilitate ({ids})")
    check(len([i for i in ids if i in (v_vecchia, v_nuova)]) == 1, "...una sola riga per il cliente con 2 vetture sì")

    database.imposta_sms_scelta(conn, v_nuova, 0)       # la più recente: NO a mano
    s = sms_ok(conn)
    check(not s[v_nuova].sms_ok and s[v_nuova].sms_scelta == 0, "scelta 0 sulla più recente: sms_ok falso")
    ids = [r["veicolo_id"] for r in lista_sms(conn, base=base, oggi=oggi)]
    check(sorted(ids) == sorted([v_solo, v_vecchia]), f"lista_sms: NO rispettato, parte la vettura scelta a mano ({ids})")
    database.imposta_sms_scelta(conn, v_vecchia, 0)     # nessuna vettura abilitata
    ids = [r["veicolo_id"] for r in lista_sms(conn, base=base, oggi=oggi)]
    check(ids == [v_solo], f"tutte le vetture del cliente a NO: nessun SMS per lui ({ids})")
    database.imposta_sms_scelta(conn, v_vecchia, None)
    database.imposta_sms_scelta(conn, v_nuova, None)
    check(sms_ok(conn)[v_vecchia].sms_scelta is None and sms_ok(conn)[v_nuova].sms_ok,
          "scelta azzerata (automatico): torna la regola 'più recente'")
    try:
        database.imposta_sms_scelta(conn, v_vecchia, 2)
        check(False, "imposta_sms_scelta rifiuta valori diversi da 0/1/None")
    except ValueError:
        check(True, "imposta_sms_scelta rifiuta valori diversi da 0/1/None")
    try:
        database.imposta_sms_scelta(conn, 99999, 1)
        check(False, "imposta_sms_scelta rifiuta un veicolo inesistente")
    except ValueError:
        check(True, "imposta_sms_scelta rifiuta un veicolo inesistente")

    # --- coda: solo inviabili, motivi ----------------------------------------------
    scad = {v: "2030-01-31" for v in (v_solo, v_vecchia, v_media, v_nuova)}
    e = database.aggiungi_a_coda(conn, [v_vecchia, v_media, v_nuova, v_solo], "sms", scad)
    check(e["aggiunti"] == 2 and e["scartati"] == 2 and e["motivi"] == {database.MOTIVO_NON_RECENTE: 2},
          f"aggiungi_a_coda (sms): scartate le 2 non recenti, motivo spiegato ({e})")
    e = database.aggiungi_a_coda(conn, [v_vecchia, v_media], "brevo", scad)
    check(e["aggiunti"] == 0 and e["motivi"] == {database.MOTIVO_NON_RECENTE: 2},
          "la regola vale anche per la coda Brevo (unica funzione)")

    # scelta a mano sì su una vettura vecchia: ma il numero è già in coda per la nuova
    database.imposta_sms_scelta(conn, v_vecchia, 1)
    e = database.aggiungi_a_coda(conn, [v_vecchia], "sms", scad)
    check(e["aggiunti"] == 0 and e["motivi"] == {database.MOTIVO_NUMERO_DOPPIO: 1},
          f"scelta 'sì' ma stesso numero già in coda: scartata come 'numero doppio' ({e['motivi']})")
    e = database.aggiungi_a_coda(conn, [v_vecchia], "brevo", scad)
    check(e["aggiunti"] == 1, "...mentre per Brevo (email) il numero non conta: aggiunta")

    # --- rivalutazione all'invio: la scelta cambia DOPO l'inserimento in coda ----------
    coda = {r["veicolo_id"]: r for r in database.coda_invio(conn, "sms")}
    check(set(coda) == {v_solo, v_nuova} and not any(r["trattenuta"] for r in coda.values()),
          "in coda SMS: il singolo e la più recente, nessuna trattenuta")
    database.imposta_sms_scelta(conn, v_nuova, 0)
    coda = {r["veicolo_id"]: r for r in database.coda_invio(conn, "sms")}
    check(coda[v_nuova]["trattenuta"] and coda[v_nuova]["motivo"] == database.MOTIVO_SMS_NO
          and not coda[v_solo]["trattenuta"], "scelta 'no' dopo l'inserimento: la voce è trattenuta, non cancellata")
    check([r["veicolo_id"] for r in database.coda_invio(conn, "sms", solo_inviabili=True)] == [v_solo],
          "invio/export: la voce 'no' non parte")
    database.imposta_sms_scelta(conn, v_nuova, None)
    # arriva un'auto più recente: la voce in coda non è più quella da avvisare
    v_arrivata = auto(conn, multi, "MV444DD", modello="AUSTRAL")
    conn.execute("UPDATE veicoli SET data_immatricolazione = ? WHERE id = ?",
                 (date(imm_per_scadenza(oggi, 2).year + 1, 6, 1).isoformat(), v_arrivata))
    conn.commit()
    coda = {r["veicolo_id"]: r for r in database.coda_invio(conn, "sms")}
    check(coda[v_nuova]["trattenuta"] and coda[v_nuova]["motivo"] == database.MOTIVO_NON_RECENTE,
          f"arriva un'auto più recente: la voce vecchia diventa trattenuta ({coda[v_nuova]['motivo']!r})")
    check(sms_ok(conn)[v_arrivata].e_piu_recente and not sms_ok(conn)[v_nuova].e_piu_recente,
          "scadenzario: la nuova arrivata è la più recente")
    n = database.segna_coda_inviata(conn, "sms")
    check(n == 1, f"'segna coda inviata' non registra la voce trattenuta ({n})")
    conn.close()

# --- un numero = un SMS: coda, invio, export (anche tra clienti diversi) ------------------
with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    inviati_al_gateway = []

    class Gateway(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            inviati_al_gateway.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "5")
            self.end_headers()
            self.wfile.write(b"OK ok")

    gw = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    threading.Thread(target=gw.serve_forever, daemon=True).start()
    conn = apri_finto(tmp)
    scrivi_testo(tmp, "sms_testo.txt", TESTO_OK)
    ca = cliente(conn, "FRATELLI FINTI UNO", TELEFONI[2], "u@example.com")
    cb = cliente(conn, "FRATELLI FINTI DUE", TELEFONI[2], "d@example.com")      # stesso numero
    cc = cliente(conn, "ALTRI FINTI", TELEFONI[3], "a@example.com")
    va, vb, vc = auto(conn, ca, "FA111AA"), auto(conn, cb, "FB222BB"), auto(conn, cc, "FC333CC")
    scad = {v: imm_per_scadenza(oggi, 2).isoformat() for v in (va, vb, vc)}

    righe = lista_sms(conn, base=base, oggi=oggi)
    check(sorted(r["veicolo_id"] for r in righe if r["telefono"] == TELEFONI[2]) in ([va], [vb]),
          "lista_sms: due clienti con lo stesso numero -> una sola riga")
    e = database.aggiungi_a_coda(conn, [va, vb, vc], "sms", scad)
    check(e["aggiunti"] == 2 and e["motivi"] == {database.MOTIVO_NUMERO_DOPPIO: 1},
          f"aggiungi_a_coda: il secondo cliente con lo stesso numero è scartato ({e})")
    # forzo nella coda anche il secondo (come una voce messa in coda prima della regola)
    conn.execute("INSERT INTO code_invio (veicolo_id, canale, scadenza, aggiunto_il) VALUES (?, 'sms', ?, '2026-01-01T00:00:00')",
                 (vb, scad[vb]))
    conn.commit()
    tutte = database.coda_invio(conn, "sms")
    doppie = [r for r in tutte if r["trattenuta"]]
    check(len(tutte) == 3 and len(doppie) == 1 and doppie[0]["motivo"] == database.MOTIVO_NUMERO_DOPPIO,
          "coda_invio: la voce con numero doppio è trattenuta (resta visibile)")
    check(doppie[0]["veicolo_id"] == vb, "...il numero lo tiene la voce messa in coda per prima")

    # modulo_sms.invia: anche passando due righe con lo stesso numero ne parte una sola
    cfg_file = Path(tmp) / "dati" / "config_invii.txt"
    cfg_file.write_text(
        "sms_url = http://127.0.0.1:%d/sms\nsms_metodo = GET\nsms_param_utente = u\nsms_param_password = p\n"
        "sms_param_numero = n\nsms_param_testo = t\nsms_utente = xx\nsms_password = yy\nsms_ok_contiene = OK\n"
        % gw.server_address[1], encoding="utf-8")
    cfg = invii.leggi_config(cfg_file)
    due_righe = [dict(r) for r in database.coda_invio(conn, "sms") if r["veicolo_id"] in (va, vb)]
    due_righe.sort(key=lambda r: r["id"])
    for r in due_righe:        # come arriverebbero se non fossero filtrate prima
        r["telefono"] = TELEFONI[2]
    esito = modulo_sms.invia(due_righe, cfg, Path(tmp) / "dati")
    check(esito["inviati"] == 1 and esito["saltati_numero_doppio"] == 1 and len(inviati_al_gateway) == 1,
          f"modulo_sms.invia: stesso numero = un solo SMS ({esito['inviati']} inviati, {esito['saltati_numero_doppio']} saltati)")
    esito = modulo_sms.invia([dict(r) for r in database.coda_invio(conn, "sms", solo_inviabili=True)], cfg, Path(tmp) / "dati")
    check(esito["inviati"] == 2 and not esito["errori"], "coda filtrata: i due numeri diversi partono entrambi")
    conn.close()
    gw.shutdown()

# --- il passaggio di proprietà azzera la scelta; l'unione la fa seguire al cliente finale -----------
with tempfile.TemporaryDirectory() as tmp:
    conn = apri_finto(tmp)
    c1, c2 = cliente(conn, "PRIMO FINTO", TELEFONI[0]), cliente(conn, "SECONDO FINTO", TELEFONI[1])
    v = veicolo(conn, c1, targa="PP111PP", telaio="VF1TEST0000000031", imm=imm_per_scadenza(oggi, 2),
                prop_fonte="altro", prop_data="2026-01")
    database.imposta_sms_scelta(conn, v, 1)
    from revisioni.parser_ccf import RigaVeicolo
    riga = RigaVeicolo(punto_vendita="03", marca="RENAULT", modello="CLIO", versione="", serie="",
                       telaio="VF1TEST0000000031", data_garanzia=None, ragione_sociale="SECONDO FINTO", telefono="",
                       anno_ordine="26", numero_ordine="1", tipo_contratto="", data_ordine=date(2026, 5, 1),
                       documento_acquisto="", data_acquisto=None, listino="", data_riferimento=date(2026, 5, 31),
                       fonte_data="mese_report")
    e = database.importa_righe(conn, [riga], "S5_A_axsccf_prova.xlsx")
    row = conn.execute("SELECT cliente_id, sms_scelta FROM veicoli WHERE id = ?", (v,)).fetchone()
    check(len(e["trasferiti"]) == 1 and row["cliente_id"] == c2 and row["sms_scelta"] is None,
          "passaggio da import CCF: la scelta SMS del vecchio cliente si azzera")

    # unione di due schede dello stesso veicolo: la scelta segue il cliente finale
    ca, cb = cliente(conn, "UNITO UNO", TELEFONI[4]), cliente(conn, "UNITO DUE", TELEFONI[5])
    vx = veicolo(conn, ca, targa="UU111UU", prop_fonte="altro", prop_data="2026-01")
    vy = veicolo(conn, cb, targa="UU111UU", prop_fonte="altro", prop_data="2026-06")
    database.imposta_sms_scelta(conn, vx, 0)
    database.imposta_sms_scelta(conn, vy, 1)
    unite = database.unisci_veicoli_duplicati(conn)
    righe = conn.execute("SELECT cliente_id, sms_scelta FROM veicoli WHERE targa = 'UU111UU'").fetchall()
    check(len(unite) == 1 and len(righe) == 1 and righe[0]["cliente_id"] == cb and righe[0]["sms_scelta"] == 1,
          "unione schede: la scelta SMS è quella della scheda del cliente finale (più recente)")
    cc, cd = cliente(conn, "UNITO TRE", TELEFONI[6]), cliente(conn, "UNITO QUATTRO", TELEFONI[7])
    vz = veicolo(conn, cc, targa="ZZ111ZZ", prop_fonte="altro", prop_data="2026-01")
    vw = veicolo(conn, cd, targa="ZZ111ZZ", prop_fonte="altro", prop_data="2026-06")
    database.imposta_sms_scelta(conn, vz, 1)           # la vecchia aveva "sì", la nuova nessuna scelta
    database.unisci_veicoli_duplicati(conn)
    righe = conn.execute("SELECT cliente_id, sms_scelta FROM veicoli WHERE targa = 'ZZ111ZZ'").fetchall()
    check(len(righe) == 1 and righe[0]["cliente_id"] == cd and righe[0]["sms_scelta"] is None,
          "unione schede: la scelta del cliente che perde l'auto non passa al nuovo")
    conn.close()

# --- API: /api/sms-scelta, /api/chiamate, /api/cerca, /api/veicoli-cliente, KPI -----------------------
with tempfile.TemporaryDirectory() as tmp:
    conn = apri_finto(tmp)
    scrivi_testo(tmp, "sms_testo.txt", TESTO_OK)
    solo = cliente(conn, "API SINGOLO", TELEFONI[0])
    multi = cliente(conn, "API MULTIPLO", TELEFONI[1])
    v_solo = auto(conn, solo, "AS111AS")
    v_vec = auto(conn, multi, "AM111AM", anni_prima=2, modello="TWINGO")
    v_nuo = auto(conn, multi, "AM222AM", modello="MEGANE")
    conn.close()
    from revisioni.web import crea_handler
    srv = ThreadingHTTPServer(("127.0.0.1", 0), crea_handler(Path(tmp) / "dati" / "revisioni.db"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    BASE = f"http://127.0.0.1:{srv.server_address[1]}"

    def chiama(percorso, corpo=None):
        data = json.dumps(corpo).encode() if corpo is not None else None
        req = urllib.request.Request(BASE + percorso, data=data,
                                     headers={"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def chiamate():
        return {x["veicolo_id"]: x for x in chiama("/api/chiamate")[1]["chiamate"]}

    c = chiamate()
    check(set(c) >= {v_solo, v_vec, v_nuo}, "/api/chiamate: tutte le vetture, anche le non più recenti")
    check(c[v_nuo]["n_veicoli"] == 2 and c[v_vec]["n_veicoli"] == 2 and c[v_solo]["n_veicoli"] == 1
          and c[v_nuo]["cliente_id"] == c[v_vec]["cliente_id"] == multi,
          "/api/chiamate: cliente_id e n_veicoli")
    check([c[v_vec]["e_piu_recente"], c[v_nuo]["e_piu_recente"]] == [False, True]
          and [c[v_vec]["sms_ok"], c[v_nuo]["sms_ok"]] == [False, True]
          and c[v_vec]["sms_scelta"] is None, "/api/chiamate: e_piu_recente, sms_ok, sms_scelta")
    kpi0 = chiama("/api/riepilogo")[1]
    check(kpi0["sms"] == 2, f"KPI 'SMS da inviare' conta solo le vetture con sms_ok ({kpi0['sms']})")

    st, r = chiama("/api/sms-scelta", {"veicolo_id": v_vec, "valore": 1})
    check(st == 200 and r["ok"], "POST /api/sms-scelta valore 1")
    c = chiamate()
    check(c[v_vec]["sms_scelta"] == 1 and c[v_vec]["sms_ok"], "...cache invalidata: /api/chiamate mostra subito la scelta")
    check(chiama("/api/riepilogo")[1]["sms"] == 3, "...il KPI SMS segue (3 vetture abilitate)")
    st, r = chiama("/api/sms-scelta", {"veicolo_id": v_nuo, "valore": 0})
    c = chiamate()
    check(st == 200 and c[v_nuo]["sms_scelta"] == 0 and not c[v_nuo]["sms_ok"], "POST valore 0: la più recente non riceve SMS")
    st, r = chiama("/api/sms-scelta", {"veicolo_id": v_nuo, "valore": None})
    c = chiamate()
    check(st == 200 and c[v_nuo]["sms_scelta"] is None and c[v_nuo]["sms_ok"], "POST valore null: torna automatico")
    check(chiama("/api/sms-scelta", {"veicolo_id": v_nuo, "valore": 7})[0] == 400, "valore non valido: errore 400")
    check(chiama("/api/sms-scelta", {"veicolo_id": 99999, "valore": 1})[0] == 400, "veicolo inesistente: errore 400")
    check(chiama("/api/sms-scelta", {"veicolo_id": v_nuo, "valore": "1"})[0] == 400, "valore testuale rifiutato")

    st, r = chiama("/api/veicoli-cliente?cliente_id=%d" % multi)
    vv = {x["id"]: x for x in r["veicoli"]}
    check(st == 200 and set(vv) == {v_vec, v_nuo} and r["veicoli"][0]["id"] == v_nuo,
          "/api/veicoli-cliente: tutte le vetture, la più recente per prima")
    check(vv[v_vec]["sms_scelta"] == 1 and vv[v_vec]["sms_ok"] and vv[v_nuo]["sms_ok"]
          and all(k in vv[v_nuo] for k in ("marca", "modello", "targa", "immatricolazione", "scadenza", "motivo")),
          "/api/veicoli-cliente: marca, modello, targa, immatricolazione, scadenza, stato SMS")
    check(chiama("/api/veicoli-cliente?cliente_id=abc")[0] == 400 and chiama("/api/veicoli-cliente?cliente_id=99999")[0] == 404,
          "/api/veicoli-cliente: id non valido 400, inesistente 404")

    st, r = chiama("/api/cerca?q=API+MULTIPLO")
    cl = r["clienti"][0]
    check(cl["cliente_id"] == multi and cl["n_veicoli"] == 2, "/api/cerca: cliente_id e n_veicoli")
    vc = {x["targa"]: x for x in cl["veicoli"]}
    check(vc["AM111AM"]["sms_scelta"] == 1 and vc["AM111AM"]["sms_ok"] is True and vc["AM222AM"]["e_piu_recente"] is True,
          "/api/cerca: per ogni veicolo e_piu_recente, sms_ok, sms_scelta")
    srv.shutdown()

t.chiudi()
