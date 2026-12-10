-- Backup delle definizioni PRIMA della migrazione fix_metriche_prezzi_dedup (10/12/2026).
-- Per ripristinare:
--   DROP VIEW v_portafoglio_rendimento_cumulato, v_portafoglio_rendimento_annuo_twr,
--             v_portafoglio_rendimento_mensile;
--   eseguire questo file (prima la vista mensile, poi cumulato e annuo_twr);
--   DROP VIEW v_etf_price_daily.

CREATE OR REPLACE VIEW v_portafoglio_rendimento_cumulato AS WITH mesi AS (
         SELECT generate_series(date_trunc('month'::text, (( SELECT min(transaction.data_operazione) AS min
                   FROM transaction))::timestamp with time zone), date_trunc('month'::text, CURRENT_DATE::timestamp with time zone), '1 mon'::interval)::date AS m
        ), eom_price AS (
         SELECT etf_price_history.ticker,
            date_trunc('month'::text, etf_price_history.date::timestamp with time zone)::date AS m,
            etf_price_history.close,
            row_number() OVER (PARTITION BY etf_price_history.ticker, (date_trunc('month'::text, etf_price_history.date::timestamp with time zone)) ORDER BY etf_price_history.date DESC) AS rn
           FROM etf_price_history
        ), px AS (
         SELECT eom_price.ticker, eom_price.m, eom_price.close FROM eom_price WHERE eom_price.rn = 1
        ), quote_cum AS (
         SELECT mi.m, t.ticker,
            sum(CASE WHEN lower(t.tipo_operazione::text) ~~ '%vend%'::text OR lower(t.tipo_operazione::text) ~~ '%rimbor%'::text THEN - COALESCE(t.quantita, 0::numeric) ELSE COALESCE(t.quantita, 0::numeric) END) AS quote
           FROM mesi mi
             JOIN transaction t ON date_trunc('month'::text, t.data_operazione::timestamp with time zone) <= mi.m AND t.protocollo = 0.0 AND t.isin::text <> '0'::text AND t.ticker::text !~~ 'M.%'::text
          GROUP BY mi.m, t.ticker
        ), prezzo_ffill AS (
         SELECT q.m, q.ticker, q.quote,
            ( SELECT p.close FROM px p WHERE p.ticker::text = q.ticker::text AND p.m <= q.m ORDER BY p.m DESC LIMIT 1) AS close_ff
           FROM quote_cum q WHERE q.quote <> 0::numeric
        ), nav AS (
         SELECT prezzo_ffill.m, sum(prezzo_ffill.quote * prezzo_ffill.close_ff) AS nav_eom
           FROM prezzo_ffill WHERE prezzo_ffill.close_ff IS NOT NULL GROUP BY prezzo_ffill.m
        ), flows AS (
         SELECT date_trunc('month'::text, transaction.data_operazione::timestamp with time zone)::date AS m,
            sum(CASE WHEN lower(transaction.tipo_operazione::text) ~~ '%vend%'::text OR lower(transaction.tipo_operazione::text) ~~ '%rimbor%'::text THEN - abs(transaction.importo_euro) ELSE abs(transaction.importo_euro) END) AS flow
           FROM transaction
          WHERE transaction.protocollo = 0.0 AND transaction.isin::text <> '0'::text AND transaction.ticker::text !~~ 'M.%'::text
          GROUP BY (date_trunc('month'::text, transaction.data_operazione::timestamp with time zone)::date)
        ), serie AS (
         SELECT n.m, n.nav_eom, COALESCE(f.flow, 0::numeric) AS flusso_netto, lag(n.nav_eom) OVER (ORDER BY n.m) AS nav_prec
           FROM nav n LEFT JOIN flows f ON f.m = n.m
        ), rendimenti AS (
         SELECT serie.m,
                CASE
                    WHEN serie.nav_prec IS NULL THEN
                    CASE WHEN serie.flusso_netto <> 0::numeric THEN (serie.nav_eom - serie.flusso_netto) / serie.flusso_netto ELSE NULL::numeric END
                    WHEN (serie.nav_prec + serie.flusso_netto) <> 0::numeric THEN (serie.nav_eom - serie.nav_prec - serie.flusso_netto) / (serie.nav_prec + serie.flusso_netto)
                    ELSE NULL::numeric
                END AS r_mensile
           FROM serie
        )
 SELECT to_char(m::timestamp with time zone, 'YYYY-MM'::text) AS periodo,
    EXTRACT(year FROM m)::integer AS anno,
    EXTRACT(month FROM m)::integer AS mese,
    round((exp(sum(ln(1::numeric + COALESCE(r_mensile, 0::numeric))) OVER (ORDER BY m)) - 1::numeric) * 100::numeric, 2) AS rendimento_cumulato_totale_pct
   FROM rendimenti
  ORDER BY m;

CREATE OR REPLACE VIEW v_portafoglio_rendimento_mensile AS WITH mesi AS (
         SELECT generate_series(date_trunc('month'::text, (( SELECT min(transaction.data_operazione) AS min
                   FROM transaction))::timestamp with time zone), date_trunc('month'::text, CURRENT_DATE::timestamp with time zone), '1 mon'::interval)::date AS m
        ), eom_price AS (
         SELECT etf_price_history.ticker,
            date_trunc('month'::text, etf_price_history.date::timestamp with time zone)::date AS m,
            etf_price_history.close,
            row_number() OVER (PARTITION BY etf_price_history.ticker, (date_trunc('month'::text, etf_price_history.date::timestamp with time zone)) ORDER BY etf_price_history.date DESC) AS rn
           FROM etf_price_history
        ), px AS (
         SELECT eom_price.ticker, eom_price.m, eom_price.close FROM eom_price WHERE eom_price.rn = 1
        ), quote_cum AS (
         SELECT mi.m, t.ticker,
            sum(CASE WHEN lower(t.tipo_operazione::text) ~~ '%vend%'::text OR lower(t.tipo_operazione::text) ~~ '%rimbor%'::text THEN - COALESCE(t.quantita, 0::numeric) ELSE COALESCE(t.quantita, 0::numeric) END) AS quote
           FROM mesi mi
             JOIN transaction t ON date_trunc('month'::text, t.data_operazione::timestamp with time zone) <= mi.m AND t.protocollo = 0.0 AND t.isin::text <> '0'::text AND t.ticker::text !~~ 'M.%'::text
          GROUP BY mi.m, t.ticker
        ), prezzo_ffill AS (
         SELECT q.m, q.ticker, q.quote,
            ( SELECT p.close FROM px p WHERE p.ticker::text = q.ticker::text AND p.m <= q.m ORDER BY p.m DESC LIMIT 1) AS close_ff
           FROM quote_cum q WHERE q.quote <> 0::numeric
        ), nav AS (
         SELECT prezzo_ffill.m, sum(prezzo_ffill.quote * prezzo_ffill.close_ff) AS nav_eom
           FROM prezzo_ffill WHERE prezzo_ffill.close_ff IS NOT NULL GROUP BY prezzo_ffill.m
        ), flows AS (
         SELECT date_trunc('month'::text, transaction.data_operazione::timestamp with time zone)::date AS m,
            sum(CASE WHEN lower(transaction.tipo_operazione::text) ~~ '%vend%'::text OR lower(transaction.tipo_operazione::text) ~~ '%rimbor%'::text THEN - abs(transaction.importo_euro) ELSE abs(transaction.importo_euro) END) AS flow
           FROM transaction
          WHERE transaction.protocollo = 0.0 AND transaction.isin::text <> '0'::text AND transaction.ticker::text !~~ 'M.%'::text
          GROUP BY (date_trunc('month'::text, transaction.data_operazione::timestamp with time zone)::date)
        ), serie AS (
         SELECT n.m, n.nav_eom, COALESCE(f.flow, 0::numeric) AS flusso_netto, lag(n.nav_eom) OVER (ORDER BY n.m) AS nav_prec
           FROM nav n LEFT JOIN flows f ON f.m = n.m
        ), rendimenti AS (
         SELECT serie.m, serie.nav_eom, serie.flusso_netto, serie.nav_prec,
                CASE
                    WHEN serie.nav_prec IS NULL THEN
                    CASE WHEN serie.flusso_netto <> 0::numeric THEN (serie.nav_eom - serie.flusso_netto) / serie.flusso_netto ELSE NULL::numeric END
                    WHEN (serie.nav_prec + serie.flusso_netto) <> 0::numeric THEN (serie.nav_eom - serie.nav_prec - serie.flusso_netto) / (serie.nav_prec + serie.flusso_netto)
                    ELSE NULL::numeric
                END AS r_mensile
           FROM serie
        )
 SELECT EXTRACT(year FROM m)::integer AS anno,
    EXTRACT(month FROM m)::integer AS mese,
    to_char(m::timestamp with time zone, 'YYYY-MM'::text) AS periodo,
    round(nav_eom, 2) AS valore_fine_mese_eur,
    round(flusso_netto, 2) AS flusso_netto_eur,
    round(COALESCE(r_mensile, 0::numeric) * 100::numeric, 2) AS rendimento_mensile_pct,
    round((exp(sum(ln(1::numeric + COALESCE(r_mensile, 0::numeric))) OVER (PARTITION BY (EXTRACT(year FROM m)) ORDER BY m)) - 1::numeric) * 100::numeric, 2) AS rendimento_cumulato_ytd_pct
   FROM rendimenti
  ORDER BY m;

CREATE OR REPLACE VIEW v_portfolio_positions AS SELECT v.ticker,
    sum(v.quantita_signed) AS quantita,
    round(sum(v.cashflow_eur_signed), 2) AS costo_investito_eur,
    max(v.data_operazione) AS ultima_operazione,
    round(avg(abs(v.importo_euro) / v.quantita), 2) AS prezzo_medio_acquisto,
    e.price
   FROM v_tx_normalized v
     JOIN etf_prices e ON v.ticker::text = e.ticker::text
  WHERE v.quantita <> 0::numeric
  GROUP BY v.ticker, e.price
 HAVING sum(v.quantita_signed) <> 0::numeric;

CREATE OR REPLACE VIEW v_portafoglio_rendimento_annuo_twr AS WITH base AS (
         SELECT anno, mese, valore_fine_mese_eur, flusso_netto_eur, rendimento_mensile_pct
           FROM v_portafoglio_rendimento_mensile
        ), agg AS (
         SELECT base.anno,
            round(((exp(sum(ln(((1)::numeric + (base.rendimento_mensile_pct / 100.0))))) - (1)::numeric) * (100)::numeric), 2) AS rendimento_annuo_pct,
            sum(base.flusso_netto_eur) AS versato_anno_eur,
            count(*) AS mesi_con_dati,
            max(base.mese) AS ultimo_mese
           FROM base
          GROUP BY base.anno
        ), fine_anno AS (
         SELECT DISTINCT ON (base.anno) base.anno, base.valore_fine_mese_eur AS valore_fine_anno_eur
           FROM base
          ORDER BY base.anno, base.mese DESC
        )
 SELECT a.anno, a.rendimento_annuo_pct, f.valore_fine_anno_eur, a.versato_anno_eur, a.mesi_con_dati
   FROM (agg a JOIN fine_anno f ON ((f.anno = a.anno)))
  ORDER BY a.anno;
-- NB: dopo il ripristino della vista mensile originale la colonna r_mensile_raw
-- non esiste piu': ripristinare questa vista DOPO quella mensile.
