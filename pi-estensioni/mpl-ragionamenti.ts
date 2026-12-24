/**
 * my-pi-launcher: conservare o no i ragionamenti dei turni vecchi.
 *
 * Pi rimanda sempre tutta la conversazione, ragionamenti compresi; è il template del
 * modello che decide se quelli vecchi restano nel testo che il modello legge.
 * Qui si aggiunge la scelta a ogni richiesta, quindi si può cambiare a metà
 * conversazione senza ricaricare il modello (al messaggio dopo il server rilegge
 * una volta la conversazione). Il ragionamento del turno in corso resta sempre.
 *
 *   /ragionamenti        mostra e inverte la scelta
 *   /ragionamenti on     li conserva          (più memoria del filo, contesto più pieno)
 *   /ragionamenti off    li toglie dal testo  (contesto più leggero)
 *
 * La scelta iniziale arriva dalla finestra del launcher (variabile MPL_CONSERVA).
 * "preserve_reasoning" è il nome generico di llama.cpp, che lo traduce per ogni template.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const CHIAVE = "mpl-ragionamenti";
const PROVIDER = "llama.cpp";

export default function (pi: ExtensionAPI) {
	// undefined = Pi aperto senza launcher: non si tocca niente finché non si usa il comando
	let conserva: boolean | undefined =
		process.env.MPL_CONSERVA === "1" ? true : process.env.MPL_CONSERVA === "0" ? false : undefined;

	pi.on("before_provider_request", (event, ctx) => {
		if (conserva === undefined || ctx.model?.provider !== PROVIDER) return undefined;
		const payload = event.payload as { messages?: unknown; chat_template_kwargs?: Record<string, unknown> };
		if (!payload || !Array.isArray(payload.messages)) return undefined;
		const kwargs: Record<string, unknown> = { ...payload.chat_template_kwargs, preserve_reasoning: conserva };
		// Per alcuni modelli Pi manda sempre preserve_thinking=true, che vincerebbe sul nome generico
		if ("preserve_thinking" in kwargs) kwargs.preserve_thinking = conserva;
		return { ...payload, chat_template_kwargs: kwargs };
	});

	pi.registerCommand("ragionamenti", {
		description: "Conserva (on) o togli (off) i ragionamenti dei turni vecchi",
		handler: async (args, ctx) => {
			const a = args.trim().toLowerCase();
			if (a !== "" && a !== "on" && a !== "off") {
				ctx.ui.notify("Uso: /ragionamenti [on|off]", "warning");
				return;
			}
			conserva = a === "" ? !conserva : a === "on";
			ctx.ui.setStatus(CHIAVE, `ragionamenti vecchi: ${conserva ? "conservati" : "tolti"}`);
			ctx.ui.notify(
				conserva
					? "I ragionamenti dei turni vecchi restano nel contesto."
					: "I ragionamenti dei turni vecchi non vengono più letti dal modello.",
				"info",
			);
		},
	});
}
