"""
Ripiego sugli xG di football-data quando Understat e' fermo.

Perche' esiste: dal 1/11/2026 Understat non risponde (prima errori di rete, dal
4/11 una pagina di manutenzione). Il controllo strutturale rifiuta giustamente
i turni: il modello non ha gli xG dell'1-2/11. L'utente ha deciso il 5/11 di
non saltare il turno W45 (nota di progetto 26) e di usare, solo per le partite
mancanti, gli xG che football-data pubblica dal 2026/27.

Dal 20/11/2026 (nota 29) non e' piu' una deroga settimanale: il 20/11 il turno
W47 e' stato rifiutato perche' la scadenza era passata (9/11) e Understat era
ancora giu'. L'utente ha deciso di passare a football-data per gli xG finche'
Understat e' fermo. Al posto della data fissa c'e' un tetto: il ripiego vale
finche' l'ultimo ingest Understat riuscito ha meno di TETTO giorni. Oltre, le
partite riempite sarebbero troppe per le prove fatte, e si decide di nuovo.

Le regole, fissate prima del turno:
- vale finche' sono passati meno di TETTO dall'ultimo ingest Understat riuscito
  (dopo, Understat fermo = turno rifiutato come prima);
- si accende solo se l'ingest Understat non riesce da piu' di 30 ore e quello
  di football-data e' riuscito nelle ultime 30 ore: e' esattamente il caso in
  cui il controllo strutturale rifiuterebbe per colpa della sola Understat;
- riempie solo le partite giocate dal giorno dell'ultimo ingest Understat
  riuscito in poi, con risultato e xG football-data, e senza xG Understat;
- gli xG football-data non sono quelli di Understat: stanno sotto in media di
  0,13 per squadra a partita, con differenze diverse per campionato. Si somma la
  differenza media del campionato (CORREZIONE). Il rumore resta: correlazione
  0,93, scarto assoluto mediano 0,21;
- non scrive niente nel database: appena Understat torna, i suoi xG prendono il
  posto di questi da soli;
- un turno giocato col ripiego e' un turno DEGRADATO: la riga «dati: RIPIEGO …»
  finisce nel log del turno.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.report.freschezza import INGEST_MAX, ingest_fermi   # noqa: E402

FUSO = ZoneInfo("Europe/Rome")

# Storia delle regole (note di progetto 26 e 29):
#   5/11  deroga 1: data fissa, fino all'8/11 compreso (turno W45);
#   20/11 regola stabile: niente data fissa, tetto di 42 giorni dall'ultimo
#         ingest Understat riuscito. Con Understat fermo dall'1/11 alle 12:55
#         vale fino a domenica 13/12 alle 12:55: copre i turni fino a venerdi'
#         11/12 (W50) compreso, circa sei giornate di campionato riempite.
TETTO = timedelta(days=42)

# Understat meno football-data, media per squadra a partita, 2026/27 fino al
# 31/10: 430 partite (860 valori) appaiate con le stesse regole di
# dataset.carica. Calcolata il 5/11/2026, poi fissata.
#   D1 140 valori, E0 176, F1 150, I1 186, SP1 208.
CORREZIONE = {"D1": 0.13, "E0": 0.16, "F1": 0.03, "I1": 0.18, "SP1": 0.14}


@dataclass
class Stato:
    attivo: bool
    motivo: str
    dal: date | None = None          # giorno dell'ultimo ingest Understat riuscito
    fino: datetime | None = None     # fine del ripiego: ultimo ingest riuscito + TETTO


def ultimo_ok(db, job: str) -> datetime | None:
    r = db.select("log_esecuzioni", colonne="eseguito_il", filtri={
        "job": f"eq.{job}", "esito": "eq.ok"}, ordina="eseguito_il.desc", limite=1)
    if not r:
        return None
    return datetime.fromisoformat(r[0]["eseguito_il"].replace("Z", "+00:00"))


def stato(db, adesso: datetime | None = None) -> Stato:
    adesso = adesso or datetime.now(timezone.utc)
    fermi = ingest_fermi(db, adesso)
    if "ingest_understat" not in fermi:
        return Stato(False, "Understat aggiornato: non serve")
    if "ingest_football_data" in fermi:
        return Stato(False, "anche football-data e' fermo")
    ultimo = ultimo_ok(db, "ingest_understat")
    if ultimo is None:
        return Stato(False, "nessun ingest Understat riuscito in archivio")
    fino = (ultimo + TETTO).astimezone(FUSO)
    if adesso >= fino:
        return Stato(False, f"oltre il tetto: Understat fermo da piu' di {TETTO.days} giorni "
                            f"(dal {ultimo.astimezone(FUSO):%d/%m}), serve una nuova decisione",
                     ultimo.astimezone(FUSO).date(), fino)
    ore = (adesso - ultimo).total_seconds() / 3600
    return Stato(True, f"ingest Understat fermo da {ore:.0f} ore "
                       f"(oltre {INGEST_MAX.total_seconds() / 3600:.0f})",
                 ultimo.astimezone(FUSO).date(), fino)


def applica(d: pd.DataFrame, dal: date) -> pd.DataFrame:
    """Riempie xgh/xga dove mancano, per le partite dal giorno `dal` in poi.

    `d` ha le colonne di dataset.carica prima del dropna, piu' xg_fd_casa e
    xg_fd_trasf. Restituisce una copia con `fonte_xg` = "fd" sulle righe riempite.
    """
    d = d.copy()
    corr = d["Div"].map(CORREZIONE)
    da_riempire = (d["xgh"].isna() & d["xga"].isna()
                   & d["FTHG"].notna() & d["FTAG"].notna()
                   & d["xg_fd_casa"].notna() & d["xg_fd_trasf"].notna()
                   & corr.notna()
                   & (d["MatchDate"] >= pd.Timestamp(dal)))
    d.loc[da_riempire, "xgh"] = (d.loc[da_riempire, "xg_fd_casa"] + corr[da_riempire]).clip(lower=0)
    d.loc[da_riempire, "xga"] = (d.loc[da_riempire, "xg_fd_trasf"] + corr[da_riempire]).clip(lower=0)
    d.loc[da_riempire, "fonte_xg"] = "fd"
    return d
