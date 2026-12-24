"""Cosa manca su questo PC, e scaricamento / aggiornamento di llama.cpp.

Le release stabili di llama.cpp (vX.Y.Z) contengono solo nightly-tag.txt, con il nome
della build (bNNNNN) che ha i file veri. Si usa la build CUDA ufficiale per Windows
più alta che il driver NVIDIA sa far girare; ogni file viene verificato con lo SHA-256
pubblicato da GitHub, e la nuova versione prende il posto della vecchia solo dopo
essersi avviata.

Per scaricare si usa curl.exe, incluso in Windows: i firewall "a consenso" di solito
lo lasciano passare, mentre bloccherebbero in silenzio Python.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

import config
import modelli
import pi
import server
import sessioni

API = "https://api.github.com/repos/ggml-org/llama.cpp/releases/"
FILE_VERSIONE = config.LLAMA_DIR / "versione.txt"
NUOVO, VECCHIO = config.RADICE / "llama.cpp.nuovo", config.RADICE / "llama.cpp.vecchio"


class ErroreAggiornamento(Exception):
    pass


# ------------------------------------------------- programmi necessari
@dataclass
class Mancanza:
    nome: str
    comando: str = ""        # comando che lo installa ("" = ci pensa un pulsante a parte)


def mancanze() -> list[Mancanza]:
    m = []
    programmi = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    if not shutil.which("node"):
        m.append(Mancanza("Node.js", "winget install -e --id OpenJS.NodeJS.LTS"))
    if not (shutil.which("git") or (programmi / "Git" / "bin" / "bash.exe").exists()):
        m.append(Mancanza("Git (Pi usa Git Bash)", "winget install -e --id Git.Git"))
    if not pi.comando_pi():
        m.append(Mancanza("Pi", f"npm install -g {pi.PACCHETTO}"))
    if not config.LLAMA_SERVER.exists():
        m.append(Mancanza("llama.cpp"))
    return m


def esegui_in_console(comandi: list[str]) -> None:
    """Esegue i comandi in una console visibile, che resta aperta alla fine."""
    # Node appena installato non è ancora nel PATH di questa sessione: lo aggiungiamo per npm
    righe = ["@echo off", "chcp 65001 >nul", r'set "PATH=%PATH%;%ProgramFiles%\nodejs"']
    for c in comandi:
        righe += [f"echo ^> {c}", f"call {c}", "echo."]
    righe += ["echo Finito. Chiudi questa finestra, poi chiudi e riapri il launcher.", "pause"]
    script = config.STATO_DIR / "installa-programmi.bat"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("\r\n".join(righe) + "\r\n", encoding="utf-8", newline="")
    subprocess.Popen(["cmd", "/c", str(script)], creationflags=subprocess.CREATE_NEW_CONSOLE)


# ------------------------------------------------- GitHub
def _curl(*args, timeout=60) -> bytes:
    r = subprocess.run(["curl.exe", "-sSL", "--fail", "-A", config.NOME, *args], capture_output=True,
                       timeout=timeout, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    if r.returncode:
        raise ErroreAggiornamento("Download non riuscito: " + r.stderr.decode(errors="replace").strip() +
                                  "\nControlla la connessione e che il firewall lasci uscire curl.exe.")
    return r.stdout


def _release(quale: str) -> dict:
    return json.loads(_curl(API + quale))


def aggiornamento_disponibile() -> str:
    """Es. 'v1.3.0' se c'è una release stabile diversa da quella installata, altrimenti ''."""
    try:
        installata = FILE_VERSIONE.read_text(encoding="utf-8-sig").split()[0]
        ultima = _release("latest")["tag_name"]
    except (OSError, IndexError, ValueError, KeyError, ErroreAggiornamento, subprocess.SubprocessError):
        return ""            # niente rete o llama.cpp non installato: nessun avviso
    return ultima if ultima != installata else ""


def _scegli_file(build: str, assets: list[dict], cuda_driver: int) -> tuple[str, list[dict]]:
    """(versione CUDA, [zip di llama.cpp, zip delle librerie CUDA])."""
    nomi = {a["name"]: a for a in assets}
    versioni = [m[1] for n in nomi
                if (m := re.fullmatch(rf"llama-{re.escape(build)}-bin-win-cuda-([\d.]+)-x64\.zip", n))
                and f"cudart-llama-bin-win-cuda-{m[1]}-x64.zip" in nomi
                and int(m[1].split(".")[0]) <= cuda_driver]
    if not versioni:
        raise ErroreAggiornamento(f"La build {build} non ha una versione CUDA adatta al driver NVIDIA installato "
                                  f"(CUDA {cuda_driver}). Aggiorna il driver.")
    v = max(versioni, key=lambda x: [int(n) for n in x.split(".")])
    return v, [nomi[f"llama-{build}-bin-win-cuda-{v}-x64.zip"], nomi[f"cudart-llama-bin-win-cuda-{v}-x64.zip"]]


def _scarica(asset: dict, destinazione: Path, scrivi) -> None:
    totale = asset["size"]
    scrivi(f"Scarico {asset['name']} ({totale / 2 ** 20:.0f} MB) ...")
    p = subprocess.Popen(["curl.exe", "-sSL", "--fail", "-A", config.NOME, "-o", str(destinazione),
                          asset["browser_download_url"]], stdin=subprocess.DEVNULL, stderr=subprocess.PIPE,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    prossimo = 25
    while p.poll() is None:
        time.sleep(0.5)
        fatto = 100 * destinazione.stat().st_size / totale if destinazione.exists() else 0
        if prossimo <= fatto < 100:
            scrivi(f"  {fatto:.0f}%")
            prossimo += 25
    if p.returncode:
        raise ErroreAggiornamento("Download non riuscito: " + p.stderr.read().decode(errors="replace").strip())
    atteso = (asset.get("digest") or "").removeprefix("sha256:")
    with open(destinazione, "rb") as f:
        trovato = hashlib.file_digest(f, "sha256").hexdigest()
    if not atteso or trovato != atteso:
        raise ErroreAggiornamento(f"{asset['name']}: lo SHA-256 non corrisponde a quello di GitHub. File scartato.")


def installa_llama(cuda_driver: int, scrivi=print) -> None:
    """Scarica l'ultima release stabile e la mette in llama.cpp\\."""
    if not cuda_driver:
        raise ErroreAggiornamento("Non trovo una GPU NVIDIA con il suo driver.")
    if any(u["tipo"] == "pi" for u in sessioni.utilizzatori()):
        raise ErroreAggiornamento("Ci sono finestre di Pi aperte: chiudile e riprova.")
    stabile = _release("latest")
    tag = next((a for a in stabile["assets"] if a["name"] == "nightly-tag.txt"), None)
    if tag:
        build = _curl(tag["browser_download_url"]).decode().strip()
        if not re.fullmatch(r"b\d+", build):
            raise ErroreAggiornamento(f"nightly-tag.txt inatteso: {build!r}")
        assets = _release(f"tags/{build}")["assets"]
    else:
        build, assets = stabile["tag_name"], stabile["assets"]
    cuda, file = _scegli_file(build, assets, cuda_driver)
    scrivi(f"llama.cpp {stabile['tag_name']} ({build}), CUDA {cuda}")

    shutil.rmtree(NUOVO, ignore_errors=True)
    NUOVO.mkdir()
    try:
        for asset in file:
            zip_ = NUOVO / asset["name"]
            _scarica(asset, zip_, scrivi)
            with zipfile.ZipFile(zip_) as z:
                z.extractall(NUOVO)
            zip_.unlink()
        scrivi("Controllo che si avvii ...")
        r = subprocess.run([str(NUOVO / config.LLAMA_SERVER.name), "--version"], capture_output=True, text=True,
                           errors="replace", timeout=60, env=modelli.ambiente_pulito(), stdin=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        if r.returncode:
            raise ErroreAggiornamento("La nuova versione non si avvia:\n" + (r.stderr or r.stdout)[-500:])
        (NUOVO / "versione.txt").write_text(f"{stabile['tag_name']} {build} CUDA {cuda}\n", encoding="utf-8")

        server.ferma_router()          # solo il nostro: la sua cartella sta per cambiare
        shutil.rmtree(VECCHIO, ignore_errors=True)
        if config.LLAMA_DIR.exists():
            config.LLAMA_DIR.rename(VECCHIO)
        NUOVO.rename(config.LLAMA_DIR)
    finally:
        shutil.rmtree(NUOVO, ignore_errors=True)
    shutil.rmtree(VECCHIO, ignore_errors=True)
    scrivi("Fatto: llama.cpp è pronto.")
