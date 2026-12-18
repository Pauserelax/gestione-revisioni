"""Database SQLite del parco clienti/veicoli e dello stato dei contatti."""

from __future__ import annotations

import calendar
import functools
import sqlite3
from datetime import date, datetime
from pathlib import Path

from .parser_ccf import RigaVeicolo, e_intervallo, mesi_nel_nome
from .scadenze import prossima_scadenza, raggruppa_veicoli_cliente, sms_consentito

SCHEMA = """
CREATE TABLE IF NOT EXISTS clienti (
    id INTEGER PRIMARY KEY,
    nome TEXT NOT NULL,
    telefono TEXT,
    email TEXT,
    UNIQUE (nome, telefono)
);

-- Punti vendita / venditori: escluso = 1 li toglie da scadenzario e liste.
-- escluso_manuale = 1 quando la scelta è stata fatta a mano dalla scheda
-- Punti vendita: protegge dalla politica di default (vedi _escluso_di_default).
-- Registro dei passaggi di proprietà (un veicolo che cambia intestatario).
CREATE TABLE IF NOT EXISTS passaggi_proprieta (
    id INTEGER PRIMARY KEY,
    veicolo_id INTEGER NOT NULL,
    da_cliente_id INTEGER,
    a_cliente_id INTEGER,
    data TEXT NOT NULL,
    fonte TEXT                      -- nome del file di import oppure 'operatore'
);

-- Conflitti di intestazione (stessa targa su due clienti) dichiarati "da ignorare".
CREATE TABLE IF NOT EXISTS conflitti_ignorati (
    chiave TEXT PRIMARY KEY,
    deciso_il TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS punti_vendita (
    codice TEXT PRIMARY KEY,
    descrizione TEXT,
    escluso INTEGER NOT NULL DEFAULT 0,
    escluso_manuale INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS veicoli (
    id INTEGER PRIMARY KEY,
    telaio TEXT UNIQUE,                 -- può mancare per inserimenti manuali (basta la targa)
    targa TEXT,
    marca TEXT,
    modello TEXT,
    versione TEXT,
    serie TEXT,
    punto_vendita TEXT,
    cliente_id INTEGER NOT NULL REFERENCES clienti(id),
    data_immatricolazione TEXT,      -- ISO; per ora data garanzia o fine mese report
    fonte_data TEXT,                 -- data_garanzia | mese_report | manuale | sconosciuta
    data_ordine TEXT,
    documento_acquisto TEXT,
    listino TEXT,
    file_origine TEXT,
    attivo INTEGER NOT NULL DEFAULT 1   -- 0 = il cliente non possiede più il veicolo
);

-- Storico revisioni effettuate (alimentato in futuro dai dati officina).
CREATE TABLE IF NOT EXISTS revisioni_effettuate (
    id INTEGER PRIMARY KEY,
    veicolo_id INTEGER NOT NULL REFERENCES veicoli(id),
    data_revisione TEXT NOT NULL,
    fonte TEXT
);

-- Passaggi in linea revisione dal portale Dekra: prova che la revisione è
-- stata fatta DA NOI. veicolo_id agganciato quando telaio/targa è nel parco.
CREATE TABLE IF NOT EXISTS revisioni_dekra (
    id INTEGER PRIMARY KEY,
    targa TEXT NOT NULL,
    telaio TEXT,
    categoria TEXT,                  -- M1 | N1 | M1G | N1G
    tipo_operazione TEXT,            -- REV = revisione; altri codici = altre pratiche
    esito TEXT,                      -- REGOLARE | SOSPESO (1) | RIPETERE (2) | vuoto
    data_prenotazione TEXT,
    data_revisione TEXT NOT NULL,
    codice_pratica TEXT,
    veicolo_id INTEGER REFERENCES veicoli(id),
    file_origine TEXT,
    importato_at TEXT,
    UNIQUE (targa, data_revisione, tipo_operazione)
);
CREATE INDEX IF NOT EXISTS idx_dekra_veicolo ON revisioni_dekra(veicolo_id);
CREATE INDEX IF NOT EXISTS idx_dekra_targa ON revisioni_dekra(targa);

-- Esiti dei contatti per lo scadenzario (dashboard/liste chiamata).
CREATE TABLE IF NOT EXISTS contatti (
    id INTEGER PRIMARY KEY,
    veicolo_id INTEGER NOT NULL REFERENCES veicoli(id),
    scadenza TEXT NOT NULL,          -- la scadenza revisione a cui si riferisce il contatto
    data_contatto TEXT NOT NULL,
    esito TEXT NOT NULL,             -- contattato | appuntamento | non_interessato | irraggiungibile
    note TEXT
);

-- Lead importati dagli export Tcar; veicolo_id valorizzato quando il telaio
-- corrisponde a un veicolo del nostro parco.
CREATE TABLE IF NOT EXISTS lead_tcar (
    id INTEGER PRIMARY KEY,
    tcar_id INTEGER UNIQUE,
    codice_cm TEXT,
    marca TEXT,
    tipologia TEXT,
    campagna TEXT,
    creazione TEXT,
    scadenza_lead TEXT,
    stato TEXT,
    assegnatario TEXT,
    cognome TEXT,
    nome TEXT,
    email TEXT,
    telefoni TEXT,
    targa TEXT,
    telaio TEXT,
    modello TEXT,
    data_immatricolazione TEXT,
    veicolo_id INTEGER REFERENCES veicoli(id),
    file_origine TEXT,
    importato_at TEXT
);

CREATE TABLE IF NOT EXISTS import_log (
    id INTEGER PRIMARY KEY,
    file TEXT NOT NULL,
    data_import TEXT NOT NULL,
    righe_lette INTEGER,
    veicoli_nuovi INTEGER,
    veicoli_aggiornati INTEGER
);

-- Nomi per cui l'operatore ha deciso che gli omonimi sono persone diverse.
CREATE TABLE IF NOT EXISTS omonimi_ignorati (
    nome TEXT PRIMARY KEY,
    deciso_il TEXT
);

-- Coppie di veicoli che l'operatore ha dichiarato NON essere doppioni.
CREATE TABLE IF NOT EXISTS doppioni_ignorati (
    chiave TEXT PRIMARY KEY,     -- "idminore-idmaggiore"
    deciso_il TEXT
);

-- Gruppi di varianti-nome che l'operatore ha dichiarato essere soggetti diversi.
CREATE TABLE IF NOT EXISTS varianti_ignorate (
    chiave TEXT PRIMARY KEY,     -- nucleo del nome
    deciso_il TEXT
);

-- Code di invio bulk: selezioni dell'operatore per SMS (smscafè) o email (Brevo).
CREATE TABLE IF NOT EXISTS code_invio (
    id INTEGER PRIMARY KEY,
    veicolo_id INTEGER NOT NULL REFERENCES veicoli(id),
    canale TEXT NOT NULL,            -- sms | brevo
    scadenza TEXT,                   -- scadenza revisione a cui si riferisce
    aggiunto_il TEXT NOT NULL,
    inviato_il TEXT                  -- NULL = in coda; data = invio effettuato
);
CREATE INDEX IF NOT EXISTS idx_code_invio ON code_invio(canale, inviato_il, veicolo_id);

CREATE INDEX IF NOT EXISTS idx_veicoli_cliente ON veicoli(cliente_id, attivo);
CREATE INDEX IF NOT EXISTS idx_veicoli_targa ON veicoli(targa);
CREATE INDEX IF NOT EXISTS idx_clienti_nome ON clienti(nome);
CREATE INDEX IF NOT EXISTS idx_contatti_veicolo ON contatti(veicolo_id, data_contatto);
CREATE INDEX IF NOT EXISTS idx_revisioni_veicolo ON revisioni_effettuate(veicolo_id, data_revisione);
CREATE INDEX IF NOT EXISTS idx_lead_veicolo ON lead_tcar(veicolo_id);
"""


def apri_db(percorso: Path, condivisa_tra_thread: bool = False) -> sqlite3.Connection:
    percorso.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(percorso, check_same_thread=not condivisa_tra_thread)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migra(conn)
    return conn


def _migra(conn: sqlite3.Connection) -> None:
    """Adegua database creati con versioni precedenti dello schema."""
    colonne = {r["name"] for r in conn.execute("PRAGMA table_info(veicoli)")}
    if "attivo" not in colonne:
        conn.execute("ALTER TABLE veicoli ADD COLUMN attivo INTEGER NOT NULL DEFAULT 1")
        conn.commit()
    colonne_clienti = {r["name"] for r in conn.execute("PRAGMA table_info(clienti)")}
    if "flotta" not in colonne_clienti:
        # 1 = flotta/azienda con parco veicoli: esclusa da liste SMS e chiamate.
        conn.execute("ALTER TABLE clienti ADD COLUMN flotta INTEGER NOT NULL DEFAULT 0")
        conn.commit()
    colonne = {r["name"] for r in conn.execute("PRAGMA table_info(veicoli)")}
    if "archiviato" not in colonne:
        # 1 = fuori gestione (es. pre-2022 senza dati validabili): escluso da
        # scadenzario, liste e "da recuperare"; resta nello storico cliente.
        conn.execute("ALTER TABLE veicoli ADD COLUMN archiviato INTEGER NOT NULL DEFAULT 0")
        conn.commit()
    colonne_pv = {r["name"] for r in conn.execute("PRAGMA table_info(punti_vendita)")}
    if "escluso_manuale" not in colonne_pv:
        conn.execute("ALTER TABLE punti_vendita ADD COLUMN escluso_manuale INTEGER NOT NULL DEFAULT 0")
        conn.commit()
    # Applica la politica punti vendita (vedi _escluso_di_default) a tutti i codici
    # non ancora decisi a mano: corregge una tantum quelli importati prima che la
    # regola esistesse (es. il 28) e resta innocua sui codici già coerenti.
    da_correggere = [
        r["codice"] for r in conn.execute(
            "SELECT codice, escluso FROM punti_vendita WHERE escluso_manuale = 0"
        )
        if bool(r["escluso"]) != _escluso_di_default(r["codice"])
    ]
    if da_correggere:
        conn.executemany(
            "UPDATE punti_vendita SET escluso = ? WHERE codice = ?",
            [(1 if _escluso_di_default(c) else 0, c) for c in da_correggere],
        )
        conn.commit()
    # telaio era NOT NULL: ricostruzione tabella per ammettere veicoli con sola targa.
    if any(r["name"] == "telaio" and r["notnull"] for r in conn.execute("PRAGMA table_info(veicoli)")):
        campi = ("id, telaio, targa, marca, modello, versione, serie, punto_vendita, cliente_id, "
                 "data_immatricolazione, fonte_data, data_ordine, documento_acquisto, listino, "
                 "file_origine, attivo")
        conn.executescript(f"""
            ALTER TABLE veicoli RENAME TO veicoli_vecchia;
            CREATE TABLE veicoli (
                id INTEGER PRIMARY KEY,
                telaio TEXT UNIQUE,
                targa TEXT,
                marca TEXT,
                modello TEXT,
                versione TEXT,
                serie TEXT,
                punto_vendita TEXT,
                cliente_id INTEGER NOT NULL REFERENCES clienti(id),
                data_immatricolazione TEXT,
                fonte_data TEXT,
                data_ordine TEXT,
                documento_acquisto TEXT,
                listino TEXT,
                file_origine TEXT,
                attivo INTEGER NOT NULL DEFAULT 1
            );
            INSERT INTO veicoli ({campi}) SELECT {campi} FROM veicoli_vecchia;
            DROP TABLE veicoli_vecchia;
        """)
        conn.commit()
    _migra_importazione(conn)
    _migra_sms_scelta(conn)
    _migra_punti_vendita(conn)
    _correggi_mesi_report(conn)


def _migra_sms_scelta(conn: sqlite3.Connection) -> None:
    """veicoli.sms_scelta: scelta dell'operatore sugli SMS per i clienti con più
    veicoli (NULL = automatico, 1 = sì, 0 = no). Idempotente e non distruttiva."""
    colonne = {r["name"] for r in conn.execute("PRAGMA table_info(veicoli)")}
    if "sms_scelta" not in colonne:
        conn.execute("ALTER TABLE veicoli ADD COLUMN sms_scelta INTEGER")
        conn.commit()


def norm_pv(codice) -> str:
    """Codice punto vendita confrontabile: senza spazi, senza zeri iniziali in
    eccesso, a due cifre ("6", " 06", "006" -> "06"). I codici non numerici
    restano com'erano (senza spazi); il vuoto resta vuoto."""
    c = str(codice if codice is not None else "").strip()
    if c.isdigit():
        return c.lstrip("0").zfill(2)
    return c


def _assicura_punti_vendita(conn: sqlite3.Connection) -> int:
    """Crea la riga in punti_vendita per ogni codice usato da un veicolo e non
    ancora censito, con la politica di default (_escluso_di_default): un codice
    sconosciuto non deve passare inosservato come "incluso" per errore.
    I veicoli senza codice (registro immatricolazioni) non c'entrano."""
    mancanti = [r[0] for r in conn.execute(
        """SELECT DISTINCT v.punto_vendita FROM veicoli v
           WHERE IFNULL(v.punto_vendita, '') != ''
             AND NOT EXISTS (SELECT 1 FROM punti_vendita p WHERE p.codice = v.punto_vendita)""")]
    for codice in mancanti:
        conn.execute("INSERT OR IGNORE INTO punti_vendita (codice, descrizione, escluso) VALUES (?, '', ?)",
                     (codice, 1 if _escluso_di_default(codice) else 0))
    return len(mancanti)


def _migra_punti_vendita(conn: sqlite3.Connection) -> None:
    """Normalizza i codici punto vendita dei veicoli ("6" -> "06": il report C.C.F.
    li scriveva grezzi mentre punti_vendita usa due cifre) e censisce i codici
    sconosciuti. Idempotente: a regime non tocca niente."""
    cambiati = 0
    for r in conn.execute(
        "SELECT DISTINCT punto_vendita AS pv FROM veicoli WHERE punto_vendita IS NOT NULL"
    ).fetchall():
        nuovo = norm_pv(r["pv"])
        if nuovo != r["pv"]:
            conn.execute("UPDATE veicoli SET punto_vendita = ? WHERE punto_vendita = ?", (nuovo, r["pv"]))
            cambiati += 1
    creati = _assicura_punti_vendita(conn)
    if cambiati or creati:
        conn.commit()


def _migra_importazione(conn: sqlite3.Connection) -> None:
    """Data/file dell'ultimo import su veicoli e clienti + chiave per riconoscere
    le grafie diverse dello stesso nome."""
    colonne = {r["name"] for r in conn.execute("PRAGMA table_info(veicoli)")}
    if "importato_at" not in colonne:
        conn.execute("ALTER TABLE veicoli ADD COLUMN importato_at TEXT")
        conn.execute("ALTER TABLE veicoli ADD COLUMN ultimo_file TEXT")
        # Storico: l'ultimo import noto è quello del file di origine.
        conn.execute("""UPDATE veicoli SET
            importato_at = (SELECT MAX(data_import) FROM import_log WHERE file = veicoli.file_origine),
            ultimo_file = file_origine
            WHERE file_origine IS NOT NULL AND file_origine != 'inserimento manuale'""")
        conn.commit()
    colonne = {r["name"] for r in conn.execute("PRAGMA table_info(veicoli)")}
    if "prop_fonte" not in colonne:
        # Da dove arriva l'intestatario attuale: usato > manuale > altro (vedi RANGO_FONTE).
        conn.execute("ALTER TABLE veicoli ADD COLUMN prop_fonte TEXT")
        conn.execute("ALTER TABLE veicoli ADD COLUMN prop_data TEXT")
        conn.executemany(
            "UPDATE veicoli SET prop_fonte = ?, prop_data = ? WHERE id = ?",
            [(fonte_proprieta(r["ultimo_file"] or r["file_origine"]),
              data_dato(r["ultimo_file"] or r["file_origine"], r["data_ordine"]), r["id"])
             for r in conn.execute("SELECT id, file_origine, ultimo_file, data_ordine FROM veicoli")])
        conn.commit()
    colonne_clienti = {r["name"] for r in conn.execute("PRAGMA table_info(clienti)")}
    if "importato_at" not in colonne_clienti:
        conn.execute("ALTER TABLE clienti ADD COLUMN importato_at TEXT")
        conn.execute("""UPDATE clienti SET importato_at =
            (SELECT MAX(importato_at) FROM veicoli WHERE cliente_id = clienti.id)""")
        conn.commit()
    if "chiave_nome" not in colonne_clienti:
        conn.execute("ALTER TABLE clienti ADD COLUMN chiave_nome TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_clienti_chiave ON clienti(chiave_nome)")
        conn.commit()
    mancanti = conn.execute("SELECT id, nome FROM clienti WHERE chiave_nome IS NULL").fetchall()
    if mancanti:
        conn.executemany("UPDATE clienti SET chiave_nome = ? WHERE id = ?",
                         [(chiave_nome(r["nome"]), r["id"]) for r in mancanti])
        conn.commit()


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _escluso_di_default(codice: str) -> bool:
    """Politica punti vendita (decisione utente, 09/2026): sono "nostri" solo i
    codici 01-23, tranne il 06 (Castiglione). Tutto il resto — rivenditori/
    officine terze non del gruppo, es. 28, 35 Ceriani, 48 Livio Car Racing,
    61 Senese Saltrio, 82 Rivabene — è escluso di default da scadenzario,
    liste e invii. Resta modificabile a mano dalla scheda Punti vendita
    (la scelta manuale non viene più toccata, vedi escluso_manuale)."""
    try:
        n = int(codice)
    except (TypeError, ValueError):
        return False
    return not (1 <= n <= 23 and n != 6)


def _foto_scadenze(conn: sqlite3.Connection) -> dict[int, tuple]:
    """(immatricolazione, ultima revisione, scadenza) di ogni veicolo attivo."""
    oggi = date.today()
    foto = {}
    for r in conn.execute(
        """SELECT v.id, v.data_immatricolazione AS imm,
                  (SELECT MAX(data_revisione) FROM revisioni_effettuate x WHERE x.veicolo_id = v.id) AS ult
           FROM veicoli v WHERE v.attivo = 1"""
    ):
        imm = date.fromisoformat(r["imm"]) if r["imm"] else None
        ult = date.fromisoformat(r["ult"]) if r["ult"] else None
        scad = prossima_scadenza(imm, ult, oggi)
        foto[r["id"]] = (r["imm"], r["ult"], scad.isoformat() if scad else "")
    return foto


def _riallinea_contatti(conn: sqlite3.Connection, prima: dict[int, tuple]) -> int:
    """Sposta i contatti sulla nuova scadenza dei veicoli la cui data di
    immatricolazione è stata corretta (stessa ultima revisione)."""
    dopo = _foto_scadenze(conn)
    spostati = 0
    for vid, (imm0, ult0, scad0) in prima.items():
        if vid not in dopo:
            continue
        imm1, ult1, scad1 = dopo[vid]
        if scad0 and scad1 and scad0 != scad1 and imm0 != imm1 and ult0 == ult1:
            spostati += conn.execute(
                "UPDATE contatti SET scadenza = ? WHERE veicolo_id = ? AND scadenza = ?",
                (scad1, vid, scad0),
            ).rowcount
    if spostati:
        conn.commit()
    return spostati


def conserva_contatti(importa):
    """Gli esiti dei contatti sono legati alla scadenza. Se un import CORREGGE
    la data di immatricolazione (stessa ultima revisione) la scadenza si sposta
    ma è lo stesso ciclo: i contatti già registrati seguono la nuova scadenza,
    altrimenti i clienti già chiamati tornano "da contattare"."""
    @functools.wraps(importa)
    def wrapper(conn, *args, **kwargs):
        prima = _foto_scadenze(conn)
        esito = importa(conn, *args, **kwargs)
        spostati = _riallinea_contatti(conn, prima)
        if isinstance(esito, dict):
            esito["contatti_riallineati"] = spostati
        return esito
    return wrapper


def _correggi_mesi_report(conn: sqlite3.Connection) -> None:
    """Le date "presunte" dal nome del file: i file che coprono più mesi
    (es. Ottobre_Dicembre) valevano il mese FINALE per tutti i veicoli. Se un
    file di un solo mese ha poi elencato lo stesso veicolo (stesso telaio), il
    mese giusto è quello del file singolo: la data si corregge e i contatti
    già registrati seguono la nuova scadenza."""
    righe = conn.execute(
        "SELECT id, file_origine, data_immatricolazione AS imm FROM veicoli WHERE fonte_data = 'mese_report'"
    ).fetchall()
    da_correggere = []
    for r in righe:
        nome = (r["file_origine"] or "").rsplit(".", 1)[0]
        mesi = mesi_nel_nome(nome)
        if mesi and not e_intervallo(nome) and mesi[0].isoformat() != r["imm"]:
            da_correggere.append((mesi[0].isoformat(), r["id"]))
    intervalli = [
        (r["id"],) for r in righe
        if e_intervallo((r["file_origine"] or "").rsplit(".", 1)[0])
    ]
    if not da_correggere and not intervalli:
        return
    prima = _foto_scadenze(conn)
    conn.executemany("UPDATE veicoli SET data_immatricolazione = ? WHERE id = ?", da_correggere)
    conn.executemany("UPDATE veicoli SET fonte_data = 'mese_intervallo' WHERE id = ?", intervalli)
    conn.commit()
    _riallinea_contatti(conn, prima)


@conserva_contatti
def importa_righe(conn: sqlite3.Connection, righe: list[RigaVeicolo], file_origine: str,
                  punti_vendita: dict[str, str] | None = None) -> dict:
    """Inserisce/aggiorna clienti e veicoli. Il telaio è la chiave dei veicoli."""
    for codice, descrizione in (punti_vendita or {}).items():
        codice = norm_pv(codice)
        if not codice:
            continue
        conn.execute(
            """INSERT INTO punti_vendita (codice, descrizione, escluso) VALUES (?, ?, ?)
               ON CONFLICT(codice) DO UPDATE SET descrizione = excluded.descrizione
               WHERE excluded.descrizione != ''""",
            (codice, descrizione, 1 if _escluso_di_default(codice) else 0),
        )
    nuovi = aggiornati = 0
    trasferiti: list[dict] = []
    non_spostati: list[dict] = []
    toccati: set[int] = set()
    adesso = datetime.now().isoformat(timespec="seconds")
    for r in righe:
        cliente_id = _trova_o_crea_cliente(conn, r.ragione_sociale, r.telefono or None, None)
        pv = norm_pv(r.punto_vendita)   # "6" e "06" sono lo stesso punto vendita

        esistente = conn.execute(
            "SELECT * FROM veicoli WHERE telaio = ?", (r.telaio,)
        ).fetchone()
        if esistente:
            _passa_di_proprietario(conn, esistente, cliente_id, trasferiti, file_origine,
                                   data_dato(file_origine, _iso(r.data_ordine)), non_spostati)
            toccati.add(esistente["id"])
            conn.execute(
                """UPDATE veicoli SET marca=?, modello=?, versione=?, serie=?, punto_vendita=?,
                   data_ordine=?, documento_acquisto=?, listino=?, file_origine=?
                   WHERE id=?""",
                (r.marca, r.modello, r.versione, r.serie, pv,
                 _iso(r.data_ordine), r.documento_acquisto, r.listino,
                 file_origine, esistente["id"]),
            )
            # La data di immatricolazione si aggiorna solo se la fonte nuova è
            # più affidabile di quella già registrata (mai degradare).
            if r.data_riferimento and PRIORITA_FONTE.get(r.fonte_data, -1) > PRIORITA_FONTE.get(esistente["fonte_data"] or "sconosciuta", -1):
                conn.execute(
                    "UPDATE veicoli SET data_immatricolazione = ?, fonte_data = ? WHERE id = ?",
                    (_iso(r.data_riferimento), r.fonte_data, esistente["id"]),
                )
            aggiornati += 1
        else:
            nuovo_id = conn.execute(
                """INSERT INTO veicoli (telaio, marca, modello, versione, serie, punto_vendita,
                   cliente_id, data_immatricolazione, fonte_data, data_ordine,
                   documento_acquisto, listino, file_origine)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (r.telaio, r.marca, r.modello, r.versione, r.serie, pv,
                 cliente_id, _iso(r.data_riferimento), r.fonte_data, _iso(r.data_ordine),
                 r.documento_acquisto, r.listino, file_origine),
            ).lastrowid
            toccati.add(nuovo_id)
            _imposta_proprieta(conn, nuovo_id, fonte_proprieta(file_origine),
                               data_dato(file_origine, _iso(r.data_ordine)))
            nuovi += 1

    _timbra_import(conn, toccati, file_origine, adesso)
    # un codice punto vendita mai visto nasce con la politica di default
    # (es. un 28 o un 35 risultano subito esclusi, non "inclusi per sbaglio")
    _assicura_punti_vendita(conn)

    conn.execute(
        "INSERT INTO import_log (file, data_import, righe_lette, veicoli_nuovi, veicoli_aggiornati) VALUES (?, ?, ?, ?, ?)",
        (file_origine, adesso, len(righe), nuovi, aggiornati),
    )
    conn.commit()
    ripristina_con_dati(conn)
    return {"righe": len(righe), "nuovi": nuovi, "aggiornati": aggiornati,
            "trasferiti": trasferiti, "non_spostati": non_spostati,
            "duplicati_uniti": unisci_veicoli_duplicati(conn, adesso)}


# Affidabilità delle fonti della data di immatricolazione: una fonte più
# affidabile non viene mai sovrascritta da una meno affidabile.
# Il registro immatricolazioni del collega è la FONTE UFFICIALE (decisione
# utente 17/07/2026): vince su tutto tranne le correzioni manuali.
PRIORITA_FONTE = {"manuale": 4, "immatricolazioni": 3, "tcar": 2, "storico": 1,
                  "data_garanzia": 1, "mese_report": 0, "mese_intervallo": -0.5, "stimata": 0, "sconosciuta": -1}

# Corrispondenza tra i nomi marca dei file immatricolazioni e i codici WinDrakkar.
MARCHE_EQUIVALENTI = {"RENAULT": {"RE", "R1", "RENAULT"}, "DACIA": {"DC", "DACIA"}}

# Feedback storici di Cristina che indicano che il cliente non possiede più l'auto.
FEEDBACK_DISMESSA = ("VENDUTA", "AUTO VENDUTA", "DEMOLITA", "RUBATA")


def chiave_nome(nome: str) -> str:
    """Chiave per riconoscere lo stesso nome scritto in modi diversi: lettere e
    cifre ordinate, senza spazi né punteggiatura ("ROSSI MARIO" = "MARIO ROSSI",
    "GIAN LUCA" = "GIANLUCA"). Serve a trovare i candidati; la conferma
    automatica passa da stessa_persona()."""
    import re as re_mod
    return "".join(sorted(re_mod.sub(r"[^A-Z0-9]", "", (nome or "").upper())))


def stessa_persona(a: str, b: str) -> bool:
    """Vero se i due nomi differiscono solo per ordine delle parole, spazi o
    punteggiatura. Niente confronti approssimati: quelli li decide l'operatore."""
    import re as re_mod
    def token(n):
        return re_mod.sub(r"[^A-Z0-9 ]", " ", (n or "").upper()).split()
    ta, tb = token(a), token(b)
    return "".join(ta) == "".join(tb) or sorted(ta) == sorted(tb)


def _timbra_import(conn: sqlite3.Connection, veicolo_ids, file_origine: str, adesso: str) -> None:
    """Segna data e file dell'ultimo import sui veicoli toccati e sui loro clienti."""
    ids = list(veicolo_ids)
    for i in range(0, len(ids), 500):
        blocco = ids[i:i + 500]
        segnaposto = ",".join("?" * len(blocco))
        conn.execute(f"UPDATE veicoli SET importato_at = ?, ultimo_file = ? WHERE id IN ({segnaposto})",
                     (adesso, file_origine, *blocco))
        conn.execute(f"""UPDATE clienti SET importato_at = ?
                         WHERE id IN (SELECT cliente_id FROM veicoli WHERE id IN ({segnaposto}))""",
                     (adesso, *blocco))


def _trova_o_crea_cliente(conn: sqlite3.Connection, nome: str, telefono: str | None, email: str | None) -> int:
    """Dedup clienti: prima (nome, telefono), poi nome esatto con match unico,
    poi stesso nome scritto diversamente (ordine, spazi, punteggiatura)."""
    if telefono:
        row = conn.execute(
            "SELECT id FROM clienti WHERE nome = ? AND telefono = ?", (nome, telefono)
        ).fetchone()
        if row:
            return row["id"]
    omonimi = conn.execute("SELECT * FROM clienti WHERE nome = ?", (nome,)).fetchall()
    if len(omonimi) == 1:
        c = omonimi[0]
        if telefono and not c["telefono"]:
            conn.execute("UPDATE clienti SET telefono = ? WHERE id = ?", (telefono, c["id"]))
        if email and not c["email"]:
            conn.execute("UPDATE clienti SET email = ? WHERE id = ?", (email, c["id"]))
        return c["id"]
    if len(omonimi) > 1 and telefono:
        for c in omonimi:
            if c["telefono"] == telefono:
                return c["id"]
    if omonimi and not telefono:
        return omonimi[0]["id"]
    if not omonimi:
        # Stessa persona con grafia diversa: riusa la scheda se è un solo candidato
        # e il telefono non la contraddice.
        varianti = [c for c in conn.execute("SELECT * FROM clienti WHERE chiave_nome = ?", (chiave_nome(nome),))
                    if stessa_persona(c["nome"], nome)
                    and not (telefono and c["telefono"] and c["telefono"] != telefono)]
        if len(varianti) == 1:
            c = varianti[0]
            if telefono and not c["telefono"]:
                conn.execute("UPDATE clienti SET telefono = ? WHERE id = ?", (telefono, c["id"]))
            if email and not c["email"]:
                conn.execute("UPDATE clienti SET email = ? WHERE id = ?", (email, c["id"]))
            return c["id"]
    return conn.execute(
        "INSERT INTO clienti (nome, telefono, email, chiave_nome) VALUES (?, ?, ?, ?)",
        (nome, telefono, email, chiave_nome(nome)),
    ).lastrowid


RANGO_FONTE = {"altro": 1, "manuale": 2, "usato": 3}


def fonte_proprieta(file: str | None) -> str:
    """Peso della fonte che stabilisce l'intestatario, a parità di data del dato:
    il file usato è l'aggiornamento finale dei proprietari, poi viene
    l'assegnazione manuale dell'operatore, poi tutti gli altri file."""
    nome = (file or "").upper()
    if nome == "INSERIMENTO MANUALE":
        return "manuale"
    return "usato" if "USATO" in nome else "altro"


def _rango(fonte: str | None, data: str | None) -> tuple:
    """Chi è il proprietario più recente? Prima la DATA del dato (data vuota =
    la più bassa: un file senza data non toglie mai il veicolo a chi ha una data),
    poi il peso della fonte (usato > manuale > altro). Così un file vecchio
    importato dopo uno nuovo non riporta indietro l'intestatario."""
    return (data or "", RANGO_FONTE.get(fonte or "altro", 1))


def _imposta_proprieta(conn: sqlite3.Connection, veicolo_id: int, fonte: str, data: str) -> None:
    conn.execute("UPDATE veicoli SET prop_fonte = ?, prop_data = ? WHERE id = ?", (fonte, data, veicolo_id))


def _passa_di_proprietario(conn: sqlite3.Connection, veicolo, cliente_id: int, trasferiti: list,
                           file_origine: str = "", data_fonte: str = "", non_spostati: list | None = None) -> bool:
    """Il file indica un cliente: se è diverso dall'intestatario attuale il veicolo
    (la scheda, con la sua storia di revisioni e contatti) passa al nuovo cliente,
    ma solo se il dato non è più vecchio di quello che aveva stabilito
    l'intestatario (vedi _rango: prima la data, poi usato > manuale > altro). Il
    vecchio proprietario perde il veicolo; il passaggio resta in passaggi_proprieta.
    Ritorna True se dopo la chiamata l'intestatario coincide con il cliente del file."""
    fonte = fonte_proprieta(file_origine)
    nuovo_rango = _rango(fonte, data_fonte)
    attuale = _rango(veicolo["prop_fonte"], veicolo["prop_data"])
    if veicolo["cliente_id"] == cliente_id:
        if nuovo_rango >= attuale:
            _imposta_proprieta(conn, veicolo["id"], fonte, data_fonte)
        return True
    vecchio = conn.execute("SELECT nome FROM clienti WHERE id = ?", (veicolo["cliente_id"],)).fetchone()
    nuovo = conn.execute("SELECT nome FROM clienti WHERE id = ?", (cliente_id,)).fetchone()
    voce = {"veicolo_id": veicolo["id"], "targa": veicolo["targa"] or veicolo["telaio"] or "",
            "da": vecchio["nome"] if vecchio else "", "a": nuovo["nome"] if nuovo else ""}
    if nuovo_rango < attuale:
        if non_spostati is not None:
            if attuale[0] > nuovo_rango[0]:
                motivo = "dato più recente già presente"
            else:
                motivo = "assegnato a mano" if veicolo["prop_fonte"] == "manuale" else (
                    "da file usato" if veicolo["prop_fonte"] == "usato" else "dato più recente già presente")
            non_spostati.append({**voce, "motivo": motivo})
        return False
    # La scelta SMS (più veicoli per cliente) apparteneva al vecchio proprietario.
    conn.execute("UPDATE veicoli SET cliente_id = ?, attivo = 1, prop_fonte = ?, prop_data = ?, sms_scelta = NULL WHERE id = ?",
                 (cliente_id, fonte, data_fonte, veicolo["id"]))
    conn.execute(
        "INSERT INTO passaggi_proprieta (veicolo_id, da_cliente_id, a_cliente_id, data, fonte) VALUES (?, ?, ?, ?, ?)",
        (veicolo["id"], veicolo["cliente_id"], cliente_id,
         datetime.now().isoformat(timespec="seconds"), file_origine))
    trasferiti.append(voce)
    return True


class _IndiceVeicoli:
    """Ricerca dei veicoli per targa/telaio NORMALIZZATI (maiuscolo, senza spazi,
    trattini o punti), costruita una volta per import: evita una scansione della
    tabella a ogni riga e tiene aggiornati i veicoli creati o completati durante
    l'import stesso."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._per_targa: dict[str, list[int]] = {}
        self._per_telaio: dict[str, int] = {}
        for r in conn.execute("SELECT id, targa, telaio FROM veicoli ORDER BY id"):
            self.registra(r["id"], r["targa"], r["telaio"])

    def registra(self, veicolo_id: int, targa: str | None, telaio: str | None) -> None:
        t, v = _norm_id(targa), _norm_id(telaio)
        if t:
            ids = self._per_targa.setdefault(t, [])
            if veicolo_id not in ids:
                ids.append(veicolo_id)
        if v:
            self._per_telaio.setdefault(v, veicolo_id)

    def _riga(self, veicolo_id: int):
        return self.conn.execute("SELECT * FROM veicoli WHERE id = ?", (veicolo_id,)).fetchone()

    def per_telaio(self, telaio: str | None):
        vid = self._per_telaio.get(_norm_id(telaio))
        return self._riga(vid) if vid else None

    def per_targa(self, targa: str | None, telaio_riga: str | None = None):
        """Primo veicolo con quella targa. Se `telaio_riga` è indicato, si accetta
        solo una scheda senza telaio o con lo stesso telaio: due telai diversi
        sono due veicoli diversi anche se la targa coincide."""
        for vid in self._per_targa.get(_norm_id(targa), []):
            v = self._riga(vid)
            if v is None:
                continue
            if telaio_riga is None or not telaio_riga or not v["telaio"] \
                    or _norm_id(v["telaio"]) == _norm_id(telaio_riga):
                return v
        return None


@conserva_contatti
def importa_storico(conn: sqlite3.Connection, righe, file_origine: str) -> dict:
    """Importa le righe del parser storico con dedup su telaio/targa/cliente."""
    nuovi = aggiornati = revisioni = feedbacks = dismessi = 0
    trasferiti: list[dict] = []
    non_spostati: list[dict] = []
    toccati: set[int] = set()
    data_file = data_dato(file_origine)
    fonte_file = fonte_proprieta(file_origine)
    adesso = datetime.now().isoformat(timespec="seconds")
    indice = _IndiceVeicoli(conn)
    for r in righe:
        cliente_id = _trova_o_crea_cliente(conn, r.cliente, r.telefoni[0] if r.telefoni else None, r.email or None)

        # targa e telaio si cercano normalizzati (spazi, trattini, minuscole)
        veicolo = indice.per_telaio(r.telaio) if r.telaio else None
        if veicolo is None and r.targa:
            veicolo = indice.per_targa(r.targa, r.telaio)

        if veicolo is None:
            veicolo_id = conn.execute(
                """INSERT INTO veicoli (telaio, targa, marca, modello, cliente_id,
                   data_immatricolazione, fonte_data, file_origine)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (r.telaio or None, r.targa or None, r.marca, r.modello, cliente_id,
                 _iso(r.data_immatricolazione), "storico" if r.data_immatricolazione else "sconosciuta",
                 file_origine),
            ).lastrowid
            _imposta_proprieta(conn, veicolo_id, fonte_file, data_file)
            indice.registra(veicolo_id, r.targa, r.telaio)
            nuovi += 1
        else:
            veicolo_id = veicolo["id"]
            _passa_di_proprietario(conn, veicolo, cliente_id, trasferiti, file_origine, data_file, non_spostati)
            modifiche = {}
            if r.targa and not veicolo["targa"]:
                modifiche["targa"] = r.targa
            if r.telaio and not veicolo["telaio"]:
                modifiche["telaio"] = r.telaio
            if r.marca and not veicolo["marca"]:
                modifiche["marca"] = r.marca
            if r.modello and not veicolo["modello"]:
                modifiche["modello"] = r.modello
            if r.data_immatricolazione and PRIORITA_FONTE.get("storico", 0) > PRIORITA_FONTE.get(veicolo["fonte_data"] or "sconosciuta", -1):
                modifiche["data_immatricolazione"] = r.data_immatricolazione.isoformat()
                modifiche["fonte_data"] = "storico"
            if modifiche:
                assegnazioni = ", ".join(f"{k} = ?" for k in modifiche)
                conn.execute(f"UPDATE veicoli SET {assegnazioni} WHERE id = ?",
                             (*modifiche.values(), veicolo_id))
                indice.registra(veicolo_id, modifiche.get("targa"), modifiche.get("telaio"))
            aggiornati += 1

        toccati.add(veicolo_id)
        ultima_rev, fonte_rev = r.ultima_revisione, "storico"
        if not ultima_rev and r.scadenza_dichiarata:
            # La scadenza dichiarata da Cristina implica: ultima revisione = scadenza - 2 anni
            # (fine mese). Così la prossima scadenza calcolata coincide con quella dichiarata.
            s = r.scadenza_dichiarata
            ultima_rev = date(s.year - 2, s.month, calendar.monthrange(s.year - 2, s.month)[1])
            fonte_rev = "storico-scadenza"
        if ultima_rev:
            gia = conn.execute(
                "SELECT 1 FROM revisioni_effettuate WHERE veicolo_id = ? AND data_revisione = ?",
                (veicolo_id, ultima_rev.isoformat()),
            ).fetchone()
            if not gia:
                conn.execute(
                    "INSERT INTO revisioni_effettuate (veicolo_id, data_revisione, fonte) VALUES (?, ?, ?)",
                    (veicolo_id, ultima_rev.isoformat(), fonte_rev),
                )
                revisioni += 1

        if r.feedback:
            nota = f"{r.note} [import {file_origine}/{r.foglio}]".strip()
            gia = conn.execute(
                "SELECT 1 FROM contatti WHERE veicolo_id = ? AND esito = ? AND note = ?",
                (veicolo_id, r.feedback, nota),
            ).fetchone()
            if not gia:
                conn.execute(
                    "INSERT INTO contatti (veicolo_id, scadenza, data_contatto, esito, note) VALUES (?, '', ?, ?, ?)",
                    (veicolo_id, adesso, r.feedback, nota),
                )
                feedbacks += 1
            if r.feedback in FEEDBACK_DISMESSA:
                conn.execute("UPDATE veicoli SET attivo = 0 WHERE id = ?", (veicolo_id,))
                dismessi += 1

    _timbra_import(conn, toccati, file_origine, adesso)
    ripristina_con_dati(conn)
    conn.execute(
        "INSERT INTO import_log (file, data_import, righe_lette, veicoli_nuovi, veicoli_aggiornati) VALUES (?, ?, ?, ?, ?)",
        (file_origine, adesso, len(righe), nuovi, aggiornati),
    )
    conn.commit()
    return {"righe": len(righe), "nuovi": nuovi, "aggiornati": aggiornati,
            "revisioni": revisioni, "feedback": feedbacks, "dismessi": dismessi,
            "trasferiti": trasferiti, "non_spostati": non_spostati,
            "duplicati_uniti": unisci_veicoli_duplicati(conn, adesso)}


def importa_dekra(conn: sqlite3.Connection, righe, file_origine: str) -> dict:
    """Importa i passaggi in linea revisione dal PDF del portale Dekra.

    Ogni riga viene salvata in revisioni_dekra (dedup su targa+data+operazione)
    e agganciata al parco per telaio o targa; gli esiti REGOLARE alimentano
    revisioni_effettuate (fonte 'dekra': date reali, migliorano lo scadenzario).
    """
    adesso = datetime.now().isoformat(timespec="seconds")
    nuove = doppie = match = targhe_aggiunte = telai_aggiunti = 0
    for r in righe:
        if not r.data_revisione:
            continue
        veicolo = None
        if r.telaio:
            veicolo = conn.execute("SELECT * FROM veicoli WHERE telaio = ?", (r.telaio,)).fetchone()
        if veicolo is None and r.targa:
            veicolo = conn.execute(
                "SELECT * FROM veicoli WHERE targa = ? AND (telaio IS NULL OR telaio = '')",
                (r.targa,),
            ).fetchone()
        veicolo_id = veicolo["id"] if veicolo else None
        if veicolo:
            match += 1
            if r.targa and not veicolo["targa"]:
                conn.execute("UPDATE veicoli SET targa = ? WHERE id = ?", (r.targa, veicolo_id))
                targhe_aggiunte += 1
            if r.telaio and not veicolo["telaio"]:
                conn.execute("UPDATE veicoli SET telaio = ? WHERE id = ?", (r.telaio, veicolo_id))
                telai_aggiunti += 1

        gia = conn.execute(
            "SELECT id, veicolo_id FROM revisioni_dekra WHERE targa = ? AND data_revisione = ? AND tipo_operazione = ?",
            (r.targa, r.data_revisione.isoformat(), r.tipo_operazione),
        ).fetchone()
        if gia:
            doppie += 1
            if veicolo_id and not gia["veicolo_id"]:
                conn.execute("UPDATE revisioni_dekra SET veicolo_id = ? WHERE id = ?",
                             (veicolo_id, gia["id"]))
        else:
            conn.execute(
                """INSERT INTO revisioni_dekra (targa, telaio, categoria, tipo_operazione, esito,
                   data_prenotazione, data_revisione, codice_pratica, veicolo_id, file_origine, importato_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (r.targa, r.telaio or None, r.categoria, r.tipo_operazione, r.esito,
                 _iso(r.data_prenotazione), r.data_revisione.isoformat(), r.codice_pratica,
                 veicolo_id, file_origine, adesso),
            )
            nuove += 1

    revisioni = riagganciate = 0
    riagganciate = riaggancia_dekra(conn)
    # Sincronizza le revisioni REGOLARI agganciate in revisioni_effettuate (idempotente).
    revisioni = conn.execute(
        """INSERT INTO revisioni_effettuate (veicolo_id, data_revisione, fonte)
           SELECT d.veicolo_id, d.data_revisione, 'dekra' FROM revisioni_dekra d
           WHERE d.veicolo_id IS NOT NULL AND d.tipo_operazione = 'REV'
             AND d.esito LIKE 'REGOLARE%'
             AND NOT EXISTS (SELECT 1 FROM revisioni_effettuate r
                             WHERE r.veicolo_id = d.veicolo_id
                               AND r.data_revisione = d.data_revisione)""",
    ).rowcount

    ripristinati = ripristina_con_dati(conn)

    conn.execute(
        "INSERT INTO import_log (file, data_import, righe_lette, veicoli_nuovi, veicoli_aggiornati) VALUES (?, ?, ?, 0, ?)",
        (file_origine, adesso, len(righe), match),
    )
    conn.commit()
    non_agganciate = conn.execute(
        "SELECT COUNT(*) AS n FROM revisioni_dekra WHERE veicolo_id IS NULL").fetchone()["n"]
    abituali = conn.execute(
        """SELECT COUNT(*) AS n FROM (SELECT targa FROM revisioni_dekra
           WHERE tipo_operazione = 'REV' GROUP BY targa HAVING COUNT(*) >= 2)""").fetchone()["n"]
    return {"righe": len(righe), "nuove": nuove, "doppie": doppie, "match": match,
            "revisioni": revisioni, "riagganciate": riagganciate,
            "targhe_aggiunte": targhe_aggiunte, "telai_aggiunti": telai_aggiunti,
            "non_agganciate": non_agganciate, "abituali": abituali,
            "ripristinati": ripristinati, "duplicati_uniti": unisci_veicoli_duplicati(conn)}


def riaggancia_dekra(conn: sqlite3.Connection) -> int:
    """Riprova ad agganciare al parco i passaggi Dekra rimasti orfani
    (il veicolo può comparire con un import successivo)."""
    n = 0
    for d in conn.execute("SELECT * FROM revisioni_dekra WHERE veicolo_id IS NULL").fetchall():
        veicolo = None
        if d["telaio"]:
            veicolo = conn.execute("SELECT id FROM veicoli WHERE telaio = ?", (d["telaio"],)).fetchone()
        if veicolo is None and d["targa"]:
            veicolo = conn.execute(
                "SELECT id FROM veicoli WHERE targa = ? AND (telaio IS NULL OR telaio = '')",
                (d["targa"],),
            ).fetchone()
        if veicolo:
            conn.execute("UPDATE revisioni_dekra SET veicolo_id = ? WHERE id = ?",
                         (veicolo["id"], d["id"]))
            n += 1
    return n


CUTOFF_ARCHIVIO = "2022-01-01"


def ripristina_con_dati(conn: sqlite3.Connection) -> int:
    """Riporta in gestione i veicoli archiviati per mancanza di dati che nel
    frattempo hanno ottenuto una data validabile (es. revisione reale da Dekra):
    ogni import deve colmare i dati mancanti, non lasciarli fuori gestione."""
    n = conn.execute(
        """UPDATE veicoli SET archiviato = 0
           WHERE attivo = 1 AND IFNULL(archiviato, 0) = 1
             AND (data_immatricolazione >= ?
                  OR EXISTS (SELECT 1 FROM revisioni_effettuate r WHERE r.veicolo_id = veicoli.id))""",
        (CUTOFF_ARCHIVIO,),
    ).rowcount
    conn.commit()
    return n


def veicoli_dati_mancanti(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Veicoli attivi fuori gestione perché senza data immatricolazione né
    revisione nota: con una telefonata si recupera la data e rientrano in
    scadenzario (pulsante "Revisione fatta")."""
    return conn.execute(
        """SELECT v.id AS veicolo_id, v.cliente_id, v.targa, v.telaio, v.marca, v.modello,
                  v.file_origine, c.nome AS cliente, c.telefono
           FROM veicoli v JOIN clienti c ON c.id = v.cliente_id
           LEFT JOIN punti_vendita pv ON pv.codice = v.punto_vendita
           WHERE v.attivo = 1 AND IFNULL(v.archiviato, 0) = 1
             AND v.data_immatricolazione IS NULL
             AND NOT EXISTS (SELECT 1 FROM revisioni_effettuate r WHERE r.veicolo_id = v.id)
             AND IFNULL(pv.escluso, 0) = 0 AND IFNULL(c.flotta, 0) = 0
           ORDER BY c.nome"""
    ).fetchall()


def statistiche_dekra(conn: sqlite3.Connection) -> dict:
    """Numeri per la scheda Statistiche della dashboard: attività della linea
    revisioni (portale Dekra), quota parco nostro vs veicoli esterni,
    fidelizzazione e potenziale di ritorno mese per mese (ultima revisione
    REGOLARE + 2 anni)."""
    tot = conn.execute(
        """SELECT COUNT(*) AS passaggi, COUNT(DISTINCT targa) AS targhe,
                  MIN(data_revisione) AS dal, MAX(data_revisione) AS al,
                  SUM(veicolo_id IS NOT NULL) AS passaggi_nostri,
                  SUM(veicolo_id IS NULL) AS passaggi_esterni,
                  COUNT(DISTINCT CASE WHEN veicolo_id IS NOT NULL THEN targa END) AS targhe_nostre,
                  COUNT(DISTINCT CASE WHEN veicolo_id IS NULL THEN targa END) AS targhe_esterne
           FROM revisioni_dekra WHERE tipo_operazione = 'REV'"""
    ).fetchone()
    if not tot["passaggi"]:
        return {"vuoto": True}

    ritorni = {r["passaggi"]: r["targhe"] for r in conn.execute(
        """SELECT passaggi, COUNT(*) AS targhe FROM
           (SELECT COUNT(*) AS passaggi FROM revisioni_dekra
            WHERE tipo_operazione = 'REV' GROUP BY targa)
           GROUP BY passaggi"""
    )}
    fidelizzate = sum(n for p, n in ritorni.items() if p >= 2)

    mensile = [dict(r) for r in conn.execute(
        """SELECT substr(data_revisione, 1, 7) AS mese,
                  SUM(veicolo_id IS NOT NULL) AS nostri,
                  SUM(veicolo_id IS NULL) AS esterni
           FROM revisioni_dekra WHERE tipo_operazione = 'REV'
           GROUP BY mese ORDER BY mese"""
    )]

    # Potenziale di ritorno: per ogni targa con almeno una revisione REGOLARE,
    # la prossima è dovuta nel mese di (ultima revisione + 2 anni).
    oggi = date.today()
    mese_corrente = f"{oggi.year:04d}-{oggi.month:02d}"
    prossimi = []
    a, m = oggi.year, oggi.month
    for _ in range(12):
        prossimi.append(f"{a:04d}-{m:02d}")
        m += 1
        if m > 12:
            a, m = a + 1, 1
    potenziale = {mese: {"mese": mese, "nostri": 0, "esterni": 0} for mese in prossimi}
    arretrato = {"nostri": 0, "esterni": 0}
    for r in conn.execute(
        """SELECT targa, MAX(data_revisione) AS ultima,
                  MAX(veicolo_id) IS NOT NULL AS nostro
           FROM revisioni_dekra
           WHERE tipo_operazione = 'REV' AND esito LIKE 'REGOLARE%'
           GROUP BY targa"""
    ):
        dovuta = f"{int(r['ultima'][:4]) + 2:04d}-{r['ultima'][5:7]}"
        chi = "nostri" if r["nostro"] else "esterni"
        if dovuta < mese_corrente:
            arretrato[chi] += 1
        elif dovuta in potenziale:
            potenziale[dovuta][chi] += 1

    return {
        "passaggi": tot["passaggi"], "targhe": tot["targhe"],
        "dal": tot["dal"], "al": tot["al"],
        "passaggi_nostri": tot["passaggi_nostri"], "passaggi_esterni": tot["passaggi_esterni"],
        "targhe_nostre": tot["targhe_nostre"], "targhe_esterne": tot["targhe_esterne"],
        "fidelizzate": fidelizzate,
        "ritorni": [{"passaggi": p, "targhe": n} for p, n in sorted(ritorni.items())],
        "mensile": mensile,
        "potenziale": list(potenziale.values()),
        "arretrato": arretrato,
    }


def _lead_e_intestatario(lead, nome_cliente: str | None) -> bool:
    """Il nome del lead (cognome + nome, in qualunque ordine, senza
    punteggiatura) coincide con quello del cliente intestatario?"""
    nome_lead = f"{getattr(lead, 'cognome', '') or ''} {getattr(lead, 'nome', '') or ''}".strip()
    if not nome_lead or not (nome_cliente or "").strip():
        return False
    return stessa_persona(nome_lead, nome_cliente)


def importa_lead_tcar(conn: sqlite3.Connection, leads, file_origine: str) -> dict:
    """Importa i lead Tcar, li aggancia ai veicoli per telaio e arricchisce
    il database (targa, data immatricolazione reale, email)."""
    from .parser_tcar import LeadTcar  # noqa: F401 (documentazione del tipo atteso)

    match = arricchiti = 0
    adesso = datetime.now().isoformat(timespec="seconds")
    for lead in leads:
        veicolo = None
        if lead.telaio:
            veicolo = conn.execute(
                "SELECT v.*, c.email AS cliente_email, c.nome AS cliente_nome FROM veicoli v JOIN clienti c ON c.id = v.cliente_id WHERE v.telaio = ?",
                (lead.telaio,),
            ).fetchone()
        if veicolo:
            match += 1
            modifiche = {}
            if lead.targa and not veicolo["targa"]:
                modifiche["targa"] = lead.targa
            if lead.data_immatricolazione and (
                PRIORITA_FONTE.get("tcar", 0) > PRIORITA_FONTE.get(veicolo["fonte_data"] or "sconosciuta", -1)
            ):
                modifiche["data_immatricolazione"] = lead.data_immatricolazione.isoformat()
                modifiche["fonte_data"] = "tcar"
            if modifiche:
                assegnazioni = ", ".join(f"{k} = ?" for k in modifiche)
                conn.execute(
                    f"UPDATE veicoli SET {assegnazioni} WHERE id = ?",
                    (*modifiche.values(), veicolo["id"]),
                )
                arricchiti += 1
            # L'email del lead è di chi ha compilato il lead: la si scrive sul
            # cliente solo se il nome coincide con l'intestatario attuale. Un lead
            # a nome di un'altra persona (venditore, ex proprietario, parente)
            # non deve finire sull'anagrafica sbagliata; nel dubbio non si scrive.
            if lead.email and not veicolo["cliente_email"] and _lead_e_intestatario(lead, veicolo["cliente_nome"]):
                conn.execute(
                    "UPDATE clienti SET email = ? WHERE id = ?",
                    (lead.email, veicolo["cliente_id"]),
                )

        conn.execute(
            """INSERT INTO lead_tcar (tcar_id, codice_cm, marca, tipologia, campagna, creazione,
               scadenza_lead, stato, assegnatario, cognome, nome, email, telefoni, targa, telaio,
               modello, data_immatricolazione, veicolo_id, file_origine, importato_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(tcar_id) DO UPDATE SET
                 stato = excluded.stato, assegnatario = excluded.assegnatario,
                 scadenza_lead = excluded.scadenza_lead, veicolo_id = excluded.veicolo_id,
                 file_origine = excluded.file_origine, importato_at = excluded.importato_at""",
            (lead.tcar_id, lead.codice_cm, lead.marca, lead.tipologia, lead.campagna,
             _iso(lead.creazione), _iso(lead.scadenza_lead), lead.stato, lead.assegnatario,
             lead.cognome, lead.nome, lead.email, ", ".join(lead.telefoni), lead.targa,
             lead.telaio, lead.modello, _iso(lead.data_immatricolazione),
             veicolo["id"] if veicolo else None, file_origine, adesso),
        )

    conn.execute(
        "INSERT INTO import_log (file, data_import, righe_lette, veicoli_nuovi, veicoli_aggiornati) VALUES (?, ?, ?, ?, ?)",
        (file_origine, adesso, len(leads), 0, arricchiti),
    )
    conn.commit()
    return {"lead": len(leads), "match": match, "arricchiti": arricchiti}


def _marca_compatibile(a: str | None, b: str | None) -> bool:
    ma, mb = (a or "").upper(), (b or "").upper()
    if not ma or not mb:
        return True
    for gruppo in MARCHE_EQUIVALENTI.values():
        if ma in gruppo and mb in gruppo:
            return True
    return ma == mb


def _veicolo_da_telaio_parziale(conn: sqlite3.Connection, parziale: str, marca: str | None):
    """Il VIN che finisce con le cifre del registro, se è uno solo (e di marca compatibile)."""
    if len(parziale or "") < 6:
        return None
    candidati = [v for v in conn.execute("SELECT * FROM veicoli WHERE telaio LIKE ?", ("%" + parziale,))
                 if _marca_compatibile(v["marca"], marca)]
    return candidati[0] if len(candidati) == 1 else None


def riaggancia_telai_parziali(conn: sqlite3.Connection, righe) -> dict:
    """Per le righe del registro con targa + ultime cifre del telaio: collega la
    targa alla scheda del VIN e unisce l'eventuale scheda a sola targa già
    creata da un import precedente."""
    esito = {"righe": 0, "targhe_aggiunte": 0, "schede_unite": 0, "non_univoche": 0}
    # la stessa targa scritta su telai diversi nel registro è un errore di battitura:
    # non si sa quale sia giusto, quindi non si collega a nessuno
    suffissi: dict[str, set] = {}
    for r in righe:
        if getattr(r, "telaio_parziale", "") and r.targa:
            suffissi.setdefault(_norm_id(r.targa), set()).add(r.telaio_parziale)
    for r in righe:
        if not (getattr(r, "telaio_parziale", "") and r.targa):
            continue
        esito["righe"] += 1
        if len(suffissi[_norm_id(r.targa)]) > 1:
            esito["non_univoche"] += 1
            continue
        vin = _veicolo_da_telaio_parziale(conn, r.telaio_parziale, r.marca)
        if vin is None:
            esito["non_univoche"] += 1
            continue
        targa = _norm_id(r.targa)
        if vin["targa"] and _norm_id(vin["targa"]) != targa:
            continue   # targa già diversa: non si tocca
        altri = [x["id"] for x in conn.execute(
            "SELECT id FROM veicoli WHERE id != ? AND UPPER(REPLACE(REPLACE(IFNULL(targa,''),' ',''),'-','')) = ?",
            (vin["id"], targa))]
        if any(conn.execute("SELECT telaio FROM veicoli WHERE id = ?", (i,)).fetchone()["telaio"]
               and _norm_id(conn.execute("SELECT telaio FROM veicoli WHERE id = ?", (i,)).fetchone()["telaio"]) != _norm_id(vin["telaio"])
               for i in altri):
            esito["non_univoche"] += 1   # la targa è già su un altro telaio
            continue
        if not vin["targa"] and not altri:
            conn.execute("UPDATE veicoli SET targa = ? WHERE id = ?", (r.targa, vin["id"]))
            esito["targhe_aggiunte"] += 1
        elif altri:
            if not vin["targa"]:
                conn.execute("UPDATE veicoli SET targa = ? WHERE id = ?", (r.targa, vin["id"]))
            if fondi_gruppo_veicoli(conn, [vin["id"], *altri]):
                esito["schede_unite"] += 1
    conn.commit()
    return esito


@conserva_contatti
def importa_immatricolazioni(conn: sqlite3.Connection, righe, file_origine: str) -> dict:
    """Aggiorna le date di immatricolazione (fonte autorevole: registro del
    collega). Match per telaio, poi targa, poi cliente+marca (candidato unico).

    Regole date: sovrascrive stimata/mese_report/storico/data_garanzia, non
    tocca tcar/manuale. Le divergenze con data_garanzia/tcar vengono raccolte
    e restituite per il report."""
    esiti = {"righe": 0, "match_telaio": 0, "match_targa": 0, "match_cliente": 0,
             "nuovi": 0, "date_aggiornate": 0, "targhe_aggiunte": 0, "divergenze": []}
    esiti["trasferiti"] = trasferiti = []
    esiti["non_spostati"] = non_spostati = []
    indice = _IndiceVeicoli(conn)
    plate_suffissi: dict[str, set] = {}
    for r in righe:
        if getattr(r, "telaio_parziale", "") and r.targa:
            plate_suffissi.setdefault(r.targa, set()).add(r.telaio_parziale)
    for r in righe:
        esiti["righe"] += 1
        veicolo = None
        if r.telaio:
            veicolo = indice.per_telaio(r.telaio)   # telaio normalizzato
            if veicolo:
                esiti["match_telaio"] += 1
        if (veicolo is None and getattr(r, "telaio_parziale", "")
                and len(plate_suffissi.get(r.targa, ())) <= 1):
            veicolo = _veicolo_da_telaio_parziale(conn, r.telaio_parziale, r.marca)
            if veicolo:
                esiti["match_telaio"] += 1
        if veicolo is None and r.targa:
            veicolo = indice.per_targa(r.targa)   # targa normalizzata (spazi, trattini, minuscole)
            if veicolo:
                esiti["match_targa"] += 1
        if veicolo is None and r.targa:
            # veicoli del cliente senza targa, di marca compatibile
            marche = MARCHE_EQUIVALENTI.get(r.marca, {r.marca})
            candidati = conn.execute(
                """SELECT v.* FROM veicoli v JOIN clienti c ON c.id = v.cliente_id
                   WHERE c.nome = ? AND IFNULL(v.targa,'') = ''""",
                (r.cliente,),
            ).fetchall()
            candidati = [v for v in candidati if (v["marca"] or "").upper() in marche or not v["marca"]]
            if len(candidati) == 1:
                veicolo = candidati[0]
                esiti["match_cliente"] += 1

        if veicolo is None:
            cliente_id = _trova_o_crea_cliente(conn, r.cliente, None, None)
            nuovo_id = conn.execute(
                """INSERT INTO veicoli (telaio, targa, marca, modello, cliente_id,
                   data_immatricolazione, fonte_data, file_origine)
                   VALUES (?, ?, ?, ?, ?, ?, 'immatricolazioni', ?)""",
                (r.telaio or None, r.targa or None, r.marca, r.modello, cliente_id,
                 r.data_immatricolazione.isoformat(), r.file),
            ).lastrowid
            _imposta_proprieta(conn, nuovo_id, fonte_proprieta(r.file), data_dato(r.file))
            indice.registra(nuovo_id, r.targa, r.telaio)
            esiti["nuovi"] += 1
            continue

        # Veicolo già in archivio: la scheda resta (con la sua storia), ma se il
        # registro indica un cliente diverso passa a lui, salvo che l'intestatario
        # attuale derivi da un dato più recente (stessa regola degli altri import).
        if r.cliente:
            cliente_riga = _trova_o_crea_cliente(conn, r.cliente, None, None)
            _passa_di_proprietario(conn, veicolo, cliente_riga, trasferiti, r.file or file_origine,
                                   data_dato(r.file or file_origine), non_spostati)

        if r.targa and not veicolo["targa"]:
            conn.execute("UPDATE veicoli SET targa = ? WHERE id = ?", (r.targa, veicolo["id"]))
            indice.registra(veicolo["id"], r.targa, None)
            esiti["targhe_aggiunte"] += 1
        fonte_esistente = veicolo["fonte_data"] or "sconosciuta"
        data_esistente = veicolo["data_immatricolazione"]
        nuova = r.data_immatricolazione.isoformat()
        # Divergenza tra fonti "certe": stessa auto, mese diverso.
        if data_esistente and fonte_esistente in ("data_garanzia", "tcar") and data_esistente[:7] != nuova[:7]:
            esiti["divergenze"].append({
                "targa": r.targa or veicolo["targa"] or "", "telaio": veicolo["telaio"] or "",
                "cliente": r.cliente, "data_db": data_esistente, "fonte_db": fonte_esistente,
                "data_immatricolazioni": nuova, "file": r.file,
            })
        if PRIORITA_FONTE["immatricolazioni"] > PRIORITA_FONTE.get(fonte_esistente, -1):
            if data_esistente != nuova or fonte_esistente != "immatricolazioni":
                conn.execute(
                    "UPDATE veicoli SET data_immatricolazione = ?, fonte_data = 'immatricolazioni' WHERE id = ?",
                    (nuova, veicolo["id"]),
                )
                esiti["date_aggiornate"] += 1

    conn.execute(
        "INSERT INTO import_log (file, data_import, righe_lette, veicoli_nuovi, veicoli_aggiornati) VALUES (?, ?, ?, ?, ?)",
        (file_origine, datetime.now().isoformat(timespec="seconds"), esiti["righe"],
         esiti["nuovi"], esiti["date_aggiornate"]),
    )
    conn.commit()
    ripristina_con_dati(conn)
    esiti["duplicati_uniti"] = unisci_veicoli_duplicati(conn)
    return esiti


def archivia_pre(conn: sqlite3.Connection, cutoff: str = CUTOFF_ARCHIVIO, ripristina: bool = False) -> dict:
    """Archivia i veicoli non gestibili: immatricolati prima del cutoff (o senza
    alcuna data) E senza revisioni registrate che permettano di calcolare un
    ciclo. Reversibile con ripristina=True."""
    if ripristina:
        n = conn.execute("SELECT COUNT(*) AS n FROM veicoli WHERE archiviato = 1").fetchone()["n"]
        conn.execute("UPDATE veicoli SET archiviato = 0")
        conn.commit()
        return {"ripristinati": n}
    cur = conn.execute(
        """UPDATE veicoli SET archiviato = 1
           WHERE archiviato = 0
             AND (data_immatricolazione IS NULL OR data_immatricolazione < ?)
             AND NOT EXISTS (SELECT 1 FROM revisioni_effettuate r WHERE r.veicolo_id = veicoli.id)""",
        (cutoff,),
    )
    conn.commit()
    return {"archiviati": cur.rowcount}


def azzera_date_stimate(conn: sqlite3.Connection) -> int:
    """Rimuove le date stimate residue: meglio nessuna data che una sbagliata."""
    n = conn.execute("SELECT COUNT(*) AS n FROM veicoli WHERE fonte_data = 'stimata'").fetchone()["n"]
    conn.execute("UPDATE veicoli SET data_immatricolazione = NULL, fonte_data = 'sconosciuta' WHERE fonte_data = 'stimata'")
    conn.commit()
    return n


def unisci_omonimi(conn: sqlite3.Connection) -> dict:
    """Fonde i clienti duplicati con nome identico.

    Capita quando la stessa persona arriva da file diversi con telefoni
    diversi. Il cliente "principale" è quello con più veicoli attivi (a parità,
    più veicoli, poi il più vecchio); gli altri vengono fusi dentro di lui:
    i veicoli passano al principale, telefono/email mancanti si completano,
    i doppioni si eliminano."""
    gruppi = conn.execute(
        """SELECT nome FROM clienti WHERE nome NOT IN (SELECT nome FROM omonimi_ignorati)
           GROUP BY nome HAVING COUNT(*) > 1"""
    ).fetchall()
    fusi = gruppi_toccati = 0
    for g in gruppi:
        fusi += _fondi_membri(conn, conn.execute(_SELEZIONE_MEMBRI + "c.nome = ?", (g["nome"],)).fetchall())
        gruppi_toccati += 1
    conn.commit()
    return {"gruppi": gruppi_toccati, "clienti_fusi": fusi}


def _nome_normalizzato(nome: str) -> str:
    import re as re_mod
    return re_mod.sub(r"[^A-Z0-9]", "", (nome or "").upper())


_FORME_SOCIETARIE = {"SRL", "SRLS", "SPA", "SNC", "SAS", "SCARL", "SS", "COOP",
                     "SOC", "DITTA", "FLLI", "SDF", "STP", "ONLUS"}


def _nucleo_nome(nome: str) -> str:
    """Nucleo del nome per accorpare varianti: via punteggiatura e forme
    societarie. "G.F.C. SRL" -> "GFC", "CAMA SRL" -> "CAMA"."""
    import re as re_mod
    testo = re_mod.sub(r"[^A-Z0-9 ]", " ", (nome or "").upper())
    token = [t for t in testo.split() if t not in _FORME_SOCIETARIE]
    return "".join(token)


def gruppi_varianti_flotta(conn: sqlite3.Connection) -> list[dict]:
    """Clienti aziendali/flotte con nomi scritti in modi diversi ma stesso
    nucleo (o nucleo incluso come prefisso). Solo soggetti aziendali: mai
    accorpamenti fuzzy su nomi di persone."""
    import re as re_mod
    ignorate = {r["chiave"] for r in conn.execute("SELECT chiave FROM varianti_ignorate")}
    azienda_re = re_mod.compile(r"\b(SRL|S\.R\.L|SPA|S\.P\.A|SNC|SAS|S\.A\.S|SCARL|COOP|RENTAL|LEASING|NOLEGGIO|SOCIETA|IMPIANTI|SERVICE|AUTO|MOBILITY|BANQUE|COMUNE)\b")
    clienti = conn.execute(
        """SELECT c.id, c.nome, c.telefono, c.flotta,
                  (SELECT COUNT(*) FROM veicoli v WHERE v.cliente_id = c.id AND v.attivo = 1 AND IFNULL(v.archiviato,0) = 0) AS attivi,
                  (SELECT COUNT(*) FROM veicoli v WHERE v.cliente_id = c.id) AS totali
           FROM clienti c"""
    ).fetchall()
    per_nucleo: dict[str, list] = {}
    for c in clienti:
        nucleo = _nucleo_nome(c["nome"])
        if len(nucleo) >= 3:
            per_nucleo.setdefault(nucleo, []).append(c)

    # unisce i nuclei per prefisso (>=5 caratteri) al nucleo più corto
    nuclei = sorted(per_nucleo, key=len)
    assegnazione: dict[str, str] = {}
    for i, corto in enumerate(nuclei):
        if corto in assegnazione:
            continue
        assegnazione[corto] = corto
        if len(corto) < 5:
            continue
        for lungo in nuclei[i + 1:]:
            if lungo.startswith(corto) and lungo not in assegnazione:
                assegnazione[lungo] = corto

    cluster: dict[str, list] = {}
    for nucleo, membri in per_nucleo.items():
        cluster.setdefault(assegnazione.get(nucleo, nucleo), []).extend(membri)

    gruppi = []
    for chiave, membri in cluster.items():
        if len(membri) < 2 or chiave in ignorate:
            continue
        # solo soggetti aziendali o flotte già marcate
        if not any(azienda_re.search(m["nome"]) or m["flotta"] or m["attivi"] >= 4 for m in membri):
            continue
        gruppi.append({
            "chiave": chiave,
            "membri": [{"id": m["id"], "nome": m["nome"], "telefono": m["telefono"] or "",
                        "attivi": m["attivi"], "totali": m["totali"], "flotta": bool(m["flotta"])}
                       for m in sorted(membri, key=lambda x: -x["totali"])],
            "veicoli_totali": sum(m["totali"] for m in membri),
        })
    gruppi.sort(key=lambda g: -g["veicoli_totali"])
    return gruppi


def unisci_clienti(conn: sqlite3.Connection, ids: list[int]) -> int:
    """Fonde più schede cliente in quella con più veicoli. Eredita recapiti
    mancanti e il flag flotta; le schede svuotate si eliminano."""
    membri = [conn.execute(
        """SELECT c.id, c.telefono, c.email, c.flotta,
                  (SELECT COUNT(*) FROM veicoli v WHERE v.cliente_id = c.id) AS totali
           FROM clienti c WHERE c.id = ?""", (i,)).fetchone() for i in ids]
    membri = [m for m in membri if m]
    if len(membri) < 2:
        return 0
    principale = max(membri, key=lambda m: (m["totali"], -m["id"]))
    telefono_princ = principale["telefono"]
    email_princ = principale["email"]
    fusi = 0
    for m in membri:
        if m["id"] == principale["id"]:
            continue
        conn.execute("UPDATE veicoli SET cliente_id = ? WHERE cliente_id = ?", (principale["id"], m["id"]))
        if m["flotta"]:
            conn.execute("UPDATE clienti SET flotta = 1 WHERE id = ?", (principale["id"],))
        conn.execute("DELETE FROM clienti WHERE id = ?", (m["id"],))
        if m["telefono"] and not telefono_princ:
            telefono_princ = m["telefono"]
            conn.execute("UPDATE clienti SET telefono = ? WHERE id = ?", (telefono_princ, principale["id"]))
        if m["email"] and not email_princ:
            email_princ = m["email"]
            conn.execute("UPDATE clienti SET email = ? WHERE id = ?", (email_princ, principale["id"]))
        fusi += 1
    conn.commit()
    return fusi


def ignora_varianti(conn: sqlite3.Connection, chiave: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO varianti_ignorate (chiave, deciso_il) VALUES (?, ?)",
        (chiave, datetime.now().isoformat(timespec="seconds")),
    )
    conn.commit()


def trova_doppioni_veicoli(conn: sqlite3.Connection) -> list[dict]:
    """Sospetti doppioni: veicolo con solo telaio + veicolo con sola targa,
    nome cliente normalizzato identico, stesso mese di immatricolazione (o data
    mancante da un lato), marca compatibile."""
    ignorati = {r["chiave"] for r in conn.execute("SELECT chiave FROM doppioni_ignorati")}
    # Le flotte sono già fuori da tutte le liste: inutile chiedere decisioni sui loro doppioni.
    veicoli = conn.execute(
        """SELECT v.id, v.telaio, v.targa, v.marca, v.modello, v.data_immatricolazione,
                  v.fonte_data, v.file_origine, c.id AS cliente_id, c.nome, c.telefono
           FROM veicoli v JOIN clienti c ON c.id = v.cliente_id
           WHERE v.attivo = 1 AND IFNULL(v.archiviato, 0) = 0
             AND IFNULL(c.flotta, 0) = 0"""
    ).fetchall()
    per_nome: dict[str, list] = {}
    for v in veicoli:
        per_nome.setdefault(_nome_normalizzato(v["nome"]), []).append(v)

    def marca_compatibile(a, b):
        ma, mb = (a or "").upper(), (b or "").upper()
        if not ma or not mb:
            return True
        for gruppo in MARCHE_EQUIVALENTI.values():
            if ma in gruppo and mb in gruppo:
                return True
        return ma == mb

    coppie = []
    for gruppo in per_nome.values():
        if len(gruppo) < 2:
            continue
        soli_telaio = [v for v in gruppo if v["telaio"] and not v["targa"]]
        sole_targhe = [v for v in gruppo if v["targa"] and not v["telaio"]]

        def compatibili(a, b):
            da, db_ = a["data_immatricolazione"], b["data_immatricolazione"]
            if da and db_ and da[:7] != db_[:7]:
                return False
            return marca_compatibile(a["marca"], b["marca"])

        # Solo accoppiamenti univoci: un telaio che può essere una sola targa
        # e viceversa. I casi ambigui (2 telai x 2 targhe) non si propongono.
        candidati_a = {a["id"]: [b for b in sole_targhe if compatibili(a, b)] for a in soli_telaio}
        candidati_b = {b["id"]: [a for a in soli_telaio if compatibili(a, b)] for b in sole_targhe}
        for a in soli_telaio:
            comp = candidati_a[a["id"]]
            if len(comp) != 1:
                continue
            b = comp[0]
            if len(candidati_b[b["id"]]) != 1:
                continue
            chiave = f"{min(a['id'], b['id'])}-{max(a['id'], b['id'])}"
            if chiave in ignorati:
                continue
            coppie.append({
                "chiave": chiave, "id_telaio": a["id"], "id_targa": b["id"],
                "cliente_a": a["nome"], "cliente_b": b["nome"],
                "telaio": a["telaio"], "targa": b["targa"],
                "modello_a": " ".join(filter(None, [a["marca"], a["modello"]])),
                "modello_b": " ".join(filter(None, [b["marca"], b["modello"]])),
                "imm_a": a["data_immatricolazione"] or "", "imm_b": b["data_immatricolazione"] or "",
                "fonte_a": a["file_origine"] or "", "fonte_b": b["file_origine"] or "",
            })
    return coppie


def unisci_veicoli(conn: sqlite3.Connection, id_telaio: int, id_targa: int) -> None:
    """Fonde due schede dello stesso veicolo: resta quella col telaio, che
    eredita targa, dati migliori e storico dell'altra."""
    a = conn.execute("SELECT * FROM veicoli WHERE id = ?", (id_telaio,)).fetchone()
    b = conn.execute("SELECT * FROM veicoli WHERE id = ?", (id_targa,)).fetchone()
    if not a or not b:
        return
    modifiche = {}
    if b["targa"] and not a["targa"]:
        modifiche["targa"] = b["targa"]
    if b["modello"] and not a["modello"]:
        modifiche["modello"] = b["modello"]
    if b["marca"] and not a["marca"]:
        modifiche["marca"] = b["marca"]
    if b["data_immatricolazione"] and PRIORITA_FONTE.get(b["fonte_data"] or "sconosciuta", -1) > PRIORITA_FONTE.get(a["fonte_data"] or "sconosciuta", -1):
        modifiche["data_immatricolazione"] = b["data_immatricolazione"]
        modifiche["fonte_data"] = b["fonte_data"]
    if modifiche:
        assegnazioni = ", ".join(f"{k} = ?" for k in modifiche)
        conn.execute(f"UPDATE veicoli SET {assegnazioni} WHERE id = ?",
                     (*modifiche.values(), id_telaio))
    # storico dell'altra scheda: revisioni, contatti, lead
    for tabella in ("revisioni_effettuate", "contatti", "lead_tcar", "revisioni_dekra"):
        conn.execute(f"UPDATE {tabella} SET veicolo_id = ? WHERE veicolo_id = ?",
                     (id_telaio, id_targa))
    # cliente: tieni quello col telefono migliore; l'altro, se resta senza veicoli, si elimina
    cliente_a, cliente_b = a["cliente_id"], b["cliente_id"]
    if cliente_a != cliente_b:
        tel_a = conn.execute("SELECT telefono FROM clienti WHERE id = ?", (cliente_a,)).fetchone()["telefono"]
        if not tel_a:
            conn.execute("UPDATE veicoli SET cliente_id = ? WHERE id = ?", (cliente_b, id_telaio))
            cliente_a, cliente_b = cliente_b, cliente_a
        conn.execute("DELETE FROM veicoli WHERE id = ?", (id_targa,))
        resto = conn.execute("SELECT COUNT(*) AS n FROM veicoli WHERE cliente_id = ?", (cliente_b,)).fetchone()["n"]
        if resto == 0:
            conn.execute("DELETE FROM clienti WHERE id = ?", (cliente_b,))
    else:
        conn.execute("DELETE FROM veicoli WHERE id = ?", (id_targa,))
    # scelta SMS: segue il cliente finale (quella della scheda col telaio, se è
    # dello stesso cliente, altrimenti quella dell'altra scheda)
    finale = conn.execute("SELECT cliente_id FROM veicoli WHERE id = ?", (id_telaio,)).fetchone()
    scelta = next((x["sms_scelta"] for x in (a, b)
                   if x["cliente_id"] == finale["cliente_id"] and x["sms_scelta"] is not None), None)
    conn.execute("UPDATE veicoli SET sms_scelta = ? WHERE id = ?", (scelta, id_telaio))
    conn.commit()


def ignora_doppione(conn: sqlite3.Connection, chiave: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO doppioni_ignorati (chiave, deciso_il) VALUES (?, ?)",
        (chiave, datetime.now().isoformat(timespec="seconds")),
    )
    conn.commit()


def gruppi_omonimi(conn: sqlite3.Connection) -> list[dict]:
    """Gruppi di clienti con lo stesso nome (anche scritto in modi diversi:
    ordine delle parole, spazi, punteggiatura) su cui l'operatore deve decidere,
    esclusi quelli già dichiarati 'persone diverse'."""
    ignorati = {r["nome"] for r in conn.execute("SELECT nome FROM omonimi_ignorati")}
    ignorati |= {chiave_nome(n) for n in ignorati}
    chiavi = conn.execute(
        """SELECT chiave_nome, COUNT(*) AS n FROM clienti
           WHERE IFNULL(chiave_nome,'') != '' GROUP BY chiave_nome HAVING n > 1
           ORDER BY n DESC, chiave_nome"""
    ).fetchall()
    gruppi = []
    for r in chiavi:
        if r["chiave_nome"] in ignorati:
            continue
        membri = conn.execute(
            """SELECT c.id, c.nome, c.telefono, c.email, c.importato_at,
                      (SELECT COUNT(*) FROM veicoli v WHERE v.cliente_id = c.id AND v.attivo = 1 AND IFNULL(v.archiviato,0) = 0) AS attivi,
                      (SELECT COUNT(*) FROM veicoli v WHERE v.cliente_id = c.id) AS totali,
                      (SELECT GROUP_CONCAT(IFNULL(v.targa, v.telaio), ', ') FROM veicoli v WHERE v.cliente_id = c.id) AS mezzi
               FROM clienti c WHERE c.chiave_nome = ? ORDER BY c.id""",
            (r["chiave_nome"],),
        ).fetchall()
        nomi = list(dict.fromkeys(m["nome"] for m in membri))
        gruppi.append({"chiave": r["chiave_nome"], "nome": " / ".join(nomi),
                       "membri": [dict(m) for m in membri]})
    return gruppi


def _fondi_membri(conn: sqlite3.Connection, membri) -> int:
    """Fonde le schede cliente date in quella 'principale': più veicoli attivi,
    poi più veicoli, poi la più vecchia. Telefono/email mancanti si completano."""
    if len(membri) < 2:
        return 0
    principale = max(membri, key=lambda m: (m["attivi"], m["totali"], -m["id"]))
    telefono_princ, email_princ = principale["telefono"], principale["email"]
    fusi = 0
    for m in membri:
        if m["id"] == principale["id"]:
            continue
        conn.execute("UPDATE veicoli SET cliente_id = ? WHERE cliente_id = ?",
                     (principale["id"], m["id"]))
        if m["flotta"]:
            conn.execute("UPDATE clienti SET flotta = 1 WHERE id = ?", (principale["id"],))
        conn.execute("DELETE FROM clienti WHERE id = ?", (m["id"],))
        if m["telefono"] and not telefono_princ:
            telefono_princ = m["telefono"]
            conn.execute("UPDATE clienti SET telefono = ? WHERE id = ?", (telefono_princ, principale["id"]))
        if m["email"] and not email_princ:
            email_princ = m["email"]
            conn.execute("UPDATE clienti SET email = ? WHERE id = ?", (email_princ, principale["id"]))
        fusi += 1
    conn.commit()
    return fusi


_SELEZIONE_MEMBRI = """SELECT c.id, c.telefono, c.email, c.flotta,
                  (SELECT COUNT(*) FROM veicoli v WHERE v.cliente_id = c.id AND v.attivo = 1) AS attivi,
                  (SELECT COUNT(*) FROM veicoli v WHERE v.cliente_id = c.id) AS totali
           FROM clienti c WHERE """


def unisci_gruppo(conn: sqlite3.Connection, chiave: str) -> int:
    """Fonde un gruppo di omonimi (stessa chiave_nome, o nome esatto per
    compatibilità con le chiamate vecchie)."""
    membri = conn.execute(_SELEZIONE_MEMBRI + "c.chiave_nome = ? OR c.nome = ?", (chiave, chiave)).fetchall()
    return _fondi_membri(conn, membri)


def ignora_omonimi(conn: sqlite3.Connection, chiave: str) -> None:
    """L'operatore ha stabilito che questi omonimi sono persone diverse."""
    conn.execute(
        "INSERT OR REPLACE INTO omonimi_ignorati (nome, deciso_il) VALUES (?, ?)",
        (chiave, datetime.now().isoformat(timespec="seconds")),
    )
    conn.commit()


def _norm_id(valore: str | None) -> str:
    """Targa/telaio confrontabili: maiuscolo, senza spazi, trattini o punti."""
    import re as re_mod
    return re_mod.sub(r"[^A-Z0-9]", "", (valore or "").upper())


_MESI = {m: i + 1 for i, m in enumerate(
    "GENNAIO FEBBRAIO MARZO APRILE MAGGIO GIUGNO LUGLIO AGOSTO SETTEMBRE OTTOBRE NOVEMBRE DICEMBRE".split())}


def data_dato(file: str | None, data_ordine: str | None = None) -> str:
    """Mese (AAAA-MM) a cui si riferisce il dato di una scheda, ricavato dal
    file di origine: C.C.F. = data dell'ordine; altri file = anno/mese nel nome
    (per l'ultimo mese citato). Vuoto se non determinabile. Serve a scegliere
    l'intestatario più recente indipendentemente da quando il file è stato importato."""
    import re as re_mod
    nome = (file or "").upper()
    if "AXSCCF" in nome:
        return (data_ordine or "")[:7]
    anni = re_mod.findall(r"20\d\d", nome)
    if not anni:
        corti = re_mod.findall(r"_(\d{2})_+(\d{2})\b", nome)   # es. usato_01_09_26 al 30_09__26
        if corti and 1 <= int(corti[-1][0]) <= 12:
            return f"20{corti[-1][1]}-{corti[-1][0]}"
        return ""
    mesi = [n for k, n in _MESI.items() if k in nome]
    return f"{anni[-1]}-{(max(mesi) if mesi else 12):02d}"


def _chiave_recente(r, prioritario_at: str | None = None):
    """Ordina le schede dalla più autorevole, con la stessa regola di _rango:
    prima la data del dato (vuota = la più bassa), poi il peso della fonte
    (usato > manuale > altro), appena importata, data di import, id."""
    fonte = r["prop_fonte"] or fonte_proprieta(r["ultimo_file"] or r["file_origine"])
    data = r["prop_data"] or data_dato(r["ultimo_file"] or r["file_origine"], r["data_ordine"])
    return (data or "", RANGO_FONTE.get(fonte, 1),
            1 if prioritario_at and r["importato_at"] == prioritario_at else 0,
            r["importato_at"] or "", r["id"])


def gruppi_veicoli_duplicati(conn: sqlite3.Connection) -> list[dict]:
    """Gruppi di schede che sono lo stesso veicolo: stessa targa o stesso telaio
    (scritti anche con spazi/trattini/minuscole), a prescindere dal cliente.
    Un gruppo con telai diversi non è unibile in sicurezza: viene segnalato."""
    ignorati = {r["chiave"] for r in conn.execute("SELECT chiave FROM conflitti_ignorati")}
    righe = conn.execute(
        """SELECT v.id, v.telaio, v.targa, v.marca, v.modello, v.attivo, v.importato_at,
                  v.ultimo_file, v.file_origine, v.data_ordine, v.prop_fonte, v.prop_data,
                  IFNULL(v.ultimo_file, v.file_origine) AS file, c.id AS cliente_id, c.nome, c.telefono
           FROM veicoli v JOIN clienti c ON c.id = v.cliente_id
           WHERE IFNULL(v.targa,'') != '' OR IFNULL(v.telaio,'') != ''"""
    ).fetchall()
    # union-find: schede legate da una targa o da un telaio comuni
    padre: dict[int, int] = {}

    def radice(x):
        while padre.setdefault(x, x) != x:
            padre[x] = padre[padre[x]]
            x = padre[x]
        return x

    visti: dict[tuple[str, str], int] = {}
    for r in righe:
        for tipo, valore in (("T", _norm_id(r["targa"])), ("V", _norm_id(r["telaio"]))):
            if not valore:
                continue
            if (tipo, valore) in visti:
                padre[radice(r["id"])] = radice(visti[(tipo, valore)])
            else:
                visti[(tipo, valore)] = r["id"]
        radice(r["id"])
    cluster: dict[int, list] = {}
    for r in righe:
        cluster.setdefault(radice(r["id"]), []).append(r)
    gruppi = []
    for membri in cluster.values():
        if len(membri) < 2:
            continue
        membri.sort(key=_chiave_recente, reverse=True)  # primo = più recente
        chiave = "-".join(str(m["id"]) for m in sorted(membri, key=lambda m: m["id"]))
        if chiave in ignorati:
            continue
        telai = {_norm_id(m["telaio"]) for m in membri if m["telaio"]}
        gruppi.append({
            "chiave": chiave,
            "targa": next((m["targa"] for m in membri if m["targa"]), ""),
            "telaio": next((m["telaio"] for m in membri if m["telaio"]), ""),
            "conflitto_telai": len(telai) > 1,
            "stesso_cliente": len({m["cliente_id"] for m in membri}) == 1,
            "ids": [m["id"] for m in membri],
            "membri": [{"vid": m["id"], "cliente": m["nome"], "telefono": m["telefono"] or "",
                        "attivo": bool(m["attivo"]), "importato": (m["importato_at"] or "")[:10],
                        "file": m["file"] or "",
                        "veicolo": " ".join(filter(None, [m["marca"], m["modello"]]))} for m in membri],
        })
    gruppi.sort(key=lambda g: (g["conflitto_telai"], g["targa"]))
    return gruppi


def fondi_gruppo_veicoli(conn: sqlite3.Connection, ids: list[int], prioritario_at: str | None = None) -> dict | None:
    """Fonde più schede dello stesso veicolo in una sola. L'intestatario è quello
    dell'import più recente; revisioni, contatti, lead e passaggi Dekra restano
    sul veicolo (seguono l'auto, non il proprietario). Ritorna il dettaglio o
    None se le schede hanno telai diversi."""
    righe = [conn.execute("SELECT * FROM veicoli WHERE id = ?", (i,)).fetchone() for i in ids]
    righe = [r for r in righe if r]
    if len(righe) < 2:
        return None
    if len({_norm_id(r["telaio"]) for r in righe if r["telaio"]}) > 1:
        return None
    righe.sort(key=lambda r: _chiave_recente(r, prioritario_at), reverse=True)
    recente = righe[0]
    superstite = next((r for r in righe if r["telaio"]), recente)
    altri = [r for r in righe if r["id"] != superstite["id"]]

    # dati migliori: prima la scheda più recente, poi le altre, solo per i campi vuoti
    campi = ("telaio", "targa", "marca", "modello", "versione", "serie", "punto_vendita",
             "data_ordine", "documento_acquisto", "listino")
    valori = {c: superstite[c] for c in campi}
    for r in righe:
        for c in campi:
            if not valori[c] and r[c]:
                valori[c] = r[c]
    miglior_imm, miglior_fonte = superstite["data_immatricolazione"], superstite["fonte_data"]
    for r in altri:
        if r["data_immatricolazione"] and (
                not miglior_imm or PRIORITA_FONTE.get(r["fonte_data"] or "sconosciuta", -1)
                > PRIORITA_FONTE.get(miglior_fonte or "sconosciuta", -1)):
            miglior_imm, miglior_fonte = r["data_immatricolazione"], r["fonte_data"]

    clienti_coinvolti = {r["cliente_id"] for r in righe}
    sid = superstite["id"]
    for r in altri:
        for rev in conn.execute("SELECT data_revisione, fonte FROM revisioni_effettuate WHERE veicolo_id = ?",
                                (r["id"],)).fetchall():
            if not conn.execute("SELECT 1 FROM revisioni_effettuate WHERE veicolo_id = ? AND data_revisione = ?",
                                (sid, rev["data_revisione"])).fetchone():
                conn.execute("INSERT INTO revisioni_effettuate (veicolo_id, data_revisione, fonte) VALUES (?, ?, ?)",
                             (sid, rev["data_revisione"], rev["fonte"]))
        conn.execute("DELETE FROM revisioni_effettuate WHERE veicolo_id = ?", (r["id"],))
        for tabella in ("contatti", "lead_tcar", "revisioni_dekra", "code_invio", "passaggi_proprieta"):
            conn.execute(f"UPDATE OR IGNORE {tabella} SET veicolo_id = ? WHERE veicolo_id = ?", (sid, r["id"]))
            conn.execute(f"DELETE FROM {tabella} WHERE veicolo_id = ?", (r["id"],))
        conn.execute("DELETE FROM veicoli WHERE id = ?", (r["id"],))

    conn.execute(
        """UPDATE veicoli SET telaio = ?, targa = ?, marca = ?, modello = ?, versione = ?, serie = ?,
           punto_vendita = ?, data_ordine = ?, documento_acquisto = ?, listino = ?,
           data_immatricolazione = ?, fonte_data = ?, cliente_id = ?, attivo = ?,
           archiviato = ?, importato_at = ?, ultimo_file = ?, prop_fonte = ?, prop_data = ?,
           sms_scelta = ? WHERE id = ?""",
        (valori["telaio"], valori["targa"], valori["marca"], valori["modello"], valori["versione"],
         valori["serie"], valori["punto_vendita"], valori["data_ordine"], valori["documento_acquisto"],
         valori["listino"], miglior_imm, miglior_fonte, recente["cliente_id"], recente["attivo"],
         min(r["archiviato"] or 0 for r in righe), recente["importato_at"], recente["ultimo_file"],
         recente["prop_fonte"], recente["prop_data"],
         # la scelta SMS segue l'intestatario finale: prima quella della scheda
         # più recente, altrimenti quella di un'altra scheda dello stesso cliente
         next((r["sms_scelta"] for r in [recente, *righe]
               if r["cliente_id"] == recente["cliente_id"] and r["sms_scelta"] is not None), None),
         sid),
    )
    if len(clienti_coinvolti) > 1:
        precedenti = [r for r in righe if r["cliente_id"] != recente["cliente_id"]]
        conn.execute(
            "INSERT INTO passaggi_proprieta (veicolo_id, da_cliente_id, a_cliente_id, data, fonte) VALUES (?, ?, ?, ?, ?)",
            (sid, precedenti[0]["cliente_id"], recente["cliente_id"],
             datetime.now().isoformat(timespec="seconds"), "unione schede duplicate"))
    nomi = [conn.execute("SELECT nome FROM clienti WHERE id = ?", (i,)).fetchone()["nome"]
            for i in sorted(clienti_coinvolti)]
    return {"veicolo_id": sid, "targa": valori["targa"] or "", "telaio": valori["telaio"] or "",
            "schede": len(righe), "clienti": nomi,
            "intestatario": conn.execute("SELECT nome FROM clienti WHERE id = ?",
                                         (recente["cliente_id"],)).fetchone()["nome"]}


def unisci_veicoli_duplicati(conn: sqlite3.Connection, prioritario_at: str | None = None) -> list[dict]:
    """Unisce tutte le schede con stessa targa/telaio (esclusi i gruppi con
    telai in contrasto). Si lancia a fine di ogni import: nessun doppione resta."""
    unite = []
    for g in gruppi_veicoli_duplicati(conn):
        if g["conflitto_telai"]:
            continue
        esito = fondi_gruppo_veicoli(conn, g["ids"], prioritario_at)
        if esito:
            unite.append(esito)
    conn.commit()
    return unite


def trova_veicoli(conn: sqlite3.Connection, targa: str | None = None, telaio: str | None = None) -> list:
    """Schede che corrispondono a targa o telaio (confronto senza spazi/trattini)."""
    t, v = _norm_id(targa), _norm_id(telaio)
    if not t and not v:
        return []
    norm = "UPPER(REPLACE(REPLACE(REPLACE(IFNULL({c},''),' ',''),'-',''),'.',''))"
    clausole, params = [], []
    if t:
        clausole.append(norm.format(c="v.targa") + " = ?")
        params.append(t)
    if v:
        clausole.append(norm.format(c="v.telaio") + " = ?")
        params.append(v)
    return conn.execute(
        f"""SELECT v.*, c.nome AS cliente_nome FROM veicoli v JOIN clienti c ON c.id = v.cliente_id
            WHERE {" OR ".join(clausole)}""", params).fetchall()


def assegna_veicolo(conn: sqlite3.Connection, cliente_id: int, targa: str | None = None,
                    telaio: str | None = None, veicolo_id: int | None = None, marca: str = "",
                    modello: str = "", data_imm: date | None = None,
                    ultima_revisione: date | None = None) -> dict:
    """Assegna a mano un veicolo (per id, targa o telaio) al cliente indicato.
    Se esistono più schede dello stesso veicolo le fonde; se non esiste lo crea.
    L'assegnazione manuale pesa più di un file normale, meno di un file usato.
    La storia del veicolo (revisioni, contatti) resta sul veicolo."""
    if veicolo_id:
        righe = conn.execute("SELECT v.*, c.nome AS cliente_nome FROM veicoli v JOIN clienti c ON c.id = v.cliente_id WHERE v.id = ?",
                             (veicolo_id,)).fetchall()
        if righe:
            targa = targa or righe[0]["targa"]
            telaio = telaio or righe[0]["telaio"]
            righe = trova_veicoli(conn, targa, telaio) or righe
    else:
        righe = trova_veicoli(conn, targa, telaio)
    adesso = datetime.now().isoformat(timespec="seconds")
    # La scelta dell'operatore vale "da oggi" e passa sempre: data = oggi (giorno
    # intero), così un file di un mese già chiuso non la scavalca.
    oggi_data = adesso[:10]
    if not righe:
        if not (targa or telaio):
            raise ValueError("indica targa o telaio")
        nuovo_id = inserisci_veicolo_manuale(conn, cliente_id, (targa or "").upper().replace(" ", "") or None,
                                             (telaio or "").upper().replace(" ", "") or None,
                                             marca, modello, data_imm)
        if ultima_revisione:
            registra_revisione(conn, nuovo_id, ultima_revisione, fonte="dichiarata dal cliente")
        _imposta_proprieta(conn, nuovo_id, "manuale", oggi_data)
        conn.commit()
        return {"veicolo_id": nuovo_id, "creato": True, "da": None}
    ids = [r["id"] for r in righe]
    if len(ids) > 1:
        if not fondi_gruppo_veicoli(conn, ids):
            raise ValueError("le schede hanno telai diversi: verifica in Filtri → Veicoli duplicati")
        righe = trova_veicoli(conn, targa, telaio)
    v = righe[0]
    da = v["cliente_nome"]
    conn.execute("UPDATE veicoli SET cliente_id = ?, attivo = 1, archiviato = 0, prop_fonte = 'manuale', prop_data = ? WHERE id = ?",
                 (cliente_id, oggi_data, v["id"]))
    if v["cliente_id"] != cliente_id:
        # la scelta SMS apparteneva al vecchio proprietario
        conn.execute("UPDATE veicoli SET sms_scelta = NULL WHERE id = ?", (v["id"],))
    if targa and not v["targa"]:
        conn.execute("UPDATE veicoli SET targa = ? WHERE id = ?", (targa.upper().replace(" ", ""), v["id"]))
    if telaio and not v["telaio"]:
        conn.execute("UPDATE veicoli SET telaio = ? WHERE id = ?", (telaio.upper().replace(" ", ""), v["id"]))
    if v["cliente_id"] != cliente_id:
        conn.execute(
            "INSERT INTO passaggi_proprieta (veicolo_id, da_cliente_id, a_cliente_id, data, fonte) VALUES (?, ?, ?, ?, 'operatore')",
            (v["id"], v["cliente_id"], cliente_id, adesso))
    if ultima_revisione:
        registra_revisione(conn, v["id"], ultima_revisione, fonte="dichiarata dal cliente")
    conn.commit()
    return {"veicolo_id": v["id"], "creato": False, "da": da if v["cliente_id"] != cliente_id else None}


def risolvi_duplicato(conn: sqlite3.Connection, ids: list[int], azione: str) -> str:
    if azione == "ignora":
        chiave = "-".join(str(i) for i in sorted(ids))
        conn.execute("INSERT OR REPLACE INTO conflitti_ignorati (chiave, deciso_il) VALUES (?, ?)",
                     (chiave, datetime.now().isoformat(timespec="seconds")))
        conn.commit()
        return "Registrato: sono veicoli diversi, non verranno più proposti."
    esito = fondi_gruppo_veicoli(conn, ids)
    conn.commit()
    if not esito:
        return "Non unite: i telai sono diversi."
    return f"Unite {esito['schede']} schede in un veicolo solo, intestato a {esito['intestatario']}."


def candidati_flotta(conn: sqlite3.Connection, soglia: int = 4) -> list[sqlite3.Row]:
    """Clienti con almeno `soglia` veicoli attivi: quasi sempre flotte aziendali."""
    return conn.execute(
        """SELECT c.id, c.nome, c.telefono, c.flotta, COUNT(v.id) AS veicoli
           FROM clienti c JOIN veicoli v ON v.cliente_id = c.id AND v.attivo = 1
           GROUP BY c.id HAVING veicoli >= ? ORDER BY veicoli DESC""",
        (soglia,),
    ).fetchall()


def imposta_flotta(conn: sqlite3.Connection, cliente_id: int, flotta: bool) -> None:
    conn.execute("UPDATE clienti SET flotta = ? WHERE id = ?", (1 if flotta else 0, cliente_id))
    conn.commit()


def trova_punto_vendita(conn: sqlite3.Connection, riferimento: str) -> sqlite3.Row | None:
    """Trova un punto vendita per codice esatto o per pezzo di descrizione (es. "livio")."""
    riferimento = riferimento.strip()
    if riferimento.isdigit():
        return conn.execute(
            "SELECT * FROM punti_vendita WHERE codice = ?", (riferimento.zfill(2),)
        ).fetchone()
    righe = conn.execute(
        "SELECT * FROM punti_vendita WHERE descrizione LIKE ? ORDER BY codice",
        (f"%{riferimento}%",),
    ).fetchall()
    return righe[0] if len(righe) == 1 else None


def imposta_esclusione(conn: sqlite3.Connection, codice: str, escluso: bool) -> None:
    """Scelta manuale dalla scheda Punti vendita: da qui in poi la politica di
    default (_escluso_di_default) non tocca più questo codice."""
    conn.execute(
        "UPDATE punti_vendita SET escluso = ?, escluso_manuale = 1 WHERE codice = ?",
        (1 if escluso else 0, codice),
    )
    conn.commit()


def elenca_punti_vendita(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT pv.codice, pv.descrizione, pv.escluso, COUNT(v.id) AS veicoli
           FROM punti_vendita pv LEFT JOIN veicoli v ON v.punto_vendita = pv.codice
           GROUP BY pv.codice ORDER BY pv.codice"""
    ).fetchall()


# Motivi per cui un veicolo NON può ricevere SMS/email (mostrati in dashboard).
MOTIVO_NON_ATTIVO = "veicolo dismesso (non più del cliente)"
MOTIVO_ARCHIVIATO = "veicolo archiviato (fuori gestione)"
MOTIVO_FLOTTA = "cliente segnato come flotta"
MOTIVO_PV_ESCLUSO = "punto vendita escluso"
MOTIVO_SMS_NO = "escluso a mano dagli SMS"
MOTIVO_NON_RECENTE = "cliente con più veicoli: non è il più recente"
MOTIVO_NUMERO_DOPPIO = "stesso numero di un altro SMS in coda"
MOTIVO_NON_TROVATO = "veicolo non trovato"


def veicoli_inviabili(conn: sqlite3.Connection, veicolo_ids=None) -> dict[int, str]:
    """UNICA regola di inviabilità: dice, per ogni veicolo, se può ricevere SMS/email.

    Ritorna {veicolo_id: motivo}: motivo vuoto = inviabile. Condizioni (le stesse
    dello scadenzario più la regola dei clienti con più veicoli):
      - veicolo attivo e non archiviato;
      - cliente non flotta;
      - punto vendita non escluso (veicoli senza codice, dal registro
        immatricolazioni, restano inclusi);
      - più veicoli per cliente: entra solo il più recente, salvo scelta a mano
        (sms_scelta 1 = sì, 0 = no).
    La usano aggiungi_a_coda, coda_invio (invio ed export) e la vista della coda:
    una riga messa in coda prima di un'esclusione non parte lo stesso.
    Con veicolo_ids=None valuta tutti i veicoli."""
    ids = None if veicolo_ids is None else list(dict.fromkeys(int(i) for i in veicolo_ids))
    if ids is not None and not ids:
        return {}
    n_veicoli, id_piu_recente = raggruppa_veicoli_cliente(conn)
    base = """SELECT v.id, v.attivo, IFNULL(v.archiviato, 0) AS archiviato, v.cliente_id,
                     IFNULL(c.flotta, 0) AS flotta, IFNULL(pv.escluso, 0) AS pv_escluso,
                     v.sms_scelta
              FROM veicoli v JOIN clienti c ON c.id = v.cliente_id
              LEFT JOIN punti_vendita pv ON pv.codice = v.punto_vendita"""
    righe = []
    if ids is None:
        righe = conn.execute(base).fetchall()
    else:
        for i in range(0, len(ids), 500):
            blocco = ids[i:i + 500]
            righe += conn.execute(f"{base} WHERE v.id IN ({','.join('?' * len(blocco))})", blocco).fetchall()
    esito: dict[int, str] = {}
    for r in righe:
        if not r["attivo"]:
            motivo = MOTIVO_NON_ATTIVO
        elif r["archiviato"]:
            motivo = MOTIVO_ARCHIVIATO
        elif r["flotta"]:
            motivo = MOTIVO_FLOTTA
        elif r["pv_escluso"]:
            motivo = MOTIVO_PV_ESCLUSO
        elif r["sms_scelta"] == 0:
            motivo = MOTIVO_SMS_NO
        elif not sms_consentito(r["sms_scelta"], id_piu_recente.get(r["cliente_id"]) == r["id"]):
            motivo = MOTIVO_NON_RECENTE
        else:
            motivo = ""
        esito[r["id"]] = motivo
    for i in ids or []:
        esito.setdefault(i, MOTIVO_NON_TROVATO)
    return esito


def imposta_sms_scelta(conn: sqlite3.Connection, veicolo_id: int, valore) -> None:
    """Scelta dell'operatore sugli SMS di un veicolo: 1 = sì, 0 = no, None = automatico
    (solo il veicolo più recente del cliente)."""
    if valore is not None:
        if valore not in (0, 1) or isinstance(valore, str):
            raise ValueError("valore non valido: usa 1 (sì), 0 (no) o vuoto (automatico)")
        valore = int(valore)
    if conn.execute("UPDATE veicoli SET sms_scelta = ? WHERE id = ?", (valore, veicolo_id)).rowcount == 0:
        raise ValueError("veicolo non trovato")
    conn.commit()


def _numeri_in_coda_sms(conn: sqlite3.Connection) -> dict[str, int]:
    """{cellulare valido: veicolo_id} delle voci SMS in coda e non ancora inviate."""
    from .telefoni import cellulare_valido
    numeri: dict[str, int] = {}
    for r in conn.execute(
        """SELECT q.veicolo_id, c.telefono FROM code_invio q
           JOIN veicoli v ON v.id = q.veicolo_id JOIN clienti c ON c.id = v.cliente_id
           WHERE q.canale = 'sms' AND q.inviato_il IS NULL ORDER BY q.id"""
    ):
        n = cellulare_valido(r["telefono"] or "")
        if n:
            numeri.setdefault(n, r["veicolo_id"])
    return numeri


def aggiungi_a_coda(conn: sqlite3.Connection, veicolo_ids: list[int], canale: str,
                    scadenze: dict[int, str]) -> dict:
    """Mette i veicoli selezionati in coda d'invio (sms|brevo). Chi è già in
    coda per lo stesso canale senza invio effettuato non viene duplicato.

    Scarta chi non è inviabile (veicoli_inviabili) e, per gli SMS, chi ha lo
    stesso cellulare di un'altra voce già in coda (un numero = un SMS).
    Ritorna {"aggiunti", "gia_in_coda", "scartati", "motivi": {motivo: quanti}}."""
    from .telefoni import cellulare_valido
    adesso = datetime.now().isoformat(timespec="seconds")
    inviabili = veicoli_inviabili(conn, veicolo_ids)
    numeri = _numeri_in_coda_sms(conn) if canale == "sms" else {}
    aggiunti = gia_in_coda = 0
    motivi: dict[str, int] = {}
    for vid in veicolo_ids:
        motivo = inviabili.get(int(vid), MOTIVO_NON_TROVATO)
        if motivo:
            motivi[motivo] = motivi.get(motivo, 0) + 1
            continue
        gia = conn.execute(
            "SELECT 1 FROM code_invio WHERE veicolo_id = ? AND canale = ? AND inviato_il IS NULL",
            (vid, canale),
        ).fetchone()
        if gia:
            gia_in_coda += 1
            continue
        if canale == "sms":
            tel = conn.execute("SELECT c.telefono FROM veicoli v JOIN clienti c ON c.id = v.cliente_id WHERE v.id = ?",
                               (vid,)).fetchone()
            numero = cellulare_valido((tel["telefono"] if tel else "") or "")
            if numero and numero in numeri:
                motivi[MOTIVO_NUMERO_DOPPIO] = motivi.get(MOTIVO_NUMERO_DOPPIO, 0) + 1
                continue
            if numero:
                numeri[numero] = vid
        conn.execute(
            "INSERT INTO code_invio (veicolo_id, canale, scadenza, aggiunto_il) VALUES (?, ?, ?, ?)",
            (vid, canale, scadenze.get(vid, ""), adesso),
        )
        aggiunti += 1
    conn.commit()
    return {"aggiunti": aggiunti, "gia_in_coda": gia_in_coda,
            "scartati": sum(motivi.values()), "motivi": motivi}


def coda_invio(conn: sqlite3.Connection, canale: str, solo_in_coda: bool = True,
               solo_inviabili: bool = False) -> list[dict]:
    """Voci della coda d'invio, come dizionari con due campi in più:
    `trattenuta` e `motivo`. Una voce non inviata è TRATTENUTA se il veicolo non è
    più inviabile (veicoli_inviabili: punto vendita escluso dopo l'inserimento,
    flotta, veicolo non più recente, ...) o se, per gli SMS, un'altra voce in coda
    ha lo stesso cellulare. Le voci trattenute NON vengono cancellate: restano in
    coda e la dashboard ne mostra il motivo. Con solo_inviabili=True (invio ed
    export) le trattenute non vengono restituite."""
    from .telefoni import cellulare_valido
    filtro = "AND q.inviato_il IS NULL" if solo_in_coda else ""
    righe = [dict(r) for r in conn.execute(f"""
        SELECT q.id, q.veicolo_id, q.scadenza, q.aggiunto_il, q.inviato_il,
               c.id AS cliente_id, c.nome AS cliente, c.telefono, c.email,
               v.targa, v.telaio, v.marca, v.modello
        FROM code_invio q
        JOIN veicoli v ON v.id = q.veicolo_id
        JOIN clienti c ON c.id = v.cliente_id
        WHERE q.canale = ? {filtro}
        ORDER BY q.inviato_il IS NOT NULL, q.aggiunto_il DESC, q.id DESC""", (canale,))]
    da_inviare = [r for r in righe if not r["inviato_il"]]
    motivi = veicoli_inviabili(conn, [r["veicolo_id"] for r in da_inviare]) if da_inviare else {}
    visti: set[str] = set()
    # il cellulare lo tiene la voce messa in coda per prima
    for r in sorted(da_inviare, key=lambda x: x["id"]):
        motivo = motivi.get(r["veicolo_id"], MOTIVO_NON_TROVATO)
        if not motivo and canale == "sms":
            numero = cellulare_valido(r["telefono"] or "")
            if numero:
                if numero in visti:
                    motivo = MOTIVO_NUMERO_DOPPIO
                else:
                    visti.add(numero)
        r["motivo"] = motivo
        r["trattenuta"] = bool(motivo)
    for r in righe:
        if r["inviato_il"]:
            r["motivo"], r["trattenuta"] = "", False
    if solo_inviabili:
        righe = [r for r in righe if not r["trattenuta"]]
    return righe


def rimuovi_da_coda(conn: sqlite3.Connection, coda_id: int) -> None:
    conn.execute("DELETE FROM code_invio WHERE id = ? AND inviato_il IS NULL", (coda_id,))
    conn.commit()


def svuota_coda(conn: sqlite3.Connection, canale: str) -> int:
    """Svuota la coda del canale (solo le voci non inviate; lo storico resta)."""
    n = conn.execute(
        "DELETE FROM code_invio WHERE canale = ? AND inviato_il IS NULL", (canale,)
    ).rowcount
    conn.commit()
    return n


def segna_coda_inviata(conn: sqlite3.Connection, canale: str) -> int:
    """Marca l'intera coda del canale come inviata oggi e registra l'esito sul
    contatto di ogni veicolo (sms_inviato / email_inviata)."""
    adesso = datetime.now().isoformat(timespec="seconds")
    # solo le voci inviabili: quelle trattenute non sono nel file esportato e
    # restano in coda (non si registra un invio mai avvenuto)
    in_coda = coda_invio(conn, canale, solo_in_coda=True, solo_inviabili=True)
    esito = "sms_inviato" if canale == "sms" else "email_inviata"
    for r in in_coda:
        conn.execute("UPDATE code_invio SET inviato_il = ? WHERE id = ?", (adesso, r["id"]))
        conn.execute(
            "INSERT INTO contatti (veicolo_id, scadenza, data_contatto, esito, note) VALUES (?, ?, ?, ?, ?)",
            (r["veicolo_id"], r["scadenza"] or "", adesso, esito, f"invio bulk {canale}"),
        )
    conn.commit()
    return len(in_coda)


def segna_righe_coda_inviate(conn: sqlite3.Connection, coda_ids: list[int], canale: str) -> int:
    """Marca come inviate ORA solo le righe di coda indicate (usata dagli invii
    automatici, che sanno esattamente quali messaggi sono davvero partiti) e
    registra l'esito sul contatto del veicolo. Idempotente: ignora gli id già
    marcati o inesistenti."""
    if not coda_ids:
        return 0
    adesso = datetime.now().isoformat(timespec="seconds")
    esito = "sms_inviato" if canale == "sms" else "email_inviata"
    n = 0
    for coda_id in coda_ids:
        r = conn.execute(
            "SELECT veicolo_id, scadenza FROM code_invio WHERE id = ? AND canale = ? AND inviato_il IS NULL",
            (coda_id, canale),
        ).fetchone()
        if not r:
            continue
        conn.execute("UPDATE code_invio SET inviato_il = ? WHERE id = ?", (adesso, coda_id))
        conn.execute(
            "INSERT INTO contatti (veicolo_id, scadenza, data_contatto, esito, note) VALUES (?, ?, ?, ?, ?)",
            (r["veicolo_id"], r["scadenza"] or "", adesso, esito, f"invio automatico {canale}"),
        )
        n += 1
    conn.commit()
    return n


# Tabelle dei dati (non di configurazione dello schema): svuotate dal reset.
TABELLE_DATI = [
    "code_invio", "contatti", "revisioni_effettuate", "revisioni_dekra", "lead_tcar", "veicoli",
    "clienti", "punti_vendita", "import_log",
    "omonimi_ignorati", "doppioni_ignorati", "varianti_ignorate",
]


def svuota_dati(conn: sqlite3.Connection) -> None:
    """Cancella tutti i dati (clienti, veicoli, storico, code, decisioni),
    lasciando intatta la struttura del database."""
    for tabella in TABELLE_DATI:
        conn.execute(f"DELETE FROM {tabella}")
    conn.commit()


def esegui_backup(percorso_db: Path) -> list[str]:
    """Copia di sicurezza del database (una al giorno, tiene le ultime 30).

    Destinazioni: dati/backup accanto al database e, se esiste il file
    dati/backup_percorso.txt, anche il percorso lì indicato (es. la cartella
    condivisa aziendale). Usa l'API di backup di SQLite: copia consistente
    anche a programma acceso."""
    from datetime import date as date_mod
    esiti = []
    if not percorso_db.exists():
        return esiti
    destinazioni = [percorso_db.parent / "backup"]
    config = percorso_db.parent / "backup_percorso.txt"
    if config.exists():
        extra = Path(config.read_text(encoding="utf-8").strip().strip('"'))
        if str(extra):
            destinazioni.append(extra)
    nome = f"revisioni_{date_mod.today().strftime('%Y%m%d')}.db"
    sorgente = sqlite3.connect(percorso_db)
    try:
        for cartella in destinazioni:
            try:
                cartella.mkdir(parents=True, exist_ok=True)
                destinazione_file = cartella / nome
                if destinazione_file.exists():
                    esiti.append(f"{cartella}: già fatto oggi")
                    continue
                dest = sqlite3.connect(destinazione_file)
                with dest:
                    sorgente.backup(dest)
                dest.close()
                # tieni solo gli ultimi 30 backup
                vecchi = sorted(cartella.glob("revisioni_*.db"))[:-30]
                for v in vecchi:
                    v.unlink(missing_ok=True)
                esiti.append(f"{cartella}: ok")
            except Exception as e:
                esiti.append(f"{cartella}: ERRORE {str(e)[:60]}")
    finally:
        sorgente.close()
    return esiti


def registra_contatto(conn: sqlite3.Connection, veicolo_id: int, scadenza: str, esito: str, note: str = "") -> None:
    conn.execute(
        "INSERT INTO contatti (veicolo_id, scadenza, data_contatto, esito, note) VALUES (?, ?, ?, ?, ?)",
        (veicolo_id, scadenza, datetime.now().isoformat(timespec="seconds"), esito, note),
    )
    conn.commit()


def registra_revisione(conn: sqlite3.Connection, veicolo_id: int, data_revisione: date, fonte: str = "operatore") -> None:
    """Registra una revisione effettuata: la prossima scadenza slitta a +2 anni.
    Se il veicolo era archiviato per mancanza di dati, ora il dato c'è: rientra."""
    conn.execute(
        "INSERT INTO revisioni_effettuate (veicolo_id, data_revisione, fonte) VALUES (?, ?, ?)",
        (veicolo_id, data_revisione.isoformat(), fonte),
    )
    conn.execute("UPDATE veicoli SET archiviato = 0 WHERE id = ?", (veicolo_id,))
    conn.commit()


def dismetti_veicolo(conn: sqlite3.Connection, veicolo_id: int) -> None:
    """Il cliente non possiede più il veicolo: esce da scadenzario e liste."""
    conn.execute("UPDATE veicoli SET attivo = 0 WHERE id = ?", (veicolo_id,))
    conn.commit()


def inserisci_veicolo_manuale(conn: sqlite3.Connection, cliente_id: int, targa: str | None,
                              telaio: str | None, marca: str, modello: str,
                              data_immatricolazione: date | None) -> int:
    """Inserisce un veicolo comunicato a voce dal cliente (fonte 'manuale')."""
    veicolo_id = conn.execute(
        """INSERT INTO veicoli (telaio, targa, marca, modello, cliente_id,
           data_immatricolazione, fonte_data, file_origine)
           VALUES (?, ?, ?, ?, ?, ?, 'manuale', 'inserimento manuale')""",
        (telaio or None, targa or None, marca, modello, cliente_id,
         _iso(data_immatricolazione)),
    ).lastrowid
    conn.commit()
    return veicolo_id


def clienti_senza_veicolo(conn: sqlite3.Connection) -> list[dict]:
    """Clienti storici rimasti senza veicolo attivo: da richiamare per capire
    che auto guidano ora — restiamo il loro fornitore di revisione.

    Ci rientrano anche i clienti che hanno PERSO il veicolo per un passaggio di
    proprietà (la scheda è passata a un altro cliente e a loro non è rimasto
    niente). Come nello scadenzario, i veicoli di punti vendita esclusi non contano.
    Ogni riga include motivo, data e fonte della dismissione dell'ultimo veicolo."""
    import re as re_mod
    righe = conn.execute("""
        SELECT c.id, c.nome, c.telefono, c.email,
               uv.marca AS v_marca, uv.modello AS v_modello,
               uv.targa AS v_targa, uv.telaio AS v_telaio,
               (SELECT k.esito || CHAR(31) || k.data_contatto || CHAR(31) || IFNULL(k.note,'')
                FROM contatti k JOIN veicoli v2 ON v2.id = k.veicolo_id
                WHERE v2.cliente_id = c.id
                  AND k.esito IN ('VENDUTA','AUTO VENDUTA','DEMOLITA','RUBATA','non_possiede_piu')
                ORDER BY k.data_contatto DESC LIMIT 1) AS dismissione,
               (SELECT p.data || CHAR(31) || IFNULL(p.fonte,'')
                FROM passaggi_proprieta p JOIN veicoli vp ON vp.id = p.veicolo_id
                LEFT JOIN punti_vendita pp ON pp.codice = vp.punto_vendita
                WHERE p.da_cliente_id = c.id AND IFNULL(vp.archiviato,0) = 0
                  AND IFNULL(pp.escluso,0) = 0
                ORDER BY p.data DESC, p.id DESC LIMIT 1) AS passaggio
        FROM clienti c
        LEFT JOIN veicoli uv ON uv.id = COALESCE(
            (SELECT v3.id FROM veicoli v3 WHERE v3.cliente_id = c.id ORDER BY v3.id DESC LIMIT 1),
            (SELECT p2.veicolo_id FROM passaggi_proprieta p2 WHERE p2.da_cliente_id = c.id
             ORDER BY p2.data DESC, p2.id DESC LIMIT 1))
        WHERE (EXISTS (SELECT 1 FROM veicoli v LEFT JOIN punti_vendita pv ON pv.codice = v.punto_vendita
                       WHERE v.cliente_id = c.id AND IFNULL(v.archiviato,0) = 0 AND IFNULL(pv.escluso,0) = 0)
               OR EXISTS (SELECT 1 FROM passaggi_proprieta p3
                          JOIN veicoli vq ON vq.id = p3.veicolo_id
                          LEFT JOIN punti_vendita pq ON pq.codice = vq.punto_vendita
                          WHERE p3.da_cliente_id = c.id AND IFNULL(vq.archiviato,0) = 0
                            AND IFNULL(pq.escluso,0) = 0))
          AND NOT EXISTS (SELECT 1 FROM veicoli v WHERE v.cliente_id = c.id AND v.attivo = 1 AND IFNULL(v.archiviato,0) = 0)
        ORDER BY c.nome
    """).fetchall()
    risultati = []
    for r in righe:
        motivo, dismesso_il, fonte = "", "", ""
        if r["dismissione"]:
            esito, data_contatto, note = r["dismissione"].split(chr(31), 2)
            motivo = esito.replace("_", " ").lower()
            dismesso_il = data_contatto[:10]
            m = re_mod.search(r"\[import ([^\]/]+)", note)
            fonte = m.group(1).strip() if m else ("operatore" if esito == "non_possiede_piu" else "")
        elif r["passaggio"]:
            data_passaggio, fonte_passaggio = r["passaggio"].split(chr(31), 1)
            motivo = "passato a un altro cliente"
            dismesso_il = data_passaggio[:10]
            fonte = fonte_passaggio
        # marca/modello a volte coincidono nei dati storici: evita "RENAULT RENAULT"
        marca, modello = (r["v_marca"] or "").strip(), (r["v_modello"] or "").strip()
        veicolo = modello if marca and marca == modello else " ".join(filter(None, [marca, modello]))
        risultati.append({
            "id": r["id"], "nome": r["nome"], "telefono": r["telefono"] or "",
            "email": r["email"] or "",
            "veicolo": veicolo, "targa": r["v_targa"] or "", "telaio": r["v_telaio"] or "",
            "motivo": motivo, "dismesso_il": dismesso_il, "fonte": fonte,
        })
    risultati.sort(key=lambda x: (x["dismesso_il"] == "", x["dismesso_il"]), reverse=False)
    return risultati
