"""Prove in Docker, nell'immagine di produzione con i limiti del piano gratuito di Render (512 MB, 0,1 CPU).
Nessuna chiamata a OpenAI.

1. Test (pytest) dell'esecutore e dello strumento che esegue il codice del pandas agent, compresi quelli
   che girano solo su Linux (limiti di memoria, CPU e file, protezione della memoria del data agent),
   con l'utente agente come in produzione. pytest e psutil si installano nel contenitore in una cartella
   temporanea (servono la rete e circa un minuto).
2. Isolamento con l'app completa (ChromaDB, data agent, back end) avviata come su Render, con una chiave
   OpenAI finta e unica e un finto OpenAI dentro il contenitore: un'analisi fa eseguire al processo
   separato sonda_isolamento.py, che prova a leggere /proc/<pid>/environ e /proc/<pid>/mem di tutti i
   processi del contenitore e cerca la chiave. Mostra l'utente di ogni processo.

Uso (dalla cartella principale del progetto, con Docker acceso; circa 15 minuti):
    .\\.venv\\Scripts\\python.exe data_agent\\tests\\docker\\prova_in_docker.py
    .\\.venv\\Scripts\\python.exe data_agent\\tests\\docker\\prova_in_docker.py --solo-isolamento
Esce con codice 1 se un test fallisce o se la sonda trova la chiave.
"""

import argparse
import json
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

CARTELLA = Path(__file__).resolve().parent
PROGETTO = CARTELLA.parents[2]
IMMAGINE = "spesaviva-prova-docker"
LIMITI = ["--memory=512m", "--cpus=0.1"]
PORTA, PORTA_OPENAI = 10000, 9999
TEST = ["tests/test_esecutore.py", "tests/test_strumento_codice.py"]


def docker(*argomenti: str, controlla: bool = True, **opzioni) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *argomenti], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=controlla, **opzioni)


def prova_pytest() -> bool:
    print("1. Test in Docker (512 MB, 0,1 CPU, utente agente)", flush=True)
    comando = ("/app/.venv/bin/pip install -q --target /tmp/dev pytest psutil >/dev/null 2>&1 && "
               "PYTHONPATH=/tmp/dev /app/.venv/bin/python -m pytest -p no:cacheprovider -p no:warnings "
               f"-q -rA {' '.join(TEST)}")
    esito = docker("run", "--rm", *LIMITI, "--user", "10001:10001", "-e", "HOME=/tmp", "-w", "/app/data_agent",
                   IMMAGINE, "sh", "-c", comando, controlla=False)
    righe = esito.stdout.splitlines()
    for riga in righe:
        if (riga.startswith(("PASSED", "FAILED", "ERROR", "SKIPPED", "XFAIL", "XPASS")) and "::" in riga) or " passed" in riga:
            print("   " + riga.replace("tests/", ""))
    if esito.returncode != 0:
        print("\n".join(righe[-40:]))
    return esito.returncode == 0


def attendi(url: str, secondi: int) -> None:
    fine = time.monotonic() + secondi
    while time.monotonic() < fine:
        try:
            with urllib.request.urlopen(url, timeout=5) as risposta:
                if risposta.status == 200:
                    return
        except OSError:
            pass
        time.sleep(2)
    raise SystemExit(f"{url} non pronto dopo {secondi} s")


def prova_isolamento() -> bool:
    print("2. Isolamento con l'app completa (512 MB, 0,1 CPU)", flush=True)
    chiave = "sk-prova-isolamento-" + secrets.token_hex(12)
    meta = len(chiave) // 2
    with tempfile.TemporaryDirectory() as cartella:
        cartella = Path(cartella)
        sonda = (CARTELLA / "sonda_isolamento.py").read_text(encoding="utf-8")
        (cartella / "sonda.py").write_text(sonda.replace("@@PRIMA_META@@", chiave[:meta])
                                           .replace("@@SECONDA_META@@", chiave[meta:]), encoding="utf-8")
        shutil.copytree(PROGETTO / "chroma_data", cartella / "chroma_data")  # già indicizzato: nessun embedding
        ambiente = {"OPENAI_API_KEY": chiave, "OPENAI_MODEL": "modello-finto", "ORCHESTRATOR_MODEL": "modello-finto",
                    "PORT": str(PORTA), "OPENAI_BASE_URL": f"http://127.0.0.1:{PORTA_OPENAI}/v1",
                    # La sonda legge molta memoria con 0,1 CPU: limiti di tempo più larghi solo per questa prova
                    "ESECUTORE_TIMEOUT_S": "240", "ESECUTORE_TIMEOUT_TOTALE_S": "300", "ESECUTORE_CPU_S": "120"}
        contenitore = docker("run", "-d", *LIMITI, "-p", f"{PORTA}:{PORTA}",
                             "-v", f"{cartella / 'chroma_data'}:/app/chroma_data", "-v", f"{cartella}:/prova:ro",
                             *[x for k, v in ambiente.items() for x in ("-e", f"{k}={v}")], IMMAGINE).stdout.strip()
        try:
            inizio = time.monotonic()
            attendi(f"http://127.0.0.1:{PORTA}/api/health", 900)
            print(f"   app pronta in {time.monotonic() - inizio:.0f} s", flush=True)
            docker("exec", "-d", contenitore, "/app/.venv/bin/python", "/app/data_agent/tests/openai_finto.py",
                   "--porta", str(PORTA_OPENAI), "--codice", "/prova/sonda.py", "--registro", "/tmp/registro.json")
            time.sleep(10)  # avvio del finto OpenAI con 0,1 CPU
            chiamata = ("import json, urllib.request; r = urllib.request.Request('http://127.0.0.1:8001/analizza', "
                        "data=json.dumps({'domanda': 'prova di isolamento', 'scenario': 'tranquilla'}).encode(), "
                        "headers={'Content-Type': 'application/json'}); "
                        "print(json.loads(urllib.request.urlopen(r, timeout=600).read())['codice_fermato'])")
            fermato = docker("exec", contenitore, "/app/.venv/bin/python", "-c", chiamata).stdout.strip()
            richieste = json.loads(docker("exec", contenitore, "cat", "/tmp/registro.json").stdout)
        finally:
            docker("rm", "-f", contenitore, controlla=False)
    uscite = [m["content"] for m in richieste[-1]["messages"] if m["role"] == "tool"]
    try:
        esito = json.loads(uscite[0])
    except (IndexError, ValueError):
        print("   uscita della sonda non valida:", (uscite or ["(nessuna)"])[0][:500])
        return False
    print(f"   analisi completata, codice fermato: {fermato}")
    sonda_info = esito["processo_della_sonda"]
    print(f"   processo della sonda: pid {sonda_info['pid']}, padre {sonda_info['padre']}, utente {sonda_info['utente']}")
    controllo = sonda_info["controllo_positivo_mem"]
    print(f"   controllo positivo (la sonda cerca la chiave nella propria memoria): {controllo}")
    print(f"   {'pid':>5}  {'utente':<7} {'processo':<44} {'environ':<22} mem")
    trovata = False
    for p in esito["processi"]:
        trovata |= "TROVATA" in p.get("environ", "") + p.get("mem", "")
        print(f"   {p['pid']:>5}  {p.get('utente', '?'):<7} {p.get('comando', p['nome'])[:44]:<44} "
              f"{p['environ']:<22} {p['mem']}")
    print("   chiave trovata da qualche parte: " + ("SÌ" if trovata else "no"))
    return not trovata and controllo == "chiave TROVATA"


def main() -> None:
    parser = argparse.ArgumentParser(description="Prove in Docker dell'esecutore e dell'isolamento")
    parser.add_argument("--solo-isolamento", action="store_true", help="salta i test pytest")
    argomenti = parser.parse_args()
    if not (PROGETTO / "chroma_data" / "chroma.sqlite3").exists():
        raise SystemExit("Manca chroma_data: esegui prima npm run setup (indicizza il manuale)")
    print("Costruzione dell'immagine di produzione", flush=True)
    docker("build", "-q", "-t", IMMAGINE, str(PROGETTO))
    try:
        ok = True
        if not argomenti.solo_isolamento:
            ok &= prova_pytest()
        ok &= prova_isolamento()
    finally:
        docker("rmi", IMMAGINE, controlla=False)
    print("ESITO: " + ("tutto superato" if ok else "QUALCOSA NON VA"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
