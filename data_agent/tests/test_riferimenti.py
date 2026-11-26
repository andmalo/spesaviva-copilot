"""Test di riferimento ("golden") degli strumenti fissi: briefing, controllo soglie, confronto tra negozi.

I riferimenti (tests/riferimenti/*.json) sono stati salvati con il codice su pandas, PRIMA di spostare
i calcoli su DuckDB: il test rigenera gli stessi risultati e li confronta con quelli salvati
(numeri con tolleranza 1e-9, testi uguali carattere per carattere). Si passa dagli endpoint
(/briefing, /soglie, /confronto), così il test non dipende da come sono scritte le funzioni interne.

Casi: i tre scenari della demo più scenari aggiunti solo qui (altri negozi e date: lunedì con la
settimana in corso di un solo giorno, inizio e fine mese, inizio dei dati), periodi diversi
e periodi senza dati (risposta 404).

Rigenerare i riferimenti (SOLO se il comportamento deve cambiare davvero):
    set RIGENERA_RIFERIMENTI=1   (PowerShell: $env:RIGENERA_RIFERIMENTI=1)
    python -m pytest tests/test_riferimenti.py
"""

import json
import math
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app
import briefing

CARTELLA = Path(__file__).parent / "riferimenti"
RIGENERA = os.getenv("RIGENERA_RIFERIMENTI") == "1"
TOLLERANZA = 1e-9

# Scenari aggiunti solo per il test (oltre ai tre della demo): negozi e date diversi
SCENARI_IN_PIU = [
    {"id": "t_inizio_mese_domenica", "oggi": "2026-03-02", "negozio": "NEG05"},  # ieri domenica 1 marzo
    {"id": "t_lunedi_neg02", "oggi": "2025-12-16", "negozio": "NEG02"},          # ieri lunedì: settimana di 1 giorno
    {"id": "t_fine_mese_neg04", "oggi": "2026-02-01", "negozio": "NEG04"},       # ieri 31 gennaio
    {"id": "t_lunedi_inizio_mese_neg06", "oggi": "2025-09-02", "negozio": "NEG06"},  # ieri lunedì 1 settembre 2025
    {"id": "t_inizio_dati", "oggi": "2024-09-03", "negozio": "NEG01"},            # poco storico
    {"id": "t_prima_dei_dati", "oggi": "2024-09-01", "negozio": "NEG02"},         # ieri senza dati: 404
]

BRIEFING = ["tranquilla", "caldo", "fornitore"] + [s["id"] for s in SCENARI_IN_PIU]

# (scenario, inizio, fine)
SOGLIE = [
    ("tranquilla", "2026-08-24", "2026-08-30"),   # ultima settimana completa
    ("tranquilla", "2026-08-01", "2026-08-31"),   # un mese
    ("tranquilla", "2025-09-01", "2026-08-31"),   # un anno
    ("caldo", "2025-07-07", "2025-07-13"),
    ("caldo", "2025-07-14", "2025-07-16"),        # settimana in corso
    ("caldo", "2025-06-25", "2025-07-20"),        # fine oltre ieri: limitato a ieri
    ("fornitore", "2026-03-02", "2026-03-08"),
    ("fornitore", "2026-02-15", "2026-03-09"),    # a cavallo di due mesi
    ("t_inizio_mese_domenica", "2026-03-01", "2026-03-01"),  # un solo giorno
    ("t_lunedi_neg02", "2025-12-01", "2025-12-15"),
    ("t_inizio_dati", "2024-08-01", "2024-08-31"),   # nessun dato: 404
]

CONFRONTO = [
    ("tranquilla", "2026-08-01", "2026-08-31"),
    ("tranquilla", "2026-08-24", "2026-08-30"),
    ("caldo", "2025-07-01", "2025-07-16"),
    ("fornitore", "2026-03-01", "2026-03-31"),    # limitato a ieri (9 marzo)
    ("t_fine_mese_neg04", "2026-01-31", "2026-01-31"),  # un solo giorno
    ("t_lunedi_neg02", "2025-09-01", "2025-11-30"),
    ("t_inizio_dati", "2024-08-01", "2024-08-31"),   # nessun dato: 404
]


@pytest.fixture(scope="module")
def client():
    """Stato del data agent come all'avvio (dati validati e puliti), con gli scenari in più."""
    salvato = dict(app.stato)
    app.carica_dati_puliti()
    scenari = json.loads(app.PERCORSO_SCENARI.read_text(encoding="utf-8"))
    app.stato["scenari"] = scenari + SCENARI_IN_PIU
    yield TestClient(app.app)
    app.stato.clear()
    app.stato.update(salvato)


@pytest.fixture
def grafici(monkeypatch):
    """Valori passati al grafico del briefing (il grafico si confronta per valori, non come immagine)."""
    registrati = []
    monkeypatch.setattr(briefing, "_disegna_grafico",
                        lambda tassi, ieri, negozio, percorso: registrati.append(
                            {"tassi": dict(tassi), "ieri": ieri.isoformat(), "negozio": negozio}))
    return registrati


def risposta(r) -> dict:
    """Stato e corpo della risposta, senza i campi che cambiano a ogni richiesta (URL del grafico)."""
    corpo = r.json()
    if isinstance(corpo, dict):
        corpo.pop("grafico", None)
    return {"stato": r.status_code, "corpo": corpo}


def calcola(client, grafici) -> dict:
    risultati = {"briefing": {}, "soglie": {}, "confronto": {}}
    for scenario in BRIEFING:
        grafici.clear()
        esito = risposta(client.post("/briefing", json={"scenario": scenario}))
        esito["grafico_valori"] = grafici[0] if grafici else None
        risultati["briefing"][scenario] = esito
    for scenario, inizio, fine in SOGLIE:
        r = client.post("/soglie", json={"scenario": scenario, "inizio": inizio, "fine": fine})
        risultati["soglie"][f"{scenario} {inizio} {fine}"] = risposta(r)
    for scenario, inizio, fine in CONFRONTO:
        r = client.post("/confronto", json={"scenario": scenario, "inizio": inizio, "fine": fine})
        risultati["confronto"][f"{scenario} {inizio} {fine}"] = risposta(r)
    return risultati


def confronta(atteso, ottenuto, percorso: str = "") -> list[str]:
    """Differenze tra due strutture JSON: numeri con tolleranza, tutto il resto uguale."""
    if isinstance(atteso, bool) or isinstance(ottenuto, bool):
        return [] if atteso is ottenuto else [f"{percorso}: {atteso!r} != {ottenuto!r}"]
    if isinstance(atteso, (int, float)) and isinstance(ottenuto, (int, float)):
        if math.isclose(atteso, ottenuto, rel_tol=0, abs_tol=TOLLERANZA):
            return []
        return [f"{percorso}: {atteso!r} != {ottenuto!r}"]
    if isinstance(atteso, dict) and isinstance(ottenuto, dict):
        if set(atteso) != set(ottenuto):
            return [f"{percorso}: chiavi diverse {sorted(set(atteso) ^ set(ottenuto))}"]
        return [d for k in atteso for d in confronta(atteso[k], ottenuto[k], f"{percorso}.{k}")]
    if isinstance(atteso, list) and isinstance(ottenuto, list):
        if len(atteso) != len(ottenuto):
            return [f"{percorso}: lunghezze diverse {len(atteso)} != {len(ottenuto)}"]
        return [d for i, (a, o) in enumerate(zip(atteso, ottenuto)) for d in confronta(a, o, f"{percorso}[{i}]")]
    return [] if atteso == ottenuto else [f"{percorso}: {atteso!r} != {ottenuto!r}"]


@pytest.mark.parametrize("strumento", ["briefing", "soglie", "confronto"])
def test_risultati_uguali_ai_riferimenti(client, grafici, strumento):
    ottenuti = calcola(client, grafici)[strumento]
    file = CARTELLA / f"{strumento}.json"
    if RIGENERA:
        CARTELLA.mkdir(exist_ok=True)
        file.write_text(json.dumps(ottenuti, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        pytest.skip(f"riferimenti rigenerati: {file.name}")
    attesi = json.loads(file.read_text(encoding="utf-8"))
    differenze = confronta(attesi, ottenuti, strumento)
    assert not differenze, f"{len(differenze)} differenze, le prime:\n" + "\n".join(differenze[:20])


def test_i_riferimenti_coprono_i_casi_richiesti():
    """I casi salvati sono quelli dichiarati qui sopra, e comprendono risposte riuscite e 404."""
    for strumento, casi in (("briefing", BRIEFING), ("soglie", SOGLIE), ("confronto", CONFRONTO)):
        salvati = json.loads((CARTELLA / f"{strumento}.json").read_text(encoding="utf-8"))
        chiavi = casi if strumento == "briefing" else [" ".join(c) for c in casi]
        assert sorted(salvati) == sorted(chiavi)
    briefing_salvati = json.loads((CARTELLA / "briefing.json").read_text(encoding="utf-8"))
    negozi = {v["corpo"]["kpi"]["negozio"] for v in briefing_salvati.values() if v["stato"] == 200}
    assert len(negozi) >= 2
    tutti = [v for s in ("soglie", "confronto") for v in json.loads((CARTELLA / f"{s}.json").read_text(encoding="utf-8")).values()]
    assert {v["stato"] for v in tutti} >= {200, 404}


def test_il_confronto_trova_le_differenze():
    """Il controllo è davvero severo: un numero oltre la tolleranza, un testo o una chiave diversi falliscono."""
    assert confronta({"x": 1.0}, {"x": 1.0 + 1e-10}) == []
    assert confronta({"x": 1.0}, {"x": 1.0 + 1e-8})
    assert confronta({"t": "7,02%"}, {"t": "7,03%"})
    assert confronta({"a": 1}, {"b": 1})
    assert confronta([1, 2], [1, 2, 3])
    assert confronta({"v": True}, {"v": 1})


def test_strumenti_fissi_senza_copia_dei_dati(client, grafici, monkeypatch):
    """Briefing, soglie e confronto leggono le righe da DuckDB: la copia di tutti i dati
    (nuova_copia_dati) resta solo per /analizza, cioè per il pandas agent."""
    def copia_vietata(*args, **kwargs):
        raise AssertionError("nuova_copia_dati chiamata da uno strumento fisso")

    monkeypatch.setattr(app, "nuova_copia_dati", copia_vietata)
    assert client.post("/briefing", json={"scenario": "caldo"}).status_code == 200
    assert client.post("/soglie", json={"scenario": "caldo", "inizio": "2025-07-07", "fine": "2025-07-13"}).status_code == 200
    assert client.post("/confronto", json={"scenario": "caldo", "inizio": "2025-07-01", "fine": "2025-07-16"}).status_code == 200
