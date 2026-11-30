import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api/endpoints";
import type { ConteggiLotto, Importazione } from "../api/tipi";
import { Caricamento, Intestazione, MessaggioErrore, Vuoto } from "../componenti/ui";
import { dataOra } from "../formati";

const STATO: Record<string, string> = {
  in_coda: "In coda", in_corso: "Lettura dei file in corso", in_analisi: "In analisi (motore)",
  concluso: "Concluso", errore: "In errore",
};
const ATTIVI = ["in_coda", "in_corso", "in_analisi"];
const ERRORI: Record<string, string> = {
  file_vuoto: "file vuoti", file_troppo_grande: "file troppo grandi", lettura: "file non leggibili",
  archivio: "errori dell'archivio", cartella_non_trovata: "cartella non trovata", cartella_non_valida: "cartella non ammessa",
  importazione_non_configurata: "importazione non configurata", errore_interno: "errore interno",
};

const elencoConteggi = (m?: Record<string, number>) =>
  m && Object.keys(m).length ? Object.entries(m).map(([k, n]) => `${ERRORI[k] ?? k}: ${n}`).join(", ") : "nessuno";

function Lotto({ l, onRiprendi, riprendendo }: { l: Importazione; onRiprendi: () => void; riprendendo: boolean }) {
  const c = l.conteggi as ConteggiLotto;
  const totale = c.file_totali ?? 0;
  const esaminati = c.file_esaminati ?? 0;
  const a = l.analisi ?? {};
  const analisiTot = Object.values(a).reduce((x, y) => x + y, 0);
  const coll = c.collegamenti as Record<string, number | Record<string, number>> | undefined;
  const nuovi = coll?.nuovi as Record<string, number> | undefined;
  return (
    <article className="card pila" aria-label={`Lotto ${l.cartella}`}>
      <div className="riga spazio">
        <div>
          <h3>{l.cartella}{l.prova ? " · prova (solo conteggi)" : ""}</h3>
          <div className="sottotitolo">Avviato il {dataOra(l.avviata_il)}{l.conclusa_il ? ` · concluso il ${dataOra(l.conclusa_il)}` : ""}</div>
        </div>
        <span className={l.stato === "concluso" ? "tag" : l.stato === "errore" ? "tag ambra" : "tag neutro"}>{STATO[l.stato] ?? l.stato}</span>
      </div>
      {totale > 0 && (
        <div>
          <label htmlFor={`av-${l.id}`}>File esaminati: {esaminati} di {totale}</label>
          <progress id={`av-${l.id}`} max={totale} value={esaminati} style={{ width: "100%" }} />
        </div>
      )}
      {l.stato === "errore" && (
        <div role="alert" className="errore">
          Lotto interrotto ({ERRORI[l.esito ?? ""] ?? l.esito}). Riprendendolo riparte dalla stessa cartella: i file già importati si saltano.
          <div><button type="button" className="btn piccolo" onClick={onRiprendi} disabled={riprendendo}>Riprendi</button></div>
        </div>
      )}
      <dl className="dati" aria-label="Conteggi">
        <dt>{l.prova ? "Da importare" : "Importati"}</dt><dd>{(l.prova ? c.da_importare : c.importati) ?? 0}</dd>
        <dt>Già presenti</dt><dd>{c.gia_presenti ?? 0}</dd>
        <dt>Doppioni nel lotto</dt><dd>{c.doppioni_nel_lotto ?? 0}</dd>
        <dt>Saltati per formato</dt><dd>{elencoConteggi(c.saltati_per_formato)}</dd>
        <dt>Errori</dt><dd>{elencoConteggi(c.errori)}</dd>
        {!l.prova && <><dt>Analisi</dt><dd>{`${a.completato ?? 0} concluse su ${analisiTot}`}{a.in_coda || a.in_corso ? ` · in attesa ${(a.in_coda ?? 0) + (a.in_corso ?? 0)}` : ""}{a.errore ? ` · non riuscite ${a.errore}` : ""}</dd></>}
        {coll && <><dt>Collegamenti</dt><dd>{`pratiche unite ${coll.pratiche_unite ?? 0} · nuovi ${Object.values(nuovi ?? {}).reduce((x, y) => x + y, 0)}`}{nuovi?.stesso_luogo ? ` (proposte da confermare: ${nuovi.stesso_luogo})` : ""}</dd></>}
      </dl>
    </article>
  );
}

/** Amministrazione → Importazioni: lancia e segue i lotti. Solo conteggi: l'amministratore non vede le pratiche. */
export function Importazioni() {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["importazioni"], queryFn: api.importazioni,
    refetchInterval: (query) => (query.state.data?.lotti.some((l) => ATTIVI.includes(l.stato)) ? 2000 : false),
  });
  const [cartella, setCartella] = useState("");
  const [prova, setProva] = useState(false);
  const aggiorna = () => qc.invalidateQueries({ queryKey: ["importazioni"] });
  const avvia = useMutation({ mutationFn: () => api.avviaImportazione(cartella, prova), onSuccess: aggiorna });
  const riprendi = useMutation({ mutationFn: (id: string) => api.riprendiImportazione(id), onSuccess: aggiorna });
  const ricalcola = useMutation({ mutationFn: api.ricalcolaCollegamenti });
  const r = ricalcola.data?.conteggi as Record<string, number | Record<string, number>> | undefined;

  return (
    <>
      <Intestazione titolo="Importazioni" sotto="Documenti storici da una cartella della macchina: diventano pratiche già chiuse. Qui solo conteggi: le pratiche non si vedono." />
      {q.isLoading && <Caricamento />}
      <MessaggioErrore errore={q.error} />
      {q.data && !q.data.configurata && (
        <div role="status" className="avviso">Importazione non configurata: sulla macchina manca la cartella da cui importare (vedi docs/avvio.md).</div>
      )}
      {q.data?.configurata && (
        <form className="card pila" aria-label="Nuova importazione" onSubmit={(e) => { e.preventDefault(); if (cartella) avvia.mutate(); }}>
          <h2>Nuova importazione</h2>
          <p className="sottotitolo" style={{ margin: 0 }}>
            Si sceglie una delle cartelle preparate sulla macchina. Si importano PDF, Word (.doc, .docx) e RTF;
            gli altri file si saltano e si contano. Un file già presente (stessa impronta) non si importa due volte.
          </p>
          <div className="filtri">
            <div className="campo">
              <label htmlFor="cartella-import">Cartella</label>
              <select id="cartella-import" value={cartella} onChange={(e) => setCartella(e.target.value)}>
                <option value="">Scegli…</option>
                {q.data.cartelle.map((c) => <option key={c.cartella} value={c.cartella}>{c.cartella} ({c.file} file)</option>)}
              </select>
            </div>
            <label className="opzione"><input type="checkbox" checked={prova} onChange={(e) => setProva(e.target.checked)} />Solo prova (conteggi, nessun documento)</label>
            <button type="submit" className="btn" disabled={!cartella || avvia.isPending}>Avvia importazione</button>
          </div>
          {q.data.cartelle.length === 0 && <Vuoto>Nessuna cartella da importare.</Vuoto>}
          <MessaggioErrore errore={avvia.error} />
        </form>
      )}
      <section className="pila" aria-label="Lotti">
        <h2>Lotti</h2>
        <MessaggioErrore errore={riprendi.error} />
        {q.data?.lotti.length === 0 && <Vuoto>Nessun lotto importato.</Vuoto>}
        {q.data?.lotti.map((l) => (
          <Lotto key={l.id} l={l} onRiprendi={() => riprendi.mutate(l.id)} riprendendo={riprendi.isPending} />
        ))}
      </section>
      <section className="card pila" aria-label="Collegamenti tra documenti">
        <h2>Collegamenti tra documenti</h2>
        <p className="sottotitolo" style={{ margin: 0 }}>
          Si ricalcolano da soli alla fine di ogni lotto. Il ricalcolo a mano rifà lo stesso lavoro su tutto l'archivio: unisce
          solo pratiche storiche e non tocca i collegamenti confermati o rimossi da una persona.
        </p>
        <div><button type="button" className="btn secondario" onClick={() => ricalcola.mutate()} disabled={ricalcola.isPending}>Ricalcola i collegamenti</button></div>
        <MessaggioErrore errore={ricalcola.error} />
        {r && (
          <div role="status" className="ok">
            Ricalcolo concluso: {String(r.documenti ?? 0)} documenti esaminati, pratiche unite {String(r.pratiche_unite ?? 0)},
            nuovi collegamenti {Object.values((r.nuovi as Record<string, number>) ?? {}).reduce((x, y) => x + y, 0)}.
          </div>
        )}
      </section>
    </>
  );
}
