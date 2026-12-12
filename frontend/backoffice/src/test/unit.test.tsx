/** Test veloci: backend simulato con fetch. Verificano ciò che l'app invia e mostra. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { messaggioErrore } from "../api/errori";
import { data, etichettaTipo } from "../formati";

type Gestore = (corpo: any) => unknown | { __stato: number; corpo: unknown };
const risposta = (stato: number, corpo: unknown) => ({ __stato: stato, corpo });

function simula(rotte: Record<string, Gestore>) {
  const chiamate: { chiave: string; corpo: any }[] = [];
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const percorso = String(input).replace("/api/v1", "").split("?")[0];
    const chiave = `${init.method ?? "GET"} ${percorso}`;
    const corpo = typeof init.body === "string" ? JSON.parse(init.body) : undefined;
    chiamate.push({ chiave, corpo });
    const g = rotte[chiave];
    const out = g ? g(corpo) : risposta(404, { detail: `non simulato: ${chiave}` });
    const r = (out && typeof out === "object" && "__stato" in out ? out : { __stato: 200, corpo: out }) as { __stato: number; corpo: unknown };
    return new Response(r.__stato === 204 ? null : JSON.stringify(r.corpo), { status: r.__stato, headers: { "content-type": "application/json" } });
  });
  return chiamate;
}

afterEach(() => vi.unstubAllGlobals());

function avvia(percorso: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={[percorso]}><App /></MemoryRouter></QueryClientProvider>);
}

const uff = { id: "u1", codice: "VET", nome: "Medicina Veterinaria", attivo: true };
const me = (ruolo: "operatore" | "smistatore" | "amministratore") => ({
  utente: { id: "x", username: ruolo, nome_visualizzato: `Utente ${ruolo}`, email: null, ruolo, ufficio: ruolo === "operatore" ? uff : null, attivo: true },
  menu: { operatore: ["Home", "Inbox", "Fascicoli", "Gestione pratiche"], smistatore: ["Home", "Inbox", "Fascicoli", "Gestione pratiche", "Smistamento"], amministratore: ["Uffici", "Utenti", "Importazioni"] }[ruolo],
});

// --- funzioni pure -------------------------------------------------------------------------------

describe("messaggi d'errore", () => {
  it("testo, errori di validazione, oggetti del backend e ripieghi per stato", () => {
    expect(messaggioErrore(409, "La pratica è stata modificata")).toBe("La pratica è stata modificata");
    expect(messaggioErrore(422, [{ loc: ["body", "esito"], msg: "campo obbligatorio" }])).toBe("esito: campo obbligatorio");
    expect(messaggioErrore(422, { messaggio: "Valori non presenti nei vocabolari", campi: [{ campo: "ambito", valore: "X" }] }))
      .toBe("Valori non presenti nei vocabolari (ambito: X)");
    expect(messaggioErrore(422, { messaggio: "Conferma o scarta tutti i temi proposti", temi: ["Cani"] }))
      .toBe("Conferma o scarta tutti i temi proposti (Cani)");
    expect(messaggioErrore(403, undefined)).toMatch(/non consentita/);
    expect(messaggioErrore(500, undefined)).toMatch(/Errore del server/);
  });
  it("formati di data e tipo", () => {
    expect(data("2026-10-17")).toBe("17 ott 2026");
    expect(data(null)).toBe("—");
    expect(etichettaTipo("riscontro_ats")).toBe("Riscontro ATS");
    expect(etichettaTipo("esposto")).toBe("Esposto");
  });
});

// --- accesso e ruoli -------------------------------------------------------------------------------

describe("accesso e ruoli", () => {
  it("credenziali errate: mostra il messaggio del server", async () => {
    simula({ "GET /auth/me": () => risposta(401, { detail: "Accesso richiesto" }),
             "POST /auth/login": () => risposta(401, { detail: "Credenziali non valide" }) });
    const u = userEvent.setup();
    avvia("/");
    await u.type(await screen.findByLabelText("Nome utente"), "a");
    await u.type(screen.getByLabelText("Password"), "b");
    await u.click(screen.getByRole("button", { name: "Accedi" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Credenziali non valide");
  });

  it("senza sessione ogni pagina rimanda all'accesso", async () => {
    simula({ "GET /auth/me": () => risposta(401, { detail: "Accesso richiesto" }) });
    avvia("/pratiche/abc");
    expect(await screen.findByRole("form", { name: "Accesso" })).toBeInTheDocument();
  });

  it("il menu segue il ruolo e l'amministratore non arriva alle pratiche", async () => {
    simula({ "GET /auth/me": () => me("amministratore"), "GET /uffici": () => [uff] });
    avvia("/inbox");                                          // pagina vietata all'amministratore
    expect(await screen.findByRole("heading", { name: "Uffici" })).toBeInTheDocument();
    const menu = screen.getByRole("navigation", { name: "Menu principale" });
    expect(within(menu).getAllByRole("link").map((l) => l.textContent)).toEqual(["Uffici", "Utenti", "Importazioni"]);
  });

  it("l'amministratore cambia l'ufficio di un operatore (AMM-07)", async () => {
    const igp = { id: "u2", codice: "IGP", nome: "Igiene pubblica", attivo: true };
    const op = { id: "o1", username: "op.sint", nome_visualizzato: "Operatore sintetico", email: null, ruolo: "operatore", ufficio: uff, attivo: true };
    const chiamate = simula({ "GET /auth/me": () => me("amministratore"), "GET /uffici": () => [uff, igp], "GET /utenti": () => [op],
                              "PATCH /utenti/o1": () => ({ ...op, ufficio: igp }) });
    const u = userEvent.setup();
    avvia("/utenti");
    await u.click(await screen.findByRole("button", { name: "Ruolo e ufficio" }));
    const dialogo = screen.getByRole("dialog");
    await u.selectOptions(within(dialogo).getByLabelText("Ufficio"), "u2");
    await u.click(within(dialogo).getByRole("button", { name: "Salva" }));
    await waitFor(() => expect(chiamate.find((c) => c.chiave === "PATCH /utenti/o1")?.corpo).toEqual({ ruolo: "operatore", ufficio_id: "u2" }));
  });

  it("l'operatore non raggiunge Smistamento", async () => {
    simula({ "GET /auth/me": () => me("operatore"), "GET /home": () => homeVuota });
    avvia("/smistamento");
    expect(await screen.findByRole("heading", { name: "Home" })).toBeInTheDocument();
  });
});

const homeVuota = { contatori: { da_validare: 0 }, ultimi_arrivi: [], fascicoli_piu_attivi: [], disaccordo: { totale: 0, pratiche: [] } };

// --- Inbox -----------------------------------------------------------------------------------------------

const voc = {
  esito: ["Accolto", "Archiviato", "Da approfondire"].map((c) => ({ codice: c, etichetta: c })),
  urgenza: ["Bassa", "Normale", "Alta", "Immediata"].map((c) => ({ codice: c, etichetta: c })),
  azione: ["Sopralluogo", "Contatto segnalante"].map((c) => ({ codice: c, etichetta: c })),
  ambito: [{ codice: "Medicina Veterinaria", etichetta: "Medicina Veterinaria" }], problematica: [], elementi: [],
};
const riga = { id: "p1", numero: "ESP-1", titolo: "Pollaio a ridosso del confine", comune: "Castelrovo", protocollo: "0005120/2025", data_protocollo: null,
  tipo: "esposto", canale: "caricamento_manuale", stato: "DA_VALIDARE", ufficio: uff, creata_il: "2026-10-01T10:00:00Z", aggiornata_il: "2026-10-01T10:00:00Z",
  versione: 3, temi: [], valutazione: null, proposta: { esito: "Accolto", urgenza: "Normale" }, lettura_incerta: false, disaccordo: [], n_collegate: 0 };
const precompilazione = { da_risultato_id: "r1", data_doc: "2025-04-09", comune: "Castelrovo", ambito: ["Medicina Veterinaria"], problematica: [], elementi: [],
  ambito_altro: null, problematica_altro: null, elementi_altro: null, esito: "Accolto", urgenza: "Normale", azione: ["Sopralluogo"], note: null, valori_scartati: [] };
const analisi = { risultato_id: "r1", lavoro_id: "l1", documento_id: "d1", ricevuto_il: "2026-10-01T10:01:00Z", versione_motore: "finto", versione_contratto: "1.1",
  tipo_documento: "esposto", tipo_documento_motivo: null, protocollo_letto: null, data_protocollo_letta: null, lettura_incerta: false, pagine_incerte: [], acquisizione: {},
  scheda: { data_doc: null, comune: { valore: "Castelrovo", frase: "residente in Castelrovo", pagina: 1 }, ambito: [{ valore: "Medicina Veterinaria", frase: "circa 40 galline", pagina: 1 }], problematica: [], elementi: [] },
  proposta: { esito: "Accolto", urgenza: "Normale", azione: ["Sopralluogo"], motivo: "Istanza completa.", domanda_decisiva: "Chi segnala, dove e cosa?", da_verificare_sull_originale: [] },
  temi_proposti: [], valori_non_riconosciuti: [], avvisi: [] };
const dettaglio = (extra: object = {}) => ({ ...riga, stato_analisi: { stato: "completata", lavoro_id: "l1", stato_lavoro: "completato", tentativi: 1, codice_errore: null },
  analisi, avvisi: [], disaccordo: [],
  temi: [{ codice: "animali_da_reddito", nome: "Animali da reddito", origine: "ia", stato: "proposto", deciso_da: null, deciso_il: null, motivo: "Galline in un cortile privato.", frase: "circa 40 galline", pagina: 1 }],
  valutazione: { valutazione: null, precompilazione, disaccordo: [] }, ...extra });

function inboxBase(extra: Record<string, Gestore> = {}, det = dettaglio()) {
  return simula({
    "GET /auth/me": () => me("operatore"), "GET /home": () => ({ ...homeVuota, contatori: { da_validare: 1 } }),
    "GET /inbox": () => ({ items: [riga], total: 1, page: 1, per_page: 50 }),
    "GET /pratiche/p1": () => det, "GET /vocabolari": () => voc,
    "GET /temi": () => [{ codice: "animali_da_reddito", nome: "Animali da reddito" }, { codice: "cani", nome: "Cani" }],
    ...extra,
  });
}

describe("Inbox", () => {
  it("la valutazione parte dalla proposta e la conferma invia esattamente ciò che si vede", async () => {
    const chiamate = inboxBase({ "POST /pratiche/p1/validazione": () => ({ ...riga, stato: "IN_LAVORAZIONE" }) });
    const u = userEvent.setup();
    avvia("/inbox/p1");
    const modulo = await screen.findByRole("form", { name: "La tua valutazione" });
    expect(within(modulo).getByRole("radio", { name: "Accolto" })).toBeChecked();
    expect(within(modulo).getByRole("checkbox", { name: "Sopralluogo" })).toBeChecked();
    expect(screen.getByRole("region", { name: "Proposta dell'IA" })).toHaveTextContent("Istanza completa.");
    await u.click(within(modulo).getByRole("radio", { name: "Alta" }));                 // correzione della persona
    await u.click(within(modulo).getByRole("checkbox", { name: "Contatto segnalante" }));
    await u.click(within(modulo).getByRole("button", { name: "Conferma e vai al prossimo" }));
    await waitFor(() => expect(chiamate.some((c) => c.chiave === "POST /pratiche/p1/validazione")).toBe(true));
    const corpo = chiamate.find((c) => c.chiave === "POST /pratiche/p1/validazione")!.corpo;
    expect(corpo.versione).toBe(3);
    expect(corpo.valutazione).toMatchObject({ esito: "Accolto", urgenza: "Alta", azione: ["Sopralluogo", "Contatto segnalante"],
      ambito: ["Medicina Veterinaria"], comune: "Castelrovo", compilata: true, conferma_sovrascrittura: false });
    expect(corpo.temi).toEqual([{ codice: "animali_da_reddito", stato: "confermato" }]);
  });

  it("un tema proposto si può scartare e se ne può aggiungere un altro", async () => {
    const chiamate = inboxBase({ "POST /pratiche/p1/validazione": () => ({ ...riga }) });
    const u = userEvent.setup();
    avvia("/inbox/p1");
    const modulo = await screen.findByRole("form", { name: "La tua valutazione" });
    const tema = within(modulo).getByRole("group", { name: "Animali da reddito" });
    expect(tema).toHaveTextContent("Proposto dall'IA: Galline in un cortile privato.");
    await u.click(within(tema).getByRole("radio", { name: "Scarta" }));
    await u.selectOptions(within(modulo).getByLabelText("Aggiungi un tema"), "Cani");
    await u.click(within(modulo).getByRole("button", { name: "Conferma e vai al prossimo" }));
    await waitFor(() => expect(chiamate.some((c) => c.chiave === "POST /pratiche/p1/validazione")).toBe(true));
    expect(chiamate.find((c) => c.chiave === "POST /pratiche/p1/validazione")!.corpo.temi).toEqual(
      [{ codice: "animali_da_reddito", stato: "scartato" }, { codice: "cani", stato: "confermato" }]);
  });

  it("senza esito e urgenza non si può confermare", async () => {
    inboxBase({}, dettaglio({ valutazione: { valutazione: null, precompilazione: { ...precompilazione, esito: null, urgenza: null }, disaccordo: [] } }));
    avvia("/inbox/p1");
    const modulo = await screen.findByRole("form", { name: "La tua valutazione" });
    expect(within(modulo).getByRole("button", { name: "Conferma e vai al prossimo" })).toBeDisabled();
    expect(within(modulo).getByText("Per confermare scegli esito e urgenza.")).toBeInTheDocument();
  });

  it("una valutazione ATS già compilata si sostituisce solo con la conferma esplicita", async () => {
    const ats = { id: "v1", origine: "import_ats", autore_id: null, autore_nome: "ATS", compilata: true, data_compilazione: "2025-05-01", data_doc: null, comune: null,
      ambito: [], problematica: [], elementi: [], ambito_originale: null, ambito_altro: null, problematica_altro: null, elementi_altro: null,
      esito: "Archiviato", urgenza: "Bassa", azione: [], note: null, da_risultato_id: null, creata_il: "", aggiornata_il: "" };
    const chiamate = inboxBase({ "POST /pratiche/p1/validazione": () => ({ ...riga }) },
      dettaglio({ valutazione: { valutazione: ats, precompilazione: null, disaccordo: [] } }));
    const u = userEvent.setup();
    avvia("/inbox/p1");
    const modulo = await screen.findByRole("form", { name: "La tua valutazione" });
    const conferma = within(modulo).getByRole("button", { name: "Conferma e vai al prossimo" });
    expect(conferma).toBeDisabled();
    expect(within(modulo).getByRole("radio", { name: "Archiviato" })).toBeChecked();   // parte dai dati ATS, non dall'IA
    await u.click(within(modulo).getByRole("checkbox", { name: "Sostituisci la valutazione ATS" }));
    await u.click(conferma);
    await waitFor(() => expect(chiamate.some((c) => c.chiave === "POST /pratiche/p1/validazione")).toBe(true));
    expect(chiamate.find((c) => c.chiave === "POST /pratiche/p1/validazione")!.corpo.valutazione.conferma_sovrascrittura).toBe(true);
  });

  it("un conflitto di versione mostra il messaggio e lascia la pratica dov'è", async () => {
    inboxBase({ "POST /pratiche/p1/validazione": () => risposta(409, { detail: "La pratica è stata modificata nel frattempo: ricarica e riprova" }) });
    const u = userEvent.setup();
    avvia("/inbox/p1");
    await u.click(await screen.findByRole("button", { name: "Conferma e vai al prossimo" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("modificata nel frattempo");
    expect(screen.getByRole("form", { name: "La tua valutazione" })).toBeInTheDocument();
  });

  it("restituire richiede il motivo e lo invia con la versione", async () => {
    const chiamate = inboxBase({ "POST /pratiche/p1/restituzione": () => ({ ...riga, stato: "DA_SMISTARE" }) });
    const u = userEvent.setup();
    avvia("/inbox/p1");
    await u.click(await screen.findByRole("button", { name: "Restituisci allo smistatore" }));
    const d = await screen.findByRole("dialog");
    const invia = within(d).getByRole("button", { name: "Restituisci" });
    expect(invia).toBeDisabled();
    await u.type(within(d).getByLabelText(/Perché la restituisci/), "Non è di nostra competenza");
    await u.click(invia);
    await waitFor(() => expect(chiamate.some((c) => c.chiave === "POST /pratiche/p1/restituzione")).toBe(true));
    expect(chiamate.find((c) => c.chiave === "POST /pratiche/p1/restituzione")!.corpo).toEqual({ versione: 3, motivo: "Non è di nostra competenza" });
  });

  it("lo smistatore non ha il pulsante «Restituisci» (non è un'azione sua)", async () => {
    inboxBase({ "GET /auth/me": () => me("smistatore") });
    avvia("/inbox/p1");
    await screen.findByRole("form", { name: "La tua valutazione" });
    expect(screen.queryByRole("button", { name: "Restituisci allo smistatore" })).not.toBeInTheDocument();
  });

  it("lettura incerta e analisi non disponibile si vedono come avvisi", async () => {
    inboxBase({}, dettaglio({ avvisi: [
      { codice: "lettura_incerta", pagine: [2], testo: "Lettura incerta (pagine 2): controlla sull'originale." },
      { codice: "analisi_non_disponibile", testo: "L'ultima analisi non è riuscita." }] }));
    avvia("/inbox/p1");
    const incerta = await screen.findByText(/Lettura incerta\./);
    expect(incerta.closest("[role=status]")).toHaveTextContent(/pagine 2/);
    expect((await screen.findByText(/Analisi non disponibile\./)).closest("[role=status]")).toHaveTextContent(/ultima analisi non è riuscita/);
  });

  it("coda vuota: messaggio", async () => {
    simula({ "GET /auth/me": () => me("operatore"), "GET /home": () => homeVuota, "GET /inbox": () => ({ items: [], total: 0, page: 1, per_page: 50 }) });
    avvia("/inbox");
    expect(await screen.findByText(/Nessun esposto da validare/)).toBeInTheDocument();
  });
});

// --- scheda pratica ------------------------------------------------------------------------------------

describe("Scheda pratica", () => {
  const tema = (codice: string, nome: string, stato: string) => ({ codice, nome, origine: "ia", stato, deciso_da: "x", deciso_il: "2026-10-02T10:00:00Z", motivo: null, frase: null, pagina: null });
  const inLavorazione = () => dettaglio({ stato: "IN_LAVORAZIONE", temi: [tema("cani", "Cani", "confermato"), tema("avvelenamenti", "Avvelenamenti", "scartato")],
    valutazione: { valutazione: null, precompilazione: null, disaccordo: [] } });

  it("salvare i temi non riconferma quelli già scartati", async () => {
    const chiamate = simula({
      "GET /auth/me": () => me("operatore"), "GET /home": () => homeVuota, "GET /pratiche/p1": () => inLavorazione(),
      "GET /vocabolari": () => voc, "GET /temi": () => [{ codice: "cani", nome: "Cani" }, { codice: "avvelenamenti", nome: "Avvelenamenti" }],
      "PUT /pratiche/p1/temi": () => [],
    });
    const u = userEvent.setup();
    avvia("/pratiche/p1");
    await u.click(await screen.findByRole("button", { name: "Salva i temi" }));
    await waitFor(() => expect(chiamate.some((c) => c.chiave === "PUT /pratiche/p1/temi")).toBe(true));
    expect(chiamate.find((c) => c.chiave === "PUT /pratiche/p1/temi")!.corpo.temi).toEqual(
      [{ codice: "cani", stato: "confermato" }, { codice: "avvelenamenti", stato: "scartato" }]);
  });

  it("le azioni dipendono da ruolo e stato: chiudi per chi lavora, riapri solo per lo smistatore", async () => {
    const base = { "GET /home": () => homeVuota, "GET /vocabolari": () => voc, "GET /temi": () => [] };
    simula({ ...base, "GET /auth/me": () => me("operatore"), "GET /pratiche/p1": () => inLavorazione() });
    const { unmount } = avvia("/pratiche/p1");
    expect(await screen.findByRole("button", { name: "Chiudi la pratica" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Restituisci allo smistatore" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Riapri" })).not.toBeInTheDocument();
    unmount(); vi.unstubAllGlobals();
    simula({ ...base, "GET /auth/me": () => me("operatore"), "GET /pratiche/p1": () => dettaglio({ stato: "CHIUSA" }) });
    const secondo = avvia("/pratiche/p1");
    await screen.findByRole("tablist");
    expect(screen.queryByRole("button", { name: "Riapri" })).not.toBeInTheDocument();       // l'operatore non riapre
    secondo.unmount(); vi.unstubAllGlobals();
    simula({ ...base, "GET /auth/me": () => me("smistatore"), "GET /pratiche/p1": () => dettaglio({ stato: "CHIUSA" }) });
    avvia("/pratiche/p1");
    expect(await screen.findByRole("button", { name: "Riapri" })).toBeInTheDocument();
  });
});

// --- accessibilità (regole strutturali; il contrasto va verificato in un browser) --------------------------

import axe from "axe-core";

async function violazioni(): Promise<string[]> {
  const r = await axe.run(document.body, { rules: { "color-contrast": { enabled: false } } });
  return r.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`);
}

describe("accessibilità", () => {
  it("accesso, Home, Inbox e scheda pratica non hanno violazioni strutturali", async () => {
    simula({ "GET /auth/me": () => risposta(401, {}) });
    const accesso = avvia("/accedi");
    await screen.findByRole("form", { name: "Accesso" });
    expect(await violazioni()).toEqual([]);
    accesso.unmount(); vi.unstubAllGlobals();

    inboxBase();
    const inbox = avvia("/inbox/p1");
    await screen.findByRole("form", { name: "La tua valutazione" });
    expect(await violazioni()).toEqual([]);
    inbox.unmount(); vi.unstubAllGlobals();

    simula({ "GET /auth/me": () => me("operatore"), "GET /home": () => ({ ...homeVuota, ultimi_arrivi: [riga] }) });
    const home = avvia("/");
    await screen.findByText("Arrivati per la validazione");
    expect(await violazioni()).toEqual([]);
    home.unmount(); vi.unstubAllGlobals();

    simula({ "GET /auth/me": () => me("operatore"), "GET /home": () => homeVuota, "GET /pratiche/p1": () => dettaglio({ stato: "IN_LAVORAZIONE" }),
             "GET /vocabolari": () => voc, "GET /temi": () => [] });
    avvia("/pratiche/p1");
    await screen.findByRole("tablist");
    expect(await violazioni()).toEqual([]);
  });
});

// --- controllo di versione della valutazione e temi accettati -------------------------------------------

describe("controllo di versione della valutazione", () => {
  const salvata = (extra: object = {}) => ({ id: "v1", origine: "applicazione", autore_id: "x", autore_nome: null, compilata: false,
    data_compilazione: null, data_doc: null, comune: "Castelrovo", ambito: [], problematica: [], elementi: [], ambito_originale: null,
    ambito_altro: null, problematica_altro: null, elementi_altro: null, esito: "Accolto", urgenza: "Normale", azione: [], note: null,
    da_risultato_id: "r1", versione: 1, creata_il: "", aggiornata_il: "", ...extra });
  const conflitto = { detail: { codice: "valutazione_modificata", versione_attuale: 2, messaggio: "La valutazione è stata modificata nel frattempo" } };

  it("la bozza invia la versione letta e poi quella nuova", async () => {
    let n = 0;
    const chiamate = inboxBase({ "PUT /pratiche/p1/valutazione": () => salvata({ versione: ++n }) });
    const u = userEvent.setup();
    avvia("/inbox/p1");
    const modulo = await screen.findByRole("form", { name: "La tua valutazione" });
    await u.click(within(modulo).getByRole("button", { name: "Salva bozza" }));
    expect(await within(modulo).findByText("Bozza salvata.")).toBeInTheDocument();
    await u.click(within(modulo).getByRole("radio", { name: "Alta" }));
    await u.click(within(modulo).getByRole("button", { name: "Salva bozza" }));
    await waitFor(() => expect(chiamate.filter((c) => c.chiave === "PUT /pratiche/p1/valutazione")).toHaveLength(2));
    expect(chiamate.filter((c) => c.chiave === "PUT /pratiche/p1/valutazione").map((c) => c.corpo.versione)).toEqual([null, 1]);
  });

  it("un 409 sulla valutazione mostra il messaggio e ricarica la valutazione aggiornata", async () => {
    let letture = 0;
    const chiamate = inboxBase({
      "GET /pratiche/p1": () => (++letture === 1
        ? dettaglio({ valutazione: { valutazione: salvata(), precompilazione, disaccordo: [] } })
        : dettaglio({ valutazione: { valutazione: salvata({ versione: 2, urgenza: "Immediata" }), precompilazione, disaccordo: [] } })),
      "POST /pratiche/p1/validazione": (corpo) => (corpo.valutazione.versione === 1 ? risposta(409, conflitto) : { ...riga, stato: "IN_LAVORAZIONE" }),
    });
    const u = userEvent.setup();
    avvia("/inbox/p1");
    const modulo = await screen.findByRole("form", { name: "La tua valutazione" });
    expect(within(modulo).getByRole("radio", { name: "Normale" })).toBeChecked();
    await u.click(within(modulo).getByRole("radio", { name: "Alta" }));
    await u.click(within(modulo).getByRole("button", { name: "Conferma e vai al prossimo" }));
    expect(await within(modulo).findByRole("alert")).toHaveTextContent("Un'altra persona ha salvato questa valutazione");
    expect(within(modulo).getByRole("radio", { name: "Immediata" })).toBeChecked();      // la versione di chi ha salvato prima
    await u.click(within(modulo).getByRole("button", { name: "Conferma e vai al prossimo" }));
    await waitFor(() => expect(chiamate.filter((c) => c.chiave === "POST /pratiche/p1/validazione")).toHaveLength(2));
    const ultimo = chiamate.filter((c) => c.chiave === "POST /pratiche/p1/validazione")[1]!.corpo;
    expect(ultimo.valutazione).toMatchObject({ versione: 2, urgenza: "Immediata" });
  });

  it("i temi proposti non scartati si accettano: lo dice il modulo", async () => {
    inboxBase();
    avvia("/inbox/p1");
    const modulo = await screen.findByRole("form", { name: "La tua valutazione" });
    expect(within(modulo).getByText(/che non scarti vengono accettati con la conferma/)).toBeInTheDocument();
    expect(within(within(modulo).getByRole("group", { name: "Animali da reddito" })).getByRole("radio", { name: "Conferma" })).toBeChecked();
  });
});

// --- Smistamento: caricamento dei documenti ------------------------------------------------------------------

/** XMLHttpRequest finto: il caricamento con avanzamento non passa da fetch. */
function simulaCaricamenti(risposte: unknown[]) {
  const inviati: { url: string; file: string[] }[] = [];
  class XhrFinto {
    upload: { onprogress: ((e: { lengthComputable: boolean; loaded: number; total: number }) => void) | null } = { onprogress: null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    status = 0; responseText = ""; withCredentials = false; private url = "";
    open(_m: string, url: string) { this.url = url; }
    setRequestHeader() {}
    send(form: FormData) {
      const n = inviati.push({ url: this.url, file: (form.getAll("files") as File[]).map((f) => f.name) });
      setTimeout(() => {
        this.upload.onprogress?.({ lengthComputable: true, loaded: 50, total: 100 });
        this.status = 201; this.responseText = JSON.stringify(risposte[n - 1]);
        this.onload?.();
      }, 0);
    }
  }
  vi.stubGlobal("XMLHttpRequest", XhrFinto);
  return inviati;
}

const creata = (n: number) => ({
  pratica: { ...riga, id: `p${n}`, numero: `ESP-2026-00000${n}`, stato: "IN_ANALISI", ufficio: null },
  documenti: [{ id: `d${n}`, nome_file: `f${n}`, tipo_mime: null, dimensione: 1, sha256: "x", tipo_documento: null, caricato_il: "2026-10-22T10:00:00Z", principale: true,
    analisi: { stato: "in_corso", lavoro_id: `l${n}`, stato_lavoro: "in_coda", tentativi: 0, codice_errore: null } }],
});
const lavoro = (n: number, stato: string, codice_errore: string | null = null) => ({
  id: `l${n}`, documento_id: `d${n}`, stato, tentativi: 1, richiesto_il: "2026-10-22T10:00:00Z", iniziato_il: null, finito_il: null, codice_errore });

describe("Smistamento: caricamento dei documenti", () => {
  const base = (extra: Record<string, Gestore> = {}) => simula({
    "GET /auth/me": () => me("smistatore"), "GET /home": () => homeVuota,
    "GET /smistamento": () => ({ items: [], total: 0, page: 1, per_page: 25 }), ...extra,
  });

  it("più file: una pratica per file, avanzamento e stato dell'analisi di ciascuno", async () => {
    base({ "GET /lavori/l1": () => lavoro(1, "completato"), "GET /lavori/l2": () => lavoro(2, "errore", "documento_illeggibile") });
    const inviati = simulaCaricamenti([creata(1), creata(2)]);
    const u = userEvent.setup();
    avvia("/smistamento");
    await u.click(await screen.findByText("Carica un nuovo esposto"));
    const input = screen.getByLabelText("Documenti (anche più di uno)") as HTMLInputElement;
    expect(input.accept).toBe(".pdf,.doc,.docx,.rtf");
    await u.upload(input, [new File(["a"], "esposto_uno.pdf", { type: "application/pdf" }), new File(["b"], "esposto_due.docx")]);
    expect(screen.getByRole("radio", { name: /Una pratica per ogni file/ })).toBeChecked();
    expect(screen.getByLabelText("Titolo (facoltativo)")).toBeDisabled();   // con più pratiche il titolo viene da ogni documento
    await u.click(screen.getByRole("button", { name: "Carica e analizza" }));

    const esito = await screen.findByRole("status", { name: "Documenti caricati" });
    expect(await within(esito).findByText("Analizzato")).toBeInTheDocument();
    expect(await within(esito).findByText("Analisi non disponibile (documento_illeggibile)")).toBeInTheDocument();
    expect(within(esito).getAllByRole("link", { name: "Aprila" }).map((l) => l.getAttribute("href"))).toEqual(["/pratiche/p1", "/pratiche/p2"]);
    expect(inviati).toEqual([{ url: "/api/v1/pratiche", file: ["esposto_uno.pdf"] }, { url: "/api/v1/pratiche", file: ["esposto_due.docx"] }]);
  });

  it("tutti in una sola pratica: un solo invio con tutti i file", async () => {
    base({ "GET /lavori/l1": () => lavoro(1, "in_corso") });
    const una = creata(1);
    const doppia = { ...una, documenti: [...una.documenti, ...una.documenti.map((d) => ({ ...d, id: "d9" }))] };   // stesso lavoro l1
    const inviati = simulaCaricamenti([doppia]);
    const u = userEvent.setup();
    avvia("/smistamento");
    await u.click(await screen.findByText("Carica un nuovo esposto"));
    await u.upload(screen.getByLabelText("Documenti (anche più di uno)"), [new File(["a"], "esposto.pdf"), new File(["b"], "allegato.rtf")]);
    await u.click(screen.getByRole("radio", { name: "Tutti i file in una sola pratica" }));
    await u.click(screen.getByRole("button", { name: "Carica e analizza" }));
    expect(await screen.findAllByText("In analisi")).toHaveLength(2);
    expect(inviati).toEqual([{ url: "/api/v1/pratiche", file: ["esposto.pdf", "allegato.rtf"] }]);
  });

  it("un formato diverso da PDF, Word o RTF si rifiuta prima di inviare", async () => {
    base();
    const inviati = simulaCaricamenti([]);
    const u = userEvent.setup();
    avvia("/smistamento");
    await u.click(await screen.findByText("Carica un nuovo esposto"));
    fireEvent.change(screen.getByLabelText("Documenti (anche più di uno)"), { target: { files: [new File(["x"], "foto.jpg")] } });
    expect(screen.getByRole("alert")).toHaveTextContent("Formato non accettato: foto.jpg");
    expect(screen.getByRole("button", { name: "Carica e analizza" })).toBeDisabled();
    expect(inviati).toHaveLength(0);
  });
});

// --- importazione in blocco, pratiche storiche, collegamenti tra documenti -----------------------------------

describe("Importazioni (amministrazione)", () => {
  const lotto = (extra: object = {}) => ({ id: "L1", tipo: "cartella", cartella: "lotto1", prova: false, stato: "concluso", avviata_da: "x",
    avviata_il: "2026-11-30T10:00:00Z", iniziata_il: null, conclusa_il: "2026-11-30T10:05:00Z", aggiornata_il: "2026-11-30T10:05:00Z", esito: "ok",
    conteggi: { file_totali: 57, file_esaminati: 57, importati: 52, gia_presenti: 0, doppioni_nel_lotto: 1, saltati_per_formato: { ".jpg": 2, ".txt": 1 },
      errori: {}, collegamenti: { pratiche_unite: 32, nuovi: { protocollo: 40, stesso_luogo: 4 } } },
    analisi: { in_coda: 0, in_corso: 0, completato: 52, errore: 0 }, ...extra });

  it("si sceglie solo una cartella elencata dal server; si vedono solo conteggi", async () => {
    const chiamate = simula({
      "GET /auth/me": () => me("amministratore"),
      "GET /importazioni": () => ({ configurata: true, cartelle: [{ cartella: "lotto1", file: 57 }, { cartella: "lotto2", file: 7 }], lotti: [lotto()] }),
      "POST /importazioni": () => lotto({ id: "L2", cartella: "lotto2", stato: "in_coda", prova: true, conteggi: {} }),
    });
    const u = userEvent.setup();
    avvia("/importazioni");
    const scheda = await screen.findByRole("article", { name: "Lotto lotto1" });
    expect(scheda).toHaveTextContent("Concluso");
    expect(within(scheda).getByText("Importati").nextSibling).toHaveTextContent("52");
    expect(scheda).toHaveTextContent(".jpg: 2, .txt: 1");
    expect(scheda).toHaveTextContent("52 concluse su 52");
    expect(scheda).toHaveTextContent("pratiche unite 32 · nuovi 44 (proposte da confermare: 4)");
    const modulo = screen.getByRole("form", { name: "Nuova importazione" });
    expect(within(modulo).getByRole("button", { name: "Avvia importazione" })).toBeDisabled();
    expect(within(modulo).getAllByRole("option").map((o) => o.textContent)).toEqual(["Scegli…", "lotto1 (57 file)", "lotto2 (7 file)"]);
    await u.selectOptions(within(modulo).getByLabelText("Cartella"), "lotto2");
    await u.click(within(modulo).getByRole("checkbox", { name: "Solo prova (conteggi, nessun documento)" }));
    await u.click(within(modulo).getByRole("button", { name: "Avvia importazione" }));
    await waitFor(() => expect(chiamate.find((c) => c.chiave === "POST /importazioni")?.corpo).toEqual({ cartella: "lotto2", prova: true }));
  });

  it("un lotto in errore si riprende; il ricalcolo dei collegamenti mostra i conteggi", async () => {
    const chiamate = simula({
      "GET /auth/me": () => me("amministratore"),
      "GET /importazioni": () => ({ configurata: true, cartelle: [], lotti: [lotto({ stato: "errore", esito: "cartella_non_trovata" })] }),
      "POST /importazioni/L1/riprendi": () => lotto({ stato: "in_coda" }),
      "POST /collegamenti-documenti/ricalcola": () => ({ conteggi: { documenti: 57, pratiche_unite: 0, nuovi: {} } }),
    });
    const u = userEvent.setup();
    avvia("/importazioni");
    const allarme = await screen.findByRole("alert");
    expect(allarme).toHaveTextContent("cartella non trovata");
    await u.click(within(allarme).getByRole("button", { name: "Riprendi" }));
    await waitFor(() => expect(chiamate.some((c) => c.chiave === "POST /importazioni/L1/riprendi")).toBe(true));
    await u.click(screen.getByRole("button", { name: "Ricalcola i collegamenti" }));
    expect(await screen.findByText(/Ricalcolo concluso: 57 documenti esaminati, pratiche unite 0/)).toBeInTheDocument();
  });

  it("importazione non configurata: lo dice e non offre il modulo", async () => {
    simula({ "GET /auth/me": () => me("amministratore"), "GET /importazioni": () => ({ configurata: false, cartelle: [], lotti: [] }) });
    avvia("/importazioni");
    expect(await screen.findByText(/Importazione non configurata/)).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Nuova importazione" })).not.toBeInTheDocument();
  });
});

describe("Pratiche storiche", () => {
  const storica = { ...riga, id: "s1", titolo: "g02_1_esposto", stato: "CHIUSA", canale: "importazione_storica", ufficio: null, storica: true,
    unita_in_id: null, temi: [], temi_proposti: ["Animali da reddito"] };

  it("filtro «Storiche» in Gestione pratiche: lo chiede al server e mostra l'etichetta", async () => {
    simula({ "GET /auth/me": () => me("smistatore"), "GET /home": () => homeVuota, "GET /fascicoli": () => [],
      "GET /pratiche": () => ({ items: [storica], total: 1, page: 1, per_page: 25 }) });
    const simulato = globalThis.fetch;
    const indirizzi: string[] = [];
    vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => { indirizzi.push(String(input)); return simulato(input, init); });
    const u = userEvent.setup();
    avvia("/pratiche");
    await u.click(await screen.findByRole("checkbox", { name: "Storiche" }));
    await waitFor(() => expect(indirizzi.some((c) => c.startsWith("/api/v1/pratiche?") && c.includes("storiche=true"))).toBe(true));
    const tabella = await screen.findByRole("table");
    expect(tabella).toHaveTextContent("Storica");
    expect(tabella).toHaveTextContent("Animali da reddito (proposto dall'IA)");
  });

  it("scheda di una storica: niente riapri, si attribuisce a un ufficio; percorso con protocolli", async () => {
    const passi = [
      { passo: "esposto", stato: "concluso", titolo: "Esposto ricevuto", data: "2024-04-11T00:00:00Z", protocollo: "0005120/2024", documento_id: "d1", pagina: 1 },
      { passo: "verbale", stato: "concluso", titolo: "Verbale di sopralluogo", data: "2024-04-29T00:00:00Z", protocollo: "0005342/2024" },
      { passo: "riscontro", stato: "atteso", titolo: "Riscontro", testo: "In attesa del riscontro" },
    ];
    simula({ "GET /auth/me": () => me("smistatore"), "GET /home": () => homeVuota, "GET /vocabolari": () => voc, "GET /temi": () => [],
      "GET /pratiche/s1": () => dettaglio({ ...storica }), "GET /pratiche/s1/percorso": () => passi, "GET /uffici": () => [uff] });
    const u = userEvent.setup();
    avvia("/pratiche/s1?scheda=percorso");
    const percorso = await screen.findByRole("region", { name: "Percorso della pratica" });
    expect(await within(percorso).findByText("Prot. 0005120/2024")).toBeInTheDocument();
    expect(percorso).toHaveTextContent("Prot. 0005342/2024");
    expect(screen.getByText(/Pratica storica, importata dall'archivio/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Riapri" })).not.toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Attribuisci a un ufficio" }));
    expect(screen.getByRole("dialog", { name: "Assegna a un ufficio" })).toBeInTheDocument();
  });

  it("collegamenti tra documenti: una proposta si conferma, un automatico si esclude", async () => {
    const tipo = (codice: string, etichetta: string) => ({ id: codice, codice, etichetta, etichetta_inversa: null, manuale: false });
    const ref = { id: "s2", numero: "ESP-2", ufficio: null, stato: "CHIUSA", tipo: "esposto", titolo: "g10_1_esposto", protocollo: null, comune: "Pievalta", storica: true };
    const chiamate = simula({ "GET /auth/me": () => me("smistatore"), "GET /home": () => homeVuota, "GET /vocabolari": () => voc, "GET /temi": () => [],
      "GET /pratiche/s1": () => dettaglio({ ...storica }), "GET /tipi-collegamento": () => [],
      "GET /pratiche/s1/collegamenti": () => [
        { id: null, automatico: false, tipo: tipo("DOC_STESSO_LUOGO", "Stesso luogo"), etichetta: "Stesso luogo (proposta da confermare)", nota: null,
          pratica: ref, livello: "documento", stato: "proposto", collegamento_documento_id: "cd1" },
        { id: null, automatico: true, tipo: tipo("DOC_PROTOCOLLO", "Stesso protocollo (documenti)"), etichetta: "Stesso protocollo (documenti)", nota: null,
          pratica: { ...ref, id: "s3", numero: "ESP-3" }, livello: "documento", stato: "automatico", collegamento_documento_id: "cd2" }],
      "POST /collegamenti-documenti/cd1/conferma": () => ({ id: "cd1", tipo: "stesso_luogo", stato: "confermato", deciso_il: null }),
      "POST /collegamenti-documenti/cd2/rimuovi": () => ({ id: "cd2", tipo: "protocollo", stato: "rimosso", deciso_il: null }) });
    const u = userEvent.setup();
    avvia("/pratiche/s1?scheda=collegamenti");
    const sezione = await screen.findByRole("region", { name: "Collegamenti" });
    expect(await within(sezione).findByText(/non unisce nulla finché qualcuno non lo conferma/)).toBeInTheDocument();
    await u.click(within(sezione).getByRole("button", { name: "Conferma" }));
    await u.click(within(sezione).getByRole("button", { name: "Escludi" }));
    await waitFor(() => expect(chiamate.map((c) => c.chiave)).toEqual(expect.arrayContaining([
      "POST /collegamenti-documenti/cd1/conferma", "POST /collegamenti-documenti/cd2/rimuovi"])));
  });
});
