"""Generazione delle liste SMS per smscafè.

Flusso: primo contatto via SMS ai veicoli in scadenza tra 2 mesi; campagna di
recupero via SMS generico su tutto l'arretrato. Il testo è personalizzabile nei
file dati/sms_testo.txt e dati/sms_testo_arretrato.txt (creati al primo uso).
"""

from __future__ import annotations

import csv
import re
import sqlite3
from datetime import date
from pathlib import Path

from . import db as database
from .scadenze import ScadenzaVeicolo, calcola_scadenze, da_contattare

MESI_IT = ["", "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
           "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]

# Struttura richiesta: nome del cliente, identificazione del veicolo,
# mittente con contatto. Massimo 160 caratteri (1 SMS).
MAX_SMS = 160
TESTO_PREDEFINITO = (
    "Gentile {NOME}, la revisione della sua {MODELLO} targa {TARGA} scade "
    "entro {MESE}. Per prenotare: Centro Car Cazzaro {TEL_OFFICINA}"
)
TESTO_ARRETRATO_PREDEFINITO = (
    "Gentile {NOME}, dai nostri archivi la revisione della sua auto potrebbe "
    "essere scaduta. Verifichi con noi: Centro Car Cazzaro {TEL_OFFICINA}"
)


def _testo_template(percorso: Path, predefinito: str) -> str:
    if not percorso.exists():
        percorso.parent.mkdir(parents=True, exist_ok=True)
        percorso.write_text(predefinito, encoding="utf-8")
    return percorso.read_text(encoding="utf-8").strip()


from .telefoni import cellulare_valido as _cellulare


# Segnaposto del testo SMS. {MARCA} è accettato solo per compatibilità con i
# vecchi file di testo (viene sempre sostituito con il vuoto).
SEGNAPOSTO_VALIDI = ("{NOME}", "{MODELLO}", "{TARGA}", "{MESE}")
_SEGNAPOSTO_ACCETTATI = set(SEGNAPOSTO_VALIDI) | {"{MARCA}"}
_RE_PAROLA_TARGA = re.compile(r"\btarga\b\s*:?\s*\{TARGA\}", re.IGNORECASE)


def _senza_targa(testo: str) -> str:
    """Toglie "targa {TARGA}" (la parola e il segnaposto) per i veicoli senza targa."""
    return _RE_PAROLA_TARGA.sub("", testo)


def _pulisci(msg: str) -> str:
    return re.sub(r"\s{2,}", " ", msg).replace(" ,", ",").strip()


def _sostituisci(testo: str, nome: str, modello: str, s: ScadenzaVeicolo) -> str:
    mese = f"{MESI_IT[s.scadenza.month]} {s.scadenza.year}" if s.scadenza else ""
    targa = (s.targa or "").strip()
    if not targa:
        # niente targa: sparisce anche la parola "targa" che la precede
        testo = _senza_targa(testo)
    msg = (testo.replace("{NOME}", nome)
               .replace("{MARCA}", "")
               .replace("{MODELLO}", modello)
               .replace("{TARGA}", targa)
               .replace("{MESE}", mese))
    return _pulisci(msg)


def _modello_leggibile(modello: str) -> str:
    from .modelli import normalizza_modello
    nome = normalizza_modello(modello)
    # codice interno non mappato (corto, con cifre): meglio "auto" che una sigla
    if len(nome) <= 4 and any(ch.isdigit() for ch in nome):
        return "auto"
    return (nome or "auto").title()


VARIANTI_TESTO = ("testo completo", "senza il modello (solo \"auto\")", "nome accorciato a due parole")


def componi_con_variante(testo: str, s: ScadenzaVeicolo) -> tuple[str, bool, int]:
    """Come componi, più l'indice (in VARIANTI_TESTO) della variante usata."""
    nome_pieno = s.cliente.title()
    nome_corto = " ".join(nome_pieno.split()[:2])
    varianti = [
        (nome_pieno, _modello_leggibile(s.modello)),
        (nome_pieno, "auto"),
        (nome_corto, "auto"),
    ]
    msg, i = "", 0
    for i, (nome, modello) in enumerate(varianti):
        msg = _sostituisci(testo, nome, modello, s)
        if len(msg) <= MAX_SMS:
            return msg, True, i
    return msg, False, i


def componi(testo: str, s: ScadenzaVeicolo) -> tuple[str, bool]:
    """Compone il messaggio restando entro MAX_SMS caratteri.

    Se il testo pieno sfora, accorcia per gradi: prima toglie il modello
    (resta la targa a identificare il veicolo), poi riduce il nome alle
    prime due parole. Il nome del cliente e il mittente non si toccano.
    Ritorna (messaggio, entro_limite): se nessuna variante sta in MAX_SMS
    caratteri il messaggio è l'ultima variante e entro_limite è False —
    chi invia NON deve spedirlo."""
    msg, entro, _ = componi_con_variante(testo, s)
    return msg, entro


def _componi(testo: str, s: ScadenzaVeicolo) -> str:
    """Solo il testo del messaggio (vedi componi per sapere se sta nei 160 caratteri)."""
    return componi(testo, s)[0]


def problemi_template(testo: str) -> list[str]:
    """Elenco dei problemi del testo SMS (vuoto = testo valido).

    Segnala come errori: testo vuoto, segnaposto non compilati (es. {TEL_OFFICINA}),
    segnaposto sconosciuti, segnaposto malformati ([targa], {targa}, { NOME })
    e parentesi graffe senza il loro abbinamento."""
    validi = " ".join(SEGNAPOSTO_VALIDI)
    if not (testo or "").strip():
        return ["il testo è vuoto"]
    problemi: list[str] = []
    for m in dict.fromkeys(re.findall(r"\[[^\]]*\]", testo)):
        problemi.append(f"{m} non è un segnaposto valido: i segnaposto si scrivono tra graffe e in maiuscolo ({validi})")
    for g in dict.fromkeys(re.findall(r"\{[^{}]*\}", testo)):
        if g in _SEGNAPOSTO_ACCETTATI:
            continue
        interno = g[1:-1].strip()
        if "{" + interno.upper() + "}" in _SEGNAPOSTO_ACCETTATI:
            problemi.append(f"{g} è scritto male: usa esattamente {{{interno.upper()}}} (maiuscolo, senza spazi)")
        elif re.fullmatch(r"[A-Z_]+", interno):
            problemi.append(f"{g} non è compilato o non esiste: sostituiscilo con il dato reale "
                            f"(es. il telefono dell'officina) oppure usa uno dei segnaposto validi ({validi})")
        else:
            problemi.append(f"{g} non è un segnaposto valido ({validi})")
    resto = re.sub(r"\{[^{}]*\}", "", testo)
    if "{" in resto or "}" in resto:
        problemi.append("c'è una parentesi graffa { o } senza il suo abbinamento")
    return problemi


def controlla_template(testo: str) -> None:
    """Blocca l'estrazione/l'invio se il testo ha errori (vedi problemi_template):
    segnaposto non compilati come {TEL_OFFICINA} (il numero va scritto nel testo),
    sconosciuti o malformati. Messaggio chiaro con i segnaposto validi."""
    problemi = problemi_template(testo)
    if problemi:
        raise ValueError(
            "Testo SMS non valido:\n- " + "\n- ".join(problemi)
            + f"\nSegnaposto validi: {' '.join(SEGNAPOSTO_VALIDI)}. "
              f"Il messaggio finale deve stare in {MAX_SMS} caratteri.")


# ---- Testi per fase e composizione dei messaggi della coda ------------------

def testi_sms(cartella_dati: Path) -> dict:
    """I due testi in uso: normale (creato col predefinito se manca) e arretrato
    (solo se il file esiste e non è vuoto: altrimenti si usa il testo normale)."""
    normale = _testo_template(cartella_dati / "sms_testo.txt", TESTO_PREDEFINITO)
    percorso = cartella_dati / "sms_testo_arretrato.txt"
    arretrato = None
    if percorso.exists():
        arretrato = percorso.read_text(encoding="utf-8").strip() or None
    return {"normale": normale, "arretrato": arretrato}


def scadenza_in_arretrato(scadenza_iso: str | None, oggi: date | None = None) -> bool:
    """La scadenza è di un mese già passato (fase ARRETRATO dello scadenzario)."""
    oggi = oggi or date.today()
    try:
        d = date.fromisoformat(scadenza_iso) if scadenza_iso else None
    except ValueError:
        return False
    return bool(d) and (d.year, d.month) < (oggi.year, oggi.month)


def testo_per_scadenza(testi: dict, scadenza_iso: str | None, oggi: date | None = None) -> tuple[str, str]:
    """(testo, tipo) per una voce di coda: i veicoli in fase ARRETRATO usano
    sms_testo_arretrato.txt se esiste, come lista_sms; altrimenti il testo normale."""
    if testi.get("arretrato") and scadenza_in_arretrato(scadenza_iso, oggi):
        return testi["arretrato"], "arretrato"
    return testi["normale"], "normale"


def controlla_testi(testi: dict, scadenze_iso=()) -> None:
    """Controlla il testo normale e, solo se qualche voce lo usa, quello arretrato."""
    controlla_template(testi["normale"])
    oggi = date.today()
    if testi.get("arretrato") and any(scadenza_in_arretrato(x, oggi) for x in scadenze_iso):
        try:
            controlla_template(testi["arretrato"])
        except ValueError as e:
            raise ValueError("Testo SMS arretrato (sms_testo_arretrato.txt): " + str(e)) from None


def scadenza_da_riga(r: dict) -> ScadenzaVeicolo:
    """Un ScadenzaVeicolo minimo ricavato da una voce di coda (dict)."""
    return ScadenzaVeicolo(
        veicolo_id=r.get("veicolo_id") or 0, telaio=r.get("telaio") or "",
        marca=r.get("marca") or "", modello=r.get("modello") or "",
        punto_vendita="", cliente=r.get("cliente") or "", telefono=r.get("telefono") or "",
        data_immatricolazione=None, fonte_data="", ultima_revisione=None,
        scadenza=date.fromisoformat(r["scadenza"]) if r.get("scadenza") else None,
        giorni_rimanenti=None, stato="", ultimo_esito="", targa=r.get("targa") or "")


MOTIVO_TESTO_LUNGO = f"testo oltre {MAX_SMS} caratteri"


def annota_coda_sms(righe: list[dict], testi: dict, oggi: date | None = None,
                    blocca_oltre_limite: bool = False) -> list[dict]:
    """Aggiunge a ogni voce SMS non ancora inviata il messaggio composto col testo
    della sua fase (normale/arretrato): `messaggio`, `caratteri`, `oltre_160`,
    `tipo_testo`. Con blocca_oltre_limite=True una voce il cui testo non sta in
    160 caratteri diventa trattenuta (motivo "testo oltre 160 caratteri"): resta
    in coda ma non parte. Gli export, invece, la segnalano soltanto."""
    for r in righe:
        if r.get("inviato_il"):
            continue
        testo, tipo = testo_per_scadenza(testi, r.get("scadenza"), oggi)
        msg, entro = componi(testo, scadenza_da_riga(r))
        r["messaggio"], r["caratteri"], r["oltre_160"], r["tipo_testo"] = msg, len(msg), not entro, tipo
        if blocca_oltre_limite and not entro and not r.get("trattenuta"):
            r["trattenuta"], r["motivo"] = True, MOTIVO_TESTO_LUNGO
    return righe


def righe_export_coda(righe: list[dict], testi: dict, oggi: date | None = None) -> list[dict]:
    """Righe pronte per l'export SMS dalla coda (solo chi ha un cellulare valido)."""
    annota_coda_sms(righe, testi, oggi)
    risultato = []
    for r in righe:
        numero = _cellulare(r.get("telefono") or "")
        if not numero:
            continue
        risultato.append({
            "telefono": numero, "nome": r["cliente"], "targa": r.get("targa") or "",
            "scadenza": date.fromisoformat(r["scadenza"]).strftime("%d/%m/%Y") if r.get("scadenza") else "",
            "messaggio": r["messaggio"], "oltre_160": r["oltre_160"], "tipo_testo": r["tipo_testo"],
        })
    return risultato


def lista_sms(conn: sqlite3.Connection, arretrato: bool = False,
              base: Path | None = None, oggi: date | None = None) -> list[dict]:
    """Righe SMS pronte per smscafè. Fase SMS (+2 mesi) o campagna arretrato.

    Un solo SMS per numero di telefono; esclusi i veicoli senza cellulare
    valido e quelli con esito già registrato per la scadenza corrente."""
    base = base or Path(".")
    oggi = oggi or date.today()
    # clienti con più veicoli: entra solo il più recente (o chi è stato scelto a mano)
    scadenze = [s for s in da_contattare(calcola_scadenze(conn, oggi=oggi)) if s.sms_ok]
    if arretrato:
        selezione = [s for s in scadenze if s.fase == "ARRETRATO" and s.ultimo_esito == ""]
        testo = _testo_template(base / "dati" / "sms_testo_arretrato.txt", TESTO_ARRETRATO_PREDEFINITO)
    else:
        selezione = [s for s in scadenze if s.fase == "SMS" and s.ultimo_esito != "sms_inviato"]
        testo = _testo_template(base / "dati" / "sms_testo.txt", TESTO_PREDEFINITO)
    controlla_template(testo)

    righe, visti, senza_numero = [], set(), 0
    for s in selezione:
        numero = _cellulare(s.telefono)
        if not numero:
            senza_numero += 1
            continue
        if numero in visti:
            continue
        visti.add(numero)
        messaggio, entro = componi(testo, s)
        righe.append({
            "telefono": numero,
            "nome": s.cliente,
            "targa": s.targa,
            "marca": s.marca,
            "modello": s.modello,
            "scadenza": s.scadenza.strftime("%d/%m/%Y") if s.scadenza else "",
            "messaggio": messaggio,
            "oltre_160": not entro,
            "veicolo_id": s.veicolo_id,
            "scadenza_iso": s.scadenza.isoformat() if s.scadenza else "",
        })
    righe.sort(key=lambda r: (r["scadenza"], r["nome"]))
    return righe


def _dividi_nome(nominativo: str) -> tuple[str, str]:
    """WinDrakkar scrive COGNOME NOME: prima parola = cognome, resto = nome."""
    parti = (nominativo or "").split()
    if len(parti) <= 1:
        return nominativo or "", ""
    return parti[0], " ".join(parti[1:])


def testo_campagna_smscafe(testo_template: str, righe: list[dict]) -> str:
    """Il testo unico da incollare in SMS Café: {NOME} diventa il campo <Nome>,
    il veicolo diventa "auto" (il campo unione copre solo i dati di rubrica) e
    {MESE} è il mese della campagna."""
    from collections import Counter
    mese_txt = ""
    mesi = Counter(r["scadenza"][3:] for r in righe if r.get("scadenza") and len(r["scadenza"]) == 10)
    if mesi:
        mm_aaaa = mesi.most_common(1)[0][0]          # "09/2026"
        mese_txt = f"{MESI_IT[int(mm_aaaa[:2])]} {mm_aaaa[3:]}"
    msg = (_senza_targa(testo_template.replace("{MODELLO} targa {TARGA}", "auto"))
           .replace("{MODELLO}", "auto")
           .replace("{TARGA}", "")
           .replace("{NOME}", "<Nome>")
           .replace("{MESE}", mese_txt))
    return _pulisci(msg)


def _nome_entro_budget(nominativo: str, budget: int) -> str:
    """Il valore per la colonna Nome, garantito entro il budget di caratteri:
    nomi di battesimo completi → solo il primo nome → "Cliente" (aziende o
    budget risicato). Così OGNI messaggio resta entro i 160 caratteri."""
    cognome, nome = _dividi_nome(nominativo)
    base = (nome or cognome or "").title()
    candidati = [base]
    if base:
        candidati.append(base.split()[0])
    candidati.append("Cliente")
    for c in candidati:
        if c and len(c) <= budget:
            return c
    return "Cliente"


def crea_excel_smscafe(righe: list[dict], testo_template: str | None = None,
                      testo_arretrato: str | None = None) -> bytes:
    """File Excel nel formato atteso dall'import di SMS Café:
    colonna A = Nome (nome proprio: è quello che compila il campo <Nome>),
    B = Cognome, C = Cellulare (obbligatorio), prima riga con etichette.
    Il secondo foglio contiene il testo della campagna pronto da incollare.

    Le righe con `oltre_160` vengono segnalate nella colonna Avviso. Le righe con
    `tipo_testo` = "arretrato" (coda con testo arretrato) hanno il loro testo di
    campagna a parte (colonna Testo)."""
    import io

    import openpyxl
    from openpyxl.styles import Font
    # Il {MESE} di ciascun testo campagna si calcola solo sulle righe che lo usano:
    # l'arretrato sulle righe arretrate, il normale sulle altre (altrimenti le voci
    # arretrate di mesi passati trascinerebbero il mese del testo normale).
    righe_arr = [r for r in righe if r.get("tipo_testo") == "arretrato"]
    testo_arr = testo_campagna_smscafe(testo_arretrato, righe_arr) if (testo_arretrato and righe_arr) else ""
    # Senza testo arretrato (o senza righe arretrate) tutte le righe usano il testo normale.
    # Se restassero solo righe arretrate, il testo normale non serve a nessuna riga: si
    # calcola comunque su tutte, come prima, per non lasciare {MESE} vuoto.
    righe_normali = [r for r in righe if not (testo_arr and r.get("tipo_testo") == "arretrato")] or righe
    # Budget caratteri per il nome: 160 meno la parte fissa del testo campagna.
    testo = testo_campagna_smscafe(testo_template, righe_normali) if testo_template else ""
    budget_nome = MAX_SMS - (len(testo) - len("<Nome>")) if testo else 24
    budget_arr = MAX_SMS - (len(testo_arr) - len("<Nome>")) if testo_arr else budget_nome

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Contatti"
    ws.append(["Nome", "Cognome", "Cellulare", "Targa", "Scadenza revisione",
               "Messaggio singolo (riferimento)", "Avviso", "Testo"])
    for cella in ws[1]:
        cella.font = Font(bold=True)
    generici = 0
    nome_piu_lungo = 0
    nome_piu_lungo_arr = 0
    oltre = 0
    for r in righe:
        cognome, _ = _dividi_nome(r["nome"])
        arretrato = bool(testo_arr) and r.get("tipo_testo") == "arretrato"
        nome_proprio = _nome_entro_budget(r["nome"], budget_arr if arretrato else budget_nome)
        if nome_proprio == "Cliente":
            generici += 1
        if arretrato:
            nome_piu_lungo_arr = max(nome_piu_lungo_arr, len(nome_proprio))
        else:
            nome_piu_lungo = max(nome_piu_lungo, len(nome_proprio))
        r["nome_proprio"] = nome_proprio
        avviso = ""
        if r.get("oltre_160"):
            oltre += 1
            avviso = f"{MOTIVO_TESTO_LUNGO}: accorcia il testo"
        ws.append([nome_proprio, cognome.title(), r["telefono"], r.get("targa", ""),
                   r.get("scadenza", ""), r.get("messaggio", ""), avviso,
                   "arretrato" if arretrato else ("normale" if r.get("tipo_testo") else "")])
    for lettera, larghezza in zip("ABCDEFGH", (22, 22, 14, 10, 16, 70, 42, 10)):
        ws.column_dimensions[lettera].width = larghezza

    if testo:
        lunghezza_max = len(testo) - len("<Nome>") + max(nome_piu_lungo, len("Cliente"))
        ws2 = wb.create_sheet("Testo campagna")
        ws2["A1"] = "TESTO DA INCOLLARE NEL MESSAGGIO DI SMS CAFÉ"
        ws2["A1"].font = Font(bold=True)
        ws2["A3"] = testo
        ws2["A5"] = "<Nome> viene sostituito da SMS Café col nome del contatto."
        ws2["A6"] = (f"Lunghezza massima garantita: {lunghezza_max} caratteri "
                     + ("(OK, entro 160: i nomi troppo lunghi sono già stati accorciati nella colonna Nome)"
                        if lunghezza_max <= MAX_SMS else "(ATTENZIONE: accorcia il testo della campagna)"))
        if generici:
            ws2["A7"] = f'{generici} contatti senza nome utilizzabile (aziende/nomi lunghissimi): riceveranno "Gentile Cliente".'
        ws2["A8"] = "Import: 1ª riga etichette = SÌ; Nome=Colonna A, Cognome=Colonna B, Cellulare=Colonna C."
        ws2["A9"] = "Consiglio: importa in una categoria dedicata (es. REVISIONI SETTEMBRE 2026)."
        if oltre:
            ws2["A10"] = (f"ATTENZIONE: {oltre} messaggi singoli superano {MAX_SMS} caratteri (vedi colonna Avviso "
                          "del foglio Contatti): controlla il testo prima di inviare.")
            ws2["A10"].font = Font(bold=True, color="FFC00000")
        if testo_arr:
            ws2["A12"] = "TESTO PER I CONTATTI IN ARRETRATO (colonna Testo = arretrato): importali in una campagna a parte"
            ws2["A12"].font = Font(bold=True)
            ws2["A13"] = testo_arr
            lunghezza_arr = len(testo_arr) - len("<Nome>") + max(nome_piu_lungo_arr, len("Cliente"))
            ws2["A14"] = (f"Lunghezza massima garantita: {lunghezza_arr} caratteri "
                          + ("(OK, entro 160)" if lunghezza_arr <= MAX_SMS else "(ATTENZIONE: accorcia il testo arretrato)"))
        ws2.column_dimensions["A"].width = 120
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def esporta_smscafe(righe: list[dict], percorso: Path, testo_template: str | None = None) -> Path:
    percorso.parent.mkdir(parents=True, exist_ok=True)
    percorso.write_bytes(crea_excel_smscafe(righe, testo_template))
    return percorso


def esporta_csv(righe: list[dict], percorso: Path) -> Path:
    percorso.parent.mkdir(parents=True, exist_ok=True)
    with open(percorso, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Telefono", "Nome", "Targa", "Scadenza", "Messaggio", "Caratteri", "Avviso"])
        for r in righe:
            w.writerow([r["telefono"], r["nome"], r["targa"], r["scadenza"], r["messaggio"],
                        len(r["messaggio"]), MOTIVO_TESTO_LUNGO if r.get("oltre_160") else ""])
    return percorso


def segna_inviati(conn: sqlite3.Connection, righe: list[dict]) -> int:
    """Registra l'esito 'sms_inviato' per i veicoli della lista."""
    for r in righe:
        database.registra_contatto(conn, r["veicolo_id"], r["scadenza_iso"], "sms_inviato",
                                   "estrazione lista smscafè")
    return len(righe)
