"""Percorsi, scelte ricordate e piccoli aiuti comuni.

Tutti i percorsi partono dalla cartella del progetto (quella che contiene
avvia_pi.bat), così l'intera cartella si può spostare dove si vuole.
"""
import configparser
import json
import os
from pathlib import Path

NOME = "my-pi-launcher"
RADICE = Path(__file__).resolve().parent.parent
LLAMA_DIR = RADICE / "llama.cpp"
LLAMA_SERVER = LLAMA_DIR / "llama-server.exe"
FILE_MODELLI_INI = RADICE / "config" / "modelli.ini"
STATO_DIR = RADICE / "stato"
LOG_DIR = STATO_DIR / "log"
PROGETTI_DIR = RADICE / "progetti"

HOST = "127.0.0.1"
PORTA_BASE = 9931          # se è occupata da altri, il launcher usa la prima libera dopo


def leggi_ini(percorso: Path) -> configparser.ConfigParser:
    """INI con chiavi sensibili alle maiuscole; i commenti sono solo a inizio riga."""
    cp = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=None,
                                   comment_prefixes=(";", "#"), strict=False)
    cp.optionxform = str
    cp.read(percorso, encoding="utf-8-sig")
    return cp


def risolvi(percorso: str) -> Path:
    """Percorso assoluto; quelli relativi partono dalla cartella del progetto."""
    p = Path(os.path.expandvars(percorso.strip().strip('"')))
    return p if p.is_absolute() else (RADICE / p).resolve()


# ---------------------------------------------------------------- JSON
def leggi_json(percorso: Path, default):
    try:
        return json.loads(percorso.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def scrivi_json(percorso: Path, dati) -> None:
    """UTF-8 senza BOM (Node non accetta il BOM), scrittura atomica."""
    percorso.parent.mkdir(parents=True, exist_ok=True)
    tmp = percorso.with_suffix(percorso.suffix + ".tmp")
    tmp.write_text(json.dumps(dati, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, percorso)


# ---------------------------------------------------------------- scelte
# Tutto quello che si imposta nella finestra finisce qui (stato\scelte.json).
FILE_SCELTE = STATO_DIR / "scelte.json"

SCELTE_DEFAULT = {
    "cartelle_modelli": r".\modelli",   # separate da ";"
    "modello": "",
    "vram_margine": 64,                 # MiB lasciati liberi da --fit
    "blocca_condivisa": True,           # errore se il modello sconfina nella memoria GPU condivisa
    "conserva_ragionamenti": False,     # rimandare al modello i ragionamenti dei turni vecchi
    "progetto": "chat",                 # nome in progetti\ oppure percorso completo
    "progetti_esterni": [],             # cartelle di lavoro fuori da progetti\
    "resta_aperto": False,              # lasciare aperta la finestra dopo aver avviato Pi
    "finestra": {},                     # {"x", "y", "larghezza", "altezza", "massimizzata"}
    "divisione_liste": 0.5,             # quota di altezza dei progetti rispetto alle conversazioni
    "riprendi": False,                  # l'ultima volta si è ripresa una conversazione?
    # id modello -> {"ragionamento", "contesto", "accelerazione", "bozza_max", "visione"}
    "per_modello": {},
}


def leggi_scelte() -> dict:
    s = json.loads(json.dumps(SCELTE_DEFAULT))      # copia profonda
    s.update(leggi_json(FILE_SCELTE, {}))
    return s


def scrivi_scelte(s: dict) -> None:
    scrivi_json(FILE_SCELTE, {k: s[k] for k in SCELTE_DEFAULT if k in s})


def cartelle_modelli(testo: str) -> list[Path]:
    return [risolvi(c) for c in testo.split(";") if c.strip()]
