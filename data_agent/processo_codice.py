"""Processo separato che esegue il codice scritto dal pandas agent (lo avvia esecutore.py).

Si avvia con `python -I -B processo_codice.py '<limiti JSON>'`, in una cartella temporanea vuota e con un
ambiente svuotato: nessuna variabile del servizio (chiave OpenAI, REDIS_URL...), e con -I né la cartella
del data agent né la cartella corrente sono nei percorsi di import, quindi i moduli del servizio (app,
database...) non si possono importare. Non importa niente del servizio: solo la libreria standard, più
pandas e numpy quando arrivano i dati.

Protocollo (messaggi con 4 byte di lunghezza davanti):
- dal data agent: pickle. Il primo messaggio è il DataFrame dell'analisi; poi una stringa di codice per
  ogni esecuzione. Il pickle va solo in questa direzione: lo crea il servizio, il processo lo legge.
- verso il data agent: JSON, mai pickle (il data agent non deve ricostruire oggetti creati da codice
  non fidato). {"esito": "pronto", "limiti": {...}} quando i dati sono caricati, poi {"esito": "ok",
  "uscita": testo, "lunghezza": n} per ogni esecuzione.
Il canale verso il data agent è una copia privata dello standard output: lo standard output vero va
su /dev/null, così le stampe del codice non possono rompere il protocollo.

Limiti (Linux, modulo resource): memoria virtuale, tempo di CPU, nessuna scrittura di file, chiusura se
il data agent muore. Se la memoria finisce il processo esce con il codice USCITA_MEMORIA; CPU e file
chiudono il processo con i segnali SIGXCPU e SIGXFSZ. Il data agent riconosce l'uscita e restituisce
all'agente un messaggio chiaro. Un limite che il sistema non permette non ferma il processo: si va avanti
senza, e lo stato dei limiti lo dice. Con `--verifica` dopo i limiti il processo li applica, stampa lo
stato (JSON) ed esce: lo usa il data agent all'avvio per la riga di log.
"""

import ast
import json
import os
import pickle
import struct
import sys
from contextlib import redirect_stdout
from io import StringIO

USCITA_MEMORIA = 3
_INTESTAZIONE = struct.Struct(">I")


LIMITI_DEL_PROCESSO = ("memoria", "cpu", "file", "chiusura_con_il_data_agent")


def applica_limiti(limiti: dict, risorse=None, prctl=None, segnali=None, linux: bool | None = None) -> dict:
    """Limiti del processo (solo Linux): memoria virtuale, CPU, nessun file; chiusura se il data agent
    muore (PR_SET_PDEATHSIG). Ognuno si applica da solo: se il sistema non lo permette si va avanti
    senza (restano i timeout del data agent) e lo stato lo dice. Restituisce {limite: "attivo" oppure
    "non attivo: motivo"}. risorse (il modulo resource), prctl, segnali (il modulo signal) e linux si
    passano solo nei test."""
    if linux is None:
        linux = sys.platform.startswith("linux")
    if not linux:
        return {nome: "non attivo: solo Linux" for nome in LIMITI_DEL_PROCESSO}
    stato = {}
    try:
        if risorse is None:
            import resource as risorse
    except ImportError as errore:
        return {nome: f"non attivo: {errore}" for nome in LIMITI_DEL_PROCESSO}
    if segnali is None:
        import signal as segnali

    def prova(nome: str, applica) -> None:
        try:
            applica()
            stato[nome] = "attivo"
        except (ValueError, OSError, AttributeError) as errore:
            stato[nome] = f"non attivo: {type(errore).__name__}: {errore}"

    memoria = limiti["memoria_mb"] * 1024 * 1024
    prova("memoria", lambda: risorse.setrlimit(risorse.RLIMIT_AS, (memoria, memoria)))
    prova("cpu", lambda: risorse.setrlimit(risorse.RLIMIT_CPU, (limiti["cpu_s"], limiti["cpu_s"] + 1)))

    def nessun_file():
        risorse.setrlimit(risorse.RLIMIT_FSIZE, (0, 0))  # nessun file con contenuto
        # Python all'avvio ignora SIGXFSZ: la scrittura fallirebbe in silenzio (file vuoto, nessun avviso).
        # Con il comportamento di default il processo si chiude e il data agent lo riferisce all'agente.
        segnali.signal(segnali.SIGXFSZ, segnali.SIG_DFL)
    prova("file", nessun_file)
    try:
        risorse.setrlimit(risorse.RLIMIT_CORE, (0, 0))  # niente file di core: solo per pulizia, non è un limite
    except (ValueError, OSError, AttributeError):
        pass

    def chiusura_con_il_data_agent():  # se il data agent muore, questo processo riceve SIGKILL
        funzione = prctl
        if funzione is None:
            import ctypes
            funzione = ctypes.CDLL(None, use_errno=True).prctl
        if funzione(1, segnali.SIGKILL, 0, 0, 0) != 0:  # 1 = PR_SET_PDEATHSIG
            import ctypes
            raise OSError(ctypes.get_errno(), "prctl(PR_SET_PDEATHSIG) rifiutata")
    prova("chiusura_con_il_data_agent", chiusura_con_il_data_agent)
    return stato


def leggi_esattamente(flusso, n: int) -> bytes:
    dati = b""
    while len(dati) < n:
        parte = flusso.read(n - len(dati))
        if not parte:
            raise EOFError
        dati += parte
    return dati


def ricevi(flusso):
    (n,) = _INTESTAZIONE.unpack(leggi_esattamente(flusso, _INTESTAZIONE.size))
    return pickle.loads(leggi_esattamente(flusso, n))  # dati creati dal data agent, mai da codice non fidato


def invia(canale, messaggio: dict) -> None:
    corpo = json.dumps(messaggio, ensure_ascii=False).encode("utf-8")
    canale.write(_INTESTAZIONE.pack(len(corpo)) + corpo)
    canale.flush()


def esegui(query: str, globali: dict, locali: dict):
    """Come PythonAstREPLTool._run di langchain-experimental 0.4.2, riga per riga, così l'agente riceve
    lo stesso risultato: tutte le istruzioni tranne l'ultima con exec (le loro stampe non arrivano
    all'agente), l'ultima con eval; il valore dell'ultima espressione, altrimenti le sue stampe;
    "NomeErrore: messaggio" in caso di errore. Unica differenza: MemoryError non diventa un testo,
    risale fino a main, che chiude il processo (limite di memoria)."""
    try:
        tree = ast.parse(query)
        module = ast.Module(tree.body[:-1], type_ignores=[])
        exec(ast.unparse(module), globali, locali)  # noqa: S102 - è lo scopo di questo processo
        module_end = ast.Module(tree.body[-1:], type_ignores=[])
        module_end_str = ast.unparse(module_end)
        io_buffer = StringIO()
        try:
            with redirect_stdout(io_buffer):
                ret = eval(module_end_str, globali, locali)  # noqa: S307
                if ret is None:
                    return io_buffer.getvalue()
                else:
                    return ret
        except MemoryError:
            raise
        except Exception:
            with redirect_stdout(io_buffer):
                exec(module_end_str, globali, locali)  # noqa: S102
            return io_buffer.getvalue()
    except MemoryError:
        raise
    except Exception as e:
        return "{}: {}".format(type(e).__name__, str(e))


def in_testo(risultato) -> str:
    """Come LangChain trasforma il risultato di uno strumento nel messaggio per il modello
    (langchain_classic, format_scratchpad/tools.py, _create_tool_message)."""
    if isinstance(risultato, str):
        return risultato
    try:
        return json.dumps(risultato, ensure_ascii=False)
    except MemoryError:
        raise
    except Exception:
        return str(risultato)


def main() -> None:
    limiti = json.loads(sys.argv[1])
    stato_limiti = applica_limiti(limiti)
    if "--verifica" in sys.argv[2:]:
        # Verifica all'avvio del data agent: quali limiti il sistema permette (senza dati né pandas)
        sys.stdout.write(json.dumps(stato_limiti, ensure_ascii=False) + "\n")  # al data agent, non un log
        return
    # Canale privato verso il data agent; lo standard output vero (fd 1) va su /dev/null
    canale = os.fdopen(os.dup(1), "wb")
    nullo = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nullo, 1)
    sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 - resta aperto per tutto il processo
    entrata = sys.stdin.buffer
    try:
        df = ricevi(entrata)  # importa pandas e numpy mentre ricostruisce il DataFrame
        globali, locali = {}, {"df": df}
        invia(canale, {"esito": "pronto", "limiti": stato_limiti})
        while True:
            try:
                codice = ricevi(entrata)
            except EOFError:
                return  # il data agent ha chiuso il canale: fine
            testo = in_testo(esegui(codice, globali, locali))
            invia(canale, {"esito": "ok", "uscita": testo[:limiti["max_caratteri"]], "lunghezza": len(testo)})
    except MemoryError:
        os._exit(USCITA_MEMORIA)


if __name__ == "__main__":
    main()
