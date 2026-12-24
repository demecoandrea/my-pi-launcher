"""Processi di Windows tramite le API di sistema (ctypes): veloce, senza PowerShell."""
import ctypes
import os
from ctypes import wintypes

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
_k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                            ctypes.POINTER(wintypes.DWORD)]
_k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]

_QUERY, _SYNCHRONIZE = 0x1000, 0x100000      # PROCESS_QUERY_LIMITED_INFORMATION
_ATTIVO = 259                                # STILL_ACTIVE
_NON_VALIDO = wintypes.HANDLE(-1).value


class _Voce(ctypes.Structure):               # PROCESSENTRY32W
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]


_k32.Process32FirstW.argtypes = _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Voce)]


def elenco() -> list[tuple[int, int, str]]:
    """(pid, pid del padre, nome dell'eseguibile) di tutti i processi."""
    foto = _k32.CreateToolhelp32Snapshot(0x2, 0)      # TH32CS_SNAPPROCESS
    if foto == _NON_VALIDO:
        return []
    try:
        v, risultato = _Voce(), []
        v.dwSize = ctypes.sizeof(_Voce)
        altro = _k32.Process32FirstW(foto, ctypes.byref(v))
        while altro:
            risultato.append((v.th32ProcessID, v.th32ParentProcessID, v.szExeFile))
            altro = _k32.Process32NextW(foto, ctypes.byref(v))
        return risultato
    finally:
        _k32.CloseHandle(foto)


def _creazione(h) -> int | None:
    c, e, k, u = (wintypes.FILETIME() for _ in range(4))
    codice = wintypes.DWORD()
    if not _k32.GetProcessTimes(h, *(ctypes.byref(x) for x in (c, e, k, u))):
        return None
    if not _k32.GetExitCodeProcess(h, ctypes.byref(codice)) or codice.value != _ATTIVO:
        return None
    return (c.dwHighDateTime << 32) | c.dwLowDateTime


def creazione(pid: int) -> int | None:
    """Ora di creazione (None se il processo non c'è più). PID + ora identificano un
    processo senza ambiguità: Windows riusa i PID."""
    h = _k32.OpenProcess(_QUERY, False, pid)
    if not h:
        return None
    try:
        return _creazione(h)
    finally:
        _k32.CloseHandle(h)


def percorso(pid: int) -> str:
    """Percorso dell'eseguibile ('' se non leggibile)."""
    h = _k32.OpenProcess(_QUERY, False, pid)
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        return buf.value if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally:
        _k32.CloseHandle(h)


def aspetta_fine(pid: int, creato: int) -> None:
    """Blocca finché quel processo (non uno che ne ha riusato il PID) non è uscito."""
    h = _k32.OpenProcess(_QUERY | _SYNCHRONIZE, False, pid)
    if not h:
        return
    try:
        if _creazione(h) == creato:
            _k32.WaitForSingleObject(h, 0xFFFFFFFF)
    finally:
        _k32.CloseHandle(h)


def stesso_file(a, b) -> bool:
    return os.path.normcase(os.path.normpath(str(a))) == os.path.normcase(os.path.normpath(str(b)))
