"""Test "l'auto resta, cambia il cliente" (dati finti, DB temporaneo).

Esecuzione dalla radice Revisioni:  .venv/bin/python -B app/tests/test_proprieta.py
Regole verificate:
- da QUALSIASI import (CCF, storico/usato, immatricolazioni) o dall'inserimento
  manuale, un cliente diverso su targa/telaio già presenti sposta la scheda
  veicolo (con la sua storia) al nuovo cliente; il vecchio la perde (traccia in
  passaggi_proprieta) e, se resta senza veicoli, finisce in "Da recuperare";
- un file con dato più vecchio importato dopo NON toglie il veicolo al
  proprietario più recente (rango: prima la data, poi usato > manuale > altro);
- targa e telaio si cercano normalizzati (spazi, trattini, minuscole);
- Tcar non fa passaggi e non scrive l'email del lead sul cliente sbagliato.
"""
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _finti import Esiti, apri_finto, cliente, database, imm_per_scadenza, veicolo  # noqa: E402

from revisioni.parser_immatricolazioni import RigaImmatricolazione  # noqa: E402
from revisioni.parser_ccf import RigaVeicolo  # noqa: E402
from revisioni.parser_storico import RigaStorica  # noqa: E402
from revisioni.parser_tcar import LeadTcar  # noqa: E402

t = Esiti()
check = t.check
oggi = date.today()
VIN = "VF1TEST0000000010"


def ccf(telaio, nome, ordine, telefono=""):
    return RigaVeicolo(
        punto_vendita="03", marca="RENAULT", modello="CLIO", versione="", serie="", telaio=telaio,
        data_garanzia=None, ragione_sociale=nome, telefono=telefono, anno_ordine="26", numero_ordine="1",
        tipo_contratto="", data_ordine=ordine, documento_acquisto="", data_acquisto=None, listino="",
        data_riferimento=date(2026, 2, 28), fonte_data="mese_report")


def storico(nome, telaio="", targa=""):
    return RigaStorica(telaio=telaio, targa=targa, cliente=nome, marca="RENAULT", modello="CLIO")


def reg(nome, targa, file, telaio=""):
    return RigaImmatricolazione(cliente=nome, targa=targa, telaio=telaio, marca="RENAULT", modello="CLIO",
                                data_immatricolazione=date(2026, 3, 31), data_da_colonna=False, file=file)


def proprietario(conn, vid):
    return conn.execute("SELECT c.nome FROM veicoli v JOIN clienti c ON c.id = v.cliente_id WHERE v.id = ?",
                        (vid,)).fetchone()["nome"]


# --- il rango è data-first ----------------------------------------------------------
R = database._rango
check(R("altro", "2026-05") > R("usato", "2026-03"), "rango: il dato più recente batte un 'usato' più vecchio")
check(R("usato", "2026-03") > R("altro", "2026-03"), "rango: a pari data usato > altro")
check(R("manuale", "2026-03") > R("altro", "2026-03") and R("usato", "2026-03") > R("manuale", "2026-03"),
      "rango: a pari data usato > manuale > altro")
check(R("altro", "") < R("altro", "2020-01") and R("usato", "") < R("altro", "2020-01"),
      "rango: la data vuota è la più bassa, anche per un file 'usato'")
check(R("manuale", "2026-12-18") > R("usato", "2026-12"), "rango: il manuale di oggi (giorno intero) batte il mese in corso")
vecchio = {"prop_fonte": "usato", "prop_data": "2026-03", "importato_at": "2026-04-01", "id": 1,
           "ultimo_file": None, "file_origine": None, "data_ordine": None}
nuovo = {"prop_fonte": "altro", "prop_data": "2026-05", "importato_at": "2026-02-01", "id": 2,
         "ultimo_file": None, "file_origine": None, "data_ordine": None}
check(sorted([vecchio, nuovo], key=database._chiave_recente, reverse=True)[0] is nuovo,
      "_chiave_recente: stesso ordine di _rango (data prima della fonte)")

# --- CCF, storico/usato, immatricolazioni, manuale ------------------------------------
with tempfile.TemporaryDirectory() as tmp:
    conn = apri_finto(tmp)

    # CCF 1: primo proprietario; poi una revisione sul veicolo
    database.importa_righe(conn, [ccf(VIN, "VERDONI MARCO", date(2026, 1, 10))], "S1_A_axsccf_prova.xlsx")
    vid = conn.execute("SELECT id FROM veicoli WHERE telaio = ?", (VIN,)).fetchone()["id"]
    database.registra_revisione(conn, vid, date(2024, 3, 15))
    check(proprietario(conn, vid) == "VERDONI MARCO", "CCF 1: intestatario iniziale")

    # CCF 2, dato più recente, cliente diverso: la scheda passa (storia compresa)
    e = database.importa_righe(conn, [ccf(VIN, "CASTELBIANCO ANNA", date(2026, 3, 5))], "S2_A_axsccf_prova.xlsx")
    check(proprietario(conn, vid) == "CASTELBIANCO ANNA" and len(e["trasferiti"]) == 1 and not e["non_spostati"],
          f"CCF 2 (più recente): il veicolo passa al nuovo cliente ({e['trasferiti']})")
    check(conn.execute("SELECT COUNT(*) FROM veicoli WHERE telaio = ?", (VIN,)).fetchone()[0] == 1
          and conn.execute("SELECT COUNT(*) FROM revisioni_effettuate WHERE veicolo_id = ?", (vid,)).fetchone()[0] == 1,
          "stessa scheda veicolo, storia revisioni intatta")
    pp = conn.execute("SELECT * FROM passaggi_proprieta WHERE veicolo_id = ?", (vid,)).fetchall()
    check(len(pp) == 1 and pp[0]["fonte"] == "S2_A_axsccf_prova.xlsx", "traccia del passaggio in passaggi_proprieta")
    check(conn.execute("SELECT COUNT(*) FROM veicoli v JOIN clienti c ON c.id = v.cliente_id WHERE c.nome = 'VERDONI MARCO'").fetchone()[0] == 0,
          "il vecchio cliente non ha più il veicolo")
    recupero = {r["nome"]: r for r in database.clienti_senza_veicolo(conn)}
    check("VERDONI MARCO" in recupero and recupero["VERDONI MARCO"]["motivo"] == "passato a un altro cliente",
          f"il vecchio cliente senza veicoli compare in 'Da recuperare' ({list(recupero)})")
    check(recupero["VERDONI MARCO"]["veicolo"] == "RENAULT CLIO",
          "...con l'ultimo veicolo perso (marca/modello)")

    # CCF 3: file con dato PIÙ VECCHIO importato dopo: non toglie il veicolo
    e = database.importa_righe(conn, [ccf(VIN, "MARLENGHI LUCA", date(2025, 6, 1))], "S3_A_axsccf_prova.xlsx")
    check(proprietario(conn, vid) == "CASTELBIANCO ANNA" and not e["trasferiti"] and len(e["non_spostati"]) == 1
          and e["non_spostati"][0]["motivo"] == "dato più recente già presente",
          f"CCF 3 (più vecchio, importato dopo): non sposta ({e['non_spostati']})")

    # storico/usato: targa assegnata dal file, dato di maggio 2026 -> sposta
    e = database.importa_storico(conn, [storico("GOLFIERI PAOLO", telaio=VIN, targa="AB123CD")],
                                 "usato MAGGIO 2026.xlsx")
    check(proprietario(conn, vid) == "GOLFIERI PAOLO" and len(e["trasferiti"]) == 1,
          "storico/usato (maggio 2026, più recente di marzo): il veicolo passa")
    check(conn.execute("SELECT targa FROM veicoli WHERE id = ?", (vid,)).fetchone()["targa"] == "AB123CD", "targa acquisita")

    # storico: stessa targa scritta diversamente, senza telaio -> stessa scheda, nessun duplicato
    n_prima = conn.execute("SELECT COUNT(*) FROM veicoli").fetchone()[0]
    e = database.importa_storico(conn, [storico("BISSOLI ELENA", targa="ab 123-cd")], "usato GENNAIO 2025.xlsx")
    check(conn.execute("SELECT COUNT(*) FROM veicoli").fetchone()[0] == n_prima,
          "storico: targa 'ab 123-cd' trovata normalizzata, nessuna scheda duplicata")
    check(proprietario(conn, vid) == "GOLFIERI PAOLO" and len(e["non_spostati"]) == 1,
          "storico/usato vecchio (gennaio 2025) importato dopo: non toglie il veicolo")
    e = database.importa_storico(conn, [storico("CRAVERI SILVIA", targa="AB123CD")], "storico_di_lavoro.xlsx")
    check(proprietario(conn, vid) == "GOLFIERI PAOLO" and len(e["non_spostati"]) == 1,
          "un file senza data riconoscibile (data vuota = più bassa) non toglie il veicolo")
    e = database.importa_storico(conn, [storico("DELLERA GINO", targa="AB 123 CD")], "usato DICEMBRE 2026.xlsx")
    check(proprietario(conn, vid) == "DELLERA GINO" and len(e["trasferiti"]) == 1,
          "storico/usato più recente: sposta di nuovo")

    # manuale: passa sempre (anche contro un dato 'dal futuro') e azzera la scelta SMS
    conn.execute("UPDATE veicoli SET prop_fonte = 'usato', prop_data = '2099-12', sms_scelta = 1 WHERE id = ?", (vid,))
    conn.commit()
    nuovo_c = cliente(conn, "ZAFFIROLI TINA", "3357911234")
    r = database.assegna_veicolo(conn, nuovo_c, veicolo_id=vid)
    row = conn.execute("SELECT * FROM veicoli WHERE id = ?", (vid,)).fetchone()
    check(proprietario(conn, vid) == "ZAFFIROLI TINA" and r["da"] == "DELLERA GINO",
          "assegnazione manuale: passa sempre, anche contro un dato più alto")
    check(row["prop_fonte"] == "manuale" and row["prop_data"] == date.today().isoformat(),
          f"manuale: data = oggi ({row['prop_data']})")
    check(row["sms_scelta"] is None, "passaggio manuale: la scelta SMS si azzera")
    e = database.importa_righe(conn, [ccf(VIN, "UGHETTI REMO", date(2024, 1, 1))], "S9_A_axsccf_prova.xlsx")
    check(proprietario(conn, vid) == "ZAFFIROLI TINA" and len(e["non_spostati"]) == 1
          and e["non_spostati"][0]["motivo"] == "dato più recente già presente",
          "un file vecchio non riporta indietro il passaggio manuale")

    # immatricolazioni: ora spostano come gli altri import
    c1 = cliente(conn, "TARPANI GINO")
    c2 = cliente(conn, "SALVIONI NINO")
    vw = veicolo(conn, c1, targa="XY 987 ZW", imm=date(2026, 3, 31), prop_fonte="altro", prop_data="2026-05")
    vu = veicolo(conn, c2, targa="UV111UV", imm=date(2026, 3, 31), prop_fonte="altro", prop_data="2026-01")
    n_prima = conn.execute("SELECT COUNT(*) FROM veicoli").fetchone()[0]
    e = database.importa_immatricolazioni(
        conn, [reg("RONCHETTI ELIO", "XY987ZW", "MARZO 2026.xlsx"), reg("RAVASENGA OLGA", "UV111UV", "MARZO 2026.xlsx")],
        "MARZO 2026.xlsx")
    check(conn.execute("SELECT COUNT(*) FROM veicoli").fetchone()[0] == n_prima and e["nuovi"] == 0,
          "immatricolazioni: la targa 'XY 987 ZW' è trovata normalizzata (nessun nuovo veicolo)")
    check(proprietario(conn, vu) == "RAVASENGA OLGA" and [x["veicolo_id"] for x in e["trasferiti"]] == [vu],
          f"immatricolazioni: dato di marzo su un intestatario di gennaio -> il veicolo passa ({e['trasferiti']})")
    check(proprietario(conn, vw) == "TARPANI GINO" and [x["veicolo_id"] for x in e["non_spostati"]] == [vw],
          "immatricolazioni: il dato di marzo non toglie il veicolo a un intestatario di maggio (segnalato)")
    check(conn.execute("SELECT COUNT(*) FROM passaggi_proprieta WHERE veicolo_id = ?", (vu,)).fetchone()[0] == 1,
          "passaggio registrato per il veicolo spostato dal registro")
    conn.close()

# --- immatricolazioni: caso netto (solo righe che non si contraddicono) ----------------
with tempfile.TemporaryDirectory() as tmp:
    conn = apri_finto(tmp)
    c1 = cliente(conn, "TARPANI GINO")
    vw = veicolo(conn, c1, targa="XY 987 ZW", imm=date(2026, 3, 31), prop_fonte="altro", prop_data="2026-05")
    e = database.importa_immatricolazioni(conn, [reg("RONCHETTI ELIO", "XY987ZW", "MARZO 2026.xlsx")], "MARZO 2026.xlsx")
    check(proprietario(conn, vw) == "TARPANI GINO" and not e["trasferiti"] and len(e["non_spostati"]) == 1,
          "immatricolazioni (marzo) contro intestatario di maggio: non sposta, lo segnala")
    e = database.importa_immatricolazioni(conn, [reg("RONCHETTI ELIO", "XY987ZW", "LUGLIO 2026.xlsx")], "LUGLIO 2026.xlsx")
    check(proprietario(conn, vw) == "RONCHETTI ELIO" and len(e["trasferiti"]) == 1,
          "immatricolazioni (luglio) più recenti di maggio: sposta")
    e = database.importa_immatricolazioni(conn, [reg("RONCHETTI ELIO", "XY987ZW", "LUGLIO 2026.xlsx")], "LUGLIO 2026.xlsx")
    check(not e["trasferiti"] and not e["non_spostati"], "stesso cliente: niente passaggi")
    conn.close()

# --- unione schede duplicate: stessa regola data-first -----------------------------------
with tempfile.TemporaryDirectory() as tmp:
    conn = apri_finto(tmp)
    ca, cb = cliente(conn, "BASCIANO LEO"), cliente(conn, "MILONI EVA")
    va = veicolo(conn, ca, targa="DD555DD", prop_fonte="usato", prop_data="2026-03", file="usato marzo 2026.xlsx")
    vb = veicolo(conn, cb, targa="DD555DD", prop_fonte="altro", prop_data="2026-05", file="altro.xlsx")
    unite = database.unisci_veicoli_duplicati(conn)
    check(len(unite) == 1 and unite[0]["intestatario"] == "MILONI EVA",
          f"duplicati: vince il dato più recente (maggio 'altro'), non il tipo di fonte ({unite})")
    conn.close()

# --- Tcar: nessun passaggio, email solo se il nome combacia --------------------------------
with tempfile.TemporaryDirectory() as tmp:
    conn = apri_finto(tmp)
    c1 = cliente(conn, "FERRUZZO SARA")
    c2 = cliente(conn, "PANDOLINI IVO")
    c3 = cliente(conn, "TARPANI GINO", email="gino@example.com")
    v1 = veicolo(conn, c1, telaio="VF1TEST0000000021", targa="TA111AA")
    v2 = veicolo(conn, c2, telaio="VF1TEST0000000022", targa="TB222BB")
    v3 = veicolo(conn, c3, telaio="VF1TEST0000000023", targa="TC333CC")

    def lead(i, cognome, nome, email, telaio):
        return LeadTcar(tcar_id=i, codice_cm="x", marca="RENAULT", tipologia="t", campagna="c", creazione=None,
                        scadenza_lead=None, stato="aperto", assegnatario="", cognome=cognome, nome=nome,
                        email=email, telefoni=[], targa="", telaio=telaio, modello="CLIO")

    leads = [
        lead(1, "ROSSITER", "MARIO", "altra.persona@example.com", "VF1TEST0000000021"),   # nome diverso: NON si scrive
        lead(2, "Pandolini", "ivo", "ivo@example.com", "VF1TEST0000000022"),              # stesso nome: si scrive
        lead(3, "TARPANI", "GINO", "nuova@example.com", "VF1TEST0000000023"),             # cliente ha già un'email
        lead(4, "", "", "senza.nome@example.com", "VF1TEST0000000021"),                   # nome vuoto: nel dubbio no
    ]
    e = database.importa_lead_tcar(conn, leads, "EstrazioneLeads_prova.xlsx")
    emails = {r["nome"]: r["email"] for r in conn.execute("SELECT nome, email FROM clienti")}
    check(emails["FERRUZZO SARA"] is None, "Tcar: email di un lead con nome diverso NON scritta sul cliente")
    check(emails["PANDOLINI IVO"] == "ivo@example.com", "Tcar: email scritta se il nome del lead coincide (anche maiuscole/minuscole)")
    check(emails["TARPANI GINO"] == "gino@example.com", "Tcar: l'email già presente non viene sovrascritta")
    check(e["match"] == 4 and conn.execute("SELECT COUNT(*) FROM lead_tcar WHERE veicolo_id IS NOT NULL").fetchone()[0] == 4,
          "Tcar: i lead restano agganciati ai veicoli")
    check(proprietario(conn, v1) == "FERRUZZO SARA" and conn.execute("SELECT COUNT(*) FROM passaggi_proprieta").fetchone()[0] == 0,
          "Tcar non fa passaggi di proprietà")
    # ordine invertito (nome cognome) e punteggiatura
    lead5 = lead(5, "SARA", "Ferruzzo", "sara@example.com", "VF1TEST0000000021")
    database.importa_lead_tcar(conn, [lead5], "EstrazioneLeads_prova2.xlsx")
    check(conn.execute("SELECT email FROM clienti WHERE nome = 'FERRUZZO SARA'").fetchone()["email"] == "sara@example.com",
          "Tcar: nome del lead in ordine inverso riconosciuto")
    conn.close()

t.chiudi()
