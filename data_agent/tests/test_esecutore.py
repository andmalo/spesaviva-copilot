"""Test del modulo esecutore.py da solo: processo separato, stesso testo dello strumento originale,
ambiente svuotato, limiti, chiusura garantita, due esecutori in parallelo. Nessuna chiamata a OpenAI.

I limiti di memoria, CPU e file esistono solo su Linux (modulo resource): quei test si eseguono in
Docker, nell'immagine di produzione (comando nel README).
"""

import gc
import json
import logging
import os
import sys
import threading
import time
from datetime import date

import psutil
import pytest
from langchain_experimental.tools.python.tool import PythonAstREPLTool, sanitize_input

from esecutore import Esecutore, Limiti, ambiente_vuoto, verifica_limiti
from test_strumento_codice import CASI

SOLO_LINUX = pytest.mark.skipif(not sys.platform.startswith("linux"),
                                reason="limiti di memoria, CPU e file (modulo resource) solo su Linux")
VELOCE = Limiti(timeout_s=10, timeout_totale_s=30)


@pytest.fixture(autouse=True)
def terminale_come_in_produzione(monkeypatch):
    monkeypatch.setenv("COLUMNS", "80")
    monkeypatch.setenv("LINES", "24")


def in_testo_come_langchain(risultato) -> str:
    """Come LangChain trasforma il risultato dello strumento nel messaggio per il modello."""
    if isinstance(risultato, str):
        return risultato
    try:
        return json.dumps(risultato, ensure_ascii=False)
    except Exception:
        return str(risultato)


def terminato(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


@pytest.mark.parametrize("nome", sorted(CASI))
def test_stesso_testo_dello_strumento_originale(dati_puliti, nome):
    originale = PythonAstREPLTool(locals={"df": dati_puliti.copy()})
    attesi = [in_testo_come_langchain(originale.run(codice)) for codice in CASI[nome]]
    # Lo strumento originale pulisce il codice (backtick, "python") prima di eseguirlo: il servizio
    # fa lo stesso prima di mandarlo al processo separato
    with Esecutore(dati_puliti.copy(), VELOCE) as esecutore:
        ottenuti = [esecutore.esegui(sanitize_input(codice)) for codice in CASI[nome]]
    assert ottenuti == attesi


IMPRONTA = """import hashlib
import pandas as pd
{
    "valori": hashlib.sha256(pd.util.hash_pandas_object(df, index=True).values.tobytes()).hexdigest(),
    "tipi": {colonna: repr(tipo) for colonna, tipo in df.dtypes.items()},
    "indice": [repr(df.index.dtype), int(df.index.min()), int(df.index.max())],
    "mancanti": {colonna: int(n) for colonna, n in df.isna().sum().items()},
    "booleani": {c: int(df[c].sum()) for c in df.columns if df[c].dtype == bool},
}"""


def test_dati_nel_processo_identici_a_quelli_del_servizio():
    """Il DataFrame arriva al processo separato come pickle: tipi, indice e valori (date, NaN, NaT,
    booleani, testi) devono essere identici a quelli che il servizio passa al pandas agent."""
    import app
    salvato = dict(app.stato)
    try:
        app.carica_dati_puliti()
        df = app.nuova_copia_dati(date(2026, 8, 31))  # ieri lunedì: la settimana in corso è parziale (NaT)
    finally:
        if "database" in app.stato:
            app.stato["database"].chiudi()
        app.stato.clear()
        app.stato.update(salvato)
    # I dati di prova contengono davvero i casi delicati
    assert df["settimana"].isna().any() and df["settimana"].notna().any()   # NaT e date
    assert df["ore_assenza"].isna().any()                                     # NaN
    assert df["scarti_stimati"].dtype == bool and df["scarti_stimati"].any()  # booleani
    # La stessa impronta calcolata qui (strumento originale, nel processo del test) e nel processo separato
    fuori = PythonAstREPLTool(locals={"df": df}).run(IMPRONTA)
    with Esecutore(df, VELOCE) as esecutore:
        dentro = json.loads(esecutore.esegui(IMPRONTA))
    assert dentro == json.loads(json.dumps(fuori))
    assert dentro["mancanti"]["settimana"] > 0 and dentro["tipi"]["data"] == "dtype('<M8[ns]')"


def test_avvio_in_background_e_stato_tra_le_esecuzioni(dati_puliti):
    inizio = time.perf_counter()
    with Esecutore(dati_puliti, VELOCE) as esecutore:
        assert time.perf_counter() - inizio < 0.5  # il costruttore non aspetta l'import di pandas
        assert esecutore.esegui("totale = len(df)") == ""
        assert esecutore.esegui("totale * 2") == str(2 * len(dati_puliti))
        assert esecutore.esegui("df['nuova'] = 1\nint(df['nuova'].sum())") == str(len(dati_puliti))
    assert "nuova" not in dati_puliti.columns  # il processo lavora su una copia


def test_ambiente_svuotato(dati_puliti, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-finta-solo-per-i-test-0123456789")
    monkeypatch.setenv("REDIS_URL", "redis://utente:segreto-redis@localhost:6379")
    with Esecutore(dati_puliti, VELOCE) as esecutore:
        nomi = json.loads(esecutore.esegui("import os\nsorted(os.environ)"))
        valori = esecutore.esegui("import os\nstr(dict(os.environ))")
    assert set(nomi) <= set(ambiente_vuoto())
    assert "sk-finta" not in valori and "segreto-redis" not in valori


@pytest.mark.parametrize("modulo", ["app", "database", "briefing", "esecutore", "registro"])
def test_moduli_del_servizio_non_importabili(dati_puliti, modulo):
    with Esecutore(dati_puliti, VELOCE) as esecutore:
        assert esecutore.esegui(f"import {modulo}") == f"ModuleNotFoundError: No module named '{modulo}'"


def test_cartella_temporanea_vuota_e_cancellata(dati_puliti):
    with Esecutore(dati_puliti, VELOCE) as esecutore:
        assert esecutore.esegui("import os\nos.listdir(os.getcwd())") == "[]"
        cartella = esecutore.cartella
        assert os.path.isdir(cartella)
    assert not os.path.exists(cartella)


def test_timeout_per_esecuzione(dati_puliti, caplog):
    with Esecutore(dati_puliti, Limiti(timeout_s=1, timeout_totale_s=30)) as esecutore:
        esecutore.esegui("1")  # processo pronto
        inizio = time.perf_counter()
        with caplog.at_level(logging.WARNING, logger="data_agent"):
            uscita = esecutore.esegui("while True:\n    pass")
        assert time.perf_counter() - inizio < 5
        assert "tempo massimo per un'esecuzione (1 s)" in uscita
        assert not esecutore.attivo
        # Le esecuzioni successive della stessa analisi ricevono lo stesso messaggio, senza riavviare
        assert esecutore.esegui("1 + 1") == uscita
    avvisi = [r for r in caplog.records if r.levelno == logging.WARNING and getattr(r, "limite", None)]
    assert [r.limite for r in avvisi] == ["timeout"]


def test_timeout_totale_dell_analisi(dati_puliti):
    """Ogni esecuzione (3 s) sta sotto il limite per esecuzione (10 s), ma insieme superano quello
    dell'analisi (12 s, che comprende l'attesa dell'avvio: 0,3 s sul PC, 3-5 s con 0,1 CPU)."""
    with Esecutore(dati_puliti, Limiti(timeout_s=10, timeout_totale_s=12)) as esecutore:
        esecutore.esegui("1")
        uscite = [esecutore.esegui("import time\ntime.sleep(3)") for _ in range(6)]
    assert "" in uscite  # almeno un'esecuzione è riuscita prima del limite
    assert "tempo massimo di esecuzione per questa analisi (12 s)" in uscite[-1]


def test_output_lungo_tagliato_con_una_nota(dati_puliti):
    with Esecutore(dati_puliti, VELOCE) as esecutore:
        uscita = esecutore.esegui("'x' * 25000")
        corta = esecutore.esegui("'y' * 10000")
    assert uscita == "x" * 10_000 + "\n[output troncato: mostrati 10.000 di 25.000 caratteri]"
    assert corta == "y" * 10_000  # esattamente al limite: nessun taglio


def test_codice_che_fa_uscire_il_processo(dati_puliti):
    with Esecutore(dati_puliti, VELOCE) as esecutore:
        uscita = esecutore.esegui("import os\nos._exit(7)")
        assert "ha fatto terminare il processo" in uscita
        assert not esecutore.attivo


def test_chiusura_garantita_anche_con_un_errore(dati_puliti):
    with pytest.raises(RuntimeError):
        with Esecutore(dati_puliti, VELOCE) as esecutore:
            pid = esecutore.pid
            esecutore.esegui("1")
            raise RuntimeError("errore dell'analisi")
    assert terminato(pid)


def test_chiuso_anche_se_nessuno_chiama_chiudi(dati_puliti):
    esecutore = Esecutore(dati_puliti, VELOCE)
    esecutore.esegui("1")
    pid = esecutore.pid
    del esecutore
    gc.collect()
    assert terminato(pid)


def test_il_processo_esce_se_il_data_agent_chiude_il_canale(dati_puliti):
    """Se il data agent muore, il canale si chiude e il processo esce da solo (niente orfani)."""
    esecutore = Esecutore(dati_puliti, VELOCE)
    esecutore.esegui("1")
    esecutore._processo.stdin.close()
    esecutore._processo.wait(timeout=10)
    assert terminato(esecutore.pid)
    esecutore.chiudi()


def test_due_esecutori_in_parallelo(dati_puliti):
    """Due analisi insieme: ognuna con il suo processo e le sue variabili, e le esecuzioni si
    sovrappongono nel tempo (nessuna attende l'altra). Si confrontano gli intervalli e non la durata
    totale: con 0,1 CPU (Docker) i due avvii si dividono la stessa CPU."""
    risultati, errori = {}, []
    entrambi_pronti = threading.Barrier(2, timeout=120)

    def analisi(nome: str, valore: int):
        try:
            with Esecutore(dati_puliti, VELOCE) as esecutore:
                esecutore.esegui(f"x = {valore}")
                entrambi_pronti.wait()
                inizio = time.monotonic()
                esecutore.esegui("import time\ntime.sleep(2)")
                fine = time.monotonic()
                risultati[nome] = (esecutore.esegui("x"), esecutore.pid, inizio, fine)
        except Exception as errore:  # pragma: no cover - mostrato dall'assert sotto
            errori.append(errore)

    thread = [threading.Thread(target=analisi, args=(n, v)) for n, v in (("a", 1), ("b", 2))]
    for t in thread:
        t.start()
    for t in thread:
        t.join(timeout=180)
    assert not errori
    a, b = risultati["a"], risultati["b"]
    assert a[0] == "1" and b[0] == "2"           # ognuno con le sue variabili
    assert a[1] != b[1]                          # due processi diversi
    assert max(a[2], b[2]) < min(a[3], b[3])     # le due esecuzioni si sovrappongono
    assert terminato(a[1]) and terminato(b[1])


def test_limiti_dalle_variabili_d_ambiente(monkeypatch):
    monkeypatch.setenv("ESECUTORE_TIMEOUT_S", "5")
    monkeypatch.setenv("ESECUTORE_MEMORIA_MB", "128")
    monkeypatch.setenv("ESECUTORE_CPU_S", "zero")        # non valido: default
    monkeypatch.setenv("ESECUTORE_MAX_CARATTERI", "-1")  # non valido: default
    limiti = Limiti.da_env()
    assert (limiti.timeout_s, limiti.memoria_mb, limiti.cpu_s, limiti.max_caratteri) == (5, 128, 20, 10_000)
    assert limiti.timeout_totale_s == 60


# --- Limiti che il sistema potrebbe non permettere (per esempio su Render) ---------------

class RisorseFinte:
    """Al posto del modulo resource: registra i limiti e rifiuta quelli indicati (come un sistema che non li permette)."""
    RLIMIT_AS, RLIMIT_CPU, RLIMIT_FSIZE, RLIMIT_CORE = "AS", "CPU", "FSIZE", "CORE"

    def __init__(self, rifiuta=()):
        self.rifiuta, self.applicati = set(rifiuta), {}

    def setrlimit(self, nome, valori):
        if nome in self.rifiuta:
            raise ValueError("not allowed to raise maximum limit")
        self.applicati[nome] = valori


class SegnaliFinti:
    """Al posto del modulo signal: niente cambia davvero nel processo dei test."""
    SIGXFSZ, SIG_DFL, SIGKILL = 25, 0, 9

    def __init__(self):
        self.impostati = {}

    def signal(self, numero, gestore):
        self.impostati[numero] = gestore


def test_limiti_rifiutati_dal_sistema_non_fermano_il_processo():
    import processo_codice
    risorse, segnali = RisorseFinte(rifiuta={"AS", "FSIZE"}), SegnaliFinti()
    stato = processo_codice.applica_limiti(Limiti().per_il_processo(), risorse=risorse, prctl=lambda *a: -1,
                                           segnali=segnali, linux=True)
    assert stato["memoria"] == "non attivo: ValueError: not allowed to raise maximum limit"
    assert stato["file"].startswith("non attivo: ValueError")
    assert stato["chiusura_con_il_data_agent"].startswith("non attivo: OSError")
    assert stato["cpu"] == "attivo"  # gli altri si applicano comunque
    assert risorse.applicati["CPU"] == (20, 21)


def test_limiti_permessi_tutti_attivi():
    import processo_codice
    risorse, segnali, chiamate = RisorseFinte(), SegnaliFinti(), []
    stato = processo_codice.applica_limiti(Limiti().per_il_processo(), risorse=risorse,
                                           prctl=lambda *a: chiamate.append(a) or 0, segnali=segnali, linux=True)
    assert stato == dict.fromkeys(processo_codice.LIMITI_DEL_PROCESSO, "attivo")
    assert risorse.applicati == {"AS": (256 * 1024 ** 2, 256 * 1024 ** 2), "CPU": (20, 21), "FSIZE": (0, 0), "CORE": (0, 0)}
    assert segnali.impostati == {25: 0}         # SIGXFSZ al comportamento di default
    assert chiamate == [(1, 9, 0, 0, 0)]        # PR_SET_PDEATHSIG con SIGKILL


def test_limiti_fuori_da_linux():
    import processo_codice
    stato = processo_codice.applica_limiti(Limiti().per_il_processo(), linux=False)
    assert set(stato.values()) == {"non attivo: solo Linux"}


def test_verifica_dei_limiti_e_descrizione():
    stato = verifica_limiti(Limiti())
    atteso = "attivo" if sys.platform.startswith("linux") else "non attivo: solo Linux"
    assert stato == dict.fromkeys(("memoria", "cpu", "file", "chiusura_con_il_data_agent"), atteso)
    testo = Limiti().descrizione(stato)
    assert "timeout 20 s per esecuzione: attivo" in testo and "output massimo 10000 caratteri: attivo" in testo
    assert f"memoria 256 MB: {atteso}" in testo and f"chiusura se il data agent muore: {atteso}" in testo


def test_verifica_che_non_riesce_non_ferma_niente(monkeypatch, tmp_path):
    import esecutore
    monkeypatch.setattr(esecutore, "SCRIPT", tmp_path / "non_esiste.py")
    stato = verifica_limiti(Limiti())
    assert all(valore.startswith("non verificabile") for valore in stato.values())


def test_ogni_processo_riferisce_i_suoi_limiti(dati_puliti):
    with Esecutore(dati_puliti, VELOCE) as esecutore:
        esecutore.esegui("1")
        assert esecutore.limiti_attivi == verifica_limiti(VELOCE)


# --- Solo Linux: limiti del modulo resource (si eseguono in Docker) ----------------

@SOLO_LINUX
def test_troppa_memoria(dati_puliti):
    with Esecutore(dati_puliti, VELOCE) as esecutore:
        uscita = esecutore.esegui("x = bytearray(1024 ** 3)\nlen(x)")
        assert "memoria massima (256 MB)" in uscita
        assert not esecutore.attivo


@SOLO_LINUX
def test_troppa_cpu(dati_puliti):
    with Esecutore(dati_puliti, Limiti(timeout_s=60, timeout_totale_s=120, cpu_s=2)) as esecutore:
        uscita = esecutore.esegui("while True:\n    pass")
        assert "tempo massimo di CPU (2 s)" in uscita


@SOLO_LINUX
def test_scrittura_di_file(dati_puliti, tmp_path):
    destinazione = tmp_path / "scritto.txt"
    with Esecutore(dati_puliti, VELOCE) as esecutore:
        uscita = esecutore.esegui(f"open({str(destinazione)!r}, 'w').write('x')")
        assert "scrivere un file" in uscita
    assert not destinazione.exists() or destinazione.stat().st_size == 0


@SOLO_LINUX
def test_chiusi_anche_i_processi_avviati_dal_codice(dati_puliti):
    with Esecutore(dati_puliti, VELOCE) as esecutore:
        pid_figlio = int(esecutore.esegui("import subprocess\nsubprocess.Popen(['sleep', '60']).pid"))
    time.sleep(0.5)
    assert terminato(pid_figlio)
