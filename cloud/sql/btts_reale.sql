-- =====================================================================
-- Pengwin — Goal/No Goal con SOLDI VERI, conteggio separato (25 dicembre 2026)
--
-- Da lanciare UNA volta nel SQL Editor di Supabase, dopo braccio_reale.sql,
-- accesso_reale.sql e automatico.sql. Idempotente.
--
-- ATTENZIONE: lanciarlo ATTIVA il Goal/No Goal reale. Dal primo turno
-- automatico con l'interruttore generale acceso, il server (se ha gia'
-- src/reale/btts_reale.py) gioca 2 EUR su ogni selezione Goal/No Goal scelta.
-- Per spegnere solo questo mercato, senza toccare il resto:
--     update config_reale set btts_attivo = false where id = 1;
--
-- Cosa crea:
--   1. giocate_reali_btts — registro separato, stesse colonne di
--      giocate_reali. La prova delle 200 giocate conta giocate_reali: qui
--      dentro non c'e' niente che possa finirci.
--   2. config_reale.btts_attivo — interruttore del solo Goal/No Goal.
--   3. la pre-registrazione `braccio_reale_btts`.
-- =====================================================================
begin;

create table if not exists giocate_reali_btts (
  id                 bigserial primary key,
  chiave             text unique not null,      -- turno|market_id|selection_id
  turno              text not null,
  creata_il          timestamptz not null default now(),
  versione_modello   text not null,
  lega               text not null check (lega in ('E0', 'I1')),
  data_partita       date not null,
  ora                time,
  inizio             timestamptz not null,
  casa               text not null,
  trasferta          text not null,
  evento_bf          text,
  mercato            text not null default 'BTTS' check (mercato = 'BTTS'),
  selezione          text not null check (selezione in ('gg', 'ng')),
  market_id          text not null,
  selection_id       bigint not null,

  -- DECISIONE (immutabile)
  prob_modello       numeric not null check (prob_modello > 0 and prob_modello < 1),
  quota_riferimento  numeric not null,
  size_disponibile   numeric,
  quota_netta        numeric not null,
  edge_netto         numeric not null,
  saldo_al_turno     numeric not null,
  stake_richiesto    numeric not null check (stake_richiesto = 2),   -- puntata fissa

  -- ESECUZIONE
  stato              text not null default 'da_piazzare'
                     check (stato in ('da_piazzare', 'piazzata', 'parziale', 'abbinata',
                                      'non_abbinata', 'respinta', 'incerta', 'annullata',
                                      'chiusa', 'void')),
  customer_order_ref text unique,
  bet_id             text unique,
  piazzata_il        timestamptz,
  quota_abbinata     numeric,
  stake_abbinato     numeric,
  errore             text,

  -- CHIUSURA (CLV)
  quota_chiusura_it  numeric,
  chiusura_il        timestamptz,
  clv                numeric,

  -- CONTABILIZZAZIONE (fa fede Betfair: listClearedOrders)
  esito              text check (esito in ('vinta', 'persa', 'void')),
  profitto_lordo     numeric,
  commissione        numeric,
  profitto_netto     numeric,
  contabilizzata_il  timestamptz,
  note               text
);
create index if not exists idx_reali_btts_turno  on giocate_reali_btts (turno);
create index if not exists idx_reali_btts_inizio on giocate_reali_btts (inizio);

-- stessa regola di giocate_reali: decisione immutabile, nessun DELETE
drop trigger if exists trg_decisione_reale_btts on giocate_reali_btts;
create trigger trg_decisione_reale_btts
  before update or delete on giocate_reali_btts
  for each row execute function blocca_decisione_reale();

-- accesso: scrive solo il server, legge solo chi e' in accesso_reale
alter table giocate_reali_btts enable row level security;
drop policy if exists reale_btts_lettura_autorizzati on giocate_reali_btts;
create policy reale_btts_lettura_autorizzati on giocate_reali_btts
  for select to authenticated
  using (exists (select 1 from accesso_reale a where a.uid = (select auth.uid())));
revoke all on giocate_reali_btts from anon, authenticated;
grant select on giocate_reali_btts to authenticated;
-- espliciti: Supabase non concede piu' da solo i permessi sulle tabelle nuove
grant select, insert, update on giocate_reali_btts to service_role;
grant usage, select on sequence giocate_reali_btts_id_seq to service_role;

-- interruttore del solo Goal/No Goal
alter table config_reale add column if not exists btts_attivo boolean not null default true;
grant update (btts_attivo) on config_reale to authenticated;

-- ---------------------------------------------------------------------
-- PRE-REGISTRAZIONE — da rileggere prima di lanciare: dopo non si cambia.
-- ---------------------------------------------------------------------
insert into preregistrazioni (chiave, descrizione, valore)
select 'braccio_reale_btts',
       'Goal/No Goal con soldi veri su betfair.it, a puntata fissa minima e conteggio '
       'separato da braccio_reale. Pre-registrato prima della prima giocata. Non va mai '
       'ricalcolato.',
       $json$
{
  "scritta_il": "2026-12-25",
  "versione_modello": "blend35-65_xi0.0018_w3y",
  "decisione": "voluta dall'utente il 25/12/2026. Deroga dichiarata a carta_btts, che chiedeva CLV medio >= +3% prima dei soldi veri: a quella data 131 giocate su carta, CLV -0,70% (errore standard 0,41), -29,22 EUR virtuali. Solo Premier e Serie A: 53 giocate, CLV -1,22% (0,65)",
  "campionati": ["E0", "I1"],
  "mercato": "BOTH_TEAMS_TO_SCORE (Goal = gg, No Goal = ng)",
  "selezione": "la stessa di carta_btts, sul bankroll virtuale di 400 EUR: edge sulla quota netta fra 2% e 10%, quote fra 1,20 e 15, minimo 8 partite per squadra, edge decrescente. Una giocata sulla stessa partita di una 1X2 o Over/Under e' ammessa",
  "puntata": "fissa, 2 EUR (minimo di betfair.it), qualunque sia l'edge",
  "esposizione_per_turno": "al massimo il 5% del saldo, in aggiunta al 20% del braccio principale",
  "ordini": "miglior back letto subito prima dell'invio, LIMIT a quella quota, LAPSE, mai in-play",
  "momento": "nel turno automatico, subito dopo quello principale e solo se quello si e' chiuso senza errori ne' rifiuti",
  "conteggio": "separato, in giocate_reali_btts. Non entra nelle 150, 200 e 300 giocate di braccio_reale, ne' nel suo CLV e nel suo P&L. Unico legame: il saldo del conto e' comune, quindi vincite e perdite qui spostano di poco le puntate del braccio principale",
  "carta": "carta_btts continua invariata sui cinque campionati, fino al suo giudizio a 200 giocate",
  "clv": {
    "definizione": "quota_abbinata / quota_chiusura_it - 1",
    "valutazioni_a_giocate": [100, 200],
    "si_prosegue_se": "CLV medio >= +3% con estremo inferiore dell'IC95 > 0",
    "ci_si_ferma_se": "carta_btts a 200 giocate ha CLV medio <= 0, oppure questo braccio a 100 giocate ha CLV medio <= 0",
    "arresto": "manuale: update config_reale set btts_attivo = false where id = 1"
  },
  "attese_se_ha_ragione_il_mercato": {
    "valore_atteso_per_euro_giocato": -0.034,
    "fonte": "53 giocate su carta di Premier e Serie A: quota presa contro miglior back alla chiusura, al netto della commissione",
    "giocate_per_turno_attese": "circa 5, cioe' 10 EUR a turno"
  },
  "pnl": "non e' un criterio"
}
       $json$::jsonb
where not exists (select 1 from preregistrazioni where chiave = 'braccio_reale_btts');

commit;

-- Verifica
select 'giocate_reali_btts' as cosa, count(*)::text as valore from giocate_reali_btts
union all select 'btts_attivo', btts_attivo::text from config_reale
union all select 'interruttore generale', attivo::text from config_reale
union all select 'preregistrazione', count(*)::text from preregistrazioni
          where chiave = 'braccio_reale_btts';
