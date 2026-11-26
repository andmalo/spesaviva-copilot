"""Database DuckDB in memoria con i dati puliti, per gli strumenti fissi (briefing, soglie, confronto).

- La tabella `dati` si crea all'avvio dal DataFrame già validato e pulito (le regole di pulizia restano
  in pulizia.py; il CSV non si modifica), con in più la colonna `riga`: la posizione della riga nel
  DataFrame. Le righe si restituiscono sempre in quell'ordine, con lo stesso indice e gli stessi tipi:
  così le somme fatte poi in pandas sono identiche a prima (l'ordine di una somma cambia l'ultimo bit).
- DuckDB seleziona le righe; somme, rapporti, arrotondamenti e testi restano in Python.
- Ogni query vede solo i giorni fino a "ieri" dello scenario: il filtro `data <= ?` lo aggiunge
  interroga(), l'unica funzione che esegue SQL. Le query leggono la vista `visibili`, mai la tabella.
- Solo parametri `?`, mai valori scritti nel testo SQL.
- Ogni chiamata usa un cursore nuovo: FastAPI esegue gli endpoint sincroni in thread diversi.
- Impronta della tabella (numero di righe + somma degli hash di tutte le righe), da ricontrollare a ogni
  richiesta: il codice scritto dal pandas agent gira nello stesso processo e potrebbe modificarla.
"""

import logging
import re
import time
from datetime import date

import duckdb
import pandas as pd

logger = logging.getLogger("data_agent")

COLONNA_RIGA = "riga"
# Le query non devono leggere la tabella: solo la vista `visibili`, già tagliata a "ieri"
_TABELLA_NEL_TESTO = re.compile(r"\bdati\b", re.IGNORECASE)


class Database:
    """Connessione DuckDB in memoria con la tabella `dati`; dalle richieste si legge soltanto."""

    def __init__(self, df: pd.DataFrame):
        inizio = time.perf_counter()
        self.colonne = list(df.columns)
        self._tipi = df.dtypes
        tabella = df.reset_index(drop=True)
        tabella.insert(0, COLONNA_RIGA, range(len(tabella)))
        self._con = duckdb.connect(":memory:")
        self._con.register("sorgente", tabella)
        self._con.execute("CREATE TABLE dati AS SELECT * FROM sorgente")
        self._con.unregister("sorgente")
        self.numero_righe = len(tabella)
        self._impronta = self._calcola_impronta()
        logger.info("database DuckDB pronto", extra={
            "righe": self.numero_righe, "durata_ms": round((time.perf_counter() - inizio) * 1000)})

    # --- Integrità ---------------------------------------------------------------

    def _calcola_impronta(self) -> tuple:
        colonne = ", ".join(f'"{c}"' for c in [COLONNA_RIGA, *self.colonne])
        with self._con.cursor() as cursore:
            return cursore.execute(f"SELECT count(*), sum(hash({colonne})::HUGEINT) FROM dati").fetchone()

    def integra(self) -> bool:
        """Vero se la tabella è ancora quella creata all'avvio (anche una sola riga cambiata la fa fallire)."""
        try:
            return self._calcola_impronta() == self._impronta
        except duckdb.Error:  # tabella cancellata o rinominata
            return False

    # --- Lettura -------------------------------------------------------------------

    def interroga(self, fino_a: date, sql: str, parametri: tuple | list = ()) -> pd.DataFrame:
        """Esegue una query SQL che legge la vista `visibili` (righe con data <= fino_a), su un cursore nuovo.

        Il filtro sul "futuro" è obbligatorio e lo aggiunge questa funzione: le query non possono
        nominare la tabella `dati`. I valori vanno solo nei parametri `?`, mai nel testo SQL.
        """
        if not isinstance(fino_a, date):
            raise TypeError("interroga richiede la data fino a cui leggere (ieri dello scenario)")
        if _TABELLA_NEL_TESTO.search(sql):
            raise ValueError("le query leggono la vista 'visibili', non la tabella 'dati'")
        testo = f"WITH visibili AS (SELECT * FROM dati WHERE data <= ?) {sql}"
        with self._con.cursor() as cursore:
            return cursore.execute(testo, [fino_a, *parametri]).df()

    def righe(self, fino_a: date, negozio: str | None = None, dal: date | None = None,
              al: date | None = None) -> pd.DataFrame:
        """Righe con data <= fino_a, facoltativamente di un negozio e in un intervallo [dal, al].

        Restituisce un DataFrame come quello di pandas filtrato: stesse colonne, stessi tipi,
        stesso ordine delle righe e come indice la loro posizione nel DataFrame pulito.
        """
        condizioni, parametri = [], []
        if negozio is not None:
            condizioni.append("negozio = ?")
            parametri.append(negozio)
        if dal is not None:
            condizioni.append("data >= ?")
            parametri.append(dal)
        if al is not None:
            condizioni.append("data <= ?")
            parametri.append(al)
        dove = f"WHERE {' AND '.join(condizioni)}" if condizioni else ""
        risultato = self.interroga(fino_a, f"SELECT * FROM visibili {dove} ORDER BY {COLONNA_RIGA}", parametri)
        risultato = risultato.set_index(COLONNA_RIGA)
        risultato.index.name = None
        return risultato[self.colonne].astype(self._tipi.to_dict())

    def chiudi(self) -> None:
        self._con.close()
