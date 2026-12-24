"""Chi sta usando il nostro server, e spegnimento quando non lo usa più nessuno.

Ogni "utilizzatore" (il launcher mentre lavora, ogni finestra di Pi aperta) viene
registrato in stato\\sessioni.json. Per ognuno parte un guardiano invisibile
(guardiano.py) che aspetta la sua fine: quando l'ultimo utilizzatore è uscito, in
qualunque modo (anche chiudendo la finestra con la X), il guardiano ferma il server
e RAM e VRAM tornano libere.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

import config
import processi

FILE_SESSIONI = config.STATO_DIR / "sessioni.json"
FILE_LUCCHETTO = config.STATO_DIR / "sessioni.lock"
FILE_LOG = config.LOG_DIR / "guardiano.log"


def log(testo: str) -> None:
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    with open(FILE_LOG, "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + testo + "\n")


class _Lucchetto:
    """Un processo alla volta modifica le sessioni o ferma il server."""
    def __enter__(self):
        config.STATO_DIR.mkdir(parents=True, exist_ok=True)
        for _ in range(240):                     # fino a 60 s (lo spegnimento ne dura ~2)
            try:
                os.close(os.open(FILE_LUCCHETTO, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return self
            except (FileExistsError, PermissionError):
                try:                             # lucchetto rimasto da un processo morto
                    if time.time() - FILE_LUCCHETTO.stat().st_mtime > 90:
                        FILE_LUCCHETTO.unlink(missing_ok=True)
                except OSError:
                    pass
                time.sleep(0.25)
        raise RuntimeError(f"{FILE_LUCCHETTO} bloccato: cancellalo se nessun launcher è aperto.")

    def __exit__(self, *_):
        FILE_LUCCHETTO.unlink(missing_ok=True)


def utilizzatori() -> list[dict]:
    """[{"pid", "creato", "tipo": "launcher"|"pi", "modello", "cartella", "conversazione"}] ancora vivi."""
    return [v for v in config.leggi_json(FILE_SESSIONI, [])
            if processi.creazione(int(v["pid"])) == v["creato"]]


def conversazione_aperta(file: Path, cartella: Path) -> str:
    """"si" se un Pi aperto è partito da questa conversazione; "forse" se è stata scritta mentre
    un Pi era aperto nello stesso progetto (una conversazione nuova, o ripresa da dentro Pi:
    il launcher non sa quale file stia usando); altrimenti ""."""
    aperti = [u for u in utilizzatori() if u["tipo"] == "pi" and u.get("cartella") == str(cartella)]
    if any(u.get("conversazione") == str(file) for u in aperti):
        return "si"
    scritta = file.stat().st_mtime
    # "creato" è un FILETIME di Windows: decimi di microsecondo dal 1601
    return "forse" if any(scritta > u["creato"] / 1e7 - 11644473600 for u in aperti) else ""


def sorveglia(pid: int, tipo: str, modello: str = "", cartella: str = "", conversazione: str = "") -> None:
    """Registra un utilizzatore del server e avvia il suo guardiano."""
    creato = processi.creazione(pid)
    if creato is None:
        raise RuntimeError(f"Il processo {pid} ({tipo}) non è più attivo.")
    with _Lucchetto():
        voci = utilizzatori()
        gia_presente = any(v["pid"] == pid for v in voci)
        voci = [v for v in voci if v["pid"] != pid]
        voci.append({"pid": pid, "creato": creato, "tipo": tipo, "modello": modello,
                     "cartella": cartella, "conversazione": conversazione})
        config.scrivi_json(FILE_SESSIONI, voci)
    if gia_presente:
        return
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    eseguibile = pythonw if pythonw.exists() else Path(sys.executable)
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    subprocess.Popen([str(eseguibile), "-E", "-s", str(Path(__file__).with_name("guardiano.py")),
                      str(pid), str(creato), tipo],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=flags, close_fds=True)


def fine_utilizzo(pid: int, tipo: str) -> None:
    """Toglie un utilizzatore e, se non resta nessuno, ferma il server."""
    import server
    with _Lucchetto():
        voci = [v for v in utilizzatori() if v["pid"] != pid]
        config.scrivi_json(FILE_SESSIONI, voci)
        if voci:
            log(f"{tipo} {pid} ha finito; restano: " + ", ".join(f"{v['tipo']} {v['pid']}" for v in voci))
            return
        stato = server.nostro_router()
        if stato:
            log(f"{tipo} {pid} ha finito; nessun altro utilizzatore: fermo il server (PID {stato['pid']}).")
            server.ferma_router()
            log("server fermato.")
