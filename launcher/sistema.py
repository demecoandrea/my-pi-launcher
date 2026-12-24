"""Informazioni sul PC: CPU, RAM, GPU NVIDIA (tramite NVML, la libreria del driver),
e altri programmi llama.cpp in esecuzione."""
import ctypes
import json
import re
import subprocess
import threading
import time
import winreg
from ctypes import wintypes
from pathlib import Path

import config
import processi
import server


# ------------------------------------------------- CPU e RAM
def nome_cpu() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return " ".join(winreg.QueryValueEx(k, "ProcessorNameString")[0].split())
    except OSError:
        return "CPU sconosciuta"


class _Memoria(ctypes.Structure):            # MEMORYSTATUSEX
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD)] + [
        (n, ctypes.c_ulonglong) for n in ("totale", "libera", "p1", "p2", "v1", "v2", "v3")]


def ram() -> dict:
    """{"totale", "usata", "libera"} in byte."""
    m = _Memoria()
    m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return {"totale": m.totale, "usata": m.totale - m.libera, "libera": m.libera}


# ------------------------------------------------- GPU
class _MemoriaGpu(ctypes.Structure):         # nvmlMemory_v2_t
    _fields_ = [("version", ctypes.c_uint)] + [
        (n, ctypes.c_ulonglong) for n in ("totale", "riservata", "libera", "usata")]


class _Uso(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memoria", ctypes.c_uint)]


class Gpu:
    """Prima GPU NVIDIA. Se non c'è (o manca il driver) presente = False."""
    def __init__(self):
        self.presente, self.nome, self.driver, self.cuda = False, "", "", 0
        try:
            self._n = ctypes.WinDLL("nvml.dll")
            self._h = ctypes.c_void_p()
            if self._n.nvmlInit_v2() or self._n.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(self._h)):
                return
            buf = ctypes.create_string_buffer(96)
            self._n.nvmlDeviceGetName(self._h, buf, 96)
            self.nome = buf.value.decode(errors="replace")
            self._n.nvmlSystemGetDriverVersion(buf, 80)
            self.driver = buf.value.decode(errors="replace")
            v = ctypes.c_int()
            self._n.nvmlSystemGetCudaDriverVersion_v2(ctypes.byref(v))
            self.cuda = v.value // 1000      # versione CUDA massima del driver (es. 13)
            self.presente = True
        except (OSError, AttributeError):
            pass

    def stato(self) -> dict:
        """{"totale", "usata", "libera"} in byte, {"uso"} in %, {"gradi"}."""
        if not self.presente:
            return {}
        m, u, t = _MemoriaGpu(), _Uso(), ctypes.c_uint()
        m.version = ctypes.sizeof(m) | (2 << 24)
        if self._n.nvmlDeviceGetMemoryInfo_v2(self._h, ctypes.byref(m)):
            return {}
        self._n.nvmlDeviceGetUtilizationRates(self._h, ctypes.byref(u))
        self._n.nvmlDeviceGetTemperature(self._h, 0, ctypes.byref(t))
        return {"totale": m.totale, "usata": m.usata, "libera": m.libera, "uso": u.gpu, "gradi": t.value}


def _powershell(comando: str) -> str:
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                           "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + comando],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW).stdout


def memoria_gpu_processi(pids: list[int]) -> tuple[int, int] | None:
    """(dedicata, condivisa) in MiB, sommate sui processi, dai contatori GPU di Windows
    (NVML su Windows non sa dividere la memoria per processo). None se non misurabile."""
    if not pids:
        return None
    percorsi = ",".join(f"'\\GPU Process Memory(pid_{p}_*)\\{c} Usage'" for p in pids for c in ("Dedicated", "Shared"))
    righe = _powershell(f"(Get-Counter {percorsi} -ErrorAction SilentlyContinue).CounterSamples | "
                        "ForEach-Object { $_.Path + '|' + [int64]$_.CookedValue }").splitlines()
    ded = [int(r.rsplit("|", 1)[1]) for r in righe if "\\dedicated usage|" in r]
    con = [int(r.rsplit("|", 1)[1]) for r in righe if "\\shared usage|" in r]
    return (sum(ded) // 2 ** 20, sum(con) // 2 ** 20) if ded else None


# ------------------------------------------------- altri llama.cpp
def altri_llama() -> dict[int, list[int]]:
    """Programmi llama.cpp che non sono il nostro router: {pid principale: [pid, figli...]}."""
    llama = {pid: padre for pid, padre, nome in processi.elenco() if nome.lower().startswith("llama-")}
    gruppi: dict[int, list[int]] = {}
    for pid in llama:
        capo = pid
        while llama.get(capo) in llama:
            capo = llama[capo]
        gruppi.setdefault(capo, []).append(pid)
    nostro = server.nostro_router()
    return {capo: pids for capo, pids in gruppi.items() if not nostro or capo != nostro["pid"]}


def dettagli_llama(capo: int, pids: list[int]) -> dict:
    """Che cos'è: percorso, programma che l'ha avviato, porta, modello, VRAM in MiB."""
    dati = _powershell(
        f"$p = Get-CimInstance Win32_Process -Filter 'ProcessId={capo}'; "
        "$g = Get-CimInstance Win32_Process -Filter \"ProcessId=$($p.ParentProcessId)\"; "
        "@{cmd=$p.CommandLine; padre=$g.CommandLine} | ConvertTo-Json -Compress")
    try:
        dati = json.loads(dati)
    except ValueError:
        dati = {}
    cmd = dati.get("cmd") or ""

    def opzione(*nomi):
        m = re.search(r"(?:^|\s)(?:%s)[ =](?:\"([^\"]+)\"|(\S+))" % "|".join(map(re.escape, nomi)), cmd)
        return (m.group(1) or m.group(2)) if m else ""
    memoria = memoria_gpu_processi(pids)
    return {"pid": capo, "percorso": processi.percorso(capo), "padre": dati.get("padre") or "",
            "porta": opzione("--port") or "8080", "modello": Path(opzione("-m", "--model")).stem,
            "vram": memoria[0] if memoria else 0}


class Monitor(threading.Thread):
    """Aggiorna in sottofondo le informazioni; la finestra legge .foto quando vuole."""
    def __init__(self):
        super().__init__(daemon=True)
        self.gpu = Gpu()
        self.cpu = nome_cpu()
        self.foto: dict = {}
        self._fine = threading.Event()

    def ferma(self):
        self._fine.set()

    def run(self):
        noti: dict[int, dict] = {}
        prossima_lettura = 0.0
        while not self._fine.is_set():
            gruppi = altri_llama()
            if set(gruppi) != set(noti) or (gruppi and time.time() > prossima_lettura):
                noti = {capo: dettagli_llama(capo, pids) for capo, pids in gruppi.items()}
                prossima_lettura = time.time() + 10
            self.foto = {"ram": ram(), "gpu": self.gpu.stato(), "altri": list(noti.values())}
            self._fine.wait(2)


def versione_llama() -> str:
    """Es. 'v1.2.0 b13368 CUDA 13.5' ('' se llama.cpp non è installato)."""
    if not config.LLAMA_SERVER.exists():
        return ""
    try:
        return (config.LLAMA_DIR / "versione.txt").read_text(encoding="utf-8-sig").strip()
    except OSError:
        return "versione sconosciuta"
