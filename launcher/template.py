"""Cosa sa fare il template di chat di un modello, senza avviare llama.cpp.

Il template (Jinja) è dentro il GGUF. llama.cpp scopre i livelli di ragionamento
"provandolo": lo esegue con ogni livello e guarda quali danno un testo diverso.
Qui si fa la stessa cosa con jinja2, seguendo common/jinja/caps.cpp di llama.cpp.
Quando il modello viene caricato davvero, il launcher confronta con /props e, se
i due motori Jinja non sono d'accordo, tiene buona la risposta del server.
"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).with_name("lib")))
import jinja2                                                   # noqa: E402
from jinja2.ext import loopcontrols                             # noqa: E402
from jinja2.sandbox import ImmutableSandboxedEnvironment        # noqa: E402

CANDIDATI = ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
_SEGNO = "<RAGIONAMENTO_VECCHIO>"


def _errore(messaggio):
    raise jinja2.TemplateError(messaggio)


def _tojson(x, ensure_ascii=False, indent=None, separators=None, sort_keys=False):
    return json.dumps(x, ensure_ascii=ensure_ascii, indent=indent, separators=separators, sort_keys=sort_keys)


def _compila(testo: str):
    # Il template arriva da un file scaricato: si esegue in un ambiente isolato (sandbox)
    amb = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True, extensions=[loopcontrols])
    amb.filters["tojson"] = _tojson
    amb.globals.update(raise_exception=_errore, strftime_now=lambda f: datetime.now().strftime(f))
    # {% generation %} serve solo all'addestramento
    return amb.from_string(re.sub(r"\{%-?\s*(end)?generation\s*-?%\}", "", testo))


def _esegui(t, messaggi: list[dict], **variabili) -> str | None:
    """Testo prodotto, o None se il template rifiuta l'ingresso."""
    for tentativo in range(2):
        try:
            return t.render(messages=messaggi, tools=[], bos_token="", eos_token="",
                            add_generation_prompt=True, **variabili)
        except Exception:
            if tentativo:
                return None
            # alcuni template vogliono il ragionamento su ogni risposta: si riprova con uno vuoto
            messaggi = [{**m, "reasoning_content": m.get("reasoning_content", "")}
                        if m["role"] == "assistant" else m for m in messaggi]
    return None


def analizza(testo: str) -> dict:
    """{"reasoning_effort_levels": [...], "ragionamenti_vecchi": "scelta"|"sempre"|"mai"}
    (il primo nome è lo stesso di chat_template_caps in /props)."""
    esito = {"reasoning_effort_levels": [], "ragionamenti_vecchi": "mai"}
    if not testo:
        return esito
    try:
        t = _compila(testo)
    except jinja2.TemplateError:
        return esito
    utente = {"role": "user", "content": "User message"}

    # I ragionamenti dei turni vecchi restano nel testo? E si possono togliere?
    # Si prova anche con una chiamata a strumento: alcuni template li conservano solo lì.
    chiamata = {"tool_calls": [{"id": "call00001", "type": "function",
                                "function": {"name": "tool1", "arguments": {"arg": "value"}}}]}
    risposta_strumento = [{"role": "tool", "content": "Tool response", "tool_call_id": "call00001"}]

    def resta(conserva: bool, con_strumento: bool) -> bool:
        vecchio = {"role": "assistant", "content": "Assistant message", "reasoning_content": _SEGNO,
                   **(chiamata if con_strumento else {})}
        uscita = _esegui(t, [
            utente, vecchio, *(risposta_strumento if con_strumento else []),
            utente, {"role": "assistant", "content": "Assistant message", "reasoning_content": "Reasoning content"},
            utente], enable_thinking=True, preserve_thinking=conserva, clear_thinking=not conserva,
            truncate_history_thinking=not conserva, drop_thinking=not conserva)
        return _SEGNO in (uscita or "")

    prove = [(resta(True, s), resta(False, s)) for s in (False, True)]
    if any(con != senza for con, senza in prove):
        esito["ragionamenti_vecchi"] = "scelta"
    elif any(con for con, _ in prove):
        esito["ragionamenti_vecchi"] = "sempre"

    def prova(livello: str) -> str | None:
        return _esegui(t, [utente], enable_thinking=True, reasoning_effort=livello, reasoning_strength=livello)

    sconosciuto = prova("REASONING_EFFORT_UNKNOWN")
    testi, livelli = [], []
    for livello in CANDIDATI:
        uscita = prova(livello)
        if uscita is None or uscita == sconosciuto:
            continue
        if uscita in testi:                       # stesso testo = alias: resta il più alto
            livelli[testi.index(uscita)] = livello
        else:
            testi.append(uscita)
            livelli.append(livello)
    esito["reasoning_effort_levels"] = livelli
    return esito


# Livelli di Pi sopra "off", con i nomi di reasoning_effort
LIVELLI_PI = ["minimal", "low", "medium", "high", "xhigh", "max"]


def livelli_per_pi(caps: dict, testo_template: str) -> list[str]:
    """Livelli che Pi offrirà. Stessa regola di Pi (extensions/llama/provider.js, thinkingFromProps):
    - il template ha livelli di effort -> off + quei livelli;
    - il template legge solo enable_thinking -> off, medium;
    - altrimenti -> solo off."""
    effort = (caps or {}).get("reasoning_effort_levels") or []
    trovati = [l for l in LIVELLI_PI if l in effort]
    if trovati:
        return ["off"] + trovati
    return ["off", "medium"] if "enable_thinking" in (testo_template or "") else ["off"]
