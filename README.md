# my-pi-launcher

Un piccolo launcher grafico per Windows che fa usare a [Pi](https://pi.dev) (un agente
per programmare e lavorare con i file) i modelli AI che girano **sul tuo PC**, con
[llama.cpp](https://github.com/ggml-org/llama.cpp).

Scegli modello e progetto, premi **Avvia Pi**: il launcher accende il server, carica il
modello, controlla che sia tutto a posto e apre Pi. Quando chiudi Pi, RAM e VRAM tornano
libere da sole.

## Cosa serve

- Windows 10/11 a 64 bit e una scheda video **NVIDIA** con driver recente
- [Python](https://www.python.org) 3.11 o più recente: `winget install -e --id Python.Python.3.13`
- almeno un modello in formato `.gguf` (per esempio da [Hugging Face](https://huggingface.co))

Al resto (Node.js, Git, Pi e llama.cpp) pensa il launcher: se manca qualcosa te lo dice
in alto, con un pulsante per installarlo.

## Per iniziare

1. Scarica questa cartella (**Code → Download ZIP**, oppure `git clone`) e mettila dove vuoi.
2. Doppio clic su **`avvia_pi.bat`**.
3. Se in alto compare "Per iniziare manca…", usa i pulsanti accanto.
4. In **Cartelle modelli** aggiungi con `+` la cartella con i tuoi `.gguf`
   (oppure copiali in `modelli\`). I file vengono solo letti.
5. Scegli un modello, un progetto e premi **Avvia Pi**.

## La finestra

**A sinistra, i modelli.** La colonna *Sa fare* viene letta direttamente dal file, senza
caricarlo: `ragiona`, `vede` (immagini), `MTP` / `DFlash` / `Eagle3` (accelerazioni).

| Opzione | A cosa serve |
|---|---|
| Ragionamento | Quanto pensa prima di rispondere. Solo i livelli che quel modello conosce. |
| Contesto | Quanto testo tiene a mente, in token. Va bene qualsiasi numero, ma più è grande più memoria usa. |
| Accelerazione | Il modello "indovina" alcuni token in anticipo e li verifica tutti insieme. Rende sul codice, meno sulla prosa. |
| Token per bozza | Quanti ne indovina per volta. Troppi rallentano: prova 1–3 con MTP, 3–7 con DFlash. |
| VRAM di sicurezza | Quanta VRAM lasciare libera. Se la GPU è usata solo per i modelli bastano 32–64 MiB. |
| Visione | Carica anche la parte che guarda le immagini (file `mmproj` nella stessa cartella). |
| Blocca se usa la memoria condivisa | Se il modello non sta in VRAM, Windows ne sposta un pezzo nella RAM *senza dirlo*, e la velocità crolla. Con la spunta ricevi un errore chiaro. |

Le opzioni vengono ricordate per ogni modello.

**A destra, il lavoro.** I progetti sono le cartelle in `progetti\`; con `+` ne crei una
o ne aggiungi una che sta altrove, col tasto destro la apri in Esplora file o la togli
dall'elenco (solo quelle aggiunte; i file restano). Sotto ci sono le conversazioni già fatte in quel
progetto: scegline una per riprenderla (● è l'ultima), oppure la prima riga per iniziarne
una nuova. *Msg* sono i tuoi messaggi, *Token* quanto contesto occupava la conversazione
dopo l'ultima risposta. Per eliminarne una: tasto destro → *Elimina* (o il tasto Canc);
va nel Cestino di Windows. Trascinando la riga tra le due liste decidi quanto spazio dare
a ciascuna.

*Conserva i ragionamenti dei turni vecchi*: se è spento, il modello non rilegge i
ragionamenti delle risposte passate e il contesto si riempie molto più piano. Si può
cambiare anche a metà conversazione, dentro Pi, con `/ragionamenti on` e `/ragionamenti off`:
al messaggio dopo il server rilegge una parte della conversazione, poi torna tutto veloce.
Alcuni modelli non lasciano scegliere, e alcuni li conservano solo nei turni in cui usano
strumenti: dipende da come sono fatti.

**Prova** fa tutto tranne aprire Pi e mostra un riepilogo di cosa è stato caricato davvero.

**Lascia aperto il launcher**: dopo aver aperto Pi la finestra resta, con i suoi messaggi.
Non tiene acceso il server: quando chiudi l'ultimo Pi, RAM e VRAM si liberano lo stesso.

**Più Pi insieme** si può, con lo stesso modello e le stesse impostazioni: rispondono uno
alla volta. Se riapri il launcher con un Pi aperto, un avviso sopra l'elenco dei modelli
dice cosa succede con le scelte che stai facendo; prima di ricaricare o cambiare il modello
sotto a un Pi aperto chiede conferma. La chiede anche se riapri una conversazione già aperta:
due Pi sulla stessa la dividerebbero in due rami.

Se un altro programma sta già usando llama.cpp, un avviso in alto dice quale modello usa
e quanta VRAM occupa. Il launcher non chiude mai server che non ha avviato lui.

## Dentro Pi

- Nella barra in basso: velocità di lettura e scrittura dell'ultima risposta e, con
  un'accelerazione attiva, la percentuale di token indovinati.
- `/log` apre una finestra con il log di llama.cpp in diretta.
- `/ragionamenti [on|off]`, vedi sopra.
- `/model` cambia il modello che stai usando; `/llama` carica e scarica sul server, ma non
  cambia quello in uso. Di solito conviene chiudere Pi e scegliere dalla finestra.

### Ricerca sul web

Il modello ha due strumenti in più: `web_fetch` legge una pagina, `web_search` cerca con
[Tavily](https://tavily.com). Per la ricerca serve una chiave (c'è un piano gratuito):
pulsante **Chiave…** nel riquadro *Sistema*. Resta solo sul tuo PC, in `~\.pi\agent\ricerca-web.json`.

Le pagine lette finiscono nel contesto e lo riempiono in fretta: fai domande precise. Una
pagina può anche contenere testo scritto per dare ordini al modello, e Pi esegue comandi
senza chiedere il permesso: attenzione ai siti di cui non ti fidi.

## Opzioni avanzate

`config\modelli.ini` contiene, per singolo modello o per famiglia (`[Qwen4-35B-A3B*]`), le
opzioni che la finestra non mostra, per esempio temperatura e campionamento, e i valori
proposti la prima volta. È commentato riga per riga.

## Se qualcosa non va

- **"IL MODELLO È SCONFINATO NELLA MEMORIA GPU CONDIVISA"**: chiudi gli altri programmi che
  usano la GPU, abbassa il contesto, alza la VRAM di sicurezza o togli l'accelerazione.
- **Il download non parte**: controlla che il firewall lasci uscire `curl.exe`.
- **Spegnere il server a mano** (di norma non serve): `avvia_pi.bat -ferma`.
- **Log**: in `stato\log\` (`router.log` e uno per modello, `guardiano.log`, `launcher.log`).
- Non creare variabili d'ambiente `LLAMA_...` in Windows: ogni llama-server del PC le
  leggerebbe come opzioni.

## Com'è fatto

```
avvia_pi.bat        da qui parte tutto
config\             modelli.ini
launcher\           il programma (Python, solo libreria standard + jinja2 inclusa in lib\)
pi-estensioni\      le estensioni che il launcher installa in Pi
progetti\           le tue cartelle di lavoro        (non nel repository)
modelli\            modelli, se vuoi tenerli qui     (non nel repository)
llama.cpp\          scaricato dal launcher           (non nel repository)
stato\              scelte, cache e log di questo PC (non nel repository)
```

Tutti i percorsi sono relativi: la cartella si può spostare. `finestra.py` è solo
l'interfaccia, il lavoro vero è in `lancio.py`. Fuori dalla cartella il launcher scrive
solo in `~\.pi\agent\`: la voce `llama.cpp` in `auth.json`, le estensioni `mpl-*.ts`,
`my-pi-launcher.json` e la chiave Tavily.

Provato su Windows 11 con una RTX 5070 da 12 GB e 32 GB di RAM.

## Licenza

[MIT](LICENSE): puoi usarlo, modificarlo e ridistribuirlo, mantenendo la nota di copyright.
Le librerie incluse in `launcher\lib\` (jinja2 e markupsafe) hanno la loro licenza BSD-3-Clause.
