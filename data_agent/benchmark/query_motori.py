"""Le query del confronto tra motori: le stesse domande in pandas (come il data agent oggi), DuckDB e SQLite.

È l'accesso ai dati che pesa a ogni richiesta; la logica Python che viene dopo (soglie del manuale,
giorni consecutivi, testi) sarebbe la stessa con qualsiasi motore e resta fuori dal confronto.
- periodo_negozio: righe di un negozio in un periodo (quelle che usano briefing e controllo soglie);
- confronto_negozi: tasso di scarto per reparto e complessivo di ogni negozio in un mese;
- scarto_mensile: tasso di scarto mensile per reparto, tutti i negozi.

pandas: all'avvio CSV letto, pulito e tenuto in memoria in bytes; a ogni richiesta copia + query.
DuckDB e SQLite: dati puliti scritti una volta in un file; all'avvio si apre il file; a ogni richiesta solo la query.
"""

import hashlib
import pickle
import sqlite3
from datetime import date
from pathlib import Path

import pandas as pd

from pulizia import REPARTI_SCARTI, REPARTI_VENDITE, pulisci_dati

# Scenario "tranquilla" della demo: dati fino a ieri (31/8/2026), negozio NEG01
IERI = date(2026, 8, 31)
NEGOZIO = "NEG01"
PERIODO = (date(2026, 8, 3), IERI)                # 4 settimane: la finestra di storico di soglie e briefing
MESE = (date(2026, 8, 1), date(2026, 8, 31))      # periodo del confronto tra negozi
REPARTI = [s.removeprefix("scarti_") for s in REPARTI_SCARTI]
QUERY = ["periodo_negozio", "confronto_negozi", "scarto_mensile"]


# ---------------------------------------------------------------------------
# pandas (come il data agent)
# ---------------------------------------------------------------------------

def copia_per_richiesta(dati: bytes, fino_a: date) -> pd.DataFrame:
    """Come nuova_copia_dati() in app.py: copia nuova dai bytes, tagliata a "ieri" dello scenario."""
    df = pickle.loads(dati)
    df = df[df["data"].dt.date <= fino_a].copy()
    parziale = df["settimana"].notna() & ((df["settimana"] + pd.Timedelta(days=6)).dt.date > fino_a)
    df.loc[parziale, "settimana"] = pd.NaT
    return df.reset_index(drop=True)


def _tassi(somme: pd.DataFrame) -> pd.DataFrame:
    risultato = pd.DataFrame({r: somme[f"scarti_{r}"] / somme[f"vendite_{r}"] * 100 for r in REPARTI})
    risultato["complessivo"] = somme[REPARTI_SCARTI].sum(axis=1) / somme[REPARTI_VENDITE].sum(axis=1) * 100
    return risultato


def query_pandas(dati: bytes, nome: str) -> pd.DataFrame:
    df = copia_per_richiesta(dati, IERI)  # a ogni richiesta, come nel servizio
    giorni = df["data"].dt.date
    if nome == "periodo_negozio":
        return df[(df["negozio"] == NEGOZIO) & (giorni >= PERIODO[0]) & (giorni <= PERIODO[1])]
    if nome == "confronto_negozi":
        mese = df[(giorni >= MESE[0]) & (giorni <= MESE[1])]
        return _tassi(mese.groupby("negozio")[REPARTI_SCARTI + REPARTI_VENDITE].sum()).sort_index()
    # to_period come nel benchmark del data agent (strftime trasformerebbe ogni data in testo: molto più lento)
    mese = df["data"].dt.to_period("M")
    return _tassi(df.groupby(mese)[REPARTI_SCARTI + REPARTI_VENDITE].sum()).sort_index()


# ---------------------------------------------------------------------------
# SQL (DuckDB e SQLite: stesse query, cambia solo il formato del mese)
# ---------------------------------------------------------------------------

def _colonne_tassi() -> str:
    reparti = ", ".join(f"SUM(scarti_{r}) / SUM(vendite_{r}) * 100 AS {r}" for r in REPARTI)
    scarti = " + ".join(f"SUM(scarti_{r})" for r in REPARTI)
    vendite = " + ".join(f"SUM(vendite_{r})" for r in REPARTI)
    return f"{reparti}, ({scarti}) / ({vendite}) * 100 AS complessivo"


def sql(nome: str, motore: str) -> tuple[str, tuple]:
    if nome == "periodo_negozio":
        return "SELECT * FROM dati WHERE negozio = ? AND data BETWEEN ? AND ?", (NEGOZIO, *map(str, PERIODO))
    if nome == "confronto_negozi":
        return (f"SELECT negozio, {_colonne_tassi()} FROM dati WHERE data BETWEEN ? AND ? "
                "GROUP BY negozio ORDER BY negozio", tuple(map(str, MESE)))
    mese = "strftime(data, '%Y-%m')" if motore == "duckdb" else "substr(data, 1, 7)"
    return (f"SELECT {mese} AS mese, {_colonne_tassi()} FROM dati WHERE data <= ? GROUP BY mese ORDER BY mese",
            (str(IERI),))


def scrivi_database(df_pulito: pd.DataFrame, motore: str, percorso: Path) -> None:
    """Scrive i dati puliti in un file di database (una volta, quando cambia il CSV)."""
    percorso.unlink(missing_ok=True)
    dati = df_pulito.drop(columns=["settimana"]).sort_values(["data", "negozio"]).reset_index(drop=True)
    if motore == "duckdb":
        import duckdb
        con = duckdb.connect(str(percorso))
        con.register("sorgente", dati)
        # data come DATE; i valori mancanti (NaN di pandas) diventano NULL, come per SQLite
        colonne = ", ".join("CAST(data AS DATE) AS data" if c == "data" else
                            (f"CASE WHEN isnan({c}) THEN NULL ELSE {c} END AS {c}"
                             if pd.api.types.is_float_dtype(dati[c]) else c) for c in dati.columns)
        con.execute(f"CREATE TABLE dati AS SELECT {colonne} FROM sorgente")
        con.close()
        return
    con = sqlite3.connect(percorso)
    testo = dati.assign(data=dati["data"].dt.strftime("%Y-%m-%d"))
    testo = testo.astype(object).where(testo.notna(), None)
    con.execute(f"CREATE TABLE dati ({', '.join(testo.columns)})")
    con.executemany(f"INSERT INTO dati VALUES ({', '.join('?' * len(testo.columns))})",
                    testo.itertuples(index=False, name=None))
    # Indice per le letture per negozio e periodo (DuckDB non ne ha bisogno: legge per colonne)
    con.execute("CREATE INDEX idx_negozio_data ON dati (negozio, data)")
    con.commit()
    con.close()


# ---------------------------------------------------------------------------
# Interfaccia comune
# ---------------------------------------------------------------------------

def apri(motore: str, file_dati: Path):
    """Quello che il servizio fa all'avvio."""
    if motore == "pandas":
        df_pulito, _ = pulisci_dati(pd.read_csv(file_dati))
        return ("pandas", pickle.dumps(df_pulito))  # come stato["dati"] in app.py
    if motore == "duckdb":
        import duckdb
        return ("duckdb", duckdb.connect(str(file_dati), read_only=True))
    return ("sqlite", sqlite3.connect(file_dati))


def esegui(aperto, nome: str) -> pd.DataFrame:
    motore, oggetto = aperto
    if motore == "pandas":
        return query_pandas(oggetto, nome)
    testo, parametri = sql(nome, motore)
    if motore == "duckdb":
        return oggetto.execute(testo, parametri).df()
    return pd.read_sql_query(testo, oggetto, params=parametri)


def impronta(risultato: pd.DataFrame) -> str:
    """Impronta dei numeri del risultato, uguale per i tre motori se rispondono allo stesso modo."""
    if "vendite_totali" in risultato.columns:  # righe del periodo: numero di righe e somme
        valori = [len(risultato), round(float(risultato["vendite_totali"].sum()), 2),
                  round(float(risultato[REPARTI_SCARTI].sum().sum()), 2)]
    else:
        numeri = risultato[REPARTI + ["complessivo"]].astype(float)
        valori = [len(risultato)] + [round(v, 6) for v in numeri.to_numpy().ravel().tolist()]
    return hashlib.sha256(repr(valori).encode()).hexdigest()[:16]
