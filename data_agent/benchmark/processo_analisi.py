"""/analizza di UNA versione del data agent, in un processo Python nuovo, con il finto OpenAI HTTP.

Lo lancia misura_analisi.py, una volta per versione ("prima": il codice del pandas agent nello stesso
processo del servizio; "dopo": il codice nel processo separato) e per ritardo del finto modello.
Nessuna chiamata a OpenAI: ChatOpenAI vero, con OPENAI_BASE_URL verso il finto OpenAI locale.

Uso: python processo_analisi.py <cartella data_agent> <cartella dei test con openai_finto.py> <ripetizioni> <ritardo_s>
Stampa una riga JSON con i tempi delle analisi e un'impronta di risposta e codice.
"""

import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

# Un'analisi tipica: due passi di codice e la risposta
COPIONE = [
    ["mese = df['data'].dt.to_period('M')\n"
     "vendite = df[df['negozio'] == 'NEG01'].groupby(mese)['vendite_totali'].sum()\nvendite.tail(3)"],
    ["round(vendite.pct_change().iloc[-1] * 100, 1)"],
    "Ad agosto le vendite sono cambiate rispetto a luglio.",
]


def main() -> None:
    cartella, cartella_test = Path(sys.argv[1]), Path(sys.argv[2])
    ripetizioni, ritardo = int(sys.argv[3]), float(sys.argv[4])
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from piena_velocita import disattiva_ecoqos
    disattiva_ecoqos()
    os.environ.update({"LOG_LEVEL": "warn", "OPENAI_MODEL": "modello-finto", "COLUMNS": "80", "LINES": "24"})
    os.environ.pop("DATA_AGENT_MODEL", None)
    sys.path.insert(0, str(cartella))
    sys.path.insert(0, str(cartella_test))
    import app
    from fastapi.testclient import TestClient
    from openai_finto import FintoOpenAI

    app._CHIAVE_OPENAI = "sk-finta-solo-per-il-benchmark"
    with tempfile.TemporaryDirectory() as grafici, FintoOpenAI(COPIONE, ritardo_s=ritardo) as finto:
        os.environ["OPENAI_BASE_URL"] = finto.url
        app.CARTELLA_GRAFICI = Path(grafici)
        app.carica_dati_puliti()
        app.stato["testo_prompt"] = app.PERCORSO_PROMPT.read_text(encoding="utf-8")
        app.stato["scenari"] = json.loads(app.PERCORSO_SCENARI.read_text(encoding="utf-8"))
        client = TestClient(app.app)
        tempi, impronta = [], None
        for _ in range(ripetizioni):
            inizio = time.perf_counter()
            risposta = client.post("/analizza", json={"domanda": "Come sono andate le vendite?", "scenario": "tranquilla"})
            tempi.append(time.perf_counter() - inizio)
            if risposta.status_code != 200:
                raise SystemExit(f"/analizza: stato {risposta.status_code} {risposta.text[:200]}")
            dati = risposta.json()
            impronta = hashlib.sha256(json.dumps([dati["risposta"], dati["codice"]]).encode()).hexdigest()[:16]
    print(json.dumps({"tempi": tempi, "impronta": impronta, "chiamate_al_modello": len(finto.richieste)}))


if __name__ == "__main__":
    main()
