"""Benchmark delle prestazioni della parte dati del data agent (nessuna chiamata a OpenAI).

Genera dataset di dimensioni crescenti duplicando data/dati_negozi.csv (1×, 10×, 50×, 100×):
ogni copia ha negozi nuovi (copia 2: NEG07-NEG12, copia 3: NEG13-NEG18, ...) e le stesse date,
e resta "sporca" come l'originale (nomi dei negozi incoerenti, tre formati di data, duplicati),
così la pulizia lavora davvero. Misura:
1. gli endpoint veri /briefing, /soglie e /confronto "prima" (commit 76b4acf, tutto su pandas, con
   la copia dei dati a ogni richiesta) e "dopo" (codice attuale, strumenti fissi su DuckDB), ogni
   versione in un processo nuovo (processo_endpoint.py), a rotazione; le risposte devono coincidere;
2. le singole operazioni del codice attuale, tempo (mediana di N ripetizioni, a rotazione su tutte
   le dimensioni) e picco di memoria (tracemalloc, in un'esecuzione a parte): caricamento e pulizia,
   validazione, creazione della tabella DuckDB, copia dei dati per il pandas agent, briefing, controllo
   delle soglie, confronto tra negozi e una tipica analisi pandas (tasso di scarto mensile per reparto);
3. pandas, DuckDB e SQLite sulle stesse query (query_motori.py), ogni motore in un processo nuovo
   (processo_motore.py) per misurare la memoria complessiva del processo.
Riporta anche la prova in Docker con i limiti di Render, se c'è risultati_docker.json (misura_docker.py).

Scrive docs/benchmark.md (tabelle, sistema, conclusioni), docs/benchmark.png, docs/benchmark_endpoint.png
e docs/benchmark_motori.png. Servono psutil (requirements-dev.txt) e git (per la versione "prima").

Uso (dalla cartella principale del progetto, con il .venv attivo):
    python data_agent/benchmark/benchmark.py
    python data_agent/benchmark/benchmark.py --fattori 1,10 --ripetizioni 3   (prova veloce)
"""

import argparse
import gc
import json
import pickle
import platform
import re
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
from datetime import date, datetime
from pathlib import Path

CARTELLA_AGENTE = Path(__file__).resolve().parent.parent
CARTELLA_PROGETTO = CARTELLA_AGENTE.parent
sys.path.insert(0, str(CARTELLA_AGENTE))

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import validazione  # noqa: E402
from briefing import confronta_negozi, controlla_soglie, prepara_briefing  # noqa: E402
from pulizia import REPARTI_SCARTI, REPARTI_VENDITE, pulisci_dati  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import query_motori as qm  # noqa: E402
from piena_velocita import disattiva_ecoqos  # noqa: E402
from database import Database  # noqa: E402
from query_motori import copia_per_richiesta  # noqa: E402

PERCORSO_CSV = CARTELLA_PROGETTO / "data" / "dati_negozi.csv"
DOCUMENTO = CARTELLA_PROGETTO / "docs" / "benchmark.md"
GRAFICO = CARTELLA_PROGETTO / "docs" / "benchmark.png"

NEGOZI_PER_COPIA = 6
LIMITE_SECONDI = 1.0
LIMITE_MB = 512  # memoria del piano gratuito di Render

# Scenario "tranquilla" della demo: oggi 1/9/2026, negozio NEG01
OGGI = date(2026, 9, 1)
IERI = date(2026, 8, 31)
NEGOZIO = "NEG01"
SETTIMANA = (date(2026, 8, 24), date(2026, 8, 30))  # ultima settimana completa
MESE = (date(2026, 8, 1), date(2026, 8, 31))        # periodo del confronto tra negozi

OPERAZIONI = [
    ("caricamento", "Caricamento e pulizia"),
    ("validazione", "Validazione"),
    ("tabella", "Creazione della tabella DuckDB"),
    ("copia", "Copia dei dati per il pandas agent"),
    ("briefing", "Briefing"),
    ("soglie", "Controllo delle soglie"),
    ("confronto", "Confronto tra negozi"),
    ("analisi", "Tasso di scarto mensile per reparto"),
]

# Palette categoriale di riferimento (skill dataviz), slot in ordine fisso; testi e griglia in toni neutri
COLORI = ["#2a78d6", "#eb6834", "#e34948", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6"]
SUPERFICIE, TESTO, TESTO_SECONDARIO, GRIGLIA = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"


# ---------------------------------------------------------------------------
# Dataset
# ---------------------------------------------------------------------------

def sposta_negozio(serie: pd.Series, copia: int) -> pd.Series:
    """Rinumera il negozio nel testo originale, mantenendone lo stile ("Negozio 1" -> "Negozio 7")."""
    if copia == 0:
        return serie

    def nuovo(m: re.Match) -> str:
        numero = int(m.group(1)) + NEGOZI_PER_COPIA * copia
        return f"{numero:0{len(m.group(1))}d}{m.group(2)}"

    return serie.astype(str).str.replace(r"(\d+)(\s*)$", nuovo, regex=True)


def genera_dataset(grezzo: pd.DataFrame, fattore: int) -> pd.DataFrame:
    copie = []
    for copia in range(fattore):
        parte = grezzo.copy()
        parte["negozio"] = sposta_negozio(parte["negozio"], copia)
        copie.append(parte)
    return pd.concat(copie, ignore_index=True)


# ---------------------------------------------------------------------------
# Operazioni misurate
# ---------------------------------------------------------------------------

def tasso_scarto_mensile(df: pd.DataFrame) -> pd.DataFrame:
    """Tipica analisi pandas: tasso di scarto mensile per reparto (scarti / vendite × 100), tutti i negozi."""
    mese = df["data"].dt.to_period("M")
    somme = df.groupby(mese)[REPARTI_SCARTI + REPARTI_VENDITE].sum()
    return pd.DataFrame({
        s.removeprefix("scarti_"): somme[s] / somme[v] * 100 for s, v in zip(REPARTI_SCARTI, REPARTI_VENDITE)
    })


def un_tempo(funzione) -> float:
    gc.collect()
    inizio = time.perf_counter()
    funzione()
    return time.perf_counter() - inizio


def picco_memoria(funzione) -> float:
    """Picco di memoria in MB con tracemalloc (in un'esecuzione a parte: tracemalloc rallenta)."""
    gc.collect()
    tracemalloc.start()
    funzione()
    _, picco = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return picco / 1024 ** 2


def prepara_dimensione(grezzo: pd.DataFrame, fattore: int, cartella: Path) -> dict:
    """Dataset di una dimensione e le funzioni da misurare, come nel data agent: gli strumenti fissi leggono
    dalla tabella DuckDB, l'analisi pandas lavora sulla copia dei dati (quella del pandas agent)."""
    dataset = genera_dataset(grezzo, fattore)
    percorso = cartella / f"dati_{fattore}x.csv"
    dataset.to_csv(percorso, index=False)
    righe = len(dataset)
    del dataset

    df, report = pulisci_dati(pd.read_csv(percorso))
    grezzo_letto = pd.read_csv(percorso)
    dati = pickle.dumps(df)
    copia = copia_per_richiesta(dati, IERI)
    db = Database(df)  # strumenti fissi su DuckDB (come nel data agent)
    mb_duckdb = db._con.execute("SELECT sum(memory_usage_bytes) FROM duckdb_memory()").fetchone()[0] / 1024 ** 2
    negozi_ammessi = {f"NEG{n:02d}" for n in range(1, NEGOZI_PER_COPIA * fattore + 1)}
    grafico = cartella / f"briefing_{fattore}x.png"

    def valida():
        # Stessi controlli della validazione, con l'elenco dei negozi esteso a quelli generati
        validazione.NEGOZI_AMMESSI = negozi_ammessi
        validazione.controlla_struttura(grezzo_letto)
        validazione.controlla_valori(df, report, len(grezzo_letto), oggi=date(2026, 11, 13))

    return {
        "file_csv": percorso, "database": prepara_database(df, fattore, cartella),
        "fattore": fattore, "righe_csv": righe, "righe_pulite": len(df), "negozi": df["negozio"].nunique(),
        "mb_dataframe": df.memory_usage(deep=True).sum() / 1024 ** 2, "mb_pickle": len(dati) / 1024 ** 2,
        "mb_duckdb": mb_duckdb,
        "funzioni": {
            "caricamento": lambda: pulisci_dati(pd.read_csv(percorso)),
            "validazione": valida,
            "tabella": lambda: Database(df).chiudi(),
            "copia": lambda: copia_per_richiesta(dati, IERI),
            "briefing": lambda: prepara_briefing(db, NEGOZIO, OGGI, grafico),
            "soglie": lambda: controlla_soglie(db, NEGOZIO, *SETTIMANA, IERI),
            "confronto": lambda: confronta_negozi(db, NEGOZIO, *MESE, IERI),
            "analisi": lambda: tasso_scarto_mensile(copia),
        },
    }


def misura_tutto(dimensioni: list[dict], ripetizioni: int) -> list[dict]:
    """Ripetizioni A ROTAZIONE: ripetizione 1 di tutte le dimensioni, poi la 2, e così via.
    Su un portatile la velocità della CPU cambia nel tempo (alimentazione, temperatura): a rotazione
    un cambiamento colpisce tutte le dimensioni allo stesso modo invece di falsarne una sola."""
    tempi = {(d["fattore"], c): [] for d in dimensioni for c, _ in OPERAZIONI}
    for giro in range(1, ripetizioni + 1):
        print(f"Ripetizione {giro} di {ripetizioni}", flush=True)
        for d in dimensioni:
            for chiave, _ in OPERAZIONI:
                tempi[(d["fattore"], chiave)].append(un_tempo(d["funzioni"][chiave]))
    print("Memoria (tracemalloc)", flush=True)
    risultati = []
    for d in dimensioni:
        r = {k: v for k, v in d.items() if k not in ("funzioni", "file_csv", "database")}
        r["operazioni"] = {}
        for chiave, nome in OPERAZIONI:
            serie = tempi[(d["fattore"], chiave)]
            r["operazioni"][chiave] = {"secondi": statistics.median(serie), "min": min(serie), "max": max(serie),
                                       "mb": picco_memoria(d["funzioni"][chiave])}
            print(f"  {d['fattore']:>3}× {nome:<38} {r['operazioni'][chiave]['secondi']:8.3f} s  "
                  f"{r['operazioni'][chiave]['mb']:9.1f} MB", flush=True)
        risultati.append(r)
    return risultati


# ---------------------------------------------------------------------------
# Confronto tra motori: pandas, DuckDB, SQLite (processi separati, memoria complessiva)
# ---------------------------------------------------------------------------

MOTORI = [("pandas", "pandas (copia a ogni richiesta)"), ("duckdb", "DuckDB"), ("sqlite", "SQLite")]
NOMI_QUERY = {"periodo_negozio": "Righe di un negozio in 4 settimane",
              "confronto_negozi": "Confronto tra negozi su un mese",
              "scarto_mensile": "Tasso di scarto mensile per reparto"}
PROCESSO_MOTORE = Path(__file__).resolve().parent / "processo_motore.py"
GRAFICO_MOTORI = CARTELLA_PROGETTO / "docs" / "benchmark_motori.png"


def prepara_database(df: pd.DataFrame, fattore: int, cartella: Path) -> dict:
    """Scrive i file DuckDB e SQLite di una dimensione (una volta, quando cambia il CSV): tempo e dimensione."""
    file, preparazione = {}, {}
    for motore in ("duckdb", "sqlite"):
        percorso = cartella / f"dati_{fattore}x.{motore}"
        inizio = time.perf_counter()
        qm.scrivi_database(df, motore, percorso)
        preparazione[motore] = {"secondi": time.perf_counter() - inizio, "mb_file": percorso.stat().st_size / 1024 ** 2}
        file[motore] = percorso
    return {"file": file, "preparazione": preparazione}


GIRI_MOTORI = 3  # processi per motore e dimensione, a rotazione


def un_processo(motore: str, file_dati: Path, ripetizioni: int) -> dict:
    uscita = subprocess.run([sys.executable, "-W", "ignore", str(PROCESSO_MOTORE), motore, str(file_dati),
                             str(ripetizioni)], capture_output=True, text=True, check=True)
    return json.loads(uscita.stdout.strip().splitlines()[-1])


def confronta_motori(dimensioni: list[dict], ripetizioni: int, giri: int = GIRI_MOTORI) -> None:
    """Ogni motore gira in un processo nuovo, GIRI volte, A ROTAZIONE con gli altri motori e le altre dimensioni:
    un rallentamento del PC durante la misura colpisce tutti i motori allo stesso modo (come per la prima parte).
    Tempi: mediana delle mediane dei processi (tra parentesi minimo e massimo di tutte le ripetizioni);
    memoria: mediana dei processi. I risultati delle query devono coincidere tra i motori."""
    esecuzioni = {(d["fattore"], m): [] for d in dimensioni for m, _ in MOTORI}
    for giro in range(1, giri + 1):
        print(f"Giro {giro} di {giri}", flush=True)
        for d in dimensioni:
            for motore, nome in MOTORI:
                file_dati = d["file_csv"] if motore == "pandas" else d["database"]["file"][motore]
                dati = un_processo(motore, file_dati, ripetizioni)
                esecuzioni[(d["fattore"], motore)].append(dati)
                print(f"  {d['fattore']:>3}× {nome:<20} " + "  ".join(
                    f"{q[:8]} {statistics.median(t):.3f} s" for q, t in dati["tempi"].items())
                    + f"  picco {dati['mb_picco']:6.0f} MB", flush=True)
    for d in dimensioni:
        d["motori"] = {}
        for motore, _ in MOTORI:
            processi = esecuzioni[(d["fattore"], motore)]
            d["motori"][motore] = {
                **{campo: statistics.median(p[campo] for p in processi)
                   for campo in ("mb_import", "mb_avvio", "mb_picco", "secondi_avvio")},
                "query": {q: {"secondi": statistics.median(statistics.median(p["tempi"][q]) for p in processi),
                              "min": min(min(p["tempi"][q]) for p in processi),
                              "max": max(max(p["tempi"][q]) for p in processi)} for q in qm.QUERY},
                "impronte": processi[0]["impronte"],
            }
            if any(p["impronte"] != processi[0]["impronte"] for p in processi):
                raise SystemExit(f"Risultati diversi tra due processi di {motore} a {d['fattore']}×")
        impronte = {m: d["motori"][m]["impronte"] for m, _ in MOTORI}
        if len({json.dumps(v, sort_keys=True) for v in impronte.values()}) != 1:
            raise SystemExit(f"Risultati diversi tra i motori a {d['fattore']}×: {impronte}")


def stile_asse(asse, righe: list[int], risultati: list[dict], titolo: str) -> None:
    asse.set_facecolor(SUPERFICIE)
    asse.set_xscale("log")
    asse.set_yscale("log")
    asse.set_xticks(righe, [f"{r:,}".replace(",", ".") + f"\n({f['fattore']}×)" for r, f in zip(righe, risultati)])
    asse.minorticks_off()
    asse.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(
        lambda v, _: numero(v, 3 if v < 0.01 else 2 if v < 0.1 else 1 if v < 1 else 0)))
    asse.set_title(titolo, color=TESTO, fontsize=10, loc="left")
    asse.tick_params(colors=TESTO_SECONDARIO, labelsize=8)
    asse.grid(True, color=GRIGLIA, linewidth=0.8)
    for lato in ("top", "right"):
        asse.spines[lato].set_visible(False)
    for lato in ("left", "bottom"):
        asse.spines[lato].set_color(GRIGLIA)


def disegna_grafico_motori(risultati: list[dict]) -> None:
    """Quattro pannelli: tempo di ciascuna query per richiesta e memoria complessiva al picco, per motore."""
    righe = [r["righe_csv"] for r in risultati]
    figura, assi = plt.subplots(2, 2, figsize=(12, 8.4), facecolor=SUPERFICIE)
    pannelli = [(q, f"{n} (secondi per richiesta)") for q, n in NOMI_QUERY.items()] + [(None, "Memoria del processo al picco (MB, scala lineare)")]
    for asse, (query, titolo) in zip(assi.ravel(), pannelli):
        for (motore, nome), colore in zip(MOTORI, COLORI):
            valori = [r["motori"][motore]["query"][query]["secondi"] if query else r["motori"][motore]["mb_picco"]
                      for r in risultati]
            asse.plot(righe, valori, color=colore, linewidth=2, marker="o", markersize=6,
                      markeredgecolor=SUPERFICIE, markeredgewidth=1.5, label=nome)
        limite, etichetta = (LIMITE_MB, "512 MB (Render gratuito)") if query is None else (LIMITE_SECONDI, "1 s")
        asse.axhline(limite, color=TESTO_SECONDARIO, linewidth=1, linestyle="--")
        stile_asse(asse, righe, risultati, titolo)
        if query is None:
            # Memoria in scala lineare da 0: tra 200 e 512 MB la scala logaritmica non mostrerebbe valori
            asse.set_yscale("linear")
            asse.set_ylim(0, LIMITE_MB * 1.12)
            asse.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: numero(v)))
            asse.text(righe[0], limite * 0.95, etichetta, color=TESTO_SECONDARIO, fontsize=8, va="top")
        else:
            asse.text(righe[0], limite * 1.08, etichetta, color=TESTO_SECONDARIO, fontsize=8)
    gestori, nomi = assi[0][0].get_legend_handles_labels()
    figura.legend(gestori, nomi, loc="lower center", ncol=3, frameon=False, fontsize=9, labelcolor=TESTO)
    figura.suptitle("pandas, DuckDB e SQLite sulle stesse query (scala logaritmica)", color=TESTO, fontsize=12,
                    x=0.01, ha="left")
    figura.tight_layout(rect=(0, 0.05, 1, 0.96))
    figura.savefig(GRAFICO_MOTORI, dpi=130, facecolor=SUPERFICIE)
    plt.close(figura)


def sezione_motori(risultati: list[dict], ripetizioni: int) -> list[str]:
    testo = [
        "## Confronto con DuckDB e SQLite", "",
        "Il confronto fatto **prima** di introdurre DuckDB, per decidere: le stesse domande con tre motori, **uno al "
        "posto dell'altro**, ognuno in un **processo Python nuovo** che carica le stesse librerie del data agent "
        "(pandas, matplotlib, LangChain, FastAPI): così la memoria del processo è quella complessiva "
        "(librerie + dati + motore), non solo quella allocata da un'operazione. Il data agent di oggi non è nessuna "
        "delle tre colonne: usa DuckDB per gli strumenti fissi **accanto** a pandas, che resta per il pandas agent "
        "(i numeri veri sono nella sezione \"Endpoint veri\" sopra).", "",
        "- **pandas (copia a ogni richiesta)**: all'avvio legge il CSV, lo pulisce e tiene i dati in memoria in bytes; "
        "a ogni richiesta fa una copia dei dati e poi la query (come il data agent prima di DuckDB, e come oggi il "
        "pandas agent di `/analizza`).",
        "- **DuckDB** e **SQLite**: i dati puliti si scrivono una volta in un file di database (quando cambia il CSV); "
        "all'avvio il servizio apre il file; a ogni richiesta esegue solo la query. SQLite ha un indice su "
        "(negozio, data); DuckDB legge per colonne e non ne ha bisogno. Senza pandas in memoria: per questo qui "
        "DuckDB risparmia anche memoria, cosa che nel data agent (dove affianca pandas) non succede.", "",
        "Query (`data_agent/benchmark/query_motori.py`), l'accesso ai dati che pesa a ogni richiesta: righe di NEG01 "
        "dal 3 al 31 agosto 2026 (la finestra che usano briefing e controllo soglie), tassi di scarto per reparto di "
        "ogni negozio ad agosto 2026 (confronto tra negozi), tasso di scarto mensile per reparto. La logica Python "
        "che viene dopo (soglie del manuale, giorni consecutivi, testi) sarebbe uguale con qualsiasi motore: il suo "
        "costo è nelle tabelle sopra. **I risultati dei tre motori sono stati controllati: coincidono** per ogni "
        "query e ogni dimensione (altrimenti il benchmark si ferma).", "",
        f"Tempo: ogni motore gira in {GIRI_MOTORI} processi nuovi, a rotazione con gli altri motori e le altre "
        f"dimensioni, ognuno con {ripetizioni} ripetizioni delle query; mediana delle mediane (tra parentesi minimo "
        "e massimo di tutte le ripetizioni). Memoria: mediana dei processi; RSS del processo (psutil). "
        "Il picco è il massimo dall'avvio del processo (peak working set su "
        "Windows, ru_maxrss su Linux).", "",
        "### Tempo per richiesta", "",
        "| Query | Motore | " + " | ".join(f"{r['fattore']}×" for r in risultati) + " |",
        "|---|---|" + "---:|" * len(risultati),
    ]
    for query, nome_query in NOMI_QUERY.items():
        for motore, nome in MOTORI:
            celle = " | ".join(f"{numero(r['motori'][motore]['query'][query]['secondi'], 3)} s "
                               f"({numero(r['motori'][motore]['query'][query]['min'], 3)}–"
                               f"{numero(r['motori'][motore]['query'][query]['max'], 3)})" for r in risultati)
            testo.append(f"| {nome_query} | {nome} | {celle} |")
    testo += ["", "### Memoria complessiva del processo", "",
              "Dopo gli import (librerie del data agent) / dopo l'avvio (dati pronti) / **picco**.", "",
              "| Motore | " + " | ".join(f"{r['fattore']}×" for r in risultati) + " |",
              "|---|" + "---:|" * len(risultati)]
    for motore, nome in MOTORI:
        celle = " | ".join(f"{numero(r['motori'][motore]['mb_import'])} / {numero(r['motori'][motore]['mb_avvio'])} / "
                           f"**{numero(r['motori'][motore]['mb_picco'])}** MB" for r in risultati)
        testo.append(f"| {nome} | {celle} |")
    testo += ["", "### Avvio del servizio e preparazione dei dati", "",
              "| | " + " | ".join(f"{r['fattore']}×" for r in risultati) + " |",
              "|---|" + "---:|" * len(risultati)]
    for motore, nome in MOTORI:
        testo.append(f"| Avvio, {nome} | " + " | ".join(
            f"{numero(r['motori'][motore]['secondi_avvio'], 2)} s" for r in risultati) + " |")
    for motore, nome in MOTORI[1:]:
        testo.append(f"| Preparazione del file {nome} (una volta) | " + " | ".join(
            f"{numero(r['database']['preparazione'][motore]['secondi'], 2)} s · "
            f"{numero(r['database']['preparazione'][motore]['mb_file'], 1)} MB" for r in risultati) + " |")
    testo += ["", "![Tempo per query e memoria complessiva, pandas, DuckDB e SQLite](benchmark_motori.png)", ""]
    return testo


def conclusioni_motori(risultati: list[dict]) -> list[str]:
    """Quando cambiare motore: solo dai numeri del confronto."""
    ultimo = risultati[-1]
    lenta = lambda r, m: max(r["motori"][m]["query"].values(), key=lambda v: v["secondi"])["secondi"]  # noqa: E731
    testo = ["**DuckDB o SQLite al posto di pandas (dal confronto diretto, una alternativa al posto dell'altra).**"]
    for r in risultati:
        testo.append(f"- {r['fattore']}× ({numero(r['righe_csv'])} righe): query più lenta per richiesta "
                     + ", ".join(f"{nome} {numero(lenta(r, m), 3)} s" for m, nome in MOTORI)
                     + "; memoria al picco " + ", ".join(f"{nome} {numero(r['motori'][m]['mb_picco'])} MB"
                                                         for m, nome in MOTORI) + ".")
    pandas_oltre = next((r for r in risultati if lenta(r, "pandas") > LIMITE_SECONDI), None)
    memoria_oltre = next((r for r in risultati if r["motori"]["pandas"]["mb_picco"] > LIMITE_MB), None)
    migliore = min(("duckdb", "sqlite"), key=lambda m: lenta(ultimo, m))
    nome_migliore = dict(MOTORI)[migliore]
    rapporto = lenta(ultimo, "pandas") / lenta(ultimo, migliore)
    testo.append(f"- A {ultimo['fattore']}× la query più lenta con {nome_migliore} è {numero(rapporto, 0)} volte più "
                 f"veloce che con pandas ({numero(lenta(ultimo, migliore), 3)} s contro "
                 f"{numero(lenta(ultimo, 'pandas'), 3)} s), e il processo usa "
                 f"{numero(ultimo['motori']['pandas']['mb_picco'] - ultimo['motori'][migliore]['mb_picco'])} MB in meno al picco.")
    # Andamento e margine di memoria: dipendono poco dalla velocità del PC, a differenza dei secondi
    primo = risultati[0]
    testo.append(f"- Da {primo['fattore']}× a {ultimo['fattore']}× ({numero(ultimo['righe_csv'] / primo['righe_csv'])} volte le righe) "
                 "la query più lenta passa " + ", ".join(
                     f"con {nome} da {numero(lenta(primo, m), 3)} a {numero(lenta(ultimo, m), 3)} s "
                     f"({numero(lenta(ultimo, m) / lenta(primo, m))} volte)" for m, nome in MOTORI)
                 + ": con pandas il costo cresce con i dati, perché ogni richiesta copia tutti i dati.")
    testo.append(f"- Memoria al picco a {ultimo['fattore']}×, rispetto ai {LIMITE_MB} MB di Render: " + ", ".join(
        f"{nome} {numero(ultimo['motori'][m]['mb_picco'])} MB ({numero(ultimo['motori'][m]['mb_picco'] / LIMITE_MB * 100)}%)"
        for m, nome in MOTORI) + f". Già le librerie del data agent, prima dei dati, occupano "
        f"{numero(ultimo['motori']['pandas']['mb_import'])} MB.")
    if pandas_oltre or memoria_oltre:
        soglia = min([r for r in (pandas_oltre, memoria_oltre) if r], key=lambda r: r["righe_csv"])
        motivo = ("una query supera 1 s" if pandas_oltre is soglia else "") + \
                 (" e " if pandas_oltre is soglia and memoria_oltre is soglia else "") + \
                 (f"il processo supera {LIMITE_MB} MB" if memoria_oltre is soglia else "")
        testo.append(f"- Con pandas, a {soglia['fattore']}× {motivo}; {nome_migliore} sugli stessi dati resta sotto "
                     "le soglie.")
    else:
        testo.append(f"- Con pandas nessuna query supera 1 s e il processo resta sotto {LIMITE_MB} MB fino a "
                     f"{ultimo['fattore']}×; {nome_migliore} è più veloce, e il tempo di pandas cresce con i dati.")
    prep = ultimo["database"]["preparazione"][migliore]
    testo.append(f"- Il costo di {nome_migliore} in questo confronto: preparare il file quando cambia il CSV "
                 f"({numero(prep['secondi'], 1)} s e {numero(prep['mb_file'], 1)} MB a {ultimo['fattore']}×) e riscrivere "
                 "in SQL l'accesso ai dati. Nel data agent la tabella DuckDB è invece in memoria, creata all'avvio "
                 "dai dati già puliti in pandas.")
    return testo


# ---------------------------------------------------------------------------
# Endpoint veri, prima e dopo DuckDB (processi separati, a rotazione)
# ---------------------------------------------------------------------------

# "Prima": il codice tutto su pandas, senza la libreria DuckDB (commit dei test di riferimento)
COMMIT_PRIMA = "76b4acf"
VERSIONI = [("prima", f"prima (pandas, {COMMIT_PRIMA})"), ("dopo", "dopo (DuckDB)")]
ENDPOINT = [("briefing", "/briefing"), ("soglie", "/soglie"), ("confronto", "/confronto")]
PROCESSO_ENDPOINT = Path(__file__).resolve().parent / "processo_endpoint.py"
GIRI_VERSIONI = 3  # processi per versione e dimensione, a rotazione
RISULTATI_DOCKER = Path(__file__).resolve().parent / "risultati_docker.json"
GRAFICO_ENDPOINT = CARTELLA_PROGETTO / "docs" / "benchmark_endpoint.png"


def crea_versione_prima(cartella: Path) -> Path:
    """Copia di lavoro di git (worktree) del codice "prima", in una cartella temporanea."""
    subprocess.run(["git", "-C", str(CARTELLA_PROGETTO), "worktree", "add", "--detach", str(cartella), COMMIT_PRIMA],
                   check=True, capture_output=True, text=True)
    return cartella / "data_agent"


def rimuovi_versione_prima(cartella: Path) -> None:
    subprocess.run(["git", "-C", str(CARTELLA_PROGETTO), "worktree", "remove", "--force", str(cartella)],
                   check=False, capture_output=True, text=True)


def confronta_versioni(dimensioni: list[dict], ripetizioni: int, cartelle: dict, giri: int = GIRI_VERSIONI) -> None:
    """Gli endpoint /briefing, /soglie e /confronto di "prima" e "dopo": ogni versione in un processo nuovo,
    GIRI volte, a rotazione tra versioni e dimensioni. Tempi: mediana delle mediane dei processi.
    Le risposte di prima e dopo devono essere identiche a ogni dimensione (altrimenti il benchmark si ferma)."""
    esecuzioni = {(d["fattore"], v): [] for d in dimensioni for v, _ in VERSIONI}
    for giro in range(1, giri + 1):
        print(f"Giro {giro} di {giri}", flush=True)
        for d in dimensioni:
            for versione, nome in VERSIONI:
                uscita = subprocess.run([sys.executable, "-W", "ignore", str(PROCESSO_ENDPOINT), str(cartelle[versione]),
                                         str(d["file_csv"]), str(d["fattore"]), str(ripetizioni)],
                                        capture_output=True, text=True, check=True)
                dati = json.loads(uscita.stdout.strip().splitlines()[-1])
                esecuzioni[(d["fattore"], versione)].append(dati)
                print(f"  {d['fattore']:>3}× {nome:<24} " + "  ".join(
                    f"{e} {statistics.median(dati['tempi'][e]) * 1000:7.1f} ms" for e, _ in ENDPOINT), flush=True)
    for d in dimensioni:
        d["versioni"] = {}
        for versione, _ in VERSIONI:
            processi = esecuzioni[(d["fattore"], versione)]
            d["versioni"][versione] = {
                "secondi_avvio": statistics.median(p["secondi_avvio"] for p in processi),
                "endpoint": {e: {"secondi": statistics.median(statistics.median(p["tempi"][e]) for p in processi),
                                 "min": min(min(p["tempi"][e]) for p in processi),
                                 "max": max(max(p["tempi"][e]) for p in processi)} for e, _ in ENDPOINT},
                "impronte": processi[0]["impronte"],
            }
        prima, dopo = d["versioni"]["prima"]["impronte"], d["versioni"]["dopo"]["impronte"]
        if prima != dopo:
            raise SystemExit(f"Risposte diverse tra prima e dopo a {d['fattore']}×: {prima} {dopo}")


def rapporto_testo(prima: float, dopo: float) -> str:
    """"3,2× più veloce" oppure "1,08× più lento": mai arrotondato a favore di DuckDB."""
    if dopo <= prima:
        return f"{numero(prima / dopo, 2)}× più veloce"
    return f"**{numero(dopo / prima, 2)}× più lento**"


def sezione_versioni(risultati: list[dict], ripetizioni: int) -> list[str]:
    testo = [
        "## Endpoint veri: prima e dopo DuckDB", "",
        f"Gli endpoint del data agent `/briefing`, `/soglie` e `/confronto`, chiamati con il TestClient di FastAPI "
        f"(stesso codice del servizio, senza rete), scenario \"tranquilla\". **Prima**: il codice tutto su pandas del "
        f"commit `{COMMIT_PRIMA}` (senza la libreria DuckDB), che a ogni richiesta copia tutti i dati. **Dopo**: il "
        "codice attuale, che legge le righe dalla tabella DuckDB in memoria. Ogni versione gira in un processo "
        f"nuovo, {GIRI_VERSIONI} volte a rotazione con l'altra versione e le altre dimensioni, ognuna con "
        f"{ripetizioni} richieste per endpoint; mediana delle mediane (tra parentesi minimo e massimo). Il tempo "
        "comprende tutto l'endpoint (selezione, calcoli, testo; per il briefing anche il disegno del grafico). "
        "**Le risposte di prima e dopo sono state controllate: identiche** a ogni dimensione.", "",
        "| Endpoint | Dimensione | Prima | Dopo | Rapporto |",
        "|---|---|---:|---:|---|",
    ]
    for chiave, rotta in ENDPOINT:
        for r in risultati:
            p, d = r["versioni"]["prima"]["endpoint"][chiave], r["versioni"]["dopo"]["endpoint"][chiave]
            testo.append(f"| `{rotta}` | {r['fattore']}× | {numero(p['secondi'] * 1000, 1)} ms "
                         f"({numero(p['min'] * 1000, 1)}–{numero(p['max'] * 1000, 1)}) | {numero(d['secondi'] * 1000, 1)} ms "
                         f"({numero(d['min'] * 1000, 1)}–{numero(d['max'] * 1000, 1)}) | {rapporto_testo(p['secondi'], d['secondi'])} |")
    testo += ["", "Avvio dei dati nel data agent (lettura, validazione, pulizia; dopo anche la creazione della tabella DuckDB):", "",
              "| Dimensione | Prima | Dopo | Differenza |", "|---|---:|---:|---:|"]
    for r in risultati:
        p, d = r["versioni"]["prima"]["secondi_avvio"], r["versioni"]["dopo"]["secondi_avvio"]
        testo.append(f"| {r['fattore']}× | {numero(p, 2)} s | {numero(d, 2)} s | {'+' if d >= p else ''}{numero(d - p, 2)} s |")
    testo += ["", "![Tempo degli endpoint prima e dopo DuckDB, per dimensione](benchmark_endpoint.png)", ""]
    return testo


def sezione_docker() -> list[str]:
    """Risultati della prova in Docker (misura_docker.py), se presenti."""
    if not RISULTATI_DOCKER.exists():
        return []
    dati = json.loads(RISULTATI_DOCKER.read_text(encoding="utf-8"))
    righe = [
        "## Docker con i limiti del piano gratuito di Render", "",
        f"Misurato da `data_agent/benchmark/misura_docker.py` il {dati['data']}, con i dati attuali (1×): "
        f"contenitore con {dati['memoria']} di memoria e {numero(dati['cpu'], 1)} CPU, {dati['avvii']} avvii per versione "
        "a rotazione (mediana). Avvio: dal `docker run` alla prima risposta `ok` di `/api/health`. Picco: il massimo "
        "di memoria del contenitore (`memory.peak` del cgroup, tutto il contenitore: ChromaDB, data agent e back "
        f"end) subito dopo l'avvio e dopo {dati['richieste']} richieste a ciascuno degli strumenti fissi, fatte "
        "dentro il contenitore direttamente al data agent. ChromaDB già indicizzato e montato nel contenitore, "
        "chiave OpenAI finta: nessuna chiamata a OpenAI.", "",
        "| | Prima | Dopo | Differenza |", "|---|---:|---:|---:|",
    ]
    p, d = dati["versioni"]["prima"], dati["versioni"]["dopo"]
    misure = [("avvio_s", "Avvio (fino a `/api/health` ok)", "s", 0, 1),
              ("picco_avvio_mb", "Memoria dopo l'avvio (picco)", "MB", 0, 1),
              ("picco_mb", "Picco di memoria dopo le richieste", "MB", 0, 1),
              ("immagine_mb", "Dimensione dell'immagine", "MB", 0, 1)]
    misure += [(e, f"`{rotta}` con 0,1 CPU (mediana)", "ms", 0, 1000) for e, rotta in ENDPOINT]
    for chiave, nome, unita, dec, scala in misure:
        vp, vd = (p["tempi"][chiave], d["tempi"][chiave]) if chiave in p["tempi"] else (p[chiave], d[chiave])
        vp, vd = vp * scala, vd * scala
        righe.append(f"| {nome} | {numero(vp, dec)} {unita} | {numero(vd, dec)} {unita} | "
                     f"{'+' if vd >= vp else ''}{numero(vd - vp, dec)} {unita} |")
    righe += ["", "Avvio per avvio (in ordine): " + "; ".join(
        f"{v} " + ", ".join(f"{numero(m['avvio_s'])} s / {numero(m['picco_mb'])} MB" for m in dati["versioni"][v]["misure"])
        for v in ("prima", "dopo")) + "."]
    return righe + [""]


RISULTATI_ANALISI = Path(__file__).resolve().parent / "risultati_analisi.json"


def sezione_analisi() -> list[str]:
    """/analizza prima e dopo il processo separato per il codice del pandas agent (misura_analisi.py)."""
    if not RISULTATI_ANALISI.exists():
        return []
    dati = json.loads(RISULTATI_ANALISI.read_text(encoding="utf-8"))
    ms = lambda s: f"{numero(s * 1000)} ms"  # noqa: E731
    differenza = lambda p, d: f"{'+' if d >= p else ''}{numero((d - p) * 1000)} ms"  # noqa: E731
    righe = [
        "## /analizza: codice del pandas agent nel processo separato", "",
        f"Misurato da `data_agent/benchmark/misura_analisi.py` il {dati['data']}, con i dati attuali (1×). **Prima**: "
        f"commit `{dati['commit_prima']}`, il codice scritto dall'agente gira nel processo del data agent. **Dopo**: "
        "il codice gira in un processo separato (`esecutore.py`), avviato all'inizio dell'analisi. Un'analisi tipica: "
        f"{dati['chiamate_al_modello']} chiamate al modello e {dati['passi_di_codice']} passi di codice, con un finto "
        "OpenAI (nessuna chiamata vera). Due condizioni: il finto modello risponde subito (si vede tutto il costo in "
        f"più, caso peggiore) oppure dopo {numero(dati['ritardi_s'][-1])} s per ogni risposta (un'ipotesi realistica: "
        "l'avvio del processo si sovrappone all'attesa della prima risposta). Le risposte di prima e dopo sono "
        "identiche.", "",
        "| Dove | Modello | Prima | Dopo | Differenza |", "|---|---|---:|---:|---:|",
    ]
    luoghi = [("pc", f"PC ({dati['giri']} processi per versione a rotazione, {dati['analisi_pc']} analisi ciascuno)")]
    if "docker" in dati:
        luoghi.append(("docker", f"Docker, 512 MB e 0,1 CPU ({dati['giri']} avvii per versione, "
                                 f"{dati['analisi_docker']} analisi ciascuno)"))
    for chiave, nome in luoghi:
        for ritardo in dati["ritardi_s"]:
            r = f"{ritardo:g}"
            if chiave == "pc":
                p, d = dati["pc"][r]["prima"]["mediana_s"], dati["pc"][r]["dopo"]["mediana_s"]
            else:
                p, d = (dati["docker"][v]["tempi"][r]["mediana_s"] for v in ("prima", "dopo"))
            modello = "risponde subito" if ritardo == 0 else f"{numero(ritardo)} s per risposta"
            righe.append(f"| {nome} | {modello} | {ms(p)} | {ms(d)} | **{differenza(p, d)}** |")
    if "docker" in dati:
        p, d = dati["docker"]["prima"], dati["docker"]["dopo"]
        picchi = lambda v: ", ".join(f"{numero(x)} MB" for x in dati["docker"][v]["picchi_mb"])  # noqa: E731
        righe += ["", f"Avvio del contenitore: prima {numero(p['avvio_s'])} s, dopo {numero(d['avvio_s'])} s (mediana). "
                      f"`memory.peak` del contenitore dopo l'avvio e {2 * dati['analisi_docker']} analisi, avvio per "
                      f"avvio: prima {picchi('prima')}; dopo {picchi('dopo')}. **Questo numero non dice quanta memoria "
                      "usano i processi**: comprende la cache dei file (librerie lette dal disco), che il kernel "
                      "libera quando serve, e arriva al limite di 512 MB anche prima della modifica."]
    if "docker_memoria" in dati:
        p, d = dati["docker_memoria"]["prima"], dati["docker_memoria"]["dopo"]
        uccisi = lambda m: m["eventi"].get("oom_kill", 0)  # noqa: E731
        righe += ["", "Per questo una misura a parte, un avvio per versione con le stesse analisi: la memoria dei "
                      "processi senza la cache dei file (`anon` di `memory.stat`, campionata ogni mezzo secondo) e "
                      "gli eventi di memoria del contenitore (`memory.events`).", "",
                  "| | Prima | Dopo |", "|---|---:|---:|",
                  f"| Memoria dei processi, massimo (anon) | {numero(p['anon_picco_mb'])} MB | {numero(d['anon_picco_mb'])} MB |",
                  f"| Processi chiusi dal kernel per memoria (`oom_kill`) | {uccisi(p)} | {uccisi(d)} |",
                  f"| Volte al limite di memoria (`max`) | {numero(p['eventi'].get('max', 0))} | {numero(d['eventi'].get('max', 0))} |",
                  f"| Analisi con il codice fermato da un limite | {p['codice_fermato']} | {d['codice_fermato']} |"]
    return righe + [""]


def disegna_grafico_endpoint(risultati: list[dict]) -> None:
    """Un pannello per endpoint: tempo prima e dopo DuckDB, per dimensione."""
    righe = [r["righe_csv"] for r in risultati]
    figura, assi = plt.subplots(1, 3, figsize=(13, 4.6), facecolor=SUPERFICIE)
    for asse, (chiave, rotta) in zip(assi, ENDPOINT):
        for (versione, nome), colore in zip(VERSIONI, (COLORI[0], COLORI[1])):
            valori = [r["versioni"][versione]["endpoint"][chiave]["secondi"] for r in risultati]
            asse.plot(righe, valori, color=colore, linewidth=2, marker="o", markersize=6,
                      markeredgecolor=SUPERFICIE, markeredgewidth=1.5, label=nome)
        asse.axhline(LIMITE_SECONDI, color=TESTO_SECONDARIO, linewidth=1, linestyle="--")
        stile_asse(asse, righe, risultati, f"{rotta} (secondi per richiesta)")
        asse.text(righe[0], LIMITE_SECONDI * 1.08, "1 s", color=TESTO_SECONDARIO, fontsize=8)
    gestori, nomi = assi[0].get_legend_handles_labels()
    figura.legend(gestori, nomi, loc="lower center", ncol=2, frameon=False, fontsize=9, labelcolor=TESTO)
    figura.suptitle("Endpoint veri, prima e dopo DuckDB (scala logaritmica)", color=TESTO, fontsize=12, x=0.01, ha="left")
    figura.tight_layout(rect=(0, 0.07, 1, 0.94))
    figura.savefig(GRAFICO_ENDPOINT, dpi=130, facecolor=SUPERFICIE)
    plt.close(figura)


def conclusione_docker() -> list[str]:
    """La prova in Docker (dati attuali, 0,1 CPU) in una riga: lì DuckDB costa e basta."""
    if not RISULTATI_DOCKER.exists():
        return []
    dati = json.loads(RISULTATI_DOCKER.read_text(encoding="utf-8"))
    p, d = dati["versioni"]["prima"], dati["versioni"]["dopo"]
    voci = [f"avvio {numero(p['avvio_s'])} → {numero(d['avvio_s'])} s",
            f"picco di memoria {numero(p['picco_mb'])} → {numero(d['picco_mb'])} MB",
            f"immagine {numero(p['immagine_mb'])} → {numero(d['immagine_mb'])} MB"]
    voci += [f"`{rotta}` {numero(p['tempi'][e] * 1000)} → {numero(d['tempi'][e] * 1000)} ms" for e, rotta in ENDPOINT]
    peggio = all(d[c] >= p[c] for c in ("avvio_s", "picco_mb", "immagine_mb")) and all(
        d["tempi"][e] >= p["tempi"][e] for e, _ in ENDPOINT)
    return [f"- **In Docker con i limiti di Render** ({numero(dati['cpu'], 1)} CPU, {dati['memoria']}, dati attuali 1×): "
            + elenco_e(voci) + "." + (" Con i dati di oggi, in produzione DuckDB è un costo in tutte le misure, "
                                      "anche se piccolo rispetto al limite di 512 MB." if peggio else "")]


def elenco_e(voci: list[str]) -> str:
    """"a", "a e b", "a, b e c"."""
    return voci[0] if len(voci) == 1 else ", ".join(voci[:-1]) + " e " + voci[-1]


def in_breve_dove_non_conviene(risultati: list[dict]) -> str:
    """La frase del riassunto iniziale su dove DuckDB è più lento: dai numeri misurati."""
    for r in risultati:
        lenti = [rotta for e, rotta in ENDPOINT
                 if r["versioni"]["dopo"]["endpoint"][e]["secondi"] > r["versioni"]["prima"]["endpoint"][e]["secondi"]]
        if lenti:
            dove = elenco_e([f"`{x}`" for x in lenti])
            dati = "con i dati attuali (1×)" if r["fattore"] == 1 else f"a {r['fattore']}×"
            altre = [x for x in risultati if x["fattore"] != r["fattore"] and any(
                x["versioni"]["dopo"]["endpoint"][e]["secondi"] > x["versioni"]["prima"]["endpoint"][e]["secondi"]
                for e, _ in ENDPOINT)]
            seguito = (" e in altre dimensioni (" + ", ".join(f"{x['fattore']}×" for x in altre) + ")") if altre else ""
            return (f"**Dove DuckDB non conviene:** {dati} {dove} "
                    f"{'è' if len(lenti) == 1 else 'sono'} più {'lento' if len(lenti) == 1 else 'lenti'} di prima"
                    f"{seguito}; i numeri sono nella prima tabella.")
    return "In nessuna delle dimensioni misurate gli endpoint sono più lenti di prima."


def conclusioni_versioni(risultati: list[dict]) -> list[str]:
    """Cosa cambia davvero con DuckDB negli endpoint: solo dai numeri misurati, anche quando è peggio."""
    testo = ["**DuckDB negli strumenti fissi: cosa cambia sugli endpoint veri.**"]
    piu_lenti = [(r, e, rotta) for r in risultati for e, rotta in ENDPOINT
                 if r["versioni"]["dopo"]["endpoint"][e]["secondi"] > r["versioni"]["prima"]["endpoint"][e]["secondi"]]
    for r in risultati:
        parti = []
        for e, rotta in ENDPOINT:
            p, d = r["versioni"]["prima"]["endpoint"][e]["secondi"], r["versioni"]["dopo"]["endpoint"][e]["secondi"]
            parti.append(f"`{rotta}` {numero(p * 1000, 1)} → {numero(d * 1000, 1)} ms ({rapporto_testo(p, d)})")
        testo.append(f"- {r['fattore']}× ({numero(r['righe_csv'])} righe): " + "; ".join(parti) + ".")
    if piu_lenti:
        testo.append("- **Dove DuckDB non conviene:** " + "; ".join(
            f"`{rotta}` a {r['fattore']}×" for r, e, rotta in piu_lenti)
            + ". Con pochi dati la copia di tutti i dati costa pochi millisecondi, mentre ogni selezione DuckDB ha "
              "un costo fisso (preparazione della query, conversione del risultato in DataFrame, ripristino dei "
              "tipi delle colonne) che non scende sotto qualche millisecondo; il briefing fa più selezioni (serie "
              "giornaliera, KPI, eccedenze, totali mensili) al posto di una sola copia.")
    else:
        testo.append("- In nessuna delle dimensioni misurate la versione con DuckDB è più lenta.")
    primo, ultimo = risultati[0], risultati[-1]
    scarti = [(r["versioni"]["dopo"]["endpoint"][e]["secondi"] - r["versioni"]["prima"]["endpoint"][e]["secondi"]) * 1000
              for r in (primo,) for e, _ in ENDPOINT]
    segno = lambda v: f"{'+' if v >= 0 else ''}{numero(v, 1)}"  # noqa: E731
    testo.append(f"- A {primo['fattore']}× le differenze tra prima e dopo vanno da {segno(min(scarti))} a "
                 f"{segno(max(scarti))} ms per richiesta: con i dati di oggi DuckDB non dà un guadagno. Il vantaggio "
                 "compare quando i dati crescono, perché il costo della copia di tutti i dati cresce con le righe e "
                 "quello della selezione molto meno.")
    oltre = [(r, rotta, r["versioni"]["dopo"]["endpoint"][e]["secondi"]) for r in risultati for e, rotta in ENDPOINT
             if r["versioni"]["dopo"]["endpoint"][e]["secondi"] > LIMITE_SECONDI]
    if oltre:
        testo.append("- **Sopra 1 s anche con DuckDB:** " + elenco_e(
            [f"`{rotta}` a {r['fattore']}× ({numero(s, 2)} s)" for r, rotta, s in oltre])
            + ". Il confronto seleziona le righe di tutti i negozi del periodo e fa somme e rapporti in pandas, "
              "negozio per negozio: con molti negozi il costo è lì, non nella selezione. Farli in SQL lo renderebbe "
              "più veloce, ma cambierebbe alcuni arrotondamenti (vedi la scelta delle risposte identiche).")
    else:
        testo.append(f"- Con DuckDB nessun endpoint supera 1 s fino a {ultimo['fattore']}×.")
    avvio = [(r["versioni"]["prima"]["secondi_avvio"], r["versioni"]["dopo"]["secondi_avvio"]) for r in (primo, ultimo)]
    testo.append(f"- L'avvio dei dati costa di più con DuckDB (si crea anche la tabella): {numero(avvio[0][0], 2)} → "
                 f"{numero(avvio[0][1], 2)} s a {primo['fattore']}×, {numero(avvio[1][0], 2)} → {numero(avvio[1][1], 2)} s "
                 f"a {ultimo['fattore']}×. Si paga una volta, all'avvio.")
    testo += conclusione_docker()
    testo.append("- DuckDB affianca pandas, non lo sostituisce: il pandas agent (`/analizza`) continua a usare la copia dei "
                 "dati in pandas, quindi il processo tiene in memoria sia i dati in bytes sia la tabella DuckDB. Il "
                 "guadagno è nel tempo degli strumenti fissi, non nella memoria; per questo i numeri sono diversi dal "
                 "confronto tra motori più in basso, che misurava le due alternative una al posto dell'altra.")
    return testo


# ---------------------------------------------------------------------------
# Sistema
# ---------------------------------------------------------------------------

def info_sistema() -> dict:
    info = {"python": platform.python_version(), "pandas": pd.__version__, "numpy": np.__version__,
            "sistema": platform.platform(), "pc": None, "cpu": platform.processor() or None, "ram": None,
            "duckdb": __import__("duckdb").__version__, "sqlite": __import__("sqlite3").sqlite_version,
            "alimentazione": None}
    # A batteria la frequenza della CPU cambia molto (tempi fino a 3-5 volte diversi): si annota
    batteria = __import__("psutil").sensors_battery()
    if batteria is not None:
        info["alimentazione"] = "alimentatore collegato" if batteria.power_plugged else "a batteria"
    if platform.system() == "Windows":
        comando = ("$c=Get-CimInstance Win32_ComputerSystem; $p=Get-CimInstance Win32_Processor | Select-Object -First 1; "
                   "Write-Output ($c.Manufacturer + ' ' + $c.Model); Write-Output $p.Name; "
                   "Write-Output ([math]::Round($c.TotalPhysicalMemory/1GB))")
        try:
            uscita = subprocess.run(["powershell", "-NoProfile", "-Command", comando], capture_output=True,
                                    text=True, timeout=30).stdout.strip().splitlines()
            info["pc"], info["cpu"], info["ram"] = uscita[0].strip(), uscita[1].strip(), f"{uscita[2].strip()} GB"
        except (OSError, IndexError, subprocess.SubprocessError):
            pass
    elif Path("/proc/cpuinfo").exists():
        nomi = [r.split(":", 1)[1].strip() for r in Path("/proc/cpuinfo").read_text().splitlines() if r.startswith("model name")]
        info["cpu"] = nomi[0] if nomi else info["cpu"]
    return info


# ---------------------------------------------------------------------------
# Documento e grafico
# ---------------------------------------------------------------------------

def disegna_grafico(risultati: list[dict]) -> None:
    righe = [r["righe_csv"] for r in risultati]
    figura, assi = plt.subplots(1, 2, figsize=(12, 4.8), facecolor=SUPERFICIE)
    pannelli = [("secondi", "Tempo (mediana, secondi)", LIMITE_SECONDI, "1 s"),
                ("mb", "Picco di memoria (MB, tracemalloc)", LIMITE_MB, "512 MB (Render gratuito)")]
    for asse, (campo, titolo, limite, etichetta) in zip(assi, pannelli):
        asse.set_facecolor(SUPERFICIE)
        for (chiave, nome), colore in zip(OPERAZIONI, COLORI):
            valori = [r["operazioni"][chiave][campo] for r in risultati]
            asse.plot(righe, valori, color=colore, linewidth=2, marker="o", markersize=6,
                      markeredgecolor=SUPERFICIE, markeredgewidth=1.5, label=nome)
        asse.axhline(limite, color=TESTO_SECONDARIO, linewidth=1, linestyle="--")
        asse.text(righe[0], limite * 1.12, etichetta, color=TESTO_SECONDARIO, fontsize=9)
        asse.set_xscale("log")
        asse.set_yscale("log")
        asse.set_xticks(righe, [f"{r:,}".replace(",", ".") + f"\n({f['fattore']}×)" for r, f in zip(righe, risultati)])
        asse.minorticks_off()
        # Numeri normali sull'asse verticale (0,01 · 0,1 · 1 · 10), non potenze di 10
        asse.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: numero(v, 2 if v < 0.1 else 1 if v < 1 else 0)))
        asse.set_title(titolo, color=TESTO, fontsize=11, loc="left")
        asse.set_xlabel("Righe del CSV", color=TESTO_SECONDARIO, fontsize=9)
        asse.tick_params(colors=TESTO_SECONDARIO, labelsize=8)
        asse.grid(True, color=GRIGLIA, linewidth=0.8)
        for lato in ("top", "right"):
            asse.spines[lato].set_visible(False)
        for lato in ("left", "bottom"):
            asse.spines[lato].set_color(GRIGLIA)
    gestori, nomi = assi[0].get_legend_handles_labels()
    figura.legend(gestori, nomi, loc="lower center", ncol=4, frameon=False, fontsize=9, labelcolor=TESTO)
    figura.suptitle("Operazioni del data agent, codice attuale (scala logaritmica)", color=TESTO, fontsize=12,
                    x=0.01, ha="left")
    figura.tight_layout(rect=(0, 0.12, 1, 0.95))
    figura.savefig(GRAFICO, dpi=130, facecolor=SUPERFICIE)
    plt.close(figura)


def numero(valore: float, decimali: int = 0) -> str:
    return f"{valore:,.{decimali}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def tabella(risultati: list[dict], campo: str, decimali: int, unita: str) -> list[str]:
    testa = "| Operazione | " + " | ".join(f"{r['fattore']}× ({numero(r['righe_csv'])} righe)" for r in risultati) + " |"
    righe = [testa, "|---|" + "---:|" * len(risultati)]
    for chiave, nome in OPERAZIONI:
        valori = " | ".join(
            f"{numero(r['operazioni'][chiave][campo], decimali)} {unita}"
            + (f" ({numero(r['operazioni'][chiave]['min'], decimali)}–{numero(r['operazioni'][chiave]['max'], decimali)})"
               if campo == "secondi" else "")
            for r in risultati)
        righe.append(f"| {nome} | {valori} |")
    return righe


def prima_dimensione_oltre(risultati: list[dict], chiave: str, campo: str, limite: float) -> dict | None:
    return next((r for r in risultati if r["operazioni"][chiave][campo] > limite), None)


# Operazioni fatte a ogni richiesta e una sola volta all'avvio del data agent
PER_RICHIESTA = [("briefing", "briefing"), ("soglie", "controllo delle soglie"),
                 ("confronto", "confronto tra negozi"), ("analisi", "tasso di scarto mensile (pandas agent)")]
CON_COPIA = {"analisi"}  # solo il pandas agent lavora su una copia dei dati; gli strumenti fissi leggono da DuckDB
ALL_AVVIO = ["caricamento", "validazione", "tabella"]


def per_richiesta(r: dict, chiave: str) -> tuple[float, float]:
    """Costo di una richiesta come nel servizio (secondi, MB): per il pandas agent copia dei dati + operazione
    (per la memoria si sommano i picchi: la copia resta in memoria mentre l'operazione lavora); per gli
    strumenti fissi solo l'operazione, che legge le righe dalla tabella DuckDB."""
    operazione = r["operazioni"][chiave]
    if chiave not in CON_COPIA:
        return operazione["secondi"], operazione["mb"]
    copia = r["operazioni"]["copia"]
    return copia["secondi"] + operazione["secondi"], copia["mb"] + operazione["mb"]


def tabella_per_richiesta(risultati: list[dict]) -> list[str]:
    righe = ["| Richiesta | " + " | ".join(f"{r['fattore']}×" for r in risultati) + " |",
             "|---|" + "---:|" * len(risultati)]
    for chiave, nome in PER_RICHIESTA:
        celle = []
        for r in risultati:
            secondi, mb = per_richiesta(r, chiave)
            celle.append(f"{numero(secondi, 2)} s · {numero(mb)} MB")
        righe.append(f"| {nome.capitalize()} | {' | '.join(celle)} |")
    avvio = " | ".join(f"{numero(sum(r['operazioni'][c]['secondi'] for c in ALL_AVVIO), 2)} s · "
                       f"{numero(max(r['operazioni'][c]['mb'] for c in ALL_AVVIO))} MB" for r in risultati)
    righe.append(f"| *All'avvio: caricamento, pulizia, validazione e tabella DuckDB* | {avvio} |")
    return righe


def conclusioni(risultati: list[dict]) -> list[str]:
    """Solo ciò che esce dai numeri misurati: soglie superate (o no), dove, e cosa cresce."""
    ultimo = risultati[-1]
    testo = [
        f"Soglie: **{numero(LIMITE_SECONDI)} secondo** per una richiesta (un'attesa dell'utente) e **{LIMITE_MB} MB** "
        "di memoria (il limite del piano gratuito di Render). Come nel servizio: un'analisi del pandas agent costa "
        "la copia dei dati più l'operazione, gli strumenti fissi solo l'operazione (leggono dalla tabella DuckDB); "
        "caricamento, pulizia, validazione e creazione della tabella si fanno una volta sola all'avvio e non sono "
        "un'attesa dell'utente, quindi si valutano a parte.",
        "",
    ]
    testo += conclusioni_versioni(risultati)
    testo += ["", "**Tempo per richiesta (codice attuale).**"]
    oltre = []
    for chiave, nome in PER_RICHIESTA:
        prima = next((r for r in risultati if per_richiesta(r, chiave)[0] > LIMITE_SECONDI), None)
        if prima:
            indice = risultati.index(prima)
            prima_sotto = risultati[indice - 1] if indice else None
            tra = f"tra {prima_sotto['fattore']}× e {prima['fattore']}×" if prima_sotto else f"già a {prima['fattore']}×"
            oltre.append(prima)
            testo.append(f"- **{nome.capitalize()}**: supera 1 s {tra} ({numero(per_richiesta(prima, chiave)[0], 2)} s "
                         f"a {prima['fattore']}×, {numero(prima['righe_csv'])} righe).")
        else:
            testo.append(f"- **{nome.capitalize()}**: sotto 1 s fino a {ultimo['fattore']}× "
                         f"({numero(per_richiesta(ultimo, chiave)[0], 2)} s).")
    b1, bn = risultati[0]["operazioni"]["briefing"]["secondi"], ultimo["operazioni"]["briefing"]["secondi"]
    testo.append(f"- Il briefing costa {numero(b1, 2)} s a {risultati[0]['fattore']}× e {numero(bn, 2)} s a "
                 f"{ultimo['fattore']}× (comprende il disegno del grafico): legge da DuckDB solo le righe del negozio.")
    copia_1, copia_n = risultati[0]["operazioni"]["copia"]["secondi"], ultimo["operazioni"]["copia"]["secondi"]
    testo.append(f"- La copia dei dati per ogni analisi del pandas agent cresce con le righe: da {numero(copia_1, 3)} s a "
                 f"{numero(copia_n, 2)} s ({numero(copia_n / copia_1)} volte, per {ultimo['fattore']} volte le righe). "
                 "Gli strumenti fissi non la pagano più.")

    testo += ["", "**All'avvio.**"]
    avvio = [(r, sum(r["operazioni"][c]["secondi"] for c in ALL_AVVIO)) for r in risultati]
    testo.append("- Caricamento, pulizia, validazione e creazione della tabella DuckDB: " + ", ".join(
        f"{numero(s, 2 if s < 1 else 1)} s a {r['fattore']}×" for r, s in avvio) + ". Il servizio è pronto solo dopo. "
        "La sola tabella DuckDB: " + ", ".join(
            f"{numero(r['operazioni']['tabella']['secondi'], 3)} s a {r['fattore']}×" for r in risultati) + ".")

    testo += ["", "**Memoria.**"]
    picco_avvio = max(ultimo["operazioni"][c]["mb"] for c in ALL_AVVIO)
    picco_richiesta = max(per_richiesta(ultimo, c)[1] for c, _ in PER_RICHIESTA)
    residente = ultimo["mb_pickle"] + ultimo["mb_duckdb"]
    testo.append(f"- A {ultimo['fattore']}× il picco più alto è all'avvio ({numero(picco_avvio)} MB, caricamento e pulizia). "
                 f"Durante una richiesta restano sempre in memoria i dati puliti in bytes per il pandas agent "
                 f"({numero(ultimo['mb_pickle'])} MB) e la tabella DuckDB ({numero(ultimo['mb_duckdb'])} MB, misurata "
                 f"con `duckdb_memory()`), più l'operazione (fino a {numero(picco_richiesta)} MB, l'analisi con la sua "
                 f"copia), cioè {numero(residente + picco_richiesta)} MB.")
    testo.append("- Tabella DuckDB in memoria per dimensione: " + ", ".join(
        f"{numero(r['mb_duckdb'], 1)} MB a {r['fattore']}×" for r in risultati)
        + ". È memoria in più rispetto a prima: DuckDB affianca pandas, non lo sostituisce.")
    memoria_oltre = residente + picco_richiesta > LIMITE_MB or picco_avvio > LIMITE_MB
    testo.append(f"- Nessuna di queste misure supera {LIMITE_MB} MB fino a {ultimo['fattore']}×." if not memoria_oltre else
                 f"- A {ultimo['fattore']}× si supera {LIMITE_MB} MB.")
    testo.append("- Queste cifre (tracemalloc) non comprendono la memoria già occupata dal processo, né quella che "
                 "DuckDB alloca fuori da Python (per questo la tabella è misurata a parte); la memoria complessiva "
                 "è misurata nel confronto tra motori e, per il contenitore intero, nella prova in Docker.")

    testo += [""] + conclusioni_motori(risultati)
    testo += ["", "Limiti di queste misure: i tempi sono del PC indicato sopra; il piano gratuito di Render ha 0,1 CPU, "
              "misurato solo nella prova in Docker (con i dati attuali, 1×). Su un portatile i tempi cambiano anche "
              "tra un'esecuzione e l'altra (frequenza della CPU, alimentazione, altri programmi): contano l'ordine di "
              "grandezza e le soglie, non il millesimo di secondo. tracemalloc conta la memoria allocata da Python e "
              "numpy durante l'operazione; la RSS del confronto tra motori è la memoria dell'intero processo."]
    return testo


def scrivi_documento(risultati: list[dict], sistema: dict, ripetizioni: int, durata: float) -> None:
    righe = [
        "# Benchmark delle prestazioni (parte dati del data agent: pandas e DuckDB)",
        "",
        f"Generato da `data_agent/benchmark/benchmark.py` il {datetime.now():%d/%m/%Y alle %H:%M}, "
        f"in {numero(durata / 60, 1)} minuti. Nessuna chiamata a OpenAI: si misura solo la parte dei dati.",
        "",
        "**In breve.** Gli strumenti fissi (`/briefing`, `/soglie`, `/confronto`) leggono le righe da una tabella "
        "DuckDB in memoria invece di copiare tutti i dati a ogni richiesta; somme, rapporti, arrotondamenti e testi "
        "restano in Python, e le risposte sono identiche a prima. **DuckDB affianca pandas, non lo sostituisce**: "
        "il pandas agent (`/analizza`) resta su pandas e sulla sua copia dei dati, e pulizia e validazione restano "
        "in pandas. Per questo **il guadagno è nel tempo degli strumenti fissi, che non cresce più con la copia dei "
        "dati, e non nella memoria**, che anzi aumenta un po' (la tabella DuckDB si aggiunge ai dati in pandas). "
        + in_breve_dove_non_conviene(risultati) + " I numeri sono diversi da quelli del confronto tra motori più in "
        "basso, che misurava le alternative una al posto dell'altra (DuckDB senza pandas in memoria).",
        "",
        "## Come sono fatti i dataset",
        "",
        "`data/dati_negozi.csv` duplicato 1, 10, 50 e 100 volte. Ogni copia ha negozi nuovi (copia 2: NEG07–NEG12, "
        "copia 3: NEG13–NEG18, ...) e le stesse date, e resta sporca come l'originale (nomi dei negozi incoerenti, "
        "tre formati di data, duplicati), così la pulizia lavora davvero. La validazione usa gli stessi controlli "
        "del data agent, con l'elenco dei negozi ammessi esteso a quelli generati.",
        "",
        f"Tempo: mediana di {ripetizioni} ripetizioni, fatte a rotazione su tutte le dimensioni (così un cambio di "
        "velocità della CPU durante la misura colpisce tutte le dimensioni allo stesso modo). Memoria: picco misurato con `tracemalloc` in un'esecuzione a parte "
        "(la memoria allocata durante l'operazione). Come nel servizio, briefing, soglie e confronto leggono dalla "
        "tabella DuckDB e l'analisi pandas lavora sulla copia dei dati, con lo scenario \"tranquilla\" (oggi "
        "1/9/2026, NEG01; soglie sulla settimana 24–30 agosto, confronto su agosto 2026).",
        "",
        "| Dimensione | Righe del CSV | Righe dopo la pulizia | Negozi | DataFrame pulito | Dati in bytes (pickle) | Tabella DuckDB |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in risultati:
        righe.append(f"| {r['fattore']}× | {numero(r['righe_csv'])} | {numero(r['righe_pulite'])} | {r['negozi']} | "
                     f"{numero(r['mb_dataframe'], 1)} MB | {numero(r['mb_pickle'], 1)} MB | {numero(r['mb_duckdb'], 1)} MB |")
    righe += ["", "## Sistema", "",
              f"- PC: {sistema['pc'] or 'non rilevato'}",
              f"- Processore: {sistema['cpu'] or 'non rilevato'}",
              f"- Memoria: {sistema['ram'] or 'non rilevata'}",
              f"- Sistema operativo: {sistema['sistema']}",
              f"- Alimentazione: {sistema['alimentazione'] or 'non rilevata'}",
              "- Limitazione della CPU di Windows (EcoQoS) per i processi del benchmark: "
              + ("disattivata (`piena_velocita.py`): senza, dopo le prove lunghe Windows spostava il processo sui "
                 "core lenti e i tempi salivano fino a 4 volte" if sistema["ecoqos_disattivato"] else "non disattivata"),
              f"- Python {sistema['python']}, pandas {sistema['pandas']}, numpy {sistema['numpy']}, "
              f"DuckDB {sistema['duckdb']}, SQLite {sistema['sqlite']}",
              ""]
    righe += sezione_versioni(risultati, ripetizioni)
    righe += sezione_docker()
    righe += sezione_analisi()
    righe += ["## Operazioni del codice attuale: tempo (mediana)", ""]
    righe += ["Mediana delle ripetizioni; tra parentesi il minimo e il massimo.", ""]
    righe += tabella(risultati, "secondi", 3, "s")
    righe += ["", "## Operazioni del codice attuale: picco di memoria (tracemalloc)", ""]
    righe += tabella(risultati, "mb", 1, "MB")
    righe += ["", "## Per richiesta (pandas agent: copia dei dati + operazione; strumenti fissi: solo l'operazione)", ""]
    righe += tabella_per_richiesta(risultati)
    righe += ["", "## Grafico", "", "![Tempo e picco di memoria per operazione e dimensione](benchmark.png)", "",
              "Le linee tratteggiate sono le soglie di 1 secondo e 512 MB. Scala logaritmica su entrambi gli assi: "
              "una retta con pendenza 1 vuol dire tempo (o memoria) proporzionale alle righe.", ""]
    righe += sezione_motori(risultati, ripetizioni)
    righe += ["## Conclusioni", ""]
    righe += conclusioni(risultati)
    DOCUMENTO.write_text("\n".join(righe) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark della parte pandas del data agent")
    parser.add_argument("--fattori", default="1,10,50,100", help="moltiplicatori del dataset, separati da virgola")
    parser.add_argument("--ripetizioni", type=int, default=5)
    argomenti = parser.parse_args()
    fattori = [int(f) for f in argomenti.fattori.split(",")]

    inizio = time.perf_counter()
    grezzo = pd.read_csv(PERCORSO_CSV)
    sistema = info_sistema()
    sistema["ecoqos_disattivato"] = disattiva_ecoqos()
    print(f"Python {sistema['python']}, pandas {sistema['pandas']} | {sistema['cpu']}")
    with tempfile.TemporaryDirectory() as cartella:
        dimensioni = []
        for fattore in fattori:
            print(f"Preparazione del dataset {fattore}×", flush=True)
            dimensioni.append(prepara_dimensione(grezzo, fattore, Path(cartella)))
        print(f"Endpoint veri, prima ({COMMIT_PRIMA}) e dopo (un processo per versione e dimensione)", flush=True)
        cartella_prima = Path(cartella) / "versione_prima"
        try:
            cartelle = {"prima": crea_versione_prima(cartella_prima), "dopo": CARTELLA_AGENTE}
            confronta_versioni(dimensioni, argomenti.ripetizioni, cartelle)
        finally:
            rimuovi_versione_prima(cartella_prima)
        risultati = misura_tutto(dimensioni, argomenti.ripetizioni)
        print("Confronto tra motori (un processo per motore e dimensione)", flush=True)
        confronta_motori(dimensioni, argomenti.ripetizioni)
        for r, d in zip(risultati, dimensioni):
            r["motori"], r["database"], r["versioni"] = d["motori"], d["database"], d["versioni"]
    disegna_grafico(risultati)
    disegna_grafico_endpoint(risultati)
    disegna_grafico_motori(risultati)
    scrivi_documento(risultati, sistema, argomenti.ripetizioni, time.perf_counter() - inizio)
    print(f"Scritti {DOCUMENTO.relative_to(CARTELLA_PROGETTO)}, {GRAFICO.relative_to(CARTELLA_PROGETTO)}, "
          f"{GRAFICO_ENDPOINT.relative_to(CARTELLA_PROGETTO)} e {GRAFICO_MOTORI.relative_to(CARTELLA_PROGETTO)}")


if __name__ == "__main__":
    main()
