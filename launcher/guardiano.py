"""Guardiano invisibile (avviato da sessioni.sorveglia con pythonw).

Uso: guardiano.py <pid> <ora-di-creazione> <tipo>
Aspetta che quel processo finisca, poi lo toglie dagli utilizzatori del server
e, se era l'ultimo, ferma il server del launcher. Scrive in stato\\log\\guardiano.log.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import processi  # noqa: E402
import sessioni  # noqa: E402


def main() -> None:
    pid, creato, tipo = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    try:
        processi.aspetta_fine(pid, creato)
        sessioni.fine_utilizzo(pid, tipo)
    except Exception as e:  # pythonw non ha console: l'unico posto dove vederlo è il log
        sessioni.log(f"ERRORE guardiano di {tipo} {pid}: {e!r}")


if __name__ == "__main__":
    main()
