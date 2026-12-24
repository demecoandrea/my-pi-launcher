"""La finestra del launcher (tkinter, libreria standard).

A sinistra i modelli e le opzioni dell'inferenza, a destra il lavoro: progetto,
conversazione, informazioni sul PC. In basso i messaggi e i pulsanti.
I lavori lunghi girano in un thread; la finestra riceve i messaggi da una coda.
"""
import ctypes
import os
import queue
import subprocess
import threading
import time
import tkinter as tk
import traceback
import webbrowser
from ctypes import wintypes
from pathlib import Path
from tkinter import filedialog, font, messagebox, simpledialog, ttk

import aggiorna
import config
import conversazioni
import modelli as mod_modelli
import pi
import server
import sessioni
import sistema

CONTESTI = [8192, 16384, 32768, 49152, 65536, 98304, 131072, 196608, 262144]
NESSUNA = "Nessuna"
NUOVA = "nuova"                      # riga "nuova conversazione" nell'elenco
GRIGIO, AMBRA, ROSSO = "#666666", "#9a5b00", "#b00020"


def _gb(byte: float) -> str:
    return f"{byte / 1024 ** 3:.1f}"


def _migliaia(n: int) -> str:
    """850 -> '850', 12345 -> '12,3K', 131072 -> '131K' ('' se non si sa)."""
    if n < 1000:
        return str(n or "")
    return f"{n / 1000:.0f}K" if n >= 99950 else f"{n / 1000:.1f}K".replace(".", ",")


class Finestra:
    def __init__(self, progetto_iniziale: str | None = None):
        try:                         # testo nitido sugli schermi ad alta risoluzione
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
        self.scelte = config.leggi_scelte()
        if progetto_iniziale:
            nome = conversazioni.nome_progetto(conversazioni.percorso_progetto(progetto_iniziale))
            if any(s in nome for s in "\\/:") and nome not in self.scelte["progetti_esterni"]:
                self.scelte["progetti_esterni"].append(nome)
            self.scelte["progetto"] = nome
        self.modelli: dict[str, mod_modelli.Modello] = {}
        self.conversazioni: dict[str, conversazioni.Conversazione] = {}
        self.modello_mostrato = ""   # modello a cui si riferiscono le opzioni sullo schermo
        self.coda: queue.Queue = queue.Queue()
        self.occupata = False
        self.chiusa = False
        self.avvisi = False          # l'ultimo lavoro ha scritto avvisi da leggere?
        self.timer: dict[str, str] = {}      # aggiornamenti periodici in attesa
        self.monitor = sistema.Monitor()

        self.root = root = tk.Tk()
        root.withdraw()              # nascosta finché non è costruita e al suo posto (_disponi)
        root.title(config.NOME)
        root.report_callback_exception = self.errore_imprevisto
        root.protocol("WM_DELETE_WINDOW", self.chiudi)
        self._stile()
        corpo = ttk.Frame(root, padding=12)
        corpo.pack(fill="both", expand=True)
        corpo.columnconfigure(0, weight=5, uniform="colonne")
        corpo.columnconfigure(1, weight=4, uniform="colonne")
        corpo.rowconfigure(2, weight=1)
        self.avviso_mancanze = ttk.Frame(corpo)
        self.avviso_mancanze.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.l_altri = ttk.Label(corpo, style="Avviso.TLabel", font=self.font_grassetto, justify="left")
        self.l_altri.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self.l_altri.grid_remove()
        self._sinistra(corpo).grid(row=2, column=0, sticky="nsew", padx=(0, 8))
        self._destra(corpo).grid(row=2, column=1, sticky="nsew", padx=(8, 0))
        self._basso(corpo).grid(row=3, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        root.bind("<Escape>", lambda e: self.chiudi())
        root.bind("<FocusIn>", lambda e: self._al_ritorno() if e.widget is root else None)

        self.aggiorna_mancanze()
        self.cerca_modelli()
        self.mostra_progetti()
        self.monitor.start()
        self.aggiorna_sistema()
        self.leggi_coda()
        threading.Thread(target=self._controlla_aggiornamenti, daemon=True).start()

        self.crescita = (0, 0)       # (altezza, spostamento in su) aggiunti per mostrare i messaggi
        self._disponi()
        root.bind("<Configure>", lambda e: self._finestra_mossa() if e.widget is root else None, add="+")
        self._in_primo_piano()
        root.focus_force()

    # -------------------------------------------------- posizione e dimensione
    def _disponi(self):
        """Dove e grande com'era l'ultima volta; al centro la prima volta, o se quel punto non è
        più su nessuno schermo (monitor scollegato)."""
        r, f = self.root, self.scelte["finestra"]
        r.update_idletasks()
        l, a = max(r.winfo_reqwidth(), self.px(1080)), r.winfo_reqheight()
        r.minsize(min(l, self.px(900)), min(a, self.px(620)))
        try:
            x, y, larga, alta = (int(f[k]) for k in ("x", "y", "larghezza", "altezza"))
            schermo = self._schermo(x + larga // 2, y + self.px(15))     # il centro della barra del titolo
        except (KeyError, TypeError, ValueError):
            schermo = None
        if schermo:
            l, a = min(larga, schermo[0]), min(alta, schermo[1])
        else:
            x, y = (r.winfo_screenwidth() - l) // 2, max(0, (r.winfo_screenheight() - a) // 3)
        r.geometry(f"{l}x{a}+{x}+{y}")
        r.deiconify()
        r.update_idletasks()         # la posizione va applicata prima di toccare altro della finestra
        if schermo and f.get("massimizzata"):
            r.state("zoomed")

    @staticmethod
    def _schermo(x: int, y: int) -> tuple[int, int] | None:
        """(larghezza, altezza) utili dello schermo che contiene quel punto, None se non c'è."""
        class Info(ctypes.Structure):        # MONITORINFO
            _fields_ = [("cbSize", wintypes.DWORD), ("tutto", wintypes.RECT), ("utile", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]
        u32 = ctypes.WinDLL("user32")
        u32.MonitorFromPoint.restype = wintypes.HMONITOR
        u32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        u32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(Info)]
        m, info = u32.MonitorFromPoint(wintypes.POINT(x, y), 0), Info(cbSize=ctypes.sizeof(Info))
        if not m or not u32.GetMonitorInfoW(m, ctypes.byref(info)):
            return None
        return info.utile.right - info.utile.left, info.utile.bottom - info.utile.top

    def _finestra_mossa(self):
        """Durante un trascinamento arrivano decine di eventi: si salva appena ci si ferma."""
        if "finestra" in self.timer:
            self.root.after_cancel(self.timer["finestra"])
        self.timer["finestra"] = self.root.after(300, self._ricorda_finestra)

    def _ricorda_finestra(self):
        stato = self.root.state()
        if stato == "zoomed":                # si tiene la misura normale, per quando la si riduce
            self.scelte["finestra"] = {**self.scelte["finestra"], "massimizzata": True}
        elif stato == "normal":
            r, (alta, su) = self.root, self.crescita
            self.scelte["finestra"] = {"x": r.winfo_x(), "y": r.winfo_y() + su, "larghezza": r.winfo_width(),
                                       "altezza": r.winfo_height() - alta, "massimizzata": False}
        self._ricorda_subito("finestra")

    def _in_primo_piano(self):
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.timer["primo_piano"] = self.root.after(500, lambda: self.root.attributes("-topmost", False))

    # ================================================== costruzione
    def px(self, n: int) -> int:
        """Pixel a 96 dpi -> pixel di questo schermo."""
        return round(n * self.root.winfo_fpixels("1i") / 96)

    def _stile(self):
        base = font.nametofont("TkDefaultFont")
        grassetto = base.copy()
        grassetto.configure(weight="bold")
        self.font_grassetto = grassetto
        s = ttk.Style()
        s.configure("Treeview", rowheight=round(base.metrics("linespace") * 1.35))
        s.configure("TLabelframe.Label", font=grassetto)
        s.configure("Nota.TLabel", foreground=GRIGIO)
        s.configure("Avviso.TLabel", foreground=AMBRA)
        s.configure("Avvia.TButton", font=grassetto)

    def _elenco(self, padre, colonne: list[tuple], righe: int) -> ttk.Treeview:
        """Tabella con barra di scorrimento. colonne = (id, titolo, larghezza, allineamento, elastica)."""
        cornice = ttk.Frame(padre)
        cornice.columnconfigure(0, weight=1)
        cornice.rowconfigure(0, weight=1)
        t = ttk.Treeview(cornice, columns=[c[0] for c in colonne], show="headings", height=righe,
                         selectmode="browse")
        for cid, titolo, larghezza, lato, elastica in colonne:
            t.heading(cid, text=titolo, anchor=lato)
            t.column(cid, width=self.px(larghezza), minwidth=self.px(40), anchor=lato, stretch=elastica)
        barra = ttk.Scrollbar(cornice, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=barra.set)
        t.grid(row=0, column=0, sticky="nsew")
        barra.grid(row=0, column=1, sticky="ns")
        t.cornice = cornice
        return t

    def _sinistra(self, padre):
        f = ttk.Labelframe(padre, text="Modelli e inferenza", padding=10)
        f.columnconfigure(0, weight=1)
        f.rowconfigure(3, weight=1)
        r = ttk.Frame(f)
        r.grid(row=0, column=0, sticky="ew")
        r.columnconfigure(1, weight=1)
        ttk.Label(r, text="Cartelle modelli").grid(row=0, column=0, padx=(0, 6))
        self.v_cartelle = tk.StringVar(value=self.scelte["cartelle_modelli"])
        e = ttk.Entry(r, textvariable=self.v_cartelle)
        e.grid(row=0, column=1, sticky="ew")
        e.bind("<Return>", lambda ev: self.cerca_modelli())
        e.bind("<FocusOut>", lambda ev: self.cerca_modelli(solo_se_cambiate=True))
        ttk.Button(r, text="+", width=3, command=self.aggiungi_cartella_modelli).grid(row=0, column=2, padx=(4, 0))
        ttk.Button(r, text="Cerca", width=7, command=self.cerca_modelli).grid(row=0, column=3, padx=(4, 0))
        self.l_modelli = ttk.Label(f, style="Nota.TLabel", justify="left")
        self.l_modelli.grid(row=1, column=0, sticky="w", pady=(2, 6))
        # Compare se il nostro server è già in uso da qualche Pi aperto
        self.l_in_uso = ttk.Label(f, style="Avviso.TLabel", justify="left")
        self.l_in_uso.grid(row=2, column=0, sticky="w", pady=(0, 6))
        self.l_in_uso.grid_remove()
        f.bind("<Configure>", lambda e: self.l_in_uso.configure(wraplength=max(200, e.width - self.px(30))))

        self.t_modelli = self._elenco(f, [("nome", "Modello", 270, "w", True), ("gb", "GB", 50, "e", False),
                                          ("max", "Contesto max", 90, "e", False),
                                          ("sa", "Sa fare", 170, "w", False)], righe=9)
        self.t_modelli.cornice.grid(row=3, column=0, sticky="nsew")
        self.t_modelli.bind("<<TreeviewSelect>>", lambda e: self.modello_scelto())

        o = ttk.Frame(f)
        o.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        o.columnconfigure(2, weight=1)

        def riga(n, testo):
            ttk.Label(o, text=testo).grid(row=n, column=0, sticky="w", pady=3, padx=(0, 10))
        riga(0, "Ragionamento")
        self.v_ragionamento = tk.StringVar()
        self.c_ragionamento = ttk.Combobox(o, textvariable=self.v_ragionamento, state="readonly", width=14)
        self.c_ragionamento.grid(row=0, column=1, sticky="w")
        riga(1, "Contesto (token)")
        self.v_contesto = tk.StringVar()
        self.c_contesto = ttk.Combobox(o, textvariable=self.v_contesto, width=14)
        self.c_contesto.grid(row=1, column=1, sticky="w")
        ttk.Label(o, text="più contesto = più memoria", style="Nota.TLabel").grid(row=1, column=2, sticky="w", padx=8)
        riga(2, "Accelerazione")
        self.v_acc = tk.StringVar()
        self.c_acc = ttk.Combobox(o, textvariable=self.v_acc, state="readonly", width=14)
        self.c_acc.grid(row=2, column=1, sticky="w")
        self.c_acc.bind("<<ComboboxSelected>>", lambda e: self._stato_bozza())
        b = ttk.Frame(o)
        b.grid(row=2, column=2, sticky="w", padx=8)
        self.l_bozza = ttk.Label(b, text="token per bozza")
        self.l_bozza.grid(row=0, column=0)
        self.v_bozza = tk.StringVar()
        self.s_bozza = ttk.Spinbox(b, from_=1, to=64, textvariable=self.v_bozza, width=4)
        self.s_bozza.grid(row=0, column=1, padx=6)
        self.l_acc = ttk.Label(b, style="Nota.TLabel")
        self.l_acc.grid(row=0, column=2)
        riga(3, "VRAM di sicurezza")
        self.v_vram = tk.StringVar(value=str(self.scelte["vram_margine"]))
        ttk.Spinbox(o, from_=0, to=8192, increment=32, textvariable=self.v_vram, width=12).grid(row=3, column=1, sticky="w")
        ttk.Label(o, text="MiB lasciati liberi da llama.cpp", style="Nota.TLabel").grid(row=3, column=2, sticky="w", padx=8)
        self.v_visione = tk.BooleanVar()
        self.k_visione = ttk.Checkbutton(o, text="Visione: può guardare immagini (occupa altra VRAM)", variable=self.v_visione)
        self.k_visione.grid(row=4, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.v_blocca = tk.BooleanVar(value=self.scelte["blocca_condivisa"])
        ttk.Checkbutton(o, text="Blocca se il modello usa la memoria GPU condivisa (molto lenta)",
                        variable=self.v_blocca, command=lambda: self._casella("blocca_condivisa", self.v_blocca)).grid(row=5, column=0, columnspan=3, sticky="w", pady=(2, 0))
        ttk.Button(o, text="Opzioni avanzate (modelli.ini)…",
                   command=lambda: subprocess.Popen(["notepad", str(config.FILE_MODELLI_INI)])
                   ).grid(row=6, column=0, columnspan=3, sticky="w", pady=(8, 0))
        return f

    def _destra(self, padre):
        d = ttk.Frame(padre)
        d.columnconfigure(0, weight=1)
        d.rowconfigure(0, weight=1)
        f = ttk.Labelframe(d, text="Lavoro", padding=10)
        f.grid(row=0, column=0, sticky="nsew")
        f.columnconfigure(0, weight=1)
        f.rowconfigure(0, weight=1)
        # Le due liste si dividono l'altezza con un divisorio trascinabile (vedi _applica_divisione)
        self.divisorio = tk.PanedWindow(f, orient="vertical", sashwidth=self.px(7), sashrelief="groove",
                                        borderwidth=0, opaqueresize=True)
        self.divisorio.grid(row=0, column=0, sticky="nsew")
        sopra, sotto = ttk.Frame(self.divisorio), ttk.Frame(self.divisorio)
        self.minimi = self.px(75), self.px(100)      # titolo e un paio di righe sempre visibili
        for riquadro, minimo in zip((sopra, sotto), self.minimi):
            riquadro.columnconfigure(0, weight=1)
            riquadro.rowconfigure(1, weight=1)
            self.divisorio.add(riquadro, minsize=minimo, sticky="nsew")
        # after_idle: prima il pannello deve aver finito di sistemarsi alla nuova altezza
        self.divisorio.bind("<Configure>", lambda e: self.root.after_idle(self._applica_divisione))
        self.divisorio.bind("<ButtonRelease-1>", lambda e: self.root.after_idle(self._divisione_trascinata))

        def testata(riquadro, testo, *pulsanti):
            t = ttk.Frame(riquadro)
            t.grid(row=0, column=0, sticky="ew", pady=(0 if riquadro is sopra else 3, 3))
            t.columnconfigure(0, weight=1)
            ttk.Label(t, text=testo).grid(row=0, column=0, sticky="w")
            for i, (nome, comando) in enumerate(pulsanti, 1):
                ttk.Button(t, text=nome, command=comando, width=max(3, len(nome) + 1)).grid(row=0, column=i, padx=(4, 0))
            return t
        self.menu_aggiungi = tk.Menu(self.root, tearoff=False)
        self.menu_aggiungi.add_command(label="Nuovo progetto…", command=self.nuovo_progetto)
        self.menu_aggiungi.add_command(label="Aggiungi una cartella esistente…", command=self.aggiungi_progetto)
        self.menu_progetto = tk.Menu(self.root, tearoff=False)
        self.menu_progetto.add_command(label="Apri in Esplora file", command=self.apri_cartella)
        self.menu_progetto.add_command(label="Togli dall'elenco (i file restano)", command=self.togli_progetto)
        ttk.Label(testata(sopra, "Progetto", ("+", lambda: self.menu_aggiungi.tk_popup(*self.root.winfo_pointerxy()))),
                  text="tasto destro per altre azioni", style="Nota.TLabel").grid(row=0, column=0, sticky="e", padx=(0, 6))
        self.t_progetti = self._elenco(sopra, [("nome", "Cartella", 240, "w", True), ("n", "Conversazioni", 150, "e", False)], righe=3)
        self.t_progetti.configure(show="")
        self.t_progetti.cornice.grid(row=1, column=0, sticky="nsew")
        self.t_progetti.bind("<<TreeviewSelect>>", lambda e: self.mostra_conversazioni())
        self.t_progetti.bind("<Button-3>", self._menu_del_progetto)

        ttk.Label(testata(sotto, "Conversazione"), text="tasto destro per eliminare", style="Nota.TLabel"
                  ).grid(row=0, column=1, sticky="e")
        self.menu_conv = tk.Menu(self.root, tearoff=False)
        self.menu_conv.add_command(label="Elimina questa conversazione…", command=self.elimina_conversazione)
        self.t_conv = self._elenco(sotto, [("quando", "Quando", 95, "w", False), ("titolo", "Primo messaggio", 200, "w", True),
                                       ("n", "Msg", 40, "e", False), ("token", "Token", 55, "e", False)], righe=7)
        self.t_conv.tag_configure("nuova", font=self.font_grassetto)
        self.t_conv.cornice.grid(row=1, column=0, sticky="nsew")
        self.t_conv.bind("<<TreeviewSelect>>", lambda e: self._descrivi_conversazione())
        self.t_conv.bind("<Delete>", lambda e: self.elimina_conversazione())
        self.t_conv.bind("<Button-3>", self._menu_conversazione)
        self.l_conv = ttk.Label(f, style="Nota.TLabel", justify="left")
        self.l_conv.grid(row=1, column=0, sticky="w", pady=(3, 0))
        self.v_conserva = tk.BooleanVar(value=self.scelte["conserva_ragionamenti"])
        self.k_conserva = ttk.Checkbutton(f, text="Conserva i ragionamenti dei turni vecchi", variable=self.v_conserva,
                                          command=lambda: self._casella("conserva_ragionamenti", self.v_conserva))
        self.k_conserva.grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.l_conserva = ttk.Label(f, style="Nota.TLabel", justify="left")
        self.l_conserva.grid(row=3, column=0, sticky="w")

        s = ttk.Labelframe(d, text="Sistema", padding=10)
        s.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        s.columnconfigure(1, weight=1)
        self.l_sis = {}
        for i, (chiave, nome) in enumerate([("cpu", "CPU"), ("ram", "RAM"), ("gpu", "GPU"), ("vram", "VRAM"),
                                            ("llama", "llama.cpp"), ("pi", "Pi"), ("web", "Ricerca web")]):
            ttk.Label(s, text=nome, style="Nota.TLabel").grid(row=i, column=0, sticky="w", padx=(0, 10))
            self.l_sis[chiave] = ttk.Label(s)
            self.l_sis[chiave].grid(row=i, column=1, sticky="w")
        self.barre = {}
        for riga_, chiave in ((1, "ram"), (3, "vram")):
            self.barre[chiave] = ttk.Progressbar(s, length=self.px(90), maximum=100)
            self.barre[chiave].grid(row=riga_, column=2, sticky="e")
        self.b_llama = ttk.Button(s, text="Aggiorna", command=self.installa_llama)
        self.b_llama.grid(row=4, column=2, sticky="e")
        self.b_llama.grid_remove()
        ttk.Button(s, text="Chiave…", command=self.chiave_web).grid(row=6, column=2, sticky="e")
        # i testi lunghi vanno a capo seguendo la larghezza della colonna
        d.bind("<Configure>", lambda e: [l.configure(wraplength=max(200, e.width - self.px(30)))
                                         for l in (self.l_conserva, self.l_conv)])
        return d

    def _basso(self, padre):
        f = ttk.Frame(padre)
        f.columnconfigure(0, weight=1)
        self.messaggi = tk.Text(f, height=7, wrap="word", state="disabled", relief="solid", borderwidth=1,
                                font="TkFixedFont", padx=6, pady=4)
        self.messaggi.tag_configure("avviso", foreground=AMBRA)
        self.messaggi.tag_configure("errore", foreground=ROSSO)
        self.messaggi.grid(row=0, column=0, columnspan=5, sticky="ew", pady=(0, 10))
        self.messaggi.grid_remove()  # compare quando c'è qualcosa da dire
        self.attesa = ttk.Progressbar(f, mode="indeterminate", length=self.px(160))
        self.attesa.grid(row=1, column=0, sticky="w")
        self.attesa.grid_remove()
        self.v_resta = tk.BooleanVar(value=self.scelte["resta_aperto"])
        ttk.Checkbutton(f, text="Lascia aperto il launcher", variable=self.v_resta,
                        command=lambda: self._casella("resta_aperto", self.v_resta)).grid(row=1, column=1, padx=(4, 12))
        self.b_prova = ttk.Button(f, text="Prova", command=lambda: self.conferma(prova=True))
        self.b_prova.grid(row=1, column=2, padx=4)
        ttk.Button(f, text="Chiudi", command=self.chiudi).grid(row=1, column=3, padx=4)
        self.b_avvia = ttk.Button(f, text="Avvia Pi", style="Avvia.TButton", command=self.conferma, default="active")
        self.b_avvia.grid(row=1, column=4, padx=(4, 0), ipadx=self.px(14))
        return f

    # ================================================== modelli
    @staticmethod
    def _seleziona(tabella, iid):
        if tabella.exists(iid):
            tabella.selection_set(iid)
            tabella.focus(iid)
            tabella.see(iid)

    def aggiungi_cartella_modelli(self):
        scelta = filedialog.askdirectory(parent=self.root, title="Cartella con i modelli .gguf")
        if scelta:
            attuali = [c.strip() for c in self.v_cartelle.get().split(";") if c.strip()]
            self.v_cartelle.set(" ; ".join(attuali + [str(Path(scelta))]))
            self.cerca_modelli()

    def cerca_modelli(self, solo_se_cambiate=False):
        testo = self.v_cartelle.get().strip()
        if solo_se_cambiate and testo == self.scelte["cartelle_modelli"]:
            return
        self._ricorda_opzioni()
        self.scelte["cartelle_modelli"] = testo
        self._ricorda_subito("cartelle_modelli")
        elenco, avvisi = mod_modelli.scopri_modelli(config.cartelle_modelli(testo))
        self.modelli = {m.id: m for m in elenco}
        self.modello_mostrato = ""
        self.t_modelli.delete(*self.t_modelli.get_children())
        for m in elenco:
            sa = [t for t, c in (("ragiona", m.livelli != ["off"]), ("vede", m.mmproj)) if c]
            sa += [mod_modelli.NOMI_TIPO.get(t, t) for t in m.accelerazioni]
            self.t_modelli.insert("", "end", iid=m.id, values=(
                m.id, f"{m.gb:.1f}", f"{m.contesto_max // 1024}K" if m.contesto_max else "?", " · ".join(sa)))
        self.l_modelli.configure(
            text="\n".join(avvisi) or (f"{len(elenco)} modelli. I file vengono solo letti." if elenco else
                                       "Nessun modello .gguf in queste cartelle (separale con ;)."),
            style="Avviso.TLabel" if avvisi or not elenco else "Nota.TLabel")
        if elenco:
            self._seleziona(self.t_modelli, self.scelte["modello"] if self.scelte["modello"] in self.modelli
                            else elenco[0].id)

    def modello(self) -> mod_modelli.Modello | None:
        sel = self.t_modelli.selection()
        return self.modelli.get(sel[0]) if sel else None

    def modello_scelto(self):
        m = self.modello()
        if not m or m.id == self.modello_mostrato:
            return
        self._ricorda_opzioni()
        self.modello_mostrato = m.id
        s = mod_modelli.scelte_del_modello(m, self.scelte)
        self.c_ragionamento.configure(values=m.livelli, state="readonly" if len(m.livelli) > 1 else "disabled")
        self.v_ragionamento.set(s["ragionamento"])
        self.c_contesto.configure(values=[c for c in CONTESTI if not m.contesto_max or c <= m.contesto_max])
        self.v_contesto.set(str(s["contesto"]))
        self.nomi_acc = {NESSUNA: ""} | {mod_modelli.NOMI_TIPO.get(t, t): t for t in m.accelerazioni}
        self.c_acc.configure(values=list(self.nomi_acc), state="readonly" if m.accelerazioni else "disabled")
        self.v_acc.set(next(n for n, t in self.nomi_acc.items() if t == s["accelerazione"]))
        self.v_bozza.set(str(s["bozza_max"]))
        self._stato_bozza()
        self.v_visione.set(s["visione"])
        self.k_visione.configure(state="normal" if m.mmproj else "disabled")
        testo = {"scelta": "Senza spunta il contesto si riempie molto più piano. Si cambia anche dentro Pi: /ragionamenti",
                 "sempre": "Questo modello li conserva sempre: il suo template non permette di scegliere.",
                 "mai": "Questo modello non li conserva mai: il suo template li toglie."}[m.ragionamenti_vecchi]
        self.l_conserva.configure(text=testo)
        self.k_conserva.configure(state="normal" if m.ragionamenti_vecchi == "scelta" else "disabled")

    def _stato_bozza(self):
        tipo = self.nomi_acc.get(self.v_acc.get(), "")
        self.s_bozza.configure(state="normal" if tipo else "disabled")
        m = self.modelli.get(self.modello_mostrato)
        bozza = m.accelerazioni.get(tipo) if m and tipo else None
        self.l_acc.configure(text="non disponibile per questo modello" if m and not m.accelerazioni
                             else f"+{_gb(bozza.stat().st_size)} GB" if bozza else "")

    def _ricorda_opzioni(self) -> bool:
        """Salva nelle scelte (in memoria) le opzioni sullo schermo. False se i numeri non sono validi."""
        m = self.modelli.get(self.modello_mostrato)
        if not m:
            return True
        try:
            contesto = int(self.v_contesto.get().replace(".", "").strip())
            bozza = int(self.v_bozza.get())
            if contesto < 2048 or bozza < 1 or (m.contesto_max and contesto > m.contesto_max):
                return False
        except ValueError:
            return False
        self.scelte["per_modello"][m.id] = {
            "ragionamento": self.v_ragionamento.get(), "contesto": contesto,
            "accelerazione": self.nomi_acc.get(self.v_acc.get(), ""), "bozza_max": bozza,
            "visione": self.v_visione.get()}
        return True

    # ================================================== progetti e conversazioni
    def _applica_divisione(self):
        """Mette il divisorio alla percentuale scelta: ridimensionando la finestra le due liste
        crescono e calano in proporzione."""
        if self.chiusa:
            return
        altezza = self.divisorio.winfo_height()
        sopra, sotto = self.minimi
        if altezza > sopra + sotto:
            y = round(altezza * self.scelte["divisione_liste"])
            self.divisorio.sash_place(0, 0, min(max(y, sopra), altezza - sotto))

    def _divisione_trascinata(self):
        quota = round(self.divisorio.sash_coord(0)[1] / max(1, self.divisorio.winfo_height()), 3)
        if abs(quota - self.scelte["divisione_liste"]) > 0.004:
            self.scelte["divisione_liste"] = quota
            self._ricorda_subito("divisione_liste")

    def mostra_progetti(self):
        self.t_progetti.delete(*self.t_progetti.get_children())
        nomi = conversazioni.progetti(self.scelte["progetti_esterni"])
        for n in nomi:
            esterno = any(s in n for s in "\\/:")
            self.t_progetti.insert("", "end", iid=n, values=(f"{Path(n).name}   ({n})" if esterno else n, ""))
        self._conta_conversazioni()
        self._seleziona(self.t_progetti, self.scelte["progetto"] if self.scelte["progetto"] in nomi else "chat")

    def _conta_conversazioni(self):
        for n in self.t_progetti.get_children():
            quante = len(conversazioni.conversazioni(conversazioni.percorso_progetto(n)))
            self.t_progetti.set(n, "n", {0: "nessuna conversazione", 1: "1 conversazione"}.get(quante, f"{quante} conversazioni"))

    def _menu_del_progetto(self, evento):
        """Tasto destro su un progetto. Solo le cartelle aggiunte a mano si possono togliere."""
        riga = self.t_progetti.identify_row(evento.y)
        if riga:
            self._seleziona(self.t_progetti, riga)
            self.menu_progetto.entryconfigure(1, state="normal" if riga in self.scelte["progetti_esterni"] else "disabled")
            self.menu_progetto.tk_popup(evento.x_root, evento.y_root)

    def _ricorda_subito(self, chiave: str):
        """Salva una sola scelta senza aspettare Avvia (le altre sullo schermo possono essere a metà)."""
        salvate = config.leggi_scelte()
        if salvate[chiave] != self.scelte[chiave]:
            salvate[chiave] = self.scelte[chiave]
            config.scrivi_scelte(salvate)

    def _casella(self, chiave: str, variabile: tk.BooleanVar):
        self.scelte[chiave] = variabile.get()
        self._ricorda_subito(chiave)

    def progetto(self) -> Path:
        sel = self.t_progetti.selection()
        return conversazioni.percorso_progetto(sel[0] if sel else "chat")

    def nuovo_progetto(self):
        nome = simpledialog.askstring("Nuovo progetto", "Nome della cartella (verrà creata in progetti\\):", parent=self.root)
        nome = (nome or "").strip().rstrip(".")
        if not nome:
            return
        if any(c in nome for c in '\\/:*?"<>|'):
            messagebox.showerror(config.NOME, 'Il nome non può contenere  \\ / : * ? " < > |', parent=self.root)
            return
        (config.PROGETTI_DIR / nome).mkdir(parents=True, exist_ok=True)
        self.scelte["progetto"] = nome
        self.mostra_progetti()

    def aggiungi_progetto(self):
        scelta = filedialog.askdirectory(parent=self.root, title="Cartella di lavoro")
        if scelta:
            nome = conversazioni.nome_progetto(Path(scelta))
            if any(s in nome for s in "\\/:") and nome not in self.scelte["progetti_esterni"]:
                self.scelte["progetti_esterni"].append(nome)
                self._ricorda_subito("progetti_esterni")
            self.scelte["progetto"] = nome
            self.mostra_progetti()

    def togli_progetto(self):
        nome = (self.t_progetti.selection() or ("",))[0]
        if nome in self.scelte["progetti_esterni"]:      # dimentica la cartella, non cancella niente
            self.scelte["progetti_esterni"].remove(nome)
            self._ricorda_subito("progetti_esterni")
            self.mostra_progetti()

    def apri_cartella(self):
        os.startfile(self.progetto())

    def _al_ritorno(self):
        """La finestra può restare aperta mentre si usa Pi: tornandoci, l'elenco si aggiorna."""
        self._conta_conversazioni()
        mostrate = [(c.file, c.modificata) for c in self.conversazioni.values()]
        if [(c.file, c.modificata) for c in conversazioni.conversazioni(self.progetto())] == mostrate:
            return
        scelta = self.conversazione()
        self.mostra_conversazioni()
        self._seleziona(self.t_conv, next((i for i, c in self.conversazioni.items()
                                           if scelta and c.file == scelta.file), NUOVA))

    def mostra_conversazioni(self):
        self.t_conv.delete(*self.t_conv.get_children())
        self.t_conv.insert("", "end", iid=NUOVA, values=("", "+ Nuova conversazione", "", ""), tags=("nuova",))
        self.conversazioni = {}
        for i, c in enumerate(conversazioni.conversazioni(self.progetto())):
            iid = f"c{i}"
            self.conversazioni[iid] = c
            quando = ("● " if i == 0 else "   ") + conversazioni.quando(c.modificata)
            self.t_conv.insert("", "end", iid=iid, values=(quando, c.titolo[:200], c.messaggi, _migliaia(c.token)))
        self._seleziona(self.t_conv, "c0" if self.scelte["riprendi"] and self.conversazioni else NUOVA)

    def conversazione(self) -> conversazioni.Conversazione | None:
        sel = self.t_conv.selection()
        return self.conversazioni.get(sel[0]) if sel else None

    def _descrivi_conversazione(self):
        c = self.conversazione()
        # Sempre due righe: se l'altezza cambiasse, l'elenco si sposterebbe sotto al mouse
        if c:
            ultimo = f"Ultimo: «{c.ultimo[:48]}{'…' if len(c.ultimo) > 48 else ''}»"
            testo = f"{ultimo}\nFatta con {c.modello or '?'}"
        else:
            testo = "Inizia una conversazione nuova.\n● = l'ultima usata"
        self.l_conv.configure(text=testo)

    def _menu_conversazione(self, evento):
        """Tasto destro: seleziona la riga sotto al mouse e apre il menu (non su 'Nuova conversazione')."""
        riga = self.t_conv.identify_row(evento.y)
        if riga in self.conversazioni:
            self._seleziona(self.t_conv, riga)
            self.menu_conv.tk_popup(evento.x_root, evento.y_root)

    def elimina_conversazione(self):
        c = self.conversazione()
        if not c:
            return
        # Un Pi aperto continuerebbe a scrivere nel file, lasciandone uno monco
        if any(u.get("cartella") == str(self.progetto()) for u in sessioni.utilizzatori() if u["tipo"] == "pi"):
            messagebox.showwarning(config.NOME, "C'è un Pi aperto in questo progetto e potrebbe usare questa "
                                   "conversazione.\n\nChiudilo, poi riprova.", parent=self.root)
            return
        titolo = c.titolo if len(c.titolo) <= 80 else c.titolo[:80] + "…"
        if not messagebox.askyesno(config.NOME, f"Elimino questa conversazione?\n\n«{titolo}»\n"
                                   f"{conversazioni.quando(c.modificata)} · messaggi: {c.messaggi} · token: {_migliaia(c.token) or '?'}\n\n"
                                   "Va nel Cestino di Windows: da lì si può ripristinare.",
                                   icon="warning", default="no", parent=self.root):
            return
        try:
            conversazioni.elimina(c)
        except OSError as e:
            messagebox.showerror(config.NOME, str(e), parent=self.root)
        self._conta_conversazioni()
        self.mostra_conversazioni()
        self._seleziona(self.t_conv, NUOVA)

    # ================================================== sistema
    def aggiorna_sistema(self):
        foto, mon = self.monitor.foto, self.monitor
        self.l_sis["cpu"].configure(text=mon.cpu)
        self.l_sis["gpu"].configure(text=f"{mon.gpu.nome} · driver {mon.gpu.driver}" if mon.gpu.presente
                                    else "nessuna GPU NVIDIA trovata")
        if foto:
            r, g = foto["ram"], foto["gpu"]
            self.l_sis["ram"].configure(text=f"{_gb(r['usata'])} usati, {_gb(r['libera'])} liberi di {_gb(r['totale'])} GB")
            self.barre["ram"]["value"] = 100 * r["usata"] / r["totale"]
            if g:
                self.l_sis["vram"].configure(text=f"{_gb(g['usata'])} usati, {_gb(g['libera'])} liberi di "
                                                  f"{_gb(g['totale'])} GB · {g['uso']}% · {g['gradi']}°C")
                self.barre["vram"]["value"] = 100 * g["usata"] / g["totale"]
            if foto["altri"]:
                self.l_altri.configure(text="\n".join("⚠ " + self._descrivi_altro(a) for a in foto["altri"]))
                self.l_altri.grid()
            else:
                self.l_altri.grid_remove()
        testo = "" if self.occupata else self._server_in_uso()[0]
        self.l_in_uso.configure(text=testo)
        self.l_in_uso.grid() if testo else self.l_in_uso.grid_remove()
        self.l_sis["pi"].configure(text=pi.versione_pi() or "non installato")
        self.l_sis["web"].configure(text="attiva (Tavily)" if pi.ricerca_web_configurata()
                                    else "manca la chiave Tavily (la lettura delle pagine funziona)")
        self.l_sis["llama"].configure(text=sistema.versione_llama() or "non installato")
        self._ripeti(1000, self.aggiorna_sistema)

    def _server_in_uso(self) -> tuple[str, bool]:
        """(cosa succede avviando il modello scelto mentre altri Pi usano il server, disturba?)
        ("", False) se non c'è nessun Pi aperto."""
        aperti = [u for u in sessioni.utilizzatori() if u["tipo"] == "pi"]
        m = self.modello()
        if not aperti or not m or not server.nostro_router():
            return "", False
        uno = len(aperti) == 1
        nomi = sorted({u.get("modello") or "?" for u in aperti})
        inizio = (f"⚠ Il server è già in uso: {'un Pi aperto' if uno else f'{len(aperti)} Pi aperti'} "
                  f"con {', '.join(nomi)}.\n")
        quei = "quel Pi" if uno else "quei Pi"
        if nomi != [m.id]:
            return inizio + (f"Il server tiene un modello alla volta: caricando {m.id}, {quei} non "
                             f"{'potrà' if uno else 'potranno'} più rispondere."), True
        self._ricorda_opzioni()
        try:
            scelte = {**self.scelte, "vram_margine": int(self.v_vram.get())}
        except ValueError:
            scelte = self.scelte
        if mod_modelli.da_ricaricare(m, scelte, server.FILE_PRESET):
            return inizio + (f"Con le impostazioni scelte qui il modello va ricaricato: se {quei} "
                             f"{'sta' if uno else 'stanno'} rispondendo si interrompe, e {'crederà' if uno else 'crederanno'} "
                             "di avere ancora il contesto di prima."), True
        # Misurato: alternando due conversazioni si rilegge pochissimo (llama.cpp le tiene da parte
        # in RAM, --cache-ram), ma con un solo slot chi scrive per secondo aspetta.
        return inizio + ("Puoi aprirne un altro con lo stesso modello, ma risponde a uno alla volta: "
                         "se scrivi in due Pi insieme, il secondo aspetta."), False

    @staticmethod
    def _descrivi_altro(a: dict) -> str:
        cosa = f" con {a['modello']}" if a["modello"] else ""
        return (f"Un altro llama.cpp è attivo{cosa}: usa {a['vram'] / 1024:.1f} GB di VRAM (porta {a['porta']}).\n"
                f"     {a['percorso']}")

    def chiave_web(self):
        if messagebox.askyesno("Ricerca web", "La ricerca web usa Tavily (tavily.com): serve una chiave, il piano "
                               "gratuito basta per provare.\n\nVuoi aprire il sito per crearla o copiarla?",
                               parent=self.root):
            webbrowser.open("https://app.tavily.com")
        chiave = simpledialog.askstring("Ricerca web", "Incolla la chiave Tavily (inizia con tvly-).\n"
                                        "Resta solo su questo PC.", show="•", parent=self.root)
        if chiave is None:
            return
        if not chiave.strip().startswith("tvly-"):
            messagebox.showerror("Ricerca web", "Non sembra una chiave Tavily: deve iniziare con tvly-", parent=self.root)
            return
        pi.imposta_chiave_web(chiave)

    # ================================================== installazione e aggiornamenti
    def aggiorna_mancanze(self):
        for w in self.avviso_mancanze.winfo_children():
            w.destroy()
        mancanze = aggiorna.mancanze()
        self.b_avvia.configure(state="disabled" if mancanze else "normal")
        self.b_prova.configure(state="disabled" if mancanze else "normal")
        if not mancanze:
            return
        ttk.Label(self.avviso_mancanze, style="Avviso.TLabel", font=self.font_grassetto,
                  text="Per iniziare manca: " + ", ".join(m.nome for m in mancanze)).pack(side="left", pady=(0, 8))
        if any(m.comando for m in mancanze):
            ttk.Button(self.avviso_mancanze, text="Installa i programmi mancanti…",
                       command=self.installa_programmi).pack(side="right", padx=4, pady=(0, 8))
        if any(m.nome == "llama.cpp" for m in mancanze):
            ttk.Button(self.avviso_mancanze, text="Scarica llama.cpp", command=self.installa_llama
                       ).pack(side="right", padx=4, pady=(0, 8))

    def installa_programmi(self):
        comandi = [m.comando for m in aggiorna.mancanze() if m.comando]
        if messagebox.askokcancel(config.NOME, "Apro una finestra che esegue questi comandi:\n\n" + "\n".join(comandi) +
                                  "\n\nAlla fine chiudi e riapri il launcher.", parent=self.root):
            aggiorna.esegui_in_console(comandi)

    def _controlla_aggiornamenti(self):
        nuova = aggiorna.aggiornamento_disponibile()
        if nuova:
            self.coda.put(("nuova_llama", nuova))

    def installa_llama(self):
        if any(u["tipo"] == "pi" for u in sessioni.utilizzatori()):
            messagebox.showwarning(config.NOME, "Prima chiudi le finestre di Pi aperte: usano llama.cpp.", parent=self.root)
            return
        self.esegui_in_sottofondo(lambda scrivi: aggiorna.installa_llama(self.monitor.gpu.cuda, scrivi),
                                  alla_fine=lambda: (self.b_llama.grid_remove(), self.aggiorna_mancanze()))

    # ================================================== avvio
    def raccogli(self) -> bool:
        """Dallo schermo alle scelte salvate. False (con messaggio) se qualcosa non va."""
        m = self.modello()
        if not m:
            messagebox.showerror(config.NOME, "Scegli un modello.", parent=self.root)
            return False
        if not self._ricorda_opzioni():
            massimo = f" e {m.contesto_max}" if m.contesto_max else " in su"
            messagebox.showerror(config.NOME, f"Il contesto deve essere un numero tra 2048{massimo}, "
                                 "i token per bozza almeno 1.", parent=self.root)
            return False
        try:
            vram = int(self.v_vram.get())
            if vram < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror(config.NOME, "La VRAM di sicurezza deve essere un numero (MiB).", parent=self.root)
            return False
        self.scelte.update(modello=m.id, vram_margine=vram, blocca_condivisa=self.v_blocca.get(),
                           conserva_ragionamenti=self.v_conserva.get(),
                           resta_aperto=self.v_resta.get(),
                           progetto=(self.t_progetti.selection() or ("chat",))[0],
                           riprendi=self.conversazione() is not None)
        config.scrivi_scelte(self.scelte)
        return True

    def conferma(self, prova=False):
        if self.occupata or not self.raccogli():
            return
        m = self.modello()
        altri = [a for a in self.monitor.foto.get("altri", []) if a["vram"] > 500]
        if altri and not messagebox.askyesno(
                config.NOME, "\n\n".join(self._descrivi_altro(a) for a in altri) +
                "\n\nI due modelli si contenderebbero la GPU. Continuo lo stesso?", icon="warning", parent=self.root):
            return
        testo, disturba = self._server_in_uso()
        if disturba and not messagebox.askyesno(config.NOME, testo + "\n\nContinuo?", icon="warning", parent=self.root):
            return
        c = self.conversazione()
        aperta = sessioni.conversazione_aperta(c.file, self.progetto()) if c and c.file.exists() and not prova else ""
        if aperta and not messagebox.askyesno(
                config.NOME, ("Questa conversazione è già aperta in un altro Pi." if aperta == "si" else
                              "Questa conversazione sembra già aperta in un altro Pi: è stata usata dopo che "
                              "quel Pi è partito.") +
                "\n\nI due Pi non si vedono tra loro: la conversazione si dividerebbe in due rami e, riaprendola, "
                "vedresti solo quello usato per ultimo.\n\nContinuo lo stesso?",
                icon="warning", default="no", parent=self.root):
            return
        import lancio
        progetto, elenco, scelte = self.progetto(), list(self.modelli.values()), self.scelte
        self.esegui_in_sottofondo(
            lambda scrivi: lancio.esegui(scelte, elenco, progetto, c.file if c else None, prova, scrivi),
            alla_fine=None if prova else self._pi_aperto)

    def _pi_aperto(self):
        """Pi è partito: la finestra si chiude, a meno che si voglia tenerla o ci siano avvisi da leggere."""
        if not self.avvisi and not self.v_resta.get():
            self.chiudi()
            return
        # La finestra resta, ma non deve tenere acceso il server: ora lo usa solo Pi
        sessioni.fine_utilizzo(os.getpid(), "launcher")
        self._al_ritorno()
        self._seleziona(self.t_conv, NUOVA)      # un secondo Avvia non riapre per sbaglio la stessa
        if self.avvisi:
            self.scrivi("\nPi è aperto. Questa finestra è rimasta per farti leggere l'avviso qui sopra: "
                        "chiudila quando vuoi.", "avviso")
            self._in_primo_piano()
        else:
            self.scrivi("\nPi è aperto. Quando lo chiudi il server si spegne, anche se questa finestra resta aperta.")

    def esegui_in_sottofondo(self, lavoro, alla_fine=None):
        self.occupata = True
        self.avvisi = False
        self.b_avvia.configure(state="disabled")
        self.b_prova.configure(state="disabled")
        self.messaggi.configure(state="normal")
        self.messaggi.delete("1.0", "end")
        self.messaggi.configure(state="disabled")
        self._mostra_messaggi()
        self.attesa.grid()
        self.attesa.start(12)

        def corri():
            try:
                lavoro(lambda testo="": self.coda.put(("testo", str(testo))))
                self.coda.put(("fine", alla_fine))
            except Exception as e:
                previsto = isinstance(e, (RuntimeError, OSError)) or type(e).__name__.startswith("Errore")
                self.coda.put(("errore", str(e) if previsto else traceback.format_exc()))
        threading.Thread(target=corri, daemon=True).start()

    def leggi_coda(self):
        while True:
            try:
                tipo, dato = self.coda.get_nowait()
            except queue.Empty:
                break
            if tipo == "testo":
                avviso = dato.startswith(("AVVISO", "ATTENZIONE"))
                self.avvisi = self.avvisi or avviso
                self.scrivi(dato, "avviso" if avviso else "")
            elif tipo == "nuova_llama":
                self.b_llama.configure(text=f"Aggiorna a {dato}")
                self.b_llama.grid()
            else:
                self.occupata = False
                self.attesa.stop()
                self.attesa.grid_remove()
                self.aggiorna_mancanze()
                if tipo == "errore":
                    self.scrivi("\nERRORE: " + dato, "errore")
                elif dato:
                    dato()
            if self.chiusa:          # il lavoro finito ha chiuso la finestra (Pi aperto)
                return
        self._ripeti(100, self.leggi_coda)

    def _ripeti(self, ms: int, funzione):
        self.timer[funzione.__name__] = self.root.after(ms, funzione)

    def _mostra_messaggi(self):
        """La prima volta la finestra si allunga, così gli elenchi non si schiacciano."""
        if self.messaggi.winfo_ismapped():
            return
        self.messaggi.grid()
        if self.root.state() == "zoomed":
            return
        self.root.update_idletasks()
        r = self.root
        bordo = r.winfo_rooty() - r.winfo_y()                      # barra del titolo
        altezza = min(r.winfo_height() + self.messaggi.winfo_reqheight() + self.px(10),
                      r.winfo_screenheight() - bordo - self.px(60))     # 60: barra delle applicazioni
        y = max(0, min(r.winfo_y(), r.winfo_screenheight() - altezza - bordo - self.px(60)))
        # Questa crescita non va ricordata, o la finestra si alzerebbe un po' a ogni apertura
        self.crescita = (altezza - r.winfo_height(), r.winfo_y() - y)
        r.geometry(f"{r.winfo_width()}x{altezza}+{r.winfo_x()}+{y}")

    def scrivi(self, testo: str, tag=""):
        self.messaggi.configure(state="normal")
        self.messaggi.insert("end", testo + "\n", tag)
        self.messaggi.configure(state="disabled")
        self.messaggi.see("end")

    def chiudi(self):
        """Chiude la finestra. Se nessun Pi è aperto, il guardiano spegne il server."""
        if self.occupata and not messagebox.askyesno(config.NOME, "C'è un lavoro in corso. Chiudo lo stesso?", parent=self.root):
            return
        self._ricorda_finestra()     # se la si chiude subito dopo averla spostata
        self.chiusa = True
        self.monitor.ferma()
        for t in self.timer.values():
            self.root.after_cancel(t)
        self.root.destroy()

    def errore_imprevisto(self, tipo, valore, tb):
        testo = "".join(traceback.format_exception(tipo, valore, tb))
        config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(config.LOG_DIR / "launcher.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S\n") + testo + "\n")
        messagebox.showerror(config.NOME, f"Errore imprevisto:\n\n{valore}\n\nDettagli in stato\\log\\launcher.log")


def mostra(progetto_iniziale: str | None = None) -> None:
    Finestra(progetto_iniziale).root.mainloop()
