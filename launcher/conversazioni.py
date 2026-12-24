"""Progetti (cartelle di lavoro) e conversazioni di Pi già fatte in ognuno.

Pi salva ogni conversazione in un file JSONL in
    ~/.pi/agent/sessions/--<percorso con - al posto di \\ / :>--/
(formato in docs/session-format.md di Pi). Qui si leggono soltanto.
"""
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import config

SESSIONI_PI = Path.home() / ".pi" / "agent" / "sessions"


@dataclass
class Conversazione:
    file: Path
    titolo: str              # nome dato con /name, altrimenti il primo messaggio
    modificata: datetime
    messaggi: int            # messaggi scritti dall'utente
    modello: str


def _testo(contenuto) -> str:
    if isinstance(contenuto, list):
        contenuto = " ".join(b.get("text", "") for b in contenuto if isinstance(b, dict) and b.get("type") == "text")
    return " ".join(str(contenuto or "").split())


def _leggi(f: Path) -> Conversazione | None:
    nome = primo = modello = ""
    messaggi = 0
    with open(f, encoding="utf-8", errors="replace") as righe:
        for riga in righe:
            inizio = riga[:400]          # le righe possono essere enormi: si apre solo ciò che serve
            if not any(s in inizio for s in ('"role":"user"', '"type":"model_change"', '"type":"session_info"')):
                continue
            try:
                d = json.loads(riga)
            except ValueError:
                continue                 # ultima riga scritta a metà
            if d.get("type") == "session_info":
                nome = d.get("name") or ""
            elif d.get("type") == "model_change":
                modello = d.get("modelId") or modello
            elif (d.get("message") or {}).get("role") == "user":
                messaggi += 1
                primo = primo or _testo(d["message"].get("content"))
    if not messaggi:
        return None                      # Pi aperto e chiuso senza scrivere nulla
    return Conversazione(f, nome or primo or "(senza testo)", datetime.fromtimestamp(f.stat().st_mtime),
                         messaggi, modello)


def conversazioni(cartella: Path) -> list[Conversazione]:
    """Conversazioni fatte in quella cartella, dalla più recente."""
    # Stessa regola di Pi (session-manager.js, getDefaultSessionDirPath)
    nome = re.sub(r"[/\\:]", "-", re.sub(r"^[/\\]", "", str(cartella)))
    trovate = []
    for f in (SESSIONI_PI / f"--{nome}--").glob("*.jsonl"):
        try:
            c = _leggi(f)
        except OSError:
            continue
        if c:
            trovate.append(c)
    return sorted(trovate, key=lambda c: c.modificata, reverse=True)


def quando(d: datetime) -> str:
    giorni = (datetime.now().date() - d.date()).days
    if giorni == 0:
        return f"oggi {d:%H:%M}"
    if giorni == 1:
        return f"ieri {d:%H:%M}"
    return f"{d:%d/%m %H:%M}" if d.year == datetime.now().year else f"{d:%d/%m/%Y}"


# ------------------------------------------------- progetti
def percorso_progetto(nome: str) -> Path:
    """Solo un nome -> progetti\\<nome>; altrimenti il percorso indicato."""
    nome = nome.strip().strip('"') or "chat"
    if not any(s in nome for s in "\\/:"):
        return config.PROGETTI_DIR / nome
    return config.risolvi(nome)


def progetti(esterni: list[str]) -> list[str]:
    """Nomi delle cartelle in progetti\\, più quelle esterne aggiunte a mano."""
    (config.PROGETTI_DIR / "chat").mkdir(parents=True, exist_ok=True)
    interni = sorted((p.name for p in config.PROGETTI_DIR.iterdir() if p.is_dir()), key=str.lower)
    return interni + [e for e in esterni if Path(e).is_dir()]


def nome_progetto(cartella: Path) -> str:
    """Come ricordare una cartella: il solo nome se sta in progetti\\, altrimenti il percorso."""
    cartella = cartella.resolve()
    return cartella.name if cartella.parent == config.PROGETTI_DIR.resolve() else str(cartella)
