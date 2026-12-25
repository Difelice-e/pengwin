-- Modello in ombra: previsioni senza soldi, una riga per partita con le
-- probabilita' del modello attuale e di quello in ombra. Idempotente.
-- Scrive solo la pipeline (chiave segreta); chiunque puo' leggere, come `previsioni`.
create table if not exists ombra_previsioni (
  id                bigserial primary key,
  creata_il         timestamptz not null default now(),
  versione          text not null,
  versione_attuale  text not null,
  lega              text not null,
  data_partita      date not null,
  inizio            timestamptz not null,
  casa              text not null,
  trasferta         text not null,
  att_1 numeric not null, att_x numeric not null, att_2 numeric not null, att_over25 numeric not null,
  omb_1 numeric not null, omb_x numeric not null, omb_2 numeric not null, omb_over25 numeric not null,
  -- gol attesi della media xG/quote: da qui l'Over 2.5; l'1X2 e' ricalibrato a parte
  omb_gol_casa numeric not null, omb_gol_trasferta numeric not null,
  q_ap_max_1 numeric, q_ap_max_x numeric, q_ap_max_2 numeric,
  q_ap_max_over25 numeric, q_ap_max_under25 numeric,
  -- una previsione scritta dopo il via non e' una previsione
  constraint ombra_prima_del_via check (creata_il < inizio),
  unique (versione, lega, data_partita, casa, trasferta)
);
alter table ombra_previsioni enable row level security;
drop policy if exists pengwin_anon_read on ombra_previsioni;
create policy pengwin_anon_read on ombra_previsioni for select to anon, authenticated using (true);
drop trigger if exists trg_ombra_immutabile on ombra_previsioni;
create trigger trg_ombra_immutabile before update or delete on ombra_previsioni
  for each row execute function blocca_modifica_previsioni();
revoke all on ombra_previsioni from anon, authenticated;
grant select on ombra_previsioni to anon, authenticated;

-- Regola di valutazione, fissata prima della prima previsione. Non va mai ricalcolata.
insert into preregistrazioni (chiave, valore, descrizione) values ('modello_ombra', $json${
  "registrata_il": "2026-12-25",
  "domanda": "un modello che ricava la forza delle squadre anche dalle quote delle partite passate prevede meglio e sceglie meglio di quello attuale, su partite nuove?",
  "versione": "ombra-xg-quote_v1",
  "confronto_con": "blend35-65_xi0.0018_w3y",
  "effetto_sulle_giocate": "nessuno: niente soldi, nessuna giocata reale o su carta cambia",
  "partite": "tutte quelle dei cinque campionati in fixtures, da 5 giorni a 15 minuti prima del via; vale la prima registrazione",
  "chiusura": "Betfair Exchange per l'1X2, media di mercato per Over/Under 2.5, margine tolto con Shin",
  "giocate_virtuali": "quota massima registrata con la previsione, edge fra 2% e 10%, 1X2 e Over/Under 2.5, puntata fissa",
  "misure": {
    "1": "divergenza KL dalla chiusura, 1X2 e Over 2.5, ombra meno attuale",
    "2": "valore atteso medio delle giocate virtuali secondo la chiusura, ombra meno attuale, IC95 ricampionando le partite",
    "informative": "log-loss sui risultati e rendimento virtuale: non sono un criterio"
  },
  "quando": "una sola valutazione, quando il braccio reale 1X2 e Over/Under arriva a 200 giocate; se le partite in ombra con chiusura sono meno di 400, a 400",
  "si_propone_la_sostituzione_se": "le due differenze di KL hanno l'IC95 tutto sotto zero E la differenza di valore atteso ha l'IC95 tutto sopra zero",
  "altrimenti": "resta il modello attuale",
  "soldi_veri": "il criterio del braccio reale (CLV medio >= +3%, IC95 sopra zero) resta invariato: prevedere meglio dell'attuale non basta per dire che si guadagna",
  "calcolo": "cloud/src/report/ombra_valuta.py"
}$json$::jsonb, 'Modello in ombra accanto a quello attuale, senza soldi: regole e criterio. Pre-registrato il 25/12/2026, prima della prima previsione. Non va mai ricalcolato.')
on conflict (chiave) do nothing;
