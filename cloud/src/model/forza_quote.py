"""Modello in ombra: forza delle squadre dagli xG E dalle quote delle partite passate.

Tre stime delle forze (attacco, difesa, campo), tutte solo su partite gia' giocate:
- XG:           lo stesso obiettivo 35% gol + 65% xG del modello attuale, ma le
                stagioni precedenti pesano 0,6;
- QUOTE_BREVI:  al posto dei gol, i gol attesi impliciti nelle quote di CHIUSURA,
                con memoria corta (si dimezza in circa 46 giorni);
- QUOTE_LUNGHE: come sopra, con memoria di circa 6 mesi.
La quota della partita da prevedere non entra mai nel calcolo.

`unisci` fa la media geometrica dei gol attesi: 20% XG, 80% QUOTE_BREVI.
- Over/Under 2.5: direttamente da quella media.
- 1X2: regressione logistica multinomiale (COEF) su media, XG e QUOTE_LUNGHE.
  Senza questa ricalibrazione il modello prevede meglio, ma sceglie le giocate
  male quanto quello attuale.

COEF e' stimata su 17.913 partite, 2016/17-21/12/2026, e poi congelata, come ogni
altro parametro: cambiarne uno richiede una nuova VERSIONE.
Misure fuori campione e limiti: note di progetto 32 e 33.
"""
from __future__ import annotations

import numpy as np
from scipy.special import gammaln

VERSIONE = "ombra-xg-quote_v1"
PESO_XG = 0.2
RHO = -0.03
LOOKBACK = 1095
MIN_PARTITE_LEGA = 150
XG = {"xi": 0.0018, "stagioni_prec": 0.6, "shrink": 0.5}
QUOTE_BREVI = {"xi": 0.015, "stagioni_prec": 1.0, "shrink": 0.1}
QUOTE_LUNGHE = {"xi": 0.004, "stagioni_prec": 1.0, "shrink": 0.1}
# Righe: 1, X, 2. Colonne: costante, poi log(1/X) e log(2/X) di media, XG, QUOTE_LUNGHE.
COEF = np.array([
    [0.01574, 0.85259, -0.80293, 0.04171, 0.07419, -0.25277, 0.28080],
    [0.04564, -0.12092, -0.31717, 0.04217, 0.09834, -0.26043, -0.14108],
    [-0.06138, -0.73167, 1.12010, -0.08387, -0.17253, 0.51321, -0.13973]])

_K = np.arange(11)
_LG = gammaln(_K + 1)


def probabilita(lam, mu, rho=RHO) -> np.ndarray:
    """Colonne: 1, X, 2, Over 2.5. Poisson con la correzione Dixon-Coles."""
    lam = np.clip(np.atleast_1d(np.asarray(lam, float)), .05, 8)
    mu = np.clip(np.atleast_1d(np.asarray(mu, float)), .05, 8)
    p = np.exp(_K * np.log(lam)[:, None] - lam[:, None] - _LG)
    q = np.exp(_K * np.log(mu)[:, None] - mu[:, None] - _LG)
    m = p[:, :, None] * q[:, None, :]
    m[:, 0, 0] *= 1 - lam * mu * rho
    m[:, 0, 1] *= 1 + lam * rho
    m[:, 1, 0] *= 1 + mu * rho
    m[:, 1, 1] *= 1 - rho
    m /= m.sum((1, 2), keepdims=True)
    diff, tot = _K[:, None] - _K[None], _K[:, None] + _K[None]
    return np.c_[m[:, diff > 0].sum(1), m[:, diff == 0].sum(1),
                 m[:, diff < 0].sum(1), m[:, tot > 2].sum(1)]


def senza_margine(quote) -> np.ndarray:
    """Probabilita' implicite, margine tolto col metodo di Shin."""
    pi = 1 / np.asarray(quote, float)
    b = pi.sum(1, keepdims=True)
    lo, hi = np.zeros((len(pi), 1)), np.full((len(pi), 1), .4)

    def f(z):
        return (np.sqrt(z * z + 4 * (1 - z) * pi * pi / b) - z) / (2 * (1 - z))
    for _ in range(40):
        z = (lo + hi) / 2
        s = f(z).sum(1, keepdims=True)
        lo, hi = np.where(s > 1, z, lo), np.where(s > 1, hi, z)
    p = f((lo + hi) / 2)
    return p / p.sum(1, keepdims=True)


def gol_impliciti(p1x2, over) -> np.ndarray:
    """Gol attesi (casa, trasferta) che riproducono al meglio 1X2 e Over 2.5."""
    t = np.c_[p1x2, over]
    x = np.log(np.c_[np.full(len(t), 1.5), np.full(len(t), 1.2)])

    def f(x):
        return probabilita(np.exp(x[:, 0]), np.exp(x[:, 1]), -.05) - t
    for _ in range(25):
        r, e = f(x), 1e-4
        j = np.stack([(f(x + np.array([e, 0])) - r) / e, (f(x + np.array([0, e])) - r) / e], 2)
        a = np.einsum("nki,nkj->nij", j, j) + 1e-6 * np.eye(2)
        g = np.einsum("nki,nk->ni", j, r)
        x = np.clip(x - np.clip(np.linalg.solve(a, g[..., None])[..., 0], -.5, .5), -2.5, 2)
    return np.exp(x)


def stima(hi, ai, yh, ya, w, n, shrink) -> np.ndarray:
    """Attacco (n), difesa (n), costante, fattore campo. Poisson pesata, Newton."""
    k, r = len(hi), np.arange(len(hi))
    x = np.zeros((2 * k, 2 * n + 2))
    x[r, hi] = x[r, n + ai] = x[r, 2 * n] = x[r, 2 * n + 1] = 1
    x[k + r, ai] = x[k + r, n + hi] = x[k + r, 2 * n] = 1
    y, ww = np.r_[yh, ya], np.r_[w, w]
    pen = np.r_[np.full(2 * n, shrink), 1e-6, 1e-6]
    b = np.zeros(2 * n + 2)
    b[2 * n] = np.log(max(np.average(y, weights=ww), 1e-3))
    for _ in range(30):
        m = np.exp(np.clip(x @ b, -4, 5))
        g = x.T @ (ww * (y - m)) - pen * b
        h = (x * (ww * m)[:, None]).T @ x
        h[np.diag_indices(2 * n + 2)] += pen + 1e-9
        passo = np.linalg.solve(h, g)
        b += np.clip(passo, -1, 1)
        if np.abs(passo).max() < 1e-6:
            break
    return b


class Forze:
    """Forze di un campionato a una data, su una coppia di colonne obiettivo."""

    def __init__(self, dl, asof, casa, trasf, par):
        eta = (asof - dl["MatchDate"]).dt.days
        tr = dl[(eta > 0) & (eta <= LOOKBACK) & dl[casa].notna() & dl[trasf].notna()]
        self.n_partite = len(tr)
        self.ix, self.conta = {}, {}
        if len(tr) < MIN_PARTITE_LEGA:
            return
        squadre = sorted(set(tr["HomeTeam"]) | set(tr["AwayTeam"]))
        self.ix = {t: i for i, t in enumerate(squadre)}
        hi, ai = tr["HomeTeam"].map(self.ix).values, tr["AwayTeam"].map(self.ix).values
        peso = np.exp(-par["xi"] * (asof - tr["MatchDate"]).dt.days.values)
        peso = peso * np.where(tr["stagione"].astype(str) < stagione(asof),
                               par["stagioni_prec"], 1.0)
        self.b = stima(hi, ai, tr[casa].values.astype(float), tr[trasf].values.astype(float),
                       peso, len(squadre), par["shrink"])
        c = np.bincount(np.r_[hi, ai], minlength=len(squadre))
        self.conta = {t: int(c[i]) for t, i in self.ix.items()}

    def gol(self, casa, trasf, minimo):
        if min(self.conta.get(casa, 0), self.conta.get(trasf, 0)) < minimo:
            return None
        b, n, i, j = self.b, len(self.ix), self.ix[casa], self.ix[trasf]
        return (float(np.exp(b[i] + b[n + j] + b[2 * n] + b[2 * n + 1])),
                float(np.exp(b[j] + b[n + i] + b[2 * n])))


def stagione(asof) -> str:
    """Codice football-data della stagione in corso: '2627' da luglio 2026."""
    a = asof.year if asof.month >= 7 else asof.year - 1
    return f"{a % 100:02d}{(a + 1) % 100:02d}"


def unisci(xg, quote):
    """Media geometrica pesata dei gol attesi delle due stime."""
    return tuple(float(np.exp(PESO_XG * np.log(a) + (1 - PESO_XG) * np.log(b)))
                 for a, b in zip(xg, quote))


def previsione(xg, brevi, lunghe) -> tuple[np.ndarray, tuple[float, float]]:
    """(probabilita' di 1, X, 2, Over 2.5) e gol attesi della media."""
    media = unisci(xg, brevi)
    p = [probabilita(*g)[0] for g in (media, xg, lunghe)]
    x = np.r_[1.0, np.ravel([[np.log(q[0] / q[1]), np.log(q[2] / q[1])] for q in p])]
    z = COEF @ x
    e = np.exp(z - z.max())
    return np.r_[e / e.sum(), p[0][3]], media
