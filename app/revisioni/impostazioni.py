"""Impostazioni modificabili dalla dashboard (scheda "Impostazioni").

La scheda contiene SOLO i due testi SMS, che stanno in file di testo nella
cartella dati:

  sms_testo.txt              testo SMS normale
  sms_testo_arretrato.txt    testo SMS per l'arretrato

Qui c'è la logica per leggerli e riscriverli senza aprirli a mano. Regole:
- i testi si salvano solo se superano controlla_template, con scrittura atomica
  (file temporaneo + os.replace) e copia di riserva del testo precedente (.bak);
- la scheda NON tocca config_invii.txt (credenziali e parametri degli invii) né
  backup_percorso.txt (cartella extra dei backup): si modificano a mano come
  prima. Di conseguenza niente di ciò che passa di qui legge, scrive o crea
  quei file, e le credenziali non transitano mai dall'API.
"""

from __future__ import annotations

import os
import tempfile
from datetime import date
from pathlib import Path

from . import sms
from .scadenze import ScadenzaVeicolo

# nome logico -> (nome file, testo predefinito)
TESTI = {
    "normale": ("sms_testo.txt", sms.TESTO_PREDEFINITO),
    "arretrato": ("sms_testo_arretrato.txt", sms.TESTO_ARRETRATO_PREDEFINITO),
}

# Veicolo di esempio, inventato, per l'anteprima del testo (nome lungo apposta).
ESEMPIO = {"cliente": "MONTEFIORITO DELLA ROVERE MARIA GRAZIA", "marca": "RENAULT",
           "modello": "MEGANE E-TECH", "targa": "AB123CD"}


# ---------------------------------------------------------------------------
# Scrittura sicura
# ---------------------------------------------------------------------------

def scrivi_atomico(percorso: Path, contenuto: str) -> None:
    """Scrive il file in modo atomico: file temporaneo nella stessa cartella,
    poi os.replace. Un'interruzione non lascia mai un file a metà."""
    percorso.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(percorso.parent), prefix=percorso.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(contenuto)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, percorso)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# Testi SMS
# ---------------------------------------------------------------------------

def _file_testo(cartella_dati: Path, quale: str) -> tuple[Path, str]:
    if quale not in TESTI:
        raise ValueError("testo sconosciuto: usa 'normale' o 'arretrato'")
    nome, predefinito = TESTI[quale]
    return cartella_dati / nome, predefinito


def normalizza_testo(testo: str) -> str:
    """Il testo SMS è su una riga sola: a capo e spazi multipli diventano uno spazio."""
    return " ".join((testo or "").split())


def leggi_testo(cartella_dati: Path, quale: str) -> dict:
    """Testo attuale (o il predefinito se il file non esiste ancora). Non crea file."""
    percorso, predefinito = _file_testo(cartella_dati, quale)
    esiste = percorso.exists()
    testo = percorso.read_text(encoding="utf-8").strip() if esiste else predefinito
    return {"file": percorso.name, "esiste": esiste, "testo": testo, "predefinito": predefinito}


def esempio_scadenza(quale: str, oggi: date | None = None) -> ScadenzaVeicolo:
    """Veicolo di esempio: scade tra 2 mesi (testo normale) o 3 mesi fa (arretrato)."""
    oggi = oggi or date.today()
    spostamento = 2 if quale == "normale" else -3
    m = oggi.month - 1 + spostamento
    anno, mese = oggi.year + m // 12, m % 12 + 1
    return ScadenzaVeicolo(
        veicolo_id=0, telaio="", marca=ESEMPIO["marca"], modello=ESEMPIO["modello"],
        punto_vendita="", cliente=ESEMPIO["cliente"], telefono="",
        data_immatricolazione=None, fonte_data="", ultima_revisione=None,
        scadenza=date(anno, mese, 28), giorni_rimanenti=None, stato="", ultimo_esito="",
        targa=ESEMPIO["targa"])


def anteprima(testo: str, quale: str = "normale", oggi: date | None = None) -> dict:
    """Come verrebbe il messaggio con un veicolo di esempio (nome lungo, Megane
    E-Tech, targa di esempio): testo finale, lunghezza, avvisi e errori del testo."""
    testo = normalizza_testo(testo)
    _file_testo(Path("."), quale)   # valida `quale`
    problemi = sms.problemi_template(testo)
    risposta = {"max": sms.MAX_SMS, "caratteri_testo": len(testo), "errori": problemi,
                "esempio": f"{ESEMPIO['cliente'].title()} — {sms._modello_leggibile(ESEMPIO['modello'])} {ESEMPIO['targa']}"}
    if problemi:
        risposta.update({"messaggio": "", "caratteri": 0, "oltre_limite": False, "variante": "",
                         "messaggio_senza_targa": "", "caratteri_senza_targa": 0})
        return risposta
    s = esempio_scadenza(quale, oggi)
    msg, entro, i = sms.componi_con_variante(testo, s)
    senza_targa = ScadenzaVeicolo(**{**s.__dict__, "targa": ""})
    msg2, _, _ = sms.componi_con_variante(testo, senza_targa)
    risposta.update({
        "messaggio": msg, "caratteri": len(msg), "oltre_limite": not entro,
        "variante": sms.VARIANTI_TESTO[i] if i else "",
        "messaggio_senza_targa": msg2, "caratteri_senza_targa": len(msg2),
    })
    return risposta


def salva_testo(cartella_dati: Path, quale: str, testo: str) -> dict:
    """Salva il testo SMS. ValueError (messaggio chiaro) se non supera
    controlla_template: in quel caso il file non viene toccato. Il testo
    precedente resta nella copia di riserva <file>.bak."""
    percorso, _ = _file_testo(cartella_dati, quale)
    testo = normalizza_testo(testo)
    sms.controlla_template(testo)
    precedente = None
    if percorso.exists():
        with open(percorso, encoding="utf-8", newline="") as f:
            precedente = f.read()
    if precedente is not None and precedente.strip() == testo:
        return {"salvato": False, "motivo": "invariato", "caratteri_testo": len(testo)}
    if precedente is not None:
        scrivi_atomico(percorso.with_name(percorso.name + ".bak"), precedente)
    scrivi_atomico(percorso, testo)
    return {"salvato": True, "caratteri_testo": len(testo), "copia_riserva": precedente is not None}


# ---------------------------------------------------------------------------
# API della dashboard
# ---------------------------------------------------------------------------

def leggi(cartella_dati: Path) -> dict:
    """Tutto ciò che la scheda Impostazioni mostra: solo i testi SMS."""
    return {
        "sms": {
            "max": sms.MAX_SMS,
            "segnaposto": list(sms.SEGNAPOSTO_VALIDI),
            "testi": {q: leggi_testo(cartella_dati, q) for q in TESTI},
        },
    }


# Azioni di una versione precedente della scheda: ora rifiutate con un messaggio chiaro.
_AZIONI_RIMOSSE = ("salva_config", "salva_backup")


def applica(cartella_dati: Path, dati: dict) -> dict:
    """Esegue l'azione richiesta dalla dashboard. ValueError = richiesta non valida
    (messaggio da mostrare all'operatore). Qualunque altro campo della richiesta
    (config, segreti, backup...) viene ignorato: non viene mai letto né scritto."""
    azione = dati.get("azione")
    if azione == "anteprima":
        return anteprima(dati.get("testo", ""), dati.get("quale", "normale"))
    if azione == "salva_testo":
        esito = salva_testo(cartella_dati, dati.get("quale", ""), dati.get("testo", ""))
        return {"ok": True, **esito, "impostazioni": leggi(cartella_dati)}
    if azione in _AZIONI_RIMOSSE:
        raise ValueError("Da qui si modificano solo i testi SMS: i parametri degli invii "
                         "(config_invii.txt) e la cartella dei backup (backup_percorso.txt) "
                         "non si cambiano più dalla dashboard.")
    raise ValueError("azione non riconosciuta")
