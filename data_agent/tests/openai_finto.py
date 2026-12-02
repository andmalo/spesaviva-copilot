"""Finto OpenAI HTTP per i test del data agent: nessuna chiamata reale a OpenAI.

Risponde a POST /v1/chat/completions come l'API vera (senza streaming): per ogni richiesta la prossima
risposta di un copione (chiamate allo strumento python_repl_ast con del codice, poi un testo finale)
e registra il corpo JSON di ogni richiesta ricevuta. ChatOpenAI del data agent ci arriva con la
variabile OPENAI_BASE_URL (la legge il client openai), quindi la richiesta registrata è esattamente
quella che il servizio manderebbe a OpenAI.

Uso nei test:
    with FintoOpenAI([["df.shape"], "Risposta finale."]) as finto:
        monkeypatch.setenv("OPENAI_BASE_URL", finto.url)
        ...
        finto.richieste   # corpi JSON ricevuti, in ordine

Uso come programma (prova di isolamento in Docker):
    python openai_finto.py --porta 9999 --codice FILE [--registro FILE_JSON] [--ritardo SECONDI]
"""

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def risposta_api(passo, numero: int, modello: str) -> dict:
    """Un passo del copione nel formato di chat.completions: una lista di codici = chiamate allo strumento,
    un testo = risposta finale."""
    if isinstance(passo, list):
        messaggio = {"role": "assistant", "content": None, "tool_calls": [
            {"id": f"call_{numero}_{i}", "type": "function",
             "function": {"name": "python_repl_ast", "arguments": json.dumps({"query": codice})}}
            for i, codice in enumerate(passo)]}
        fine = "tool_calls"
    else:
        messaggio, fine = {"role": "assistant", "content": passo}, "stop"
    return {"id": f"chatcmpl-finto-{numero}", "object": "chat.completion", "created": int(time.time()),
            "model": modello, "choices": [{"index": 0, "message": messaggio, "finish_reason": fine}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}


class FintoOpenAI:
    def __init__(self, copione: list, porta: int = 0, registro: str | None = None, ritardo_s: float = 0):
        """copione: un elemento per passo dell'analisi. Il passo si sceglie dai messaggi della richiesta
        (quante risposte del modello contiene già), così lo stesso finto serve più analisi, anche insieme.
        ritardo_s: attesa prima di ogni risposta, per simulare il tempo del modello vero."""
        self.copione = list(copione)
        self.richieste: list[dict] = []
        self.registro = registro
        self.ritardo_s = ritardo_s
        finto = self

        class Gestore(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - nome imposto da BaseHTTPRequestHandler
                corpo = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                finto.richieste.append(corpo)
                if finto.registro:
                    with open(finto.registro, "w", encoding="utf-8") as file:
                        json.dump(finto.richieste, file, ensure_ascii=False)
                if finto.ritardo_s:
                    time.sleep(finto.ritardo_s)
                gia_risposto = sum(1 for m in corpo.get("messages", []) if m.get("role") == "assistant")
                passo = finto.copione[min(gia_risposto, len(finto.copione) - 1)]
                risposta = risposta_api(passo, len(finto.richieste), corpo.get("model", "finto"))
                if corpo.get("stream"):
                    self._invia_a_pezzi(risposta, (corpo.get("stream_options") or {}).get("include_usage"))
                    return
                dati = json.dumps(risposta).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(dati)))
                self.end_headers()
                self.wfile.write(dati)

            def _invia_a_pezzi(self, risposta: dict, con_uso: bool):
                """Streaming (server-sent events) come l'API vera: il messaggio, la fine, l'uso, [DONE]."""
                scelta = risposta["choices"][0]
                delta = dict(scelta["message"])
                if "tool_calls" in delta:
                    delta["tool_calls"] = [dict(c, index=i) for i, c in enumerate(delta["tool_calls"])]
                base = {k: risposta[k] for k in ("id", "created", "model")} | {"object": "chat.completion.chunk"}
                pezzi = [base | {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                         base | {"choices": [{"index": 0, "delta": {}, "finish_reason": scelta["finish_reason"]}]}]
                if con_uso:
                    pezzi.append(base | {"choices": [], "usage": risposta["usage"]})
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for pezzo in pezzi:
                    self.wfile.write(f"data: {json.dumps(pezzo)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")

            def log_message(self, *argomenti):  # niente righe sul terminale
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", porta), Gestore)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}/v1"

    def __enter__(self) -> "FintoOpenAI":
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *errore) -> None:
        self._server.shutdown()
        self._server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Finto OpenAI: esegue un codice e poi risponde")
    parser.add_argument("--porta", type=int, required=True)
    parser.add_argument("--codice", required=True, help="file con il codice da far eseguire all'agente")
    parser.add_argument("--registro", help="file JSON dove salvare le richieste ricevute")
    parser.add_argument("--ritardo", type=float, default=0, help="secondi di attesa prima di ogni risposta")
    argomenti = parser.parse_args()
    with open(argomenti.codice, encoding="utf-8") as file:
        codice = file.read()
    # Un file con più passi: blocchi separati da una riga "# --- passo ---"
    passi = [[blocco.strip()] for blocco in codice.split("# --- passo ---") if blocco.strip()]
    finto = FintoOpenAI(passi + ["Prova terminata."], porta=argomenti.porta, registro=argomenti.registro,
                        ritardo_s=argomenti.ritardo)
    finto._server.serve_forever()


if __name__ == "__main__":
    main()
