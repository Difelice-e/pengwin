"""
Fonte degli xG, partita per partita: Understat se c'e', altrimenti football-data.

Storia (note di progetto 26, 29 e 30). Dal 1/11/2026 Understat non risponde. Il
5/11 gli xG di football-data sono entrati come deroga a data fissa, il 20/11 come
ripiego con un tetto di 42 giorni. Il tetto e' scaduto il 13/12 e il turno W51
del 18/12 e' saltato. L'utente ha deciso il 25/12 di togliere ogni scadenza.

La regola, dal turno successivo alla pubblicazione:
- una partita con gli xG Understat usa quelli, sempre;
- una partita senza, ma con risultato e xG football-data, usa questi, corretti
  con la differenza media del campionato (CORREZIONE);
- una partita senza xG da nessuna delle due fonti resta fuori dal modello, e il
  controllo strutturale (src/report/freschezza.py) la conta come mancante;
- non si scrive niente nel database: se Understat torna, i suoi xG prendono il
  posto di questi da soli, partita per partita.

Gli xG football-data esistono dal 2026/27 e non sono quelli di Understat: stanno
sotto in media di 0,13 per squadra a partita, con differenze diverse per
campionato. Il rumore resta: correlazione 0,93, scarto assoluto mediano 0,21.
Le misure sull'effetto (nota 30): con tutta la stagione riempita le probabilita'
si spostano in media di 0,5 punti sull'1X2 e 0,6 sull'Over 2.5, senza differenze
misurabili di log-loss.
"""
from __future__ import annotations

import pandas as pd

# Understat meno football-data, media per squadra a partita, 2026/27 fino al
# 31/10: 430 partite (860 valori) appaiate con le stesse regole di
# dataset.carica. Calcolata il 5/11/2026, poi fissata.
#   D1 140 valori, E0 176, F1 150, I1 186, SP1 208.
CORREZIONE = {"D1": 0.13, "E0": 0.16, "F1": 0.03, "I1": 0.18, "SP1": 0.14}


def applica(d: pd.DataFrame) -> pd.DataFrame:
    """Riempie xgh/xga con football-data dove Understat manca.

    `d` ha le colonne di dataset.carica prima del dropna, piu' xg_fd_casa e
    xg_fd_trasf. Restituisce una copia con `fonte_xg` = "fd" sulle righe riempite.
    """
    d = d.copy()
    corr = d["Div"].map(CORREZIONE)
    da_riempire = ((d["xgh"].isna() | d["xga"].isna())
                   & d["FTHG"].notna() & d["FTAG"].notna()
                   & d["xg_fd_casa"].notna() & d["xg_fd_trasf"].notna()
                   & corr.notna())
    d.loc[da_riempire, "xgh"] = (d.loc[da_riempire, "xg_fd_casa"] + corr[da_riempire]).clip(lower=0)
    d.loc[da_riempire, "xga"] = (d.loc[da_riempire, "xg_fd_trasf"] + corr[da_riempire]).clip(lower=0)
    d.loc[da_riempire, "fonte_xg"] = "fd"
    return d


def riassunto(d: pd.DataFrame) -> str:
    """La riga per il log del turno: da dove vengono gli xG del modello."""
    us, fd = d[d["fonte_xg"] == "us"], d[d["fonte_xg"] == "fd"]
    testo = "dati: xG Understat " + (
        f"fino al {us['MatchDate'].max():%d/%m/%Y} ({len(us)} partite)" if len(us) else "assenti")
    if len(fd):
        per_lega = ", ".join(f"{k} {v}" for k, v in fd.groupby("Div").size().items())
        testo += (f", football-data corretti per {len(fd)} partite "
                  f"dal {fd['MatchDate'].min():%d/%m/%Y} ({per_lega})")
    return testo
