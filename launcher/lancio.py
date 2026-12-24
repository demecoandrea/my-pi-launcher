"""Dalle scelte della finestra a Pi aperto: server, modello, controlli, Pi.

Non sa niente della finestra: riceve le scelte e una funzione per scrivere i
messaggi, così si può provare anche da uno script.
"""
import os
from pathlib import Path

import config
import modelli as mod_modelli
import pi
import server
import sessioni
import sistema
import template


class ErroreLancio(Exception):
    pass


def _misura() -> tuple[int, int] | None:
    """(VRAM, memoria condivisa) in MiB usate dal modello caricato."""
    return sistema.memoria_gpu_processi(server.istanze(server.nostro_router()["pid"]))


def _carica(url: str, mod, elenco: list, scelte: dict, scrivi) -> tuple[int, int] | None:
    """Carica il modello e controlla che non sia sconfinato nella memoria GPU condivisa.
    Se c'è una bozza in un file a parte, corregge da solo lo spazio che le serve."""
    s = mod_modelli.scelte_del_modello(mod, scelte)
    server.carica(url, mod.id, scrivi)
    mem = _misura()
    for _ in range(2):
        if not mem or mem[1] <= server.SOGLIA_CONDIVISA_MIB or not mod_modelli.riserva_bozza(mod, s):
            break
        riserva = mod_modelli.riserva_bozza(mod, s) + mem[1]
        scrivi(f"La bozza non ci sta tutta in VRAM ({mem[1]} MiB di troppo): le riservo {riserva} MiB "
               "e ricarico. Succede solo la prima volta con questo contesto.")
        mod_modelli.ricorda_riserva(mod, s, riserva)
        mod_modelli.scrivi_preset(elenco, scelte, server.FILE_PRESET)
        server.carica(url, mod.id, scrivi)
        mem = _misura()
    if not mem:
        scrivi("AVVISO: non riesco a misurare la memoria GPU del modello.")
        return None
    dedicata, condivisa = mem
    scrivi(f"Memoria GPU: {dedicata} MiB in VRAM, {condivisa} MiB condivisa.")
    if condivisa <= server.SOGLIA_CONDIVISA_MIB:
        return mem
    messaggio = (f"IL MODELLO È SCONFINATO NELLA MEMORIA GPU CONDIVISA ({condivisa} MiB).\n"
                 "Funzionerebbe, ma molto più lento (anche 10 volte). Rimedi: chiudi gli altri "
                 "programmi che usano la GPU, alza la VRAM di sicurezza, abbassa il contesto o "
                 "togli l'accelerazione.")
    if scelte["blocca_condivisa"]:
        server.scarica(url, mod.id)
        raise ErroreLancio(messaggio + "\nIl modello è stato scaricato. (Per accettarlo comunque togli "
                           "la spunta \"Blocca se il modello usa la memoria GPU condivisa\".)")
    scrivi("ATTENZIONE: " + messaggio)
    return mem


def esegui(scelte: dict, elenco: list, cartella: Path, conversazione: Path | None,
           prova: bool, scrivi=print) -> None:
    """Le scelte devono essere già complete (scelte["modello"], scelte["per_modello"]).
    Solleva ErroreLancio / server.ErroreServer / RuntimeError / OSError se qualcosa non va."""
    mod = next(m for m in elenco if m.id == scelte["modello"])
    # Da qui il launcher è un utilizzatore del server: se si chiude, anche male, e
    # nessun Pi è aperto, il suo guardiano spegne il server.
    sessioni.sorveglia(os.getpid(), "launcher", mod.id)
    cartella.mkdir(parents=True, exist_ok=True)

    # 1. server e modello
    for avviso in mod_modelli.scrivi_preset(elenco, scelte, server.FILE_PRESET):
        if avviso.startswith(f"[{mod.id}]"):
            scrivi("AVVISO: " + avviso)
    url = server.avvia_router(scrivi)
    memoria = _carica(url, mod, elenco, scelte, scrivi)

    # 2. il server conferma quello che abbiamo letto dal file?
    p = server.props(url, mod.id)
    livelli = template.livelli_per_pi(p.get("chat_template_caps"), p.get("chat_template"))
    if livelli != mod.livelli:
        scrivi(f"AVVISO: livelli di ragionamento secondo il server: {', '.join(livelli)}. Li ricordo.")
        mod_modelli.correggi_livelli(mod, livelli)
    s = mod_modelli.scelte_del_modello(mod, scelte)
    livello, n_ctx = s["ragionamento"], server.contesto_reale(p)
    # llama.cpp può arrotondare di poco il contesto; molto diverso = qualcosa non va
    if not s["contesto"] <= n_ctx < s["contesto"] + 1024:
        raise ErroreLancio(f"Il server usa un contesto di {n_ctx} token invece di {s['contesto']}.")

    # 3. Pi: credenziale, estensioni, catalogo aggiornato e verifica fatta da Pi stesso
    pi.assicura_credenziale(url)
    pi.installa_estensioni()
    scrivi("Aggiorno il catalogo di Pi e controllo cosa vede ...")
    vp = pi.chiedi_a_pi(cartella, mod.id, n_ctx)
    if vp["contesto"] != n_ctx or vp["livelli"] != livelli:
        raise ErroreLancio(f"Pi vede contesto {vp['contesto']} e livelli {vp['livelli']}; "
                           f"il server dice {n_ctx} e {livelli}.")

    if prova:
        _riepilogo(url, mod, s, livelli, n_ctx, p, memoria, scelte, cartella, conversazione, scrivi)
        return
    scrivi(f"Apro Pi: {mod.id}, ragionamento {livello}, contesto {n_ctx}.")
    pid = pi.apri_pi(cartella, mod.id, livello, conversazione, scelte["conserva_ragionamenti"])
    sessioni.sorveglia(pid, "pi", mod.id, str(cartella), str(conversazione or ""))


def _riepilogo(url, mod, s, livelli, n_ctx, p, memoria, scelte, cartella, conversazione, scrivi) -> None:
    gs = (p.get("default_generation_settings") or {}).get("params", {})
    acc = s["accelerazione"]
    scrivi("\nPROVA RIUSCITA (Pi non viene aperto)")
    scrivi(f"  Server          {url}")
    scrivi(f"  Modello         {mod.id}")
    scrivi(f"  Contesto        {n_ctx} token (server e Pi concordano)")
    scrivi(f"  Ragionamento    {s['ragionamento']}   (disponibili: {', '.join(livelli)})")
    scrivi(f"  Accelerazione   " + (f"{mod_modelli.NOMI_TIPO.get(acc, acc)}, bozze da {s['bozza_max']}" if acc else "nessuna"))
    scrivi(f"  Campionamento   temp {gs.get('temperature', 0):.2f}  top-p {gs.get('top_p', 0):.2f}  "
           f"top-k {gs.get('top_k')}  min-p {gs.get('min_p', 0):.2f}")
    if memoria:
        scrivi(f"  Memoria GPU     {memoria[0]} MiB in VRAM, {memoria[1]} MiB condivisa")
    scrivi(f"  Cartella        {cartella}")
    scrivi(f"  Conversazione   {conversazione.name if conversazione else 'nuova'}")
    scrivi("Il modello resta caricato finché questa finestra è aperta: Avvia sarà immediato.")
