# Diario di bordo

## [data] – [problema]
- Cosa non funzionava:
- Causa:
- Soluzione:

## 2026-09-30 – Il pandas agent ricreava i dati a mano
- Cosa non funzionava: con un prompt minimo l'agente ha sbagliato
  tutte e 4 le domande di test. Invece di usare il DataFrame caricato,
  ha ricreato un df di 5 righe copiando l'anteprima del prompt.
- Causa: il prefisso personalizzato sostituiva le istruzioni di
  default della libreria, che spiegano che i dati sono nella
  variabile df. Mancavano anche il negozio dell'utente, la
  definizione dei periodi e dei KPI.
- Soluzione: da definire con il nuovo prompt del data agent.
- Nota: langchain-experimental è in dismissione (non più manutenuto); la versione 0.4.2 è stata fissata in requirements.txt.
- Il troncamento del codice era causato anche dal limite
  max_tokens=800: il codice scritto dall'agente fa parte della sua
  risposta e veniva tagliato a metà.
- Con gpt-4.1-mini le domande 1, 2 e 3 sono corrette.
- L'agente ha modificato df nonostante la regola di sola lettura
  nel prompt: la protezione andrà imposta nel codice, passando a
  ogni domanda una copia dei dati puliti.

## 2026-09-30 – RAG: indicizzazione e ricerca
- Risultato: 32 chunk (24 manuale, 8 scheda NEG01). Sulle 8 domande
  RAG la sezione giusta è 7 volte al primo posto e 1 volta al
  secondo, mai assente.
- Scelta di k=3: nella domanda sui ribassi tre sezioni hanno distanze
  quasi uguali (0,229-0,258); con k=1 la risposta sarebbe stata
  incompleta.
- Le sezioni pertinenti hanno distanza tra 0,23 e 0,33, quelle fuori
  tema quasi sempre oltre 0,40: possibile soglia per riconoscere le
  domande a cui il manuale non risponde.
- Il client JS di Chroma v3 richiede il pacchetto separato
  @chroma-core/openai per gli embedding OpenAI.

## 2026-10-03 – Orchestratore: primo test
- 5 domande su 5 con il comportamento corretto: RAG, dati, memoria
  della conversazione, domanda ibrida in sequenza (aumento scarti
  confermato: +2,53%), rifiuto delle domande fuori ambito.
- Errore trovato: orchestratore e data agent definivano "questa
  settimana" in modo diverso; risolto dando le stesse definizioni
  di tempo a entrambi.
- Soglia RAG mantenuta a 0,40: il tecnico frigo è stato incluso nella
  domanda 1 anche se non pertinente; abbassarla potrebbe escludere
  sezioni utili, da verificare.
- Smart App Control bloccava pandas 3.0.6: risolto con pandas
  3.0.5 e versioni fissate in requirements.txt.
- Costo del test: circa 16.000 token dell'orchestratore per 5 domande.

## 2026-10-17 – Briefing deterministico e grafici disegnati dal codice
- Problema: l'LLM ignorava le regole del prompt (falsi allarmi nel
  briefing, grafici con unità mescolate).
- Soluzione: i controlli fissi sono passati al codice. Il briefing
  controlla le soglie del manuale in pandas; per i grafici l'agente
  sceglie i dati e il codice li disegna e li valida.
- Risultato del briefing: da 28 a 4 secondi, da 7.650 a 3.124 token,
  nessun falso allarme; trovate le anomalie piantate (ondata di
  caldo di luglio 2025, fornitore in crisi di marzo 2026).
- Grafici: il primo tentativo con un file JSON scritto dall'agente è
  fallito perché il modello saltava il passaggio finale; la soluzione
  è un blocco JSON nella risposta, estratto, validato e disegnato dal
  codice. Lettura tollerante con ast.literal_eval (mai eval, per
  sicurezza).
- Limite noto: con gpt-4.1-mini alcune risposte escono senza grafico,
  soprattutto nei confronti tra due periodi. In quel caso la risposta
  testuale arriva comunque, senza errori. La frequenza verrà misurata
  nel test finale sulle 20 domande.
- Principio: l'LLM decide cosa fare e cosa mostrare, il codice
  esegue i passaggi che devono essere sempre uguali.

## 2026-10-23 – Limiti noti del data agent
- Domande 11 e 15: riformulando la domanda per analizza_dati,
  l'orchestratore perde la premessa o le parole chiave ("calate",
  "più"). Il data agent non può correggere una premessa che non vede.
  Errore identico con gpt-4.1-mini e con gpt-4.1.
- Domanda 14 (scarti rispetto agli altri negozi): gpt-4.1 la risolve
  3 volte su 3, a circa 4,7 volte il costo per domanda. Alternativa più
  economica: uno strumento deterministico di confronto tra negozi.
- Domanda 17 (scarti di ortofrutta e procedura): instabile con
  entrambi i modelli.
- Domanda 18: la sezione giusta del manuale ("Ritardi di consegna e
  prodotti a scaffale vuoto") era tra i risultati, quinta con distanza
  0,378, ma è stata tagliata dal limite k=3.
- Decisione: si resta su gpt-4.1-mini per contenere i costi.

## 2026-10-23 – Scenari, avvio unico, eccedenze, trasparenza e valutazioni
- Scenari della demo: tre casi pronti (giornata tranquilla, ondata di
  caldo, fornitore in crisi) in un solo file, backend/scenari.json,
  letto da back end, data agent e front end. Il browser invia solo
  l'id: date e negozi liberi vengono rifiutati (400). Motivo: mostrare
  le anomalie piantate nei dati senza modificare il .env, e senza
  aprire la porta a date o negozi inventati. Il data agent riceve lo
  scenario a ogni richiesta e lavora solo sui dati fino a "ieri".
- Avvio con un solo comando: npm run setup e npm start (avvia.mjs).
  Motivo: quattro terminali erano scomodi e facili da sbagliare. Il
  manuale si reindicizza solo se manca, per non pagare gli embedding
  a ogni setup. Ctrl+C ferma tutti i servizi.
- Eccedenze donate: kg di ieri e dell'ultima settimana completa nel
  briefing, e kg della settimana nel report. Solo chilogrammi, senza
  conversioni non verificabili. Valori controllati a mano nei test.
- "Come l'ho calcolato": il data agent restituisce il codice Python
  eseguito (troncato e filtrato dai segreti), gli strumenti
  deterministici le loro regole, scritte nel codice. Motivo: lo Store
  Manager può controllare da dove viene un numero. Il codice è solo
  testo, il front end non lo esegue mai.
- Valutazioni con i pollici: un voto per risposta in
  backend/feedback.jsonl (escluso da git). Domanda, strumenti e
  risposta li prende il server dalla sua memoria, non dal browser.
  node riepilogo_feedback.js conta i voti per strumento: serve a
  capire quali strumenti funzionano peggio con utenti veri.
- Verifica finale con chiamate reali (briefing negli scenari "caldo"
  e "fornitore"): entrambi corretti. Due limiti emersi:
  - per le consegne in ritardo la ricerca nel manuale non trova
    sezioni sotto la distanza 0,40, quindi il briefing dice che non ci
    sono procedure, anche se il manuale ne ha una;
  - nelle azioni dirette il tetto MAX_CHIAMATE_OPENAI non conta gli
    embedding della ricerca, quindi il contatore del server sottostima
    le chiamate.

## 2026-11-11 – Revisione dei docenti, parte 1: dipendenze e notebook
- Cosa non funzionava: requirements.txt mescolava produzione e
  sviluppo (jupyter, ipykernel, pytest), e il Dockerfile li toglieva
  con un grep: fragile, bastava aggiungere uno strumento per
  ritrovarlo nell'immagine.
- Soluzione: requirements.txt solo con le dipendenze di produzione,
  requirements-dev.txt con -r requirements.txt più gli strumenti di
  sviluppo. Il Dockerfile installa solo requirements.txt, npm run
  setup installa requirements-dev.txt (i test continuano a girare).
- Il notebook di prototipazione è passato da data_agent/ a
  notebooks/: non è codice del servizio. Nel notebook si aggiunge
  data_agent/ al percorso dei moduli, per l'import di pulizia.
  .gitattributes lo segna come documentazione, così GitHub non lo
  conta nelle statistiche dei linguaggi.

## 2026-11-11 – Revisione dei docenti, parte 2: validazione del dataset
- Cosa non funzionava: il data agent accettava qualunque CSV. Senza
  una colonna, o con un negozio NEG09, partiva lo stesso e falliva
  dopo, a metà di una richiesta, oppure dava numeri sbagliati.
- Vincolo: il CSV è sporco di proposito e la pulizia lo sistema,
  quindi la validazione non deve rifiutare lo sporco previsto.
- Soluzione: data_agent/validazione.py, in due momenti.
  - Prima della pulizia (struttura): colonne attese tutte presenti,
    quelle in più solo segnalate nel log, almeno una riga.
  - Dopo la pulizia (valori): date dal 2020 a oggi, negozi solo
    NEG01-NEG06, nessun duplicato data + negozio, vendite, scarti e
    ore non negativi, colonne numeriche di tipo numerico, date
    illeggibili sotto l'1%.
  - Se un controllo fallisce: eccezione DatasetNonValido con il
    controllo, il numero di righe e un esempio. All'avvio il data
    agent si ferma con quel messaggio.
- Due cose emerse dai test:
  - con un testo in una colonna numerica la pulizia andava in errore
    (TypeError) prima della validazione: il controllo dei tipi si fa
    anche prima della pulizia;
  - la pulizia unisce come duplicati le righe con data illeggibile
    dello stesso negozio, quindi la quota di date illeggibili si
    calcola dal report della pulizia sulle righe lette, non sulle
    righe rimaste.

## 2026-11-11 – Revisione dei docenti, parte 3: date dello scenario in un solo punto
- Cosa non funzionava: "ieri", "inizio settimana" e "mese corrente"
  erano calcolati due volte, in backend/scenari.js e in
  data_agent/app.py, e l'ultima settimana completa sia in
  backend/azioni.js sia in briefing.py. Era già successo che
  orchestratore e data agent definissero "questa settimana" in modo
  diverso.
- Soluzione: il calcolo è solo nel data agent, che conosce i dati
  (data_agent/date_scenario.py), ed è esposto con
  GET /scenari/{id}/date. Il back end chiede le date invece di
  calcolarle (backend/date_scenario.js); scenari.js contiene solo
  l'elenco degli scenari ammessi.
- Regola mantenuta, per non cambiare le risposte: ieri = oggi - 1;
  "questa settimana" = gli ultimi 7 giorni fino a ieri (non da lunedì
  a domenica); mese corrente = mese di ieri; ultima settimana
  completa = l'ultima lunedì-domenica entro ieri. Prima di togliere
  il vecchio codice ho confrontato le sue date con quelle nuove nei
  tre scenari: identiche, quindi il prompt di sistema non cambia.
- Le date di uno scenario non cambiano: il back end le chiede una
  volta e le tiene in memoria. Conseguenza: anche le domande sul
  manuale ora richiedono il data agent acceso. Se non risponde, la
  chat restituisce un 503 con un messaggio chiaro
  (data_agent_non_raggiungibile) e alla richiesta successiva si
  riprova.
- Test: date dei tre scenari contro valori scritti a mano (pytest,
  funzione ed endpoint); in test_feedback.js un finto data agent
  verifica che le date si chiedano una sola volta e che senza date la
  chat risponda 503.

## 2026-11-11 – Revisione dei docenti, parte 4: server.js diviso in moduli
- Cosa non funzionava: server.js aveva quasi 700 righe con tutto
  insieme (configurazione, sessioni, limiti, ciclo di function
  calling, rotte), e le rotte /api/chat e /api/azioni/:azione
  ripetevano la stessa struttura.
- Soluzione, solo riorganizzazione: config.js, errori.js,
  sessioni.js, limiti.js, orchestratore.js, app.js (Express) e
  routes/ (chat, azioni, feedback, servizi); server.js fa solo
  l'avvio. La struttura comune di chat e azioni (AbortController,
  validazione, tetto, sessione, id per i pollici, log) è una sola
  funzione, gestisciRichiesta() in routes/comune.js.
- Verifica: test invariati e superati; in più, lo stesso script
  (finto OpenAI, data agent vero) contro il codice di prima e quello
  nuovo: risposte identiche per chat, azioni "soglie" nei tre
  scenari ed errori, e identici anche i messaggi mandati al modello.
- Unica differenza: le righe di log di richiesta annullata o non
  riuscita ora hanno lo stesso formato per chat e azioni (nome
  dell'errore e chiamate OpenAI totali in entrambe). I log si rifanno
  comunque nella parte 5.

## 2026-11-11 – Revisione dei docenti, parte 5: log strutturato
- Cosa non funzionava: righe di testo libere (console.log e print),
  diverse in ogni punto, e nessun modo di seguire una richiesta dal
  back end al data agent.
- Soluzione:
  - back end con pino (backend/log.js), data agent con logging e un
    formattatore proprio (data_agent/registro.py); niente più print;
  - ogni richiesta ha un requestId (UUID) creato dal back end e
    passato al data agent in X-Request-Id; il data agent accetta
    solo UUID, altrimenti ne crea uno nuovo (niente testo libero nei
    log);
  - una riga "richiesta completata" per richiesta: requestId, rotta,
    scenario, strumenti, durata_ms, esito (ok, errore con codice,
    annullata), token in ingresso e in uscita, cache (sempre false
    fino alla parte 7);
  - LOG_LEVEL e LOG_FORMAT nel .env; formato leggibile in locale e
    JSON in produzione.
- Scelte:
  - formato leggibile scritto a mano invece di pino-pretty, che è
    uno strumento di sviluppo e non c'è nell'immagine Docker;
  - il filtro dei segreti si applica alla riga intera già scritta,
    quindi copre anche i campi e le tracce degli errori;
  - /api/health, /api/scenari e i grafici loggano a livello debug:
    il controllo di Render li chiama di continuo;
  - il log di accesso di uvicorn è spento, sostituito dalla riga di
    fine richiesta del data agent, che ha il requestId;
  - per contare i token in ingresso e in uscita anche delle analisi,
    /analizza restituisce token_ingresso e token_uscita; il back end
    li usa solo per il log, il front end non li riceve.
- Restano fuori dai log strutturati: gli script da riga di comando
  (avvia.mjs, indicizza.js, riepilogo_feedback.js, i test), che
  stampano per chi li lancia, e l'avviso di deprecazione di
  langchain-experimental, che Python scrive su stderr durante
  l'import, prima che i log siano configurati.
- Verifica: risposte del back end identiche a prima con lo stesso
  script della parte 4; test nuovi per formato, filtro dei segreti,
  livello, requestId (test_log.js, test_registro.py e le righe JSON
  controllate in test_feedback.js).

## 2026-11-11 – Revisione dei docenti, parte 6: limiti di spesa che sopravvivono ai riavvii
- Cosa non funzionava: il contatore dei token del giorno stava in
  memoria. Su Render gratuito il servizio si spegne dopo 15 minuti
  senza visite e il contatore ripartiva da zero: il tetto giornaliero
  si poteva superare più volte al giorno. Un file non basta, perché
  sui servizi gratuiti il disco si azzera a ogni spegnimento.
- Soluzione: in limiti.js un archivio con due implementazioni e la
  stessa interfaccia (leggi, aggiungi): Redis se c'è REDIS_URL (su
  Render il Key Value gratuito, aggiunto al render.yaml), un file JSON
  se manca (in locale). Il resto del codice non sa quale è attiva.
  - Redis: chiave token:AAAA-MM-GG, INCRBY (atomico anche con più
    istanze) e scadenza di 48 ore.
  - Il giorno si calcola sempre con il fuso Europe/Rome: Render usa
    UTC, e senza fuso il tetto si sarebbe azzerato all'1 di notte (o
    alle 2 con l'ora legale).
  - Se Redis non risponde (timeout di 2 secondi, nessuna coda di
    comandi quando la connessione manca) le nuove richieste si
    rifiutano con 503 e un messaggio chiaro, e il rifiuto va nel log.
    Anche un file del contatore rovinato fa rifiutare le richieste,
    invece di ripartire da zero.
  - I token di una chiamata già fatta, se il salvataggio non riesce,
    restano in sospeso e si salvano alla chiamata successiva; si
    prelevano prima di salvarli, così due chiamate contemporanee non
    li contano due volte (errore trovato rileggendo la prima versione,
    ora coperto da un test).
- Limiti noti, scritti nel README: il Key Value gratuito non salva
  su disco e perde i dati se si riavvia (raro); sessioni e limite di
  richieste al minuto restano in memoria; la protezione principale
  resta il limite di spesa nella dashboard di OpenAI.
- Verifica: test_limiti.js (riavvio simulato su file e su un finto
  Redis, 23:30 UTC del 31 ottobre = 1 novembre a Roma, Redis che non
  risponde, server vero con Redis irraggiungibile) e una prova a mano
  con un Redis vero in Docker: contatore conservato dopo il riavvio,
  scadenza 172.800 secondi, rifiuto in pochi millisecondi con Redis
  fermo.
- Deploy: dopo il push e il Sync del Blueprint, Render ha creato il Key
  Value; nei log online "archivio_contatore": "redis" e "archivio del
  contatore dei token collegato", anche dopo un risveglio del servizio.

## 2026-11-11 – Revisione dei docenti, parte 7: cache delle risposte
- Problema: la stessa domanda (per esempio quella del pulsante "domande
  rapide") costava ogni volta una o più chiamate a OpenAI.
- Soluzione: backend/cache.js, cache LRU in memoria (CACHE_MAX_VOCI,
  CACHE_TTL_MINUTI). La chiave è l'hash di domanda normalizzata,
  scenario, lingua, versione dei dati, modelli di orchestratore e data
  agent, versione dei prompt. La versione dei dati e il modello del
  data agent li dà il data agent (GET /versione): l'impronta sha256 dei
  dati puliti, la stessa del controllo di integrità.
- Scelta: solo domande identiche, nessuna cache semantica con gli
  embedding. "Scarti di ortofrutta" e "scarti di panetteria" sono molto
  vicine per significato: restituire la risposta dell'altra domanda,
  con numeri e procedure, è un errore peggiore di una chiamata in più.
- Regole:
  - solo all'inizio di una conversazione (con la memoria la stessa
    domanda può voler dire altro);
  - non si salvano risposte con errori (anche di uno strumento),
    bloccate dal filtro dei segreti o con numeri senza strumenti usati;
  - dalla cache: 0 token, non conta nel tetto e si ottiene anche a
    tetto raggiunto, ma conta nel limite di richieste al minuto; nel
    log cache: true;
  - solo la chat: le azioni dei pulsanti restano senza cache;
  - scadenza al massimo 24 ore, perché i grafici citati nelle
    risposte si cancellano dopo 24 ore.
- Verifica: test_cache.js (31 verifiche), più /versione nei test del
  data agent; risposte invariate con lo script di confronto.

## 2026-11-11 – Revisione dei docenti, parte 8: pulizia periodica dei grafici
- Cosa non funzionava: i PNG più vecchi di 24 ore si cancellavano solo
  all'avvio del data agent. In locale, con il servizio acceso per
  giorni, la cartella charts cresceva senza limite; gli errori di
  cancellazione si ignoravano in silenzio (except OSError: pass).
- Soluzione: data_agent/pulizia_grafici.py, con un task asyncio nel
  ciclo di vita di FastAPI: un giro subito e poi uno ogni
  PULIZIA_GRAFICI_MINUTI (predefinito 60). La cancellazione gira in
  un thread, per non bloccare le richieste.
  - Ogni errore di cancellazione (per esempio un file in uso su
    Windows) va nel log con nome del file e motivo; il giro continua
    con gli altri file e il servizio non si ferma. Anche un errore
    imprevisto in un giro non ferma i giri successivi.
  - A fine giro una riga: file controllati, cancellati, errori.
  - Alla chiusura del servizio il task si annulla e si aspetta che
    sia davvero finito, prima di liberare lo stato.
- Emerso durante la verifica: una libreria scrive con il logger
  "httpx2", che non era tra quelli silenziati nella parte 5: ogni
  chiamata HTTP finiva nel log a livello info. Aggiunto all'elenco.
- Verifica: test_pulizia_grafici.py (file finti vecchi e nuovi, errore
  di cancellazione simulato, task periodico che si ferma pulito, giro
  subito all'avvio) e una prova del ciclo di vita vero del servizio.

## 2026-11-13 – Revisione dei docenti, parte 9: benchmark delle prestazioni
- Obiettivo: sapere fino a che dimensione dei dati pandas basta, con
  numeri misurati e non stimati. Risultati in docs/benchmark.md.
- Script: data_agent/benchmark/benchmark.py. Dataset 1×, 10×, 50×,
  100× (da 4.375 a 437.500 righe) duplicando il CSV con negozi nuovi
  (NEG07, NEG08, ...) e le stesse date: con le date spostate la
  validazione (2020-oggi) avrebbe rifiutato i dati. Le copie restano
  sporche come l'originale, così la pulizia lavora davvero.
- Misure: mediana di 5 ripetizioni (con minimo e massimo) e picco con
  tracemalloc di caricamento e pulizia, validazione, copia dei dati
  per una richiesta, briefing, soglie, confronto, tasso di scarto
  mensile. Ho aggiunto la copia per richiesta, che il prompt non
  elencava, perché nel servizio ogni richiesta la fa prima
  dell'operazione: il costo vero di una richiesta è la somma.
- Problema nelle misure: nelle prime esecuzioni, fatte una dimensione
  dopo l'altra, i tempi cambiavano molto (caricamento a 100×: 11,3 s
  nella prima esecuzione, 6,3 s nella seconda) e in una esecuzione le
  operazioni a 100× risultavano più veloci che a 50×. Il minimo e il
  massimo del briefing a 100× (0,40-1,63 s) mostravano che il portatile
  aveva cambiato velocità a metà misura. Soluzione: preparare tutte le
  dimensioni e fare le ripetizioni a rotazione (ripetizione 1 di tutte
  le dimensioni, poi la 2, ...), così un cambiamento colpisce tutte le
  dimensioni allo stesso modo. Dopo, i tempi crescono in modo regolare
  e minimo e massimo sono vicini alla mediana.
- Conclusioni (dai numeri, uguali in tutte le esecuzioni): fino a 10×
  ogni richiesta resta sotto 1 s; da 50× briefing e confronto tra
  negozi superano 1 s; la memoria resta sotto 512 MB fino a 100× (266
  MB durante una richiesta, senza contare il processo stesso). Quindi
  DuckDB o SQLite avrebbero senso da circa 50 volte i dati attuali,
  da verificare con lo stesso benchmark. I tempi sono del portatile:
  sul piano gratuito di Render (0,1 CPU) non sono misurati.

## 2026-11-14 – Verifica finale da un clone pulito
- Metodo: git clone in una cartella nuova, .env copiato da .env.example
  con chiave e modelli, poi solo i comandi del README.
- Problema 1, il back end non partiva: il filtro dei segreti dei log
  (parte 5) trattava come riservata ogni variabile con "TOKEN" nel
  nome, quindi anche TETTO_TOKEN_GIORNALIERO=300000 di .env.example. Il
  numero diventava [riservato] senza virgolette dentro la riga JSON, il
  formattatore leggibile andava in errore e fermava il back end. Nel
  progetto di sviluppo non si vedeva perché il suo .env non ha quella
  riga, e i test usavano tetti più corti di 6 cifre.
  - Correzione: riservati solo i nomi che finiscono per KEY, TOKEN,
    SECRET o PASSWORD (più REDIS_URL), mai i valori fatti solo di cifre;
    il formattatore scrive com'è una riga non JSON invece di fermare il
    servizio. Nel data agent le variabili di cache e
    MAX_CHIAMATE_OPENAI sono pubbliche e i numeri non sono mai
    riservati (prima un valore come CACHE_MAX_VOCI=1000000 avrebbe
    bloccato le risposte con quel numero).
  - Test: test_log.js con TETTO_TOKEN_GIORNALIERO=300000 (senza la
    correzione fallisce con lo stesso errore del clone) e un test in
    test_registro.py.
- Problema 2, solo su Windows: con il clone in una cartella dal
  percorso lungo, pip non riusciva a installare Jupyter (file oltre i
  260 caratteri). Nel README: tenere il progetto in un percorso corto
  o abilitare i percorsi lunghi di Windows.
- Problema 3, il contenitore con --cpus=0.1 (il comando del README) si
  è fermato: "ChromaDB non è pronto dopo 120 secondi". Misure dopo:
  ChromaDB da solo è pronto in 17 s, e il contenitore completo in 86 s
  (ChromaDB 15 s, indicizzazione 8 s, data agent 47 s, back end 9 s).
  Il primo fallimento era un avvio a freddo, con Docker appena acceso:
  è la stessa situazione di Render a ogni risveglio. Soluzione: in
  produzione avvia.mjs aspetta fino a 5 minuti per servizio (in locale
  restano 2, per vedere presto un errore vero). Con 512 MB e 0,5 CPU
  il contenitore usa 272 MB.

## 2026-11-22 – Secondo riscontro dei docenti: benchmark con DuckDB e SQLite
- Osservazione: per decidere se passare a DuckDB o SQLite mancavano un
  confronto diretto con queste alternative e la memoria complessiva.
- Soluzione (data_agent/benchmark/query_motori.py e
  processo_motore.py, integrati in benchmark.py):
  - le stesse tre query in pandas, DuckDB e SQLite: righe di un negozio
    in 4 settimane, confronto tra negozi su un mese, tasso di scarto
    mensile. È l'accesso ai dati che pesa a ogni richiesta; la logica
    Python che viene dopo sarebbe uguale con qualsiasi motore;
  - pandas come oggi nel data agent (dati in memoria, copia a ogni
    richiesta); DuckDB e SQLite con i dati scritti una volta in un file
    e solo la query a ogni richiesta;
  - i risultati dei tre motori devono coincidere: il benchmark lo
    controlla e si ferma se non è così;
  - memoria complessiva: ogni motore in un processo nuovo che carica le
    stesse librerie del data agent; RSS dopo gli import, dopo l'avvio e
    picco (psutil). duckdb e psutil solo in requirements-dev.txt.
- Errori miei trovati durante la misura:
  - la prima versione della query pandas raggruppava i mesi con
    strftime, che trasforma ogni data in testo: a 100× costava 2,1 s
    contro 0,3 s con to_period (come nel resto del benchmark). Il
    confronto era ingiusto verso pandas; corretto;
  - nel grafico la memoria in scala logaritmica non mostrava nessun
    valore tra 200 e 512 MB: ora è in scala lineare da 0.
- Problema nelle misure: con il portatile a batteria i tempi
  cambiavano fino a 3-5 volte tra un momento e l'altro (la copia dei
  dati a 100×: 0,97 s a batteria, 0,19 s con l'alimentatore), e le due
  sezioni del documento si contraddicevano. Rimedi: motori eseguiti in
  3 processi ciascuno, a rotazione, con la mediana; misure finali con
  l'alimentatore collegato, e lo script ora scrive nel documento se il
  PC era a batteria.
- Risultati (alimentatore collegato), a 100× (437.500 righe):
  - query più lenta per richiesta: pandas 0,31 s, DuckDB 0,014 s
    (23 volte più veloce, quasi costante da 1× a 100×), SQLite 0,35 s
    (veloce sulle righe di un negozio grazie all'indice, lento sulle
    aggregazioni di tutti i dati);
  - memoria del processo al picco: pandas 435 MB (85% dei 512 MB di
    Render), DuckDB 246 MB, SQLite 199 MB; le sole librerie del data
    agent occupano 193 MB.
- Conclusione dai numeri: fino a 100× pandas resta sotto 1 s e sotto
  512 MB, quindi cambiare non è necessario a queste dimensioni; il
  limite più vicino è la memoria. DuckDB è il candidato se i dati
  crescono: tempo quasi costante e circa 190 MB in meno, al costo di
  preparare il file quando cambia il CSV (0,5 s a 100×) e di riscrivere
  in SQL l'accesso ai dati.

## 2026-11-22 – Secondo riscontro dei docenti: documentare i log
- Osservazione: i log avevano più informazioni, ma le impostazioni non
  erano documentate (nel README c'era solo una sezione breve).
- Soluzione: docs/log.md, ricavato dal codice e non a memoria (elenco
  di tutte le chiamate al logger dei due servizi): LOG_LEVEL e
  LOG_FORMAT con valori predefiniti e cosa mostra ogni livello; i due
  formati; i campi comuni e quelli della riga "richiesta completata"
  del back end e del data agent; come seguire un requestId nei due
  servizi, anche su Render; il catalogo dei messaggi per livello; cosa
  non finisce mai nei log (e la regola del filtro dei segreti); le
  ricerche più utili. Collegato da README, .env.example e mappa.
- Emersi scrivendo la documentazione, e scritti così come sono:
  nel formato leggibile l'ora è UTC (un'ora indietro rispetto
  all'Italia d'inverno); il campo strumenti della riga di fine
  richiesta resta vuoto per le richieste finite con un errore; i token
  della richiesta non comprendono gli embedding della ricerca.

## 2026-11-26 – DuckDB nel data agent: analisi e test di riferimento
- Richiesta del docente: introdurre DuckDB (o SQLite) per rendere
  l'agente pronto a volumi di produzione. Scelte: DuckDB in memoria,
  dentro il data agent; validazione e pulizia restano in pandas; il
  pandas agent resta su pandas; su DuckDB solo gli strumenti fissi
  (briefing, soglie, confronto).
- Analisi (parte 0), con prove sui dati:
  - le somme in virgola mobile di DuckDB e pandas non coincidono bit per
    bit (23 su 24 somme per negozio); la differenza è minima (4e-16 in
    proporzione) ma su 1.728 somme mensili 3 cambiano dopo
    l'arrotondamento al centesimo. Per non cambiare nessuna risposta,
    DuckDB seleziona le righe e le somme restano in pandas (decisione
    presa insieme);
  - il DataFrame pulito non è ordinato per data e negozio (399 righe
    fuori posto): la tabella avrà una colonna con la posizione
    originale, così le somme sulle righe selezionate restano identiche;
  - valori mancanti solo in ore_assenza e settimana; nessuna divisione
    per zero nei dati;
  - DuckDB affianca pandas (il pandas agent ha ancora bisogno dei dati
    in memoria): la memoria salirà un po', il guadagno atteso è nel
    tempo degli strumenti fissi, che non copieranno più tutti i dati.
- Test di riferimento (parte 1), prima di toccare il codice:
  tests/test_riferimenti.py passa dagli endpoint /briefing, /soglie e
  /confronto e confronta le risposte con tests/riferimenti/*.json
  (numeri con tolleranza 1e-9, testi identici; il grafico come valori).
  Casi: i tre scenari e 6 scenari aggiunti solo nel test (tutti i 6
  negozi, lunedì con settimana di un giorno, inizio e fine mese, inizio
  dei dati, giorno senza dati), 11 periodi per le soglie e 7 per il
  confronto, comprese risposte 404. Controllato che il test sia stabile:
  tra due esecuzioni cambia solo l'URL del grafico (nome casuale), che il
  test esclude; il requestId sta solo nei log.
- Modulo del database (parte 2), data_agent/database.py:
  - tabella `dati` in memoria creata all'avvio dal DataFrame pulito, più
    la colonna `riga`; Database.righe() restituisce le righe con stesso
    ordine, indice e tipi del DataFrame filtrato in pandas (verificato
    con assert_frame_equal, NaN, NaT e booleani compresi);
  - un'unica funzione esegue SQL, interroga(): aggiunge sempre il filtro
    data <= ieri (vista `visibili`) e rifiuta le query che nominano la
    tabella; solo parametri `?`; un cursore nuovo per chiamata;
  - sicurezza: il codice scritto dal pandas agent gira nello stesso
    processo e potrebbe modificare la tabella. Come per i bytes di
    pandas, un'impronta (righe + somma degli hash, 3 ms con i dati di
    oggi, 26 ms a 100 volte) si ricontrolla a ogni richiesta e, se non
    torna, i dati si ricaricano dal CSV (decisione presa insieme);
  - duckdb passa in requirements.txt (serve al servizio).
  Gli strumenti fissi non usano ancora il database: nessuna risposta
  cambia (test di riferimento invariati).
- Verifica prima della parte 3 (duckdb portato a 2.0.1, tutti i test
  superati): costo di database_verificato() con l'alimentatore
  collegato, mediana di 15 ripetizioni. Impronta 1,4 ms a 1×, 5,0 ms a
  10×, 11,3 ms a 50×, 12,5 ms a 100×. Per confronto, le selezioni che
  faranno gli strumenti fissi su DuckDB costano 4-12 ms, la copia dei
  dati in pandas di oggi 2,4 ms a 1× e 174 ms a 100×. A 100× l'impronta
  pesa quanto la selezione stessa: da decidere se tenerla a ogni
  richiesta o spostarla.

  | Dati | Impronta | Selezione DuckDB: briefing / confronto | Oggi: copia dei dati in pandas |
  |---|---:|---:|---:|
  | 1× | 1,4 ms | 4,3 / 4,4 ms | 2,4 ms |
  | 10× | 5,0 ms | 4,8 / 4,9 ms | 16,7 ms |
  | 50× | 11,3 ms | 4,4 / 8,3 ms | 87,1 ms |
  | 100× | 12,5 ms | 4,3 / 12,1 ms | 173,9 ms |

  Con i dati di oggi (1×) una selezione su DuckDB costa un po' più della
  copia in pandas (4,3 contro 2,4 ms): ogni query DuckDB ha un costo
  fisso, e il vantaggio arriva da qualche decina di migliaia di righe.
- Decisione sull'impronta della tabella DuckDB: si controlla alla fine
  di ogni /analizza (in un blocco finally, quindi anche se l'analisi
  finisce con un errore), non più a ogni richiesta degli strumenti
  fissi. Motivo: il solo codice che può modificare la tabella è quello
  scritto dal pandas agent, che gira durante /analizza; le altre
  richieste la leggono solo con interroga(). Un controllo solo
  all'avvio o a intervalli non proteggerebbe, perché quel codice può
  girare in qualsiasi momento. Se l'impronta non torna: ricarica dal
  CSV, warning con il requestId e risposta dell'analisi scartata
  (errore 500). Costo: 1,4-12,5 ms solo sulle analisi, che durano già
  secondi; briefing, soglie e confronto non pagano nulla.
  Limiti (scritti anche nel README): uno strumento fisso che gira
  insieme a un'analisi può leggere i dati alterati prima del controllo;
  è una protezione contro modifiche accidentali, non contro un
  attaccante determinato, che potrebbe alterare anche l'impronta di
  riferimento in memoria (lo stesso vale per quella dei bytes di
  pandas). La soluzione completa è eseguire il codice dell'agente in
  un ambiente isolato, già negli sviluppi futuri.
  Test: codice "dell'agente" simulato con exec, che arriva al modulo
  del servizio e modifica la tabella durante /analizza: scoperto anche
  quando l'analisi finisce con un errore, tabella di nuovo integra.
- Parte 3, confronta_negozi su DuckDB: la funzione riceve il database e
  "ieri" (obbligatorio) invece della copia dei dati; le righe del
  periodo le seleziona DuckDB nell'ordine originale, somme e rapporti
  dei totali restano in pandas (decisione della parte 0). Il prompt
  chiedeva i calcoli in SQL: non lo sono, per non cambiare le risposte.
  Test di riferimento passati senza toccare i riferimenti; adattati
  solo i due test di test_briefing.py che chiamano la funzione (stessi
  valori attesi) e la chiamata nel benchmark.
- Verifica nel back end del caso "impronta non valida": /analizza
  risponde 500 con il messaggio dei dati alterati; l'orchestratore lo
  tratta come errore dello strumento (nessun crash, risposta 200), il
  modello riceve "Errore: l'analisi dei dati non è riuscita (L'analisi
  è stata scartata...). Avvisa lo Store Manager e non inventare numeri."
  e la risposta non va in cache. Il percorso c'era già; aggiunto un
  caso in test_cache.js con il messaggio esatto, che controlla anche il
  testo ricevuto dal modello e la riga di errore nel log.
- Parte 4, controlla_soglie su DuckDB: riceve il database e "ieri"; la
  serie giorno per giorno del negozio (_serie_giornaliera, usata anche
  dal briefing) la seleziona DuckDB. Restano in pandas, sulla serie già
  selezionata (al massimo il periodo più 21 giorni): giorni consecutivi
  ed episodi sopra soglia, somme per settimana di consegne e ore. Il
  prompt chiedeva le aggregazioni in SQL: le somme per settimana non lo
  sono, per la regola delle risposte identiche (decisione della parte
  0). Passaggio intermedio: finché i KPI del briefing non passano a
  DuckDB (parte 5), prepara_briefing riceve sia la copia dei dati
  (per eccedenze e riconoscimenti) sia il database.
  Test di riferimento passati senza toccare i riferimenti; adattate solo
  le chiamate in test_briefing.py (stessi valori attesi) e nel benchmark.
- Parte 5, KPI del briefing su DuckDB: kpi_periodo, eccedenze_donate,
  _totali_mensili e controlla_miglioramenti ricevono il database e
  "ieri"; DuckDB seleziona le righe (negozio, periodo, fino a ieri),
  somme per mese, rapporti, regole dei riconoscimenti (stesso mese
  dell'anno prima, almeno il 10% meglio per 2 mesi) e arrotondamenti
  restano in pandas. prepara_briefing ora riceve solo il database.
  Test di riferimento passati senza toccare i riferimenti, compresi i
  valori passati al grafico del briefing. Nei test che chiamano i
  riconoscimenti con un mese qualsiasi, "ieri" è l'ultimo giorno di quel
  mese (contiene tutti i mesi che la funzione legge).
  Verificato che briefing, soglie e confronto non chiamano più
  nuova_copia_dati: un test la fa fallire e chiama i tre endpoint; la
  copia di tutti i dati resta solo per /analizza (pandas agent).
- Parte 6, misure prima e dopo. "Prima" è il commit 76b4acf (test di
  riferimento, codice tutto su pandas, senza la libreria DuckDB), preso
  con un git worktree temporaneo dal benchmark stesso.
  - Endpoint veri (processo_endpoint.py): /briefing, /soglie e
    /confronto chiamati con il TestClient, ogni versione in un processo
    nuovo, 3 giri a rotazione tra versioni e dimensioni, 5 richieste per
    endpoint, mediane. Le risposte di prima e dopo sono identiche a ogni
    dimensione (il benchmark si ferma se non lo sono).

    | Endpoint | 1× | 10× | 50× | 100× |
    |---|---:|---:|---:|---:|
    | /briefing | 93,5 → 105,1 ms (1,12× più lento) | 137,6 → 105,6 ms | 348,4 → 103,6 ms | 599,9 → 104,9 ms (5,72× più veloce) |
    | /soglie | 12,5 → 15,1 ms (1,21× più lento) | 54,9 → 16,1 ms | 246,7 → 14,9 ms | 485,6 → 15,0 ms (32,42× più veloce) |
    | /confronto | 11,7 → 12,0 ms (1,02× più lento) | 63,8 → 37,1 ms | 293,1 → 140,8 ms | 572,8 → 275,7 ms (2,08× più veloce) |

    Con i dati di oggi (1×) DuckDB non conviene: tutti e tre gli
    endpoint sono più lenti, da 0,3 a 11,6 ms. Ogni selezione DuckDB ha
    un costo fisso di qualche millisecondo, la copia di 4.375 righe ne
    costa meno, e il briefing fa più selezioni.
  - Docker (misura_docker.py, 512 MB e 0,1 CPU, 3 avvii per versione a
    rotazione, chroma_data già indicizzato montato e chiave finta,
    quindi nessuna chiamata a OpenAI): avvio fino a /api/health ok 58 →
    65 s, picco di memoria del contenitore 297 → 304 MB, immagine 325 →
    349 MB, /briefing 1.705 → 2.205 ms. Con i dati di oggi DuckDB in
    produzione è un piccolo costo in tutte le misure.
  - Memoria: la tabella DuckDB (misurata con duckdb_memory()) occupa
    1,3 MB a 1× e 84 MB a 100×, in più rispetto a prima, perché affianca
    i dati di pandas che restano per il pandas agent. Il confronto tra
    motori del 22/11 mostrava invece DuckDB con meno memoria: lì DuckDB
    stava al posto di pandas, non accanto.
  - Problema: nel primo giro completo le operazioni misurate nello
    stesso processo erano fino a 4 volte più lente di quelle della prova
    breve (briefing a 1× 0,31 s invece di 0,10). Causa trovata per
    esclusione (non la memoria, non DuckDB, non il garbage collector):
    dopo le prove lunghe Windows 11 mette il processo in EcoQoS e lo
    sposta sui core lenti del processore ibrido; resta lento anche dopo
    aver liberato la memoria. Ne soffriva anche il "prima" a 100×, che
    dura decine di secondi: il guadagno di DuckDB sembrava più grande
    (briefing prima 1,7 s invece di 0,6). Soluzione: piena_velocita.py
    disattiva la limitazione con SetProcessInformation in benchmark.py e
    in tutti i processi figli; il documento lo annota nel sistema. Le
    misure in Docker non dipendono da questo (CPU del contenitore
    limitata a 0,1, versioni a rotazione).
  - Scelta lasciata aperta: /confronto resta il più lento a 100× (276
    ms), perché somme e rapporti si fanno in pandas negozio per negozio.
    In SQL sarebbe più veloce, ma cambierebbero alcuni arrotondamenti.

## 2026-11-27 – Deploy su Render: chiave OpenAI scaduta e porta pubblica aperta subito
- Problema: dopo il push del lavoro su DuckDB il deploy su Render non
  partiva: "Port scan timeout reached, no open ports detected on
  0.0.0.0. Detected open ports on localhost". In produzione il back
  end, l'unico servizio sulla porta pubblica, partiva per ultimo, dopo
  ChromaDB, l'indicizzazione del manuale e il data agent.
- Prima ipotesi (sbagliata): avvio troppo lento con 0,1 CPU, con i 7
  secondi in più di DuckDB oltre il tempo in cui Render cerca la porta.
  Modifica fatta su questa ipotesi (scelta insieme): in avvia.mjs, solo
  in produzione, il back end parte per primo; finché gli altri servizi
  non sono pronti /api/health risponde 503 e Render (healthCheckPath in
  render.yaml) non manda traffico. Prova in Docker con 512 MB e 0,1 CPU:
  porta aperta dopo 6 s, tutto pronto dopo 93 s, picco 308 MB.
- Causa vera, vista nel log dopo la modifica: "Indicizzazione non
  riuscita (Error, stato 401): 401 Your API key has expired". Il disco
  del contenitore si azzera a ogni avvio, il manuale si reindicizza con
  una chiamata di embedding e con la chiave scaduta l'avvio si ferma;
  Render riavvia l'istanza in un ciclo continuo. Con il vecchio ordine
  il processo usciva prima di aprire la porta, da qui il messaggio sulla
  porta. DuckDB non c'entra.
- Soluzione: nuova chiave OpenAI nelle variabili d'ambiente del servizio
  su Render. La modifica dell'ordine di avvio resta: con la porta aperta
  subito, un errore all'avvio si vede nel log per quello che è.

## 2026-12-01 – Codice del pandas agent in un processo separato: analisi e test di riferimento
- Richiesta del docente: il codice Python scritto dal pandas agent gira
  nel processo del data agent; isolarlo in un processo con timeout e
  limiti di risorse. Scelte: processo separato (non container, su
  Render c'è un solo contenitore); nel processo separato va solo
  l'esecuzione del codice, il ciclo dell'agente e la chiave OpenAI
  restano nel data agent.
- Analisi (parte 0):
  - lo strumento python_repl_ast di LangChain esegue con exec tutte le
    istruzioni tranne l'ultima (le loro stampe non arrivano all'agente,
    finiscono nel log del servizio) e con eval l'ultima; restituisce
    l'oggetto, che LangChain trasforma in testo con json.dumps o, se non
    si può, con str. Per questo un booleano di numpy arriva come "True"
    e uno di Python come "true";
  - globals e locals sono separati: una funzione definita dal modello
    non vede le variabili definite fuori da lei;
  - la larghezza delle tabelle di pandas dipende dal "terminale" (con un
    terminale di 200 colonne df.head(3) passa da 234 a 774 caratteri);
    in produzione l'output va in una pipe e vale 80×24;
  - costo di avvio del processo separato (import di pandas e numpy, dati
    di 4.332 righe): 0,33 s sul PC, 3,4 s in Docker con 0,1 CPU (2,6-4,7);
    un'esecuzione con ritorno 7 ms sul PC e 97 ms in Docker; memoria del
    processo 65-67 MB residenti, 150 MB virtuali.
- Decisioni prese insieme: il processo si avvia all'inizio dell'analisi,
  in parallelo alla prima chiamata al modello; una sola analisi alla
  volta (configurabile), le altre in coda fino a 30 s e poi 503 "servizio
  occupato"; briefing, soglie e confronto non passano dalla coda; limiti:
  20 s per esecuzione, 60 s di codice per analisi, 20 s di CPU, 256 MB di
  memoria virtuale, nessuna scrittura di file, 10.000 caratteri di output
  (con una nota in fondo quando si taglia); stampe delle istruzioni prima
  dell'ultima scartate; PR_SET_DUMPABLE nel data agent (Linux); processo
  separato in una cartella temporanea vuota.
- Test (parte 1), tests/test_strumento_codice.py, senza cambiare il
  codice: un modello finto al posto di ChatOpenAI fa eseguire a
  esegui_analisi 31 casi (espressioni, stampe, più righe, groupby,
  errori, una variabile definita a un passo e usata al successivo...) e
  registra il testo ricevuto dall'agente e la definizione dello
  strumento; riferimenti in tests/riferimenti/strumento_codice.json,
  tutti sotto i 10.000 caratteri (il più lungo 495). Test di sicurezza
  segnati xfail (ciclo infinito, troppa memoria, scrittura di file,
  variabili d'ambiente, chiave, database e dati del servizio): oggi
  falliscono tutti, come previsto. Il test "modifica del DataFrame che
  non influisce sul servizio" passa già oggi (ogni analisi lavora su una
  copia nuova) e non è xfail.
- Parte 2, modulo dell'esecutore (data_agent/esecutore.py, con il
  processo data_agent/processo_codice.py), non ancora collegato al
  pandas agent:
  - il processo parte con python -I -B in una cartella temporanea vuota
    (cancellata alla chiusura) e con un ambiente svuotato: solo
    COLUMNS/LINES (la stessa larghezza del data agent, per le tabelle di
    pandas), un thread per numpy, MPLBACKEND, PYTHONIOENCODING e, su
    Linux, LC_CTYPE; con -I i moduli del servizio non sono importabili;
  - il costruttore torna subito (11 ms): avvio e invio dei dati vanno in
    background, la prima esecuzione aspetta che il processo sia pronto;
  - verso il data agent solo JSON, mai pickle: il data agent non deve
    ricostruire oggetti creati da codice non fidato. Il canale è una
    copia privata dello standard output, che va su /dev/null: le stampe
    del codice non possono rompere il protocollo;
  - l'esecuzione è copiata riga per riga da PythonAstREPLTool._run e la
    trasformazione in testo da LangChain; un test confronta il testo con
    lo strumento originale su tutti i 31 casi della parte 1;
  - chiusura garantita: con chiudi() o with, e anche se nessuno lo
    chiude (finalizzatore); fuori da Windows si chiude tutto il gruppo di
    processi, compresi quelli avviati dal codice; se il data agent muore
    il processo esce (fine del canale e, su Linux, PR_SET_PDEATHSIG).
- Problemi trovati provando in Docker (Linux, 512 MB, 0,1 CPU):
  - con RLIMIT_FSIZE a 0 la scrittura di un file falliva in silenzio
    (file vuoto, nessun messaggio), perché Python all'avvio ignora il
    segnale SIGXFSZ. Il processo rimette il comportamento di default:
    un tentativo di scrittura chiude il processo e l'agente riceve il
    messaggio;
  - Python aggiungeva LC_CTYPE all'ambiente (PEP 538): ora è impostata
    esplicitamente, così l'elenco delle variabili è fisso;
  - due test misuravano tempi che con 0,1 CPU non reggono (due avvii si
    dividono la stessa CPU; l'avvio da solo consumava il budget totale
    di 2 s): ora controllano la sovrapposizione delle esecuzioni e un
    budget di 12 s.
  Esito in Docker: 53 test del modulo superati, compresi memoria (1 GB
  rifiutato con 256 MB), CPU, scrittura di file e chiusura dei processi
  avviati dal codice.
- Verifiche prima della parte 3: il DataFrame arriva al processo
  separato come pickle (solo dal data agent al processo); un test
  confronta un'impronta calcolata dentro e fuori sui dati di un'analisi
  del servizio (tipi, indice, valori, NaN, NaT, booleani): identica.
  Salvato anche il riferimento delle richieste HTTP che il servizio
  manda al modello (tests/openai_finto.py: finto OpenAI che registra il
  corpo delle richieste, anche in streaming, raggiunto con
  OPENAI_BASE_URL), con lo strumento originale.
- Parte 3, integrazione nel pandas agent (data_agent/app.py):
  - StrumentoCodiceIsolato: lo strumento python_repl_ast con la stessa
    definizione, ma il codice va all'Esecutore; prende il posto di
    quello di LangChain dopo create_pandas_dataframe_agent, così il
    prompt (con l'anteprima dei dati) resta lo stesso;
  - l'Esecutore parte prima di creare l'agente: l'import di pandas si
    sovrappone alla prima chiamata al modello;
  - un'analisi alla volta (ANALISI_IN_CONTEMPORANEA, predefinito 1), le
    altre in coda fino a ANALISI_ATTESA_MAX_S (30 s), poi 503 "servizio
    occupato"; briefing, soglie e confronto non passano dalla coda;
  - se un limite ferma il codice: in fondo alla risposta una nota per
    l'utente (scelta mia, per avere un messaggio chiaro anche se il
    modello non lo scrive), codice_fermato nella risposta e il back end
    non la salva in cache (come per il 503);
  - PR_SET_DUMPABLE a 0 nel data agent (Linux); all'avvio una riga di
    log con i limiti (warning su Windows, dove valgono solo i timeout);
  - il controllo dell'impronta DuckDB dopo ogni analisi resta.
  Test: i riferimenti della parte 1 e le richieste al modello passano
  identici (prompt e definizione dello strumento compresi); i test di
  sicurezza xfail ora passano e non sono più xfail.
- Prova in Docker (data_agent/tests/docker/prova_in_docker.py, immagine
  di produzione, 512 MB, 0,1 CPU):
  - 72 test pytest superati con l'utente agente, compresi quelli solo
    Linux (memoria: 2 GB rifiutati con il limite di 256 MB; CPU;
    scrittura di file; PR_SET_DUMPABLE; processi avviati dal codice
    chiusi) e il ciclo infinito, che prima non si poteva eseguire;
  - isolamento con l'app completa avviata come su Render, chiave finta e
    unica, finto OpenAI nel contenitore: il codice eseguito dal processo
    separato ha provato a leggere /proc/<pid>/environ e /proc/<pid>/mem
    di tutti i processi: PermissionError per tutti, chiave mai trovata.
    Controllo positivo: nella propria memoria la sonda la trova, quindi
    la ricerca funziona. Utenti: node avvia.mjs, back end e ChromaDB
    root; data agent e processo separato agente.
- Differenza nota, solo in un caso raro: se il modello restituisce un
  oggetto (per esempio df) e in un passo successivo lo modifica, prima
  LangChain ricalcolava il testo del passo precedente con l'oggetto già
  modificato; ora il testo è quello del momento in cui il codice è stato
  eseguito.
- Correzione della nota per l'utente (dopo la parte 3): la aggiungevo
  nel data agent, in italiano, ma la risposta del data agent non arriva
  all'utente: è il risultato dello strumento analizza_dati per il
  modello dell'orchestratore, che poteva riformularla o ometterla. Ora
  il data agent segnala solo codice_fermato e la nota la aggiunge il
  back end in completaRisposta, nella lingua della conversazione
  (italiano o inglese), come la fonte ufficiale in inglese. Test nel
  back end per le due lingue e per l'assenza della nota senza limiti.
- Parte 4, misure (data_agent/benchmark/misura_analisi.py e
  processo_analisi.py; risultati in risultati_analisi.json, riportati in
  docs/benchmark.md). /analizza prima (commit d5f6fd0) e dopo, analisi
  tipica con 3 chiamate al modello e 2 passi di codice, finto OpenAI che
  risponde subito (caso peggiore) o dopo 2 s per risposta (un'ipotesi).
  Risposte di prima e dopo identiche.

  | | Prima | Dopo | Differenza |
  |---|---:|---:|---:|
  | PC, modello subito | 96 ms | 394 ms | +0,3 s |
  | PC, 2 s per risposta | 6,10 s | 6,12 s | +0,02 s |
  | Docker 0,1 CPU, modello subito | 1,0 s | 7,3 s | +6,3 s |
  | Docker 0,1 CPU, 2 s per risposta | 6,5 s | 10,2 s | +3,7 s |

  Sul PC l'avvio del processo si nasconde quasi tutto dietro l'attesa
  del modello; con 0,1 CPU solo in parte.
- Memoria: memory.peak del contenitore arrivava a 512 MB anche prima
  della modifica (334, 446 e 512 MB nei tre avvii), perché comprende la
  cache dei file: non dice quanta memoria usano i processi. Misura a
  parte: memoria dei processi senza cache (anon di memory.stat,
  campionata ogni mezzo secondo) 300 MB prima e 338 MB dopo; nessun
  processo chiuso dal kernel (oom_kill 0), ma dopo il contenitore è
  arrivato al limite 1.038 volte (il kernel libera la cache dei file e
  le librerie si rileggono dal disco, che spiega una parte del
  rallentamento in Docker). Per questo una sola analisi alla volta.
- Problemi durante le misure: la prima esecuzione era a batteria
  (numeri scartati; ora lo script si ferma se manca l'alimentatore); due
  esecuzioni si sono fermate in Docker (cartella di ChromaDB riusata
  mentre Docker la teneva ancora, poi un contenitore che non è diventato
  pronto) perdendo le misure fatte. Ora lo script usa una cartella nuova
  per ogni avvio, salva i risultati dopo ogni passo, stampa i log di un
  contenitore che non parte e lo riprova una volta.
- README: costi nella sezione sulla protezione dei dati; tra i limiti
  noti back end, ChromaDB e avvia.mjs che girano come root; sviluppi
  futuri: interfaccia SQL in sola lettura se l'agente interrogasse
  DuckDB, e utenti non privilegiati anche per back end e ChromaDB.
- Prima del push, cosa succede se su Render un limite non è permesso:
  - PR_SET_DUMPABLE si impostava all'import di app.py senza protezione:
    un errore di ctypes o di prctl avrebbe impedito al data agent di
    partire;
  - nel processo separato, un setrlimit rifiutato faceva morire il
    processo all'avvio: tutte le analisi sarebbero fallite;
  - PR_SET_PDEATHSIG era protetto, ma l'esito si ignorava;
  - la riga di log all'avvio deduceva i limiti dal sistema operativo,
    senza provarli.
  Correzione: ogni limite si applica da solo (applica_limiti in
  processo_codice.py) e, se il sistema non lo permette, si va avanti
  senza; memoria_non_ispezionabile restituisce "attivo" o "non attivo:
  motivo" senza mai sollevare errori; all'avvio verifica_limiti prova i
  limiti in un processo come quelli delle analisi (--verifica, senza
  pandas: 0,07 s sul PC) e la riga di log li elenca uno per uno, a
  livello warning se qualcosa non è attivo. Test con un sistema finto
  che rifiuta alcuni limiti, con la protezione della memoria rifiutata e
  con un avvio vero del servizio senza nessun limite: risponde e
  un'analisi funziona. In Docker (immagine di produzione) la riga di log
  vera dice "attivo" per tutti.
