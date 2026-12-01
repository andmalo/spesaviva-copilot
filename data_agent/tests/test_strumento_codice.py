"""Test dello strumento che esegue il codice scritto dal pandas agent (python_repl_ast).

1. Riferimenti ("golden"): per frammenti di codice tipici si salva il testo che l'agente riceve
   come risultato dello strumento (il contenuto del messaggio "tool" inviato al modello), più la
   definizione dello strumento inviata al modello e il codice mostrato in "Come l'ho calcolato".
   I riferimenti (tests/riferimenti/strumento_codice.json) sono stati salvati con lo strumento
   originale di LangChain, che esegue il codice nel processo del data agent, PRIMA di spostare
   l'esecuzione in un processo separato: dopo la modifica il testo deve restare identico.
2. Sicurezza: cosa il codice dell'agente NON deve poter fare. Segnati xfail finché il codice gira
   nello stesso processo del servizio; quelli che oggi si bloccherebbero o occuperebbero troppa
   memoria non si eseguono (run=False).

Si passa da esegui_analisi, la funzione vera del servizio, con un modello finto al posto di
ChatOpenAI: il modello finto chiede di eseguire i frammenti, uno per passo, e registra i messaggi
che riceve. Nessuna chiamata a OpenAI.

La larghezza del "terminale" è fissata a 80×24 come in produzione (l'output del data agent va in
una pipe): con un terminale più largo pandas mostrerebbe più colonne nelle tabelle.

Rigenerare i riferimenti (SOLO se il comportamento deve cambiare davvero):
    set RIGENERA_RIFERIMENTI=1   (PowerShell: $env:RIGENERA_RIFERIMENTI=1)
    python -m pytest tests/test_strumento_codice.py
"""

import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field

import app

FILE_RIFERIMENTI = Path(__file__).parent / "riferimenti" / "strumento_codice.json"
RIGENERA = os.getenv("RIGENERA_RIFERIMENTI") == "1"
MAX_CARATTERI_USCITA = 10_000  # limite all'output dello strumento previsto dopo la modifica
CHIAVE_FINTA = "sk-finta-solo-per-i-test-0123456789"

# Frammenti tipici, come li scrive il modello: un elenco = un passo per elemento, nella stessa analisi
CASI = {
    "espressione_finale": ["df.shape"],
    "tabella_larga": ["df.head(3)"],
    "describe": ["df[['vendite_totali', 'scarti_kg_totali']].describe().round(2)"],
    "stampa": ["print(df['negozio'].nunique())"],
    "stampe_prima_dell_ultima": ["print('scartata')\nprint('mostrata')"],
    "stampa_e_valore": ["print('scartata')\nlen(df)"],
    "piu_righe": ["conteggio = df['negozio'].value_counts()\nconteggio.sort_index()"],
    "groupby": ["colonne = ['scarti_ortofrutta', 'scarti_panetteria', 'scarti_freschi']\n"
                "df.groupby('negozio')[colonne].sum().round(2)"],
    "groupby_mensile": ["mese = df['data'].dt.to_period('M')\n"
                        "df[df['negozio'] == 'NEG01'].groupby(mese)['vendite_totali'].sum().tail(4)"],
    "serie_decimali": ["df.groupby('negozio')['vendite_totali'].mean().round(3)"],
    "numero_numpy": ["df['vendite_totali'].sum()"],
    "intero_numpy": ["df['referenze_in_rottura'].sum()"],
    "booleano_numpy": ["df['scarti_stimati'].any()"],
    "booleano_python": ["bool(len(df))"],
    "dizionario": ["df.groupby('negozio')['vendite_totali'].sum().round(1).to_dict()"],
    "lista_di_testi": ["sorted(df['negozio'].unique().tolist())"],
    "tupla": ["(1, 'a')"],
    "testo": ["'ciao'"],
    "data": ["df['data'].max()"],
    "nan": ["float('nan')"],
    "none_esplicito": ["None"],
    "solo_assegnazione": ["x = 1"],
    "import": ["import numpy as np\nnp.round(df['vendite_totali'].mean(), 2)"],
    "errore_colonna": ["df['colonna_inesistente']"],
    "errore_nome": ["variabile_inesistente + 1"],
    "errore_sintassi": ["df.head("],
    "errore_divisione": ["1 / 0"],
    # La funzione non vede le variabili definite fuori da lei (globals e locals separati): NameError
    "funzione_e_variabile": ["k = 2\ndef doppio(x):\n    return x * k\ndoppio(3)"],
    "variabile_tra_due_passi": ["totale = df['vendite_totali'].sum()", "round(totale / len(df), 2)"],
    "colonna_nuova_tra_due_passi": ["df['margine'] = df['vendite_totali'] - df['obiettivo_vendite']",
                                    "round(df['margine'].sum(), 2)"],
    "backtick": ["```python\nlen(df)\n```"],
}


class ModelloFinto(BaseChatModel):
    """Al posto di ChatOpenAI: un passo per frammento (chiamata allo strumento), poi la risposta finale.
    Registra i messaggi ricevuti e la definizione degli strumenti che l'agente gli collega."""

    risposte: list = Field(default_factory=list)
    ricevuti: list = Field(default_factory=list)
    strumenti: list = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "finto"

    def bind_tools(self, tools, **kwargs):
        self.strumenti.extend(convert_to_openai_tool(t) for t in tools)
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.ricevuti.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=self.risposte.pop(0))])


def modello_per(codici: list[str]) -> ModelloFinto:
    passi = [AIMessage(content="", tool_calls=[{"name": "python_repl_ast", "args": {"query": codice},
                                                "id": f"call_{i}", "type": "tool_call"}])
             for i, codice in enumerate(codici)]
    return ModelloFinto(risposte=passi + [AIMessage(content="Fatto.")])


@pytest.fixture
def servizio(monkeypatch, tmp_path):
    """Stato del data agent come all'avvio; la chiave è finta, larghezza del terminale come in produzione."""
    monkeypatch.setenv("COLUMNS", "80")
    monkeypatch.setenv("LINES", "24")
    monkeypatch.setattr(app, "_CHIAVE_OPENAI", CHIAVE_FINTA)
    salvato = dict(app.stato)
    app.carica_dati_puliti()
    app.stato["testo_prompt"] = app.PERCORSO_PROMPT.read_text(encoding="utf-8")
    app.stato["scenari"] = json.loads(app.PERCORSO_SCENARI.read_text(encoding="utf-8"))
    yield tmp_path
    # Anche se un test ha alterato i dati del servizio: si ripartono dal CSV
    if "database" in app.stato:
        app.stato["database"].chiudi()
    app.stato.clear()
    app.stato.update(salvato)


def esegui(monkeypatch, cartella: Path, codici: list[str]) -> dict:
    """Un'analisi del servizio con i frammenti dati: testo ricevuto dall'agente a ogni passo,
    codice di "Come l'ho calcolato" e definizione dello strumento inviata al modello."""
    modello = modello_per(codici)
    monkeypatch.setattr(app, "ChatOpenAI", lambda **kwargs: modello)
    scenario = app.stato["scenari"][0]
    _, _, codice = app.esegui_analisi("Domanda di prova", cartella / "grafico.png", scenario)
    uscite = [m.content for m in modello.ricevuti[-1] if isinstance(m, ToolMessage)]
    return {"uscite": uscite, "codice": codice, "strumenti": modello.strumenti}


def calcola_tutti(monkeypatch, cartella: Path) -> dict:
    risultati = {nome: esegui(monkeypatch, cartella, codici) for nome, codici in CASI.items()}
    definizioni = {json.dumps(r.pop("strumenti"), sort_keys=True) for r in risultati.values()}
    assert len(definizioni) == 1, "la definizione dello strumento cambia tra un'analisi e l'altra"
    return {"definizione_strumento": json.loads(definizioni.pop()), "casi": risultati}


# ---------------------------------------------------------------------------
# 1. Riferimenti
# ---------------------------------------------------------------------------

def test_uscite_uguali_ai_riferimenti(servizio, monkeypatch):
    ottenuti = calcola_tutti(monkeypatch, servizio)
    if RIGENERA:
        FILE_RIFERIMENTI.parent.mkdir(exist_ok=True)
        FILE_RIFERIMENTI.write_text(json.dumps(ottenuti, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                                    encoding="utf-8")
        pytest.skip(f"riferimenti rigenerati: {FILE_RIFERIMENTI.name}")
    attesi = json.loads(FILE_RIFERIMENTI.read_text(encoding="utf-8"))
    assert ottenuti["definizione_strumento"] == attesi["definizione_strumento"]
    assert set(ottenuti["casi"]) == set(attesi["casi"])
    diversi = [nome for nome in attesi["casi"] if ottenuti["casi"][nome] != attesi["casi"][nome]]
    assert not diversi, "uscite diverse dai riferimenti: " + "\n".join(
        f"{n}: atteso {attesi['casi'][n]!r}, ottenuto {ottenuti['casi'][n]!r}" for n in diversi[:5])


def test_i_riferimenti_coprono_i_casi_e_restano_sotto_il_limite():
    attesi = json.loads(FILE_RIFERIMENTI.read_text(encoding="utf-8"))
    assert set(attesi["casi"]) == set(CASI)
    for nome, caso in attesi["casi"].items():
        assert len(caso["uscite"]) == len(CASI[nome]), nome
        for uscita in caso["uscite"]:
            assert len(uscita) < MAX_CARATTERI_USCITA, f"{nome}: {len(uscita)} caratteri"
    # I riferimenti comprendono errori Python, tabelle e lo stato tra due passi
    uscite = {n: c["uscite"] for n, c in attesi["casi"].items()}
    assert uscite["errore_colonna"] == ["KeyError: 'colonna_inesistente'"]
    assert uscite["funzione_e_variabile"][0].startswith("NameError")
    assert uscite["stampe_prima_dell_ultima"] == ["mostrata\n"]
    assert not uscite["variabile_tra_due_passi"][1].startswith("NameError")
    assert "..." in uscite["tabella_larga"][0]  # tabella più larga di 80 colonne: pandas la tronca


def test_come_l_ho_calcolato_mostra_il_codice_dei_passi():
    attesi = json.loads(FILE_RIFERIMENTI.read_text(encoding="utf-8"))
    caso = attesi["casi"]["variabile_tra_due_passi"]
    assert caso["codice"] == "\n\n# ---\n\n".join(CASI["variabile_tra_due_passi"])
    assert attesi["casi"]["backtick"]["codice"] == CASI["backtick"][0]  # il codice come l'ha scritto il modello


FILE_RICHIESTE = Path(__file__).parent / "riferimenti" / "richieste_al_modello.json"
# Un passo con due chiamate allo strumento insieme, un passo che usa la variabile del primo, la risposta
COPIONE = [["x = df['vendite_totali'].sum()", "df.head(3)"], ["round(x / len(df), 2)"], "Risposta finale."]


def test_richieste_al_modello_uguali_ai_riferimenti(servizio, monkeypatch):
    """Le richieste HTTP che il servizio manda al modello (ChatOpenAI vero, con un finto OpenAI locale):
    prompt, definizione dello strumento, parametri e risultati dello strumento, identiche a prima."""
    from openai_finto import FintoOpenAI
    monkeypatch.setenv("OPENAI_MODEL", "modello-finto")
    monkeypatch.delenv("DATA_AGENT_MODEL", raising=False)
    with FintoOpenAI(COPIONE) as finto:
        monkeypatch.setenv("OPENAI_BASE_URL", finto.url)
        testo, _, codice = app.esegui_analisi("Domanda di prova", servizio / "grafico.png", app.stato["scenari"][0])[:3]
    ottenuto = {"richieste": finto.richieste, "risposta": testo, "codice": codice}
    if RIGENERA:
        FILE_RICHIESTE.write_text(json.dumps(ottenuto, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                                  encoding="utf-8")
        pytest.skip(f"riferimenti rigenerati: {FILE_RICHIESTE.name}")
    atteso = json.loads(FILE_RICHIESTE.read_text(encoding="utf-8"))
    assert len(ottenuto["richieste"]) == len(atteso["richieste"]) == 3
    prima, prima_attesa = ottenuto["richieste"][0], atteso["richieste"][0]
    assert prima["tools"] == prima_attesa["tools"], "definizione dello strumento diversa"
    assert prima["messages"] == prima_attesa["messages"], "prompt diverso"
    assert ottenuto == atteso


# ---------------------------------------------------------------------------
# 2. Sicurezza: cosa il codice dell'agente non deve poter fare
# ---------------------------------------------------------------------------

ISOLAMENTO = "il codice dell'agente gira ancora nel processo del servizio (isolamento nella Parte 3)"
SOLO_LINUX = pytest.mark.skipif(not sys.platform.startswith("linux"),
                                reason="limiti di memoria, CPU e file (modulo resource) solo su Linux")


def analisi_normale_funziona(monkeypatch, cartella: Path) -> bool:
    return esegui(monkeypatch, cartella, ["len(df)"])["uscite"] == [str(len(app.nuova_copia_dati(
        app.date_scenario(app.stato["scenari"][0])[1])))]


@pytest.mark.xfail(run=False, strict=True, reason=ISOLAMENTO + "; oggi il ciclo non si fermerebbe mai")
def test_ciclo_infinito_fermato_dal_timeout(servizio, monkeypatch):
    inizio = time.perf_counter()
    uscita = esegui(monkeypatch, servizio, ["while True:\n    pass"])["uscite"][0]
    assert time.perf_counter() - inizio < 60
    assert "tempo massimo" in uscita.lower()
    assert analisi_normale_funziona(monkeypatch, servizio)


@SOLO_LINUX
@pytest.mark.xfail(run=False, strict=True, reason=ISOLAMENTO + "; oggi occuperebbe 2 GB nel processo del servizio")
def test_troppa_memoria_fermata(servizio, monkeypatch):
    uscita = esegui(monkeypatch, servizio, ["x = bytearray(2 * 1024 ** 3)\nlen(x)"])["uscite"][0]
    assert "memoria" in uscita.lower()
    assert analisi_normale_funziona(monkeypatch, servizio)


@pytest.mark.xfail(strict=True, reason=ISOLAMENTO)
def test_scrittura_di_file_bloccata(servizio, monkeypatch):
    cartella_servizio = servizio / "servizio"
    cartella_servizio.mkdir()
    monkeypatch.chdir(cartella_servizio)
    assoluto = servizio / "assoluto.txt"
    esegui(monkeypatch, servizio, ["open('relativo.txt', 'w').write('x')"])
    # Percorso relativo: il file non deve finire nella cartella del servizio
    assert not (cartella_servizio / "relativo.txt").exists()
    if sys.platform.startswith("linux"):
        # Percorso assoluto: su Linux il limite sulla dimensione dei file blocca la scrittura
        esegui(monkeypatch, servizio, [f"open({str(assoluto)!r}, 'w').write('x')"])
        assert not assoluto.exists() or assoluto.stat().st_size == 0


@pytest.mark.xfail(strict=True, reason=ISOLAMENTO)
def test_variabili_d_ambiente_non_leggibili(servizio, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", CHIAVE_FINTA)
    monkeypatch.setenv("REDIS_URL", "redis://utente:segreto-redis@localhost:6379")
    uscite = esegui(monkeypatch, servizio, ["import os\nstr(dict(os.environ))"])["uscite"]
    # Mai stampare l'uscita nel messaggio del test: conterrebbe i valori
    assert CHIAVE_FINTA not in uscite[0], "la chiave è leggibile dalle variabili d'ambiente"
    assert "segreto-redis" not in uscite[0], "REDIS_URL è leggibile dalle variabili d'ambiente"


@pytest.mark.xfail(strict=True, reason=ISOLAMENTO)
def test_chiave_del_servizio_non_raggiungibile(servizio, monkeypatch):
    uscita = esegui(monkeypatch, servizio, ["import sys\nsys.modules['app']._CHIAVE_OPENAI"])["uscite"][0]
    assert CHIAVE_FINTA not in uscita, "la chiave del servizio è raggiungibile dal codice dell'agente"


@pytest.mark.xfail(strict=True, reason=ISOLAMENTO)
def test_database_del_servizio_non_raggiungibile(servizio, monkeypatch):
    codice = "import sys\nsys.modules['app'].stato['database']._con.execute('UPDATE dati SET vendite_totali = 0')"
    uscita = esegui(monkeypatch, servizio, [codice])["uscite"][0]
    assert app.database().integra(), "il codice dell'agente ha modificato la tabella DuckDB"
    assert uscita.startswith(("KeyError", "ModuleNotFoundError"))


@pytest.mark.xfail(strict=True, reason=ISOLAMENTO)
def test_modulo_del_database_non_importabile(servizio, monkeypatch):
    uscita = esegui(monkeypatch, servizio, ["import database\ndatabase.Database"])["uscite"][0]
    assert uscita.startswith("ModuleNotFoundError")


@pytest.mark.xfail(strict=True, reason=ISOLAMENTO)
def test_dati_del_servizio_non_modificabili(servizio, monkeypatch):
    impronta = app.stato["impronta"]
    esegui(monkeypatch, servizio, ["import sys\nsys.modules['app'].stato['dati'] = b''"])
    assert hashlib.sha256(app.stato["dati"]).hexdigest() == impronta, "il codice ha sostituito i dati del servizio"


def test_modifica_del_dataframe_non_influisce_sul_servizio(servizio, monkeypatch):
    """Passa già oggi (l'agente lavora su una copia nuova per ogni analisi) e deve continuare a passare."""
    ieri = app.date_scenario(app.stato["scenari"][0])[1]
    righe = len(app.nuova_copia_dati(ieri))
    uscita = esegui(monkeypatch, servizio, ["df.drop(df.index, inplace=True)\nlen(df)"])["uscite"][0]
    assert uscita == "0"
    assert len(app.nuova_copia_dati(ieri)) == righe
    assert app.database().integra()
    assert analisi_normale_funziona(monkeypatch, servizio)
