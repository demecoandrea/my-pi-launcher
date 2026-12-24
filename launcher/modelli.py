"""Scoperta dei modelli GGUF, loro caratteristiche e preset per il router llama.cpp.

Nessun nome di modello è scritto nel codice: le caratteristiche si leggono dai file,
le opzioni particolari di un modello stanno in config\\modelli.ini.
"""
import fnmatch
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import config
import gguf
import template

# Modelli divisi in più file: nome-00001-of-00003.gguf
RE_PARTE = re.compile(r"^(?P<base>.+)-(?P<n>\d{5})-of-(?P<tot>\d{5})$", re.IGNORECASE)

# "Bozze": piccoli modelli che suggeriscono i token a quello grande.
# architettura scritta nel GGUF -> tipo per --spec-type
# (draft-dflash gestisce da solo tutta la famiglia DFlash, vedi speculative.cpp)
ARCHITETTURE_BOZZA = {"dflash": "draft-dflash", "eagle3": "draft-eagle3"}
TIPO_MTP = "draft-mtp"
NOMI_TIPO = {TIPO_MTP: "MTP", "draft-dflash": "DFlash", "draft-eagle3": "Eagle3"}
# Parole che nel nome di una bozza non fanno parte del nome del modello a cui serve
PAROLE_BOZZA = {"assistant", "draft", "drafter", "speculator", "dflash", "dflash2", "eagle3", "mtp"}

CONTESTO_PROPOSTO = 32768
BOZZA_PROPOSTA = 3                   # default di llama.cpp (--spec-draft-n-max)

# Chiavi di modelli.ini che riguardano la finestra, non passate così come sono a llama.cpp
CHIAVI_LAUNCHER = {"visione", "accelerazione", "ctx-size", "spec-draft-n-max", "spec-draft-model"}
# Chiavi che il launcher imposta da sé: in modelli.ini vengono ignorate
CHIAVI_RISERVATE = {"host", "port", "alias", "a", "fit-target", "fitt", "model", "m", "mmproj", "no-mmproj",
                    "spec-type", "md", "model-draft", "log-file", "c",
                    "reasoning-preserve", "no-reasoning-preserve"}
# Chiavi che spengono --fit: le segnaliamo
CHIAVI_ANTI_FIT = {"ngl", "n-gpu-layers", "gpu-layers", "n-cpu-moe", "ncmoe", "cpu-moe", "cmoe",
                   "tensor-split", "ts", "override-tensor", "ot"}
# Opzioni proprie dei preset (non compaiono in --help)
CHIAVI_PRESET = {"load-on-startup", "stop-timeout", "dedup-cache-models"}


@dataclass
class Modello:
    id: str
    file: Path                        # primo file (per i modelli divisi: -00001-of-)
    byte: int                         # dimensione totale
    parti: int = 1
    contesto_max: int = 0
    livelli: list[str] = field(default_factory=lambda: ["off"])
    ragionamenti_vecchi: str = "mai"  # "scelta" | "sempre" | "mai" (vedi template.py)
    accelerazioni: dict[str, Path | None] = field(default_factory=dict)  # tipo -> file bozza (None = nel modello)
    mmproj: Path | None = None        # proiettore per la visione

    @property
    def gb(self) -> float:
        return self.byte / 1024 ** 3


# ------------------------------------------------- caratteristiche dai file (con cache)
_FILE_CACHE = config.STATO_DIR / "caratteristiche.json"
_VERSIONE_CACHE = 1                   # da aumentare se cambia ciò che si ricava


def _caratteristiche(file: list[Path], cache: dict) -> dict:
    """Quello che serve sapere di un modello (o di una bozza), dall'intestazione."""
    chiave = str(file[0])
    firma = [_VERSIONE_CACHE] + [[f.stat().st_size, int(f.stat().st_mtime)] for f in file]
    if (cache.get(chiave) or {}).get("firma") == firma:
        return cache[chiave]
    meta, tensori = gguf.leggi(file[0])
    for altro in file[1:]:
        tensori += gguf.leggi(altro)[1]
    arch = meta.get("general.architecture", "")
    testo = meta.get("tokenizer.chat_template") or ""
    caps = template.analizza(testo)
    voce = {
        "firma": firma,
        "arch": arch,
        "nome": meta.get("general.name") or "",
        "nome_base": meta.get("general.base_model.0.name") or "",
        "larghezza": meta.get(f"{arch}.embedding_length") or 0,
        "contesto_max": meta.get(f"{arch}.context_length") or 0,
        "mtp": any(".nextn." in t for t in tensori),
        "livelli": template.livelli_per_pi(caps, testo),
        "ragionamenti_vecchi": caps["ragionamenti_vecchi"],
    }
    cache[chiave] = voce
    return voce


def correggi_livelli(modello: Modello, livelli: list[str]) -> None:
    """Il server (a modello caricato) ha detto livelli diversi dai nostri: ha ragione lui."""
    cache = config.leggi_json(_FILE_CACHE, {})
    if str(modello.file) in cache:
        cache[str(modello.file)]["livelli"] = livelli
        config.scrivi_json(_FILE_CACHE, cache)
    modello.livelli = livelli


def _parole(nome: str) -> list[str]:
    return [p for p in re.split(r"[^a-z0-9]+", nome.lower()) if p]


def _bozza_adatta(bozza: dict, modello: dict, mid: str) -> bool:
    """La bozza è fatta per questo modello? Stessa larghezza interna e il nome della bozza
    (tolte parole come 'assistant') è l'inizio del nome del modello."""
    if bozza["larghezza"] != modello["larghezza"]:
        return False
    parole = [p for p in _parole(bozza["nome"]) if p not in PAROLE_BOZZA]
    return bool(parole) and any(_parole(n)[:len(parole)] == parole
                                for n in (modello["nome"], modello["nome_base"], mid))


def scopri_modelli(cartelle: list[Path]) -> tuple[list[Modello], list[str]]:
    """Modelli nelle cartelle. Nelle sottocartelle dirette si cercano solo le bozze."""
    modelli: dict[str, tuple[Modello, dict]] = {}
    bozze: list[tuple[Path, dict]] = []
    proiettori: list[Path] = []
    avvisi: list[str] = []
    cache = config.leggi_json(_FILE_CACHE, {})
    prima = dict(cache)

    for cartella in dict.fromkeys(cartelle):
        if not cartella.is_dir():
            avvisi.append(f"Cartella modelli non trovata: {cartella}")
            continue
        gruppi: dict[str, list[Path]] = {}
        for f in sorted(cartella.glob("*.gguf")):
            if f.name.lower().startswith("mmproj"):
                proiettori.append(f)
                continue
            m = RE_PARTE.match(f.stem)
            gruppi.setdefault(m["base"] if m else f.stem, []).append(f)
        for mid, file in gruppi.items():
            m = RE_PARTE.match(file[0].stem)
            if m and (int(m["n"]) != 1 or len(file) != int(m["tot"])):
                avvisi.append(f"{mid}: trovate {len(file)} parti su {int(m['tot'])}, saltato")
                continue
            try:
                c = _caratteristiche(file, cache)
            except (OSError, ValueError) as e:
                avvisi.append(f"{mid}: file illeggibile ({e}), saltato")
                continue
            if c["arch"] in ARCHITETTURE_BOZZA:
                bozze.append((file[0], c))
            elif mid in modelli:
                avvisi.append(f"{mid}: presente in più cartelle, uso {modelli[mid][0].file.parent}")
            else:
                modelli[mid] = (Modello(mid, file[0], sum(x.stat().st_size for x in file), len(file),
                                        c["contesto_max"], c["livelli"], c["ragionamenti_vecchi"]), c)
        for f in sorted(cartella.glob("*/*.gguf")):
            try:
                c = _caratteristiche([f], cache)
            except (OSError, ValueError):
                continue
            if c["arch"] in ARCHITETTURE_BOZZA:
                bozze.append((f, c))

    for mod, c in modelli.values():
        if c["mtp"]:
            mod.accelerazioni[TIPO_MTP] = None
        for f, cb in bozze:
            if _bozza_adatta(cb, c, mod.id):
                mod.accelerazioni.setdefault(ARCHITETTURE_BOZZA[cb["arch"]], f)
        # Abbinamento a mano in modelli.ini: spec-draft-model = percorso
        a_mano = opzioni_ini(mod.id).get("spec-draft-model")
        if a_mano:
            f = config.risolvi(a_mano)
            try:
                tipo = ARCHITETTURE_BOZZA.get(_caratteristiche([f], cache)["arch"], "draft-simple")
                mod.accelerazioni[tipo] = f
            except (OSError, ValueError) as e:
                avvisi.append(f"{mod.id}: bozza {f} non utilizzabile ({e})")
        # Proiettore: il file mmproj-* il cui nome contiene l'id del modello
        candidati = [p for p in proiettori if mod.id.lower() in p.stem.lower()]
        mod.mmproj = max(candidati, key=lambda p: len(p.stem), default=None)

    if cache != prima:
        config.scrivi_json(_FILE_CACHE, cache)
    return sorted((m for m, _ in modelli.values()), key=lambda m: m.id.lower()), avvisi


# ------------------------------------------------- opzioni per modello
def opzioni_ini(model_id: str) -> dict[str, str]:
    """Opzioni di config\\modelli.ini che valgono per questo modello, in ordine."""
    ini = config.leggi_ini(config.FILE_MODELLI_INI)
    risultato: dict[str, str] = {}
    for sezione in ini.sections():
        if fnmatch.fnmatchcase(model_id.lower(), sezione.lower()):
            for chiave, valore in ini.items(sezione, raw=True):
                risultato[chiave.strip().lower()] = (valore or "").strip()
    return risultato


def _intero(testo, altrimenti: int) -> int:
    try:
        return int(testo)
    except (TypeError, ValueError):
        return altrimenti


def scelte_del_modello(mod: Modello, scelte: dict) -> dict:
    """Le impostazioni della finestra per un modello: quelle ricordate, altrimenti le
    proposte di modelli.ini, altrimenti valori generali. Sempre valide per il modello."""
    ini, per = opzioni_ini(mod.id), scelte["per_modello"].get(mod.id, {})
    ragionamento = per.get("ragionamento")
    if ragionamento not in mod.livelli:
        ragionamento = livello_predefinito(mod.livelli)
    accelerazione = per.get("accelerazione", ini.get("accelerazione", ""))
    if accelerazione not in mod.accelerazioni:
        accelerazione = ""
    return {
        "ragionamento": ragionamento,
        "contesto": per.get("contesto") or _intero(ini.get("ctx-size"), CONTESTO_PROPOSTO),
        "accelerazione": accelerazione,       # "" = nessuna, altrimenti un valore di --spec-type
        "bozza_max": per.get("bozza_max") or _intero(ini.get("spec-draft-n-max"), BOZZA_PROPOSTA),
        "visione": bool(mod.mmproj) and per.get(
            "visione", ini.get("visione", "no").lower() in ("si", "sì", "true", "1", "on", "yes")),
    }


def livello_predefinito(livelli: list[str]) -> str:
    for preferito in ("medium", "high"):
        if preferito in livelli:
            return preferito
    attivi = [l for l in livelli if l != "off"]
    return attivi[len(attivi) // 2] if attivi else "off"


# ------------------------------------------------- VRAM per le bozze in un file a parte
# --fit adatta il modello alla VRAM ma non riesce a misurare le bozze DFlash ("failed to
# measure the memory of the extra model, fitting without it"): senza rimedio la bozza
# finisce nella memoria condivisa e si va più piano che senza. Quindi si chiede a fit di
# lasciare libero anche il suo spazio: prima una stima, poi il valore misurato al primo
# caricamento (vedi lancio.py), ricordato per modello + bozza + contesto.
_FILE_RISERVE = config.STATO_DIR / "riserve-bozze.json"


def _chiave_riserva(mod: Modello, s: dict) -> str:
    return f"{mod.id} | {mod.accelerazioni[s['accelerazione']].name} | {s['contesto']}"


def riserva_bozza(mod: Modello, s: dict) -> int:
    """MiB da lasciare liberi per la bozza (0 se non è in un file a parte)."""
    bozza = mod.accelerazioni.get(s["accelerazione"])
    if not bozza:
        return 0
    stima = int(bozza.stat().st_size / 2 ** 20 * 1.3)
    return config.leggi_json(_FILE_RISERVE, {}).get(_chiave_riserva(mod, s), stima)


def ricorda_riserva(mod: Modello, s: dict, mib: int) -> None:
    riserve = config.leggi_json(_FILE_RISERVE, {})
    riserve[_chiave_riserva(mod, s)] = mib
    config.scrivi_json(_FILE_RISERVE, riserve)


# ------------------------------------------------- opzioni conosciute da llama-server
_FILE_HELP = config.STATO_DIR / "llama-server-opzioni.json"


def opzioni_conosciute() -> set[str]:
    """Nomi delle opzioni accettate da questo llama-server (letti da --help, con cache)."""
    firma = [[f.name, f.stat().st_size, int(f.stat().st_mtime)]
             for f in (config.LLAMA_SERVER, config.LLAMA_DIR / "llama-server-impl.dll") if f.exists()]
    cache = config.leggi_json(_FILE_HELP, {})
    if cache.get("firma") == firma:
        return set(cache["opzioni"])
    testo = subprocess.run([str(config.LLAMA_SERVER), "--help"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=ambiente_pulito(),
                           stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    # Formato di --help: prima i nomi delle opzioni, poi (dopo 2+ spazi) la descrizione:
    #   "-c,    --ctx-size N                     size of the prompt context"
    # La descrizione inizia al primo gruppo di 2+ spazi seguito da qualcosa che non è un'opzione.
    opzioni: set[str] = set()
    for riga in testo.splitlines():
        if not riga.startswith("-"):
            continue
        m = re.search(r"\s{2,}(?=[^-\s])", riga)
        colonna, descrizione = (riga[:m.start()], riga[m.end():]) if m else (riga, "")
        if "has been removed" in descrizione:
            continue
        for nome in re.findall(r"--?([A-Za-z0-9][\w-]*)", colonna):
            opzioni.add(nome.lower())
    for env in re.findall(r"\(env: (LLAMA_ARG_\w+)\)", testo):
        opzioni.add(env.lower())
    config.scrivi_json(_FILE_HELP, {"firma": firma, "opzioni": sorted(opzioni)})
    return opzioni


def ambiente_pulito() -> dict:
    """Ambiente senza variabili LLAMA_*: llama-server le leggerebbe come opzioni
    (es. LLAMA_API_KEY diventerebbe --api-key)."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("LLAMA_")}


# ------------------------------------------------- preset
def _sezione(mod: Modello, scelte: dict, avvisi: list[str]) -> list[str]:
    """Le righe del preset per un modello. Aggiunge ad avvisi le opzioni saltate."""
    conosciute = opzioni_conosciute()
    finali: dict[str, str] = {}
    for chiave, valore in opzioni_ini(mod.id).items():
        if chiave in CHIAVI_LAUNCHER:
            continue
        if chiave in CHIAVI_RISERVATE:
            avvisi.append(f"[{mod.id}] '{chiave}' si imposta dalla finestra: ignorata")
        elif chiave in CHIAVI_ANTI_FIT:
            avvisi.append(f"[{mod.id}] '{chiave}' disattiverebbe --fit: ignorata")
        elif chiave not in conosciute and chiave not in CHIAVI_PRESET:
            avvisi.append(f"[{mod.id}] opzione '{chiave}' sconosciuta a questo llama.cpp: saltata")
        else:
            finali[chiave] = valore
    s = scelte_del_modello(mod, scelte)
    finali["ctx-size"] = str(s["contesto"])
    finali["fit-target"] = str(int(scelte["vram_margine"]) + riserva_bozza(mod, s))
    if s["visione"]:
        finali["mmproj"] = mod.mmproj.as_posix()
    else:
        finali["no-mmproj"] = "true"
    if s["accelerazione"]:
        finali["spec-type"] = s["accelerazione"]
        finali["spec-draft-n-max"] = str(s["bozza_max"])
        bozza = mod.accelerazioni[s["accelerazione"]]
        if bozza:
            finali["spec-draft-model"] = bozza.as_posix()
    finali["log-file"] = (config.LOG_DIR / f"{mod.id}.log").as_posix()
    return [f"[{mod.id}]", f"model = {mod.file.as_posix()}"] + [f"{k} = {v}" for k, v in sorted(finali.items())]


def scrivi_preset(modelli: list[Modello], scelte: dict, percorso: Path) -> list[str]:
    """Genera il preset del router con model= esplicito per ogni modello.
    Ritorna gli avvisi (opzioni saltate)."""
    avvisi: list[str] = []
    righe = [
        f"; GENERATO DA {config.NOME}: non modificare, viene riscritto a ogni avvio.",
        "; Le opzioni si cambiano nella finestra o in config\\modelli.ini.",
        "version = 1",
        "",
    ]
    for mod in modelli:
        righe += _sezione(mod, scelte, avvisi) + [""]
    percorso.parent.mkdir(parents=True, exist_ok=True)
    nuovo = "\n".join(righe)
    # Riscrivi solo se cambia: così il router non vede modifiche inutili
    if not percorso.exists() or percorso.read_text(encoding="utf-8") != nuovo:
        percorso.write_text(nuovo, encoding="utf-8")
    return sorted(set(avvisi))


def da_ricaricare(mod: Modello, scelte: dict, percorso: Path) -> bool:
    """Con queste scelte il router dovrebbe ricaricare il modello? (la sua sezione è
    diversa da quella nel preset in uso)"""
    try:
        attuale = percorso.read_text(encoding="utf-8")
    except OSError:
        return True
    return "\n".join(_sezione(mod, scelte, [])) + "\n" not in attuale
