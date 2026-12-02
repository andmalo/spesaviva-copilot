"""Servizio FastAPI del data agent.

- POST /analizza: domanda in linguaggio naturale, analizzata dal pandas agent
  (risposta, grafico disegnato dal codice, codice eseguito, token).
- POST /briefing, /soglie, /confronto: calcoli deterministici, solo pandas, nessun LLM.
- GET /scenari/{id}/date: date di riferimento dello scenario (calcolate solo qui, vedi date_scenario.py).
- GET /versione: impronta dei dati, modello e hash del prompt (chiave della cache del back end).
Ogni richiesta porta l'id dello scenario della demo (data di "oggi" e negozio).

Avvio (dalla cartella principale del progetto, con il .venv attivo):
    python data_agent/app.py
"""

import hashlib
import json
import logging
import os
import pickle
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

# Backend "Agg": matplotlib disegna solo su file, senza aprire finestre.
# Va impostato prima di qualsiasi import di matplotlib.pyplot (anche da parte dell'agente).
import matplotlib

matplotlib.use("Agg")

import openai
import pandas as pd
import uvicorn
from dotenv import dotenv_values
from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from langchain_core.callbacks import BaseCallbackHandler, UsageMetadataCallbackHandler
from langchain_experimental.agents import create_pandas_dataframe_agent
from langchain_experimental.tools.python.tool import PythonAstREPLTool, sanitize_input
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, PrivateAttr

from briefing import (REGOLE_BRIEFING, REGOLE_CONFRONTO, REGOLE_SOGLIE, confronta_negozi, controlla_soglie,
                      kpi_periodo, prepara_briefing, soglie_superate, testo_confronto, testo_kpi, testo_soglie)
from database import Database
from date_scenario import date_riferimento, date_scenario
from esecutore import Esecutore, Limiti, verifica_limiti
from grafici import disegna_grafico, estrai_blocco_grafico
from pulizia import riepilogo_pulizia
from pulizia_grafici import avvia_pulizia, ferma_pulizia, intervallo_da_env
from registro import (DETTAGLI_RICHIESTA, FORMATO_ID, ID_RICHIESTA, annota, configura_log, imposta_valori_riservati,
                      taglia)
from validazione import DatasetNonValido, carica_e_valida

CARTELLA_AGENTE = Path(__file__).resolve().parent
CARTELLA_PROGETTO = CARTELLA_AGENTE.parent
PERCORSO_CSV = CARTELLA_PROGETTO / "data" / "dati_negozi.csv"
PERCORSO_PROMPT = CARTELLA_AGENTE / "prompt_data_agent.txt"
PERCORSO_SCENARI = CARTELLA_PROGETTO / "backend" / "scenari.json"  # lo stesso file del back end
CARTELLA_GRAFICI = CARTELLA_AGENTE / "charts"

# ---------------------------------------------------------------------------
# Configurazione dal .env
# ---------------------------------------------------------------------------
# Il .env si legge con dotenv_values (un dizionario) e NON con load_dotenv:
# così la chiave OpenAI non finisce in os.environ, che il codice generato
# dall'agente potrebbe leggere.
VALORI_ENV = dotenv_values(CARTELLA_PROGETTO / ".env")

# Variabili non segrete, copiate in os.environ. Tutte le altre del .env sono trattate come riservate.
VARIABILI_PUBBLICHE = {
    "OPENAI_MODEL", "ORCHESTRATOR_MODEL", "DATA_AGENT_MODEL",
    # Non più usate (data e negozio vengono dallo scenario), ma possono restare nel .env
    "DATA_RIFERIMENTO", "NEGOZIO_UTENTE",
    "BACKEND_PORT", "DATA_AGENT_PORT", "CHROMA_PORT",
    "LIMITE_RICHIESTE_MINUTO", "TETTO_TOKEN_GIORNALIERO",
    "LOG_LEVEL", "LOG_FORMAT", "PULIZIA_GRAFICI_MINUTI",
    "CACHE_MAX_VOCI", "CACHE_TTL_MINUTI", "MAX_CHIAMATE_OPENAI",
    # Limiti del processo che esegue il codice del pandas agent (esecutore.py) e coda delle analisi
    "ESECUTORE_TIMEOUT_S", "ESECUTORE_TIMEOUT_TOTALE_S", "ESECUTORE_CPU_S", "ESECUTORE_MEMORIA_MB",
    "ESECUTORE_MAX_CARATTERI", "ANALISI_IN_CONTEMPORANEA", "ANALISI_ATTESA_MAX_S",
}
for _nome in VARIABILI_PUBBLICHE:
    if VALORI_ENV.get(_nome) and _nome not in os.environ:
        os.environ[_nome] = VALORI_ENV[_nome]



def memoria_non_ispezionabile(linux: bool | None = None, prctl=None) -> str:
    """Linux: PR_SET_DUMPABLE a 0. La memoria del processo (/proc/<pid>/mem) e le sue variabili
    d'ambiente (/proc/<pid>/environ) diventano leggibili solo da root, anche per i processi dello
    stesso utente, come quello che esegue il codice dell'agente: qui c'è la chiave OpenAI.
    Restituisce "attivo" oppure "non attivo: motivo"; se il sistema non lo permette il servizio parte
    comunque (lo dice la riga di log all'avvio). linux e prctl si passano solo nei test."""
    if linux is None:
        linux = sys.platform.startswith("linux")
    if not linux:
        return "non attivo: solo Linux"
    try:
        import ctypes
        funzione = prctl or ctypes.CDLL(None, use_errno=True).prctl
        if funzione(4, 0, 0, 0, 0) != 0:  # 4 = PR_SET_DUMPABLE
            return f"non attivo: prctl(PR_SET_DUMPABLE) rifiutata (errno {ctypes.get_errno()})"
    except (OSError, AttributeError, TypeError) as errore:
        return f"non attivo: {type(errore).__name__}: {errore}"
    return "attivo"


PROTEZIONE_MEMORIA = memoria_non_ispezionabile()
MEMORIA_PROTETTA = PROTEZIONE_MEMORIA == "attivo"

# La chiave resta solo in questa variabile e si passa esplicitamente a ChatOpenAI.
# Se fosse impostata anche nella shell, la si toglie comunque da os.environ.
_CHIAVE_OPENAI = os.environ.pop("OPENAI_API_KEY", None) or VALORI_ENV.get("OPENAI_API_KEY")
# In produzione (avvia.mjs produzione) la chiave arriva da standard input e non come variabile
# d'ambiente: le variabili iniziali di un processo restano leggibili in /proc/self/environ
# anche dopo os.environ.pop, e il codice scritto dall'agente potrebbe leggerle.
if os.environ.get("CHIAVE_DA_STDIN") == "1":
    _CHIAVE_OPENAI = sys.stdin.readline().strip() or None

# Valori che non devono mai comparire in una risposta (quelli molto corti si ignorano,
# per non bloccare risposte normali)
VALORI_RISERVATI = sorted(
    # Mai i valori fatti solo di cifre: non sono segreti, e bloccherebbero risposte con quel numero
    {v for k, v in VALORI_ENV.items() if k not in VARIABILI_PUBBLICHE and v and len(v) >= 6 and not v.isdigit()}
    | ({_CHIAVE_OPENAI} if _CHIAVE_OPENAI else set()),
    key=len, reverse=True,
)
MESSAGGIO_BLOCCATO = ("La risposta è stata bloccata perché conteneva informazioni riservate. "
                      "Riformula la domanda sui dati del negozio.")
MESSAGGIO_OCCUPATO = "Il servizio sta già facendo un'altra analisi dei dati: riprova tra poco."
MESSAGGIO_DATI_ALTERATI = ("L'analisi è stata scartata: il codice eseguito ha modificato i dati del servizio, "
                           "che sono stati ricaricati. Riprova la domanda.")

# Log strutturato (registro.py): lo stesso filtro dei segreti vale anche per ogni riga di log
imposta_valori_riservati(VALORI_RISERVATI)
configura_log()

# Limiti alle chiamate OpenAI, per evitare loop e costi imprevisti
MAX_TOKEN_RISPOSTA = 2000     # con meno token il codice scritto dall'agente veniva troncato
MAX_PASSI_PER_DOMANDA = 5     # ogni passo dell'agente è una chiamata al modello
MAX_SECONDI_PER_DOMANDA = 90
TIMEOUT_CHIAMATA = 60         # secondi per una singola chiamata a OpenAI
RIGHE_ANTEPRIMA = 3           # righe di esempio del DataFrame incluse nel prompt
MAX_CARATTERI_CODICE = 4000   # codice mostrato in "Come l'ho calcolato": oltre si tronca
MAX_GIORNI_PERIODO = 400      # periodo massimo per soglie e confronto

logger = logging.getLogger("data_agent")


def numero_positivo(nome: str, predefinito):
    """Valore della variabile d'ambiente (stesso tipo del default); mancante, non valido o <= 0: il default."""
    try:
        valore = type(predefinito)(os.getenv(nome, ""))
    except ValueError:
        return predefinito
    return valore if valore > 0 else predefinito


# Analisi del pandas agent in contemporanea (ognuna con il suo processo per il codice): le altre
# aspettano in coda fino a ATTESA_MAX_ANALISI_S, poi ricevono 503. Briefing, soglie e confronto no.
# Con 512 MB (Render gratuito) una sola; su un'istanza con più memoria si può alzare.
ANALISI_IN_CONTEMPORANEA = numero_positivo("ANALISI_IN_CONTEMPORANEA", 1)
ATTESA_MAX_ANALISI_S = numero_positivo("ANALISI_ATTESA_MAX_S", 30.0)
POSTI_ANALISI = threading.BoundedSemaphore(ANALISI_IN_CONTEMPORANEA)

# Stato caricato all'avvio e condiviso tra le richieste (solo in lettura).
# I dati puliti sono conservati come bytes (immutabili) e ogni richiesta ne ricostruisce
# una copia nuova: anche se il codice dell'agente modificasse la sua copia, o arrivasse
# a questo dizionario, la richiesta successiva parte dai dati originali.
stato = {}


def contiene_dati_riservati(testo: str) -> bool:
    """Vero se il testo contiene "sk-" (inizio delle chiavi OpenAI) o un valore riservato del .env."""
    return "sk-" in testo or any(valore in testo for valore in VALORI_RISERVATI)


def carica_dati_puliti() -> None:
    """Legge, valida e pulisce il CSV; conserva i dati come bytes con l'impronta sha256 (per il
    pandas agent) e nella tabella DuckDB in memoria (per gli strumenti fissi), all'avvio o se alterati.
    Se il CSV non è valido solleva DatasetNonValido."""
    df_pulito, report = carica_e_valida(PERCORSO_CSV)
    stato["dati"] = pickle.dumps(df_pulito)
    stato["impronta"] = hashlib.sha256(stato["dati"]).hexdigest()
    stato["riepilogo_pulizia"] = riepilogo_pulizia(report)
    logger.info("Dati caricati: %d righe dopo la pulizia", len(df_pulito))
    vecchio = stato.get("database")
    stato["database"] = Database(df_pulito)
    if vecchio is not None:
        vecchio.chiudi()


def database() -> Database:
    """Il database DuckDB degli strumenti fissi. L'impronta della tabella non si controlla qui:
    si controlla alla fine di ogni analisi del pandas agent (controlla_database_dopo_analisi)."""
    return stato["database"]


def controlla_database_dopo_analisi() -> bool:
    """Controllo dell'impronta della tabella DuckDB alla fine di ogni /analizza, anche se finisce
    con un errore: il codice scritto dal pandas agent gira nello stesso processo ed è l'unico che
    potrebbe modificare la tabella (le richieste la leggono solo con interroga()).
    Se l'impronta non torna, i dati si ricaricano dal CSV e si restituisce False: la risposta
    dell'analisi va scartata. Limiti: uno strumento fisso che gira nello stesso momento di
    un'analisi potrebbe leggere i dati alterati prima del controllo; è una protezione contro
    modifiche accidentali, non contro un attaccante determinato (vedi README)."""
    db = stato.get("database")
    if db is not None and db.integra():
        return True
    logger.warning("Tabella DuckDB alterata durante un'analisi: dati ricaricati dal CSV, risposta scartata")
    carica_dati_puliti()
    return False


def nuova_copia_dati(fino_a: date) -> pd.DataFrame:
    """Copia profonda e indipendente dei dati puliti, nuova per ogni analisi del pandas agent
    (/analizza), con i soli giorni fino a fino_a (ieri dello scenario): l'agente non vede il "futuro".
    Gli strumenti fissi (briefing, soglie, confronto) non la usano: leggono le righe da DuckDB.
    Se l'impronta non torna (dati alterati), i dati si ricaricano dal CSV."""
    if hashlib.sha256(stato["dati"]).hexdigest() != stato["impronta"]:
        logger.error("Dati in memoria alterati: ricaricati dal CSV")
        carica_dati_puliti()
    # I bytes li ha creati questo servizio: pickle.loads non riceve mai dati esterni
    df = pickle.loads(stato["dati"])
    df = df[df["data"].dt.date <= fino_a].copy()
    # La settimana che finisce dopo fino_a ora è parziale: la colonna settimana va svuotata
    parziale = df["settimana"].notna() & ((df["settimana"] + pd.Timedelta(days=6)).dt.date > fino_a)
    df.loc[parziale, "settimana"] = pd.NaT
    return df.reset_index(drop=True)


def leggi_scenario(id_scenario: str | None) -> dict:
    """Scenario della richiesta: solo un id della lista (se manca, il primo).
    Date e negozi liberi non si accettano mai."""
    if id_scenario is None or id_scenario == "":
        scenario = stato["scenari"][0]
    else:
        scenario = next((s for s in stato["scenari"] if s["id"] == id_scenario), None)
        if scenario is None:
            raise HTTPException(status_code=400, detail="Scenario della demo non valido.")
    annota(scenario=scenario["id"])  # per la riga di log di fine richiesta
    return scenario


def modello_data_agent() -> str:
    """DATA_AGENT_MODEL se impostato, altrimenti OPENAI_MODEL."""
    return os.getenv("DATA_AGENT_MODEL") or os.getenv("OPENAI_MODEL")


class ContaChiamate(BaseCallbackHandler):
    """Conta le chiamate al modello di una singola analisi (solo per il log)."""

    def __init__(self):
        self.chiamate = 0

    def on_chat_model_start(self, serialized, messages, **kwargs):
        self.chiamate += 1


class StrumentoCodiceIsolato(PythonAstREPLTool):
    """Lo strumento python_repl_ast del pandas agent, con lo stesso nome, descrizione e parametri (il
    modello riceve la stessa definizione), ma il codice gira nel processo separato dell'Esecutore."""

    _esecutore: Esecutore = PrivateAttr()

    @classmethod
    def con(cls, esecutore: Esecutore) -> "StrumentoCodiceIsolato":
        strumento = cls()
        strumento._esecutore = esecutore
        return strumento

    def _run(self, query: str, run_manager=None) -> str:
        if self.sanitize_input:
            query = sanitize_input(query)
        return self._esecutore.esegui(query)


def registra_limiti(limiti: Limiti) -> dict:
    """Riga di log all'avvio: dove gira il codice del pandas agent e, limite per limite, "attivo" oppure
    "non attivo: motivo". I limiti del processo si provano davvero (verifica_limiti); uno che il sistema non
    permette non ferma il servizio. Livello warning se qualcosa non è attivo (per esempio su Windows)."""
    stato = verifica_limiti(limiti)
    tutto = {**stato, "memoria_del_data_agent_protetta": PROTEZIONE_MEMORIA}
    non_attivi = [nome for nome, valore in tutto.items() if valore != "attivo"]
    logger.log(logging.WARNING if non_attivi else logging.INFO,
               "codice del pandas agent in un processo separato: %s; memoria del data agent protetta "
               "(PR_SET_DUMPABLE): %s; analisi in contemporanea %d, attesa massima in coda %g s",
               limiti.descrizione(stato), PROTEZIONE_MEMORIA, ANALISI_IN_CONTEMPORANEA, ATTESA_MAX_ANALISI_S,
               extra={"limiti": tutto, "limiti_non_attivi": non_attivi})
    return tutto


@asynccontextmanager
async def ciclo_di_vita(app: FastAPI):
    """All'avvio controlla la configurazione, carica e pulisce i dati una sola volta."""
    if not _CHIAVE_OPENAI:
        raise RuntimeError("Variabile OPENAI_API_KEY mancante nel file .env")
    if not os.getenv("OPENAI_MODEL"):
        raise RuntimeError("Variabile OPENAI_MODEL mancante nel file .env")
    if modello_data_agent() == "nome-del-modello":
        raise RuntimeError("Il modello del data agent nel file .env contiene ancora il valore di esempio")

    try:
        carica_dati_puliti()
    except DatasetNonValido as errore:
        # Il servizio non parte a metà: senza dati validi si ferma con il motivo
        logger.error("Dataset non valido, il data agent non parte. %s", errore)
        raise
    stato["testo_prompt"] = PERCORSO_PROMPT.read_text(encoding="utf-8")
    stato["scenari"] = json.loads(PERCORSO_SCENARI.read_text(encoding="utf-8"))
    registra_limiti(Limiti.da_env())
    # Grafici più vecchi di 24 ore: un giro subito e poi uno ogni PULIZIA_GRAFICI_MINUTI
    pulizia = avvia_pulizia(CARTELLA_GRAFICI, intervallo_da_env())
    try:
        yield
    finally:
        # Alla chiusura il task si ferma pulito, prima di liberare lo stato
        await ferma_pulizia(pulizia)
        if "database" in stato:
            stato["database"].chiudi()
        stato.clear()


app = FastAPI(title="Data agent", lifespan=ciclo_di_vita)

CARTELLA_GRAFICI.mkdir(exist_ok=True)
app.mount("/charts", StaticFiles(directory=CARTELLA_GRAFICI), name="charts")

# Rotte chiamate spesso (controllo di stato, grafici): la loro riga di log è a livello debug
ROTTE_DI_SERVIZIO = ("/health", "/charts/")


@app.middleware("http")
async def registra_richiesta(request: Request, call_next):
    """requestId dall'intestazione X-Request-Id del back end (o nuovo) e una riga di log a fine richiesta."""
    ricevuto = request.headers.get("x-request-id", "")
    id_richiesta = ricevuto if FORMATO_ID.match(ricevuto) else str(uuid.uuid4())
    gettone_id = ID_RICHIESTA.set(id_richiesta)
    dettagli = {}
    gettone_dettagli = DETTAGLI_RICHIESTA.set(dettagli)
    inizio = time.perf_counter()
    stato_http = 500
    try:
        risposta = await call_next(request)
        stato_http = risposta.status_code
        return risposta
    finally:
        riga = {
            "metodo": request.method,
            "rotta": request.url.path,
            "durata_ms": round((time.perf_counter() - inizio) * 1000),
            "esito": "ok" if stato_http < 400 else "errore",
            "stato": stato_http,
            **dettagli,
        }
        if stato_http >= 500:
            livello = logging.ERROR
        elif stato_http < 400 and request.url.path.startswith(ROTTE_DI_SERVIZIO):
            livello = logging.DEBUG
        else:
            livello = logging.INFO
        logger.log(livello, "richiesta completata", extra=riga)
        DETTAGLI_RICHIESTA.reset(gettone_dettagli)
        ID_RICHIESTA.reset(gettone_id)


class Domanda(BaseModel):
    domanda: str
    scenario: str | None = None


class Periodo(BaseModel):
    inizio: str  # AAAA-MM-GG
    fine: str    # AAAA-MM-GG
    scenario: str | None = None


class RichiestaBriefing(BaseModel):
    scenario: str | None = None


def costruisci_prompt(scenario: dict) -> str:
    """Riempie i segnaposto del prompt con la data e il negozio dello scenario."""
    d = date_riferimento(scenario)
    return stato["testo_prompt"].format(
        oggi=d["oggi"],
        ieri=d["ieri"],
        inizio_settimana=d["inizio_settimana"],
        mese_corrente=d["mese_corrente"],
        negozio=scenario["negozio"],
    )


def grafico_dalla_risposta(testo: str, percorso_grafico: Path) -> str:
    """Toglie dalla risposta il blocco ```json del grafico e, se la spec è valida, disegna il grafico.
    Restituisce il testo senza il blocco. Se manca o non è valido: nessun grafico, solo una riga di log."""
    testo_pulito, spec, motivo = estrai_blocco_grafico(testo)
    if spec is None:
        logger.warning("Grafico non prodotto: %s", motivo)
        return testo_pulito
    try:
        creato, motivo = disegna_grafico(spec, percorso_grafico)
    except Exception as errore:
        creato, motivo = False, f"errore nel disegno ({type(errore).__name__})"
    if not creato:
        # La spec scartata (solo dati del grafico, già passati dal filtro) aiuta a capire il motivo
        logger.warning("Grafico non prodotto: %s | spec: %s", motivo, json.dumps(spec, ensure_ascii=False)[:500])
    return testo_pulito


def url_grafico(request: Request, nome: str, percorso: Path) -> str | None:
    """URL del grafico, solo se il file è stato davvero creato."""
    return f"{str(request.base_url).rstrip('/')}/charts/{nome}" if percorso.exists() else None


def messaggio_errore(errore: Exception) -> str:
    """Traduce l'errore in un messaggio in italiano, senza mai riportare il testo originale
    (i messaggi di OpenAI possono contenere parti della chiave API)."""
    if isinstance(errore, openai.AuthenticationError):
        return "Chiave API OpenAI non valida o non autorizzata: controlla OPENAI_API_KEY nel file .env."
    if isinstance(errore, openai.RateLimitError):
        return "Limite di utilizzo OpenAI raggiunto (troppe richieste o credito esaurito). Riprova più tardi."
    if isinstance(errore, (openai.APITimeoutError, TimeoutError)):
        return "OpenAI non ha risposto in tempo. Riprova più tardi."
    if isinstance(errore, openai.APIConnectionError):
        return "Impossibile collegarsi a OpenAI: controlla la connessione di rete."
    if isinstance(errore, openai.BadRequestError):
        return "OpenAI ha rifiutato la richiesta: controlla che OPENAI_MODEL nel file .env sia un modello valido."
    return f"Errore interno durante l'analisi ({type(errore).__name__})."


def codice_eseguito(passi: list) -> str | None:
    """Codice Python eseguito dall'agente nei passi intermedi, per "Come l'ho calcolato".
    Solo il codice (non i risultati), troncato e passato dal filtro sui dati riservati:
    se contiene qualcosa di riservato non si mostra nulla."""
    blocchi = []
    for azione, _risultato in passi:
        ingresso = azione.tool_input
        codice = ingresso.get("query") if isinstance(ingresso, dict) else ingresso
        if isinstance(codice, str) and codice.strip():
            blocchi.append(codice.strip())
    if not blocchi:
        return None
    testo = "\n\n# ---\n\n".join(blocchi)
    if contiene_dati_riservati(testo):
        logger.warning("Codice dell'analisi non mostrato: conteneva informazioni riservate")
        return None
    if len(testo) > MAX_CARATTERI_CODICE:
        testo = testo[:MAX_CARATTERI_CODICE] + "\n# ... (codice troncato)"
    return testo


def esegui_analisi(domanda: str, percorso_grafico: Path, scenario: dict,
                   callbacks: list | None = None) -> tuple[str, dict, str | None, str | None]:
    """Fa analizzare la domanda al pandas agent su una copia nuova dei dati.

    Restituisce (testo della risposta, token usati, codice eseguito, limite scattato); i token sono un
    dizionario con totale, ingresso (di cui dalla cache) e uscita. Il testo è già passato
    dal filtro sui dati riservati e non contiene più il blocco del grafico, che se valido è stato
    disegnato in percorso_grafico. Il codice scritto dall'agente gira in un processo separato
    (esecutore.py), avviato subito: si prepara mentre il modello scrive il primo codice. Il limite
    scattato (tempo, memoria...) è None se il codice non è stato fermato; se c'è, /analizza lo
    segnala con codice_fermato e il back end aggiunge una nota per l'utente nella lingua della
    conversazione (la risposta del data agent la riceve il modello dell'orchestratore, non l'utente).
    Le eccezioni di OpenAI risalgono al chiamante.
    """
    contatore = UsageMetadataCallbackHandler()
    chiamate = ContaChiamate()
    llm = ChatOpenAI(
        model=modello_data_agent(),
        api_key=_CHIAVE_OPENAI,  # passata esplicitamente: non è in os.environ
        temperature=0,
        max_tokens=MAX_TOKEN_RISPOSTA,
        max_retries=0,
        timeout=TIMEOUT_CHIAMATA,
        callbacks=[contatore, chiamate, *(callbacks or [])],
    )
    dati = nuova_copia_dati(date_scenario(scenario)[1])
    # Il processo per il codice parte subito, in background: import di pandas e dati mentre il modello
    # scrive il primo codice. Si chiude sempre all'uscita dal blocco, anche con un errore.
    with Esecutore(dati) as esecutore:
        agente = create_pandas_dataframe_agent(
            llm,
            dati,  # per il prompt (anteprima delle righe): il codice non gira più in questo processo
            agent_type="tool-calling",
            prefix=costruisci_prompt(scenario),
            number_of_head_rows=RIGHE_ANTEPRIMA,
            max_iterations=MAX_PASSI_PER_DOMANDA,
            max_execution_time=MAX_SECONDI_PER_DOMANDA,
            allow_dangerous_code=True,
            return_intermediate_steps=True,  # per "Come l'ho calcolato"
        )
        # Stessa definizione dello strumento (il modello non vede differenze), esecuzione nel processo separato
        agente.tools = [StrumentoCodiceIsolato.con(esecutore)]
        risultato = agente.invoke({"input": domanda})
        limite = esecutore.limite
    usi = contatore.usage_metadata.values()
    token = {
        "totale": sum(uso.get("total_tokens", 0) for uso in usi),
        "ingresso": sum(u.get("input_tokens", 0) for u in usi),
        "cache": sum((u.get("input_token_details") or {}).get("cache_read", 0) for u in usi),
        "uscita": sum(u.get("output_tokens", 0) for u in usi),
    }

    # Una riga di log per analisi, per misurare costi e chiamate
    logger.info("analisi completata", extra={
        "modello": modello_data_agent(), "chiamate": chiamate.chiamate,
        "token_ingresso": token["ingresso"], "token_cache": token["cache"], "token_uscita": token["uscita"],
    })

    # Filtro sul testo grezzo, blocco del grafico compreso
    testo = str(risultato["output"])
    if contiene_dati_riservati(testo):
        logger.warning("Risposta bloccata dal filtro: conteneva informazioni riservate")
        annota(bloccata_dal_filtro=True)
        return MESSAGGIO_BLOCCATO, token, None, limite

    codice = codice_eseguito(risultato.get("intermediate_steps") or [])
    return grafico_dalla_risposta(testo, percorso_grafico), token, codice, limite


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------

@app.get("/health")
def health():
    return {"stato": "ok"}


@app.get("/versione")
def versione():
    """Versione di dati e analisi, per la chiave della cache delle risposte del back end:
    impronta sha256 dei dati puliti (la stessa del controllo di integrità), modello e hash del prompt."""
    return {
        "impronta_dati": stato["impronta"],
        "modello": modello_data_agent(),
        "prompt": hashlib.sha256(stato["testo_prompt"].encode("utf-8")).hexdigest(),
    }


@app.get("/scenari/{id_scenario}/date")
def date_dello_scenario(id_scenario: str):
    """Date di riferimento dello scenario (ieri, inizio settimana, mese corrente, ultima settimana
    completa), calcolate solo qui: il back end le chiede invece di calcolarle."""
    scenario = leggi_scenario(id_scenario)
    return {"scenario": scenario["id"], **date_riferimento(scenario)}


@app.post("/analizza")
def analizza(richiesta: Domanda, request: Request):
    """Risposta del pandas agent, grafico, nota sulla pulizia, token e codice eseguito."""
    domanda = richiesta.domanda.strip()
    if not domanda:
        raise HTTPException(status_code=400, detail="La domanda è vuota.")
    scenario = leggi_scenario(richiesta.scenario)
    # Al livello debug, al massimo le prime 200 battute della domanda
    logger.debug("domanda ricevuta", extra={"domanda": taglia(domanda)})

    # Nome unico per il grafico di questa richiesta (lo disegna il codice, non l'agente)
    nome_grafico = f"grafico_{uuid.uuid4().hex}.png"
    percorso_grafico = CARTELLA_GRAFICI / nome_grafico

    # Una analisi alla volta (ANALISI_IN_CONTEMPORANEA): le altre aspettano in coda, poi 503
    if not POSTI_ANALISI.acquire(timeout=ATTESA_MAX_ANALISI_S):
        logger.warning("Analisi rifiutata: servizio occupato dopo %g s di attesa in coda", ATTESA_MAX_ANALISI_S)
        annota(occupato=True)
        raise HTTPException(status_code=503, detail=MESSAGGIO_OCCUPATO)
    dati_integri = True
    try:
        risposta, token, codice, limite = esegui_analisi(domanda, percorso_grafico, scenario)
    except Exception as errore:
        logger.error("Analisi non riuscita: %s", type(errore).__name__)
        raise HTTPException(status_code=500, detail=messaggio_errore(errore))
    finally:
        POSTI_ANALISI.release()
        # Seconda difesa: il codice dell'agente gira in un processo separato senza accesso alla tabella,
        # ma l'impronta si ricontrolla comunque, anche se l'analisi è finita con un errore
        dati_integri = controlla_database_dopo_analisi()
    if not dati_integri:
        annota(dati_alterati=True)
        raise HTTPException(status_code=500, detail=MESSAGGIO_DATI_ALTERATI)
    annota(token_ingresso=token["ingresso"], token_uscita=token["uscita"])
    if limite:
        annota(codice_fermato=limite)

    return {
        "risposta": risposta,
        "grafico": url_grafico(request, nome_grafico, percorso_grafico),
        "pulizia": stato["riepilogo_pulizia"],
        "token": token["totale"],
        # Solo per la riga di log del back end (token in ingresso e in uscita della richiesta)
        "token_ingresso": token["ingresso"],
        "token_uscita": token["uscita"],
        # Risposta sostituita dal filtro dei segreti: il back end non la salva in cache
        "bloccata_dal_filtro": risposta == MESSAGGIO_BLOCCATO,
        # Codice fermato da un limite (tempo, memoria...): risposta incompleta, il back end non la salva in cache
        "codice_fermato": limite is not None,
        "codice": codice,  # mostrato come testo, mai eseguito dal front end
    }


@app.post("/briefing")
def briefing(request: Request, richiesta: RichiestaBriefing | None = None):
    """Briefing del mattino: KPI di ieri, anomalie secondo le soglie del manuale e grafico degli scarti."""
    nome_grafico = f"briefing_{uuid.uuid4().hex}.png"
    percorso_grafico = CARTELLA_GRAFICI / nome_grafico
    scenario = leggi_scenario(richiesta.scenario if richiesta else None)
    oggi, ieri = date_scenario(scenario)

    try:
        # Tutte le righe da DuckDB (fino a ieri): niente copia di tutti i dati
        risultato = prepara_briefing(database(), scenario["negozio"], oggi, percorso_grafico)
    except ValueError as errore:
        # Messaggio scritto da noi in italiano (es. nessun dato per ieri): si può mostrare
        raise HTTPException(status_code=404, detail=str(errore))
    except Exception as errore:
        logger.error("Briefing non riuscito: %s", type(errore).__name__)
        raise HTTPException(status_code=500, detail=f"Errore interno durante il briefing ({type(errore).__name__}).")

    return {
        "kpi": risultato["kpi"],
        "controlli": risultato["controlli"],
        "anomalie": risultato["anomalie"],
        "riconoscimenti": risultato["riconoscimenti"],
        "grafico": url_grafico(request, nome_grafico, percorso_grafico),
        "pulizia": stato["riepilogo_pulizia"],
        "regole": REGOLE_BRIEFING,
    }


def leggi_periodo(periodo: Periodo, ieri: date) -> tuple[date, date, str]:
    """Date del periodo controllate: (inizio, fine, nota). I dati arrivano fino a ieri: la fine non va oltre."""
    try:
        inizio = date.fromisoformat(periodo.inizio.strip())
        fine = date.fromisoformat(periodo.fine.strip())
    except ValueError:
        raise HTTPException(status_code=400, detail="Date non valide: usa il formato AAAA-MM-GG.")
    nota = ""
    if fine > ieri:
        fine, nota = ieri, f"I dati arrivano fino a ieri: il periodo è stato limitato al {ieri.isoformat()}."
    if inizio > fine:
        raise HTTPException(status_code=400, detail="La data di inizio è successiva alla data di fine (o a ieri).")
    if (fine - inizio).days > MAX_GIORNI_PERIODO:
        raise HTTPException(status_code=400, detail=f"Periodo troppo lungo: al massimo {MAX_GIORNI_PERIODO} giorni.")
    return inizio, fine, nota


@app.post("/soglie")
def soglie(periodo: Periodo):
    """Controllo delle soglie del manuale nel periodo: testo compatto per l'LLM e risultati strutturati."""
    scenario = leggi_scenario(periodo.scenario)
    ieri = date_scenario(scenario)[1]
    inizio, fine, nota = leggi_periodo(periodo, ieri)
    try:
        # Righe da DuckDB (fino a ieri): niente copia di tutti i dati
        esito = controlla_soglie(database(), scenario["negozio"], inizio, fine, ieri)
        kpi = kpi_periodo(database(), scenario["negozio"], inizio, fine, ieri)
    except ValueError as errore:
        raise HTTPException(status_code=404, detail=str(errore))
    except Exception as errore:
        logger.error("Controllo delle soglie non riuscito: %s", type(errore).__name__)
        raise HTTPException(status_code=500, detail=f"Errore interno nel controllo delle soglie ({type(errore).__name__}).")

    testo = testo_soglie(esito) + ("\n" + nota if nota else "")
    # KPI e soglie superate servono al report per l'Area Manager
    return {"testo": testo, "esito": esito, "kpi": kpi, "testo_kpi": testo_kpi(kpi), "superate": soglie_superate(esito),
            "regole": REGOLE_SOGLIE}


@app.post("/confronto")
def confronto(periodo: Periodo):
    """Tassi di scarto del negozio confrontati con gli altri negozi nel periodo."""
    scenario = leggi_scenario(periodo.scenario)
    ieri = date_scenario(scenario)[1]
    inizio, fine, nota = leggi_periodo(periodo, ieri)
    try:
        # Righe selezionate da DuckDB (fino a ieri), niente copia di tutti i dati
        esito = confronta_negozi(database(), scenario["negozio"], inizio, fine, ieri)
    except ValueError as errore:
        raise HTTPException(status_code=404, detail=str(errore))
    except Exception as errore:
        logger.error("Confronto tra negozi non riuscito: %s", type(errore).__name__)
        raise HTTPException(status_code=500, detail=f"Errore interno nel confronto tra negozi ({type(errore).__name__}).")
    testo = testo_confronto(esito) + ("\n" + nota if nota else "")
    return {"testo": testo, "esito": esito, "regole": REGOLE_CONFRONTO}


if __name__ == "__main__":
    porta = int(os.getenv("DATA_AGENT_PORT", "8001"))
    # log_config=None: uvicorn usa i log configurati in registro.py; il log di accesso è sostituito
    # dalla riga di fine richiesta del middleware, che ha anche il requestId
    uvicorn.run(app, host="127.0.0.1", port=porta, log_config=None, access_log=False)
