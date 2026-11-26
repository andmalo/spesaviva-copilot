"""Prova in Docker con i limiti del piano gratuito di Render (512 MB, 0,1 CPU): "prima" e "dopo" DuckDB.

Costruisce due immagini dallo stesso Dockerfile: "prima" dal commit 76b4acf (codice tutto su pandas,
senza la libreria DuckDB) e "dopo" dal codice attuale. Per ogni versione, a rotazione, avvia il
contenitore e misura:
- il tempo di avvio: dal `docker run` alla prima risposta 200 di /api/health (tutti i servizi pronti);
- la memoria del contenitore (memory.peak del cgroup) subito dopo l'avvio e dopo alcune richieste
  a /briefing, /soglie e /confronto (fatte dentro il contenitore, direttamente al data agent);
- il tempo di quelle richieste con 0,1 CPU;
- la dimensione dell'immagine.

Nessuna chiamata a OpenAI: si monta una copia di chroma_data già indicizzato (così il manuale non si
reindicizza) e la chiave passata al contenitore è finta. Gli strumenti fissi non usano OpenAI.
Scrive data_agent/benchmark/risultati_docker.json, che benchmark.py riporta in docs/benchmark.md.

Uso (dalla cartella principale del progetto, con Docker acceso e il .venv attivo):
    python data_agent/benchmark/misura_docker.py
    python data_agent/benchmark/misura_docker.py --avvii 1 --richieste 2   (prova veloce)
"""

import argparse
import json
import shutil
import statistics
import subprocess
import tempfile
import time
import urllib.request
from datetime import datetime
from pathlib import Path

CARTELLA_PROGETTO = Path(__file__).resolve().parent.parent.parent
RISULTATI = Path(__file__).resolve().parent / "risultati_docker.json"
COMMIT_PRIMA = "76b4acf"
IMMAGINI = {"prima": "spesaviva-benchmark-prima", "dopo": "spesaviva-benchmark-dopo"}
MEMORIA, CPU, PORTA = "512m", 0.1, 10000
ATTESA_MASSIMA = 900  # secondi: con 0,1 CPU l'avvio a freddo è lento
AMBIENTE = {  # chiave finta: nessuna chiamata a OpenAI può riuscire
    "OPENAI_API_KEY": "sk-finta-solo-per-il-benchmark", "OPENAI_MODEL": "modello-finto",
    "ORCHESTRATOR_MODEL": "modello-finto", "PORT": str(PORTA), "LOG_LEVEL": "warn",
}

# Eseguito dentro il contenitore: le richieste al data agent (127.0.0.1:8001), a rotazione tra gli endpoint
RICHIESTE_NEL_CONTENITORE = """
import json, statistics, sys, time, urllib.request
richieste = {
    "briefing": ("/briefing", {"scenario": "tranquilla"}),
    "soglie": ("/soglie", {"scenario": "tranquilla", "inizio": "2026-08-24", "fine": "2026-08-30"}),
    "confronto": ("/confronto", {"scenario": "tranquilla", "inizio": "2026-08-01", "fine": "2026-08-31"}),
}
tempi = {nome: [] for nome in richieste}
for _ in range(int(sys.argv[1])):
    for nome, (rotta, corpo) in richieste.items():
        domanda = urllib.request.Request("http://127.0.0.1:8001" + rotta, data=json.dumps(corpo).encode(),
                                         headers={"Content-Type": "application/json"})
        t0 = time.perf_counter()
        with urllib.request.urlopen(domanda, timeout=300) as risposta:
            risposta.read()
        tempi[nome].append(time.perf_counter() - t0)
print(json.dumps({nome: statistics.median(t) for nome, t in tempi.items()}))
"""


def docker(*argomenti: str, controlla: bool = True) -> str:
    return subprocess.run(["docker", *argomenti], capture_output=True, text=True, check=controlla).stdout.strip()


def mb_dimensione(immagine: str) -> float:
    return int(docker("image", "inspect", "-f", "{{.Size}}", immagine)) / 1024 ** 2


def picco_mb(contenitore: str) -> float:
    return int(docker("exec", contenitore, "cat", "/sys/fs/cgroup/memory.peak")) / 1024 ** 2


def attendi_pronto(inizio: float) -> float:
    """Secondi dall'avvio alla prima risposta 200 di /api/health."""
    while time.perf_counter() - inizio < ATTESA_MASSIMA:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORTA}/api/health", timeout=5) as risposta:
                if risposta.status == 200:
                    return time.perf_counter() - inizio
        except OSError:
            pass
        time.sleep(1)
    raise SystemExit(f"Il contenitore non è pronto dopo {ATTESA_MASSIMA} s")


def un_avvio(versione: str, chroma: Path, richieste: int) -> dict:
    with tempfile.TemporaryDirectory() as cartella:
        copia_chroma = Path(cartella) / "chroma_data"
        shutil.copytree(chroma, copia_chroma)  # una copia nuova a ogni avvio: il contenitore può scriverci
        ambiente = [x for chiave, valore in AMBIENTE.items() for x in ("-e", f"{chiave}={valore}")]
        inizio = time.perf_counter()
        contenitore = docker("run", "-d", f"--memory={MEMORIA}", f"--cpus={CPU}", "-p", f"{PORTA}:{PORTA}",
                             "-v", f"{copia_chroma}:/app/chroma_data", *ambiente, IMMAGINI[versione])
        try:
            secondi_avvio = attendi_pronto(inizio)
            picco_avvio = picco_mb(contenitore)
            tempi = json.loads(docker("exec", contenitore, "/app/.venv/bin/python", "-c", RICHIESTE_NEL_CONTENITORE,
                                      str(richieste)).splitlines()[-1])
            return {"avvio_s": secondi_avvio, "picco_avvio_mb": picco_avvio, "picco_mb": picco_mb(contenitore),
                    "tempi": tempi}
        finally:
            docker("rm", "-f", contenitore, controlla=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Prova in Docker, prima e dopo DuckDB")
    parser.add_argument("--avvii", type=int, default=3, help="avvii per versione, a rotazione")
    parser.add_argument("--richieste", type=int, default=5, help="richieste per endpoint dopo l'avvio")
    argomenti = parser.parse_args()

    chroma = CARTELLA_PROGETTO / "chroma_data"
    if not (chroma / "chroma.sqlite3").exists():
        raise SystemExit("Manca chroma_data: esegui prima npm run setup (indicizza il manuale)")
    with tempfile.TemporaryDirectory() as cartella:
        prima = Path(cartella) / "prima"
        subprocess.run(["git", "-C", str(CARTELLA_PROGETTO), "worktree", "add", "--detach", str(prima), COMMIT_PRIMA],
                       check=True, capture_output=True, text=True)
        try:
            for versione, sorgente in (("prima", prima), ("dopo", CARTELLA_PROGETTO)):
                print(f"Costruzione dell'immagine {versione}", flush=True)
                subprocess.run(["docker", "build", "-q", "-t", IMMAGINI[versione], str(sorgente)], check=True,
                               capture_output=True, text=True)
        finally:
            subprocess.run(["git", "-C", str(CARTELLA_PROGETTO), "worktree", "remove", "--force", str(prima)],
                           check=False, capture_output=True, text=True)

    misure = {versione: [] for versione in IMMAGINI}
    for giro in range(1, argomenti.avvii + 1):
        for versione in IMMAGINI:
            m = un_avvio(versione, chroma, argomenti.richieste)
            misure[versione].append(m)
            print(f"Avvio {giro}, {versione}: pronto in {m['avvio_s']:.0f} s, memoria {m['picco_avvio_mb']:.0f} MB "
                  f"dopo l'avvio, picco {m['picco_mb']:.0f} MB | " + "  ".join(
                      f"{e} {s * 1000:.0f} ms" for e, s in m["tempi"].items()), flush=True)

    risultati = {
        "data": f"{datetime.now():%d/%m/%Y}", "memoria": "512 MB", "cpu": CPU, "avvii": argomenti.avvii,
        "richieste": argomenti.richieste, "commit_prima": COMMIT_PRIMA, "versioni": {},
    }
    for versione, elenco in misure.items():
        risultati["versioni"][versione] = {
            "avvio_s": statistics.median(m["avvio_s"] for m in elenco),
            "picco_avvio_mb": statistics.median(m["picco_avvio_mb"] for m in elenco),
            "picco_mb": statistics.median(m["picco_mb"] for m in elenco),
            "immagine_mb": mb_dimensione(IMMAGINI[versione]),
            "tempi": {e: statistics.median(m["tempi"][e] for m in elenco) for e in elenco[0]["tempi"]},
            "misure": elenco,
        }
    RISULTATI.write_text(json.dumps(risultati, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Scritto {RISULTATI.relative_to(CARTELLA_PROGETTO)}")


if __name__ == "__main__":
    main()
