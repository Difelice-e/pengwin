"""
Dati vecchi: il controllo strutturale, per i turni automatici.

Il controllo di sempre (`MAX_ETA`) conta i giorni dall'ultima partita in
archivio. Dopo ogni sosta per le nazionali scatta a vuoto: i dati sono fermi
da due settimane perche' non si e' giocato, non perche' manca qualcosa. A mano
lo si scavalca con --consenti-dati-vecchi; un turno automatico non puo'
chiedere a nessuno (nota 17).

Questo controllo guarda invece il calendario. Una partita che si doveva gia'
giocare (calcio d'inizio fra 7 giorni fa e 8 ore fa) e che nel frame del modello
non c'e', con risultato e xG, e' un buco nei dati.
- Il calendario e' la tabella `fixtures` (football-data). Quello di Understat e'
  congelato all'1/11/2026 e non conosce gli spostamenti decisi dopo: serve solo
  di riserva, per un campionato che in `fixtures` non ha partite nella finestra.
- Al piu' UNA partita mancante per campionato e' tollerata: e' il caso del
  rinvio, che altrimenti bloccherebbe il campionato per settimane.
- L'ingest di football-data deve essere riuscito nelle ultime 30 ore: se la
  pipeline quotidiana e' ferma, il turno non si gioca. Understat fermo non e' piu'
  un motivo di rifiuto: i suoi xG li sostituisce src/report/ripiego_xg.py (nota 30).

Funziona con qualunque frame prodotto da `src.report.dataset.carica`
(colonne Div, MatchDate, HomeTeam, AwayTeam con i nomi football-data).
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.ingest.squadre import a_understat          # noqa: E402
from src.report import ripiego_xg                   # noqa: E402

LEGA_US = {"E0": "EPL", "I1": "Serie_A", "SP1": "La_liga",
           "D1": "Bundesliga", "F1": "Ligue_1"}
FINESTRA = timedelta(days=7)        # quanto indietro si guarda il calendario
MARGINE = timedelta(hours=8)        # una partita finita da meno di 8 ore non e' ancora attesa
TOLLERATE = 1                       # partite mancanti ammesse per campionato (rinvio)
TOLLERANZA_DATA = 3                 # giorni: le due fonti datano diversamente i recuperi
INGEST = ("ingest_football_data",)
INGEST_MAX = timedelta(hours=30)
FUSO_FIXTURES = ZoneInfo("Europe/London")   # football-data scrive gli orari in ora inglese


def mancanti(calendario: list[dict], d: pd.DataFrame, leghe) -> dict[str, list[str]]:
    """Per campionato, le partite del calendario senza risultato nel frame del modello.

    `calendario`: righe di leggi_calendario (lega football-data, data, casa e
    trasferta con i nomi Understat), gia' ristrette alla finestra.
    """
    out: dict[str, list[str]] = {}
    for lega in leghe:
        dl = d[d["Div"] == lega]
        coppie: dict[tuple[str, str], list[pd.Timestamp]] = {}
        for h, a, dt in zip(dl["HomeTeam"], dl["AwayTeam"], dl["MatchDate"]):
            coppie.setdefault((a_understat(h), a_understat(a)), []).append(pd.Timestamp(dt))
        buchi = []
        for p in calendario:
            if p["lega"] != lega:
                continue
            quando = pd.Timestamp(p["data"])
            date = coppie.get((p["casa"], p["trasferta"]), [])
            if not any(abs((x - quando).days) <= TOLLERANZA_DATA for x in date):
                buchi.append(f"{p['casa']} - {p['trasferta']} ({p['data']})")
        out[lega] = buchi
    return out


def _inizio_fixture(r: dict) -> datetime:
    """Calcio d'inizio di una riga di `fixtures`. Senza ora vale la fine del giorno:
    la partita si aspetta piu' tardi, mai troppo presto."""
    ora = str(r.get("ora") or "23:59:00")[:8]
    return datetime.fromisoformat(f"{str(r['data'])[:10]}T{ora}").replace(tzinfo=FUSO_FIXTURES)


def leggi_calendario(db, adesso: datetime, leghe) -> list[dict]:
    """Le partite che a quest'ora devono avere un risultato, da `fixtures`; per i
    campionati che li' non hanno partite nella finestra, da Understat."""
    da, a = adesso - FINESTRA, adesso - MARGINE
    righe = db.select("fixtures", colonne="lega,data,ora,casa,trasferta", filtri={
        "lega": f"in.({','.join(leghe)})",
        # un giorno di margine per il fuso; il taglio esatto e' qui sotto
        "and": f"(data.gte.{(da - timedelta(days=1)).date()},"
               f"data.lte.{(a + timedelta(days=1)).date()})"})
    out = [{"lega": r["lega"], "data": str(r["data"])[:10],
            "casa": a_understat(r["casa"]), "trasferta": a_understat(r["trasferta"])}
           for r in righe if da <= _inizio_fixture(r) < a]

    scoperte = [x for x in leghe if x not in {r["lega"] for r in out}]
    if scoperte:
        da_us, a_us = (x.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") for x in (da, a))
        lega_fd = {LEGA_US[x]: x for x in scoperte}
        righe = db.select("xg_partite", colonne="lega_us,datetime,casa,trasferta", filtri={
            "lega_us": f"in.({','.join(lega_fd)})",
            "and": f"(datetime.gte.{da_us},datetime.lt.{a_us})"})
        out += [{"lega": lega_fd[r["lega_us"]], "data": str(r["datetime"])[:10],
                 "casa": r["casa"], "trasferta": r["trasferta"]} for r in righe]
    return out


def ingest_fermi(db, adesso: datetime) -> list[str]:
    """Gli ingest senza un'esecuzione riuscita nelle ultime 30 ore."""
    fermi = []
    for job in INGEST:
        r = db.select("log_esecuzioni", colonne="eseguito_il", filtri={
            "job": f"eq.{job}", "esito": "eq.ok"}, ordina="eseguito_il.desc", limite=1)
        if not r or datetime.fromisoformat(r[0]["eseguito_il"].replace("Z", "+00:00")) \
                < adesso - INGEST_MAX:
            fermi.append(job)
    return fermi


def controlla(db, d: pd.DataFrame, leghe, adesso: datetime | None = None) -> list[str]:
    """Motivi per cui i dati NON sono utilizzabili. Lista vuota = si puo' giocare."""
    adesso = adesso or datetime.now(timezone.utc)
    if "fonte_xg" in d:
        print(ripiego_xg.riassunto(d))
    motivi = [f"{job}: nessuna esecuzione riuscita nelle ultime "
              f"{INGEST_MAX.total_seconds() / 3600:.0f} ore" for job in ingest_fermi(db, adesso)]
    for lega, buchi in mancanti(leggi_calendario(db, adesso, leghe), d, leghe).items():
        if len(buchi) > TOLLERATE:
            motivi.append(f"{lega}: {len(buchi)} partite gia' giocate senza risultato nei dati "
                          f"({'; '.join(buchi[:4])}{' …' if len(buchi) > 4 else ''})")
        elif buchi:
            print(f"  {lega}: 1 partita senza risultato, tollerata (rinvio?): {buchi[0]}")
    return motivi
