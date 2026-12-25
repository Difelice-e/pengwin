"""
Modello in ombra: previsioni registrate prima del via, accanto a quelle del
modello attuale, SENZA soldi e senza effetto su nessuna giocata.

Per ogni partita in programma dei cinque campionati scrive in `ombra_previsioni`
le probabilita' dei due modelli, calcolate nello stesso momento e sugli stessi
dati. La prima registrazione di una partita vale; le successive si ignorano.
La regola di valutazione sta in `preregistrazioni` (chiave `modello_ombra`) ed e'
applicata da src/report/ombra_valuta.py.

Uso:
  python -m src.report.ombra              # anteprima, non scrive
  python -m src.report.ombra --registra
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.db.client import client                                  # noqa: E402
from src.model import forza_quote as fq                           # noqa: E402
from src.model.dixon_coles_xg import markets, score_matrix        # noqa: E402
from src.report import freschezza                                 # noqa: E402
from src.report.dataset import carica                             # noqa: E402
from src.report.predict import FUSO, MIN_MATCHES, VERSIONE, W, build_models  # noqa: E402

LEGHE = ("D1", "E0", "F1", "I1", "SP1")
ORIZZONTE = timedelta(days=5)
MARGINE = timedelta(minutes=15)
# Chiusura 1X2: la prima serie completa fra Pinnacle, Betfair Exchange, media.
CHIUSURE = (("q_ps_1", "q_ps_x", "q_ps_2"), ("q_bfe_1", "q_bfe_x", "q_bfe_2"),
            ("q_avg_1", "q_avg_x", "q_avg_2"))
CHIUSURA_OU = ("q_avg_over25", "q_avg_under25")
QUOTE = ("q_ap_max_1", "q_ap_max_x", "q_ap_max_2", "q_ap_max_over25", "q_ap_max_under25")
CHIAVE = ["Div", "MatchDate", "HomeTeam", "AwayTeam"]


def _num(d: pd.DataFrame, colonne) -> pd.DataFrame:
    return d.reindex(columns=list(colonne)).apply(pd.to_numeric, errors="coerce")


def aggiungi_quote(d: pd.DataFrame, partite: pd.DataFrame) -> pd.DataFrame:
    """Al frame di dataset.carica unisce stagione e gol impliciti nella chiusura."""
    p = partite.rename(columns={"lega": "Div", "casa": "HomeTeam", "trasferta": "AwayTeam"})
    p = p.assign(MatchDate=pd.to_datetime(p["data"])).reset_index(drop=True)
    q3 = np.full((len(p), 3), np.nan)
    for t in CHIUSURE:
        v = _num(p, t).values
        usa = np.isnan(q3[:, 0]) & (v > 1).all(axis=1)
        q3[usa] = v[usa]
    ou = _num(p, CHIUSURA_OU).values
    ok = ~np.isnan(q3[:, 0]) & (ou > 1).all(axis=1)
    p["mh"], p["ma"] = np.nan, np.nan
    if ok.any():
        gol = fq.gol_impliciti(fq.senza_margine(q3[ok]), fq.senza_margine(ou[ok])[:, 0])
        p.loc[ok, ["mh", "ma"]] = gol
    out = d.merge(p[CHIAVE + ["stagione", "mh", "ma"]], on=CHIAVE, how="left", validate="1:1")
    out["bh"] = W * out["FTHG"] + (1 - W) * out["xgh"]
    out["ba"] = W * out["FTAG"] + (1 - W) * out["xga"]
    return out


def prevedi(d: pd.DataFrame, programma: list[dict], asof: pd.Timestamp) -> tuple[list[dict], list[str]]:
    """Probabilita' dei due modelli per ogni partita in programma."""
    attuali = build_models(d, asof)
    forze = {}
    for lega in {r["lega"] for r in programma}:
        dl = d[d["Div"] == lega]
        forze[lega] = (fq.Forze(dl, asof, "bh", "ba", fq.XG),
                       fq.Forze(dl, asof, "mh", "ma", fq.QUOTE_BREVI),
                       fq.Forze(dl, asof, "mh", "ma", fq.QUOTE_LUNGHE))
    righe, saltate = [], []
    for r in programma:
        h, a, nome = r["casa"], r["trasferta"], f"{r['lega']} {r['casa']} - {r['trasferta']}"
        stime = [f.gol(h, a, MIN_MATCHES) for f in forze[r["lega"]]]
        if r["lega"] not in attuali or None in stime:
            saltate.append(f"{nome}: storico insufficiente")
            continue
        par, ix, _, cnt, _ = attuali[r["lega"]]
        if min(cnt.get(h, 0), cnt.get(a, 0)) < MIN_MATCHES:
            saltate.append(f"{nome}: storico insufficiente")
            continue
        mk = markets(score_matrix(par, ix[h], ix[a]))
        o, (lam, mu) = fq.previsione(*stime)
        riga = {"versione": fq.VERSIONE, "versione_attuale": VERSIONE, "lega": r["lega"],
                "data_partita": str(r["data"])[:10], "inizio": r["inizio"].isoformat(),
                "casa": h, "trasferta": a,
                "att_1": mk["H"], "att_x": mk["D"], "att_2": mk["A"], "att_over25": mk["O2.5"],
                "omb_1": o[0], "omb_x": o[1], "omb_2": o[2], "omb_over25": o[3],
                "omb_gol_casa": lam, "omb_gol_trasferta": mu}
        righe.append({k: round(float(v), 6) if isinstance(v, (float, np.floating)) else v
                      for k, v in riga.items()} | {k: r.get(k) for k in QUOTE})
    return righe, saltate


def in_programma(fixtures: list[dict], adesso: datetime) -> list[dict]:
    """Partite dei cinque campionati fra 15 minuti e 5 giorni da adesso, con orario noto."""
    out = []
    for r in fixtures:
        if r["lega"] not in LEGHE or not r.get("ora"):
            continue
        inizio = freschezza._inizio_fixture(r).astimezone(timezone.utc)
        if adesso + MARGINE < inizio <= adesso + ORIZZONTE:
            out.append({**r, "inizio": inizio})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--registra", action="store_true")
    a = ap.parse_args(argv)
    db = client()
    adesso = datetime.now(timezone.utc)
    programma = in_programma(db.select("fixtures", filtri={
        "data": f"gte.{(adesso - timedelta(days=1)).date()}"}), adesso)
    if not programma:
        print("nessuna partita in programma nei prossimi 5 giorni")
        return 0
    d = carica(db)
    leghe = sorted({r["lega"] for r in programma})
    motivi = freschezza.controlla(db, d, leghe, adesso)
    if motivi:
        print("[!] ombra non registrata, dati non aggiornati: " + "; ".join(motivi))
        if a.registra:
            db.log("ombra", "rifiutato", 0, "; ".join(motivi))
        return 0
    colonne = ["lega", "stagione", "data", "casa", "trasferta", *sum(CHIUSURE, ()), *CHIUSURA_OU]
    d = aggiungi_quote(d, pd.DataFrame(db.select("partite", colonne=",".join(colonne),
                                                 filtri={"gol_casa": "not.is.null"})))
    asof = pd.Timestamp(datetime.now(FUSO).date())
    righe, saltate = prevedi(d, programma, asof)
    print(f"{fq.VERSIONE}: {len(righe)} partite, {len(saltate)} saltate")
    for r in righe:
        print(f"  {r['data_partita']} {r['lega']:<3} {r['casa'][:14] + ' - ' + r['trasferta'][:14]:31}"
              f" attuale {r['att_1']:.2f} {r['att_x']:.2f} {r['att_2']:.2f} O {r['att_over25']:.2f}"
              f" | ombra {r['omb_1']:.2f} {r['omb_x']:.2f} {r['omb_2']:.2f} O {r['omb_over25']:.2f}")
    for s in saltate:
        print("  saltata", s)
    if not a.registra:
        print("(anteprima: niente registrato)")
        return 0
    db.upsert("ombra_previsioni", righe, ignora_duplicati=True,
              on_conflict="versione,lega,data_partita,casa,trasferta")
    db.log("ombra", "ok", len(righe), fq.VERSIONE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
