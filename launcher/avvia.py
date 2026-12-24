"""Punto d'ingresso, chiamato da avvia_pi.bat.

  avvia.py [cartella]   la finestra (con la cartella già scelta)
  avvia.py -log         log del server in diretta, in console
  avvia.py -ferma       ferma il server del launcher
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _finestra(cartella: str | None) -> None:
    # Con pythonw non c'è una console: un errore qui sarebbe invisibile
    try:
        import finestra
        finestra.mostra(cartella)
    except Exception:
        import ctypes
        import traceback
        ctypes.windll.user32.MessageBoxW(None, traceback.format_exc(), "my-pi-launcher", 0x10)
        raise


def main() -> int:
    args = sys.argv[1:]
    opzione = args[0].lower() if args else ""
    if opzione == "-log":
        import log_server
        return log_server.segui()
    if opzione == "-ferma":
        import server
        print("Fermo il server ..." if server.nostro_router() else "Il server del launcher non è acceso.")
        server.ferma_router()
        return 0
    _finestra(args[0] if args else None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
