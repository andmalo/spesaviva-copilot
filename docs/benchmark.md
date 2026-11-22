# Benchmark delle prestazioni (parte pandas del data agent, confronto con DuckDB e SQLite)

Generato da `data_agent/benchmark/benchmark.py` il 22/11/2026 alle 13:18, in 3,4 minuti. Nessuna chiamata a OpenAI: si misura solo la parte dei dati.

## Come sono fatti i dataset

`data/dati_negozi.csv` duplicato 1, 10, 50 e 100 volte. Ogni copia ha negozi nuovi (copia 2: NEG07–NEG12, copia 3: NEG13–NEG18, ...) e le stesse date, e resta sporca come l'originale (nomi dei negozi incoerenti, tre formati di data, duplicati), così la pulizia lavora davvero. La validazione usa gli stessi controlli del data agent, con l'elenco dei negozi ammessi esteso a quelli generati.

Tempo: mediana di 5 ripetizioni, fatte a rotazione su tutte le dimensioni (così un cambio di velocità della CPU durante la misura colpisce tutte le dimensioni allo stesso modo). Memoria: picco misurato con `tracemalloc` in un'esecuzione a parte (la memoria allocata durante l'operazione). Le operazioni dopo la copia lavorano sulla copia per la richiesta, come nel servizio, con lo scenario "tranquilla" (oggi 1/9/2026, NEG01; soglie sulla settimana 24–30 agosto, confronto su agosto 2026).

| Dimensione | Righe del CSV | Righe dopo la pulizia | Negozi | DataFrame pulito | Dati in bytes (pickle) |
|---|---:|---:|---:|---:|---:|
| 1× | 4.375 | 4.332 | 6 | 1,0 MB | 0,6 MB |
| 10× | 43.750 | 43.320 | 60 | 10,2 MB | 6,2 MB |
| 50× | 218.750 | 216.600 | 300 | 51,3 MB | 31,3 MB |
| 100× | 437.500 | 433.200 | 600 | 102,8 MB | 62,7 MB |

## Sistema

- PC: ASUSTeK COMPUTER INC. ASUS Vivobook 16 X1605VAPBF_F1605VA
- Processore: Intel(R) Core(TM) 9 270H
- Memoria: 24 GB
- Sistema operativo: Windows-11-10.0.26200-SP0
- Alimentazione: alimentatore collegato
- Python 3.14.7, pandas 3.0.5, numpy 2.5.3, DuckDB 2.0.0, SQLite 3.50.4

## Tempo (mediana)

Mediana delle ripetizioni; tra parentesi il minimo e il massimo.

| Operazione | 1× (4.375 righe) | 10× (43.750 righe) | 50× (218.750 righe) | 100× (437.500 righe) |
|---|---:|---:|---:|---:|
| Caricamento e pulizia | 0,040 s (0,040–0,044) | 0,243 s (0,238–0,250) | 1,192 s (1,170–1,245) | 2,351 s (2,328–2,409) |
| Validazione | 0,003 s (0,003–0,003) | 0,013 s (0,013–0,014) | 0,069 s (0,068–0,074) | 0,140 s (0,129–0,145) |
| Copia dei dati per una richiesta | 0,004 s (0,004–0,004) | 0,019 s (0,019–0,020) | 0,099 s (0,097–0,106) | 0,202 s (0,197–0,226) |
| Briefing | 0,082 s (0,082–0,104) | 0,111 s (0,109–0,121) | 0,248 s (0,239–0,262) | 0,412 s (0,401–0,461) |
| Controllo delle soglie | 0,004 s (0,004–0,004) | 0,016 s (0,016–0,020) | 0,076 s (0,071–0,081) | 0,148 s (0,144–0,154) |
| Confronto tra negozi | 0,006 s (0,006–0,006) | 0,037 s (0,035–0,043) | 0,183 s (0,179–0,189) | 0,361 s (0,359–0,402) |
| Tasso di scarto mensile per reparto | 0,003 s (0,003–0,003) | 0,005 s (0,005–0,006) | 0,014 s (0,014–0,015) | 0,028 s (0,027–0,031) |

## Picco di memoria (tracemalloc)

| Operazione | 1× (4.375 righe) | 10× (43.750 righe) | 50× (218.750 righe) | 100× (437.500 righe) |
|---|---:|---:|---:|---:|
| Caricamento e pulizia | 2,1 MB | 20,8 MB | 103,8 MB | 207,7 MB |
| Validazione | 0,4 MB | 3,8 MB | 21,9 MB | 43,8 MB |
| Copia dei dati per una richiesta | 1,6 MB | 16,1 MB | 80,3 MB | 160,7 MB |
| Briefing | 0,9 MB | 3,8 MB | 18,8 MB | 37,6 MB |
| Controllo delle soglie | 0,4 MB | 3,8 MB | 18,8 MB | 37,6 MB |
| Confronto tra negozi | 0,4 MB | 3,8 MB | 18,8 MB | 37,6 MB |
| Tasso di scarto mensile per reparto | 0,4 MB | 3,7 MB | 21,3 MB | 42,6 MB |

## Per richiesta (copia dei dati + operazione)

| Richiesta (copia + operazione) | 1× | 10× | 50× | 100× |
|---|---:|---:|---:|---:|
| Briefing | 0,09 s · 3 MB | 0,13 s · 20 MB | 0,35 s · 99 MB | 0,61 s · 198 MB |
| Controllo delle soglie | 0,01 s · 2 MB | 0,04 s · 20 MB | 0,17 s · 99 MB | 0,35 s · 198 MB |
| Confronto tra negozi | 0,01 s · 2 MB | 0,06 s · 20 MB | 0,28 s · 99 MB | 0,56 s · 198 MB |
| Tasso di scarto mensile | 0,01 s · 2 MB | 0,02 s · 20 MB | 0,11 s · 102 MB | 0,23 s · 203 MB |
| *All'avvio: caricamento, pulizia e validazione* | 0,04 s · 2 MB | 0,26 s · 21 MB | 1,26 s · 104 MB | 2,49 s · 208 MB |

## Grafico

![Tempo e picco di memoria per operazione e dimensione](benchmark.png)

Le linee tratteggiate sono le soglie di 1 secondo e 512 MB. Scala logaritmica su entrambi gli assi: una retta con pendenza 1 vuol dire tempo (o memoria) proporzionale alle righe.

## Confronto con DuckDB e SQLite

Le stesse domande con tre motori, ognuno in un **processo Python nuovo** che carica le stesse librerie del data agent (pandas, matplotlib, LangChain, FastAPI): così la memoria del processo è quella complessiva (librerie + dati + motore), non solo quella allocata da un'operazione.

- **pandas (come oggi)**: all'avvio legge il CSV, lo pulisce e tiene i dati in memoria in bytes; a ogni richiesta fa una copia dei dati e poi la query (`data_agent/app.py`).
- **DuckDB** e **SQLite**: i dati puliti si scrivono una volta in un file di database (quando cambia il CSV); all'avvio il servizio apre il file; a ogni richiesta esegue solo la query. SQLite ha un indice su (negozio, data); DuckDB legge per colonne e non ne ha bisogno.

Query (`data_agent/benchmark/query_motori.py`), l'accesso ai dati che pesa a ogni richiesta: righe di NEG01 dal 3 al 31 agosto 2026 (la finestra che usano briefing e controllo soglie), tassi di scarto per reparto di ogni negozio ad agosto 2026 (confronto tra negozi), tasso di scarto mensile per reparto. La logica Python che viene dopo (soglie del manuale, giorni consecutivi, testi) sarebbe uguale con qualsiasi motore: il suo costo è nelle tabelle sopra. **I risultati dei tre motori sono stati controllati: coincidono** per ogni query e ogni dimensione (altrimenti il benchmark si ferma).

Tempo: ogni motore gira in 3 processi nuovi, a rotazione con gli altri motori e le altre dimensioni, ognuno con 5 ripetizioni delle query; mediana delle mediane (tra parentesi minimo e massimo di tutte le ripetizioni). Memoria: mediana dei processi; RSS del processo (psutil). Il picco è il massimo dall'avvio del processo (peak working set su Windows, ru_maxrss su Linux).

### Tempo per richiesta

| Query | Motore | 1× | 10× | 50× | 100× |
|---|---|---:|---:|---:|---:|
| Righe di un negozio in 4 settimane | pandas (come oggi) | 0,004 s (0,004–0,005) | 0,030 s (0,028–0,034) | 0,162 s (0,153–0,217) | 0,312 s (0,299–0,407) |
| Righe di un negozio in 4 settimane | DuckDB | 0,002 s (0,001–0,003) | 0,002 s (0,002–0,004) | 0,002 s (0,002–0,006) | 0,003 s (0,003–0,007) |
| Righe di un negozio in 4 settimane | SQLite | 0,001 s (0,001–0,001) | 0,001 s (0,001–0,002) | 0,001 s (0,001–0,002) | 0,001 s (0,001–0,002) |
| Confronto tra negozi su un mese | pandas (come oggi) | 0,006 s (0,006–0,008) | 0,031 s (0,029–0,035) | 0,154 s (0,149–0,198) | 0,296 s (0,280–0,389) |
| Confronto tra negozi su un mese | DuckDB | 0,003 s (0,002–0,007) | 0,003 s (0,003–0,008) | 0,004 s (0,003–0,007) | 0,005 s (0,004–0,011) |
| Confronto tra negozi su un mese | SQLite | 0,001 s (0,000–0,001) | 0,004 s (0,003–0,005) | 0,018 s (0,016–0,020) | 0,038 s (0,034–0,061) |
| Tasso di scarto mensile per reparto | pandas (come oggi) | 0,006 s (0,006–0,008) | 0,030 s (0,029–0,034) | 0,148 s (0,145–0,203) | 0,291 s (0,276–0,446) |
| Tasso di scarto mensile per reparto | DuckDB | 0,003 s (0,003–0,004) | 0,005 s (0,005–0,011) | 0,012 s (0,011–0,015) | 0,014 s (0,012–0,022) |
| Tasso di scarto mensile per reparto | SQLite | 0,002 s (0,002–0,003) | 0,031 s (0,027–0,034) | 0,143 s (0,136–0,154) | 0,349 s (0,324–0,390) |

### Memoria complessiva del processo

Dopo gli import (librerie del data agent) / dopo l'avvio (dati pronti) / **picco**.

| Motore | 1× | 10× | 50× | 100× |
|---|---:|---:|---:|---:|
| pandas (come oggi) | 193 / 198 / **199** MB | 193 / 206 / **220** MB | 192 / 232 / **316** MB | 193 / 265 / **435** MB |
| DuckDB | 197 / 220 / **231** MB | 197 / 220 / **234** MB | 197 / 220 / **240** MB | 197 / 220 / **246** MB |
| SQLite | 192 / 193 / **195** MB | 192 / 192 / **198** MB | 192 / 192 / **198** MB | 193 / 193 / **199** MB |

### Avvio del servizio e preparazione dei dati

| | 1× | 10× | 50× | 100× |
|---|---:|---:|---:|---:|
| Avvio, pandas (come oggi) | 0,05 s | 0,26 s | 1,35 s | 2,63 s |
| Avvio, DuckDB | 0,03 s | 0,03 s | 0,03 s | 0,03 s |
| Avvio, SQLite | 0,00 s | 0,00 s | 0,00 s | 0,00 s |
| Preparazione del file DuckDB (una volta) | 0,05 s · 0,5 MB | 0,09 s · 1,5 MB | 0,23 s · 6,5 MB | 0,48 s · 12,5 MB |
| Preparazione del file SQLite (una volta) | 0,02 s · 0,8 MB | 0,16 s · 7,5 MB | 0,74 s · 37,9 MB | 1,58 s · 76,0 MB |

![Tempo per query e memoria complessiva, pandas, DuckDB e SQLite](benchmark_motori.png)

## Quando cambiare tecnologia

Soglie: **1 secondo** per una richiesta (un'attesa dell'utente) e **512 MB** di memoria (il limite del piano gratuito di Render). Una richiesta costa la copia dei dati più l'operazione, come nel servizio; caricamento, pulizia e validazione si fanno una volta sola all'avvio e non sono un'attesa dell'utente, quindi si valutano a parte.

**Tempo per richiesta.**
- **Briefing**: sotto 1 s fino a 100× (0,61 s).
- **Controllo delle soglie**: sotto 1 s fino a 100× (0,35 s).
- **Confronto tra negozi**: sotto 1 s fino a 100× (0,56 s).
- **Tasso di scarto mensile**: sotto 1 s fino a 100× (0,23 s).
- Il briefing ha un costo quasi fisso: 0,08 s a 1× e 0,11 s a 10× (nel briefing c'è anche il disegno del grafico); cresce con i dati solo dopo.
- La copia dei dati per ogni richiesta cresce con le righe: da 0,004 s a 0,20 s (56 volte, per 100 volte le righe).

**All'avvio.**
- Caricamento, pulizia e validazione: 0,04 s a 1×, 0,26 s a 10×, 1,3 s a 50×, 2,5 s a 100×. Il servizio è pronto solo dopo.

**Memoria.**
- A 100× il picco più alto è all'avvio (208 MB, caricamento e pulizia). Durante una richiesta: dati puliti sempre in memoria in bytes (63 MB) più copia e operazione (fino a 203 MB), cioè 266 MB.
- Nessuna di queste misure supera 512 MB fino a 100×.
- Queste cifre (tracemalloc) non comprendono la memoria già occupata dal processo; la memoria complessiva del processo è misurata nel confronto con DuckDB e SQLite, sopra.

**Quando passare a DuckDB o SQLite (dal confronto diretto).**
- 1× (4.375 righe): query più lenta per richiesta pandas (come oggi) 0,006 s, DuckDB 0,003 s, SQLite 0,002 s; memoria al picco pandas (come oggi) 199 MB, DuckDB 231 MB, SQLite 195 MB.
- 10× (43.750 righe): query più lenta per richiesta pandas (come oggi) 0,031 s, DuckDB 0,005 s, SQLite 0,031 s; memoria al picco pandas (come oggi) 220 MB, DuckDB 234 MB, SQLite 198 MB.
- 50× (218.750 righe): query più lenta per richiesta pandas (come oggi) 0,162 s, DuckDB 0,012 s, SQLite 0,143 s; memoria al picco pandas (come oggi) 316 MB, DuckDB 240 MB, SQLite 198 MB.
- 100× (437.500 righe): query più lenta per richiesta pandas (come oggi) 0,312 s, DuckDB 0,014 s, SQLite 0,349 s; memoria al picco pandas (come oggi) 435 MB, DuckDB 246 MB, SQLite 199 MB.
- A 100× la query più lenta con DuckDB è 23 volte più veloce che con pandas (0,014 s contro 0,312 s), e il processo usa 189 MB in meno al picco.
- Da 1× a 100× (100 volte le righe) la query più lenta passa con pandas (come oggi) da 0,006 a 0,312 s (51 volte), con DuckDB da 0,003 a 0,014 s (4 volte), con SQLite da 0,002 a 0,349 s (180 volte): con pandas il costo cresce con i dati, perché ogni richiesta copia tutti i dati.
- Memoria al picco a 100×, rispetto ai 512 MB di Render: pandas (come oggi) 435 MB (85%), DuckDB 246 MB (48%), SQLite 199 MB (39%). Già le librerie del data agent, prima dei dati, occupano 193 MB.
- Con pandas nessuna query supera 1 s e il processo resta sotto 512 MB fino a 100×: per l'accesso ai dati cambiare motore non è necessario, anche se DuckDB è più veloce.
- Il costo di DuckDB: preparare il file quando cambia il CSV (0,5 s e 12,5 MB a 100×) e riscrivere in SQL l'accesso ai dati; la pulizia resta in pandas, fatta una volta prima di scrivere il file.

Limiti di queste misure: i tempi sono del PC indicato sopra; il piano gratuito di Render ha 0,1 CPU e qui non è misurato. Su un portatile i tempi cambiano anche tra un'esecuzione e l'altra (frequenza della CPU, alimentazione, altri programmi): contano l'ordine di grandezza e le soglie, non il millesimo di secondo. tracemalloc conta la memoria allocata da Python e numpy durante l'operazione; la RSS del confronto tra motori è la memoria dell'intero processo.
