# SpesaViva – Store Manager Copilot

**Prova l'app online: <https://spesaviva-copilot.onrender.com>**
(piano gratuito: se nessuno la usa da un po', il primo accesso richiede circa un minuto)

![Schermata iniziale](docs/screenshot/0_home.png)

Assistente per lo Store Manager di un supermercato: risponde a domande sui dati
del negozio e sulle procedure del manuale operativo, prepara il briefing del
mattino, controlla le soglie del manuale e scrive la bozza del report per
l'Area Manager.

- **Orchestratore** (Node.js, `backend/`): un LLM con function calling sceglie
  gli strumenti; regole fisse nel codice controllano la risposta finale.
- **Data agent** (Python, FastAPI, `data_agent/`): un pandas agent di LangChain
  per le domande libere sui dati, più calcoli deterministici (briefing, soglie,
  confronto tra negozi): le righe le seleziona DuckDB, i calcoli restano in pandas
  (vedi [Dati: pandas e DuckDB](#dati-pandas-e-duckdb)).
- **RAG** sul manuale operativo (ChromaDB, embedding OpenAI, `backend/rag/`).
- **Front end** (React + Vite, `frontend/`), in italiano e in inglese, con tre
  scenari della demo (giornata tranquilla, ondata di caldo, fornitore in crisi).

## Il progetto in funzione

Risposte reali dell'applicazione (gpt-4.1-mini), con gli strumenti usati in alto e le
fonti del manuale in basso.

**Domanda sul manuale** – ricerca nel manuale operativo e sezioni consultate:

![Domanda sul manuale](docs/screenshot/1_manuale.png)

**Domanda sui dati** – analisi del data agent e grafico disegnato dal codice:

![Domanda sui dati con grafico](docs/screenshot/2_dati_grafico.png)

**Domanda mista** – prima i dati, poi la procedura del manuale:

![Domanda mista: dati e manuale](docs/screenshot/3_domanda_ibrida.png)

**Briefing del mattino** (scenario "Ondata di caldo") – anomalia secondo le soglie del
manuale, azioni previste, eccedenze donate:

![Briefing del mattino](docs/screenshot/4_briefing.png)

## Struttura del progetto

```
├── avvia.mjs          ← installazione e avvio con un solo comando
├── backend/           ← orchestratore Node.js
│   ├── prompts/       ← prompt di sistema e definizioni degli strumenti
│   ├── rag/           ← indicizzazione e ricerca nel manuale (ChromaDB)
│   ├── routes/        ← rotte HTTP (chat, azioni, valutazioni, servizi)
│   └── scenari.json   ← scenari della demo (letti anche da data agent e front end)
├── data_agent/        ← servizio Python: pandas agent, briefing, grafici, pulizia
│   └── tests/         ← test pytest (nessuna chiamata a OpenAI)
├── frontend/          ← interfaccia React
├── data/              ← dataset, script che lo genera, manuale operativo
├── docs/              ← diario di bordo, revisione di sicurezza, mappa del codice
├── notebooks/         ← notebook della fase di prototipazione (solo documentazione)
├── test/              ← domande di test e risultati, esperimento sui modelli
├── .env.example       ← modello del file .env (chiavi mai su GitHub)
├── requirements.txt   ← dipendenze Python di produzione (le sole installate nel Docker)
└── requirements-dev.txt ← in più, strumenti di sviluppo: pytest, Jupyter
```

## Dati: pandas e DuckDB

Il data agent tiene i dati in due forme, una accanto all'altra:

- **pandas**: all'avvio legge `data/dati_negozi.csv`, lo valida e lo pulisce (`validazione.py`,
  `pulizia.py`). I dati puliti restano in memoria come bytes con un'impronta sha256: il **pandas
  agent** (`/analizza`, domande libere) riceve a ogni richiesta una copia nuova, tagliata a "ieri"
  dello scenario, ed esegue su quella il codice pandas scritto dall'LLM.
- **DuckDB** (in memoria, `data_agent/database.py`): dagli stessi dati puliti si crea all'avvio una
  tabella. Gli **strumenti fissi** (`/briefing`, `/soglie`, `/confronto`) ne leggono solo le righe
  che servono (negozio, periodo, sempre fino a "ieri"), invece di copiare tutti i dati a ogni
  richiesta. Somme, rapporti, arrotondamenti e testi restano in Python, come prima.

Perché non tutto su DuckDB:

- il pandas agent di LangChain scrive ed esegue codice pandas, quindi ha bisogno di un DataFrame;
- pulizia e validazione sono già scritte e testate in pandas, e si fanno una volta all'avvio;
- le somme in virgola mobile di DuckDB non coincidono bit per bit con quelle di pandas, e su 1.728
  somme mensili 3 cambiavano dopo l'arrotondamento al centesimo. Facendo i calcoli in pandas sulle
  righe selezionate, le risposte restano identiche a prima (lo controllano i test di riferimento
  in `data_agent/tests/test_riferimenti.py`).

Cosa si guadagna e cosa no: **DuckDB affianca pandas, non lo sostituisce**. Il guadagno è nel
**tempo** degli strumenti fissi, che non cresce più con la copia di tutti i dati; la **memoria**
non scende, anzi sale un po', perché la tabella DuckDB si aggiunge ai dati in pandas. Con i dati
di oggi (1×) DuckDB non conviene: alcuni endpoint sono un po' più lenti di prima. I numeri, prima
e dopo, sono in [docs/benchmark.md](docs/benchmark.md) e qui sotto.

Endpoint veri, prima (commit `76b4acf`, tutto su pandas) e dopo, sul PC di sviluppo; mediane,
risposte controllate identiche a ogni dimensione:

| Endpoint | 1× (dati di oggi) | 10× | 50× | 100× |
|---|---:|---:|---:|---:|
| `/briefing` | 93,5 → 105,1 ms (**1,12× più lento**) | 137,6 → 105,6 ms | 348,4 → 103,6 ms | 599,9 → 104,9 ms (5,72× più veloce) |
| `/soglie` | 12,5 → 15,1 ms (**1,21× più lento**) | 54,9 → 16,1 ms | 246,7 → 14,9 ms | 485,6 → 15,0 ms (32,42× più veloce) |
| `/confronto` | 11,7 → 12,0 ms (**1,02× più lento**) | 63,8 → 37,1 ms | 293,1 → 140,8 ms | 572,8 → 275,7 ms (2,08× più veloce) |

In Docker con i limiti del piano gratuito di Render (512 MB, 0,1 CPU, dati di oggi), mediana di
3 avvii: avvio 58 → 65 s, picco di memoria del contenitore 297 → 304 MB, immagine 325 → 349 MB,
`/briefing` 1.705 → 2.205 ms. **Con i dati di oggi DuckDB in produzione è un piccolo costo**; serve
quando i dati crescono. La tabella DuckDB occupa 1,3 MB a 1× e 84 MB a 100×, in più rispetto a prima.

## Avvio con due comandi (consigliato)

Serve Node.js 20.11 o successivo e Python 3. Prima di tutto copia
`.env.example` in `.env` e inserisci `OPENAI_API_KEY`, `OPENAI_MODEL` e
`ORCHESTRATOR_MODEL`: senza `.env` i comandi si fermano con un messaggio.

Dalla cartella principale del progetto:

```powershell
npm run setup   # solo la prima volta (o dopo aver cambiato le dipendenze)
npm start       # ogni volta che vuoi usare il progetto
```

- `npm run setup` crea il `.venv` se manca, installa `requirements-dev.txt`
  (cioè `requirements.txt` più pytest e Jupyter, che servono per i test, e psutil per il benchmark),
  esegue `npm install` in `backend` e `frontend`, avvia ChromaDB,
  indicizza il manuale e ferma ChromaDB. L'indicizzazione usa gli embedding
  OpenAI, quindi si fa **solo se la collezione del manuale non esiste
  ancora**; per rifarla da capo: `npm run setup -- --reindicizza`.
- `npm start` avvia ChromaDB, data agent, back end e front end in
  quest'ordine, aspettando che ognuno sia pronto. L'output di tutti è nello
  stesso terminale, con un prefisso (`[chromadb]`, `[data-agent]`,
  `[backend]`, `[frontend]`). Quando compare
  `Tutto pronto: apri http://localhost:5173` apri quell'indirizzo nel browser.
- **Ctrl+C** ferma tutti i servizi. Su Windows il terminale può poi chiedere
  `Terminare il processo batch (S/N)?`: i servizi sono già fermi, rispondi `S`.
- Se una porta è già occupata (per esempio il progetto è già avviato in un
  altro terminale) `npm start` si ferma subito e lo dice. Se un servizio si
  chiude da solo, vengono fermati anche gli altri.

Lo script funziona su Windows, macOS e Linux (Python del `.venv` in
`Scripts\python.exe` su Windows e in `bin/python` altrove).

Su Windows tieni il progetto in una cartella con un percorso corto (per
esempio `C:\progetti\spesaviva`): Jupyter, tra le dipendenze di sviluppo,
installa file con nomi molto lunghi, e se il percorso totale supera i 260
caratteri `npm run setup` si ferma con `OSError: [Errno 2] No such file or
directory`. In alternativa abilita i percorsi lunghi di Windows
(<https://pip.pypa.io/warnings/enable-long-paths>).

### Controllo

Con i servizi avviati, <http://localhost:5173/api/health> deve rispondere:

```json
{"stato":"ok","server":"ok","chromadb":"ok","dataAgent":"ok"}
```

Se `chromadb` o `dataAgent` risultano `non raggiungibile`, controlla l'output
del servizio corrispondente.

Le date dello scenario ("ieri", "questa settimana" = gli ultimi 7 giorni fino a
ieri, mese corrente, ultima settimana completa) le calcola solo il data agent
(`GET /scenari/{id}/date`); il back end le chiede la prima volta che servono e
le tiene in memoria. Per questo **anche le domande sul manuale richiedono il
data agent acceso**: se non risponde, la chat restituisce
`Il servizio di analisi dei dati non è raggiungibile: riprova tra poco.`

All'avvio il data agent valida `data/dati_negozi.csv` (prima e dopo la
pulizia, vedi `data_agent/validazione.py`). Lo sporco previsto (date in tre
formati, nomi dei negozi, duplicati) viene sistemato dalla pulizia; se invece
manca una colonna o restano valori impossibili (date fuori dal 2020–oggi,
negozi diversi da NEG01–NEG06, valori negativi) il data agent **non parte** e
scrive quale controllo è fallito, ad esempio
`Dataset non valido, il data agent non parte. Controllo della struttura fallito: mancano 1 colonne attese (evento).`

### Log

Back end (pino) e data agent (modulo `logging`) scrivono log strutturati, con
due variabili facoltative nel `.env`:

| Variabile | Valori | Predefinito |
|---|---|---|
| `LOG_LEVEL` | `debug`, `info`, `warn`, `error` | `info` |
| `LOG_FORMAT` | `leggibile` (una riga di testo) o `json` (una riga JSON) | `leggibile` in locale, `json` in produzione (Docker) |

Ogni richiesta riceve dal back end un identificativo (`requestId`, un UUID)
che viaggia verso il data agent nell'intestazione `X-Request-Id`: cercando lo
stesso `requestId` si segue una richiesta in entrambi i servizi. A fine
richiesta c'è una riga `richiesta completata` con rotta, scenario, strumenti
usati, durata in ms, esito (`ok`, `errore` con il codice, `annullata`), token
in ingresso e in uscita e `cache`, per esempio:

```
12:02:44 INFO  richiesta completata requestId=417d25cc-... metodo=POST rotta=/api/chat scenario=caldo strumenti=cerca_procedure durata_ms=812 esito=ok stato=200 token_ingresso=2310 token_uscita=154 cache=false
```

Nei log non finiscono mai la chiave API, il testo delle risposte o il codice
generato (ogni riga passa dallo stesso filtro dei segreti delle risposte);
solo al livello `debug` compaiono le prime 200 battute della domanda.
`/api/health`, `/api/scenari` e i grafici, chiamati spesso, hanno la riga
di fine richiesta al livello `debug`.

Tutti i dettagli sono in [`docs/log.md`](docs/log.md): cosa mostra ogni
livello, i campi di ogni riga, come seguire una richiesta nei due servizi
(anche su Render), l'elenco dei messaggi e le ricerche più utili.

### Cache delle risposte

Le risposte della chat restano in una cache in memoria (LRU), configurabile nel `.env`:
`CACHE_MAX_VOCI` (voci massime, predefinito 200) e `CACHE_TTL_MINUTI` (scadenza,
predefinito 60, al massimo 1440 perché i grafici si cancellano dopo 24 ore).

> I grafici PNG del data agent (`data_agent/charts/`) più vecchi di 24 ore si
> cancellano all'avvio e poi ogni ora, con un task in background
> (`PULIZIA_GRAFICI_MINUTI` nel `.env`, predefinito 60). Un file che non si può
> cancellare (per esempio in uso su Windows) finisce nel log con nome e motivo e si
> riprova al giro dopo; ogni giro scrive `pulizia dei grafici completata` con file
> controllati, cancellati ed errori.

- Vale solo per domande **identiche** dopo la normalizzazione (minuscole, spazi
  ridotti, punteggiatura finale tolta), mai per domande "simili": "scarti di
  ortofrutta" e "scarti di panetteria" sono vicinissime per significato, ma per numeri
  e procedure restituire la risposta sbagliata è peggio di una chiamata in più.
- La chiave contiene anche scenario, lingua, versione dei dati (impronta sha256 dei
  dati del data agent, `GET /versione`), modelli di orchestratore e data agent e
  versione dei prompt: se cambia uno di questi, la risposta vecchia non si usa.
- Si usa solo all'inizio di una conversazione: con messaggi precedenti la stessa
  domanda può voler dire altro.
- Non si salvano risposte con errori, bloccate dal filtro dei segreti o con numeri
  senza strumenti usati.
- Una risposta dalla cache non consuma token e non conta nel tetto giornaliero (si
  ottiene anche a tetto raggiunto), ma conta nel limite di richieste al minuto. Nel log
  ha `cache=true`. Le azioni dei pulsanti (briefing, soglie, report) non usano la cache.

## In alternativa: avvio manuale dei servizi

I servizi sono quattro e vanno avviati **in quest'ordine**, ognuno in un
terminale PowerShell separato (`Ctrl+C` nel terminale per fermarlo). Le porte
sono quelle del `.env` (predefinite: ChromaDB 8000, data agent 8001, back end
3001; il front end usa sempre 5173).

La prima volta, installa le dipendenze:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
cd backend;  npm install;  cd ..
cd frontend; npm install;  cd ..
```

Se la collezione del manuale non esiste ancora, con ChromaDB avviato esegui
una volta, dalla cartella `backend`: `node rag/indicizza.js`.

| Terminale | Comando (dalla cartella principale) | Pronto quando compare |
|---|---|---|
| 1 – ChromaDB | `.\.venv\Scripts\chroma.exe run --path .\chroma_data --port 8000` | `Frontend server listening on address, addr: localhost:8000` |
| 2 – Data agent | `.\.venv\Scripts\python.exe data_agent\app.py` | `Uvicorn running on http://127.0.0.1:8001` |
| 3 – Back end | `cd backend; node server.js` | `Orchestratore in ascolto su http://127.0.0.1:3001` |
| 4 – Front end | `cd frontend; npm run dev` | poi apri <http://localhost:5173> |

Il back end e il data agent ascoltano solo su 127.0.0.1: non sono raggiungibili
dagli altri dispositivi della rete.

## Deploy online (Render)

Il progetto gira in un solo contenitore Docker (`Dockerfile`): il back end serve anche il
front end ed è l'unico servizio esposto; data agent e ChromaDB restano interni. Al primo
avvio il manuale viene indicizzato (una chiamata di embedding).

1. Su [render.com](https://render.com): **New** → **Blueprint** → collega questo repository
   (Render legge `render.yaml` e crea due servizi: il servizio web e il Key Value
   `spesaviva-contatori` per il contatore dei token; se il Blueprint esiste già, basta
   un **Sync** per aggiungere il Key Value).
2. Inserisci `OPENAI_API_KEY` quando richiesto (la chiave resta solo su Render).
   `REDIS_URL` la imposta il Blueprint, con l'indirizzo interno del Key Value.
3. Dopo la build l'app è su `https://spesaviva-copilot.onrender.com` (o l'indirizzo indicato da Render).

Note: sul piano gratuito il servizio si addormenta dopo 15 minuti senza visite e il primo
accesso richiede circa un minuto. Restano attivi i limiti di sicurezza: 10 richieste al
minuto per visitatore e tetto giornaliero di token. Il codice scritto dall'LLM gira con un
utente separato, senza accesso alle variabili degli altri processi. Per un uso pubblico è
consigliata una chiave OpenAI dedicata con un limite di spesa.

### Protezione dei dati dal codice scritto dall'agente

Il pandas agent fa scrivere all'LLM codice Python e lo esegue. Il ciclo dell'agente (le
chiamate al modello, con la chiave OpenAI) resta nel data agent; **il codice gira in un
processo separato** (`data_agent/esecutore.py` e `processo_codice.py`), uno per analisi:

- il processo riceve solo una copia dei dati dell'analisi; non ha la connessione DuckDB né
  i moduli del servizio (con `python -I` non sono importabili) e parte con un ambiente
  svuotato, senza `OPENAI_API_KEY`, `REDIS_URL` o altre variabili del servizio;
- gira in una cartella temporanea vuota, cancellata alla fine, e si chiude sempre: alla fine
  dell'analisi, con un errore o appena scatta un limite (con i processi che ha avviato);
- parte all'inizio dell'analisi, in parallelo alla prima chiamata al modello, così l'import
  di pandas (circa 3 secondi con 0,1 CPU) si sovrappone all'attesa del modello;
- il data agent imposta `PR_SET_DUMPABLE` (Linux): la sua memoria e le sue variabili
  (`/proc/<pid>/mem` e `/proc/<pid>/environ`) non sono leggibili da altri processi dello
  stesso utente, come quello che esegue il codice.

Limiti del processo, configurabili nel `.env` (tra parentesi il valore predefinito):

| Variabile | Limite |
|---|---|
| `ESECUTORE_TIMEOUT_S` (20) | secondi per un'esecuzione di codice |
| `ESECUTORE_TIMEOUT_TOTALE_S` (60) | secondi di esecuzione per tutta l'analisi, avvio compreso |
| `ESECUTORE_CPU_S` (20) | secondi di CPU (`RLIMIT_CPU`, solo Linux) |
| `ESECUTORE_MEMORIA_MB` (256) | memoria virtuale (`RLIMIT_AS`, solo Linux) |
| `ESECUTORE_MAX_CARATTERI` (10000) | risultato restituito all'agente: oltre si taglia, con una nota in fondo |

Su Linux in più nessuna scrittura di file (`RLIMIT_FSIZE` a 0). Se un limite scatta il processo
si chiude, l'agente riceve un messaggio chiaro, il back end aggiunge in fondo alla risposta una
nota per l'utente nella lingua della conversazione (italiano o inglese), la risposta non va in
cache e nel log del data agent c'è un warning con il `requestId` e il limite.

All'avvio il data agent prova davvero i limiti in un processo come quelli delle analisi (pochi
decimi di secondo) e scrive una riga di log con, limite per limite, "attivo" oppure "non attivo"
con il motivo, compresa la protezione della memoria (`PR_SET_DUMPABLE`); livello warning se
qualcosa non è attivo. Un limite che il sistema non permette non ferma il servizio: si va avanti
senza, e restano i timeout. Su Render (come in Docker in locale) devono risultare tutti attivi:

```
codice del pandas agent in un processo separato: timeout 20 s per esecuzione: attivo; timeout 60 s
per analisi: attivo; output massimo 10000 caratteri: attivo; memoria 256 MB: attivo; CPU 20 s: attivo;
nessuna scrittura di file: attivo; chiusura se il data agent muore: attivo; memoria del data agent
protetta (PR_SET_DUMPABLE): attivo; analisi in contemporanea 1, attesa massima in coda 30 s
```

**Un'analisi alla volta** (`ANALISI_IN_CONTEMPORANEA`, predefinito 1): con 512 MB due processi
al limite di memoria potrebbero superare il tetto del contenitore. Le altre analisi aspettano
in coda fino a `ANALISI_ATTESA_MAX_S` secondi (predefinito 30), poi ricevono "servizio occupato,
riprova tra poco" (503). Briefing, soglie e confronto non passano dalla coda. Su un'istanza con
più memoria si può alzare.

Quanto costa (`/analizza` con un finto OpenAI, analisi tipica con 3 chiamate al modello e 2 passi
di codice, dettagli in [docs/benchmark.md](docs/benchmark.md)):

| | Prima | Dopo | Differenza |
|---|---:|---:|---:|
| PC, modello che risponde subito (caso peggiore) | 96 ms | 394 ms | +0,3 s |
| PC, 2 s per risposta del modello | 6,10 s | 6,12 s | +0,02 s |
| Docker 512 MB e 0,1 CPU, modello che risponde subito | 1,0 s | 7,3 s | **+6,3 s** |
| Docker 512 MB e 0,1 CPU, 2 s per risposta del modello | 6,5 s | 10,2 s | **+3,7 s** |
| Docker, memoria dei processi (senza la cache dei file) | 300 MB | 338 MB | +38 MB |

Con 0,1 CPU l'attesa del modello nasconde solo in parte l'avvio del processo (import di pandas).
In Docker nessun processo è stato chiuso per mancanza di memoria, ma con il processo separato il
contenitore arriva al limite di 512 MB e il kernel libera la cache dei file (le librerie si
rileggono dal disco, che rallenta): è il motivo per cui le analisi sono una alla volta.

In Docker, con l'immagine di produzione, il codice eseguito dal processo separato ha provato a
leggere `/proc/<pid>/environ` e `/proc/<pid>/mem` di tutti i processi del contenitore: nessuno è
leggibile e la chiave non si trova da nessuna parte. Utenti dei processi: `node avvia.mjs`,
back end e ChromaDB girano come root, il data agent e il processo separato come `agente`.

Seconda difesa, che resta: i dati del pandas agent sono bytes con un'impronta sha256 e la
tabella DuckDB degli strumenti fissi ha un'impronta (righe più somma degli hash) che si
controlla alla fine di ogni analisi, anche se finisce con un errore; se non torna, i dati si
ricaricano dal CSV e la risposta dell'analisi viene scartata (errore 500).

Limiti da conoscere:

- **la rete non è bloccata**: il codice potrebbe aprire connessioni, ma non ha chiavi da
  mandare;
- **su Windows** (sviluppo in locale) il modulo `resource` non esiste: valgono solo i due
  timeout, senza limiti di memoria, CPU e file;
- con `RLIMIT_FSIZE` a 0 il codice può ancora creare **file vuoti** in cartelle scrivibili
  dall'utente `agente` (percorsi assoluti, per esempio `data_agent/charts`), ma non scriverci;
- **matplotlib** nel processo separato può fallire (non può scrivere la sua cache): il prompt
  chiede comunque all'agente di non disegnare, i grafici li disegna il servizio;
- il processo separato gira con lo stesso utente del data agent (cambiarlo richiederebbe di
  avviare il data agent come root);
- nel contenitore `avvia.mjs`, il back end e ChromaDB girano come **root** (solo il data agent e
  il processo separato hanno l'utente `agente`): il codice dell'agente non li può leggere, ma un
  difetto in uno di questi servizi avrebbe i permessi di root nel contenitore (tra gli
  [sviluppi futuri](#sviluppi-futuri)).

### Il tetto giornaliero di token: dove sta il contatore

Il tetto (`TETTO_TOKEN_GIORNALIERO`, predefinito 300.000 token) conta i token di
orchestratore e data agent spesi **oggi**, dove "oggi" è sempre il giorno di Roma
(fuso Europe/Rome), anche se il server usa UTC. Il contatore non sta nella memoria del
processo, altrimenti ripartirebbe da zero a ogni riavvio:

- **con `REDIS_URL`** (su Render): su Redis, una chiave per giorno (`token:2026-11-11`)
  aumentata con `INCRBY` (operazione atomica) e cancellata da sola dopo 48 ore;
- **senza `REDIS_URL`** (in locale): nel file `backend/contatore_token.json`
  (escluso da git). Un file non basta su Render: sui servizi gratuiti, ogni volta che il
  servizio si spegne, le modifiche al disco locale vanno perse, e i dischi persistenti
  sono solo a pagamento.

Se l'archivio del contatore non risponde (Redis spento o file illeggibile), per sicurezza
le nuove richieste vengono **rifiutate** con il messaggio
`Al momento non è possibile verificare il limite di spesa giornaliero dell'assistente: riprova tra qualche minuto.`
(e una riga di errore nel log), invece di essere accettate senza limite.

Limiti da conoscere:

- il Key Value **gratuito** di Render tiene i dati solo in memoria, senza salvarli su
  disco: se l'istanza si riavvia (succede di rado, per esempio per manutenzione, ma
  succede) il contatore del giorno riparte da zero;
- restano in memoria, e ripartono a ogni riavvio, la memoria delle conversazioni e il
  limite di richieste al minuto;
- la **protezione principale resta il limite di spesa impostato nella dashboard di
  OpenAI** (Settings → Limits): il tetto dell'app riduce i consumi, quello di OpenAI li
  blocca davvero.

Prova in locale con gli stessi limiti del piano gratuito (512 MB, 0,1 CPU):

```powershell
docker build -t spesaviva-copilot .
docker run --rm --memory=512m --cpus=0.1 -p 10000:10000 --env-file .env spesaviva-copilot
```

Con 0,1 CPU l'avvio è lento: in una prova circa 1 minuto e mezzo (ChromaDB 15 s,
indicizzazione 8 s, data agent 47 s, back end 9 s), di più al primo avvio di Docker. In
produzione `avvia.mjs` aspetta fino a 5 minuti per ogni servizio (in locale 2) prima di
considerarlo fermo. In produzione il back end parte per primo e apre subito la porta pubblica
(in una prova con 0,1 CPU dopo 6 s, tutto pronto dopo 93 s): Render cerca la porta aperta solo
per un tempo limitato, e così un errore nell'avvio degli altri servizi compare nel log invece di
un generico "No open ports detected". Finché ChromaDB e data agent non sono pronti,
`/api/health` risponde 503 e Render non manda traffico. Se il log mostra "Indicizzazione non
riuscita (… 401 …)", la chiave `OPENAI_API_KEY` impostata su Render non è valida o è scaduta:
il manuale si reindicizza a ogni avvio e senza una chiave valida il servizio non parte. Con il comando sopra, al primo avvio il manuale si indicizza (una
chiamata di embedding). Avvio e memoria del contenitore prima e dopo DuckDB, misurati con
`data_agent/benchmark/misura_docker.py` (senza chiamate a OpenAI), sono in
[docs/benchmark.md](docs/benchmark.md#docker-con-i-limiti-del-piano-gratuito-di-render).

## Test

Senza chiamate a OpenAI:

```powershell
cd data_agent; ..\.venv\Scripts\python.exe -m pytest   # pulizia, validazione, date degli scenari, briefing, soglie, confronto, grafici, sicurezza, riferimenti degli strumenti fissi, database DuckDB, strumento che esegue il codice del pandas agent, processo separato per il codice
cd backend;    npm test                                  # log, tetto di token, cache, scenari della demo e valutazioni (con un finto OpenAI)
cd frontend;   npm run build; npm run lint
```

I test che girano solo su Linux (limiti di memoria, CPU e file, protezione della memoria del
data agent) e la prova di isolamento con l'app completa si eseguono in Docker, nell'immagine di
produzione con 512 MB e 0,1 CPU (Docker acceso, circa 20 minuti, nessuna chiamata a OpenAI):

```powershell
.\.venv\Scripts\python.exe data_agent\tests\docker\prova_in_docker.py
```

Con chiamate reali a OpenAI (a pagamento, da eseguire solo quando serve):
`backend/test_orchestratore.js` (domande end-to-end, con tetto di chiamate) e
`backend/rag/test_ricerca.js` (ricerca nel manuale con le domande di
`test/domande_test.md`).

## Documentazione

- `docs/mappa_del_codice.md` – a cosa serve ogni file e il percorso di una richiesta
- `docs/diario_di_bordo.md` – problemi incontrati, decisioni e motivi
- `docs/revisione.md` – revisione di sicurezza e correzioni
- `docs/log.md` – impostazioni dei log (`LOG_LEVEL`, `LOG_FORMAT`), campi, messaggi, come seguire una richiesta
- `docs/benchmark.md` – endpoint veri `/briefing`, `/soglie` e `/confronto` prima e dopo DuckDB
  con dataset fino a 100 volte quello attuale, prova in Docker con i limiti di Render (avvio, picco
  di memoria, dimensione dell'immagine), tempi e memoria delle singole operazioni e il confronto
  diretto tra pandas, DuckDB e SQLite fatto per decidere (si rigenera con
  `.\.venv\Scripts\python.exe data_agent\benchmark\benchmark.py`, senza chiamate a OpenAI; servono
  psutil, in `requirements-dev.txt`, e git. La prova in Docker si rifà a parte con
  `.\.venv\Scripts\python.exe data_agent\benchmark\misura_docker.py`, con Docker acceso, prima del
  benchmark che ne riporta i risultati)
- `test/domande_test.md` – le 20 domande di test e i risultati
- `test/esperimento_modelli.md` – confronto tra gpt-4.1-mini e gpt-4.1
- `backend/riepilogo_feedback.js` – riepilogo delle valutazioni con i pollici, per strumento

## Sviluppi futuri

- Interfaccia SQL in sola lettura se l'agente interrogasse DuckDB direttamente: connessione
  read-only, solo SELECT, tempo massimo per query, limite sulle righe e sulla dimensione del
  risultato.
- Solo su un'istanza con più memoria di quella gratuita di Render: un processo per il codice
  pronto in anticipo (sostituito dopo ogni analisi), che toglie l'attesa dell'import di pandas
  (oggi circa +3,7 s ad analisi con 0,1 CPU), e `ANALISI_IN_CONTEMPORANEA` maggiore di 1.
- Far girare anche back end e ChromaDB con utenti non privilegiati (oggi, con `avvia.mjs`,
  girano come root; vedi
  [Protezione dei dati dal codice scritto dall'agente](#protezione-dei-dati-dal-codice-scritto-dallagente)).
- Somme del confronto tra negozi in SQL (più veloce a 100×, ma con possibili differenze
  all'ultimo centesimo): oggi DuckDB seleziona le righe e le somme restano in pandas, per avere
  risposte identiche a prima (vedi [docs/benchmark.md](docs/benchmark.md)).
