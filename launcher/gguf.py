"""Lettura dell'intestazione dei file GGUF (sola lettura, nessuna libreria esterna).

Un GGUF inizia con una tabella chiave/valore (architettura, contesto massimo,
template della chat...) e l'elenco dei tensori: bastano queste, i pesi non
vengono toccati.
"""
import struct
from pathlib import Path

_TIPI = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
_STRINGA, _ARRAY = 8, 9


def _stringa(f) -> str:
    n, = struct.unpack("<Q", f.read(8))
    return f.read(n).decode("utf-8", "replace")


def _valore(f, tipo):
    if tipo in _TIPI:
        fmt = "<" + _TIPI[tipo]
        return struct.unpack(fmt, f.read(struct.calcsize(fmt)))[0]
    if tipo == _STRINGA:
        return _stringa(f)
    if tipo == _ARRAY:      # es. il vocabolario: si salta, non ci serve
        interno, n = struct.unpack("<IQ", f.read(12))
        if interno == _STRINGA:
            for _ in range(n):
                lung, = struct.unpack("<Q", f.read(8))
                f.seek(lung, 1)
        elif interno in _TIPI:
            f.seek(n * struct.calcsize("<" + _TIPI[interno]), 1)
        else:
            raise ValueError("array annidati non supportati")
        return None
    raise ValueError(f"tipo GGUF sconosciuto: {tipo}")


def leggi(percorso: Path) -> tuple[dict, list[str]]:
    """(metadati, nomi dei tensori). Solleva ValueError se il file non è un GGUF valido."""
    try:
        with open(percorso, "rb") as f:
            if f.read(4) != b"GGUF":
                raise ValueError("non è un file GGUF")
            _versione, n_tensori, n_chiavi = struct.unpack("<IQQ", f.read(20))
            meta = {}
            for _ in range(n_chiavi):
                chiave = _stringa(f)
                tipo, = struct.unpack("<I", f.read(4))
                meta[chiave] = _valore(f, tipo)
            tensori = []
            for _ in range(n_tensori):
                tensori.append(_stringa(f))
                dimensioni, = struct.unpack("<I", f.read(4))
                f.seek(8 * dimensioni + 4 + 8, 1)      # forme, tipo, posizione
            return meta, tensori
    except struct.error as e:
        raise ValueError(f"intestazione incompleta ({e})") from None
