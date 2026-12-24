"""Finestra con il log del server llama.cpp in diretta (avvia_pi.bat -log, o /log in Pi).

Segue stato\\log\\router.log, che contiene anche le righe del modello caricato
(precedute dalla sua porta, es. [54723]). Toglie solo l'orologio interno di llama.cpp
per rendere le righe più corte. Si chiude da sola qualche secondo dopo lo
spegnimento del server.
"""
import os
import re
import time

import server

# "[54723] 3.07.371.561 I slot ..." -> "[54723] I slot ..."
RE_OROLOGIO = re.compile(r"^(\[\d+\] )?\d+\.\d+\.\d+\.\d+ ")
EVIDENZA = re.compile(r"tokens per second|spawning server instance with name|"
                      r"stopping|unload|error|failed", re.IGNORECASE)


def _stampa(riga: str) -> None:
    riga = RE_OROLOGIO.sub(lambda m: m.group(1) or "", riga.rstrip("\r\n"))
    if riga:
        # le righe più utili (velocità, carico/scarico, errori) in giallo
        print(f"\x1b[93m{riga}\x1b[0m" if EVIDENZA.search(riga) else riga, flush=True)


def segui(righe_iniziali: int = 40) -> int:
    os.system("")   # attiva i colori ANSI anche nella console classica di Windows
    log = server.FILE_LOG_ROUTER
    stato = server.nostro_router()
    if not stato:
        print("Il server del launcher è spento. Ultime righe del suo log:\n")
        if log.exists():
            for r in log.read_text(encoding="utf-8", errors="replace").splitlines()[-righe_iniziali:]:
                _stampa(r)
        input("\nPremi Invio per chiudere...")
        return 0

    print(f"Log del server llama.cpp ({stato['url']}) - chiudi la finestra quando vuoi.\n")
    with open(log, "r", encoding="utf-8", errors="replace") as f:
        for r in f.readlines()[-righe_iniziali:]:
            _stampa(r)
        spento_da = None
        ultimo_controllo = 0.0
        while True:
            riga = f.readline()
            if riga:
                _stampa(riga)
                continue
            time.sleep(0.3)
            if log.exists() and log.stat().st_size < f.tell():   # router riavviato: file nuovo
                f.seek(0)
            if time.time() - ultimo_controllo > 2:
                ultimo_controllo = time.time()
                if server.nostro_router():
                    spento_da = None
                elif spento_da is None:
                    spento_da = time.time()
                elif time.time() - spento_da > 4:
                    print("\nIl server si è spento: chiudo questa finestra tra 5 secondi.", flush=True)
                    time.sleep(5)
                    return 0
