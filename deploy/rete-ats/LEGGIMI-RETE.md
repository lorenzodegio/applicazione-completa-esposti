# Gestione Esposti ATS sulla rete locale ATS

## Indirizzi

- Applicazione: **`http://10.1.20.20:8002/`**
- Pagina di accesso: **`http://10.1.20.20:8002/login`**. 

## Installazione (una volta sola)

1. (da WSL: `cd ~/applicazione-completa-esposti`). Il motore vero si avvia dal suo repository come al solito (servizio `motore` sulla rete `esposti_interna`); per le prove senza motore usa `--finto`.
2. **Avvia** (in WSL):
   ```bash
   cd ~/applicazione-completa-esposti/deploy/rete-ats
   ./avvia.sh
   ```
   La prima volta compila il frontend e crea `.env` con la password del database. Alla fine stampa l'indirizzo locale.
3. **Crea il primo amministratore** (chiede nome utente e password; crea anche gli uffici VET e IGP):
   ```bash
   ./crea-primo-accesso.sh
   ```
   Poi entra e crea gli altri utenti dal menu **Utenti** (operatori, gestore delle pratiche).
4. **Apri la rete** (in PowerShell di **Windows**, come amministratore, nella cartella dello script; consigliato indicare la rete ATS):
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\abilita-rete-ats.ps1 -Rete 10.1.0.0/16 -InstallaAttivita
   ```
   Lo script apre la porta nel firewall (profili Dominio e Privato) e, se WSL è in modalità NAT, inoltra la porta verso WSL. Alla fine stampa gli **indirizzi da dare ai colleghi** (nome del PC e indirizzi IP).
5. **Prova** da un altro PC della rete: `http://10.1.20.20:8002/`; la pagina di accesso è `http://10.1.20.20:8002/login`.

Se `-Rete` non è indicata vale `LocalSubnet` (solo la sottorete del tuo PC): per raggiungere anche altre sedi o la VPN indica l'intervallo giusto, per esempio `10.1.0.0/16`.

## Rete e WSL

- **WSL in modalità NAT** (predefinita): l'indirizzo di WSL cambia a ogni riavvio, quindi l'inoltro va riallineato. `-InstallaAttivita` lo fa a ogni accesso a Windows; in caso di dubbio rilancia lo script con `-SoloInoltro`.
- **WSL in modalità «mirrored»** (Windows 11 22H2 o successivi): in `%UserProfile%\.wslconfig` scrivi `[wsl2]` e `networkingMode=mirrored`, poi `wsl --shutdown`. Le porte di Docker sono quelle di Windows e non serve nessun inoltro: è la soluzione più stabile. Lo script la riconosce da solo.
- Il PC deve restare **acceso, non in sospensione** e con **WSL e Docker avviati** finché i colleghi lavorano. Chiedi un indirizzo IP fisso o un nome DNS per il PC, così il link non cambia.

## HTTPS (consigliato se si usano documenti reali)

In HTTP password e contenuti viaggiano **in chiaro** nella rete. Per usare HTTPS serve un certificato per il nome del PC (meglio uno della CA ATS, così i browser non avvisano):

1. metti `fullchain.pem` e `privkey.pem` in `deploy/rete-ats/certs/`;
2. `./avvia.sh --https`;
3. `.\abilita-rete-ats.ps1 -Https -Rete ...` su Windows.

L'indirizzo diventa `https://<nome-del-pc>:8443/` (la 8002 reindirizza lì). Solo per una prova, un certificato autofirmato (i browser mostreranno un avviso):

```bash
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -keyout certs/privkey.pem -out certs/fullchain.pem -subj "/CN=<nome-del-pc>" -addext "subjectAltName=DNS:<nome-del-pc>"
```

## Uso quotidiano

| Cosa | Comando (in `deploy/rete-ats`) |
|---|---|
| Stato e salute | `./stato.sh` |
| Aggiornare dopo un `git pull` | `./avvia.sh` (ricompila e riavvia, i dati restano) |
| Spegnere | `./ferma.sh` |
| Backup di database e documenti | `./backup.sh` (in `~/backup-esposti`, ultimi 14 giorni) |
| Cambiare password a un utente | Menu **Utenti** → «Reimposta password» (come amministratore) |

**Attenzione**: `docker compose down -v` cancella database e documenti. `ferma.sh` no.

## Ripristino automatico e uso condiviso del PC

Per far ripartire tutto da solo dopo un riavvio, una sospensione o un servizio fermato, in PowerShell di **Windows** come amministratore:

```powershell
cd C:\Users\zribik\Desktop\esposti\applicazione-completa-esposti\deploy\rete-ats
powershell -ExecutionPolicy Bypass -File .\installa-ripristino.ps1 -Rete 10.1.0.0/16 -DisattivaSospensione
```

Chiede la password del tuo utente Windows (serve perché il ripristino parta anche senza nessuno collegato; lo script non la salva). Crea l'attività «Esposti ATS - ripristino automatico», che si esegue **all'avvio del PC**, **al risveglio dalla sospensione** e **ogni 5 minuti**. Ogni volta controlla che `http://10.1.20.20:8002` risponda; se è tutto a posto non fa nulla, altrimenti: tiene acceso WSL, avvia Docker se è fermo, rilancia i contenitori (applicazione e, se trova la cartella `classificatore-esposti-v2` accanto alla repo, anche il motore), riallinea inoltro delle porte e firewall. `-DisattivaSospensione` toglie la sospensione e l'ibernazione con alimentazione di rete, così il problema alla radice non si presenta. Il registro è in `C:\ProgramData\EspostiATS\ripristino.log`. Per toglierlo: `.\installa-ripristino.ps1 -Rimuovi`.

**Prova:** in WSL esegui `./ferma.sh`; entro 5 minuti l'applicazione deve tornare raggiungibile da sola (guarda il registro).

**Cosa non può fare**
- Funzionare se il PC è spento, o se WSL, Docker o la repo vengono disinstallati o spostati.
- Recuperare dati cancellati: `docker compose down -v` o `docker volume rm` eliminano database e documenti. Per questo c'è `./backup.sh`, da pianificare.
- Continuare se la password dell'utente scade o cambia: rilancia `installa-ripristino.ps1`.

## Problemi comuni

| Sintomo | Cosa fare |
|---|---|
| Dal tuo PC funziona, dai colleghi no | Controlla che il PC abbia davvero l'indirizzo 10.1.20.20 (`ipconfig`) e la porta 8002. Firewall o inoltro: rilancia `abilita-rete-ats.ps1` (se NAT, con `-SoloInoltro`); la rete del PC deve essere «Dominio» o «Privata» |
| Funzionava e ora no, dopo un riavvio | Si è riavviato WSL (cambia l'IP): `-SoloInoltro`, oppure passa alla modalità mirrored |
| «Credenziali non valide» al primo accesso | Hai lanciato `./crea-primo-accesso.sh`? Con il database vuoto non esistono utenti |
| Il login funziona ma si viene subito scollegati | HTTPS attivo con `COOKIE_SECURE=false` o viceversa: rilancia `./avvia.sh` (con o senza `--https`) |
| Le pratiche restano «In analisi» | Il motore non è raggiungibile: `./stato.sh`; avvia il motore dal suo repository oppure `./avvia.sh --finto` per le prove |
| Errore su `dockerfile_inline` | Docker Compose troppo vecchio: aggiornalo (serve la 2.17 o successiva) |
