"""Database DuckDB in memoria (database.py): tabella uguale al DataFrame pulito, filtro su "ieri"
obbligatorio, query con parametri, più thread insieme, impronta della tabella."""

import threading
from datetime import date

import pandas as pd
import pytest

import app
from conftest import crea_database

FINE = date(2030, 1, 1)  # oltre l'ultimo giorno dei dati: nessun taglio


def test_tabella_uguale_al_dataframe_pulito(database, dati_puliti):
    tutte = database.righe(FINE)
    # Stesse righe, colonne, tipi, valori (NaN e NaT compresi), indice e ordine
    pd.testing.assert_frame_equal(tutte, dati_puliti)
    assert database.numero_righe == len(dati_puliti)
    assert database.colonne == list(dati_puliti.columns)
    for colonna in ("settimana", "scontrini_stimati", "scarti_stimati"):
        assert colonna in tutte.columns


def test_ordine_originale_anche_se_non_ordinato_per_data(database, dati_puliti):
    # Il DataFrame pulito non è ordinato per data e negozio: la tabella conserva la posizione delle righe
    assert not dati_puliti.sort_values(["data", "negozio"], kind="stable").index.equals(dati_puliti.index)
    assert database.righe(FINE).index.equals(dati_puliti.index)


@pytest.mark.parametrize("negozio, dal, al, ieri", [
    ("NEG01", date(2025, 6, 25), date(2025, 7, 20), date(2025, 7, 16)),  # "al" oltre ieri: vince ieri
    ("NEG03", None, None, date(2026, 3, 9)),
    (None, date(2026, 8, 1), date(2026, 8, 31), date(2026, 8, 31)),
])
def test_selezione_uguale_al_filtro_di_pandas(database, dati_puliti, negozio, dal, al, ieri):
    giorni = dati_puliti["data"].dt.date
    filtro = giorni <= ieri
    if negozio is not None:
        filtro &= dati_puliti["negozio"] == negozio
    if dal is not None:
        filtro &= giorni >= dal
    if al is not None:
        filtro &= giorni <= al
    pd.testing.assert_frame_equal(database.righe(ieri, negozio, dal, al), dati_puliti[filtro])


def test_il_futuro_non_si_vede_mai(database):
    ieri = date(2025, 7, 16)
    assert database.righe(ieri)["data"].max().date() == ieri
    conteggio = database.interroga(ieri, "SELECT max(data) AS ultimo FROM visibili")
    assert conteggio["ultimo"][0].date() == ieri


def test_interroga_richiede_la_data_e_la_vista(database):
    with pytest.raises(TypeError):
        database.interroga(None, "SELECT count(*) FROM visibili")
    # La tabella non si legge direttamente: si aggirerebbe il filtro su "ieri"
    with pytest.raises(ValueError):
        database.interroga(FINE, "SELECT count(*) FROM dati")
    with pytest.raises(ValueError):
        database.interroga(FINE, "SELECT count(*) FROM visibili UNION ALL SELECT count(*) FROM DATI")


def test_i_valori_vanno_solo_nei_parametri(database, dati_puliti):
    # Un tentativo di SQL injection nel negozio resta un valore: nessuna riga, nessun errore
    assert database.righe(FINE, negozio="NEG01' OR '1'='1").empty
    risultato = database.interroga(FINE, "SELECT count(*) AS n FROM visibili WHERE negozio = ?", ("NEG01",))
    assert risultato["n"][0] == (dati_puliti["negozio"] == "NEG01").sum()


def test_piu_thread_insieme(database, dati_puliti):
    """Le richieste girano in thread diversi: ogni chiamata usa un cursore suo."""
    attesi = {n: len(dati_puliti[dati_puliti["negozio"] == n]) for n in dati_puliti["negozio"].unique()}
    errori, risultati = [], []

    def lavora(negozio):
        try:
            for _ in range(30):
                risultati.append((negozio, len(database.righe(FINE, negozio))))
        except Exception as errore:  # noqa: BLE001 - si raccoglie qualsiasi errore del thread
            errori.append(errore)

    thread = [threading.Thread(target=lavora, args=(n,)) for n in attesi for _ in range(2)]
    for t in thread:
        t.start()
    for t in thread:
        t.join()
    assert not errori
    assert len(risultati) == len(thread) * 30
    assert all(n == attesi[negozio] for negozio, n in risultati)


def test_impronta_si_accorge_di_una_modifica(dati_puliti):
    db = crea_database(dati_puliti)
    assert db.integra()
    db._con.execute("UPDATE dati SET vendite_totali = 0 WHERE riga = 5")  # come farebbe il codice dell'agente
    assert not db.integra()
    db._con.execute("DROP TABLE dati")
    assert not db.integra()
    db.chiudi()


def test_tabella_alterata_ricaricata_dal_csv(caplog):
    """Come per i bytes di pandas: se l'impronta non torna, i dati si ricaricano dal CSV."""
    salvato = dict(app.stato)
    try:
        app.carica_dati_puliti()
        originale = app.stato["database"].righe(FINE)["vendite_totali"].sum()
        app.stato["database"]._con.execute("UPDATE dati SET vendite_totali = 0")
        with caplog.at_level("ERROR", logger="data_agent"):
            ricaricato = app.database_verificato()
        assert ricaricato.integra()
        assert ricaricato.righe(FINE)["vendite_totali"].sum() == pytest.approx(originale)
        assert "Tabella DuckDB alterata: dati ricaricati dal CSV" in caplog.text
    finally:
        app.stato.clear()
        app.stato.update(salvato)


def test_log_all_avvio_con_righe_e_tempo(dati_puliti, caplog):
    with caplog.at_level("INFO", logger="data_agent"):
        db = crea_database(dati_puliti)
    riga = next(r for r in caplog.records if r.getMessage() == "database DuckDB pronto")
    assert riga.righe == len(dati_puliti) and isinstance(riga.durata_ms, int)
    db.chiudi()
