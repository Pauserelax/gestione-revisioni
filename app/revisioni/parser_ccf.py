"""Parser del report WinDrakkar "RIEPILOGO MENSILE C.C.F." esportato in Excel.

Il report è una stampa testuale a colonne fisse riversata in un foglio Excel:
la colonna A contiene le intestazioni di pagina, la colonna B le righe del
tabulato. Ogni riga veicolo contiene punto vendita, marca, modello, versione,
serie, telaio, data garanzia (facoltativa), ragione sociale, telefono, dati
ordine e listino.
"""

from __future__ import annotations

import calendar
from collections import Counter
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import openpyxl

VIN_RE = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
DATA_RE = re.compile(r"^\d{2}/\d{2}/\d{4}$")
PUNTO_VENDITA_RE = re.compile(r"Punto Vendita\s*:\s*(\d+)\s*(.*)")

# Posizioni (0-based) delle colonne del tabulato, misurate sul tracciato reale.
SLICES = {
    "punto_vendita": (1, 7),
    "marca": (7, 12),
    "modello": (12, 16),
    "versione": (16, 20),
    "serie": (20, 25),
    "telaio": (25, 45),
    "data_garanzia": (45, 59),
    "ragione_sociale": (59, 89),
    "telefono": (89, 108),
    "anno_ordine": (108, 110),
    "numero_ordine": (110, 118),
    "tipo_contratto": (118, 124),
    "data_ordine": (124, 134),
    "usati": (134, 140),
    "ritiro": (140, 145),
    "documento_acquisto": (145, 155),
    "data_acquisto": (155, 184),
    "listino": (184, 220),
}

# Mese del report dedotto dal contenuto: almeno 3 date di garanzia nello stesso
# mese e almeno la metà di tutte quelle presenti.
MIN_GARANZIE_MESE = 3
QUOTA_MESE_REPORT = 0.5

MESI_IT = {
    "gennaio": 1, "febbraio": 2, "marzo": 3, "aprile": 4,
    "maggio": 5, "giugno": 6, "luglio": 7, "agosto": 8,
    "settembre": 9, "ottobre": 10, "novembre": 11, "dicembre": 12,
}


@dataclass
class RigaVeicolo:
    punto_vendita: str
    marca: str
    modello: str
    versione: str
    serie: str
    telaio: str
    data_garanzia: date | None
    ragione_sociale: str
    telefono: str
    anno_ordine: str
    numero_ordine: str
    tipo_contratto: str
    data_ordine: date | None
    documento_acquisto: str
    data_acquisto: date | None
    listino: str
    # Data di riferimento per il calcolo revisione e come è stata determinata.
    data_riferimento: date | None = None
    fonte_data: str = ""


def _parse_data(testo: str) -> date | None:
    testo = testo.strip()
    if not DATA_RE.match(testo):
        return None
    g, m, a = testo.split("/")
    try:
        return date(int(a), int(m), int(g))
    except ValueError:
        return None


def _campo(riga: str, nome: str) -> str:
    i, j = SLICES[nome]
    return riga[i:j].strip()


def mesi_nel_nome(nome: str) -> list[date]:
    """Fine mese di ogni "mese anno" nel nome (es. "Ottobre_Dicembre 2022" ->
    solo "dicembre 2022": un intervallo non ha un mese preciso)."""
    nome = nome.lower()
    trovati = []
    for m in re.finditer(r"(gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre)\s*[_ ]\s*(\d{4})", nome):
        mese, anno = MESI_IT[m.group(1)], int(m.group(2))
        trovati.append(date(anno, mese, calendar.monthrange(anno, mese)[1]))
    return trovati


def e_intervallo(nome: str) -> bool:
    """Il nome indica più mesi (es. "Ottobre_Dicembre 2022", "Luglio_Agosto 2024")."""
    nome = nome.lower()
    return len(set(re.findall(r"gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre", nome))) > 1


def mese_da_nome_file(percorso: Path) -> date | None:
    """Estrae mese/anno dal nome file (es. "..._luglio 2022.xlsx") come fine mese."""
    trovati = mesi_nel_nome(percorso.stem)
    return trovati[0] if trovati else None


def mese_report_dal_contenuto(righe: list[RigaVeicolo]) -> date | None:
    """Fine del mese a cui si riferisce il report, ricavata SOLO dalle date di
    garanzia presenti nelle righe (il nome del file non conta, può essere
    sbagliato): vale il mese in cui cade la maggioranza di quelle date. Se i
    mesi sono sparsi (es. un file che copre un trimestre) o le garanzie sono
    troppo poche non c'è un mese affidabile e si ritorna None."""
    mesi = Counter((r.data_garanzia.year, r.data_garanzia.month) for r in righe if r.data_garanzia)
    totale = sum(mesi.values())
    if not totale:
        return None
    (anno, mese), n = mesi.most_common(1)[0]
    if n < MIN_GARANZIE_MESE or n / totale < QUOTA_MESE_REPORT:
        return None
    return date(anno, mese, calendar.monthrange(anno, mese)[1])


def _assegna_date_riferimento(righe: list[RigaVeicolo]) -> None:
    """Data per il calcolo revisione di ogni riga: la garanzia se c'è; altrimenti
    il mese del report dedotto dal contenuto; altrimenti una stima dalla data di
    acquisto (la consegna segue di norma la fattura); altrimenti nessuna."""
    fine_mese = mese_report_dal_contenuto(righe)
    for r in righe:
        if r.data_garanzia:
            r.data_riferimento, r.fonte_data = r.data_garanzia, "data_garanzia"
        elif fine_mese:
            r.data_riferimento, r.fonte_data = fine_mese, "mese_report"
        elif r.data_acquisto:
            r.data_riferimento, r.fonte_data = r.data_acquisto, "stimata"
        else:
            r.data_riferimento, r.fonte_data = None, "sconosciuta"


def leggi_report_ccf(percorso: Path) -> tuple[list[RigaVeicolo], dict[str, str]]:
    """Legge il file Excel del riepilogo mensile C.C.F.

    Restituisce le righe veicolo e la mappa codice → descrizione dei punti
    vendita (venditori) trovati nelle intestazioni di pagina.
    """
    wb = openpyxl.load_workbook(percorso, data_only=True, read_only=True)
    ws = wb.worksheets[0]
    veicoli: list[RigaVeicolo] = []
    punti_vendita: dict[str, str] = {}
    for row in ws.iter_rows(values_only=True):
        intestazione = row[0] if row else None
        if isinstance(intestazione, str):
            m = PUNTO_VENDITA_RE.search(intestazione)
            if m:
                codice = m.group(1).zfill(2)
                descrizione = re.sub(r"\s{2,}", " ", m.group(2).strip())
                # Non sovrascrivere una descrizione già trovata con una vuota.
                if descrizione or codice not in punti_vendita:
                    punti_vendita[codice] = descrizione

        testo = row[1] if len(row) > 1 else None
        if not isinstance(testo, str):
            continue
        telaio = _campo(testo, "telaio")
        if not VIN_RE.match(telaio):
            continue

        data_garanzia = _parse_data(_campo(testo, "data_garanzia"))
        data_acquisto = _parse_data(_campo(testo, "data_acquisto"))

        from .modelli import normalizza_marca, normalizza_modello
        veicoli.append(RigaVeicolo(
            punto_vendita=_campo(testo, "punto_vendita"),
            marca=normalizza_marca(_campo(testo, "marca")),
            modello=normalizza_modello(_campo(testo, "modello")),
            versione=_campo(testo, "versione"),
            serie=_campo(testo, "serie"),
            telaio=telaio,
            data_garanzia=data_garanzia,
            ragione_sociale=re.sub(r"\s{2,}", " ", _campo(testo, "ragione_sociale")),
            telefono=_campo(testo, "telefono"),
            anno_ordine=_campo(testo, "anno_ordine"),
            numero_ordine=_campo(testo, "numero_ordine"),
            tipo_contratto=_campo(testo, "tipo_contratto"),
            data_ordine=_parse_data(_campo(testo, "data_ordine")),
            documento_acquisto=_campo(testo, "documento_acquisto"),
            data_acquisto=_parse_data(_campo(testo, "data_acquisto")),
            listino=_campo(testo, "listino"),
        ))
    wb.close()
    _assegna_date_riferimento(veicoli)
    return veicoli, punti_vendita
