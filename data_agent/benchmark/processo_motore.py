"""Un motore (pandas, DuckDB o SQLite) su una dimensione del dataset, in un processo Python nuovo.

Lo lancia benchmark.py, uno per motore e dimensione, così la memoria del processo (RSS) misura
solo quel motore: librerie del data agent, dati e motore, niente di quello che è stato misurato prima.

Uso: python processo_motore.py <motore> <file dati> <ripetizioni>
  motore: pandas (file = CSV grezzo), duckdb (file .duckdb), sqlite (file .sqlite)
Stampa una riga JSON con memoria (dopo gli import, dopo l'avvio, picco) e tempi delle query.
"""

import json
import sys
import time
from pathlib import Path

import psutil

CARTELLA_AGENTE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CARTELLA_AGENTE))

PROCESSO = psutil.Process()


def rss_mb() -> float:
    return PROCESSO.memory_info().rss / 1024 ** 2


def picco_mb() -> float:
    """Picco di memoria del processo dall'avvio: peak working set su Windows, ru_maxrss altrove."""
    info = PROCESSO.memory_info()
    if hasattr(info, "peak_wset"):
        return info.peak_wset / 1024 ** 2
    import resource  # solo Unix
    massimo = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return massimo / 1024 ** 2 if sys.platform == "darwin" else massimo / 1024  # macOS in byte, Linux in KB


def main() -> None:
    motore, file_dati, ripetizioni = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3])
    from piena_velocita import disattiva_ecoqos
    disattiva_ecoqos()  # stessa velocità della CPU per tutti i processi (vedi piena_velocita.py)

    # Le stesse librerie che carica il data agent: la memoria di base è quella del servizio vero
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot  # noqa: F401
    import fastapi  # noqa: F401
    import langchain_openai  # noqa: F401
    from langchain_experimental.agents import create_pandas_dataframe_agent  # noqa: F401

    import query_motori as q
    if motore == "duckdb":
        import duckdb  # noqa: F401
    mb_import = rss_mb()

    inizio = time.perf_counter()
    motore_aperto = q.apri(motore, file_dati)
    secondi_avvio = time.perf_counter() - inizio
    mb_avvio = rss_mb()

    tempi = {nome: [] for nome in q.QUERY}
    risultati = {}
    for _ in range(ripetizioni):
        for nome in q.QUERY:  # a rotazione tra le query
            t0 = time.perf_counter()
            risultati[nome] = q.esegui(motore_aperto, nome)
            tempi[nome].append(time.perf_counter() - t0)

    print(json.dumps({
        "motore": motore,
        "mb_import": mb_import,
        "mb_avvio": mb_avvio,
        "mb_picco": picco_mb(),
        "secondi_avvio": secondi_avvio,
        "tempi": tempi,
        "impronte": {nome: q.impronta(risultati[nome]) for nome in q.QUERY},
    }))


if __name__ == "__main__":
    main()
