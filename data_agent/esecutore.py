"""Esecuzione del codice scritto dal pandas agent in un processo separato (processo_codice.py).

Un Esecutore per analisi: il processo si avvia subito (in background, mentre il modello scrive il
primo codice), riceve una copia dei dati dell'analisi e conserva le variabili tra un passo e l'altro.
Il processo non riceve la chiave OpenAI né altre variabili del servizio, non può importare i moduli
del servizio e non ha accesso al database DuckDB; gira in una cartella temporanea vuota, cancellata
alla chiusura. Si chiude sempre: con chiudi(), alla fine dell'analisi, o appena scatta un limite.

Limiti (variabili d'ambiente, valori di default tra parentesi):
- ESECUTORE_TIMEOUT_S (20): secondi per un'esecuzione di codice;
- ESECUTORE_TIMEOUT_TOTALE_S (60): secondi di esecuzione per tutta l'analisi (comprende l'attesa
  dell'avvio del processo);
- ESECUTORE_CPU_S (20): secondi di CPU del processo (RLIMIT_CPU, solo Linux);
- ESECUTORE_MEMORIA_MB (256): memoria virtuale del processo (RLIMIT_AS, solo Linux);
- ESECUTORE_MAX_CARATTERI (10000): lunghezza massima del risultato restituito all'agente; oltre si
  taglia e si aggiunge una nota in fondo.
Su Linux in più: nessuna scrittura di file (RLIMIT_FSIZE a 0). Su Windows (sviluppo in locale) il
modulo resource non esiste: valgono solo i due timeout.

Se scatta un limite il processo viene chiuso, l'agente riceve un messaggio chiaro al posto del
risultato e nel log c'è una riga di warning con il limite (e il requestId della richiesta). Le
esecuzioni successive della stessa analisi ricevono lo stesso messaggio, senza riavviare il processo.
"""

import json
import logging
import os
import pickle
import queue
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("data_agent")

SCRIPT = Path(__file__).resolve().parent / "processo_codice.py"

USCITA_MEMORIA = 3  # come in processo_codice.py
_INTESTAZIONE = struct.Struct(">I")

# Messaggi per l'agente quando scatta un limite (al posto del risultato del codice)
MESSAGGI_LIMITE = {
    "timeout": "superato il tempo massimo per un'esecuzione ({timeout_s:g} s)",
    "timeout_totale": "superato il tempo massimo di esecuzione per questa analisi ({timeout_totale_s:g} s)",
    "cpu": "superato il tempo massimo di CPU ({cpu_s} s)",
    "memoria": "superata la memoria massima ({memoria_mb} MB)",
    "file": "il codice ha provato a scrivere un file, cosa non permessa",
    "uscita": "il codice ha fatto terminare il processo di esecuzione",
    "avvio": "il processo di esecuzione non è partito",
    "protocollo": "risposta non valida dal processo di esecuzione",
}


@dataclass(frozen=True)
class Limiti:
    timeout_s: float = 20
    timeout_totale_s: float = 60
    cpu_s: int = 20
    memoria_mb: int = 256
    max_caratteri: int = 10_000

    @classmethod
    def da_env(cls) -> "Limiti":
        """Valori dalle variabili d'ambiente; un valore mancante o non valido (non numero, <= 0) usa il default."""
        def valore(nome: str, predefinito, tipo):
            try:
                v = tipo(os.getenv(nome, ""))
            except ValueError:
                return predefinito
            return v if v > 0 else predefinito
        d = cls()
        return cls(
            timeout_s=valore("ESECUTORE_TIMEOUT_S", d.timeout_s, float),
            timeout_totale_s=valore("ESECUTORE_TIMEOUT_TOTALE_S", d.timeout_totale_s, float),
            cpu_s=valore("ESECUTORE_CPU_S", d.cpu_s, int),
            memoria_mb=valore("ESECUTORE_MEMORIA_MB", d.memoria_mb, int),
            max_caratteri=valore("ESECUTORE_MAX_CARATTERI", d.max_caratteri, int),
        )

    def per_il_processo(self) -> dict:
        """I limiti che applica il processo stesso (gli altri li controlla il data agent)."""
        return {"memoria_mb": self.memoria_mb, "cpu_s": self.cpu_s, "max_caratteri": self.max_caratteri}

    def descrizione(self, stato: dict) -> str:
        """Per la riga di log all'avvio: ogni limite con "attivo" oppure "non attivo: motivo". I timeout e
        l'output massimo li controlla il data agent, quindi sono sempre attivi; gli altri dipendono dal
        sistema (stato: risultato di verifica_limiti)."""
        return "; ".join([
            f"timeout {self.timeout_s:g} s per esecuzione: attivo",
            f"timeout {self.timeout_totale_s:g} s per analisi: attivo",
            f"output massimo {self.max_caratteri} caratteri: attivo",
            f"memoria {self.memoria_mb} MB: {stato['memoria']}",
            f"CPU {self.cpu_s} s: {stato['cpu']}",
            f"nessuna scrittura di file: {stato['file']}",
            f"chiusura se il data agent muore: {stato['chiusura_con_il_data_agent']}",
        ])


LIMITI_VERIFICATI = ("memoria", "cpu", "file", "chiusura_con_il_data_agent")


def verifica_limiti(limiti: Limiti) -> dict:
    """Prova i limiti in un processo come quello delle analisi, ma senza dati né pandas (pochi decimi di
    secondo): {limite: "attivo" oppure "non attivo: motivo"}. Se la prova stessa non riesce, ogni limite è
    "non verificabile": il servizio parte comunque."""
    with tempfile.TemporaryDirectory(prefix="esecutore_verifica_", ignore_cleanup_errors=True) as cartella:
        try:
            uscita = subprocess.run(
                [sys.executable, "-I", "-B", str(SCRIPT), json.dumps(limiti.per_il_processo()), "--verifica"],
                capture_output=True, text=True, timeout=60, cwd=cartella, env=ambiente_vuoto())
            stato = json.loads(uscita.stdout.strip().splitlines()[-1])
            return {nome: str(stato.get(nome, "non verificato")) for nome in LIMITI_VERIFICATI}
        except (OSError, subprocess.SubprocessError, ValueError, IndexError, AttributeError) as errore:
            return {nome: f"non verificabile: {type(errore).__name__}" for nome in LIMITI_VERIFICATI}


def ambiente_vuoto() -> dict:
    """Le sole variabili che servono al processo: nessuna del servizio. COLUMNS e LINES come il "terminale"
    del data agent, così pandas formatta le tabelle con la stessa larghezza."""
    colonne, righe = shutil.get_terminal_size()
    ambiente = {"COLUMNS": str(colonne), "LINES": str(righe), "PYTHONIOENCODING": "utf-8",
                "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "MPLBACKEND": "Agg"}
    if sys.platform == "win32":
        if os.environ.get("SYSTEMROOT"):
            ambiente["SYSTEMROOT"] = os.environ["SYSTEMROOT"]  # senza, Python su Windows non parte
    else:
        ambiente["LC_CTYPE"] = "C.UTF-8"  # altrimenti la aggiunge Python stesso (PEP 538): così l'elenco è fisso
    return ambiente


def _termina(processo: subprocess.Popen, cartella: str) -> None:
    """Chiusura del processo (e dei processi che ha avviato, fuori da Windows) e della sua cartella.
    Usata da chiudi() e, se l'Esecutore non viene chiuso, quando viene eliminato."""
    if processo.poll() is None:
        try:
            if sys.platform != "win32":
                os.killpg(processo.pid, signal.SIGKILL)  # tutto il gruppo: anche eventuali processi figli
            else:
                processo.kill()
        except (ProcessLookupError, PermissionError, OSError):
            pass
    try:
        processo.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    for flusso in (processo.stdin, processo.stdout):
        try:
            if flusso:
                flusso.close()
        except OSError:
            pass
    shutil.rmtree(cartella, ignore_errors=True)


class Esecutore:
    """Processo separato per il codice di UNA analisi. Uso:

        with Esecutore(df) as esecutore:      # il processo parte subito, in background
            testo = esecutore.esegui("df.shape")
    """

    def __init__(self, df, limiti: Limiti | None = None):
        self.limiti = limiti or Limiti.da_env()
        self._cartella = tempfile.mkdtemp(prefix="esecutore_")
        self._messaggi: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._avvio = _Avvio()
        self._limite: str | None = None  # limite scattato: le esecuzioni successive ricevono lo stesso messaggio
        self._usato_s = 0.0
        self._inizio = time.monotonic()
        self._processo = subprocess.Popen(
            [sys.executable, "-I", "-B", str(SCRIPT), json.dumps(self.limiti.per_il_processo())],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd=self._cartella, env=ambiente_vuoto(),
            start_new_session=(sys.platform != "win32"),  # un gruppo di processi da chiudere tutto insieme
        )
        self._finalizzatore = weakref.finalize(self, _termina, self._processo, self._cartella)
        # I dati si mandano in background: il processo li legge solo dopo aver importato pandas.
        # I thread non tengono un riferimento all'Esecutore: se nessuno lo chiude, quando viene
        # eliminato il finalizzatore chiude comunque il processo.
        massimo = self.limiti.max_caratteri * 6 + 4096  # testo in UTF-8 con caratteri di escape, più i campi
        threading.Thread(target=_invia_dati, args=(self._processo.stdin, pickle.dumps(df)), daemon=True).start()
        threading.Thread(target=_leggi, args=(self._processo.stdout, self._messaggi, self._avvio, massimo),
                         daemon=True).start()


    # --- canali ---------------------------------------------------------------

    def _scrivi(self, messaggio) -> None:
        corpo = pickle.dumps(messaggio)
        self._processo.stdin.write(_INTESTAZIONE.pack(len(corpo)) + corpo)
        self._processo.stdin.flush()

    # --- esecuzione -------------------------------------------------------------

    def esegui(self, codice: str) -> str:
        """Esegue il codice e restituisce il testo per l'agente (come lo strumento originale)."""
        with self._lock:
            if self._limite:
                return self._messaggio(self._limite)
            rimasto = self.limiti.timeout_totale_s - self._usato_s
            inizio = time.monotonic()
            # Attesa dell'avvio (import di pandas e dati): conta nel tempo totale dell'analisi
            if not self._avvio.finito.wait(max(rimasto, 0)):
                return self._ferma("timeout_totale")
            if not self._avvio.pronto:
                return self._ferma(self._causa_uscita(prima_di_partire=True))
            rimasto -= time.monotonic() - inizio
            timeout = min(self.limiti.timeout_s, rimasto)
            if timeout <= 0:
                return self._ferma("timeout_totale")
            try:
                self._scrivi(codice)
            except (OSError, ValueError):
                return self._ferma(self._causa_uscita())
            try:
                risposta = self._messaggi.get(timeout=timeout)
            except queue.Empty:
                return self._ferma("timeout" if timeout == self.limiti.timeout_s else "timeout_totale")
            finally:
                self._usato_s += time.monotonic() - inizio
            if risposta is None:
                return self._ferma(self._causa_uscita())
            if risposta.get("esito") != "ok" or not isinstance(risposta.get("uscita"), str):
                return self._ferma("protocollo")
            return self._taglia(risposta["uscita"], risposta.get("lunghezza"))

    def _taglia(self, testo: str, lunghezza) -> str:
        massimo = self.limiti.max_caratteri
        totale = lunghezza if isinstance(lunghezza, int) and lunghezza >= len(testo) else len(testo)
        if totale <= massimo:
            return testo
        return (testo[:massimo] + f"\n[output troncato: mostrati {_migliaia(massimo)} "
                                  f"di {_migliaia(totale)} caratteri]")

    def _causa_uscita(self, prima_di_partire: bool = False) -> str:
        """Il motivo per cui il processo è finito, dal codice di uscita."""
        try:
            codice = self._processo.wait(timeout=5)
        except subprocess.TimeoutExpired:
            return "protocollo"
        if codice == USCITA_MEMORIA:
            return "memoria"
        if sys.platform != "win32":
            if codice == -signal.SIGXCPU:
                return "cpu"
            if codice == -signal.SIGXFSZ:
                return "file"
        return "avvio" if prima_di_partire else "uscita"

    def _ferma(self, limite: str) -> str:
        """Un limite è scattato: chiude il processo, scrive il warning e restituisce il messaggio per l'agente."""
        self._limite = limite
        self.chiudi()
        logger.warning("Codice dell'agente fermato: %s", limite, extra={"limite": limite})
        return self._messaggio(limite)

    def _messaggio(self, limite: str) -> str:
        motivo = MESSAGGI_LIMITE[limite].format(**vars(self.limiti))
        return (f"Esecuzione interrotta: {motivo}. Il processo che esegue il codice è stato chiuso e in questa "
                "analisi non si può eseguire altro codice: rispondi con i risultati che hai già, oppure spiega "
                "che il calcolo richiesto non si può fare.")

    # --- chiusura ---------------------------------------------------------------

    def chiudi(self) -> None:
        """Chiude il processo e cancella la sua cartella. Si può chiamare più volte."""
        self._finalizzatore()

    @property
    def limite(self) -> str | None:
        """Il limite scattato in questa analisi (chiave di MESSAGGI_LIMITE), oppure None."""
        return self._limite

    @property
    def limiti_attivi(self) -> dict | None:
        """Stato dei limiti in questo processo ({limite: "attivo" o "non attivo: motivo"}), quando è pronto."""
        return self._avvio.limiti

    @property
    def attivo(self) -> bool:
        return self._processo.poll() is None

    @property
    def pid(self) -> int:
        return self._processo.pid

    @property
    def cartella(self) -> str:
        return self._cartella

    def __enter__(self) -> "Esecutore":
        return self

    def __exit__(self, *errore) -> None:
        self.chiudi()


class _Avvio:
    """Esito dell'avvio del processo: finito (evento) e pronto (dati caricati) oppure no."""

    def __init__(self):
        self.finito = threading.Event()
        self.pronto = False
        self.limiti = None  # stato dei limiti nel processo, come lo riferisce il processo stesso


def _invia_dati(stdin, dati: bytes) -> None:
    try:
        stdin.write(_INTESTAZIONE.pack(len(dati)) + dati)
        stdin.flush()
    except (OSError, ValueError):
        pass  # processo già chiuso: se ne accorge _leggi


def _leggi(flusso, messaggi: queue.Queue, avvio: _Avvio, massimo: int) -> None:
    """Legge le risposte (JSON, mai pickle) del processo; alla fine del canale mette None nella coda."""
    try:
        while True:
            intestazione = flusso.read(_INTESTAZIONE.size)
            if len(intestazione) < _INTESTAZIONE.size:
                break
            (n,) = _INTESTAZIONE.unpack(intestazione)
            if n > massimo:
                messaggi.put({"esito": "protocollo"})
                break
            try:
                messaggio = json.loads(flusso.read(n).decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                messaggio = {"esito": "protocollo"}
            if not isinstance(messaggio, dict):
                messaggio = {"esito": "protocollo"}
            if messaggio.get("esito") == "pronto" and not avvio.finito.is_set():
                avvio.pronto = True
                avvio.limiti = messaggio.get("limiti")
                avvio.finito.set()
            else:
                messaggi.put(messaggio)
    except (OSError, ValueError):
        pass
    messaggi.put(None)
    avvio.finito.set()  # chi aspetta l'avvio scopre subito che il processo è finito


def _migliaia(n: int) -> str:
    return f"{n:,}".replace(",", ".")
