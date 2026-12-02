# Log del back end e del data agent

I due servizi scrivono log strutturati: una riga per evento, con un messaggio e dei campi
`chiave=valore`. Il codice è in `backend/log.js` (pino) e `data_agent/registro.py` (modulo
`logging` di Python). I log vanno sullo standard output: in locale li mostra `npm start`, con un
prefisso per servizio (`[backend]`, `[data-agent]`); su Render sono nella scheda **Logs** del servizio.

## Impostazioni

Due variabili facoltative, nel `.env` in locale o tra le *Environment Variables* del servizio su
Render. Valgono per entrambi i servizi e si leggono all'avvio, quindi dopo averle cambiate va
riavviato il servizio.

| Variabile | Valori | Predefinito | Effetto |
|---|---|---|---|
| `LOG_LEVEL` | `debug`, `info`, `warn`, `error` | `info` | Livello minimo delle righe scritte. Un valore sconosciuto vale `info`. |
| `LOG_FORMAT` | `leggibile`, `json` | `leggibile` in locale, `json` in produzione | `leggibile`: una riga di testo per chi legge il terminale. `json`: un oggetto JSON per riga, per filtrare e cercare. Vuoto o sconosciuto: si decide con `MODALITA` (`produzione` nel Dockerfile → `json`). |

Livelli, dal più dettagliato:

- **`debug`**: tutto, anche ogni chiamata a OpenAI con i token, ogni strumento scelto dal modello,
  le prime 200 battute di ogni domanda, le risposte non salvate in cache e il motivo, le richieste
  di servizio (`/api/health`, `/api/scenari`, grafici). Da usare per capire un problema, non sempre:
  è l'unico livello in cui compare (una parte del) testo delle domande.
- **`info`** (predefinito): una riga per ogni richiesta completata, avvio dei servizi, analisi
  completate con i token, valutazioni, pulizia dei grafici.
- **`warn`**: solo avvisi ed errori (grafici non prodotti, file non cancellati, risposte bloccate dal
  filtro, versione dei dati non disponibile).
- **`error`**: solo errori (servizi non raggiungibili, chiamate OpenAI non riuscite, limite di
  spesa non verificabile, richieste finite con un errore 5xx).

Per esempio, per indagare su un problema su Render: *Environment* → `LOG_LEVEL` = `debug` → salva
(il servizio si riavvia), riproduci il problema, poi torna a `info`.

## Formati

La stessa riga di fine richiesta del back end nei due formati (esempio con valori indicativi):

```
leggibile
16:15:01 INFO  richiesta completata requestId=531f6830-4ef2-4bc1-a80e-37f015e63839 metodo=POST rotta=/api/chat scenario=caldo strumenti=cerca_procedure durata_ms=812 esito=ok stato=200 token_ingresso=2310 token_uscita=154 cache=false token_oggi=2464 tetto_token=300000 chiamate_openai_totali=2

json
{"level":"info","time":"2026-11-14T16:15:01.207Z","servizio":"backend","requestId":"531f6830-4ef2-4bc1-a80e-37f015e63839","metodo":"POST","rotta":"/api/chat","scenario":"caldo","strumenti":["cerca_procedure"],"durata_ms":812,"esito":"ok","stato":200,"token_ingresso":2310,"token_uscita":154,"cache":false,"token_oggi":2464,"tetto_token":300000,"chiamate_openai_totali":2,"msg":"richiesta completata"}
```

Campi presenti in ogni riga:

| Campo JSON | Nel formato leggibile | Significato |
|---|---|---|
| `time` | ora all'inizio della riga | Data e ora in **UTC** (ISO 8601). Nel formato leggibile c'è solo l'ora, sempre UTC: in Italia è un'ora indietro d'inverno, due d'estate. |
| `level` | `DEBUG`, `INFO`, `WARN`, `ERROR` | Livello. |
| `msg` | testo dopo il livello | Il messaggio (vedi il catalogo sotto). |
| `servizio` | — | `backend` o `data-agent` (nel formato leggibile lo dice il prefisso di `npm start`). |
| `requestId` | `requestId=` | Identificativo della richiesta (vedi sotto). Manca nelle righe fuori da una richiesta (avvio, pulizia dei grafici). |
| `logger` | — | Solo data agent: chi ha scritto la riga (`data_agent`, `uvicorn.error`...). |

## La riga di fine richiesta

Ogni richiesta, in entrambi i servizi, finisce con **una** riga `richiesta completata`. È la riga
da guardare per sapere cosa è successo, quanto è durata e quanto è costata.

### Back end (`backend/app.js`, solo le rotte `/api`)

| Campo | Significato |
|---|---|
| `requestId` | UUID creato dal back end per questa richiesta. |
| `metodo`, `rotta` | Per esempio `POST /api/chat`, `POST /api/azioni/briefing`. |
| `scenario` | Id dello scenario della demo (`tranquilla`, `caldo`, `fornitore`); `null` se la richiesta è stata rifiutata prima di leggerlo o non ne ha uno (valutazioni). |
| `strumenti` | Strumenti usati, in ordine (`analizza_dati`, `cerca_procedure`...). Si compila solo per le richieste riuscite: in quelle finite con un errore resta vuoto. |
| `durata_ms` | Tempo dall'arrivo della richiesta alla chiusura della risposta. |
| `esito` | `ok` (stato < 400), `errore` (stato ≥ 400) oppure `annullata` (il browser ha chiuso la connessione prima della risposta). |
| `stato` | Stato HTTP della risposta (`null` se annullata). |
| `codice` | Solo per gli errori: il codice mostrato al front end (`tetto_giornaliero`, `troppe_richieste`, `scenario_non_valido`, `data_agent_non_raggiungibile`, `limite_spesa_non_verificabile`...) oppure `http_<stato>` se l'errore non ne ha uno. |
| `token_ingresso`, `token_uscita` | Token di questa richiesta: chiamate dell'orchestratore più le analisi del data agent. Non comprendono gli embedding della ricerca nel manuale. `0` se la risposta viene dalla cache. |
| `cache` | `true` se la risposta viene dalla cache delle risposte (nessuna chiamata a OpenAI). |
| `token_oggi`, `tetto_token` | Solo chat e azioni riuscite: token spesi oggi (giorno di Roma) e tetto giornaliero. |
| `chiamate_openai_totali` | Solo chat e azioni riuscite: chiamate a OpenAI prenotate dall'avvio del server (serve con `MAX_CHIAMATE_OPENAI` nei test). |

Livello della riga: `error` se lo stato è 5xx; `debug` per `/api/health`, `/api/scenari` e
`/api/grafici/...` riuscite (il controllo di Render chiama `/api/health` di continuo); `info` per
tutte le altre, comprese quelle rifiutate con un 4xx.

### Data agent (`data_agent/app.py`, middleware `registra_richiesta`)

| Campo | Significato |
|---|---|
| `requestId` | Lo stesso del back end, ricevuto nell'intestazione `X-Request-Id`; se manca o non è un UUID valido il data agent ne crea uno nuovo. |
| `metodo`, `rotta` | Per esempio `POST /analizza`, `POST /briefing`, `GET /scenari/caldo/date`. |
| `durata_ms`, `esito`, `stato` | Come nel back end (`esito`: `ok` o `errore`). |
| `scenario` | Scenario usato dall'endpoint, se ne usa uno. |
| `token_ingresso`, `token_uscita` | Solo `/analizza`: token del pandas agent. |
| `bloccata_dal_filtro` | Solo `/analizza`, solo se vero: la risposta conteneva informazioni riservate ed è stata sostituita. |
| `codice_fermato` | Solo `/analizza`, solo se c'è: il limite che ha fermato il codice dell'agente (`timeout`, `timeout_totale`, `cpu`, `memoria`, `file`, `uscita`...). |
| `occupato` | Solo `/analizza`, solo se vero: un'altra analisi era in corso e l'attesa in coda è finita (503). |
| `dati_alterati` | Solo `/analizza`, solo se vero: l'impronta della tabella DuckDB non tornava dopo l'analisi (500). |

Livello: `error` per 5xx, `debug` per `/health` e `/charts/...` riuscite, `info` per le altre. Il log
di accesso di uvicorn è spento: questa riga lo sostituisce e in più ha il `requestId`.

## Seguire una richiesta nei due servizi

Il back end crea un `requestId` (UUID) per ogni richiesta `/api` e lo manda al data agent
nell'intestazione `X-Request-Id`, in ogni chiamata: analisi, briefing, soglie, confronto, date dello
scenario, versione dei dati, grafici. Tutte le righe scritte durante la richiesta, in entrambi i
servizi, hanno lo stesso `requestId`.

- In locale (terminale di `npm start`): copia il `requestId` dalla riga del back end e cercalo
  nell'output; oppure, salvando l'output in un file, in PowerShell:
  `Select-String -Path log.txt -Pattern "531f6830-4ef2-4bc1-a80e-37f015e63839"`.
- Su Render: *Logs* → casella di ricerca → incolla il `requestId`: compaiono le righe di
  `[backend]` e `[data-agent]` della stessa richiesta.

## Catalogo dei messaggi

### Back end

| Livello | Messaggio | Campi | Quando |
|---|---|---|---|
| info | `Orchestratore in ascolto su http://...` | `modello`, `richieste_minuto`, `tetto_token`, `archivio_contatore` (`redis` o `file`) | All'avvio. |
| info | `archivio del contatore dei token collegato` | `archivio` | Redis collegato (all'avvio e quando torna dopo una caduta). |
| info | `richiesta completata` | vedi sopra | Fine di ogni richiesta. |
| info | `valutazione registrata` | `voto`, `strumenti`, `con_commento` | Pollice su o giù. |
| info | `risposta con numeri senza strumenti: scartata, strumento obbligatorio` | — | Il modello ha dato numeri senza usare strumenti: si obbliga a usarne uno. |
| warn | `versione dei dati non disponibile: domanda senza cache` | `errore` | Il data agent non ha risposto a `/versione`: la domanda va al modello senza cache. |
| error | `variabile mancante nel file .env` / `il file .env contiene ancora il valore di esempio` | `variabile` | All'avvio; il server non parte. |
| error | `archivio del contatore dei token non raggiungibile` | `archivio`, `errore` | Redis caduto (una sola riga finché non torna). |
| error | `limite di spesa non verificabile: richiesta rifiutata` | `archivio`, `errore` | Il contatore non risponde: la richiesta è rifiutata con 503. |
| error | `token non salvati nel contatore: riprovo alla prossima chiamata` | `archivio`, `errore`, `token_in_sospeso` | I token di una chiamata già fatta non si sono potuti salvare. |
| error | `data agent non raggiungibile` / `il data agent ha risposto con un errore` | `strumento`, `errore` o `stato` | Uno strumento del data agent non ha funzionato. |
| error | `date dello scenario: ...` | `errore` o `stato` | Le date dello scenario non sono arrivate (la chat risponde 503). |
| error | `ricerca nel manuale non riuscita` | `strumento`, `errore` | ChromaDB o gli embedding non hanno risposto. |
| error | `chiamata OpenAI non riuscita` | `errore` (tipo di errore) | Errore di OpenAI (chiave, limite, rete...). |
| error | `errore imprevisto` | `errore` | Errore non previsto: risposta 500. |
| debug | `richiesta ricevuta: chat` (o `azione ...`) | `domanda` (al massimo 200 battute) | Inizio di una richiesta. |
| debug | `strumento chiamato` | `strumento`, `domanda` (al massimo 200 battute), `periodo` | Ogni strumento scelto dal modello. |
| debug | `chiamata OpenAI` | `token_ingresso`, `token_cache`, `token_uscita` | Ogni chiamata al modello dell'orchestratore. |
| debug | `risposta non salvata in cache` | `motivo` | Risposta con errori, bloccata o con numeri senza strumenti. |

### Data agent

| Livello | Messaggio | Campi | Quando |
|---|---|---|---|
| info | `Dati caricati: N righe dopo la pulizia` | — | All'avvio. |
| info / warn | `codice del pandas agent in un processo separato: ...` | `limiti`, `limiti_non_attivi` | All'avvio: ogni limite del processo che esegue il codice dell'agente con "attivo" oppure "non attivo: motivo" (timeout, output, memoria, CPU, scrittura di file, chiusura se il data agent muore) e la protezione della memoria del data agent (`PR_SET_DUMPABLE`). I limiti del processo si provano davvero all'avvio. `warn` se qualcosa non è attivo (su Windows sempre: valgono solo i timeout); il servizio parte comunque. |
| info | `pulizia periodica dei grafici avviata` / `fermata` | `intervallo_minuti` | Avvio e chiusura del servizio. |
| info | `pulizia dei grafici completata` | `controllati`, `cancellati`, `errori`, `durata_ore` | A ogni giro (all'avvio e poi ogni `PULIZIA_GRAFICI_MINUTI`). |
| info | `analisi completata` | `modello`, `chiamate`, `token_ingresso`, `token_cache`, `token_uscita` | Fine di ogni analisi del pandas agent. |
| info | `richiesta completata` | vedi sopra | Fine di ogni richiesta. |
| info | messaggi di uvicorn (`Started server process`, `Uvicorn running on ...`) | — | All'avvio. |
| warn | `Il dataset ha N colonne in più, ignorate dai controlli: ...` | — | All'avvio, se il CSV ha colonne non attese. |
| warn | `grafico non cancellato` | `file`, `motivo` | Un PNG vecchio non si è potuto cancellare (per esempio in uso su Windows); si riprova al giro dopo. |
| warn | `Grafico non prodotto: ...` | — | La specifica del grafico scritta dall'agente non era valida (con i suoi dati, al massimo 500 caratteri). |
| warn | `Campo '...' ignorato nel grafico: ...` | — | Un campo della specifica del grafico non era una lista di etichette. |
| warn | `Risposta bloccata dal filtro: conteneva informazioni riservate` | — | La risposta è stata sostituita dal messaggio di blocco. |
| warn | `Codice dell'analisi non mostrato: conteneva informazioni riservate` | — | "Come l'ho calcolato" non mostra il codice. |
| warn | `Codice dell'agente fermato: <limite>` | `limite` | Un limite del processo separato ha fermato il codice di un'analisi; il processo è chiuso. |
| warn | `Analisi rifiutata: servizio occupato dopo N s di attesa in coda` | — | Un'altra analisi era in corso (`ANALISI_IN_CONTEMPORANEA`); risposta 503. |
| warn | `Tabella DuckDB alterata durante un'analisi: dati ricaricati dal CSV, risposta scartata` | — | L'impronta della tabella non tornava dopo un'analisi (seconda difesa). |
| error | `Dataset non valido, il data agent non parte. ...` | — | All'avvio: un controllo della validazione è fallito (con il motivo). |
| error | `Dati in memoria alterati: ricaricati dal CSV` | — | L'impronta sha256 dei dati non tornava. |
| error | `Analisi non riuscita` / `Briefing non riuscito` / `Controllo delle soglie non riuscito` / `Confronto tra negozi non riuscito` | tipo di errore | L'endpoint risponde con un errore. |
| error | `pulizia dei grafici non riuscita` | `errore` | Errore imprevisto in un giro (i giri successivi continuano). |
| debug | `domanda ricevuta` | `domanda` (al massimo 200 battute) | Inizio di ogni analisi. |

Le librerie che scriverebbero una riga per ogni chiamata HTTP (httpx, httpcore, openai, urllib3,
langchain, matplotlib, asyncio) sono limitate agli avvisi e agli errori.

## Cosa non finisce mai nei log

- La chiave API e gli altri segreti: ogni riga, già scritta, passa da un filtro che sostituisce con
  `[riservato]` le stringhe che iniziano con `sk-` e i valori delle variabili riservate. Nel back end
  sono riservate le variabili il cui nome finisce per `KEY`, `TOKEN`, `SECRET` o `PASSWORD`, più
  `REDIS_URL`; nel data agent i valori del `.env` che non sono nell'elenco delle variabili pubbliche
  (lo stesso filtro delle risposte). I valori fatti solo di cifre non sono mai considerati segreti.
- Il testo delle risposte del modello e il codice Python generato dall'agente.
- Il testo completo delle domande: solo al livello `debug`, e al massimo le prime 200 battute.

## Ricette

| Per sapere... | Cerca (formato leggibile) |
|---|---|
| le richieste non riuscite e perché | `esito=errore` e guarda `codice` |
| le richieste lente | `richiesta completata` e guarda `durata_ms` |
| quante risposte vengono dalla cache | `cache=true` |
| quanto si è speso oggi | l'ultima riga con `token_oggi=` (confronta con `tetto_token=`) |
| quanto costa una domanda | `token_ingresso=` e `token_uscita=` nella sua riga di fine richiesta |
| se Redis è collegato (Render) | `archivio_contatore=redis` all'avvio e `archivio del contatore dei token collegato` |
| se la pulizia dei grafici funziona | `pulizia dei grafici completata` con `errori=0` |

Nel formato JSON gli stessi campi sono chiavi dell'oggetto (`"esito":"errore"`, `"cache":true`...).
