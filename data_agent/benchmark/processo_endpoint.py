"""Gli endpoint veri degli strumenti fissi (/briefing, /soglie, /confronto) di UNA versione del
data agent, su una dimensione del dataset, in un processo Python nuovo.

Lo lancia benchmark.py, una volta per versione ("prima": il codice tutto su pandas, da un commit
precedente; "dopo": il codice attuale con DuckDB) e per dimensione. Il processo importa il data
agent dalla cartella indicata, carica i dati come all'avvio e chiama gli endpoint con il TestClient
di FastAPI (stesso codice del servizio, senza rete). Nessuna chiamata a OpenAI.

Uso: python processo_endpoint.py <cartella data_agent> <CSV> <fattore> <ripetizioni>
Stampa una riga JSON con i tempi di ogni endpoint e un'impronta delle risposte.
"""

import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

# Le richieste: scenario "tranquilla" (oggi 1/9/2026, NEG01)
RICHIESTE = {
    "briefing": ("/briefing", {"scenario": "tranquilla"}),
    "soglie": ("/soglie", {"scenario": "tranquilla", "inizio": "2026-08-24", "fine": "2026-08-30"}),
    "confronto": ("/confronto", {"scenario": "tranquilla", "inizio": "2026-08-01", "fine": "2026-08-31"}),
}
NEGOZI_PER_COPIA = 6


def main() -> None:
    cartella, file_csv, fattore, ripetizioni = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
    from piena_velocita import disattiva_ecoqos
    disattiva_ecoqos()  # stessa velocità della CPU per tutti i processi (vedi piena_velocita.py)
    os.environ["LOG_LEVEL"] = "warn"  # niente riga di log per ogni richiesta
    sys.path.insert(0, str(cartella))

    import validazione
    # Stessi controlli della validazione, con l'elenco dei negozi esteso a quelli generati
    validazione.NEGOZI_AMMESSI = {f"NEG{n:02d}" for n in range(1, NEGOZI_PER_COPIA * fattore + 1)}

    import app
    from fastapi.testclient import TestClient

    with tempfile.TemporaryDirectory() as grafici:
        app.PERCORSO_CSV = file_csv
        app.CARTELLA_GRAFICI = Path(grafici)  # i PNG del briefing in una cartella temporanea
        inizio = time.perf_counter()
        app.carica_dati_puliti()  # come all'avvio (con "dopo" anche la tabella DuckDB)
        secondi_avvio = time.perf_counter() - inizio
        app.stato["scenari"] = json.loads(app.PERCORSO_SCENARI.read_text(encoding="utf-8"))
        client = TestClient(app.app)

        tempi = {nome: [] for nome in RICHIESTE}
        impronte = {}
        for _ in range(ripetizioni):
            for nome, (rotta, corpo) in RICHIESTE.items():  # a rotazione tra gli endpoint
                t0 = time.perf_counter()
                risposta = client.post(rotta, json=corpo)
                tempi[nome].append(time.perf_counter() - t0)
                if risposta.status_code != 200:
                    raise SystemExit(f"{rotta}: stato {risposta.status_code} {risposta.text[:200]}")
                dati = risposta.json()
                dati.pop("grafico", None)  # URL con nome casuale
                impronte[nome] = hashlib.sha256(json.dumps(dati, sort_keys=True).encode()).hexdigest()[:16]

    print(json.dumps({"secondi_avvio": secondi_avvio, "tempi": tempi, "impronte": impronte}))


if __name__ == "__main__":
    main()
