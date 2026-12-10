-- Fix del difetto di progettazione della Chiave_Naturale_Movimento.
--
-- All'import Excel la stragrande maggioranza delle righe veniva scartata perché
-- la chiave naturale richiedeva una descrizione obbligatoria, mentre nei dati
-- reali la colonna `Descrizione` è quasi sempre vuota (l'informazione
-- descrittiva risiede in `Nota`).
--
-- Questa migrazione:
--   1. rende `descrizione_normalizzata` NULLABLE (descrizione facoltativa);
--   2. ricrea il vincolo UNIQUE della chiave naturale includendo
--      `tipo_movimento`, così da distinguere movimenti altrimenti identici.
--
-- Idempotente: può essere eseguita più volte senza errori.

alter table public.movimenti
  alter column descrizione_normalizzata drop not null;

alter table public.movimenti
  drop constraint if exists movimenti_chiave_naturale_key;

alter table public.movimenti
  add constraint movimenti_chiave_naturale_key unique (
    data_movimento, conto_id, importo_eur, tipo_movimento, descrizione_normalizzata
  );
