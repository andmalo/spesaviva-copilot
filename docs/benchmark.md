# Benchmark delle prestazioni (parte dati del data agent: pandas e DuckDB)

Generato da `data_agent/benchmark/benchmark.py` il 02/12/2026 alle 12:10, in 5,3 minuti. Nessuna chiamata a OpenAI: si misura solo la parte dei dati.

**In breve.** Gli strumenti fissi (`/briefing`, `/soglie`, `/confronto`) leggono le righe da una tabella DuckDB in memoria invece di copiare tutti i dati a ogni richiesta; somme, rapporti, arrotondamenti e testi restano in Python, e le risposte sono identiche a prima. **DuckDB affianca pandas, non lo sostituisce**: il pandas agent (`/analizza`) resta su pandas e sulla sua copia dei dati, e pulizia e validazione restano in pandas. Per questo **il guadagno è nel tempo degli strumenti fissi, che non cresce più con la copia dei dati, e non nella memoria**, che anzi aumenta un po' (la tabella DuckDB si aggiunge ai dati in pandas). **Dove DuckDB non conviene:** con i dati attuali (1×) `/briefing`, `/soglie` e `/confronto` sono più lenti di prima; i numeri sono nella prima tabella. I numeri sono diversi da quelli del confronto tra motori più in basso, che misurava le alternative una al posto dell'altra (DuckDB senza pandas in memoria).

## Come sono fatti i dataset

`data/dati_negozi.csv` duplicato 1, 10, 50 e 100 volte. Ogni copia ha negozi nuovi (copia 2: NEG07–NEG12, copia 3: NEG13–NEG18, ...) e le stesse date, e resta sporca come l'originale (nomi dei negozi incoerenti, tre formati di data, duplicati), così la pulizia lavora davvero. La validazione usa gli stessi controlli del data agent, con l'elenco dei negozi ammessi esteso a quelli generati.

Tempo: mediana di 5 ripetizioni, fatte a rotazione su tutte le dimensioni (così un cambio di velocità della CPU durante la misura colpisce tutte le dimensioni allo stesso modo). Memoria: picco misurato con `tracemalloc` in un'esecuzione a parte (la memoria allocata durante l'operazione). Come nel servizio, briefing, soglie e confronto leggono dalla tabella DuckDB e l'analisi pandas lavora sulla copia dei dati, con lo scenario "tranquilla" (oggi 1/9/2026, NEG01; soglie sulla settimana 24–30 agosto, confronto su agosto 2026).

| Dimensione | Righe del CSV | Righe dopo la pulizia | Negozi | DataFrame pulito | Dati in bytes (pickle) | Tabella DuckDB |
|---|---:|---:|---:|---:|---:|---:|
| 1× | 4.375 | 4.332 | 6 | 1,0 MB | 0,6 MB | 1,3 MB |
| 10× | 43.750 | 43.320 | 60 | 10,2 MB | 6,2 MB | 12,3 MB |
| 50× | 218.750 | 216.600 | 300 | 51,3 MB | 31,3 MB | 41,8 MB |
| 100× | 437.500 | 433.200 | 600 | 102,8 MB | 62,7 MB | 84,3 MB |

## Sistema

- PC: ASUSTeK COMPUTER INC. ASUS Vivobook 16 X1605VAPBF_F1605VA
- Processore: Intel(R) Core(TM) 9 270H
- Memoria: 24 GB
- Sistema operativo: Windows-11-10.0.26200-SP0
- Alimentazione: alimentatore collegato
- Limitazione della CPU di Windows (EcoQoS) per i processi del benchmark: disattivata (`piena_velocita.py`): senza, dopo le prove lunghe Windows spostava il processo sui core lenti e i tempi salivano fino a 4 volte
- Python 3.14.7, pandas 3.0.5, numpy 2.5.3, DuckDB 2.0.1, SQLite 3.50.4

## Endpoint veri: prima e dopo DuckDB

Gli endpoint del data agent `/briefing`, `/soglie` e `/confronto`, chiamati con il TestClient di FastAPI (stesso codice del servizio, senza rete), scenario "tranquilla". **Prima**: il codice tutto su pandas del commit `76b4acf` (senza la libreria DuckDB), che a ogni richiesta copia tutti i dati. **Dopo**: il codice attuale, che legge le righe dalla tabella DuckDB in memoria. Ogni versione gira in un processo nuovo, 3 volte a rotazione con l'altra versione e le altre dimensioni, ognuna con 5 richieste per endpoint; mediana delle mediane (tra parentesi minimo e massimo). Il tempo comprende tutto l'endpoint (selezione, calcoli, testo; per il briefing anche il disegno del grafico). **Le risposte di prima e dopo sono state controllate: identiche** a ogni dimensione.

| Endpoint | Dimensione | Prima | Dopo | Rapporto |
|---|---|---:|---:|---|
| `/briefing` | 1× | 88,6 ms (84,7–158,8) | 100,3 ms (97,3–125,8) | **1,13× più lento** |
| `/briefing` | 10× | 134,9 ms (129,0–159,5) | 104,7 ms (98,0–141,9) | 1,29× più veloce |
| `/briefing` | 50× | 337,6 ms (327,0–371,0) | 102,1 ms (98,8–126,3) | 3,31× più veloce |
| `/briefing` | 100× | 600,1 ms (583,4–631,9) | 107,5 ms (98,5–124,4) | 5,58× più veloce |
| `/soglie` | 1× | 12,3 ms (11,6–30,9) | 13,9 ms (12,7–44,4) | **1,13× più lento** |
| `/soglie` | 10× | 52,6 ms (50,7–65,6) | 13,6 ms (13,0–15,0) | 3,87× più veloce |
| `/soglie` | 50× | 242,5 ms (236,4–274,6) | 13,8 ms (13,0–42,3) | 17,55× più veloce |
| `/soglie` | 100× | 481,7 ms (473,4–509,1) | 13,7 ms (13,2–42,8) | 35,04× più veloce |
| `/confronto` | 1× | 11,0 ms (10,3–34,8) | 11,3 ms (10,5–31,6) | **1,03× più lento** |
| `/confronto` | 10× | 60,1 ms (57,9–80,8) | 34,6 ms (32,5–38,5) | 1,74× più veloce |
| `/confronto` | 50× | 283,0 ms (277,2–302,2) | 137,5 ms (130,4–206,6) | 2,06× più veloce |
| `/confronto` | 100× | 573,3 ms (550,5–661,1) | 265,0 ms (254,9–344,7) | 2,16× più veloce |

Avvio dei dati nel data agent (lettura, validazione, pulizia; dopo anche la creazione della tabella DuckDB):

| Dimensione | Prima | Dopo | Differenza |
|---|---:|---:|---:|
| 1× | 0,05 s | 0,08 s | +0,03 s |
| 10× | 0,24 s | 0,30 s | +0,06 s |
| 50× | 1,17 s | 1,25 s | +0,08 s |
| 100× | 2,35 s | 2,45 s | +0,10 s |

![Tempo degli endpoint prima e dopo DuckDB, per dimensione](benchmark_endpoint.png)

## Docker con i limiti del piano gratuito di Render

Misurato da `data_agent/benchmark/misura_docker.py` il 26/11/2026, con i dati attuali (1×): contenitore con 512 MB di memoria e 0,1 CPU, 3 avvii per versione a rotazione (mediana). Avvio: dal `docker run` alla prima risposta `ok` di `/api/health`. Picco: il massimo di memoria del contenitore (`memory.peak` del cgroup, tutto il contenitore: ChromaDB, data agent e back end) subito dopo l'avvio e dopo 5 richieste a ciascuno degli strumenti fissi, fatte dentro il contenitore direttamente al data agent. ChromaDB già indicizzato e montato nel contenitore, chiave OpenAI finta: nessuna chiamata a OpenAI.

| | Prima | Dopo | Differenza |
|---|---:|---:|---:|
| Avvio (fino a `/api/health` ok) | 58 s | 65 s | +6 s |
| Memoria dopo l'avvio (picco) | 281 MB | 287 MB | +5 MB |
| Picco di memoria dopo le richieste | 297 MB | 304 MB | +8 MB |
| Dimensione dell'immagine | 325 MB | 349 MB | +25 MB |
| `/briefing` con 0,1 CPU (mediana) | 1.705 ms | 2.205 ms | +500 ms |
| `/soglie` con 0,1 CPU (mediana) | 292 ms | 304 ms | +12 ms |
| `/confronto` con 0,1 CPU (mediana) | 207 ms | 292 ms | +85 ms |

Avvio per avvio (in ordine): prima 50 s / 297 MB, 58 s / 297 MB, 66 s / 291 MB; dopo 76 s / 304 MB, 65 s / 306 MB, 65 s / 304 MB.

## /analizza: codice del pandas agent nel processo separato

Misurato da `data_agent/benchmark/misura_analisi.py` il 02/12/2026, con i dati attuali (1×). **Prima**: commit `d5f6fd0`, il codice scritto dall'agente gira nel processo del data agent. **Dopo**: il codice gira in un processo separato (`esecutore.py`), avviato all'inizio dell'analisi. Un'analisi tipica: 3 chiamate al modello e 2 passi di codice, con un finto OpenAI (nessuna chiamata vera). Due condizioni: il finto modello risponde subito (si vede tutto il costo in più, caso peggiore) oppure dopo 2 s per ogni risposta (un'ipotesi realistica: l'avvio del processo si sovrappone all'attesa della prima risposta). Le risposte di prima e dopo sono identiche.

| Dove | Modello | Prima | Dopo | Differenza |
|---|---|---:|---:|---:|
| PC (3 processi per versione a rotazione, 8 analisi ciascuno) | risponde subito | 96 ms | 394 ms | **+298 ms** |
| PC (3 processi per versione a rotazione, 8 analisi ciascuno) | 2 s per risposta | 6.096 ms | 6.118 ms | **+22 ms** |
| Docker, 512 MB e 0,1 CPU (3 avvii per versione, 3 analisi ciascuno) | risponde subito | 996 ms | 7.298 ms | **+6.302 ms** |
| Docker, 512 MB e 0,1 CPU (3 avvii per versione, 3 analisi ciascuno) | 2 s per risposta | 6.517 ms | 10.195 ms | **+3.679 ms** |

Avvio del contenitore: prima 92 s, dopo 87 s (mediana). `memory.peak` del contenitore dopo l'avvio e 6 analisi, avvio per avvio: prima 334 MB, 446 MB, 512 MB; dopo 512 MB, 512 MB, 416 MB. **Questo numero non dice quanta memoria usano i processi**: comprende la cache dei file (librerie lette dal disco), che il kernel libera quando serve, e arriva al limite di 512 MB anche prima della modifica.

Per questo una misura a parte, un avvio per versione con le stesse analisi: la memoria dei processi senza la cache dei file (`anon` di `memory.stat`, campionata ogni mezzo secondo) e gli eventi di memoria del contenitore (`memory.events`).

| | Prima | Dopo |
|---|---:|---:|
| Memoria dei processi, massimo (anon) | 300 MB | 338 MB |
| Processi chiusi dal kernel per memoria (`oom_kill`) | 0 | 0 |
| Volte al limite di memoria (`max`) | 0 | 1.038 |
| Analisi con il codice fermato da un limite | 0 | 0 |

## Operazioni del codice attuale: tempo (mediana)

Mediana delle ripetizioni; tra parentesi il minimo e il massimo.

| Operazione | 1× (4.375 righe) | 10× (43.750 righe) | 50× (218.750 righe) | 100× (437.500 righe) |
|---|---:|---:|---:|---:|
| Caricamento e pulizia | 0,038 s (0,037–0,040) | 0,217 s (0,213–0,223) | 1,044 s (1,037–1,057) | 2,070 s (2,062–2,079) |
| Validazione | 0,003 s (0,003–0,003) | 0,013 s (0,013–0,014) | 0,062 s (0,060–0,070) | 0,119 s (0,117–0,122) |
| Creazione della tabella DuckDB | 0,027 s (0,026–0,027) | 0,044 s (0,041–0,045) | 0,073 s (0,068–0,077) | 0,106 s (0,103–0,111) |
| Copia dei dati per il pandas agent | 0,004 s (0,003–0,004) | 0,019 s (0,019–0,020) | 0,090 s (0,087–0,092) | 0,182 s (0,180–0,183) |
| Briefing | 0,095 s (0,093–0,114) | 0,095 s (0,094–0,099) | 0,097 s (0,096–0,098) | 0,096 s (0,095–0,098) |
| Controllo delle soglie | 0,007 s (0,006–0,007) | 0,007 s (0,007–0,007) | 0,007 s (0,006–0,007) | 0,007 s (0,006–0,007) |
| Confronto tra negozi | 0,009 s (0,009–0,010) | 0,032 s (0,030–0,033) | 0,127 s (0,125–0,130) | 0,246 s (0,239–0,256) |
| Tasso di scarto mensile per reparto | 0,003 s (0,002–0,003) | 0,005 s (0,005–0,005) | 0,014 s (0,014–0,015) | 0,025 s (0,025–0,026) |

## Operazioni del codice attuale: picco di memoria (tracemalloc)

| Operazione | 1× (4.375 righe) | 10× (43.750 righe) | 50× (218.750 righe) | 100× (437.500 righe) |
|---|---:|---:|---:|---:|
| Caricamento e pulizia | 2,1 MB | 20,8 MB | 103,8 MB | 207,7 MB |
| Validazione | 0,4 MB | 3,8 MB | 21,9 MB | 43,8 MB |
| Creazione della tabella DuckDB | 0,1 MB | 0,4 MB | 1,7 MB | 3,3 MB |
| Copia dei dati per il pandas agent | 1,6 MB | 16,1 MB | 80,3 MB | 160,7 MB |
| Briefing | 1,5 MB | 1,5 MB | 1,5 MB | 1,5 MB |
| Controllo delle soglie | 0,7 MB | 0,7 MB | 0,7 MB | 0,7 MB |
| Confronto tra negozi | 0,7 MB | 1,4 MB | 6,2 MB | 12,0 MB |
| Tasso di scarto mensile per reparto | 0,4 MB | 3,7 MB | 21,3 MB | 42,6 MB |

## Per richiesta (pandas agent: copia dei dati + operazione; strumenti fissi: solo l'operazione)

| Richiesta | 1× | 10× | 50× | 100× |
|---|---:|---:|---:|---:|
| Briefing | 0,09 s · 2 MB | 0,10 s · 2 MB | 0,10 s · 2 MB | 0,10 s · 2 MB |
| Controllo delle soglie | 0,01 s · 1 MB | 0,01 s · 1 MB | 0,01 s · 1 MB | 0,01 s · 1 MB |
| Confronto tra negozi | 0,01 s · 1 MB | 0,03 s · 1 MB | 0,13 s · 6 MB | 0,25 s · 12 MB |
| Tasso di scarto mensile (pandas agent) | 0,01 s · 2 MB | 0,02 s · 20 MB | 0,10 s · 102 MB | 0,21 s · 203 MB |
| *All'avvio: caricamento, pulizia, validazione e tabella DuckDB* | 0,07 s · 2 MB | 0,27 s · 21 MB | 1,18 s · 104 MB | 2,30 s · 208 MB |

## Grafico

![Tempo e picco di memoria per operazione e dimensione](benchmark.png)

Le linee tratteggiate sono le soglie di 1 secondo e 512 MB. Scala logaritmica su entrambi gli assi: una retta con pendenza 1 vuol dire tempo (o memoria) proporzionale alle righe.

## Confronto con DuckDB e SQLite

Il confronto fatto **prima** di introdurre DuckDB, per decidere: le stesse domande con tre motori, **uno al posto dell'altro**, ognuno in un **processo Python nuovo** che carica le stesse librerie del data agent (pandas, matplotlib, LangChain, FastAPI): così la memoria del processo è quella complessiva (librerie + dati + motore), non solo quella allocata da un'operazione. Il data agent di oggi non è nessuna delle tre colonne: usa DuckDB per gli strumenti fissi **accanto** a pandas, che resta per il pandas agent (i numeri veri sono nella sezione "Endpoint veri" sopra).

- **pandas (copia a ogni richiesta)**: all'avvio legge il CSV, lo pulisce e tiene i dati in memoria in bytes; a ogni richiesta fa una copia dei dati e poi la query (come il data agent prima di DuckDB, e come oggi il pandas agent di `/analizza`).
- **DuckDB** e **SQLite**: i dati puliti si scrivono una volta in un file di database (quando cambia il CSV); all'avvio il servizio apre il file; a ogni richiesta esegue solo la query. SQLite ha un indice su (negozio, data); DuckDB legge per colonne e non ne ha bisogno. Senza pandas in memoria: per questo qui DuckDB risparmia anche memoria, cosa che nel data agent (dove affianca pandas) non succede.

Query (`data_agent/benchmark/query_motori.py`), l'accesso ai dati che pesa a ogni richiesta: righe di NEG01 dal 3 al 31 agosto 2026 (la finestra che usano briefing e controllo soglie), tassi di scarto per reparto di ogni negozio ad agosto 2026 (confronto tra negozi), tasso di scarto mensile per reparto. La logica Python che viene dopo (soglie del manuale, giorni consecutivi, testi) sarebbe uguale con qualsiasi motore: il suo costo è nelle tabelle sopra. **I risultati dei tre motori sono stati controllati: coincidono** per ogni query e ogni dimensione (altrimenti il benchmark si ferma).

Tempo: ogni motore gira in 3 processi nuovi, a rotazione con gli altri motori e le altre dimensioni, ognuno con 5 ripetizioni delle query; mediana delle mediane (tra parentesi minimo e massimo di tutte le ripetizioni). Memoria: mediana dei processi; RSS del processo (psutil). Il picco è il massimo dall'avvio del processo (peak working set su Windows, ru_maxrss su Linux).

### Tempo per richiesta

| Query | Motore | 1× | 10× | 50× | 100× |
|---|---|---:|---:|---:|---:|
| Righe di un negozio in 4 settimane | pandas (copia a ogni richiesta) | 0,004 s (0,004–0,006) | 0,026 s (0,026–0,056) | 0,132 s (0,128–0,139) | 0,268 s (0,263–0,276) |
| Righe di un negozio in 4 settimane | DuckDB | 0,001 s (0,001–0,005) | 0,002 s (0,001–0,005) | 0,002 s (0,002–0,006) | 0,002 s (0,002–0,006) |
| Righe di un negozio in 4 settimane | SQLite | 0,001 s (0,001–0,002) | 0,001 s (0,001–0,002) | 0,001 s (0,001–0,002) | 0,001 s (0,001–0,002) |
| Confronto tra negozi su un mese | pandas (copia a ogni richiesta) | 0,006 s (0,005–0,010) | 0,027 s (0,027–0,039) | 0,127 s (0,125–0,131) | 0,255 s (0,251–0,261) |
| Confronto tra negozi su un mese | DuckDB | 0,002 s (0,002–0,010) | 0,003 s (0,002–0,009) | 0,003 s (0,003–0,006) | 0,003 s (0,003–0,006) |
| Confronto tra negozi su un mese | SQLite | 0,000 s (0,000–0,001) | 0,003 s (0,003–0,006) | 0,016 s (0,015–0,017) | 0,032 s (0,031–0,034) |
| Tasso di scarto mensile per reparto | pandas (copia a ogni richiesta) | 0,006 s (0,005–0,012) | 0,026 s (0,026–0,058) | 0,124 s (0,119–0,127) | 0,249 s (0,240–0,255) |
| Tasso di scarto mensile per reparto | DuckDB | 0,002 s (0,002–0,004) | 0,005 s (0,005–0,007) | 0,010 s (0,010–0,012) | 0,011 s (0,010–0,013) |
| Tasso di scarto mensile per reparto | SQLite | 0,002 s (0,002–0,003) | 0,028 s (0,027–0,091) | 0,138 s (0,131–0,152) | 0,320 s (0,312–0,331) |

### Memoria complessiva del processo

Dopo gli import (librerie del data agent) / dopo l'avvio (dati pronti) / **picco**.

| Motore | 1× | 10× | 50× | 100× |
|---|---:|---:|---:|---:|
| pandas (copia a ogni richiesta) | 192 / 198 / **199** MB | 193 / 205 / **220** MB | 193 / 232 / **317** MB | 192 / 268 / **437** MB |
| DuckDB | 197 / 221 / **231** MB | 197 / 221 / **232** MB | 197 / 221 / **240** MB | 197 / 220 / **243** MB |
| SQLite | 193 / 193 / **195** MB | 192 / 193 / **199** MB | 193 / 193 / **199** MB | 193 / 193 / **199** MB |

### Avvio del servizio e preparazione dei dati

| | 1× | 10× | 50× | 100× |
|---|---:|---:|---:|---:|
| Avvio, pandas (copia a ogni richiesta) | 0,04 s | 0,24 s | 1,09 s | 2,17 s |
| Avvio, DuckDB | 0,03 s | 0,03 s | 0,03 s | 0,03 s |
| Avvio, SQLite | 0,00 s | 0,00 s | 0,00 s | 0,00 s |
| Preparazione del file DuckDB (una volta) | 0,05 s · 0,5 MB | 0,10 s · 1,5 MB | 0,24 s · 6,5 MB | 0,43 s · 12,5 MB |
| Preparazione del file SQLite (una volta) | 0,03 s · 0,8 MB | 0,17 s · 7,5 MB | 0,81 s · 37,9 MB | 1,61 s · 76,0 MB |

![Tempo per query e memoria complessiva, pandas, DuckDB e SQLite](benchmark_motori.png)

## Conclusioni

Soglie: **1 secondo** per una richiesta (un'attesa dell'utente) e **512 MB** di memoria (il limite del piano gratuito di Render). Come nel servizio: un'analisi del pandas agent costa la copia dei dati più l'operazione, gli strumenti fissi solo l'operazione (leggono dalla tabella DuckDB); caricamento, pulizia, validazione e creazione della tabella si fanno una volta sola all'avvio e non sono un'attesa dell'utente, quindi si valutano a parte.

**DuckDB negli strumenti fissi: cosa cambia sugli endpoint veri.**
- 1× (4.375 righe): `/briefing` 88,6 → 100,3 ms (**1,13× più lento**); `/soglie` 12,3 → 13,9 ms (**1,13× più lento**); `/confronto` 11,0 → 11,3 ms (**1,03× più lento**).
- 10× (43.750 righe): `/briefing` 134,9 → 104,7 ms (1,29× più veloce); `/soglie` 52,6 → 13,6 ms (3,87× più veloce); `/confronto` 60,1 → 34,6 ms (1,74× più veloce).
- 50× (218.750 righe): `/briefing` 337,6 → 102,1 ms (3,31× più veloce); `/soglie` 242,5 → 13,8 ms (17,55× più veloce); `/confronto` 283,0 → 137,5 ms (2,06× più veloce).
- 100× (437.500 righe): `/briefing` 600,1 → 107,5 ms (5,58× più veloce); `/soglie` 481,7 → 13,7 ms (35,04× più veloce); `/confronto` 573,3 → 265,0 ms (2,16× più veloce).
- **Dove DuckDB non conviene:** `/briefing` a 1×; `/soglie` a 1×; `/confronto` a 1×. Con pochi dati la copia di tutti i dati costa pochi millisecondi, mentre ogni selezione DuckDB ha un costo fisso (preparazione della query, conversione del risultato in DataFrame, ripristino dei tipi delle colonne) che non scende sotto qualche millisecondo; il briefing fa più selezioni (serie giornaliera, KPI, eccedenze, totali mensili) al posto di una sola copia.
- A 1× le differenze tra prima e dopo vanno da +0,4 a +11,7 ms per richiesta: con i dati di oggi DuckDB non dà un guadagno. Il vantaggio compare quando i dati crescono, perché il costo della copia di tutti i dati cresce con le righe e quello della selezione molto meno.
- Con DuckDB nessun endpoint supera 1 s fino a 100×.
- L'avvio dei dati costa di più con DuckDB (si crea anche la tabella): 0,05 → 0,08 s a 1×, 2,35 → 2,45 s a 100×. Si paga una volta, all'avvio.
- **In Docker con i limiti di Render** (0,1 CPU, 512 MB, dati attuali 1×): avvio 58 → 65 s, picco di memoria 297 → 304 MB, immagine 325 → 349 MB, `/briefing` 1.705 → 2.205 ms, `/soglie` 292 → 304 ms e `/confronto` 207 → 292 ms. Con i dati di oggi, in produzione DuckDB è un costo in tutte le misure, anche se piccolo rispetto al limite di 512 MB.
- DuckDB affianca pandas, non lo sostituisce: il pandas agent (`/analizza`) continua a usare la copia dei dati in pandas, quindi il processo tiene in memoria sia i dati in bytes sia la tabella DuckDB. Il guadagno è nel tempo degli strumenti fissi, non nella memoria; per questo i numeri sono diversi dal confronto tra motori più in basso, che misurava le due alternative una al posto dell'altra.

**Tempo per richiesta (codice attuale).**
- **Briefing**: sotto 1 s fino a 100× (0,10 s).
- **Controllo delle soglie**: sotto 1 s fino a 100× (0,01 s).
- **Confronto tra negozi**: sotto 1 s fino a 100× (0,25 s).
- **Tasso di scarto mensile (pandas agent)**: sotto 1 s fino a 100× (0,21 s).
- Il briefing costa 0,09 s a 1× e 0,10 s a 100× (comprende il disegno del grafico): legge da DuckDB solo le righe del negozio.
- La copia dei dati per ogni analisi del pandas agent cresce con le righe: da 0,004 s a 0,18 s (51 volte, per 100 volte le righe). Gli strumenti fissi non la pagano più.

**All'avvio.**
- Caricamento, pulizia, validazione e creazione della tabella DuckDB: 0,07 s a 1×, 0,27 s a 10×, 1,2 s a 50×, 2,3 s a 100×. Il servizio è pronto solo dopo. La sola tabella DuckDB: 0,027 s a 1×, 0,044 s a 10×, 0,073 s a 50×, 0,106 s a 100×.

**Memoria.**
- A 100× il picco più alto è all'avvio (208 MB, caricamento e pulizia). Durante una richiesta restano sempre in memoria i dati puliti in bytes per il pandas agent (63 MB) e la tabella DuckDB (84 MB, misurata con `duckdb_memory()`), più l'operazione (fino a 203 MB, l'analisi con la sua copia), cioè 350 MB.
- Tabella DuckDB in memoria per dimensione: 1,3 MB a 1×, 12,3 MB a 10×, 41,8 MB a 50×, 84,3 MB a 100×. È memoria in più rispetto a prima: DuckDB affianca pandas, non lo sostituisce.
- Nessuna di queste misure supera 512 MB fino a 100×.
- Queste cifre (tracemalloc) non comprendono la memoria già occupata dal processo, né quella che DuckDB alloca fuori da Python (per questo la tabella è misurata a parte); la memoria complessiva è misurata nel confronto tra motori e, per il contenitore intero, nella prova in Docker.

**DuckDB o SQLite al posto di pandas (dal confronto diretto, una alternativa al posto dell'altra).**
- 1× (4.375 righe): query più lenta per richiesta pandas (copia a ogni richiesta) 0,006 s, DuckDB 0,002 s, SQLite 0,002 s; memoria al picco pandas (copia a ogni richiesta) 199 MB, DuckDB 231 MB, SQLite 195 MB.
- 10× (43.750 righe): query più lenta per richiesta pandas (copia a ogni richiesta) 0,027 s, DuckDB 0,005 s, SQLite 0,028 s; memoria al picco pandas (copia a ogni richiesta) 220 MB, DuckDB 232 MB, SQLite 199 MB.
- 50× (218.750 righe): query più lenta per richiesta pandas (copia a ogni richiesta) 0,132 s, DuckDB 0,010 s, SQLite 0,138 s; memoria al picco pandas (copia a ogni richiesta) 317 MB, DuckDB 240 MB, SQLite 199 MB.
- 100× (437.500 righe): query più lenta per richiesta pandas (copia a ogni richiesta) 0,268 s, DuckDB 0,011 s, SQLite 0,320 s; memoria al picco pandas (copia a ogni richiesta) 437 MB, DuckDB 243 MB, SQLite 199 MB.
- A 100× la query più lenta con DuckDB è 25 volte più veloce che con pandas (0,011 s contro 0,268 s), e il processo usa 194 MB in meno al picco.
- Da 1× a 100× (100 volte le righe) la query più lenta passa con pandas (copia a ogni richiesta) da 0,006 a 0,268 s (48 volte), con DuckDB da 0,002 a 0,011 s (4 volte), con SQLite da 0,002 a 0,320 s (191 volte): con pandas il costo cresce con i dati, perché ogni richiesta copia tutti i dati.
- Memoria al picco a 100×, rispetto ai 512 MB di Render: pandas (copia a ogni richiesta) 437 MB (85%), DuckDB 243 MB (47%), SQLite 199 MB (39%). Già le librerie del data agent, prima dei dati, occupano 192 MB.
- Con pandas nessuna query supera 1 s e il processo resta sotto 512 MB fino a 100×; DuckDB è più veloce, e il tempo di pandas cresce con i dati.
- Il costo di DuckDB in questo confronto: preparare il file quando cambia il CSV (0,4 s e 12,5 MB a 100×) e riscrivere in SQL l'accesso ai dati. Nel data agent la tabella DuckDB è invece in memoria, creata all'avvio dai dati già puliti in pandas.

Limiti di queste misure: i tempi sono del PC indicato sopra; il piano gratuito di Render ha 0,1 CPU, misurato solo nella prova in Docker (con i dati attuali, 1×). Su un portatile i tempi cambiano anche tra un'esecuzione e l'altra (frequenza della CPU, alimentazione, altri programmi): contano l'ordine di grandezza e le soglie, non il millesimo di secondo. tracemalloc conta la memoria allocata da Python e numpy durante l'operazione; la RSS del confronto tra motori è la memoria dell'intero processo.
