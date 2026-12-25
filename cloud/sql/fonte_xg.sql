-- Pre-registrazione della regola sulla fonte degli xG (nota di progetto 30).
-- Integra braccio_reale_automatico (voce dati_vecchi) e carta_btts; non cambia
-- selezione, puntate, tetti, prezzi e criteri sul CLV. Rilanciabile.
insert into preregistrazioni (chiave, descrizione, valore)
select 'fonte_xg',
       'Integra braccio_reale_automatico alla voce dati_vecchi: xG partita per partita, '
       'Understat se c''e'', altrimenti football-data corretto per campionato, senza scadenza. '
       'Approvata dall''utente il 25/12/2026, prima del primo turno giocato con questa regola. '
       'Non va mai ricalcolata.',
       $json$
{
  "registrata_il": "2026-12-25",
  "integra": ["braccio_reale_automatico", "carta_btts"],
  "regola": "xG Understat se la partita li ha, altrimenti xG football-data piu' la correzione del campionato; senza nessuna delle due fonti la partita resta fuori dal modello",
  "correzione_per_squadra_a_partita": {"D1": 0.13, "E0": 0.16, "F1": 0.03, "I1": 0.18, "SP1": 0.14},
  "scadenza": null,
  "dati_vecchi": "rifiuto se un campionato ha piu' di una partita gia' giocata (fra 7 giorni e 8 ore prima) senza risultato e xG nei dati del modello, o se l'ingest di football-data non e' riuscito nelle ultime 30 ore. Understat fermo non e' piu' un motivo di rifiuto. Il calendario e' la tabella fixtures; Understat di riserva per i campionati senza partite li'",
  "turni_degradati": "2026-W45, W47, W48, W49-inf, W49 e W50 restano degradati, giocati con il ripiego a tempo",
  "valutazione": "alle valutazioni a 150 e 200 giocate il CLV si legge anche diviso per fonte: fino a W44 (Understat) e da W45 (football-data per le partite recenti)",
  "invariato": "regole di selezione, puntate, tetti, prezzi, ordini, criterio sul CLV"
}
       $json$::jsonb
where not exists (select 1 from preregistrazioni where chiave = 'fonte_xg');

select chiave, creato_il from preregistrazioni where chiave = 'fonte_xg';
