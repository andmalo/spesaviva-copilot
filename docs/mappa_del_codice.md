# Mappa del codice

Guida allo studio del progetto: a cosa serve ogni file, le funzioni principali e
il percorso di una richiesta dalla chat alla risposta.

## Architettura in breve

```
Browser (React, porta 5173)
   │  /api/...  (proxy di Vite)
   ▼
Orchestratore Node.js (backend/, porta 3001, solo 127.0.0.1)
   │  LLM con function calling (OpenAI) + regole fisse nel codice
   ├──► ChromaDB (porta 8000): ricerca nel manuale operativo (RAG)
   └──► Data agent FastAPI (data_agent/, porta 8001, solo 127.0.0.1)
          ├─ /analizza  → pandas agent di LangChain (LLM)
          └─ /briefing, /soglie, /confronto → solo pandas, nessun LLM
```

Principio seguito in tutto il progetto: **l'LLM decide cosa fare e scrive il
testo; il codice esegue i passaggi che devono essere sempre uguali** (soglie,
calcoli, grafici, fonti, sicurezza).

---

## Radice

### `avvia.mjs`
Installazione (`npm run setup`) e avvio di tutti i servizi (`npm start`) con un
solo comando, su Windows, macOS e Linux. Avvia i servizi in ordine, aspetta che
ognuno sia pronto e con Ctrl+C li ferma tutti.
- `setup()`, `start()`: i due comandi.
- `produzione()`: avvio nel contenitore (Render). Il back end parte per primo e apre subito la porta
  pubblica (Render la cerca solo per un tempo limitato), poi ChromaDB, l'eventuale indicizzazione e il
  data agent; fino ad allora `/api/health` risponde 503.
- `avvia()`, `fermaTutti()`: processi figli con prefisso nel log e arresto dell'albero dei processi.
- `attendiPronto()`, `controllaPorteLibere()`, `leggiConfigurazione()` (controlla il `.env` senza stampare la chiave).

### `package.json`, `requirements.txt`, `requirements-dev.txt`, `.env.example`
Script `setup` e `start`; dipendenze Python di produzione con versioni fissate
(pandas 3.0.5 per Smart App Control), le sole installate nell'immagine Docker;
dipendenze di sviluppo (pytest, Jupyter), installate in locale da `npm run setup`;
modello del `.env` (porte, modelli, limiti).

### `.gitattributes`
Segna il notebook come documentazione, così GitHub non lo conta nelle
statistiche dei linguaggi.

---

## backend/ – Orchestratore (Node.js + Express)

### `server.js`
Solo l'avvio: `controllaConfigurazione()`, creazione dell'app (`app.js`),
pulizia periodica delle sessioni e `listen`.

### `app.js`
L'applicazione Express: CORS, JSON (max 20 kB), rotte di `routes/`, front end
compilato in produzione, gestore degli errori. `creaApp()`.

### `config.js`
Variabili d'ambiente (`.env`) e costanti: porte, modalità produzione, limiti
(messaggio, memoria, iterazioni, token, sessioni), lingue, modello.
- `controllaConfigurazione()`: senza `OPENAI_API_KEY` o `ORCHESTRATOR_MODEL` il server non parte.

### `errori.js`
- `ErroreUtente` (messaggio fisso in italiano + codice per il front end), `RichiestaAnnullata`.
- `erroreOpenAI()`: errori di OpenAI tradotti in messaggi fissi (mai il testo originale).
- `gestoreErrori()`: gestore centralizzato di Express.

### `sessioni.js`
Memoria delle conversazioni (max 100, scadenza 1 ora, valida solo per lo stesso scenario).
- `leggiSessione()`, `salvaSessione()`, `pulisciSessioni()`, `controllaSessione()`.

### `limiti.js`
- `limiteFrequenza`: rate limit condiviso da chat, azioni e valutazioni.
- `tokenUsatiOggi()`, `aggiungiTokenOggi()`, `controllaTettoGiornaliero()` (asincrone): tetto di token
  del giorno di Roma (`giornoRoma()`), su un archivio che sopravvive ai riavvii; se l'archivio non
  risponde, 503 `limite_spesa_non_verificabile`. I token non salvati restano in sospeso e si salvano dopo.
- `creaArchivioRedis()` (con `REDIS_URL`: `INCRBY` su `token:AAAA-MM-GG`, scadenza 48 ore, timeout 2 s)
  e `creaArchivioFile()` (senza: `backend/contatore_token.json`), con la stessa interfaccia
  `leggi()` / `aggiungi()`; `creaContatoreToken()` lavora su una delle due.
- `prenotaChiamate()`, `chiamateOpenAITotali()`: tetto facoltativo di chiamate OpenAI (`MAX_CHIAMATE_OPENAI`).

### `orchestratore.js`
Il ciclo di function calling con l'LLM.
- `rispondi()`: al massimo 6 chiamate al modello, uno strumento alla volta.
- `creaCompletamento()`: una chiamata a OpenAI con i controlli (annullamento, tetto giornaliero di token, tetto di chiamate) e gli errori tradotti in messaggi fissi.
- `chiamaModello()`: una chiamata senza strumenti, per le azioni dirette.
- `eseguiStrumento()`: valida gli argomenti scelti dal modello, prenota le chiamate, esegue lo strumento e raccoglie fonti, grafici, calcoli.
- `completaRisposta()`: regole fisse sul testo finale (fonti dichiarate, bozza, niente domanda finale, fonte ufficiale in inglese).
- `promptSistema()`, `componiMessaggi()`: prompt per scenario (statico, per la cache di OpenAI) + memoria + lingua.
- `dateDelloScenario()`: date dello scenario dal data agent; se non arrivano, errore 503 `data_agent_non_raggiungibile`.

### `routes/`
- `comune.js`: `gestisciRichiesta()`, la struttura comune di chat e azioni (annullamento con
  AbortController, validazione, tetto giornaliero, memoria della sessione, id per i pollici, log);
  `leggiLingua()`, `leggiScenario()`.
- `chat.js`: `POST /api/chat` (validazione del messaggio, cache delle risposte con `GET /versione` del data agent, poi `rispondi()`).
- `azioni.js`: `POST /api/azioni/:azione` (briefing, soglie, report con `azioni.js`).
- `feedback.js`: `POST /api/feedback`.
- `servizi.js`: `GET /api/grafici/:nome`, `GET /api/scenari`, `GET /api/health`.

### `strumenti.js`
Gli strumenti che l'LLM può chiamare. Ognuno restituisce `testoPerLLM` (l'unica
cosa che torna al modello) e campi per il front end.
- `cerca_procedure()`: ricerca nel manuale (k=3, distanza ≤ 0,40).
- `analizza_dati()`: domanda libera al data agent; con `codice_fermato` (codice dell'agente fermato da un limite) la risposta non va in cache, come quelle bloccate dal filtro, e in fondo c'è la nota fissa per l'utente.
- `prepara_briefing()`, `controlla_soglie()`, `confronta_negozi()`: calcoli deterministici del data agent.
- `chiediAlDataAgent()`: chiamata HTTP comune, con timeout ed errori senza dettagli sensibili.
- `testoBriefing()`: trasforma il briefing in testo compatto con gli esiti già decisi.

### `azioni.js`
Le azioni dirette dei pulsanti (briefing, controllo soglie, report per l'Area
Manager): gli strumenti li chiama il codice in ordine fisso, l'LLM scrive solo il testo.
- `creaAzioni()` → `briefing()`, `soglie()`, `report()`, `eseguiAzione()`.
- `superamenti()`: elenco delle soglie superate, costruito dal codice per il report.
- `periodoLeggibile()`: formatta i periodi; le date (ieri, ultima settimana completa) arrivano dal data agent.

### `testo_risposte.js`
Regole fisse applicate al testo dell'LLM.
- `separaFonti()` (blocco `[FONTI]`), `separaBozza()` (blocco `[BOZZA]`).
- `togliDomandaFinale()`: toglie le frasi finali che offrono altro.
- `aggiungiFonteUfficiale()`: in inglese aggiunge la fonte (manuale in italiano).
- `aggiungiNotaCodiceFermato()`: se il data agent ha fermato il codice di un'analisi per un limite, nota fissa
  in fondo alla risposta nella lingua della conversazione (`NOTA_CODICE_FERMATO`, IT/EN); la chiama
  `completaRisposta()` in `orchestratore.js`.

### `scenari.js` + `scenari.json`
I tre scenari della demo ammessi (data di "oggi" e negozio), letti anche dal data agent
e dal front end. Il browser invia solo l'id.
- `trovaScenario()`. Nessun calcolo di date: lo fa il data agent.

### `cache.js`
Cache delle risposte della chat, in memoria: LRU con `CACHE_MAX_VOCI` voci e scadenza `CACHE_TTL_MINUTI`.
Solo domande identiche dopo la normalizzazione, mai "simili" per significato.
- `normalizzaDomanda()`, `chiaveCache()` (hash di domanda, scenario, lingua, versione dei dati, modelli, prompt).
- `creaCache()` → `leggi()`, `salva()`: copie in entrata e in uscita.
- Cosa non si salva lo decide `orchestratore.motivoNonInCache()` (errori, filtro, numeri senza strumenti).

### `log.js`
Log strutturato (pino), livello e formato da `LOG_LEVEL` e `LOG_FORMAT` (impostazioni, campi e
messaggi documentati in `docs/log.md`).
- `logger`, `creaLogger()`: ogni riga passa da `oscura()` (filtro dei segreti: "sk-..." e valori
  delle variabili riservate) e poi è scritta in JSON o in formato leggibile.
- `archivioContesto`, `contesto()`: contesto della richiesta (AsyncLocalStorage) con requestId,
  rotta, scenario, strumenti, token e cache; il requestId entra in ogni riga.
- `intestazioniRichiesta()`: `X-Request-Id` per le chiamate al data agent.
- `aggiungiTokenRichiesta()`, `taglia()` (le prime 200 battute, solo al livello debug).
- La riga `richiesta completata` la scrive `registraRichiesta()` in `app.js` quando la risposta si chiude.

### `date_scenario.js`
Chiede al data agent (`GET /scenari/{id}/date`) le date di riferimento dello
scenario e le tiene in memoria (sono fisse); se il data agent non risponde non
salva nulla e alla richiesta successiva riprova.
- `dateScenario()`, `DateNonDisponibili`.

### `feedback.js` + `riepilogo_feedback.js`
Valutazione delle risposte con i pollici. Il server ricorda ogni risposta con un
id: domanda, strumenti e risposta salvati vengono dal server, non dal browser.
- `creaFeedback()` → `ricordaRisposta()`, `registraVoto()` (validazione, max 5 voti per risposta, una riga in `feedback.jsonl`).
- `riepilogo_feedback.js`: voti positivi e negativi per strumento (conta l'ultimo voto di ogni risposta).

### `prompts/sistema.txt`, `prompts/strumenti.json`
Prompt di sistema dell'orchestratore e definizioni degli strumenti per il
function calling. Calibrati con i test: non si modificano senza ripetere i test.

### `rag/`
- `config.js`: client ChromaDB e funzione di embedding (text-embedding-3-small).
- `indicizza.js`: divide il manuale in un chunk per sezione `##` e lo indicizza (`dividiInChunk()`, `main()`).
- `cerca.js`: `cercaProcedure()` (ricerca per somiglianza) e `sezioniPerTitolo()` (recupero per titolo, usato dal report).

### Test del back end
- `test_scenari.js`: briefing, soglie e confronto per ogni scenario; scenari non validi rifiutati (nessuna chiamata a OpenAI).
- `test_log.js`: formato dei log, requestId dal contesto, livello, filtro dei segreti, domanda troncata.
- `test_limiti.js`: contatore dei token dopo un riavvio (file e finto Redis), mezzanotte di Roma, Redis che non risponde, server con Redis irraggiungibile.
- `test_cache.js`: normalizzazione, scadenza ed espulsione LRU; con il server vero, finto OpenAI e finto data agent: risposta dalla cache senza chiamate, scenario o dati diversi, conversazione già iniziata, risposte non salvate, tetto raggiunto, `cache: true` nel log.
- `test_feedback.js`: valutazioni con il server vero, un finto OpenAI e un finto data agent locali (anche date in memoria, errore 503 se non arrivano, righe di log JSON con requestId uguale a quello ricevuto dal data agent).
- `test_orchestratore.js`, `rag/test_ricerca.js`: con chiamate reali, da usare solo quando serve.

---

## data_agent/ – Servizio Python (FastAPI)

### `app.py`
Servizio FastAPI: configurazione sicura, copia dei dati per ogni richiesta,
pandas agent e endpoint.
- Endpoint: `/analizza`, `/briefing`, `/soglie`, `/confronto`, `/scenari/{id}/date`, `/versione` (impronta dei dati, modello, hash del prompt: per la cache del back end), `/health`, `/charts` (grafici).
- `esegui_analisi()`: crea il pandas agent (max 5 passi, timeout, nessun retry), filtra la risposta, estrae codice e grafico. Il codice dell'agente gira nel processo separato di un `Esecutore`, avviato prima della prima chiamata al modello; restituisce anche il limite scattato, che `/analizza` segnala con `codice_fermato`.
- `StrumentoCodiceIsolato`: lo strumento `python_repl_ast` con la stessa definizione (nome, descrizione, parametri), ma `_run` manda il codice all'`Esecutore`; prende il posto di quello di LangChain in `agente.tools`.
- `/analizza`: un'analisi alla volta (`POSTI_ANALISI`, `ANALISI_IN_CONTEMPORANEA`), le altre in coda fino a `ATTESA_MAX_ANALISI_S`, poi 503 `MESSAGGIO_OCCUPATO`; nella risposta `codice_fermato` (il back end non la salva in cache).
- `memoria_non_ispezionabile()`: `PR_SET_DUMPABLE` a 0 all'avvio (Linux), così memoria e variabili del data agent non sono leggibili dal processo separato; restituisce "attivo" o "non attivo: motivo" e non fa mai cadere il servizio.
- `registra_limiti()`: riga di log all'avvio con ogni limite "attivo" o "non attivo: motivo" (verificati con `verifica_limiti()`), warning se qualcosa non è attivo.
- `nuova_copia_dati()`: copia nuova da bytes con controllo sha256, tagliata a "ieri" dello scenario; solo per il pandas agent (`/analizza`): gli strumenti fissi leggono da DuckDB.
- `contiene_dati_riservati()`, `codice_eseguito()`: filtro dei segreti e codice per "Come l'ho calcolato".
- La chiave OpenAI non va mai in `os.environ` (letta con `dotenv_values`).

### `registro.py`
Log strutturato del data agent (modulo `logging`), livello e formato da `LOG_LEVEL` e `LOG_FORMAT`;
nessuna `print`. Anche i log di uvicorn passano da qui.
- `FormatoJson`, `FormatoLeggibile`: ogni riga passa da `oscura()`, con gli stessi valori riservati del filtro sulle risposte.
- `ID_RICHIESTA`: requestId della richiesta in corso, letto da `X-Request-Id` (solo UUID) dal middleware
  `registra_richiesta()` di `app.py`, che scrive anche la riga `richiesta completata`.
- `annota()`: aggiunge scenario e token alla riga di fine richiesta; `taglia()`, `configura_log()`.

### `date_scenario.py`
L'unico punto in cui si calcolano le date di riferimento di uno scenario: ieri
(oggi − 1), inizio settimana (ieri − 6: "questa settimana" sono gli ultimi 7
giorni), mese corrente (il mese di ieri, completo se ieri è l'ultimo giorno),
ultima settimana completa (lunedì–domenica entro ieri), anche per esteso.
- `date_riferimento()` (restituita da `GET /scenari/{id}/date`), `date_scenario()`, `descrivi_mese()`, `data_estesa()`.

### `briefing.py`
Tutti i calcoli deterministici, solo pandas: soglie del manuale, briefing,
riconoscimenti, eccedenze, confronto tra negozi e le regole mostrate all'utente.
- `SOGLIE`: le soglie copiate dal manuale operativo.
- `prepara_briefing()`: KPI di ieri, anomalie, stato dei controlli, riconoscimenti, grafico. Riceve solo il database: tutte le righe (serie, eccedenze, totali mensili) da DuckDB fino a ieri; calcoli e regole in pandas.
- `controlla_soglie()`, `testo_soglie()`, `soglie_superate()`: controlli su un periodo qualsiasi. La serie giorno per giorno (`_serie_giornaliera()`, usata anche dal briefing) la seleziona DuckDB fino a ieri; giorni consecutivi, episodi e settimane restano in pandas.
- `controlla_miglioramenti()`: riconoscimenti (−10% rispetto allo stesso mese dell'anno prima, 2 mesi di fila); righe del negozio da DuckDB, totali per mese in pandas (`_totali_mensili()`).
- `confronta_negozi()`, `testo_confronto()`: tassi di scarto confrontati tra negozi (solo rapporti). Le righe del periodo le seleziona DuckDB (`Database.righe()`, fino a ieri); somme, rapporti e arrotondamenti restano in pandas.
- `kpi_periodo()`, `eccedenze_donate()` (righe da DuckDB, somme in pandas), `REGOLE_BRIEFING` / `REGOLE_SOGLIE` / `REGOLE_CONFRONTO`.

### `grafici.py`
Grafici disegnati dal codice: l'agente scrive solo una "spec" JSON in fondo
alla risposta.
- `estrai_blocco_grafico()`, `leggi_spec()` (JSON, poi `ast.literal_eval`, mai `eval`).
- `valida_spec()`: unità ammesse, valori finiti, max 12 barre.
- `disegna_grafico()`: barre orizzontali, sempre lo stesso stile, un grafico alla volta (lock).

### `esecutore.py` e `processo_codice.py`
Esecuzione del codice scritto dal pandas agent in un processo separato (lo usa `esegui_analisi()`
in `app.py`). Un `Esecutore` per analisi: il processo parte subito in background
(`python -I -B processo_codice.py`), in una cartella temporanea vuota e con un ambiente svuotato, riceve
la copia dei dati e conserva le variabili tra un passo e l'altro.
- `Esecutore.esegui()`: manda il codice e restituisce il testo per l'agente, come lo strumento originale;
  timeout per esecuzione e totale, output oltre `max_caratteri` tagliato con una nota in fondo.
- `Limiti.da_env()`: `ESECUTORE_TIMEOUT_S`, `ESECUTORE_TIMEOUT_TOTALE_S`, `ESECUTORE_CPU_S`,
  `ESECUTORE_MEMORIA_MB`, `ESECUTORE_MAX_CARATTERI`.
- `verifica_limiti()`: all'avvio prova i limiti in un processo come quelli delle analisi (`--verifica`, senza
  dati né pandas); `Limiti.descrizione()` li scrive limite per limite; `Esecutore.limiti_attivi`: lo stato
  riferito da ogni processo quando è pronto.
- `chiudi()` (anche con `with` e, se nessuno lo chiama, quando l'oggetto viene eliminato): chiude il processo,
  con i processi che ha avviato, e cancella la cartella.
- `processo_codice.py`: limiti del modulo `resource` (solo Linux: memoria virtuale, CPU, nessuna scrittura
  di file) e `PR_SET_DUMPABLE`, ognuno da solo in `applica_limiti()`: uno che il sistema non permette non
  ferma il processo; `esegui()` copiata da `PythonAstREPLTool._run` e `in_testo()` da LangChain, così l'agente riceve
  lo stesso testo. Verso il data agent solo JSON, mai pickle.

### `database.py`
Database DuckDB in memoria per gli strumenti fissi (briefing, soglie, confronto); il pandas agent
resta su pandas. La tabella `dati` si crea all'avvio (`carica_dati_puliti()` in `app.py`) dal DataFrame
già validato e pulito, più la colonna `riga` con la posizione originale delle righe.
- `Database.righe()`: righe con `data <= ieri`, facoltativamente di un negozio e di un periodo; stesso
  ordine, indice e tipi del DataFrame filtrato in pandas (così le somme fatte poi restano identiche).
- `Database.interroga()`: l'unica funzione che esegue SQL. Aggiunge sempre il filtro `data <= ?` (vista
  `visibili`), rifiuta le query che leggono la tabella `dati`, solo parametri `?`, un cursore nuovo per
  ogni chiamata (gli endpoint girano in thread diversi).
- `Database.integra()`: impronta della tabella (righe + somma degli hash). In `app.py`,
  `controlla_database_dopo_analisi()` la ricontrolla alla fine di ogni `/analizza` (anche se finisce con
  un errore): se non torna ricarica dal CSV, scrive un warning e la risposta dell'analisi viene scartata.
  Gli strumenti fissi usano `database()`, senza controllo (limiti nel README).

### `pulizia_grafici.py`
Pulizia dei PNG più vecchi di 24 ore in `charts/`: un giro all'avvio e poi uno ogni
`PULIZIA_GRAFICI_MINUTI` (predefinito 60), con un task asyncio avviato e fermato nel
ciclo di vita di FastAPI (`ciclo_di_vita()` in `app.py`).
- `pulisci_grafici_vecchi()`: un giro; ogni errore di cancellazione nel log con file e motivo, senza fermarsi;
  a fine giro una riga con controllati, cancellati, errori.
- `ciclo_pulizia()`, `avvia_pulizia()`, `ferma_pulizia()` (alla chiusura aspetta che il task sia finito), `intervallo_da_env()`.

### `pulizia.py`
Pulizia del CSV in memoria (il file non si modifica): date in tre formati, nomi
dei negozi, duplicati, valori impossibili e anomali, colonna `settimana`.
- `pulisci_dati()`, `riepilogo_pulizia()`.

### `validazione.py`
Validazione del CSV in due momenti, intorno alla pulizia: lo sporco previsto
passa, ciò che la pulizia non può sistemare ferma il caricamento.
- `controlla_struttura()`: prima della pulizia; colonne attese tutte presenti
  (quelle in più solo nel log), almeno una riga, colonne numeriche di tipo numerico.
- `controlla_valori()`: dopo la pulizia; date dal 2020 a oggi, date illeggibili
  sotto l'1%, negozi solo NEG01–NEG06, nessun duplicato data + negozio,
  vendite, scarti e ore non negativi.
- `carica_e_valida()`: lettura, controlli e pulizia in un'unica funzione (la usa `app.py`).
- `DatasetNonValido`: l'eccezione, con un messaggio in italiano (controllo, righe, esempio).

### `prompt_data_agent.txt`, `tests/`
Prompt del pandas agent (calibrato con i test); test pytest (pulizia, validazione, log,
date degli scenari, briefing, soglie, confronto, grafici, sicurezza; `test_riferimenti.py`: risultati di briefing, soglie e confronto confrontati con i riferimenti salvati in `tests/riferimenti/`, numeri con tolleranza 1e-9 e testi identici; `test_database.py`: tabella DuckDB uguale al DataFrame, filtro su ieri, parametri, thread, impronta; `test_strumento_codice.py`: testo che il pandas agent riceve dallo strumento che esegue il codice, per frammenti tipici, confrontato con `tests/riferimenti/strumento_codice.json` (passando da `esegui_analisi` con un modello finto), e `tests/riferimenti/richieste_al_modello.json` (richieste HTTP al modello, prompt e definizione dello strumento compresi), test di sicurezza su cosa il codice dell'agente non deve poter fare e test di `/analizza` con codice fermato e coda; `test_esecutore.py`: il processo separato da solo; `openai_finto.py`: finto OpenAI HTTP, anche in streaming, raggiunto con `OPENAI_BASE_URL`; `docker/prova_in_docker.py`: i test solo Linux e la prova di isolamento con l'app completa, nell'immagine di produzione con 512 MB e 0,1 CPU). Il notebook della fase di prototipazione
è in `notebooks/prototipo_data_agent.ipynb`, nella radice del repository.

### `benchmark/benchmark.py`
Benchmark della parte dati (nessuna chiamata a OpenAI): dataset 1×, 10×, 50×, 100× ottenuti
duplicando il CSV con negozi nuovi e le stesse date. Tre parti: gli endpoint veri `/briefing`,
`/soglie` e `/confronto` "prima" (commit `76b4acf`, tutto su pandas, preso con un `git worktree`
temporaneo) e "dopo" (codice attuale, DuckDB), con controllo che le risposte coincidano; tempo
(mediana di 5 ripetizioni) e picco di memoria (tracemalloc) delle operazioni del codice attuale
(caricamento e pulizia, validazione, creazione della tabella DuckDB, copia per il pandas agent,
briefing, soglie, confronto, tasso di scarto mensile); il confronto diretto tra pandas, DuckDB e
SQLite. Riporta anche la prova in Docker (`risultati_docker.json`). Scrive `docs/benchmark.md`,
`docs/benchmark.png`, `docs/benchmark_endpoint.png` e `docs/benchmark_motori.png`.
- `processo_endpoint.py`: una versione del data agent (cartella indicata) su una dimensione, in un
  processo nuovo: carica i dati come all'avvio e chiama i tre endpoint con il TestClient; stampa tempi
  e un'impronta delle risposte.
- `misura_docker.py`: costruisce le immagini "prima" e "dopo" e le avvia a rotazione con 512 MB e
  0,1 CPU: tempo fino a `/api/health` ok, `memory.peak` del contenitore dopo l'avvio e dopo alcune
  richieste agli strumenti fissi, dimensione dell'immagine. ChromaDB già indicizzato montato nel
  contenitore e chiave finta: nessuna chiamata a OpenAI. Scrive `risultati_docker.json`.
- `misura_analisi.py` e `processo_analisi.py`: `/analizza` prima (commit `d5f6fd0`, codice dell'agente nel
  processo del data agent) e dopo (processo separato), con il finto OpenAI che risponde subito o dopo 2 s;
  sul PC (un processo per versione, a rotazione) e in Docker con 512 MB e 0,1 CPU, con il picco di memoria
  del contenitore. Si ferma se il PC è a batteria. Scrive `risultati_analisi.json`, riportato da benchmark.py.
- `piena_velocita.py`: `disattiva_ecoqos()` chiede a Windows di non rallentare il processo (EcoQoS, che
  sposta i processi lunghi sui core lenti); la chiamano benchmark.py e i processi figli.
- `query_motori.py`: le stesse query in pandas (copia per richiesta, come `app.py` prima di DuckDB e oggi
  per il pandas agent), DuckDB e SQLite, uno al posto dell'altro
  (righe di un negozio in un periodo, confronto tra negozi, tasso di scarto mensile);
  `scrivi_database()` scrive i file dei due database; `impronta()` controlla che i risultati coincidano.
- `processo_motore.py`: un motore su una dimensione in un processo nuovo, con le stesse librerie del data
  agent: memoria complessiva (RSS dopo gli import, dopo l'avvio, picco) e tempi delle query.

---

## frontend/ – Interfaccia (React + Vite)

- `App.jsx`: stato della chat, lingua e scenario; `richiedi()` invia al back end con timeout e annullamento; `inviaValutazione()`.
- `i18n.js`: tutti i testi in italiano e in inglese, `useTesti()`, formattazione di date e numeri.
- `config.js`: costanti (lunghezza massima, timeout, azioni, scenari da `backend/scenari.json`).
- `components/`:
  - `Sidebar.jsx` (negozio, azioni, domande rapide), `ChatWindow.jsx` (intestazione, scenario, lingua, messaggi), `Composer.jsx` (campo di testo);
  - `Message.jsx` (una risposta: markdown senza link né immagini esterne, badge, grafici, sezioni);
  - `ToolBadges.jsx`, `Eccedenze.jsx`, `Riconoscimenti.jsx`, `ReportMail.jsx`, `ComeCalcolato.jsx`, `Valutazione.jsx`, `TypingIndicator.jsx`.
- `appunti.js`: copia negli appunti (pulsanti Copia).
- `vite.config.js`: proxy `/api` verso il back end; accesso al solo file `scenari.json` fuori da `frontend/`.

## data/

- `genera_dataset.py`: genera `dati_negozi.csv` (seed fisso) con stagionalità, anomalie di business da scoprire (ondata di caldo, fornitore in crisi, negozio sprecone, settimana influenzale, miglioramento della panetteria) e errori da pulire.
- `documenti/manuale_operativo.md`, `documenti/scheda_negozio_NEG01.md`: le fonti del RAG.

---

## Percorso di una richiesta

### 1. Briefing del mattino (pulsante)

1. `Sidebar.jsx` → `App.eseguiAzione("briefing")` → `POST /api/azioni/briefing` con sessione, lingua e id dello scenario.
2. `routes/azioni.js` con `routes/comune.gestisciRichiesta()`: limite di frequenza, validazione di scenario e sessione, tetto giornaliero → `azioni.eseguiAzione()`.
3. `azioni.briefing()`: date dello scenario dal data agent (`GET /scenari/{id}/date`, chieste una volta e tenute in memoria) → `strumenti.prepara_briefing()` → `POST /briefing` del data agent.
4. `app.briefing()` → `briefing.prepara_briefing()` su una copia dei dati fino a ieri: KPI, `controlla_soglie()` sulle serie che arrivano a ieri, anomalie, `_stato_controlli()`, riconoscimenti, eccedenze, grafico. Nessun LLM.
5. Per ogni anomalia `cerca_procedure()` con la sua `domanda_procedura` (ChromaDB).
6. **Una sola** chiamata al modello (`chiamaModello()`) con dati e procedure già pronti: scrive il testo.
7. Regole fisse: fonti dichiarate, bozza del riconoscimento, niente domanda finale, fonte ufficiale in inglese.
8. Il server salva la memoria della sessione, assegna l'`id_messaggio` per i pollici e risponde; `Message.jsx` mostra testo, eccedenze, riconoscimenti, grafico, sezioni e "Come l'ho calcolato".

### 2. Domanda sui dati ("Quale reparto ha più scarti in rapporto alle vendite questo mese?")

1. `Composer.jsx` → `App.invia()` → `POST /api/chat`.
2. `routes/chat.js` → `orchestratore.rispondi()`: il modello riceve prompt (con le date dello scenario dal data agent), memoria e domanda e sceglie `analizza_dati` con una domanda completa e autonoma.
3. `eseguiStrumento()` prenota 5 chiamate (caso peggiore) → `strumenti.analizza_dati()` → `POST /analizza`.
4. `app.esegui_analisi()`: copia dei dati fino a ieri, prompt con data e negozio dello scenario, pandas agent (codice Python eseguito sui dati, max 5 passi).
5. Filtro dei segreti sulla risposta; il codice eseguito va in "Come l'ho calcolato"; il blocco JSON del grafico viene validato e disegnato dal codice.
6. Il testo torna al modello, che scrive la risposta finale. Se avesse dato numeri senza strumenti, il codice l'avrebbe scartata e obbligato a usarne uno.
7. Per i confronti tra negozi il modello usa invece `confronta_negozi` (calcolo fisso con pandas).

### 3. Domanda sul manuale ("Cosa faccio se una consegna di freschi arriva fuori temperatura?")

1. `POST /api/chat` → `rispondi()`: il modello sceglie `cerca_procedure` (domanda sempre in italiano, perché il manuale è in italiano).
2. `strumenti.cerca_procedure()` → `rag/cerca.cercaProcedure()`: embedding della domanda e ricerca in ChromaDB; si tengono le sezioni con distanza ≤ 0,40.
3. Il modello riceve i testi delle sezioni e l'istruzione di elencare quelle usate tra `[FONTI]` e `[/FONTI]`.
4. `completaRisposta()`: si mostrano solo le sezioni dichiarate **e** davvero trovate (il modello non può inventarne); in inglese il codice aggiunge la fonte ufficiale.

---

## Domande che un docente potrebbe fare

1. Perché alcune funzioni (briefing, soglie, confronto tra negozi) sono calcolate solo con pandas e non dal pandas agent?
2. Come impedisce il data agent che il codice generato dall'LLM legga la chiave OpenAI o alteri i dati delle richieste successive?
3. Che cosa succede se il modello risponde con dei numeri senza aver chiamato nessuno strumento?
4. Perché il front end invia solo l'id dello scenario e non la data e il negozio?
5. Come si evita che le sezioni del manuale mostrate all'utente siano inventate dal modello?
6. Quali limiti di costo e di frequenza ci sono, dove sono applicati e che cosa non coprono?
7. Perché i grafici non li disegna direttamente l'agente, e perché `ast.literal_eval` invece di `eval`?
8. Come funziona il ciclo di function calling e perché `parallel_tool_calls` è disattivato?
9. Come avete misurato la qualità delle risposte e che cosa avete deciso dopo l'esperimento sui modelli?
10. Quali sono i limiti noti del sistema e come li affrontereste con più tempo?
