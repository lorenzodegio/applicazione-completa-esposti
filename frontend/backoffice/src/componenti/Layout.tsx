<<<<<<< HEAD
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, NavLink, Outlet, useNavigate } from "react-router-dom";
import { api } from "../api/endpoints";
import type { PraticaRiga } from "../api/tipi";
=======
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { api } from "../api/endpoints";
>>>>>>> origin/Syed
import { ETICHETTA_RUOLO } from "../formati";
import { useSessione } from "../sessione";

const VOCI: Record<string, string> = {
  Home: "/", Inbox: "/inbox", Fascicoli: "/fascicoli", "Gestione pratiche": "/pratiche",
  Smistamento: "/smistamento", Uffici: "/uffici", Utenti: "/utenti", Importazioni: "/importazioni",
};
<<<<<<< HEAD
type Notifica = { id: string; titolo: string; href: string };
=======
>>>>>>> origin/Syed

export function Layout() {
  const { me } = useSessione();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const conPratiche = me?.utente.ruolo !== "amministratore";
<<<<<<< HEAD
  const home = useQuery({ queryKey: ["home"], queryFn: api.home, enabled: !!me && conPratiche,
    refetchInterval: 15000, refetchOnWindowFocus: true });
  const inbox = useQuery({ queryKey: ["notifiche", "inbox"], queryFn: () => api.inbox(),
    enabled: !!me && conPratiche, refetchInterval: 15000, refetchOnWindowFocus: true });
  const smistamento = useQuery({ queryKey: ["notifiche", "smistamento"], queryFn: () => api.smistamento(),
    enabled: !!me && me.utente.ruolo === "smistatore", refetchInterval: 15000, refetchOnWindowFocus: true });
  const visti = useRef<Set<string>>(new Set());
  const inizializzato = useRef(false);
  const [notifiche, setNotifiche] = useState<Notifica[]>([]);
=======
  const home = useQuery({ queryKey: ["home"], queryFn: api.home, enabled: !!me && conPratiche });
>>>>>>> origin/Syed
  const esci = useMutation({
    mutationFn: api.logout,
    onSettled: () => { qc.clear(); qc.setQueryData(["me"], null); navigate("/accedi"); },
  });
<<<<<<< HEAD

  // La prima lettura stabilisce la situazione iniziale: non genera avvisi per le pratiche già presenti.
  // Le letture successive segnalano solo ID mai visti, evitando doppioni quando una pratica
  // passa da Smistamento a Inbox.
  useEffect(() => {
    if (!me || !conPratiche || !inbox.isSuccess) return;
    if (me.utente.ruolo === "smistatore" && !smistamento.isSuccess) return;
    const righe: { pratica: PraticaRiga; href: string }[] = [
      ...(inbox.data?.items ?? []).map((pratica) => ({ pratica, href: `/inbox/${pratica.id}` })),
      ...(smistamento.data?.items ?? []).map((pratica) => ({ pratica, href: `/pratiche/${pratica.id}` })),
    ];
    if (!inizializzato.current) {
      righe.forEach(({ pratica }) => visti.current.add(pratica.id));
      inizializzato.current = true;
      return;
    }
    const nuove = righe.filter(({ pratica }) => !visti.current.has(pratica.id));
    if (nuove.length) {
      nuove.forEach(({ pratica }) => visti.current.add(pratica.id));
      setNotifiche((correnti) => [
        ...nuove.map(({ pratica, href }) => ({ id: pratica.id, titolo: pratica.titolo, href })),
        ...correnti,
      ].slice(0, 5));
    }
  }, [me, conPratiche, inbox.data, inbox.isSuccess, smistamento.data, smistamento.isSuccess]);

=======
>>>>>>> origin/Syed
  if (!me) return null;
  const { utente, menu } = me;
  const daValidare = home.data?.contatori["da_validare"];
  return (
    <div className="app">
      <nav className="menu" aria-label="Menu principale">
        <div className="marchio">Esposti ATS</div>
        <div className="ufficio">{utente.ufficio?.nome ?? ETICHETTA_RUOLO[utente.ruolo]}</div>
        {menu.map((voce) => (
          <NavLink key={voce} to={VOCI[voce] ?? "/"} end={voce === "Home"}>
            <span>{voce}</span>
            {voce === "Inbox" && daValidare ? <span className="pallino" aria-label={`${daValidare} da validare`}>{daValidare}</span> : null}
          </NavLink>
        ))}
        <div className="utente">
          {utente.nome_visualizzato}<br />{ETICHETTA_RUOLO[utente.ruolo]}
          <div><button type="button" onClick={() => esci.mutate()}>Esci</button></div>
        </div>
      </nav>
<<<<<<< HEAD
      <main className="principale">
        {notifiche.length > 0 && <section className="notifiche-nuove" aria-live="polite" aria-label="Nuove pratiche">
          {notifiche.map((n) => <div className="notifica-nuova" key={n.id}>
            <span><strong>Nuova pratica ricevuta</strong><br /><Link to={n.href}>{n.titolo}</Link></span>
            <button type="button" aria-label="Chiudi notifica" onClick={() => setNotifiche((correnti) => correnti.filter((x) => x.id !== n.id))}>×</button>
          </div>)}
        </section>}
        <Outlet />
      </main>
=======
      <main className="principale"><Outlet /></main>
>>>>>>> origin/Syed
    </div>
  );
}
