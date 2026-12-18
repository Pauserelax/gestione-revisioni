"""Aiuti comuni per i test: database finto in cartella temporanea e dati inventati.

Nessun dato reale: nomi di fantasia, telefoni di fantasia (cellulari formalmente
validi), targhe e telai inventati. Non è un test: i test lo importano.
"""
import calendar
import sys
import threading
import urllib.parse
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from revisioni import db as database  # noqa: E402
from revisioni.telefoni import cellulare_valido  # noqa: E402

# Cellulari finti ma formalmente validi (10 cifre, niente sequenze o ripetizioni).
TELEFONI = ["3357911234", "3396210478", "3473052961", "3281746509",
            "3402957183", "3314620875", "3387201946", "3493608125"]
assert all(cellulare_valido(t) == t for t in TELEFONI), "telefoni finti non validi"


def apri_finto(cartella) -> "database.sqlite3.Connection":
    """DB vuoto in <cartella>/dati/revisioni.db (cartella temporanea del test)."""
    return database.apri_db(Path(cartella) / "dati" / "revisioni.db")


def cliente(conn, nome, telefono=None, email=None, flotta=0) -> int:
    cid = conn.execute(
        "INSERT INTO clienti (nome, telefono, email, flotta, chiave_nome) VALUES (?, ?, ?, ?, ?)",
        (nome, telefono, email, flotta, database.chiave_nome(nome))).lastrowid
    conn.commit()
    return cid


def veicolo(conn, cliente_id, targa=None, telaio=None, imm=None, pv=None, marca="RENAULT",
            modello="CLIO", fonte_data="immatricolazioni", attivo=1, archiviato=0,
            file="finto.xlsx", prop_fonte=None, prop_data=None) -> int:
    vid = conn.execute(
        """INSERT INTO veicoli (telaio, targa, marca, modello, cliente_id, data_immatricolazione,
           fonte_data, punto_vendita, file_origine, attivo, archiviato, prop_fonte, prop_data)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (telaio, targa, marca, modello, cliente_id, imm.isoformat() if imm else None,
         fonte_data, pv, file, attivo, archiviato, prop_fonte, prop_data)).lastrowid
    conn.commit()
    return vid


def fine_mese(anno, mese) -> date:
    return date(anno, mese, calendar.monthrange(anno, mese)[1])


def imm_per_scadenza(oggi: date, mesi: int, giorno: int = 10) -> date:
    """Data di immatricolazione tale che la scadenza (fine mese di imm + 4 anni)
    cada `mesi` mesi dopo il mese di `oggi` (0 = mese corrente, 2 = fase SMS)."""
    m = oggi.month - 1 + mesi
    anno, mese = oggi.year - 4 + m // 12, m % 12 + 1
    return date(anno, mese, min(giorno, calendar.monthrange(anno, mese)[1]))


def scrivi_testo(cartella, nome, testo):
    """Scrive un file di testo SMS nella cartella dati finta."""
    p = Path(cartella) / "dati" / nome
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(testo, encoding="utf-8")
    return p


TESTO_OK = ("Gentile {NOME}, la revisione della sua {MODELLO} targa {TARGA} scade entro {MESE}. "
            "Per prenotare: Officina Finta 02 0000000")


def avvia_gateway(cartella):
    """Gateway SMS finto su 127.0.0.1 (porta libera) e config_invii.txt di prova.

    Ritorna (server, ricevuti): `ricevuti` è la lista dei messaggi arrivati, come
    dict {numero, testo}. Chiudere con server.shutdown()."""
    ricevuti: list[dict] = []

    class Gateway(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            ricevuti.append({"numero": q.get("n", [""])[0], "testo": q.get("t", [""])[0]})
            self.send_response(200)
            self.send_header("Content-Length", "5")
            self.end_headers()
            self.wfile.write(b"OK ok")

    gw = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    threading.Thread(target=gw.serve_forever, daemon=True).start()
    (Path(cartella) / "dati").mkdir(parents=True, exist_ok=True)
    (Path(cartella) / "dati" / "config_invii.txt").write_text(
        "sms_url = http://127.0.0.1:%d/sms\nsms_metodo = GET\nsms_param_utente = u\nsms_param_password = p\n"
        "sms_param_numero = n\nsms_param_testo = t\nsms_utente = xx\nsms_password = yy\nsms_ok_contiene = OK\n"
        % gw.server_address[1], encoding="utf-8")
    return gw, ricevuti


class Esiti:
    """check() in stile test_invii.py: stampa ok/FAIL e conta i fallimenti."""

    def __init__(self):
        self.errori = []

    def check(self, cond, msg):
        print(("ok: " if cond else "FAIL: ") + msg)
        if not cond:
            self.errori.append(msg)

    def chiudi(self, nome="Tutti i test OK"):
        print()
        print(f"{len(self.errori)} FALLIMENTI" if self.errori else nome)
        sys.exit(1 if self.errori else 0)
