"""Cartella "in_arrivo": i file esportati dalla collega vengono riconosciuti
e proposti nella dashboard; si importano solo dopo conferma dell'operatore.

Un export sbagliato non entra mai nei dati da solo: prima c'è un'anteprima
(tipo di file, righe lette, eventuale import già fatto con lo stesso nome),
poi la conferma, poi il riepilogo di cosa è cambiato.
"""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

from . import db as database

ESTENSIONI = (".xlsx", ".xls", ".pdf")

_cache_anteprima: dict[tuple[str, float], dict] = {}


def _tipo_da_nome(percorso: Path) -> str:
    """Tipo atteso in base a estensione e nome (stesse regole dell'upload)."""
    nome = percorso.name.upper().replace(" ", "")
    if percorso.suffix.lower() == ".pdf":
        return "dekra"
    if "ESTRAZIONELEADS" in nome:
        return "tcar"
    if "AXSCCF" in nome:
        return "ccf"
    return "altro"  # immatricolazioni mensili oppure storico/usato


ETICHETTE = {
    "dekra": "Export portale Dekra (PDF)",
    "tcar": "Lead Tcar",
    "ccf": "Report C.C.F. WinDrakkar",
    "immatricolazioni": "Registro immatricolazioni",
    "storico": "Storico / usato",
}


def _leggi(percorso: Path):
    """Legge il file senza toccare il database. Ritorna (tipo, dati, righe)
    oppure solleva ValueError se il formato non è riconosciuto."""
    tipo = _tipo_da_nome(percorso)
    if tipo == "dekra":
        from .parser_dekra import leggi_pdf_dekra
        righe = leggi_pdf_dekra(percorso)
        if not righe:
            raise ValueError("il PDF non sembra un export del portale Dekra")
        return "dekra", righe, len(righe)
    if tipo == "tcar":
        from .parser_tcar import leggi_export_lead
        leads = leggi_export_lead(percorso)
        return "tcar", leads, len(leads)
    if tipo == "ccf":
        from .parser_ccf import leggi_report_ccf
        righe, pv = leggi_report_ccf(percorso)
        if not righe:
            raise ValueError("nessuna riga veicolo riconosciuta nel report C.C.F.")
        return "ccf", (righe, pv), len(righe)
    from .parser_immatricolazioni import leggi_file_immatricolazioni
    righe = leggi_file_immatricolazioni(percorso)
    if righe:
        return "immatricolazioni", righe, len(righe)
    from .parser_storico import leggi_file_storico
    righe = leggi_file_storico(percorso)
    if not righe:
        raise ValueError("formato non riconosciuto: controlla le intestazioni delle colonne "
                         "(Telaio o Targa+Cliente) o rinomina il file con mese e anno "
                         "(es. AGOSTO 2026.xlsx) se è l'immatricolazioni mensile")
    return "storico", righe, len(righe)


def elenca(cartella: Path, conn) -> list[dict]:
    """File in attesa di conferma, con anteprima (senza scrivere nel database)."""
    if not cartella.is_dir():
        return []
    risultato = []
    for f in sorted(cartella.iterdir(), key=lambda p: p.stat().st_mtime):
        if not f.is_file() or f.name.startswith((".", "~$")) or f.suffix.lower() not in ESTENSIONI:
            continue
        st = f.stat()
        chiave = (str(f), st.st_mtime)
        voce = _cache_anteprima.get(chiave)
        if voce is None:
            voce = {"nome": f.name, "dimensione": st.st_size,
                    "modificato": datetime.fromtimestamp(st.st_mtime).strftime("%d/%m/%Y %H:%M")}
            try:
                tipo, _dati, n = _leggi(f)
                voce.update({"tipo": ETICHETTE[tipo], "righe": n, "errore": ""})
            except Exception as e:  # file aperto da Excel, formato errato, ecc.
                voce.update({"tipo": "Non riconosciuto", "righe": 0, "errore": str(e)[:200]})
            _cache_anteprima[chiave] = voce
        giro = conn.execute(
            "SELECT data_import FROM import_log WHERE file = ? ORDER BY id DESC LIMIT 1", (f.name,)
        ).fetchone()
        risultato.append({**voce, "gia_importato": giro["data_import"][:10] if giro else ""})
    return risultato


def _percorso_sicuro(cartella: Path, nome: str) -> Path:
    percorso = cartella / Path(nome).name
    if not percorso.is_file():
        raise ValueError("file non trovato nella cartella in_arrivo")
    return percorso


def _sposta(percorso: Path, sottocartella: str) -> Path:
    dest_dir = percorso.parent / sottocartella
    dest_dir.mkdir(exist_ok=True)
    dest = dest_dir / f"{datetime.now():%Y%m%d_%H%M%S}_{percorso.name}"
    shutil.move(str(percorso), str(dest))
    return dest


def scarta(cartella: Path, nome: str) -> None:
    _sposta(_percorso_sicuro(cartella, nome), "scartati")


def importa(conn, cartella: Path, nome: str) -> dict:
    """Importa il file confermato e lo archivia in "elaborati".
    Ritorna {"tipo", "file", "metriche": [(etichetta, valore), ...]}."""
    percorso = _percorso_sicuro(cartella, nome)
    tipo, dati, _n = _leggi(percorso)
    n = percorso.name
    if tipo == "dekra":
        e = database.importa_dekra(conn, dati, n)
        metriche = [("Passaggi letti", e["righe"]), ("Passaggi nuovi", e["nuove"]),
                    ("Revisioni aggiunte allo storico", e["revisioni"]),
                    ("Di veicoli esterni al parco", e["non_agganciate"])]
    elif tipo == "tcar":
        e = database.importa_lead_tcar(conn, dati, n)
        metriche = [("Lead letti", e["lead"]), ("Agganciati ai nostri veicoli", e["match"]),
                    ("Veicoli arricchiti", e["arricchiti"])]
    elif tipo == "ccf":
        righe, pv = dati
        e = database.importa_righe(conn, righe, n, pv)
        metriche = [("Righe lette", e["righe"]), ("Veicoli nuovi", e["nuovi"]),
                    ("Veicoli aggiornati", e["aggiornati"])]
    elif tipo == "immatricolazioni":
        e = database.importa_immatricolazioni(conn, dati, n)
        metriche = [("Righe lette", e["righe"]), ("Date aggiornate", e["date_aggiornate"]),
                    ("Veicoli nuovi", e["nuovi"]), ("Targhe aggiunte", e["targhe_aggiunte"]),
                    ("Divergenze data da verificare", len(e["divergenze"]))]
    else:
        e = database.importa_storico(conn, dati, n)
        metriche = [("Righe lette", e["righe"]), ("Veicoli nuovi", e["nuovi"]),
                    ("Veicoli aggiornati", e["aggiornati"]),
                    ("Revisioni/scadenze registrate", e["revisioni"])]
    trasferiti = e.get("trasferiti") or []
    if trasferiti:
        metriche.append(("Veicoli passati a un nuovo proprietario", len(trasferiti)))
    non_spostati = e.get("non_spostati") or []
    if non_spostati:
        metriche.append(("Intestatario non cambiato (dato più forte già presente)", len(non_spostati)))
    uniti = e.get("duplicati_uniti") or []
    if uniti:
        metriche.append(("Schede veicolo duplicate unite", len(uniti)))
    _sposta(percorso, "elaborati")
    _cache_anteprima.clear()
    return {"tipo": ETICHETTE[tipo], "file": n, "metriche": metriche,
            "trasferiti": trasferiti, "non_spostati": non_spostati, "duplicati_uniti": uniti}
