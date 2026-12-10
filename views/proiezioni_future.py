from formato import fx as _fx, tabella
import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from datetime import datetime


# ============================================================
# Helper: dati di partenza derivati dal portafoglio
# ============================================================
def _stima_parametri_portafoglio():
    """
    Deriva dai dati in sessione i valori di default per le proiezioni.

    Perimetro: tutti i default sono calcolati sul SOLO comparto ETF
    (la vista `etf_transaction_updated` da cui provengono le transazioni
    esclude i bond 'M.%'), per coerenza tra capitale iniziale e versamenti.

    Ritorna:
      - valore_attuale: market value corrente degli ETF (somma Market Value)
      - valore_attuale_totale: market value ETF + Bond (solo informativo)
      - versamento_medio_mensile: capitale investito in ETF / mesi coperti
      - versamento_mediano_acquisto: importo mediano per mese con acquisti
        (meno sensibile ai mesi senza versamenti e agli outlier)
      - cagr: rendimento annuo composto storico (se disponibile)
      - mesi_storici: numero di mesi di calendario coperti dalla media
      - mesi_con_acquisti: numero di mesi in cui c'e' stato almeno un acquisto
      - n_operazioni: numero di righe transazione considerate

    Tutti i valori sono robusti ai dati mancanti: se non calcolabili
    ritornano None e la UI usera' un fallback sensato.
    """
    out = {
        'valore_attuale': None,
        'valore_attuale_totale': None,
        'versamento_medio_mensile': None,
        'versamento_mediano_acquisto': None,
        'capitale_investito': None,
        'data_inizio': None,
        'mesi_storici': None,
        'mesi_con_acquisti': None,
        'n_operazioni': None,
        'cagr': None,
    }

    df_tx = pd.DataFrame(st.session_state.get('etf_transactions', []))

    # --- Valore attuale ETF (perimetro coerente coi versamenti) ---------
    if not df_tx.empty and 'Market Value' in df_tx.columns:
        out['valore_attuale'] = float(pd.to_numeric(df_tx['Market Value'], errors='coerce').sum())

    # --- Valore totale ETF + Bond (solo informativo) --------------------
    overview = st.session_state.get('portfolio_overview', [])
    if overview:
        df_ov = pd.DataFrame(overview)
        if not df_ov.empty and 'valore_attuale_eur' in df_ov.columns:
            out['valore_attuale_totale'] = float(
                pd.to_numeric(df_ov['valore_attuale_eur'], errors='coerce').sum()
            )
    # Fallback: se non ho il valore ETF, uso il totale
    if (out['valore_attuale'] is None or out['valore_attuale'] == 0) and out['valore_attuale_totale']:
        out['valore_attuale'] = out['valore_attuale_totale']

    # --- Versamenti storici: statistiche del PAC sui soli ACQUISTI ETF ----
    # ("Costo" e' sempre abs(importo): le vendite si escludono tramite
    # "Tipo operazione"; nei flussi reali della proiezione entrano invece
    # come incassi negativi, vedi performance.flussi_reali).
    from performance import solo_acquisti
    df_acq = solo_acquisti(st.session_state.get('etf_transactions', []))
    if not df_acq.empty and {'Data acquisto', 'Costo'}.issubset(df_acq.columns):
        tmp = df_acq.copy()
        tmp['Data acquisto'] = pd.to_datetime(tmp['Data acquisto'], errors='coerce')
        tmp['Costo'] = pd.to_numeric(tmp['Costo'], errors='coerce')
        tmp = tmp.dropna(subset=['Data acquisto', 'Costo'])
        tmp = tmp[tmp['Costo'] > 0]
        if not tmp.empty:
            capitale_investito = float(tmp['Costo'].sum())
            data_inizio = tmp['Data acquisto'].min()
            data_fine = tmp['Data acquisto'].max()

            # Mesi di calendario coperti (robusto, indipendente da 30.44)
            mesi_storici = (data_fine.year - data_inizio.year) * 12 \
                + (data_fine.month - data_inizio.month) + 1
            mesi_storici = max(1, int(mesi_storici))

            # Raggruppa per mese-calendario per avere statistiche robuste
            per_mese = tmp.groupby(tmp['Data acquisto'].dt.to_period('M'))['Costo'].sum()
            mesi_con_acquisti = int(per_mese.shape[0])

            out['capitale_investito'] = capitale_investito
            out['data_inizio'] = data_inizio.normalize()
            out['mesi_storici'] = mesi_storici
            out['mesi_con_acquisti'] = mesi_con_acquisti
            out['n_operazioni'] = int(tmp.shape[0])
            # Media spalmata su tutti i mesi del calendario
            out['versamento_medio_mensile'] = capitale_investito / mesi_storici
            # Mediana degli importi nei soli mesi con acquisti (PAC tipico)
            out['versamento_mediano_acquisto'] = float(per_mese.median())

    # NB: il rendimento storico ora e' l'XIRR calcolato nella view sui flussi
    # reali; calculate_CAGR (valore/costo, Market Value da etf_prices) non e'
    # adatto a un PAC e non viene piu' usato qui.
    return out


# ============================================================
# Storico, flussi reali e XIRR: modulo condiviso `performance`
# ============================================================
from performance import (  # noqa: E402
    GIORNI_ANNO as _GIORNI_ANNO,
    storico_portafoglio_etf as _storico_portafoglio_etf,
    flussi_reali as _flussi_reali,
    valore_flussi as _valore_flussi,
    xirr as _xirr,
)


def _proietta_con_flussi_reali(flussi, data_inizio, oggi, anni, versamento_mensile,
                               rendimento_annuo_pct, step_up_annuo_pct, capitale_extra=0.0):
    """
    Proiezione a orizzonte FISSO [data_inizio, data_inizio + anni) costruita su:
      - passato (<= oggi): i tuoi versamenti REALI (date e importi veri);
      - futuro (> oggi): un PAC mensile nelle stesse ricorrenze mensili della
        data di inizio, con step-up annuo contato dal primo versamento futuro.
    Tutti i flussi sono capitalizzati allo stesso rendimento, quindi lo scarto
    rispetto allo storico reale misura SOLO la differenza di rendimento.

    Ritorna (df, date_pac_future): df con colonne data, capitale,
    versato_cumulato, guadagno (giornaliero nel passato, mensile nel futuro).
    """
    data_inizio = pd.Timestamp(data_inizio).normalize()
    oggi = pd.Timestamp(oggi).normalize()
    n_mesi = int(round(anni * 12))
    ricorrenze = pd.DatetimeIndex([data_inizio + pd.DateOffset(months=k) for k in range(n_mesi)])
    date_pac = ricorrenze[ricorrenze > oggi]

    importi_pac = np.array([
        versamento_mensile * (1 + step_up_annuo_pct / 100.0) ** (j // 12)
        for j in range(len(date_pac))
    ], dtype=float)

    passati = flussi[flussi.index <= oggi]
    date_flussi = passati.index.append(date_pac)
    importi = np.concatenate([passati.values.astype(float), importi_pac])
    if capitale_extra:
        date_flussi = pd.DatetimeIndex([data_inizio]).append(date_flussi)
        importi = np.concatenate([[float(capitale_extra)], importi])

    fine_passato = min(oggi, ricorrenze[-1]) if len(ricorrenze) else oggi
    griglia = pd.date_range(data_inizio, fine_passato, freq='D').append(date_pac)

    capitale = _valore_flussi(griglia, date_flussi, importi, rendimento_annuo_pct)
    versato = _valore_flussi(griglia, date_flussi, importi, 0.0)
    df = pd.DataFrame({'data': griglia, 'capitale': capitale, 'versato_cumulato': versato})
    df['guadagno'] = df['capitale'] - df['versato_cumulato']
    return df, date_pac


# ============================================================
# Simulazione Monte Carlo (incertezza sul rendimento futuro)
# ============================================================
def _proietta_montecarlo(valore_iniziale, importi_pac, rendimento_annuo_pct,
                         volatilita_annua_pct, n_simulazioni=1000, seed=42):
    """
    Simula n percorsi mensili partendo da `valore_iniziale` (il valore reale di
    oggi) e versando `importi_pac[m]` a ogni passo mensile m. I rendimenti
    mensili sono estratti da una normale con media e deviazione standard
    mensili coerenti con i parametri annui.

    Ritorna i percentili (5, 25, 50, 75, 95) per ogni mese e la distribuzione
    dei valori finali.
    """
    rng = np.random.default_rng(seed)
    importi_pac = np.asarray(importi_pac, dtype=float)
    mesi = len(importi_pac)

    mu_mensile = (1 + rendimento_annuo_pct / 100.0) ** (1 / 12) - 1
    sigma_mensile = (volatilita_annua_pct / 100.0) / np.sqrt(12)
    rendimenti = rng.normal(mu_mensile, sigma_mensile, size=(n_simulazioni, mesi))

    capitali = np.full(n_simulazioni, float(valore_iniziale))
    traiettorie = np.zeros((n_simulazioni, mesi))
    for m in range(mesi):
        capitali = capitali * (1 + rendimenti[:, m]) + importi_pac[m]
        traiettorie[:, m] = capitali

    percentili = {k: np.percentile(traiettorie, q, axis=0)
                  for k, q in (('p5', 5), ('p25', 25), ('p50', 50), ('p75', 75), ('p95', 95))}
    return percentili, traiettorie[:, -1]


# ============================================================
# Pianificazione per obiettivo (da oggi alla data di fine fissa)
# ============================================================
def _valore_finale_da_oggi(valore_oggi, oggi, date_pac, versamento, data_fine, rendimento_annuo_pct):
    """Valore a `data_fine` partendo dal valore reale di oggi e versando
    `versamento` costante in ciascuna data di `date_pac` (stessa
    capitalizzazione giornaliera della proiezione)."""
    anni = max(0.0, (pd.Timestamp(data_fine) - pd.Timestamp(oggi)).days / _GIORNI_ANNO)
    fv0 = valore_oggi * (1 + rendimento_annuo_pct / 100.0) ** anni
    if len(date_pac) == 0:
        return fv0
    fattore = _valore_flussi([data_fine], date_pac, np.ones(len(date_pac)), rendimento_annuo_pct)[0]
    return fv0 + versamento * fattore


def _versamento_per_obiettivo(valore_oggi, oggi, date_pac, obiettivo, data_fine, rendimento_annuo_pct):
    """Versamento mensile costante (sulle date PAC future) necessario per
    raggiungere `obiettivo` alla data di fine. 0 se gia' raggiungibile,
    None se non ci sono versamenti futuri e l'obiettivo non e' raggiunto."""
    fv0 = _valore_finale_da_oggi(valore_oggi, oggi, [], 0, data_fine, rendimento_annuo_pct)
    residuo = obiettivo - fv0
    if residuo <= 0:
        return 0.0
    if len(date_pac) == 0:
        return None
    fattore = _valore_flussi([data_fine], date_pac, np.ones(len(date_pac)), rendimento_annuo_pct)[0]
    return residuo / fattore


def _rendimento_per_obiettivo(valore_oggi, oggi, date_pac, versamento, obiettivo, data_fine):
    """Rendimento annuo (%) necessario per raggiungere l'obiettivo, per
    bisezione. None se serve piu' del 50%/anno."""
    def fv(r):
        return _valore_finale_da_oggi(valore_oggi, oggi, date_pac, versamento, data_fine, r)

    lo, hi = -50.0, 50.0
    if fv(hi) < obiettivo:
        return None
    if fv(lo) > obiettivo:
        return lo
    for _ in range(100):
        mid = (lo + hi) / 2
        if fv(mid) < obiettivo:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


# ============================================================
# View principale
# ============================================================
RENDIMENTO_PRUDENTE_DEFAULT = 7.0


def render_proiezioni_future():
    st.header("🔮 Proiezioni Future")
    st.markdown(
        "Confronta l'andamento **reale** del tuo portafoglio con le proiezioni e "
        "pianifica i prossimi anni. Modifica i parametri per capire **quale strategia "
        "adottare** per raggiungere un obiettivo."
    )

    transazioni = st.session_state.get('etf_transactions', [])
    stime = _stima_parametri_portafoglio()
    flussi = _flussi_reali(transazioni)

    # Storico reale del portafoglio ETF dal primo investimento ad oggi
    # (prezzi da etf_price_history, piu' aggiornati di etf_prices).
    try:
        from database import get_etf_history
        df_storico = _storico_portafoglio_etf(transazioni, get_etf_history())
    except Exception:
        df_storico = pd.DataFrame()

    oggi = pd.Timestamp.now().normalize()
    ha_storico = not flussi.empty
    # Orizzonte FISSO: parte dal primo versamento ETF reale.
    data_inizio = flussi.index.min() if ha_storico else oggi
    valore_oggi = (float(df_storico['valore'].iloc[-1]) if not df_storico.empty
                   else float(stime['valore_attuale'] or 0.0))
    # Rendimento reale ponderato per i flussi (XIRR) sui versamenti reali.
    xirr = _xirr(flussi, valore_oggi, oggi) if (ha_storico and not df_storico.empty) else None

    media_spalmata = stime['versamento_medio_mensile']
    pac_tipico = stime['versamento_mediano_acquisto']

    # --- Scelta di come stimare il versamento futuro -------------------
    # SOLO ETF: il PAC riguarda gli ETF, i bond sono acquisti spot.
    st.markdown("**Base di calcolo del versamento ricorrente futuro** (solo PAC ETF)")
    opzioni_base = []
    if media_spalmata:
        opzioni_base.append(f"Media spalmata su tutti i mesi · €{_fx(media_spalmata, 0)}/mese")
    if pac_tipico:
        opzioni_base.append(f"PAC tipico (mediana dei mesi con acquisti) · €{_fx(pac_tipico, 0)}/mese")
    opzioni_base.append("Personalizzato")

    scelta_base = st.radio(
        "Come stimare il versamento mensile futuro?",
        opzioni_base, index=0, horizontal=False,
        help=(
            "Media spalmata = capitale ETF investito / mesi totali di calendario "
            "(diluita dai mesi senza acquisti). "
            "PAC tipico = importo mediano nei soli mesi in cui hai comprato "
            "(piu' vicino al tuo versamento abituale)."
        )
    )
    if scelta_base.startswith("Media spalmata"):
        versamento_default = media_spalmata or 300.0
    elif scelta_base.startswith("PAC tipico"):
        versamento_default = pac_tipico or 300.0
    else:
        versamento_default = media_spalmata or pac_tipico or 300.0

    # Riepilogo dei dati storici usati come base
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.metric(
            "Inizio proiezione (primo versamento)",
            data_inizio.strftime("%d/%m/%Y") if ha_storico else "oggi",
            help="La proiezione parte dal tuo primo acquisto ETF ed è fissa: "
                 "l'orizzonte si conta da questa data."
        )
    with c2:
        st.metric(
            "Valore attuale ETF", f"€{_fx(valore_oggi, 0)}",
            help="Valore odierno del comparto ETF ricostruito dallo storico prezzi "
                 "(quote possedute × ultimo prezzo di chiusura disponibile)."
        )
    with c3:
        if ha_storico:
            st.metric(
                "Versato netto ETF", f"€{_fx(flussi.sum(), 0)}",
                help=(
                    f"Acquisti meno incassi da vendite. {stime['n_operazioni']} acquisti in "
                    f"{stime['mesi_storici']} mesi di calendario ({stime['mesi_con_acquisti']} "
                    f"con almeno un acquisto)."
                )
            )
        else:
            st.metric("Versato netto ETF", "n/d")
    with c4:
        st.metric(
            "Rendimento reale (XIRR)", f"{_fx(xirr, 2, migliaia=False)}%" if xirr is not None else "n/d",
            help="Rendimento annuo ponderato per i flussi: tiene conto di quando hai "
                 "versato ogni importo (corretto per un PAC, a differenza del CAGR "
                 "calcolato sul solo rapporto valore/costo)."
        )

    st.info(
        "ℹ️ **Logica della proiezione** — Orizzonte **fisso** dal primo versamento. "
        "Fino a oggi le proiezioni usano i tuoi **versamenti reali** (date e importi "
        "veri), capitalizzati al rendimento dello scenario: lo scarto con la linea reale "
        "misura **solo la differenza di rendimento**. Da oggi in poi si aggiunge un PAC "
        "mensile. Perimetro **solo ETF** (i bond, comprati spot, sono esclusi). Le "
        "**vendite** ETF entrano come incassi (flussi negativi): il versato è al netto "
        "di quanto hai già riscosso vendendo. Importi al lordo delle tasse."
    )

    st.divider()

    # ---------------- Parametri configurabili ----------------
    st.subheader("⚙️ Parametri della proiezione")

    col1, col2, col3 = st.columns(3)
    with col1:
        versamento_mensile = st.number_input(
            "Versamento mensile PAC futuro (€)",
            min_value=0.0, value=float(round(versamento_default, 2)), step=50.0, format="%.2f",
            help="Solo PAC ETF ricorrente, applicato dal prossimo mese in poi. "
                 "Precompilato con la media storica dei tuoi acquisti ETF."
        )
        capitale_extra = st.number_input(
            "Capitale aggiuntivo al primo versamento (€)",
            min_value=0.0, value=0.0 if ha_storico else float(round(valore_oggi, 2)),
            step=500.0, format="%.2f",
            help="Capitale gia' presente alla data di inizio oltre ai versamenti reali "
                 "(di norma 0)."
        )
    with col2:
        anni = st.slider("Orizzonte temporale (anni)", min_value=1, max_value=40, value=15, step=1)
        rendimento_annuo = st.slider(
            "Rendimento annuo atteso (%)",
            min_value=-5.0, max_value=15.0, value=RENDIMENTO_PRUDENTE_DEFAULT, step=0.5,
            help="Default prudente al 7%. "
                 + (f"Il tuo rendimento reale finora (XIRR) è {_fx(xirr, 2, migliaia=False)}%, ma viene da un "
                    "periodo breve e favorevole: non è detto che si ripeta su 15 anni."
                    if xirr is not None else "")
        )
    with col3:
        step_up = st.slider(
            "Step-up annuale versamento (%)",
            min_value=0.0, max_value=20.0, value=0.0, step=0.5,
            help="Aumento percentuale del PAC futuro ogni 12 versamenti."
        )
        inflazione = st.slider(
            "Inflazione attesa (%)",
            min_value=0.0, max_value=8.0, value=2.0, step=0.5,
            help="Usata per mostrare il potere d'acquisto, a prezzi di oggi, del capitale finale."
        )

    with st.expander("🎲 Parametri avanzati (scenario con incertezza)"):
        col_a, col_b = st.columns(2)
        with col_a:
            volatilita = st.slider(
                "Volatilità annua attesa (%)",
                min_value=0.0, max_value=40.0, value=15.0, step=1.0,
                help="Deviazione standard dei rendimenti. Più alta = scenari più dispersi. "
                     "S&P 500 ~15-20%, portafoglio bilanciato ~8-12%."
            )
            spread_scenari = st.slider(
                "Spread scenari ottimistico/pessimistico (±%)",
                min_value=1.0, max_value=8.0, value=3.0, step=0.5,
                help="Quanto si discostano gli scenari ottimistico e pessimistico dal rendimento atteso."
            )
        with col_b:
            n_sim = st.select_slider(
                "Numero di simulazioni Monte Carlo",
                options=[200, 500, 1000, 2000, 5000], value=1000,
                help="Più simulazioni = bande di confidenza più stabili (ma calcolo più lento)."
            )

    # ---------------- Calcolo proiezioni ----------------
    def proietta(r):
        return _proietta_con_flussi_reali(flussi, data_inizio, oggi, anni, versamento_mensile,
                                          r, step_up, capitale_extra)

    df_atteso, date_pac = proietta(rendimento_annuo)
    df_ott, _ = proietta(rendimento_annuo + spread_scenari)
    df_pess, _ = proietta(rendimento_annuo - spread_scenari)
    data_fine = df_atteso['data'].iloc[-1]
    importi_pac = np.array([versamento_mensile * (1 + step_up / 100.0) ** (j // 12)
                            for j in range(len(date_pac))], dtype=float)

    capitale_finale = df_atteso['capitale'].iloc[-1]
    versato_totale = df_atteso['versato_cumulato'].iloc[-1]
    guadagno_totale = capitale_finale - versato_totale
    anni_a_fine = max(0.0, (data_fine - oggi).days / _GIORNI_ANNO)
    capitale_reale = capitale_finale / ((1 + inflazione / 100.0) ** anni_a_fine)
    # Stesso piano ma partendo dal valore REALE di oggi
    fv_da_reale = valore_oggi * (1 + rendimento_annuo / 100.0) ** anni_a_fine + (
        _valore_flussi([data_fine], date_pac, importi_pac, rendimento_annuo)[0] if len(date_pac) else 0.0
    )

    # ---------------- Risultati sintetici ----------------
    st.divider()
    st.subheader(f"📊 Risultato atteso tra {anni} anni")
    st.caption(f"Orizzonte fisso: dal {data_inizio:%d/%m/%Y} (primo versamento) al {data_fine:%m/%Y}.")

    m1, m2, m3, m4 = st.columns(4)
    with m1:
        st.metric(f"Capitale finale ({_fx(rendimento_annuo, 1, migliaia=False)}% dall'inizio)", f"€{_fx(capitale_finale, 0)}",
                  help="Se dal primo versamento avessi reso sempre il rendimento atteso.")
    with m2:
        st.metric("Capitale finale partendo da oggi", f"€{_fx(fv_da_reale, 0)}",
                  delta=f"€{_fx(fv_da_reale - capitale_finale, 0)} vs piano",
                  help=f"Valore reale di oggi (€{_fx(valore_oggi, 0)}) fatto crescere al "
                       f"{_fx(rendimento_annuo, 1, migliaia=False)}% con il PAC futuro.")
    with m3:
        st.metric("Totale versato", f"€{_fx(versato_totale, 0)}",
                  help=f"Reale finora (€{_fx(flussi.sum(), 0)}) + PAC futuro. "
                       f"Guadagno da rendimenti nel piano: €{_fx(guadagno_totale, 0)}.")
    with m4:
        st.metric("Valore reale (netto inflazione)", f"€{_fx(capitale_reale, 0)}",
                  help=f"Capitale finale del piano a prezzi di oggi con inflazione al {_fx(inflazione, 1, migliaia=False)}%.")

    st.caption(
        f"Scenario ottimistico ({_fx(rendimento_annuo + spread_scenari, 1, migliaia=False)}%): "
        f"**€{_fx(df_ott['capitale'].iloc[-1], 0)}**  |  "
        f"Scenario pessimistico ({_fx(rendimento_annuo - spread_scenari, 1, migliaia=False)}%): "
        f"**€{_fx(df_pess['capitale'].iloc[-1], 0)}**"
    )

    # ---------------- Grafico scenari deterministici ----------------
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=df_ott['data'], y=df_ott['capitale'], name=f"Ottimistico ({_fx(rendimento_annuo + spread_scenari, 1, migliaia=False)}%)",
        line=dict(color='rgba(44,160,44,0.6)', width=1)
    ))
    fig.add_trace(go.Scatter(
        x=df_pess['data'], y=df_pess['capitale'], name=f"Pessimistico ({_fx(rendimento_annuo - spread_scenari, 1, migliaia=False)}%)",
        line=dict(color='rgba(214,39,40,0.6)', width=1), fill='tonexty', fillcolor='rgba(31,119,180,0.08)'
    ))
    fig.add_trace(go.Scatter(
        x=df_atteso['data'], y=df_atteso['capitale'], name=f"Atteso ({_fx(rendimento_annuo, 1, migliaia=False)}%)",
        line=dict(color='#1f77b4', width=3)
    ))
    fig.add_trace(go.Scatter(
        x=df_atteso['data'], y=df_atteso['versato_cumulato'], name="Capitale versato (reale + PAC futuro)",
        line=dict(color='#888', width=2, dash='dash')
    ))
    if not df_storico.empty:
        fig.add_trace(go.Scatter(
            x=df_storico['data'], y=df_storico['valore'], name="Storico portafoglio ETF (reale)",
            line=dict(color='#ff7f0e', width=3)
        ))
    else:
        st.caption("Storico del portafoglio non disponibile (mancano transazioni o prezzi storici).")

    fig.update_layout(
        title="Evoluzione del capitale: storico reale e scenari a confronto",
        xaxis_title="Anno", yaxis_title="Capitale (€)",
        height=450, hovermode='x unified', margin=dict(t=50, b=10)
    )
    if ha_storico:
        fig.add_vline(x=oggi, line=dict(color='#aaa', width=1, dash='dot'))
        # Zoom sul periodo gia' trascorso: su 15 anni il tratto storico resta schiacciato.
        if st.toggle("🔍 Zoom sul periodo storico (dal primo versamento a oggi)", value=True,
                     key="zoom_storico_proiezioni"):
            fine_zoom = oggi + pd.DateOffset(months=2)
            y_max = max(
                df_ott.loc[df_ott['data'] <= fine_zoom, 'capitale'].max(),
                df_storico['valore'].max() if not df_storico.empty else 0,
            )
            fig.update_xaxes(range=[data_inizio - pd.DateOffset(days=10), fine_zoom])
            fig.update_yaxes(range=[0, y_max * 1.08])
    st.plotly_chart(fig, use_container_width=True)

    # ---------------- Confronto reale vs scenari ad oggi ----------------
    if ha_storico and not df_storico.empty and oggi <= data_fine:
        def a_oggi(df):
            return float(df.loc[df['data'] <= oggi, 'capitale'].iloc[-1])

        att, ott, pess = a_oggi(df_atteso), a_oggi(df_ott), a_oggi(df_pess)
        r1, r2, r3, r4 = st.columns(4)
        with r1:
            st.metric("Oggi: valore reale", f"€{_fx(valore_oggi, 0)}",
                      help="Stessi versamenti reali di tutti gli scenari: la differenza è solo rendimento.")
        with r2:
            st.metric(f"vs Atteso ({_fx(rendimento_annuo, 1, migliaia=False)}%)", f"€{_fx(att, 0)}",
                      delta=f"€{_fx(valore_oggi - att, 0)}")
        with r3:
            st.metric(f"vs Ottimistico ({_fx(rendimento_annuo + spread_scenari, 1, migliaia=False)}%)", f"€{_fx(ott, 0)}",
                      delta=f"€{_fx(valore_oggi - ott, 0)}")
        with r4:
            st.metric(f"vs Pessimistico ({_fx(rendimento_annuo - spread_scenari, 1, migliaia=False)}%)", f"€{_fx(pess, 0)}",
                      delta=f"€{_fx(valore_oggi - pess, 0)}")
        if xirr is not None:
            st.caption(f"Rendimento reale (XIRR) {_fx(xirr, 2, migliaia=False)}% contro {_fx(rendimento_annuo, 1, migliaia=False)}% atteso: "
                       f"{_fx(xirr - rendimento_annuo, 2, migliaia=False, segno=True)} punti percentuali annui.")

    # ---------------- Monte Carlo ----------------
    st.divider()
    st.subheader("🎲 Analisi probabilistica (Monte Carlo)")
    st.caption(
        "Parte dal valore **reale** di oggi e simula migliaia di percorsi di mercato futuri "
        "con volatilità, per stimare un intervallo di esiti plausibili alla data di fine."
    )

    if len(date_pac) == 0:
        st.info("L'orizzonte scelto termina entro oggi: nessun periodo futuro da simulare.")
    else:
        percentili, finali = _proietta_montecarlo(
            valore_oggi, importi_pac, rendimento_annuo, volatilita, n_simulazioni=int(n_sim)
        )
        date_mc = pd.DatetimeIndex([oggi]).append(date_pac)

        def con_oggi(arr):
            return np.concatenate([[valore_oggi], arr])

        fig_mc = go.Figure()
        fig_mc.add_trace(go.Scatter(x=date_mc, y=con_oggi(percentili['p95']), name="95° percentile",
                                    line=dict(width=0), showlegend=False))
        fig_mc.add_trace(go.Scatter(x=date_mc, y=con_oggi(percentili['p5']), name="Intervallo 5°-95°",
                                    line=dict(width=0), fill='tonexty', fillcolor='rgba(31,119,180,0.15)'))
        fig_mc.add_trace(go.Scatter(x=date_mc, y=con_oggi(percentili['p75']), name="75° percentile",
                                    line=dict(width=0), showlegend=False))
        fig_mc.add_trace(go.Scatter(x=date_mc, y=con_oggi(percentili['p25']), name="Intervallo 25°-75°",
                                    line=dict(width=0), fill='tonexty', fillcolor='rgba(31,119,180,0.3)'))
        fig_mc.add_trace(go.Scatter(x=date_mc, y=con_oggi(percentili['p50']), name="Mediana",
                                    line=dict(color='#1f77b4', width=3)))
        if not df_storico.empty:
            fig_mc.add_trace(go.Scatter(x=df_storico['data'], y=df_storico['valore'],
                                        name="Storico portafoglio ETF (reale)",
                                        line=dict(color='#ff7f0e', width=3)))
        fig_mc.update_layout(
            title=f"Distribuzione degli esiti ({int(n_sim)} simulazioni)",
            xaxis_title="Anno", yaxis_title="Capitale (€)",
            height=450, hovermode='x unified', margin=dict(t=50, b=10)
        )
        st.plotly_chart(fig_mc, use_container_width=True)

        mc1, mc2, mc3 = st.columns(3)
        with mc1:
            st.metric("Caso sfavorevole (5%)", f"€{_fx(np.percentile(finali, 5), 0)}",
                      help="Solo il 5% degli scenari finisce sotto questo valore.")
        with mc2:
            st.metric("Caso mediano (50%)", f"€{_fx(np.percentile(finali, 50), 0)}")
        with mc3:
            st.metric("Caso favorevole (95%)", f"€{_fx(np.percentile(finali, 95), 0)}",
                      help="Solo il 5% degli scenari supera questo valore.")

    # ---------------- Pianificazione per obiettivo ----------------
    st.divider()
    st.subheader("🎯 Pianifica per un obiettivo")
    st.caption(f"Parto dal valore reale di oggi (€{_fx(valore_oggi, 0)}) e calcolo cosa serve "
               f"per arrivare all'obiettivo entro {data_fine:%m/%Y}.")

    col_o1, col_o2 = st.columns(2)
    with col_o1:
        obiettivo = st.number_input(
            "Obiettivo di capitale (€)",
            min_value=0.0, value=float(round(max(fv_da_reale, 100000), -3)), step=5000.0, format="%.2f"
        )
    with col_o2:
        modalita = st.radio(
            "Cosa vuoi calcolare?",
            ["Versamento mensile necessario", "Rendimento annuo necessario"],
            help="Data di fine fissa: scopri la leva su cui agire."
        )

    if modalita == "Versamento mensile necessario":
        pmt = _versamento_per_obiettivo(valore_oggi, oggi, date_pac, obiettivo, data_fine, rendimento_annuo)
        if pmt is None:
            st.error("Nessun versamento futuro nell'orizzonte scelto: allunga l'orizzonte.")
        elif pmt == 0.0:
            st.success(
                f"🎉 Con il valore attuale e un rendimento del {_fx(rendimento_annuo, 1, migliaia=False)}% "
                f"raggiungi l'obiettivo senza versamenti aggiuntivi."
            )
        else:
            delta = pmt - versamento_mensile
            st.success(
                f"Per raggiungere **€{_fx(obiettivo, 0)}** entro **{data_fine:%m/%Y}** "
                f"(rendimento {_fx(rendimento_annuo, 1, migliaia=False)}%) devi versare **€{_fx(pmt, 0)}/mese** "
                f"per {len(date_pac)} mesi."
            )
            if delta > 0:
                st.info(f"➕ Sono **€{_fx(delta, 0)}/mese in più** rispetto al versamento impostato (€{_fx(versamento_mensile, 0)}).")
            else:
                st.info(f"✅ È **€{_fx(abs(delta), 0)}/mese in meno** rispetto al versamento impostato: hai margine.")
    else:
        r = _rendimento_per_obiettivo(valore_oggi, oggi, date_pac, versamento_mensile, obiettivo, data_fine)
        if r is None:
            st.error(
                "Obiettivo non raggiungibile con un rendimento ragionevole (<50%/anno) "
                "mantenendo questo versamento. Aumenta il versamento, l'orizzonte o riduci l'obiettivo."
            )
        else:
            st.success(
                f"Per raggiungere **€{_fx(obiettivo, 0)}** entro **{data_fine:%m/%Y}** versando "
                f"**€{_fx(versamento_mensile, 0)}/mese** serve un rendimento annuo del **{_fx(r, 2, migliaia=False)}%**."
            )
            if r > rendimento_annuo + 2:
                st.warning(
                    f"⚠️ È {_fx(r - rendimento_annuo, 1, migliaia=False)} punti sopra il tuo rendimento atteso ({_fx(rendimento_annuo, 1, migliaia=False)}%): "
                    "obiettivo ambizioso, valuta più rischio o più versamenti."
                )
            elif r < rendimento_annuo:
                st.info("✅ È sotto il tuo rendimento atteso: obiettivo prudente e ben raggiungibile.")

    # ---------------- Dettaglio anno per anno ----------------
    with st.expander("📅 Dettaglio anno per anno (scenario atteso)"):
        anniversari = [data_inizio + pd.DateOffset(years=k) for k in range(1, anni + 1)]
        idx = df_atteso.set_index('data')
        righe = []
        for k, d in enumerate(anniversari, start=1):
            d_eff = min(d, data_fine)
            riga = idx.loc[idx.index <= d_eff].iloc[-1]
            reale = (float(df_storico.loc[df_storico['data'] <= d_eff, 'valore'].iloc[-1])
                     if (not df_storico.empty and d_eff <= oggi) else np.nan)
            righe.append({'Anno': k, 'Data': d_eff.strftime('%m/%Y'), 'Capitale (€)': riga['capitale'],
                          'Reale (€)': reale, 'Versato (€)': riga['versato_cumulato'],
                          'Guadagno (€)': riga['guadagno']})
        st.dataframe(
            tabella(pd.DataFrame(righe), {c: ",.0f" for c in
                                          ['Capitale (€)', 'Reale (€)', 'Versato (€)', 'Guadagno (€)']}),
            hide_index=True, use_container_width=True,
        )

    st.caption(
        "⚠️ Le proiezioni sono stime basate su ipotesi di rendimento costante e non "
        "garantiscono risultati futuri. I rendimenti reali variano nel tempo."
    )
