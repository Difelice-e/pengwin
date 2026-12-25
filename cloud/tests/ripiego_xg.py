"""
Verifica della fonte degli xG e del controllo strutturale, senza rete.

    python tests/ripiego_xg.py        # dalla cartella cloud/

Il database e' finto: quattro tabelle in memoria, con i filtri che usano
dataset.carica e freschezza.
"""
import contextlib
import io
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.report import dataset, freschezza  # noqa: E402

FUSO = ZoneInfo("Europe/Rome")
esiti = []


def check(nome, atteso, ottenuto):
    ok = atteso == ottenuto
    esiti.append(ok)
    print(f"{'OK  ' if ok else 'FAIL'} {nome}: atteso {atteso!r}, ottenuto {ottenuto!r}")


def roma(s):
    return datetime.fromisoformat(s).replace(tzinfo=FUSO)


class DB:
    def __init__(self, partite, xg, log, fixtures=()):
        self.t = {"partite": partite, "xg_partite": xg, "log_esecuzioni": log,
                  "fixtures": list(fixtures)}

    def select(self, tabella, colonne="*", filtri=None, ordina=None, limite=None):
        righe = list(self.t[tabella])
        for k, v in (filtri or {}).items():
            if v == "not.is.null":
                righe = [r for r in righe if r.get(k) is not None]
            elif v == "is.true":
                righe = [r for r in righe if r.get(k)]
            elif v.startswith("in.("):
                righe = [r for r in righe if r[k] in v[4:-1].split(",")]
            elif k == "and":                      # (campo.gte.X,campo.lt|lte.Y)
                for cond in v[1:-1].split(","):
                    campo, op, val = cond.split(".", 2)
                    prova = {"gte": lambda x: x >= val, "lt": lambda x: x < val,
                             "lte": lambda x: x <= val}[op]
                    righe = [r for r in righe if prova(str(r[campo]).replace(" ", "T"))]
            elif v.startswith("eq."):
                righe = [r for r in righe if str(r.get(k)) == v[3:]]
            else:
                raise AssertionError(f"filtro non previsto: {k}={v}")
        if ordina:
            campo, verso = ordina.split(".")
            righe.sort(key=lambda r: r[campo], reverse=verso == "desc")
        return righe[:limite] if limite else righe


def partita(lega, data, casa, trasf, gc, gt, fdc=None, fdt=None):
    return {"lega": lega, "data": data, "casa": casa, "trasferta": trasf,
            "gol_casa": gc, "gol_trasferta": gt, "xg_casa_fd": fdc, "xg_trasferta_fd": fdt}


def xg(lega, quando, casa, trasf, xc=None, xt=None, giocata=True):
    return {"lega_us": lega, "datetime": quando, "casa": casa, "trasferta": trasf,
            "xg_casa": xc, "xg_trasferta": xt, "disputata": giocata}


def fixture(lega, data, ora, casa, trasf):
    return {"lega": lega, "data": data, "ora": ora, "casa": casa, "trasferta": trasf}


def log(job, quando, esito="ok"):
    return {"job": job, "eseguito_il": roma(quando).astimezone(ZoneInfo("UTC")).isoformat(),
            "esito": esito}


def controlla(db, d, leghe, adesso):
    uscita = io.StringIO()
    with contextlib.redirect_stdout(uscita):
        motivi = freschezza.controlla(db, d, leghe, adesso=adesso)
    return motivi, uscita.getvalue()


def riga(d, casa, data):
    r = d[(d.HomeTeam == casa) & (d.MatchDate == pd.Timestamp(data))]
    return None if r.empty else r.iloc[0]


# Venerdi' 18/12/2026: Understat fermo dall'1/11, calendario Understat congelato.
ADESSO = roma("2026-12-18T19:00")
LOG = [log("ingest_understat", "2026-11-01T12:55"),
       log("ingest_understat", "2026-12-18T05:15", "parziale"),
       log("ingest_football_data", "2026-12-18T05:15")]
PARTITE = [
    partita("I1", "2024-04-25", "Udinese", "Roma", 1, 2),               # ripresa dopo 11 giorni
    partita("I1", "2026-01-25", "Atalanta", "Parma", 4, 0),
    partita("I1", "2026-10-31", "Inter", "Roma", 1, 1, 1.20, 0.90),
    partita("I1", "2026-10-30", "Lecce", "Como", 0, 0),                 # senza xG da nessuno
    partita("I1", "2026-11-02", "Atalanta", "Parma", 0, 3, 2.80, 0.36),
    partita("I1", "2026-12-12", "Cagliari", "Venezia", 1, 0, 1.10, 0.70),
    partita("I1", "2026-12-14", "Juventus", "Monza", 0, 1, 2.10, 0.40),
    partita("SP1", "2026-12-13", "Santander", "Real Madrid", 0, 3, 0.97, 3.36),
    partita("SP1", "2026-12-02", "Barcelona", "Ath Madrid", 2, 1, 1.90, 1.00),
]
XG = [
    xg("Serie_A", "2024-04-14 18:30:00", "Udinese", "Roma", 1.10, 1.40),
    xg("Serie_A", "2026-01-25 14:00:00", "Atalanta", "Parma Calcio 1913", 5.02, 1.87),
    xg("Serie_A", "2026-10-31 20:45:00", "Inter", "Roma", 1.31, 1.05),
    xg("Serie_A", "2026-10-30 18:30:00", "Lecce", "Como", giocata=False),
    xg("Serie_A", "2026-11-02 18:30:00", "Atalanta", "Parma Calcio 1913", giocata=False),
]
FIX = [
    fixture("I1", "2026-12-12", "14:00:00", "Cagliari", "Venezia"),
    fixture("I1", "2026-12-14", "19:45:00", "Juventus", "Monza"),
    fixture("SP1", "2026-12-13", "20:00:00", "Santander", "Real Madrid"),
    fixture("I1", "2026-12-18", "17:30:00", "Frosinone", "Lazio"),      # in corso: non attesa
]

# --- da dove vengono gli xG ------------------------------------------------------
db = DB(PARTITE, XG, LOG, FIX)
d = dataset.carica(db)
r = riga(d, "Inter", "2026-10-31")
check("Understat c'e': vale lui anche se football-data li ha", (1.31, 1.05, "us"),
      (r.xgh, r.xga, r.fonte_xg))
r = riga(d, "Atalanta", "2026-11-02")
check("Understat manca: football-data + correzione Serie A, non gli xG di gennaio",
      (2.98, 0.54, "fd"), (round(r.xgh, 2), round(r.xga, 2), r.fonte_xg))
r = riga(d, "Santander", "2026-12-13")
check("correzione della Liga", (1.11, 3.50, "fd"), (round(r.xgh, 2), round(r.xga, 2), r.fonte_xg))
check("Atalanta-Parma di gennaio: i suoi xG", 5.02, riga(d, "Atalanta", "2026-01-25").xgh)
check("partita ripresa 11 giorni dopo: resta agganciata", 1.10, riga(d, "Udinese", "2024-04-25").xgh)
check("nessuna delle due fonti: fuori dal modello", None, riga(d, "Lecce", "2026-10-30"))
check("partite da football-data", 5, int((d.fonte_xg == "fd").sum()))
check("colonne del frame", ["Div", "MatchDate", "HomeTeam", "AwayTeam", "FTHG", "FTAG",
                            "xgh", "xga", "fonte_xg"], list(d.columns))

tornato = XG[:-1] + [xg("Serie_A", "2026-11-02 18:30:00", "Atalanta", "Parma Calcio 1913", 3.01, 0.50)]
r = riga(dataset.carica(DB(PARTITE, tornato, LOG, FIX)), "Atalanta", "2026-11-02")
check("Understat torna: i suoi xG riprendono il posto da soli", (3.01, "us"), (r.xgh, r.fonte_xg))

# --- controllo: nessuna scadenza ---------------------------------------------------
motivi, uscita = controlla(db, d, ["I1", "SP1"], ADESSO)
check("18/12, Understat fermo da 47 giorni: si gioca", [], motivi)
check("la riga 'dati:' va nel log del turno", True, uscita.startswith("dati: xG Understat fino al "
      "31/10/2026 (3 partite), football-data corretti per 5 partite dal 02/11/2026 (I1 3, SP1 2)"))
mesi_dopo = [log("ingest_understat", "2026-11-01T12:55"), log("ingest_football_data", "2027-04-02T05:15")]
check("cinque mesi dopo: ancora nessun rifiuto", [],
      controlla(DB(PARTITE, XG, mesi_dopo, FIX), d, ["I1", "SP1"], roma("2027-04-02T19:00"))[0])

# --- football-data fermo: rifiuta ---------------------------------------------------
fermo = [log("ingest_football_data", "2026-12-17T12:00")]
check("football-data fermo da 31 ore: rifiuta", True,
      controlla(DB(PARTITE, XG, fermo, FIX), d, ["I1"], ADESSO)[0][0].startswith("ingest_football_data"))
check("football-data mai riuscito: rifiuta", 1,
      len(controlla(DB(PARTITE, XG, [], FIX), d, ["I1"], ADESSO)[0]))

# --- buchi nel calendario di football-data ------------------------------------------
buco1 = FIX + [fixture("I1", "2026-12-13", "14:00:00", "Lazio", "Roma")]
motivi, uscita = controlla(DB(PARTITE, XG, LOG, buco1), d, ["I1"], ADESSO)
check("una partita mancante: tollerata", ([], True), (motivi, "tollerata" in uscita))
buco2 = buco1 + [fixture("I1", "2026-12-13", "17:00:00", "Parma", "Fiorentina")]
motivi, _ = controlla(DB(PARTITE, XG, LOG, buco2), d, ["I1", "SP1"], ADESSO)
check("due partite mancanti: rifiuta, solo per quel campionato", (1, True),
      (len(motivi), motivi[0].startswith("I1: 2 partite")))
senza_xg = [{**p, "xg_casa_fd": None} if p["data"] in ("2026-12-12", "2026-12-14") else p for p in PARTITE]
db_senza = DB(senza_xg, XG, LOG, FIX)
check("due risultati senza xG da nessuna fonte: rifiuta", True,
      controlla(db_senza, dataset.carica(db_senza), ["I1"], ADESSO)[0][0].startswith("I1: 2 partite"))
vecchi = FIX + [fixture("I1", "2026-12-10", "20:00:00", "Lazio", "Roma"),
                fixture("I1", "2026-12-11", "14:00:00", "Como", "Lecce")]
check("oltre 7 giorni fa: fuori dalla finestra", [], controlla(DB(PARTITE, XG, LOG, vecchi), d, ["I1"], ADESSO)[0])

# --- orari di football-data in ora inglese ---------------------------------------------
notte = [fixture("I1", "2026-12-18", "11:30:00", "Lazio", "Roma"),
         fixture("I1", "2026-12-18", "11:30:00", "Como", "Lecce")]
check("iniziate alle 12:30 italiane: alle 20:29 non ancora attese", [],
      controlla(DB(PARTITE, XG, LOG, notte), d, ["I1"], roma("2026-12-18T20:29"))[0])
check("alle 20:31 attese", 1,
      len(controlla(DB(PARTITE, XG, LOG, notte), d, ["I1"], roma("2026-12-18T20:31"))[0]))
senza_ora = [{**f, "ora": None} for f in notte]
check("senza ora: attese solo dal giorno dopo", (0, 1),
      tuple(len(controlla(DB(PARTITE, XG, LOG, senza_ora), d, ["I1"], roma(q))[0])
            for q in ("2026-12-18T23:00", "2026-12-19T10:00")))

# --- calendario Understat: solo di riserva --------------------------------------------------
congelato = XG + [xg("Serie_A", "2026-12-13 14:00:00", "Napoli", "Milan", giocata=False),
                  xg("Serie_A", "2026-12-13 17:00:00", "Bologna", "Genoa", giocata=False)]
check("date Understat superate: ignorate se fixtures copre il campionato", [],
      controlla(DB(PARTITE, congelato, LOG, FIX), d, ["I1"], ADESSO)[0])
check("campionato assente da fixtures: vale il calendario Understat", True,
      controlla(DB(PARTITE, congelato, LOG, []), d, ["I1"], ADESSO)[0][0].startswith("I1: 2 partite"))

print(f"\n{sum(esiti)}/{len(esiti)} verifiche superate")
sys.exit(0 if all(esiti) else 1)
