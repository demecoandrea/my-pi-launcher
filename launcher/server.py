"""Gestione del NOSTRO router llama.cpp.

Regola di sicurezza: si termina un processo solo se è quello registrato in
stato\\server.json (PID e ora di creazione) E il suo eseguibile è quello in
llama.cpp\\ del launcher. I llama-server di altri programmi non vengono mai toccati.
"""
import json
import socket
import subprocess
import time
import urllib.parse
import urllib.request

import config
import modelli
import processi

FILE_SERVER = config.STATO_DIR / "server.json"
FILE_PRESET = config.STATO_DIR / "preset.ini"
FILE_LOG_ROUTER = config.LOG_DIR / "router.log"


class ErroreServer(Exception):
    pass


# ------------------------------------------------- HTTP
def _richiesta(url: str, dati=None, timeout=10):
    corpo = None if dati is None else json.dumps(dati).encode()
    req = urllib.request.Request(url, data=corpo, method="POST" if corpo is not None else "GET",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def raggiungibile(url: str) -> bool:
    try:
        return _richiesta(url + "/health", timeout=2).get("status") == "ok"
    except (OSError, ValueError):
        return False


def elenco(url: str, ricarica=False) -> dict:
    """GET /models -> {id: voce}. ricarica=True rilegge il preset (?reload=1)."""
    dati = _richiesta(url + "/models" + ("?reload=1" if ricarica else ""), timeout=30)
    return {m["id"]: m for m in dati.get("data", [])}


def props(url: str, model_id: str) -> dict:
    return _richiesta(url + "/props?model=" + urllib.parse.quote(model_id, safe=""), timeout=30)


def contesto_reale(p: dict) -> int:
    return int((p.get("default_generation_settings") or {}).get("n_ctx") or 0)


def scarica(url: str, model_id: str) -> None:
    _richiesta(url + "/models/unload?wait=1", {"model": model_id}, timeout=120)


# ------------------------------------------------- processo del router
def nostro_router() -> dict | None:
    """{"pid", "creato", "porta", "url", "args"} del nostro router, se è vivo ed è davvero lui."""
    stato = config.leggi_json(FILE_SERVER, None)
    if not stato:
        return None
    pid = int(stato["pid"])
    if (processi.creazione(pid) == stato.get("creato")
            and processi.stesso_file(processi.percorso(pid), config.LLAMA_SERVER)):
        return stato
    FILE_SERVER.unlink(missing_ok=True)      # PID morto o riusato da altri: dimentica
    return None


def istanze(pid_router: int) -> list[int]:
    """PID dei processi figli del router (i modelli caricati)."""
    return [pid for pid, padre, nome in processi.elenco()
            if padre == pid_router and nome.lower() == config.LLAMA_SERVER.name]


def ferma_router() -> None:
    stato = nostro_router()
    if not stato:
        return
    pid = int(stato["pid"])
    da_aspettare = {p: processi.creazione(p) for p in [pid] + istanze(pid)}
    # /T chiude anche le istanze figlie (i modelli caricati) di questo router
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    FILE_SERVER.unlink(missing_ok=True)
    for p, creato in da_aspettare.items():   # finché non sono usciti la VRAM non è libera
        if creato is not None:
            processi.aspetta_fine(p, creato)


def _porta_libera() -> int:
    for porta in range(config.PORTA_BASE, config.PORTA_BASE + 50):
        with socket.socket() as s:
            # senza SO_REUSEADDR: su Windows permetterebbe di "rubare" una porta in uso
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                s.bind((config.HOST, porta))
                return porta
            except OSError:
                continue
    raise ErroreServer(f"Nessuna porta libera da {config.PORTA_BASE} in poi.")


def avvia_router(scrivi=print) -> str:
    """Avvia il router (se non è già attivo il nostro). Ritorna il suo indirizzo."""
    args = [str(config.LLAMA_SERVER), "--host", config.HOST,
            "--models-preset", str(FILE_PRESET),
            "--models-max", "1",          # un modello alla volta
            "--no-models-autoload",       # si carica solo quando lo chiediamo noi
            "--no-webui"]
    stato = nostro_router()
    if stato:
        if stato["args"] == args and raggiungibile(stato["url"]):
            return stato["url"]
        ferma_router()
    porta = _porta_libera()
    url = f"http://{config.HOST}:{porta}"
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    scrivi(f"Avvio llama.cpp su {url} ...")
    # Processo staccato: resta attivo dopo la chiusura del launcher
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    with open(FILE_LOG_ROUTER, "w", encoding="utf-8") as log:
        p = subprocess.Popen(args + ["--port", str(porta)], cwd=str(config.LLAMA_DIR), stdout=log,
                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             env=modelli.ambiente_pulito(), creationflags=flags)
    config.scrivi_json(FILE_SERVER, {"pid": p.pid, "creato": processi.creazione(p.pid),
                                     "porta": porta, "url": url, "args": args})
    for _ in range(60):
        if raggiungibile(url):
            return url
        if p.poll() is not None:
            break
        time.sleep(0.5)
    ferma_router()
    raise ErroreServer(f"llama.cpp non è partito. Ultime righe di {FILE_LOG_ROUTER}:\n{coda(FILE_LOG_ROUTER)}")


def coda(percorso, n=15) -> str:
    try:
        return "\n".join(percorso.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
    except OSError:
        return "(log non disponibile)"


# ------------------------------------------------- caricamento
def modello_caricato() -> str:
    """Id del modello caricato ora sul nostro server ('' se nessuno)."""
    stato = nostro_router()
    if stato:
        try:
            for mid, v in elenco(stato["url"]).items():
                if v["status"]["value"] in ("loaded", "loading", "sleeping"):
                    return mid
        except (OSError, ValueError):
            pass
    return ""


def carica(url: str, model_id: str, scrivi=print, timeout=900) -> None:
    """Rilegge il preset, scarica gli altri modelli, carica model_id e aspetta.
    Se le opzioni del modello sono cambiate (es. contesto), il router lo ha già
    scaricato con ?reload=1 e qui viene ricaricato con le nuove."""
    voci = elenco(url, ricarica=True)
    if model_id not in voci:
        raise ErroreServer(f"Il server non conosce il modello {model_id}.")
    for mid, v in voci.items():
        if mid != model_id and v["status"]["value"] in ("loaded", "loading", "sleeping"):
            scrivi(f"Scarico {mid} ...")
            scarica(url, mid)
    if voci[model_id]["status"]["value"] in ("loaded", "sleeping"):
        scrivi(f"{model_id} è già caricato con queste impostazioni.")
        return
    scrivi(f"Carico {model_id} ...")
    inizio = time.time()
    _richiesta(url + "/models/load", {"model": model_id}, timeout=60)
    while time.time() - inizio < timeout:
        time.sleep(1)
        stato = elenco(url)[model_id]["status"]
        if stato["value"] == "loaded":
            scrivi(f"Caricato in {time.time() - inizio:.0f} s.")
            return
        if stato["value"] == "unloaded" and stato.get("failed"):
            raise ErroreServer(f"Caricamento di {model_id} fallito. Ultime righe del log:\n" +
                               coda(config.LOG_DIR / f"{model_id}.log"))
    raise ErroreServer(f"{model_id}: caricamento non finito dopo {timeout} s.")


# Se la VRAM non basta, il driver NVIDIA su Windows sposta in silenzio una parte
# del modello nella "memoria GPU condivisa" (RAM di sistema vista dalla GPU):
# il caricamento riesce ma la velocità crolla (misurato: 47 -> 5 token/s).
# Un processo sano usa ~100 MiB di condivisa (buffer di appoggio); oltre la soglia
# vuol dire che il modello è sconfinato.
SOGLIA_CONDIVISA_MIB = 512
