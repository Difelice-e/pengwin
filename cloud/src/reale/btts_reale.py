"""
Goal/No Goal (BTTS) con SOLDI VERI su betfair.it: puntata fissa minima e
conteggio separato dal braccio reale principale.

    python -m src.reale.btts_reale               # anteprima: non scrive, nessun ordine
    python -m src.reale.btts_reale --auto        # turno automatico, dopo quello principale
    python -m src.reale.btts_reale --riprendi    # completa un invio interrotto, chiede GIOCA

Voluto dall'utente il 25/12/2026, con l'esperimento su carta ancora sotto il
suo criterio (131 giocate, CLV -0,70%). Regole in
`preregistrazioni.braccio_reale_btts` (sql/btts_reale.sql):
  - stessi campionati del braccio reale (Premier e Serie A);
  - stessa selezione dell'esperimento su carta (candidati_btts + seleziona sul
    bankroll virtuale di 400 EUR), cosi' le due serie si confrontano;
  - puntata sempre di 2 EUR, il minimo di betfair.it, qualunque sia l'edge;
  - al massimo il 5% del saldo per turno: oltre, restano gli edge piu' alti.

Registro a parte (`giocate_reali_btts`): la prova delle 200 giocate conta
`giocate_reali`, dove queste non compaiono mai.

Gioca solo se sono accesi tutti e due gli interruttori di `config_reale`:
`attivo` (quello della pagina privata) e `btts_attivo` (solo questo mercato).
Finche' sql/btts_reale.sql non e' stato lanciato, `btts_attivo` non esiste e
il programma resta fermo.

L'invio e' quello del turno principale (`turno.piazza`): decisione scritta
prima dell'ordine, LIMIT alla quota letta, LAPSE, nessun doppio invio.

Codici di uscita: gli stessi di turno.py.
"""
from __future__ import annotations

import argparse
import os
import signal
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.db.client import client                                   # noqa: E402
from src.ingest.betfair import STAKE_MIN, LocazioneVietata          # noqa: E402
from src.reale import api, turno as principale                      # noqa: E402
from src.reale.carta_btts import BANKROLL_VIRTUALE, candidati_btts  # noqa: E402
from src.reale.selezione import (CAMPIONATI, MARGINE_INIZIO, controlla,  # noqa: E402
                                 seleziona, togli_gia_giocate)
from src.report import freschezza                                   # noqa: E402
from src.report.dataset import carica                               # noqa: E402
from src.report.predict import VERSIONE, build_models               # noqa: E402

FUSO = principale.FUSO
TABELLA = "giocate_reali_btts"
PREREGISTRAZIONE = "braccio_reale_btts"
PUNTATA = STAKE_MIN           # 2 EUR
ESPOSIZIONE_BTTS = 0.05       # frazione del saldo per turno


def interruttore(db) -> tuple[bool, str]:
    """(acceso, motivo): servono sia quello generale sia quello del Goal/No Goal."""
    acceso, motivo = principale.interruttore(db)
    if not acceso:
        return False, motivo
    try:
        r = db.select("config_reale", colonne="btts_attivo", filtri={"id": "eq.1"})
    except Exception as e:                                   # noqa: BLE001
        return False, f"btts_attivo non leggibile ({str(e)[:80]}): sql/btts_reale.sql lanciato?"
    if not r or not r[0].get("btts_attivo"):
        return False, "Goal/No Goal reale spento (config_reale.btts_attivo)"
    return True, "acceso"


def rif_ordine(turno: str, i: int) -> str:
    """customerOrderRef: 'gg' al posto di 'pg', cosi' non coincide mai con
    quello del braccio principale dello stesso turno."""
    return "gg" + principale.rif_ordine(turno, i)[2:]


def scegli(cand: list[dict], saldo: float) -> list[dict]:
    """Le giocate che farebbe la carta, a puntata fissa, entro il 5% del saldo."""
    scelte = seleziona(cand, BANKROLL_VIRTUALE)              # edge decrescente
    quante = int(ESPOSIZIONE_BTTS * saldo / PUNTATA + 1e-9)
    return [dict(x, stake=PUNTATA) for x in scelte[:max(0, quante)]]


def controlla_btts(scelte: list[dict], saldo: float) -> list[str]:
    problemi = controlla(scelte, saldo)
    if any(x["stake"] != 2.0 for x in scelte):
        problemi.append("puntata diversa da 2 EUR")
    if sum(x["stake"] for x in scelte) > ESPOSIZIONE_BTTS * saldo + 1e-9:
        problemi.append("esposizione Goal/No Goal oltre il 5% del saldo")
    if any(x["mercato"] != "BTTS" or x["lega"] not in CAMPIONATI for x in scelte):
        problemi.append("mercato o campionato fuori dalle regole")
    return problemi


def invia(s, db, righe: list[dict], turno: str) -> int:
    log = api.LogOrdini(db, f"{turno}-btts")
    conti = principale.piazza(s, db, log, righe, turno, tabella=TABELLA)
    print(f"\ninviate {conti['inviate']}, gia' presenti {conti['gia_presenti']}, "
          f"respinte {conti['respinte']}, incerte {conti['incerte']}, "
          f"annullate {conti['annullate']} — abbinati subito {conti['abbinato']:.2f} EUR")
    print(f"log locale: {log.file}")
    if conti["respinte"] or conti["incerte"]:
        print(f"[!] ci sono giocate respinte o incerte: controllare {TABELLA} e betfair.it")
        return 4
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Goal/No Goal con soldi veri (betfair.it)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--auto", action="store_true", help="turno automatico: gioca senza conferma")
    g.add_argument("--riprendi", action="store_true",
                   help="invia le giocate del turno rimaste da_piazzare o incerte")
    a = ap.parse_args(argv)
    gioca = a.auto or a.riprendi

    api.carica_env()
    if gioca and os.environ.get("SUPABASE_KEY", "").startswith("sb_publishable_"):
        print("[!] RIFIUTATO: per giocare serve la secret key di Supabase, non la publishable.")
        return 2
    db = client()
    acceso, motivo = interruttore(db)
    if gioca and not acceso:
        print(f"[!] FERMO: {motivo}. Nessuna giocata Goal/No Goal.")
        return 5
    if gioca and not db.select("preregistrazioni", colonne="chiave",
                               filtri={"chiave": f"eq.{PREREGISTRAZIONE}"}):
        print(f"[!] RIFIUTATO: manca la pre-registrazione '{PREREGISTRAZIONE}' "
              "(sql/btts_reale.sql). Nessun ordine.")
        return 2
    try:
        s = api.sessione()
    except LocazioneVietata:
        print("[!] Betfair rifiuta la posizione di questo server (BETTING_RESTRICTED_LOCATION).")
        return 3

    ora = datetime.now(FUSO)
    turno = principale.turno_corrente(ora)
    if gioca:
        gia = db.select(TABELLA, colonne="*", filtri={"turno": f"eq.{turno}"})
        if a.riprendi:
            sospese = [r for r in gia if r["stato"] in ("da_piazzare", "incerta")]
            print(f"turno {turno}: {len(sospese)} giocate Goal/No Goal da piazzare o incerte")
            if not sospese:
                return 0
            if (not sys.stdin.isatty()
                    or input("Scrivi GIOCA per inviarle: ").strip() != "GIOCA"):
                print("non confermato: nessun ordine inviato")
                return 2
            return con_segnale_ignorato(lambda: invia(s, db, sospese, turno))
        if gia:
            print(f"[!] RIFIUTATO: il turno {turno} ha gia' {len(gia)} giocate Goal/No Goal. "
                  "Per completare un invio interrotto: --riprendi")
            return 2

    conto = api.saldo(s)
    print(f"saldo betfair.it: {conto['totale']:.2f} EUR "
          f"(disponibile {conto['disponibile']:.2f}, esposizione {conto['esposizione']:.2f})")

    frame = carica(db)
    motivi = freschezza.controlla(db, frame, CAMPIONATI)
    if motivi:
        print("[!] RIFIUTATO: dati non aggiornati:" if gioca else "[!] dati non aggiornati:")
        for m in motivi:
            print(f"      {m}")
        if gioca:
            return 2
    models = {k: v for k, v in build_models(frame, pd.Timestamp(ora.date())).items()
              if k in CAMPIONATI}

    letti_il = datetime.now(timezone.utc)
    cat = api.catalogo(s, MARGINE_INIZIO, principale.fine_finestra(ora) - ora,
                       tipi=("BOTH_TEAMS_TO_SCORE",), leghe=CAMPIONATI)
    book = api.libri(s, sorted({c["marketId"] for c in cat}))
    cand, scartate = candidati_btts(cat, book, principale.probabilita_dal_modello(models),
                                    letti_il, leghe=CAMPIONATI)
    for x in scartate:
        print(f"  saltata: {x}")
    try:
        future = db.select(TABELLA, colonne="market_id,stato",
                           filtri={"inizio": f"gt.{letti_il.isoformat()}"})
    except Exception as e:                                   # noqa: BLE001
        if gioca:
            raise
        print(f"(giocate gia' fatte non lette: {str(e)[:80]})")
        future = []
    cand, _ = togli_gia_giocate(cand, future)

    scelte = scegli(cand, conto["totale"])
    print("\nGoal/No Goal con soldi veri (gg = Goal, ng = No Goal)")
    principale.stampa(scelte, conto["totale"])
    problemi = controlla_btts(scelte, conto["totale"])
    totale = sum(x["stake"] for x in scelte)
    if totale > conto["disponibile"]:
        problemi.append(f"disponibile {conto['disponibile']:.2f} EUR, servono {totale:.2f}")
    for p in problemi:
        print(f"[!!] {p}")

    if not gioca:
        print(f"\nANTEPRIMA: nulla scritto, nessun ordine. Interruttori: {motivo}")
        return 2 if problemi else 0
    if problemi:
        print("\n[!] RIFIUTATO: controlli fissi non superati, nessun ordine")
        return 2
    if not scelte:
        print("\nnessuna giocata da inviare")
        return 0
    if datetime.now(timezone.utc) - letti_il > principale.VALIDITA_PREZZI:
        print("[!] RIFIUTATO: prezzi letti da oltre 10 minuti. Rilanciare.")
        return 2

    righe = [{
        "chiave": f"{turno}|{x['market_id']}|{x['selection_id']}",
        "turno": turno, "versione_modello": VERSIONE,
        "lega": x["lega"], "data_partita": str(x["inizio"].astimezone(FUSO).date()),
        "ora": x["inizio"].astimezone(FUSO).strftime("%H:%M"),
        "inizio": x["inizio"].isoformat(), "casa": x["casa"], "trasferta": x["trasferta"],
        "evento_bf": x["evento_bf"], "mercato": x["mercato"], "selezione": x["selezione"],
        "market_id": x["market_id"], "selection_id": x["selection_id"],
        "prob_modello": round(x["p"], 6), "quota_riferimento": x["quota"],
        "size_disponibile": x["size"], "quota_netta": round(x["quota_netta"], 6),
        "edge_netto": round(x["edge"], 6), "saldo_al_turno": conto["totale"],
        "stake_richiesto": x["stake"], "stato": "da_piazzare",
        "customer_order_ref": rif_ordine(turno, i),
    } for i, x in enumerate(sorted(scelte, key=lambda x: x["inizio"]), 1)]

    def scrivi_e_invia() -> int:
        try:
            scritte = db.insert(TABELLA, righe, ritorna=True)
        except Exception as e:                               # noqa: BLE001
            print(f"[!] RIFIUTATO: decisioni non scritte su Supabase ({e}). Nessun ordine.")
            return 1
        if len(scritte) != len(righe):
            print(f"[!] scritte {len(scritte)} decisioni su {len(righe)}: mi fermo, nessun ordine.")
            return 1
        return invia(s, db, scritte, turno)

    print(f"\nturno automatico: invio {len(scelte)} ordini, totale {totale:.2f} EUR")
    return con_segnale_ignorato(scrivi_e_invia)


def con_segnale_ignorato(f) -> int:
    """Ctrl-C ignorato fra la scrittura delle decisioni e l'ultimo ordine."""
    vecchio = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        return f()
    finally:
        signal.signal(signal.SIGINT, vecchio)


if __name__ == "__main__":
    raise SystemExit(main())
