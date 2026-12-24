"""Collegamento con Pi: credenziale, estensioni, catalogo dei modelli, avvio."""
import json
import queue
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

import config

PROVIDER = "llama.cpp"
PACCHETTO = "@earendil-works/pi-coding-agent"
AGENT_DIR = Path.home() / ".pi" / "agent"
FILE_AUTH = AGENT_DIR / "auth.json"
CARTELLA_ESTENSIONI = AGENT_DIR / "extensions"
FILE_CHIAVE_WEB = AGENT_DIR / "ricerca-web.json"
FILE_POSIZIONE = AGENT_DIR / "my-pi-launcher.json"


def comando_pi() -> str | None:
    """pi.cmd installato da npm (None se Pi manca)."""
    return shutil.which("pi.cmd")


def versione_pi() -> str:
    cmd = comando_pi()
    if not cmd:
        return ""
    pacchetto = Path(cmd).parent / "node_modules" / PACCHETTO / "package.json"
    return config.leggi_json(pacchetto, {}).get("version", "versione sconosciuta")


# ------------------------------------------------- configurazione di Pi
def assicura_credenziale(url: str) -> None:
    """Scrive in auth.json la voce llama.cpp, la stessa che scrive '/login llama.cpp'.
    Le altre voci (altri provider) restano intatte.
    Formato verificato su dist/extensions/llama/provider.js di Pi. Il nostro server
    non ha chiave: 'locale' è un segnaposto che non viene controllato."""
    auth = config.leggi_json(FILE_AUTH, {})
    voce = {"type": "api_key", "key": "locale", "env": {"LLAMA_BASE_URL": url}}
    if auth.get(PROVIDER) != voce:
        auth[PROVIDER] = voce
        config.scrivi_json(FILE_AUTH, auth)


def installa_estensioni() -> None:
    """Copia pi-estensioni\\mpl-*.ts nella cartella globale delle estensioni di Pi, se diverse."""
    CARTELLA_ESTENSIONI.mkdir(parents=True, exist_ok=True)
    for sorgente in (config.RADICE / "pi-estensioni").glob("mpl-*.ts"):
        destinazione = CARTELLA_ESTENSIONI / sorgente.name
        nuovo = sorgente.read_bytes()
        if not destinazione.exists() or destinazione.read_bytes() != nuovo:
            destinazione.write_bytes(nuovo)
    # Le estensioni (es. il comando /log) devono sapere dove sta il launcher
    if config.leggi_json(FILE_POSIZIONE, {}).get("radice") != str(config.RADICE):
        config.scrivi_json(FILE_POSIZIONE, {"radice": str(config.RADICE)})


def ricerca_web_configurata() -> bool:
    chiave = config.leggi_json(FILE_CHIAVE_WEB, {}).get("tavily_api_key", "")
    return isinstance(chiave, str) and chiave.strip().startswith("tvly-")


def imposta_chiave_web(chiave: str) -> None:
    config.scrivi_json(FILE_CHIAVE_WEB, {"tavily_api_key": chiave.strip()})


# ------------------------------------------------- domande a Pi
def chiedi_a_pi(cartella: Path, model_id: str, contesto_atteso: int, timeout=40) -> dict:
    """Aggiorna il catalogo di Pi e chiede a Pi stesso come vede il modello.

    Perché non 'pi update --models': in Pi 1.10 quel comando non carica le estensioni,
    e il provider llama.cpp è un'estensione, quindi il suo catalogo non si aggiorna.
    In modalità RPC invece Pi carica le estensioni e aggiorna i cataloghi all'avvio
    (salvandoli in models-store.json, che userà anche il Pi interattivo).
    Ritorna {"contesto": N, "livelli": [...]}."""
    proc = subprocess.Popen([comando_pi(), "--mode", "rpc", "--no-session"], cwd=str(cartella),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, encoding="utf-8", errors="replace",
                            creationflags=subprocess.CREATE_NO_WINDOW)
    righe: queue.Queue = queue.Queue()
    threading.Thread(target=lambda: [righe.put(r) for r in proc.stdout], daemon=True).start()
    contatore = iter(range(1, 10 ** 6))

    def comando(dati: dict) -> dict:
        dati["id"] = f"mpl-{next(contatore)}"
        proc.stdin.write(json.dumps(dati) + "\n")
        proc.stdin.flush()
        fine = time.time() + 15
        while time.time() < fine:
            try:
                r = json.loads(righe.get(timeout=0.5))
            except (queue.Empty, ValueError):
                continue
            if r.get("type") == "response" and r.get("id") == dati["id"]:
                if not r.get("success"):
                    raise RuntimeError(f"Pi ha risposto con errore a {dati['type']}: {r.get('error')}")
                return r.get("data") or {}
        raise RuntimeError(f"Pi non risponde al comando {dati['type']}")

    try:
        # Il catalogo si aggiorna in background: aspetta che il modello compaia
        # con il contesto reale del server.
        fine = time.time() + timeout
        voce = None
        while time.time() < fine:
            modelli = comando({"type": "get_available_models"}).get("models", [])
            voce = next((m for m in modelli if m["provider"] == PROVIDER and m["id"] == model_id), None)
            if voce and voce.get("contextWindow") == contesto_atteso:
                break
            time.sleep(1)
        if not voce:
            raise RuntimeError(f"Pi non vede il modello {model_id}")
        comando({"type": "set_model", "provider": PROVIDER, "modelId": model_id})
        livelli = comando({"type": "get_available_thinking_levels"}).get("levels", [])
        stato = comando({"type": "get_state"})
        return {"contesto": (stato.get("model") or voce).get("contextWindow"), "livelli": livelli}
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)


# ------------------------------------------------- avvio
def argomenti_pi(model_id: str, livello: str, conversazione: Path | None) -> list[str]:
    args = ["--provider", PROVIDER, "--model", model_id, "--thinking", livello]
    if conversazione:
        args += ["--session", str(conversazione)]
    return args


def apri_pi(cartella: Path, model_id: str, livello: str, conversazione: Path | None,
            conserva_ragionamenti: bool) -> int:
    """Apre Pi in una nuova finestra di Windows Terminal (consigliato dalla doc di Pi),
    oppure in una console normale se Windows Terminal non c'è.
    Ritorna il PID del cmd.exe che ospita Pi: quando esce (Pi chiuso con /quit o
    Ctrl+D, oppure finestra chiusa con la X) il server può essere spento.
    'cmd /c' chiude la finestra all'uscita di Pi; '|| pause' la tiene aperta solo
    se Pi esce con un errore, così il messaggio resta leggibile."""
    segno = "MPL_SESSIONE=" + uuid.uuid4().hex
    comando = ["cmd", "/c", "set", segno + "&", "set", f"MPL_CONSERVA={int(conserva_ragionamenti)}&",
               comando_pi(), *argomenti_pi(model_id, livello, conversazione), "||", "pause"]
    wt = shutil.which("wt.exe")
    if not wt:
        return subprocess.Popen(comando, cwd=str(cartella), creationflags=subprocess.CREATE_NEW_CONSOLE).pid
    subprocess.Popen([wt, "-w", "new", "--title", f"Pi - {model_id}", "-d", str(cartella), *comando])
    # Windows Terminal avvia il cmd per conto suo (non è nostro figlio): lo ritroviamo
    # dal segno unico nella sua riga di comando.
    cerca = ("Get-CimInstance Win32_Process -Filter \"Name='cmd.exe'\" | "
             f"Where-Object {{ $_.CommandLine -like '*{segno}*' }} | ForEach-Object ProcessId")
    for _ in range(40):
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cerca],
                             capture_output=True, text=True, stdin=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout.split()
        if out:
            return int(out[0])
        time.sleep(0.5)
    raise RuntimeError("Pi è stato aperto ma non trovo la sua finestra: il server si spegnerà "
                       "quando chiudi il launcher.")
