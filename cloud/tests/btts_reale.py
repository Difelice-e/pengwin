"""
Verifica del Goal/No Goal con soldi veri: senza rete, credenziali o denaro.

    python tests/btts_reale.py        # dalla cartella cloud/
"""
import builtins
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.reale import api, automatico, btts_reale, carta_btts, contabilizza, quote, turno  # noqa: E402
from src.report import freschezza  # noqa: E402

esiti = []


def check(nome, atteso, ottenuto):
    ok = atteso == ottenuto
    esiti.append(ok)
    print(f"{'OK  ' if ok else 'FAIL'} {nome}: atteso {atteso!r}, ottenuto {ottenuto!r}")


ADESSO = datetime.now(timezone.utc)
INIZIO = (ADESSO + timedelta(hours=1)).isoformat()


def mercato(n, casa, trasf, q_si, q_no, comp="81"):
    m = f"1.{n}"
    cat = {"marketId": m, "marketName": "Both teams to Score?", "marketStartTime": INIZIO,
           "event": {"name": f"{casa} v {trasf}"}, "competition": {"id": comp},
           "runners": [{"selectionId": 30246, "runnerName": "Yes"},
                       {"selectionId": 30247, "runnerName": "No"}]}
    libro = {"marketId": m, "status": "OPEN", "inplay": False, "runners": [
        {"selectionId": i, "status": "ACTIVE", "ex": {"availableToBack": [{"price": q, "size": 50}]}}
        for i, q in ((30246, q_si), (30247, q_no))]}
    return cat, libro


# p(Goal) = 0,55. A 1,95 netta 1,907: edge +4,9%; No Goal a 2,00: sotto zero.
MERCATI = [mercato(1, "Inter", "Parma", 1.95, 2.00), mercato(2, "Roma", "Lazio", 1.92, 2.00),
           mercato(3, "Bayern Munich", "Dortmund", 1.95, 2.00, comp="59")]
CAT = [c for c, _ in MERCATI]
BOOK = {b["marketId"]: b for _, b in MERCATI}


class DB:
    """Tabelle finte; `btts` None = sql/btts_reale.sql non ancora lanciato."""

    def __init__(self, attivo=True, btts=True, prereg=True, righe=()):
        self.attivo, self.btts, self.prereg = attivo, btts, prereg
        self.righe = {r["id"]: dict(r) for r in righe}
        self.scritte, self.logs = [], []

    def select(self, tabella, colonne="*", filtri=None, ordina=None, limite=None):
        if tabella == "config_reale":
            if "btts_attivo" in colonne:
                if self.btts is None:
                    raise RuntimeError("42703 column does not exist")
                return [{"btts_attivo": self.btts}]
            return [{"attivo": self.attivo}]
        if tabella == "preregistrazioni":
            return [{"chiave": "x"}] if self.prereg else []
        if tabella == "giocate_reali_btts":
            if self.btts is None:
                raise RuntimeError("PGRST205 tabella assente")
            righe = list(self.righe.values())
            if "turno" in (filtri or {}):
                righe = [r for r in righe if r["turno"] == filtri["turno"][3:]]
            return [dict(r) for r in righe]
        if tabella in ("giocate_reali", "carta_btts"):
            return []
        if tabella == "saldi_reali":
            return [{"il": ADESSO.isoformat(), "totale": 400, "disponibile": 400, "esposizione": 0}]
        raise AssertionError(tabella)

    def insert(self, tabella, righe, ritorna=False):
        self.scritte.append(tabella)
        if tabella != "giocate_reali_btts":
            return len(righe)
        out = [dict(r, id=len(self.righe) + i) for i, r in enumerate(righe, 1)]
        self.righe.update({r["id"]: r for r in out})
        return out if ritorna else len(out)

    def update(self, tabella, filtro, valori):
        self.scritte.append(tabella)
        self.righe[int(filtro["id"][3:])].update(valori)

    def log(self, *a):
        self.logs.append(a)


ORDINI, LOGIN = [], []


def rpc(s, metodo, params):
    if metodo == "listCurrentOrders":
        return {"currentOrders": [
            {"betId": "B1", "sizeMatched": 2.0, "averagePriceMatched": 1.95}]
            if "betIds" in params else []}
    if metodo == "placeOrders":
        ORDINI.extend(params["instructions"])
        return {"status": "SUCCESS", "instructionReports": [
            {"status": "SUCCESS", "betId": f"B{len(ORDINI)}", "instruction": i,
             "sizeMatched": 2.0, "averagePriceMatched": i["limitOrder"]["price"],
             "placedDate": INIZIO} for i in params["instructions"]]}
    if metodo == "listClearedOrders":
        if params.get("groupBy") == "MARKET":
            return {"clearedOrders": [{"marketId": "1.1", "commission": 0.09}]}
        if params["betStatus"] == "SETTLED":
            return {"clearedOrders": [{"betId": "B1", "betOutcome": "WON", "profit": 1.90,
                                       "sizeSettled": 2.0, "priceMatched": 1.95}]}
        return {"clearedOrders": []}
    raise AssertionError(metodo)


def prepara(db, saldo=400.0, motivi=()):
    ORDINI.clear()
    LOGIN.clear()
    os.environ["SUPABASE_KEY"] = "sb_secret_finta"
    for m in (btts_reale, quote, contabilizza, automatico):
        m.client = lambda: db
    api.carica_env = lambda *a: None
    api.sessione = lambda: LOGIN.append(1) or object()
    api.saldo = lambda s: {"disponibile": saldo, "esposizione": 0.0, "totale": saldo}
    api.rpc = rpc
    api.libri = lambda s, ids: {i: BOOK[i] for i in ids}
    api.catalogo = lambda s, da, a, tipi=None, leghe=None: CAT
    api.LogOrdini = lambda db, t: type("L", (), {"file": "/dev/null",
                                                 "scrivi": lambda self, *a: None})()
    btts_reale.carica = lambda db: pd.DataFrame()
    btts_reale.build_models = lambda f, oggi: {}
    turno.probabilita_dal_modello = lambda models: (lambda lega, c, t: {"BTTS": 0.55})
    freschezza.controlla = lambda db, d, leghe, adesso=None: list(motivi)
    return db


def mai_chiedere(*a):
    raise AssertionError("input() chiamato in modalita' automatica")


builtins.input = mai_chiedere

# --- cancelli: fermo, senza login e senza ordini ---------------------------------
for nome, db, atteso in [
        ("interruttore generale spento", DB(attivo=False), 5),
        ("Goal/No Goal spento da solo", DB(btts=False), 5),
        ("SQL non ancora lanciato", DB(btts=None), 5),
        ("manca la pre-registrazione", DB(prereg=False), 2)]:
    prepara(db)
    check(nome, (atteso, [], [], []), (btts_reale.main(["--auto"]), LOGIN, ORDINI, db.scritte))
db = prepara(DB(), motivi=["I1: 3 partite mancanti"])
check("dati con buchi: rifiuto", (2, [], []), (btts_reale.main(["--auto"]), ORDINI, db.scritte))
db = prepara(DB(btts=None))
check("anteprima prima dell'SQL: funziona e non scrive", (0, [], []),
      (btts_reale.main([]), ORDINI, db.scritte))

# --- turno --------------------------------------------------------------------------
db = prepara(DB())
check("turno automatico: uscita 0", 0, btts_reale.main(["--auto"]))
check("due ordini da 2 EUR, LIMIT/LAPSE alla quota letta",
      [(2.0, 1.95, "LAPSE"), (2.0, 1.92, "LAPSE")],
      [(o["limitOrder"]["size"], o["limitOrder"]["price"], o["limitOrder"]["persistenceType"])
       for o in ORDINI])
check("solo Premier e Serie A", {"I1"}, {r["lega"] for r in db.righe.values()})
check("registrate come BTTS / gg", {("BTTS", "gg", "abbinata")},
      {(r["mercato"], r["selezione"], r["stato"]) for r in db.righe.values()})
check("scritto solo il registro separato", {"giocate_reali_btts"}, set(db.scritte))
check("riferimento distinto dal braccio principale", ("gg26W41-07", "pg26W41-07"),
      (btts_reale.rif_ordine("2026-W41", 7), turno.rif_ordine("2026-W41", 7)))
check("rilancio nello stesso turno: rifiuto", (2, 2),
      (btts_reale.main(["--auto"]), len(ORDINI)))

db = prepara(DB(), saldo=100.0)
btts_reale.main(["--auto"])
check("5% di 100 EUR: due giocate al massimo", 2, len(ORDINI))
db = prepara(DB(), saldo=60.0)
check("saldo 60: una sola possibile, ma oltre il 2% per giocata -> rifiuto", (2, []),
      (btts_reale.main(["--auto"]), ORDINI))
cand, _ = carta_btts.candidati_btts(CAT, BOOK, lambda *a: {"BTTS": 0.55}, ADESSO,
                                    leghe=("E0", "I1"))
check("con poco spazio resta l'edge piu' alto", ["Inter"],
      [x["casa"] for x in btts_reale.scegli(cand, 40.0)])
check("controllo fisso: 2,50 EUR bloccati", True, "puntata diversa da 2 EUR" in
      btts_reale.controlla_btts([dict(btts_reale.scegli(cand, 400.0)[0], stake=2.5)], 400.0))

# --- chiusura e contabilizzazione ---------------------------------------------------
riga = {"id": 1, "turno": "t", "stato": "abbinata", "esito": None, "bet_id": "B1",
        "market_id": "1.1", "selection_id": 30246, "stake_richiesto": 2.0,
        "quota_abbinata": 1.95, "casa": "Inter", "trasferta": "Parma", "mercato": "BTTS",
        "selezione": "gg", "customer_order_ref": "gg26W41-01"}
db = prepara(DB(righe=[dict(riga, inizio=(ADESSO + timedelta(minutes=8)).isoformat())]))
BOOK["1.1"]["runners"][0]["ex"]["availableToBack"][0]["price"] = 1.90
quote.chiusura(db, api.sessione, ADESSO)
check("chiusura: quota e CLV nel registro separato", (1.90, round(1.95 / 1.90 - 1, 6)),
      (db.righe[1].get("quota_chiusura_it"), db.righe[1].get("clv")))
db = prepara(DB(righe=[dict(riga, inizio=(ADESSO - timedelta(hours=3)).isoformat())]))
contabilizza.main([])
check("esito da Betfair: vinta, commissione, netto", ("vinta", "chiusa", 0.09, 1.81),
      tuple(db.righe[1].get(k) for k in ("esito", "stato", "commissione", "profitto_netto")))
db = prepara(DB(btts=None))
check("timer prima dell'SQL: nessun errore, nessun login", (0, 0, []),
      (quote.chiusura(db, api.sessione, ADESSO), contabilizza.main([]), LOGIN))

# --- ordine dei passi nel turno automatico --------------------------------------------
for codice, atteso in ((0, ["reale", "btts", "carta"]), (2, ["reale", "carta"]),
                       (4, ["reale", "carta"]), (5, ["reale", "carta"])):
    db, passi = prepara(DB()), []
    turno.main = lambda argv, c=codice: passi.append("reale") or c
    btts_reale.main = lambda argv: passi.append("btts") or 0
    carta_btts.main = lambda argv: passi.append("carta") or 0
    automatico.main([])
    check(f"turno principale uscita {codice}", atteso, passi)

print(f"\n{sum(esiti)}/{len(esiti)} verifiche superate")
sys.exit(0 if all(esiti) else 1)
