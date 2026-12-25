"""
Valutazione del modello in ombra, con la regola pre-registrata (`modello_ombra`).
Sola lettura: non scrive e non cambia niente.

Uso:  python -m src.report.ombra_valuta

Misure, appaiate partita per partita (ombra meno attuale):
1. distanza dalla chiusura (divergenza KL), 1X2 e Over 2.5: e' la misura che
   distingue i due modelli con poche centinaia di partite;
2. valore atteso delle giocate che ciascuno sceglierebbe con le regole del
   braccio su carta (quota massima registrata, edge 2-10%), secondo la chiusura;
3. log-loss sui risultati: informativa, a 400 partite l'errore e' troppo grande.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.db.client import client                    # noqa: E402
from src.model import forza_quote as fq             # noqa: E402
from src.report.ombra import CHIUSURA_OU, QUOTE     # noqa: E402
from src.report.predict import EDGE_MAX, EDGE_MIN   # noqa: E402

BFE = ("q_bfe_1", "q_bfe_x", "q_bfe_2")
TOLLERANZA = pd.Timedelta(days=3)       # una partita rinviata oltre non e' la stessa previsione


def _p(o: pd.DataFrame, m: str) -> np.ndarray:
    return o[[f"{m}_1", f"{m}_x", f"{m}_2", f"{m}_over25"]].astype(float).to_numpy(copy=True)


def _kl(c, p):
    return (c * np.log(c / p)).sum(1)


def _bin(p):
    return np.c_[p, 1 - p]


def _riga(nome, x):
    x = np.asarray(x, float)
    se = x.std(ddof=1) / len(x) ** .5 if len(x) > 1 else float("nan")
    return {"misura": nome, "n": len(x), "media": float(x.mean()) if len(x) else float("nan"),
            "da": float(x.mean() - 1.96 * se) if len(x) else float("nan"),
            "a": float(x.mean() + 1.96 * se) if len(x) else float("nan")}


def _differenza(a, b, n, giri=4000):
    """Differenza fra i valori attesi medi. IC95 ricampionando le PARTITE, perche'
    i due modelli scelgono spesso le stesse e una partita puo' dare piu' giocate."""
    def per_partita(x):
        return np.bincount(x[0], x[1], n), np.bincount(x[0], minlength=n)
    (sa, na), (sb, nb) = per_partita(a), per_partita(b)
    nome = "giocate virtuali, ombra - attuale: valore atteso"
    if not na.sum() or not nb.sum():
        return _riga(nome, [])
    w = np.random.default_rng(0).multinomial(n, np.full(n, 1 / n), size=giri)
    with np.errstate(invalid="ignore"):
        g = (w @ sa) / (w @ na) - (w @ sb) / (w @ nb)
    da, a_ = np.nanpercentile(g, [2.5, 97.5])
    return {"misura": nome, "n": n, "media": float(sa.sum() / na.sum() - sb.sum() / nb.sum()),
            "da": float(da), "a": float(a_)}


def abbina(ombra: pd.DataFrame, partite: pd.DataFrame) -> pd.DataFrame:
    """Previsioni con risultato e chiusura Betfair Exchange completa."""
    d = ombra.merge(partite, on=["lega", "casa", "trasferta"], how="inner")
    scarto = (pd.to_datetime(d["data"]) - pd.to_datetime(d["data_partita"])).abs()
    d = d[scarto <= TOLLERANZA]
    num = [*BFE, *CHIUSURA_OU, *QUOTE, "gol_casa", "gol_trasferta"]
    d[num] = d[num].apply(pd.to_numeric, errors="coerce")
    return d[(d[[*BFE, *CHIUSURA_OU]] > 1).all(axis=1) & d["gol_casa"].notna()].reset_index(drop=True)


def valuta(d: pd.DataFrame) -> list[dict]:
    c3 = fq.senza_margine(d[list(BFE)].values)
    co = fq.senza_margine(d[list(CHIUSURA_OU)].values)
    att, omb = _p(d, "att"), _p(d, "omb")
    for p in (att, omb):
        p[:, :3] /= p[:, :3].sum(1, keepdims=True)
    esito = np.select([d.gol_casa > d.gol_trasferta, d.gol_casa == d.gol_trasferta], [0, 1], 2)
    over = (d.gol_casa + d.gol_trasferta > 2.5).values
    out = [_riga("KL 1X2, ombra - attuale", _kl(c3, omb[:, :3]) - _kl(c3, att[:, :3])),
           _riga("KL Over 2.5, ombra - attuale", _kl(co, _bin(omb[:, 3])) - _kl(co, _bin(att[:, 3])))]
    i = np.arange(len(d))
    out.append(_riga("log-loss 1X2, ombra - attuale (informativa)",
                     np.log(att[i, esito]) - np.log(omb[i, esito])))
    q = d[list(QUOTE)].values.astype(float)
    chiusura, vinta = np.c_[c3, co], np.c_[esito[:, None] == np.arange(3), over, ~over]
    scelte = {}
    for nome, p in (("attuale", att), ("ombra", omb)):
        edge = np.c_[p, 1 - p[:, 3]] * q - 1
        r, s = np.where((edge >= EDGE_MIN) & (edge <= EDGE_MAX) & (q > 1.01))
        scelte[nome] = (r, q[r, s] * chiusura[r, s] - 1)
        out.append(_riga(f"giocate virtuali {nome}: valore atteso alla chiusura", q[r, s] * chiusura[r, s] - 1))
        out.append(_riga(f"giocate virtuali {nome}: rendimento (informativo)", q[r, s] * vinta[r, s] - 1))
    out.append(_differenza(scelte["ombra"], scelte["attuale"], len(d)))
    return out


def main() -> int:
    db = client()
    ombra = pd.DataFrame(db.select("ombra_previsioni", filtri={"versione": f"eq.{fq.VERSIONE}"}))
    if ombra.empty:
        print("nessuna previsione in ombra registrata")
        return 0
    partite = pd.DataFrame(db.select("partite", colonne=",".join(
        ["lega", "data", "casa", "trasferta", "gol_casa", "gol_trasferta", *BFE, *CHIUSURA_OU]),
        filtri={"stagione": "gte.2627", "gol_casa": "not.is.null"}))
    d = abbina(ombra, partite)
    print(f"{fq.VERSIONE}: {len(ombra)} previsioni, {len(d)} con risultato e chiusura")
    if len(d) < 2:
        return 0
    for r in valuta(d):
        print(f"  {r['misura']:55} n={r['n']:>4}  {r['media']:+.4f}  (IC95 {r['da']:+.4f} … {r['a']:+.4f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
