"""Prove del modello in ombra: python tests/ombra.py (dati finti, nessuna rete)."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.model import forza_quote as fq                  # noqa: E402
from src.model.dixon_coles_xg import markets, score_matrix  # noqa: E402
from src.report import ombra, ombra_valuta               # noqa: E402

esiti = []


def check(nome, atteso, ottenuto):
    ok = atteso == ottenuto
    esiti.append(ok)
    print(f"{'OK  ' if ok else 'FAIL'} {nome}: atteso {atteso!r}, ottenuto {ottenuto!r}")


# --- matematica
par = {"attack": np.array([.2, -.1]), "defense": np.array([-.1, .1]), "home_adv": .25, "rho": fq.RHO}
mk = markets(score_matrix(par, 0, 1))
q = fq.probabilita(np.exp(.2 + .1 + .25), np.exp(-.1 - .1))[0]
check("stesse probabilita' del modello attuale", True,
      np.allclose(q, [mk["H"], mk["D"], mk["A"], mk["O2.5"]], atol=1e-4))
p = fq.senza_margine([[2.0, 3.5, 4.0]])
check("margine tolto, somma 1", 1.0, round(float(p.sum()), 9))
check("lo sfavorito perde piu' margine", True, bool(p[0, 2] * 4.0 < p[0, 0] * 2.0))
vero = fq.probabilita([1.8], [0.9], -.05)
check("gol impliciti: ritrova quelli di partenza", True,
      np.allclose(fq.gol_impliciti(vero[:, :3], vero[:, 3]), [[1.8, 0.9]], atol=1e-3))
check("stagione a dicembre", "2627", fq.stagione(pd.Timestamp("2026-12-25")))
check("stagione a maggio", "2627", fq.stagione(pd.Timestamp("2027-05-10")))

pr, media = fq.previsione((1.6, 1.1), (1.8, 0.9), (1.7, 1.0))
check("media geometrica 20/80", [1.758, 0.937], [round(x, 3) for x in media])
check("Over dalla media, senza ricalibrazione", True, bool(np.isclose(pr[3], fq.probabilita(*media)[0][3])))
check("1X2 somma 1 e resta vicino alla media", True, bool(
    abs(pr[:3].sum() - 1) < 1e-9 and np.abs(pr[:3] - fq.probabilita(*media)[0][:3]).max() < .06))

# --- campionato finto: 12 squadre, forza decrescente
rng = np.random.default_rng(1)
sq = [f"S{i:02d}" for i in range(12)]
righe, giorno = [], pd.Timestamp("2025-08-10")
for giro in range(3):
    coppie = [(h, a) for h in range(12) for a in range(12) if h != a]
    rng.shuffle(coppie)
    for k, (h, a) in enumerate(coppie):
        lam, mu = np.exp(.3 + .06 * (a - h) + .1), np.exp(.3 + .06 * (h - a) - .1)
        pr = fq.probabilita([lam], [mu])[0]
        gh, ga = rng.poisson(lam), rng.poisson(mu)
        d = giorno + pd.Timedelta(days=int(giro * 160 + k))
        righe.append({"Div": "E0", "MatchDate": d, "HomeTeam": sq[h], "AwayTeam": sq[a],
                      "FTHG": gh, "FTAG": ga, "xgh": lam, "xga": mu, "fonte_xg": "us",
                      "stagione": fq.stagione(d), "q": .97 / np.r_[pr, 1 - pr[3]]})
D = pd.DataFrame(righe)
partite = pd.DataFrame({"lega": D.Div, "stagione": D.stagione, "data": D.MatchDate.dt.date.astype(str),
                        "casa": D.HomeTeam, "trasferta": D.AwayTeam,
                        "q_ps_1": None, "q_ps_x": None, "q_ps_2": None})
for i, c in enumerate(("q_bfe_1", "q_bfe_x", "q_bfe_2", "q_avg_over25", "q_avg_under25")):
    partite[c] = [x[i] for x in D.q]
for c in ("q_avg_1", "q_avg_x", "q_avg_2"):
    partite[c] = 9.0
base = D.drop(columns=["q", "stagione"])
F = ombra.aggiungi_quote(base, partite)
check("ogni partita trova le sue quote", len(D), int(F.mh.notna().sum()))
scarto = (F.mh / F.xgh - 1).abs()       # Shin e margine proporzionale non coincidono sugli estremi
print(f"     scarto gol impliciti/veri: mediano {scarto.median():.3f}, massimo {scarto.max():.3f}")
check("usa Betfair, non la media a 9,0", True, bool(scarto.median() < .02 and scarto.max() < .15))

asof = pd.Timestamp("2026-10-20")
prog = [{"lega": "E0", "data": "2026-10-21", "casa": "S00", "trasferta": "S11",
         "inizio": datetime(2026, 10, 21, 15, tzinfo=timezone.utc), "q_ap_max_1": 1.5},
        {"lega": "E0", "data": "2026-10-21", "casa": "S00", "trasferta": "NUOVA",
         "inizio": datetime(2026, 10, 21, 15, tzinfo=timezone.utc)}]
r, s = ombra.prevedi(F, prog, asof)
check("una prevista, la neopromossa senza storico saltata", (1, 1), (len(r), len(s)))
r0 = r[0]
check("1X2 dell'ombra somma 1", True, abs(r0["omb_1"] + r0["omb_x"] + r0["omb_2"] - 1) < 1e-5)
atteso = fq.probabilita(np.exp(.3 + .66 + .1), np.exp(.3 - .66 - .1))[0][0]
check("ritrova la forza vera entro 5 punti", True, bool(abs(r0["omb_1"] - atteso) < .05))

# --- nessuna informazione dal futuro
G = F.copy()
dopo = G.MatchDate >= asof
check("ci sono partite dal giorno del turno in poi", True, bool(dopo.any()))
G.loc[dopo, ["bh", "ba", "mh", "ma", "xgh", "xga", "FTHG", "FTAG"]] = 9
check("cambiare il futuro non cambia la previsione", True, r == ombra.prevedi(G, prog, asof)[0])

# --- finestra: mai partite iniziate o imminenti, mai senza orario
ora = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
fx = [{"lega": "E0", "data": "2026-12-26", "ora": o, "casa": o or "senza", "trasferta": "B"}
      for o in ("11:00:00", "12:10:00", "12:30:00", None)]
fx += [{"lega": "E0", "data": "2027-01-09", "ora": "15:00:00", "casa": "lontana", "trasferta": "B"},
       {"lega": "E1", "data": "2026-12-26", "ora": "15:00:00", "casa": "serie B", "trasferta": "B"}]
check("finestra", ["12:30:00"], [x["casa"] for x in ombra.in_programma(fx, ora)])

# --- valutazione
n = 60
c = np.tile(fq.probabilita([1.6], [1.1])[0], (n, 1))
v = pd.DataFrame({"lega": "E0", "data": "2026-12-26", "casa": [f"A{i}" for i in range(n)], "trasferta": "B",
                  "gol_casa": 2, "gol_trasferta": 1, "q_bfe_1": 1 / c[:, 0], "q_bfe_x": 1 / c[:, 1],
                  "q_bfe_2": 1 / c[:, 2], "q_avg_over25": 1 / c[:, 3], "q_avg_under25": 1 / (1 - c[:, 3])})
o = pd.DataFrame({"lega": "E0", "data_partita": "2026-12-26", "casa": v.casa, "trasferta": "B"})
for i, k in enumerate(("1", "x", "2", "over25")):
    o["omb_" + k] = c[:, i]
att = fq.probabilita(1.9 + rng.normal(0, .05, n), np.full(n, 1.0))
for i, k in enumerate(("1", "x", "2", "over25")):
    o["att_" + k] = att[:, i]
for i, k in enumerate(ombra.QUOTE):
    o[k] = .98 / np.c_[c, 1 - c[:, 3]][:, i]
o.loc[0, "data_partita"] = "2026-12-10"
ab = ombra_valuta.abbina(o, v)
check("una previsione di un'altra data non si abbina", n - 1, len(ab))
R = {x["misura"]: x for x in ombra_valuta.valuta(ab)}
check("chi coincide con la chiusura e' piu' vicino", True, R["KL 1X2, ombra - attuale"]["a"] < 0)
check("chi coincide con la chiusura non gioca", 0,
      R["giocate virtuali ombra: valore atteso alla chiusura"]["n"])
check("le giocate dell'altro valgono -2%", -0.02,
      round(R["giocate virtuali attuale: valore atteso alla chiusura"]["media"], 4))
check("nessun confronto se uno dei due non gioca", 0,
      R["giocate virtuali, ombra - attuale: valore atteso"]["n"])
z = ombra_valuta._differenza((np.array([0, 1, 1]), np.array([.02, .02, .02])),
                             (np.array([0, 2]), np.array([-.01, -.01])), 3)
check("differenza fra le scelte", 0.03, round(z["media"], 6))

print(f"\n{sum(esiti)}/{len(esiti)}")
raise SystemExit(0 if all(esiti) else 1)
