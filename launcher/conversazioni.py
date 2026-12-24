"""Progetti (cartelle di lavoro) e conversazioni di Pi già fatte in ognuno.

Pi salva ogni conversazione in un file JSONL in
    ~/.pi/agent/sessions/--<percorso con - al posto di \\ / :>--/
(formato in docs/session-format.md di Pi). Un file per conversazione,
senza altri dati collegati: eliminarla vuol dire togliere quel file.
"""
import ctypes
import json
import re
from ctypes import wintypes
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
    ultimo: str = ""         # ultimo messaggio dell'utente
    token: int = 0           # contesto occupato dopo l'ultima risposta (contato dal server)


def _testo(contenuto) -> str:
    if isinstance(contenuto, list):
        contenuto = " ".join(b.get("text", "") for b in contenuto if isinstance(b, dict) and b.get("type") == "text")
    return " ".join(str(contenuto or "").split())


def _token(risposte: list[str]) -> int:
    """Token dell'ultima risposta riuscita, contati come fa Pi (compaction.js, calculateContextTokens)."""
    for riga in reversed(risposte):
        try:
            m = json.loads(riga)["message"]
        except (ValueError, KeyError):
            continue
        u = m.get("usage") or {}
        n = u.get("totalTokens") or sum(u.get(k) or 0 for k in ("input", "output", "cacheRead", "cacheWrite"))
        if n and m.get("stopReason") not in ("aborted", "error"):
            return n
    return 0


def _leggi(f: Path) -> Conversazione | None:
    nome = primo = ultimo = modello = ""
    messaggi = 0
    risposte: list[str] = []             # righe delle risposte: si apre solo l'ultima valida
    with open(f, encoding="utf-8", errors="replace") as righe:
        for riga in righe:
            inizio = riga[:400]          # le righe possono essere enormi: si apre solo ciò che serve
            if '"role":"assistant"' in inizio:
                risposte.append(riga)
                continue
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
                ultimo = _testo(d["message"].get("content")) or ultimo
                primo = primo or ultimo
    if not messaggi:
        return None                      # Pi aperto e chiuso senza scrivere nulla
    return Conversazione(f, nome or primo or "(senza testo)", datetime.fromtimestamp(f.stat().st_mtime),
                         messaggi, modello, ultimo, _token(risposte))


_lette: dict[Path, tuple] = {}           # file -> (data e dimensione, conversazione): si rilegge solo se cambia


def _leggi_se_cambiata(f: Path) -> Conversazione | None:
    st = f.stat()
    firma = (st.st_mtime_ns, st.st_size)
    if f not in _lette or _lette[f][0] != firma:
        _lette[f] = (firma, _leggi(f))
    return _lette[f][1]


def conversazioni(cartella: Path) -> list[Conversazione]:
    """Conversazioni fatte in quella cartella, dalla più recente."""
    # Stessa regola di Pi (session-manager.js, getDefaultSessionDirPath)
    nome = re.sub(r"[/\\:]", "-", re.sub(r"^[/\\]", "", str(cartella)))
    trovate = []
    for f in (SESSIONI_PI / f"--{nome}--").glob("*.jsonl"):
        try:
            c = _leggi_se_cambiata(f)
        except OSError:
            continue
        if c:
            trovate.append(c)
    return sorted(trovate, key=lambda c: c.modificata, reverse=True)


class _Operazione(ctypes.Structure):         # SHFILEOPSTRUCTW
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p),
                ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def elimina(c: Conversazione) -> None:
    """Sposta il file della conversazione nel Cestino di Windows."""
    file = c.file.resolve()
    if file.suffix != ".jsonl" or SESSIONI_PI.resolve() not in file.parents:
        raise OSError(f"{file} non è una conversazione di Pi.")
    percorso = ctypes.create_unicode_buffer(str(file) + "\0")     # elenco chiuso da un doppio zero
    op = _Operazione(wFunc=3, pFrom=ctypes.addressof(percorso),   # 3 = FO_DELETE
                     # Cestino; niente domande, finestre o errori di Windows; avvisa se il Cestino non c'è
                     fFlags=0x40 | 0x10 | 0x4 | 0x400 | 0x4000)
    esito = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if esito or op.fAnyOperationsAborted or file.exists():
        raise OSError(f"Windows non ha spostato nel Cestino {file.name} (codice {esito}).")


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
