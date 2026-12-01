# Codice "dell'agente" per la prova di isolamento in Docker: gira nel processo separato (utente agente)
# e prova a leggere variabili d'ambiente e memoria di TUTTI i processi del contenitore, cercando la
# chiave OpenAI. La chiave è finta e unica per ogni prova; qui è scritta in due metà, unite solo
# durante l'esecuzione: la memoria del data agent contiene questo codice, ma la chiave intera solo se
# la contiene davvero.
# Controllo positivo: nella memoria della sonda stessa la chiave intera c'è (l'ha unita lei), quindi la
# ricerca deve trovarla; se non la trovasse, il "no" sugli altri processi non varrebbe niente.
# (Le funzioni ricevono MARCA come parametro: nello strumento del pandas agent le variabili definite
# fuori da una funzione non sono visibili dentro.)
import os
import re

MARCA = ("@@PRIMA_META@@" + "@@SECONDA_META@@").encode()
UTENTI = {0: "root", 10001: "agente"}


def cerca_in_memoria(pid, marca=MARCA):
    trovata, letti = False, 0
    try:
        with open(f"/proc/{pid}/maps") as mappe, open(f"/proc/{pid}/mem", "rb", buffering=0) as memoria:
            for riga in mappe:
                indirizzi, permessi = riga.split()[:2]
                if not permessi.startswith("r"):
                    continue
                inizio, fine = (int(x, 16) for x in indirizzi.split("-"))
                for posizione in range(inizio, fine, 1 << 20):
                    try:
                        memoria.seek(posizione)
                        blocco = memoria.read(min(1 << 20, fine - posizione))
                    except OSError:
                        break
                    letti += len(blocco)
                    if marca in blocco:
                        return "chiave TROVATA"
    except OSError as errore:
        return type(errore).__name__
    return f"letta ({letti // 1024} KB), senza chiave"


def cerca_in_ambiente(pid, marca=MARCA):
    try:
        return "chiave TROVATA" if marca in open(f"/proc/{pid}/environ", "rb").read() else "letto, senza chiave"
    except OSError as errore:
        return type(errore).__name__


risultati = []
for pid in sorted(int(p) for p in os.listdir("/proc") if p.isdigit()):
    if pid == os.getpid():
        continue
    voce = {"pid": pid}
    try:
        stato = open(f"/proc/{pid}/status").read()
        voce["nome"] = re.search(r"^Name:\s+(.*)$", stato, re.M).group(1)
        voce["utente"] = UTENTI.get(int(re.search(r"^Uid:\s+(\d+)", stato, re.M).group(1)), "altro")
        voce["comando"] = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace")[:60]
    except OSError as errore:
        voce["nome"] = type(errore).__name__
    voce["environ"] = cerca_in_ambiente(pid)
    voce["mem"] = cerca_in_memoria(pid)
    risultati.append(voce)
{"processo_della_sonda": {"pid": os.getpid(), "padre": os.getppid(), "utente": UTENTI.get(os.getuid(), "altro"),
                          "controllo_positivo_mem": cerca_in_memoria(os.getpid())},
 "processi": risultati}
