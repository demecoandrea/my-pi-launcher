/**
 * my-pi-launcher: velocità del modello locale nella barra di stato di Pi, e comando /log.
 *
 * - Alla fine di ogni risposta llama.cpp manda le sue misure ("timings"):
 *   token letti (prompt) e scritti (generati) con la loro velocità. Questa
 *   estensione le mostra nella barra in basso di Pi.
 * - /log apre una finestra con il log del server llama.cpp in diretta
 *   (caricamenti, scaricamenti, velocità, errori). Si chiude da sola quando il
 *   server si spegne, oppure la chiudi tu.
 *
 * Gestito dal launcher: l'originale è in pi-estensioni\ e viene copiato in
 * ~/.pi/agent/extensions/. Dove sta il launcher lo dice ~/.pi/agent/my-pi-launcher.json,
 * riscritto a ogni avvio (così funziona anche se sposti la cartella).
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { spawn } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const CHIAVE = "mpl-velocita";

interface Timings {
	cache_n?: number;
	prompt_n?: number;
	prompt_per_second?: number;
	predicted_n?: number;
	predicted_per_second?: number;
	draft_n?: number;
	draft_n_accepted?: number;
}

function numero(x: unknown): number | undefined {
	return typeof x === "number" && Number.isFinite(x) ? x : undefined;
}

/** Testo per la barra: "⚡ lettura 97 t/s (31 tok) · scrittura 51 t/s (470 tok)". */
function descrivi(t: Timings): string | undefined {
	const parti: string[] = [];
	const pps = numero(t.prompt_per_second), pn = numero(t.prompt_n);
	const gps = numero(t.predicted_per_second), gn = numero(t.predicted_n);
	if (pn && pps) parti.push(`lettura ${Math.round(pps)} t/s (${pn} tok)`);
	if (gn && gps) parti.push(`scrittura ${gps.toFixed(1)} t/s (${gn} tok)`);
	const bn = numero(t.draft_n), ba = numero(t.draft_n_accepted);
	if (bn) parti.push(`bozze ok ${Math.round((100 * (ba ?? 0)) / bn)}%`);
	return parti.length ? "⚡ " + parti.join(" · ") : undefined;
}

function radiceLauncher(): string | undefined {
	try {
		const r = JSON.parse(readFileSync(join(homedir(), ".pi", "agent", "my-pi-launcher.json"), "utf8").replace(/^﻿/, "")).radice;
		return typeof r === "string" && existsSync(join(r, "avvia_pi.bat")) ? r : undefined;
	} catch {
		return undefined;
	}
}

export default function (pi: ExtensionAPI) {
	let ultime: Timings | undefined;

	pi.on("turn_start", () => {
		ultime = undefined;
	});

	// L'ultimo pezzo dello stream di llama.cpp contiene "timings".
	pi.on("provider_stream_event", (event) => {
		const dati = event.data as { timings?: Timings } | undefined;
		if (dati && typeof dati === "object" && dati.timings && typeof dati.timings === "object") {
			ultime = { ...dati.timings };
		}
	});

	pi.on("message_end", (event, ctx) => {
		if (event.message.role !== "assistant" || !ultime) return;
		const testo = descrivi(ultime);
		if (testo) ctx.ui.setStatus(CHIAVE, testo);
	});

	pi.registerCommand("log", {
		description: "Apre il log del server llama.cpp in una finestra",
		handler: async (_args, ctx) => {
			const radice = radiceLauncher();
			if (!radice) {
				ctx.ui.notify("Non trovo il launcher: riapri Pi con avvia_pi.bat.", "warning");
				return;
			}
			const bat = join(radice, "avvia_pi.bat");
			// 'start' apre una nuova console; il primo argomento tra virgolette è il titolo.
			const figlio = spawn("cmd.exe", ["/c", `start "Log del server llama.cpp" "${bat}" -log`], {
				detached: true,
				stdio: "ignore",
				windowsVerbatimArguments: true,
				windowsHide: true,
			});
			figlio.unref();
			ctx.ui.notify("Log del server aperto in un'altra finestra.", "info");
		},
	});
}
