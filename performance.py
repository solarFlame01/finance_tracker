"""Calcoli di performance del portafoglio ETF, condivisi tra le viste.

Unica fonte di verita' per:
  - prezzi di chiusura giornalieri deduplicati (etf_price_history ha PK
    (ticker, date, close) e contiene piu' close per la stessa data);
  - ricostruzione giornaliera di valore e versato (`storico_portafoglio_etf`);
  - flussi di versamento reali e XIRR (rendimento ponderato per i flussi);
  - rendimenti giornalieri time-weighted (TWR) del portafoglio, base per
    volatilita' e Sharpe.

Perimetro: SOLO ETF (le transazioni arrivano dalla vista
`etf_transaction_updated`, che esclude i bond 'M.%'), acquisti e vendite:
la colonna "Tipo operazione" da' il segno a quote e flussi. Importi al lordo
delle tasse (la ritenuta sulle plusvalenze non e' nel registro titoli).
"""
import numpy as np
import pandas as pd
import streamlit as st

GIORNI_ANNO = 365.25
GIORNI_TRADING = 252


# ------------------------------------------------------------------
# Normalizzazione input
# ------------------------------------------------------------------
def _transazioni_df(transazioni):
    """Operazioni ETF normalizzate con SEGNO.

    q     = quote (+ acquisto, - vendita)
    Costo = flusso di cassa verso il portafoglio (+ acquisto = versamento,
            - vendita = incasso). "Costo" della vista e' sempre abs(importo):
            il segno lo da' la colonna "Tipo operazione" (assente = acquisto).
    """
    df = pd.DataFrame(transazioni)
    qcol = next((c for c in df.columns if str(c).startswith('Quantit')), None)
    if df.empty or qcol is None or not {'Ticker', 'Costo', 'Data acquisto'}.issubset(df.columns):
        return pd.DataFrame(columns=['Ticker', 'q', 'Costo', 'd'])
    tipo = df['Tipo operazione'] if 'Tipo operazione' in df.columns else pd.Series('Acquisto', index=df.index)
    segno = np.where(tipo.astype(str).str.strip().str.lower().str.startswith('vend'), -1.0, 1.0)
    out = pd.DataFrame({
        'Ticker': df['Ticker'],
        'q': pd.to_numeric(df[qcol], errors='coerce').abs() * segno,
        'Costo': pd.to_numeric(df['Costo'], errors='coerce').abs() * segno,
        'd': pd.to_datetime(df['Data acquisto'], errors='coerce').dt.normalize(),
    })
    return out.dropna()


def solo_acquisti(transazioni):
    """Sottoinsieme delle sole righe di acquisto (per le statistiche del PAC)."""
    df = pd.DataFrame(transazioni)
    if df.empty or 'Tipo operazione' not in df.columns:
        return df
    return df[~df['Tipo operazione'].astype(str).str.strip().str.lower().str.startswith('vend')]


def prezzi_giornalieri(storico_prezzi):
    """Matrice prezzi (index=data, colonne=ticker) con UN close per giorno
    (mediana dei duplicati), senza forward-fill."""
    df = pd.DataFrame(storico_prezzi)
    if df.empty or not {'ticker', 'date', 'close'}.issubset(df.columns):
        return pd.DataFrame()
    df = df.assign(date=pd.to_datetime(df['date'], errors='coerce').dt.normalize(),
                   close=pd.to_numeric(df['close'], errors='coerce')).dropna(subset=['date', 'close'])
    return df.groupby(['date', 'ticker'])['close'].median().unstack('ticker').sort_index()


# ------------------------------------------------------------------
# Storico valore / versato
# ------------------------------------------------------------------
@st.cache_data(show_spinner=False, ttl=3600)
def storico_portafoglio_etf(transazioni, storico_prezzi):
    """
    Valore giornaliero del portafoglio ETF dal primo acquisto a oggi:
    per ogni giorno, somma (quote possedute a fine giornata x ultimo close
    noto). Ritorna DataFrame [data, valore, versato] o vuoto.
    """
    tx = _transazioni_df(transazioni)
    px = prezzi_giornalieri(storico_prezzi)
    if tx.empty or px.empty:
        return pd.DataFrame()

    giorni = pd.date_range(tx['d'].min(), pd.Timestamp.now().normalize(), freq='D')
    valore = pd.Series(0.0, index=giorni)
    for ticker, g in tx.groupby('Ticker'):
        if ticker not in px.columns or px[ticker].dropna().empty:
            continue
        qta = g.groupby('d')['q'].sum().reindex(giorni, fill_value=0).cumsum()
        p = px[ticker].dropna()
        # forward-fill; prima del primo prezzo noto uso il primo disponibile
        p = p.reindex(p.index.union(giorni)).sort_index().ffill().bfill().reindex(giorni)
        valore = valore + qta * p

    versato = tx.groupby('d')['Costo'].sum().reindex(giorni, fill_value=0).cumsum()
    out = pd.DataFrame({'data': giorni, 'valore': valore.values, 'versato': versato.values})
    return out[out['valore'] > 0].reset_index(drop=True)


# ------------------------------------------------------------------
# Flussi e XIRR
# ------------------------------------------------------------------
def flussi_reali(transazioni):
    """Flussi di cassa ETF netti per giorno (Series data -> euro, ordinata):
    + versamenti (acquisti), - incassi (vendite)."""
    tx = _transazioni_df(transazioni)
    if tx.empty:
        return pd.Series(dtype=float)
    s = tx.groupby('d')['Costo'].sum().sort_index()
    return s[s != 0]


def valore_flussi(date_valutazione, date_flussi, importi, rendimento_annuo_pct):
    """
    Valore alle `date_valutazione` dei versamenti capitalizzati al rendimento
    annuo composto indicato: f * (1+r)^(giorni/365.25). Conta solo i flussi
    avvenuti entro ciascuna data di valutazione.
    """
    dv = pd.DatetimeIndex(date_valutazione).values[:, None]
    df_ = pd.DatetimeIndex(date_flussi).values[None, :]
    anni = (dv - df_).astype('timedelta64[D]').astype(float) / GIORNI_ANNO
    imp = np.asarray(importi, dtype=float)[None, :]
    attivo = anni >= 0
    fattore = np.where(attivo, (1 + rendimento_annuo_pct / 100.0) ** np.where(attivo, anni, 0), 0.0)
    return (imp * fattore).sum(axis=1)


def xirr(flussi, valore_finale, data_finale):
    """Rendimento annuo ponderato per i flussi (XIRR, %). None se non calcolabile."""
    if flussi is None or flussi.empty or not valore_finale or valore_finale <= 0:
        return None
    if (pd.Timestamp(data_finale) - flussi.index.min()).days <= 0:
        return None

    def scarto(r):
        return valore_flussi([data_finale], flussi.index, flussi.values, r)[0] - valore_finale

    lo, hi = -99.0, 1000.0
    if scarto(lo) > 0 or scarto(hi) < 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        if scarto(mid) < 0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


# ------------------------------------------------------------------
# Rendimenti giornalieri time-weighted (TWR)
# ------------------------------------------------------------------
@st.cache_data(show_spinner=False, ttl=3600)
def rendimenti_giornalieri(transazioni, storico_prezzi):
    """
    Rendimento giornaliero del portafoglio sui soli giorni di borsa:
        r_t = sum_i q_i(t-1) * P_i(t) / sum_i q_i(t-1) * P_i(t-1) - 1
    cioe' la variazione di valore delle quote gia' possedute a inizio giornata.
    I versamenti del giorno non entrano nel rendimento (time-weighted), quindi
    la serie misura la performance degli investimenti, non gli apporti.
    Ritorna una Series indicizzata per data (vuota se dati insufficienti).
    """
    tx = _transazioni_df(transazioni)
    px = prezzi_giornalieri(storico_prezzi)
    if tx.empty or px.empty:
        return pd.Series(dtype=float)

    inizio = tx['d'].min()
    tickers = [t for t in tx['Ticker'].unique() if t in px.columns]
    # Giorni di borsa = giorni con almeno un prezzo per i ticker posseduti
    px = px.loc[px.index >= inizio, tickers]
    px = px[px.notna().any(axis=1)]
    if len(px) < 2:
        return pd.Series(dtype=float)
    px_ff = px.ffill().bfill()

    qta = (tx[tx['Ticker'].isin(tickers)].groupby(['d', 'Ticker'])['q'].sum()
           .unstack('Ticker').reindex(columns=tickers).fillna(0))
    qta = qta.reindex(qta.index.union(px_ff.index)).fillna(0).cumsum().reindex(px_ff.index)

    q_prec = qta.shift(1)
    v_prec = (q_prec * px_ff.shift(1)).sum(axis=1)
    v_oggi = (q_prec * px_ff).sum(axis=1)
    r = (v_oggi / v_prec - 1).where(v_prec > 0)
    return r.dropna()


def twr_cumulato(rendimenti):
    """TWR composto totale (%) dalla serie giornaliera."""
    if rendimenti is None or len(rendimenti) == 0:
        return None
    return (float(np.prod(1 + rendimenti.values)) - 1) * 100


def twr_annualizzato(rendimenti, data_inizio):
    """TWR composto annualizzato (%) su anni di calendario dal primo acquisto
    (`data_inizio`) all'ultimo giorno di borsa della serie."""
    if rendimenti is None or len(rendimenti) < 2:
        return None
    cumulato = float(np.prod(1 + rendimenti.values))
    anni = (rendimenti.index[-1] - pd.Timestamp(data_inizio)).days / GIORNI_ANNO
    if anni <= 0 or cumulato <= 0:
        return None
    return (cumulato ** (1 / anni) - 1) * 100


# ------------------------------------------------------------------
# Posizioni aperte e vendite realizzate
# ------------------------------------------------------------------
def ticker_aperti(transazioni):
    """Ticker con quote nette > 0 (ancora in portafoglio)."""
    tx = _transazioni_df(transazioni)
    if tx.empty:
        return []
    q = tx.groupby('Ticker')['q'].sum()
    return sorted(q[q > 1e-9].index.tolist())


def vendite_realizzate(transazioni):
    """Plus/minusvalenza di ogni vendita col metodo del COSTO MEDIO PONDERATO
    (stesso metodo della vista v_portfolio_positions): costo delle quote
    vendute = quote vendute x costo medio degli acquisti in carico in quel
    momento. Importi lordi (la ritenuta non e' nel registro titoli)."""
    tx = _transazioni_df(transazioni)
    if tx.empty or not (tx['q'] < 0).any():
        return pd.DataFrame()
    righe = []
    # Acquisti prima delle vendite nello stesso giorno
    tx = tx.assign(_ord=(tx['q'] < 0).astype(int)).sort_values(['d', '_ord'])
    for ticker, g in tx.groupby('Ticker'):
        quote, costo = 0.0, 0.0
        for _, r in g.iterrows():
            if r['q'] > 0:
                quote += r['q']
                costo += r['Costo']
            else:
                venduta = -r['q']
                incasso = -r['Costo']
                cm = costo / quote if quote > 0 else 0.0
                costo_vend = cm * venduta
                righe.append({
                    'Data': r['d'].date(), 'Ticker': ticker, 'Quantità': venduta,
                    'Incasso €': round(incasso, 2), 'Costo medio €': cm,
                    'Costo quote vendute €': round(costo_vend, 2),
                    'Plus/Minus €': round(incasso - costo_vend, 2),
                    'Plus/Minus %': round((incasso / costo_vend - 1) * 100, 2) if costo_vend else None,
                })
                quote -= venduta
                costo -= costo_vend
    return pd.DataFrame(righe).sort_values('Data', ascending=False).reset_index(drop=True)
