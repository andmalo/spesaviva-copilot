"""/analizza prima e dopo il processo separato per il codice del pandas agent. Nessuna chiamata a OpenAI.

"Prima": il commit COMMIT_PRIMA (codice dell'agente nel processo del data agent), preso con un git
worktree temporaneo; "dopo": il codice attuale. Un'analisi tipica (due passi di codice e la risposta,
processo_analisi.py) con il finto OpenAI HTTP (data_agent/tests/openai_finto.py), in due condizioni:
- ritardo 0: il finto modello risponde subito, quindi si vede tutto il costo in più (caso peggiore);
- ritardo RITARDO_REALISTICO_S per ogni risposta del modello (un'ipotesi): l'avvio del processo separato
  si sovrappone alla prima chiamata.

1. Sul PC: ogni versione in un processo nuovo (TestClient), GIRI volte a rotazione; mediane.
2. In Docker con i limiti di Render (512 MB, 0,1 CPU): immagini prima e dopo, l'app completa avviata
   come su Render con una chiave finta, il finto OpenAI dentro il contenitore; GIRI avvii a rotazione,
   ognuno con ANALISI_DOCKER analisi per ritardo; tempo di ogni /analizza e memory.peak del contenitore.

Scrive data_agent/benchmark/risultati_analisi.json, che benchmark.py riporta in docs/benchmark.md.

Uso (dalla cartella principale del progetto, con Docker acceso e il .venv attivo; circa 30 minuti):
    python data_agent/benchmark/misura_analisi.py
    python data_agent/benchmark/misura_analisi.py --solo-pc
    python data_agent/benchmark/misura_analisi.py --solo-docker   (tiene le misure del PC già salvate)
"""

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime
from pathlib import Path

CARTELLA = Path(__file__).resolve().parent
PROGETTO = CARTELLA.parents[1]
CARTELLA_TEST = PROGETTO / "data_agent" / "tests"
RISULTATI = CARTELLA / "risultati_analisi.json"
COMMIT_PRIMA = "d5f6fd0"
RITARDI = [0.0, 2.0]
RITARDO_REALISTICO_S = 2.0
GIRI = 3
ANALISI_PC = 8
ANALISI_DOCKER = 3
IMMAGINI = {"prima": "spesaviva-analisi-prima", "dopo": "spesaviva-analisi-dopo"}
PORTA, PORTA_OPENAI = 10000, 9999


def worktree(cartella: Path) -> None:
    subprocess.run(["git", "-C", str(PROGETTO), "worktree", "add", "--detach", str(cartella), COMMIT_PRIMA],
                   check=True, capture_output=True, text=True)


def togli_worktree(cartella: Path) -> None:
    subprocess.run(["git", "-C", str(PROGETTO), "worktree", "remove", "--force", str(cartella)],
                   capture_output=True, text=True)
    subprocess.run(["git", "-C", str(PROGETTO), "worktree", "prune"], capture_output=True, text=True)


def docker(*argomenti: str, controlla: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *argomenti], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=controlla)


# --- 1. PC ---------------------------------------------------------------------------

def misura_pc(cartelle: dict) -> dict:
    print("1. Sul PC (un processo per versione, a rotazione)", flush=True)
    esecuzioni = {(v, r): [] for v in cartelle for r in RITARDI}
    for giro in range(1, GIRI + 1):
        for ritardo in RITARDI:
            for versione, cartella in cartelle.items():
                uscita = subprocess.run([sys.executable, "-W", "ignore", str(CARTELLA / "processo_analisi.py"),
                                         str(cartella), str(CARTELLA_TEST), str(ANALISI_PC), str(ritardo)],
                                        capture_output=True, text=True, check=True)
                dati = json.loads(uscita.stdout.strip().splitlines()[-1])
                esecuzioni[(versione, ritardo)].append(dati)
                print(f"   giro {giro}, ritardo {ritardo:g} s, {versione}: mediana "
                      f"{statistics.median(dati['tempi']) * 1000:.0f} ms", flush=True)
    risultati = {}
    for ritardo in RITARDI:
        impronte = {esecuzioni[(v, ritardo)][0]["impronta"] for v in cartelle}
        if len(impronte) != 1:
            raise SystemExit(f"Risposte diverse tra prima e dopo (ritardo {ritardo})")
        risultati[f"{ritardo:g}"] = {
            v: {"mediana_s": statistics.median(statistics.median(p["tempi"]) for p in esecuzioni[(v, ritardo)]),
                "min_s": min(min(p["tempi"]) for p in esecuzioni[(v, ritardo)]),
                "max_s": max(max(p["tempi"]) for p in esecuzioni[(v, ritardo)])}
            for v in cartelle}
    return risultati


# --- 2. Docker -----------------------------------------------------------------------

SCRIPT_ANALISI = """
import json, sys, time, urllib.request
tempi, fermati = [], 0
for _ in range(int(sys.argv[1])):
    r = urllib.request.Request('http://127.0.0.1:8001/analizza', headers={'Content-Type': 'application/json'},
        data=json.dumps({'domanda': 'Come sono andate le vendite?', 'scenario': 'tranquilla'}).encode())
    t = time.perf_counter()
    dati = json.loads(urllib.request.urlopen(r, timeout=600).read())
    tempi.append(time.perf_counter() - t)
    fermati += bool(dati.get('codice_fermato'))
print(json.dumps({'tempi': tempi, 'codice_fermato': fermati}))
"""


def attendi(url: str, secondi: int) -> bool:
    fine = time.monotonic() + secondi
    while time.monotonic() < fine:
        try:
            with urllib.request.urlopen(url, timeout=5) as risposta:
                if risposta.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(2)
    return False


def un_avvio_docker(versione: str, cartella: Path, nome: str, campiona: bool = False) -> dict | None:
    """Un avvio del contenitore e le analisi; None se il contenitore non diventa pronto (con i suoi log).
    campiona: memoria dei processi senza la cache dei file ("anon" di memory.stat) ogni mezzo secondo
    durante le analisi, e gli eventi di memoria del cgroup (oom_kill: processi chiusi dal kernel)."""
    chroma = cartella / f"chroma_{nome}"  # una copia nuova per avvio: Docker libera la vecchia tardi
    shutil.copytree(PROGETTO / "chroma_data", chroma)
    ambiente = {"OPENAI_API_KEY": "sk-finta-solo-per-il-benchmark", "OPENAI_MODEL": "modello-finto",
                "ORCHESTRATOR_MODEL": "modello-finto", "PORT": str(PORTA), "LOG_LEVEL": "warn",
                "OPENAI_BASE_URL": f"http://127.0.0.1:{PORTA_OPENAI}/v1"}
    inizio = time.monotonic()
    contenitore = docker("run", "-d", "--memory=512m", "--cpus=0.1", "-p", f"{PORTA}:{PORTA}",
                         "-v", f"{chroma}:/app/chroma_data", "-v", f"{cartella / 'script'}:/misura:ro",
                         *[x for k, v in ambiente.items() for x in ("-e", f"{k}={v}")], IMMAGINI[versione]).stdout.strip()
    try:
        if not attendi(f"http://127.0.0.1:{PORTA}/api/health", 900):
            stato = docker("inspect", "-f", "{{.State.Status}} uscita={{.State.ExitCode}} oom={{.State.OOMKilled}}",
                           contenitore, controlla=False).stdout.strip()
            log = docker("logs", "--tail", "30", contenitore, controlla=False)
            print(f"   {versione}: contenitore non pronto dopo 900 s ({stato}); ultime righe del log:", flush=True)
            for riga in (log.stdout + log.stderr).splitlines()[-30:]:
                print("     " + riga[:200], flush=True)
            return None
        avvio_s = time.monotonic() - inizio
        if campiona:
            docker("exec", "-d", contenitore, "sh", "-c",
                   "while :; do grep '^anon ' /sys/fs/cgroup/memory.stat >> /tmp/anon.log; sleep 0.5; done")
        tempi, fermati = {}, 0
        for ritardo in RITARDI:
            docker("exec", "-d", contenitore, "sh", "-c",
                   f"echo $$ > /tmp/finto.pid; exec /app/.venv/bin/python /misura/openai_finto.py --porta {PORTA_OPENAI} "
                   f"--codice /misura/analisi.py --ritardo {ritardo}")
            time.sleep(8)  # avvio del finto OpenAI con 0,1 CPU
            uscita = docker("exec", contenitore, "/app/.venv/bin/python", "-c", SCRIPT_ANALISI, str(ANALISI_DOCKER))
            esito = json.loads(uscita.stdout.strip().splitlines()[-1])
            tempi[f"{ritardo:g}"] = esito["tempi"]
            fermati += esito["codice_fermato"]
            docker("exec", contenitore, "sh", "-c", "kill $(cat /tmp/finto.pid)", controlla=False)
            time.sleep(2)
        picco = int(docker("exec", contenitore, "cat", "/sys/fs/cgroup/memory.peak").stdout) / 1024 ** 2
        memoria = {}
        if campiona:
            anon = [int(r.split()[1]) for r in docker("exec", contenitore, "cat", "/tmp/anon.log").stdout.splitlines()]
            eventi = dict(r.split() for r in docker("exec", contenitore, "cat", "/sys/fs/cgroup/memory.events")
                          .stdout.splitlines())
            memoria = {"anon_picco_mb": max(anon) / 1024 ** 2, "campioni": len(anon),
                       "eventi": {k: int(v) for k, v in eventi.items()}}
    finally:
        docker("rm", "-f", contenitore, controlla=False)
        time.sleep(5)  # Docker Desktop libera la porta con un po' di ritardo
    return {"avvio_s": avvio_s, "picco_mb": picco, "tempi": tempi, "codice_fermato": fermati, **memoria}


def riassunto_docker(misure: dict) -> dict:
    return {v: {"avvio_s": statistics.median(m["avvio_s"] for m in elenco),
                "picco_mb": statistics.median(m["picco_mb"] for m in elenco),
                "picchi_mb": [m["picco_mb"] for m in elenco],
                "avvii": len(elenco),
                "tempi": {f"{r:g}": {"mediana_s": statistics.median(x for m in elenco for x in m["tempi"][f"{r:g}"]),
                                     "min_s": min(x for m in elenco for x in m["tempi"][f"{r:g}"]),
                                     "max_s": max(x for m in elenco for x in m["tempi"][f"{r:g}"])} for r in RITARDI}}
            for v, elenco in misure.items() if elenco}


def misura_docker(cartella_prima: Path, risultati: dict) -> None:
    """Riempie risultati["docker"] e salva il file dopo ogni avvio: un errore non fa perdere le misure fatte."""
    print("2. In Docker (512 MB, 0,1 CPU)", flush=True)
    for versione, sorgente in (("prima", cartella_prima), ("dopo", PROGETTO)):
        print(f"   costruzione dell'immagine {versione}", flush=True)
        docker("build", "-q", "-t", IMMAGINI[versione], str(sorgente))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporanea:
        temporanea = Path(temporanea)
        (temporanea / "script").mkdir()
        shutil.copy(CARTELLA_TEST / "openai_finto.py", temporanea / "script" / "openai_finto.py")
        sys.path.insert(0, str(CARTELLA))
        from processo_analisi import COPIONE
        (temporanea / "script" / "analisi.py").write_text(
            "\n# --- passo ---\n".join(passo[0] for passo in COPIONE[:-1]), encoding="utf-8")
        misure = {v: [] for v in IMMAGINI}
        try:
            for giro in range(1, GIRI + 1):
                for versione in IMMAGINI:
                    m = None
                    for tentativo in (1, 2):  # un contenitore che non parte si riprova una volta
                        m = un_avvio_docker(versione, temporanea, f"{versione}_{giro}_{tentativo}")
                        if m:
                            break
                    if m is None:
                        raise SystemExit(f"Il contenitore {versione} non è partito due volte di fila")
                    misure[versione].append(m)
                    print(f"   giro {giro}, {versione}: avvio {m['avvio_s']:.0f} s, picco {m['picco_mb']:.0f} MB, "
                          + ", ".join(f"ritardo {r} s: {statistics.median(t):.1f} s" for r, t in m["tempi"].items()),
                          flush=True)
                    risultati["docker"] = riassunto_docker(misure)
                    salva(risultati)
        finally:
            for immagine in IMMAGINI.values():
                docker("rmi", immagine, controlla=False)


def misura_memoria_docker(cartella_prima: Path, risultati: dict) -> None:
    """Un avvio per versione con le stesse analisi, campionando la memoria senza la cache dei file."""
    print("3. Memoria in Docker (senza la cache dei file) ed eventi di memoria", flush=True)
    for versione, sorgente in (("prima", cartella_prima), ("dopo", PROGETTO)):
        docker("build", "-q", "-t", IMMAGINI[versione], str(sorgente))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporanea:
        temporanea = Path(temporanea)
        (temporanea / "script").mkdir()
        shutil.copy(CARTELLA_TEST / "openai_finto.py", temporanea / "script" / "openai_finto.py")
        sys.path.insert(0, str(CARTELLA))
        from processo_analisi import COPIONE
        (temporanea / "script" / "analisi.py").write_text(
            "\n# --- passo ---\n".join(passo[0] for passo in COPIONE[:-1]), encoding="utf-8")
        risultati["docker_memoria"] = {}
        try:
            for versione in IMMAGINI:
                m = un_avvio_docker(versione, temporanea, f"memoria_{versione}", campiona=True)
                if m is None:
                    raise SystemExit(f"Il contenitore {versione} non è partito")
                risultati["docker_memoria"][versione] = {k: m[k] for k in ("anon_picco_mb", "campioni", "eventi",
                                                                            "picco_mb", "codice_fermato")}
                print(f"   {versione}: memoria dei processi (anon) al massimo {m['anon_picco_mb']:.0f} MB, "
                      f"memory.peak {m['picco_mb']:.0f} MB, eventi {m['eventi']}, codice fermato {m['codice_fermato']}",
                      flush=True)
                salva(risultati)
        finally:
            for immagine in IMMAGINI.values():
                docker("rmi", immagine, controlla=False)


def salva(risultati: dict) -> None:
    RISULTATI.write_text(json.dumps(risultati, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="/analizza prima e dopo il processo separato")
    parser.add_argument("--solo-pc", action="store_true")
    parser.add_argument("--solo-docker", action="store_true", help="tiene le misure del PC già salvate")
    parser.add_argument("--solo-memoria", action="store_true",
                        help="solo la misura della memoria in Docker; tiene le altre misure già salvate")
    parser.add_argument("--anche-a-batteria", action="store_true", help="misura anche senza alimentatore")
    argomenti = parser.parse_args()
    # A batteria la frequenza della CPU cambia molto (tempi fino a 3-5 volte diversi): ci si ferma
    batteria = __import__("psutil").sensors_battery()
    if batteria is not None and not batteria.power_plugged and not argomenti.anche_a_batteria:
        raise SystemExit("Il PC è a batteria: collega l'alimentatore (oppure --anche-a-batteria)")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporanea:
        prima = Path(temporanea) / "prima"
        worktree(prima)
        try:
            if argomenti.solo_memoria:
                risultati = json.loads(RISULTATI.read_text(encoding="utf-8"))
                misura_memoria_docker(prima, risultati)
                return
            if argomenti.solo_docker:
                risultati = json.loads(RISULTATI.read_text(encoding="utf-8"))
                risultati.pop("docker", None)
            else:
                risultati = {"data": f"{datetime.now():%d/%m/%Y}", "commit_prima": COMMIT_PRIMA, "giri": GIRI,
                             "analisi_pc": ANALISI_PC, "analisi_docker": ANALISI_DOCKER, "ritardi_s": RITARDI,
                             "passi_di_codice": 2, "chiamate_al_modello": 3,
                             "pc": misura_pc({"prima": prima / "data_agent", "dopo": PROGETTO / "data_agent"})}
                salva(risultati)
            if not argomenti.solo_pc:
                misura_docker(prima, risultati)
                misura_memoria_docker(prima, risultati)
        finally:
            togli_worktree(prima)
    print(f"Scritto {RISULTATI.relative_to(PROGETTO)}")


if __name__ == "__main__":
    main()
