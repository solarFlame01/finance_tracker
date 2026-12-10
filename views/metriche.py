from formato import fx as _fx
import streamlit as st
import plotly.graph_objects as go
import pandas as pd
import numpy as np


# Sezione Metriche (placeholder)
def render_metriche():
    st.header("📐 Metriche Avanzate")
    
    # Due pulsanti affiancati
    col_btn1, col_btn2 = st.columns(2)
    
    with col_btn1:
        if st.button("🔄 Aggiorna Storico", use_container_width=True):
            from finance_info import get_all_etf_history
            from database import get_etf_list
            
            etf_list = get_etf_list()
            for etf in etf_list:
                get_all_etf_history(str(etf['etf_ticker']))
            st.success("✅ Storico aggiornato per tutti gli ETF")
    
    with col_btn2:
        if st.button("🔄 Ricalcola Tutte le Correlazioni", use_container_width=True):
            with st.spinner("Calcolo in corso... Questo potrebbe richiedere alcuni minuti"):
                from finance_info import calculate_all_etf_correlations
                stats = calculate_all_etf_correlations()
                st.success(f"✅ Completato: {stats['successful']}/{stats['total_pairs']} correlazioni calcolate")
                if stats['failed'] > 0:
                    with st.expander(f"⚠️ Mostra {stats['failed']} errori"):
                        for error in stats['errors']:
                            st.text(error)
                st.rerun()
    
    # ------------------------------------------------------------------
    # Rendimento, volatilita' e Sharpe del portafoglio ETF
    # ------------------------------------------------------------------
    # Tutte le metriche partono dagli stessi dati (transazioni + storico
    # prezzi deduplicato) del modulo `performance`, cosi' sono coerenti con
    # Proiezioni future e Rendimento annuo.
    from database import get_etf_history
    import performance as perf

    transazioni = st.session_state.get('etf_transactions', [])
    storico_prezzi = get_etf_history()
    df_storico = perf.storico_portafoglio_etf(transazioni, storico_prezzi)
    rendimenti = perf.rendimenti_giornalieri(transazioni, storico_prezzi)
    flussi = perf.flussi_reali(transazioni)

    with st.sidebar:
        st.subheader("⚙️ Impostazioni Sharpe Ratio")
        risk_free_rate = st.slider(
            "Rendimento Risk-Free (Bond 10Y)",
            min_value=0.0, max_value=10.0, value=3.5, step=0.1,
            help="Tasso di rendimento privo di rischio. Per l'Italia: ~3.51%, Per USA: ~4.17%"
        )

    if df_storico.empty or rendimenti.empty or flussi.empty:
        st.warning("Dati insufficienti per calcolare le metriche (servono transazioni e storico prezzi).")
    else:
        data_inizio = flussi.index.min()
        data_ultimo_prezzo = rendimenti.index[-1]
        valore_attuale = float(df_storico['valore'].iloc[-1])
        versato = float(flussi.sum())

        xirr = perf.xirr(flussi, valore_attuale, df_storico['data'].iloc[-1])
        twr_ann = perf.twr_annualizzato(rendimenti, data_inizio)
        twr_tot = perf.twr_cumulato(rendimenti)
        daily_vol = float(rendimenti.std(ddof=1)) * 100
        annual_vol = daily_vol * np.sqrt(perf.GIORNI_TRADING)
        sharpe = ((twr_ann - risk_free_rate) / annual_vol) if (twr_ann is not None and annual_vol > 0) else None
        giorni_trading = int(len(rendimenti))

        def interpret_sharpe_ratio(s):
            if s is None:
                return "N/A", "off"
            if s < 1.0:
                return "Sub-Par", "inverse"
            if s < 2.0:
                return "Accettabile", "normal"
            if s < 3.0:
                return "Buono", "normal"
            return "Eccezionale", "normal"

        def interpret_volatility(v):
            if v < 12:
                return "Bassa", "normal"
            if v < 18:
                return "Moderata", "off"
            if v < 25:
                return "Alta", "inverse"
            return "Molto Alta", "inverse"

        interpretation_sharpe, delta_color_sharpe = interpret_sharpe_ratio(sharpe)
        interpretation_vol, delta_color_vol = interpret_volatility(annual_vol)

        st.caption(
            f"Perimetro ETF · dal {data_inizio:%d/%m/%Y} al {data_ultimo_prezzo:%d/%m/%Y} "
            f"(ultimo prezzo di chiusura disponibile) · valore €{_fx(valore_attuale, 2)} "
            f"su €{_fx(versato, 2)} versati netti (acquisti − incassi da vendite)."
        )

        col_metrics1, col_metrics2, col_metrics3 = st.columns(3)
        with col_metrics1:
            st.metric(
                "Rendimento annuo (XIRR)", f"{_fx(xirr, 2, migliaia=False)}%" if xirr is not None else "N/A",
                help="Rendimento ponderato per i flussi: tiene conto di quando hai versato "
                     "ogni importo. È il rendimento effettivo dei TUOI soldi."
            )
        with col_metrics2:
            st.metric(
                "Rendimento annuo (TWR)", f"{_fx(twr_ann, 2, migliaia=False)}%" if twr_ann is not None else "N/A",
                delta=f"{_fx(twr_tot, 2, migliaia=False, segno=True)}% cumulato" if twr_tot is not None else None,
                delta_color="off",
                help="Rendimento time-weighted: performance degli investimenti al netto "
                     "dei versamenti (non dipende da quando e quanto versi). È il dato "
                     "confrontabile con un ETF o un benchmark."
            )
        with col_metrics3:
            st.metric(
                "Sharpe Ratio", f"{_fx(sharpe, 3, migliaia=False)}" if sharpe is not None else "N/A",
                delta=interpretation_sharpe, delta_color=delta_color_sharpe,
                help=f"(TWR annuo − risk-free) / volatilità annua. Risk-free: {_fx(risk_free_rate, 2, migliaia=False)}%\n\n"
                     f"< 1.0: Sub-Par | 1.0-2.0: Accettabile | 2.0-3.0: Buono | > 3.0: Eccezionale"
            )

        col_metrics4, col_metrics5 = st.columns(2)
        with col_metrics4:
            st.metric(
                "Volatilità Annualizzata", f"{_fx(annual_vol, 2, migliaia=False)}%",
                delta=interpretation_vol, delta_color=delta_color_vol,
                help="Deviazione standard dei rendimenti giornalieri del PORTAFOGLIO × √252 "
                     "(pesi reali e correlazioni tra ETF inclusi).\n\n"
                     "< 12%: Bassa | 12-18%: Moderata | 18-25%: Alta | > 25%: Molto Alta"
            )
        with col_metrics5:
            st.metric(
                "Volatilità Giornaliera", f"{_fx(daily_vol, 3, migliaia=False)}%",
                help="Deviazione standard dei rendimenti giornalieri del portafoglio."
            )

        with st.expander("📖 Formule e Interpretazioni"):
            col_exp1, col_exp2 = st.columns(2)
            with col_exp1:
                st.markdown("""
                **Rendimento giornaliero del portafoglio (TWR)**

                `r_t = Σ qᵢ(t−1)·Pᵢ(t) / Σ qᵢ(t−1)·Pᵢ(t−1) − 1`

                Variazione di valore delle quote già possedute a inizio giornata:
                i versamenti non gonfiano il rendimento.

                **Sharpe Ratio = (TWR annuo − Rf) / σ annua**

                - **< 1.0**: Sub-par · **1.0 - 2.0**: Accettabile
                - **2.0 - 3.0**: Buono · **> 3.0**: Eccezionale
                """)
            with col_exp2:
                st.markdown("""
                **XIRR**: tasso annuo r per cui la somma dei versamenti capitalizzati,
                `Σ fᵢ·(1+r)^(giorni/365.25)`, è uguale al valore attuale.

                **Volatilità = σ(r_t) × √252**

                **Benchmark:** Bond governativi 2-5% · S&P 500 15-20% ·
                Portafogli diversificati 12-18% · Emergenti 20-25%
                """)

            st.divider()
            st.markdown("### 🔍 Analisi Portafoglio")
            excess_return = (twr_ann - risk_free_rate) if twr_ann is not None else None
            giorni_totali = (data_ultimo_prezzo - data_inizio).days
            col_detail1, col_detail2 = st.columns(2)
            with col_detail1:
                st.markdown(f"""
                **Periodo di Investimento:**
                - Data inizio: **{data_inizio:%d/%m/%Y}**
                - Ultimo prezzo: **{data_ultimo_prezzo:%d/%m/%Y}**
                - Giorni totali: **{giorni_totali}**
                - Anni: **{_fx(giorni_totali / perf.GIORNI_ANNO, 2, migliaia=False)}**
                - Giorni di borsa: **{giorni_trading}**
                """)
            with col_detail2:
                st.markdown(f"""
                **Componenti Sharpe Ratio:**
                - TWR annuo: **{_fx(twr_ann, 2, migliaia=False)}%**
                - Risk-Free: **{_fx(risk_free_rate, 2, migliaia=False)}%**
                - Excess Return: **{_fx(excess_return, 2, migliaia=False)}%**
                - Volatilità: **{_fx(annual_vol, 2, migliaia=False)}%**
                - **Sharpe: {_fx(sharpe, 3, migliaia=False)}**
                """ if sharpe is not None else "Sharpe non calcolabile.")

            if annual_vol > 20:
                st.warning(f"⚠️ Volatilità alta ({_fx(annual_vol, 2, migliaia=False)}%). Considera maggiore diversificazione.")
            if sharpe is not None:
                if sharpe < 0.5 and excess_return > 0:
                    st.warning(f"⚠️ Sharpe basso ({_fx(sharpe, 3, migliaia=False)}) nonostante rendimento positivo: volatilità elevata.")
                elif sharpe >= 1.0:
                    st.success(f"✅ Sharpe {_fx(sharpe, 3, migliaia=False)}: buon equilibrio rischio/rendimento.")

    # --- NUOVA SEZIONE: MATRICE DI CORRELAZIONE ---
    st.divider()
    st.subheader("🔗 Matrice di Correlazione ETF")
    
    from database import get_etf_list
    
    # Tabs per separare la matrice dal calcolo singolo
    tab1, tab2 = st.tabs(["📊 Matrice Completa", "🔢 Calcolo Singolo"])
    
    with tab1:
        # Recupera le correlazioni dal database
        try:
            from database import get_etf_correlations
                            
            correlations_data = get_etf_correlations()
            
            if not correlations_data:
                st.info("📭 Nessuna correlazione trovata. Clicca su 'Ricalcola Tutte le Correlazioni' per iniziare.")
            else:
                # Ottieni la data dell'ultimo calcolo
                last_calc_date = pd.to_datetime(correlations_data[0]['calculation_date'])
                st.caption(f"Ultimo aggiornamento: {last_calc_date.strftime('%d/%m/%Y %H:%M')}")
                
                # Costruisci la matrice di correlazione
                etf_list = get_etf_list()
                tickers = sorted([etf['etf_ticker'] for etf in etf_list])
                
                # Inizializza matrice con 1 sulla diagonale
                corr_matrix = pd.DataFrame(np.eye(len(tickers)), 
                                            index=tickers, 
                                            columns=tickers)
                
                # Popola la matrice con i dati dal database
                for corr in correlations_data:
                    etf1 = corr['etf_symbol_1']
                    etf2 = corr['etf_symbol_2']
                    value = corr['correlation_coefficient']
                    
                    # La matrice è simmetrica
                    if etf1 in tickers and etf2 in tickers:
                        corr_matrix.loc[etf1, etf2] = value
                        corr_matrix.loc[etf2, etf1] = value
                
                # Statistiche aggiuntive - PRIMA RIGA (4 metriche base)
                st.subheader("📊 Statistiche Correlazione")
                
                # Estrai solo i valori triangolari superiori (escludendo la diagonale)
                mask = np.triu(np.ones_like(corr_matrix, dtype=bool), k=1)
                correlations_values = corr_matrix.where(mask).stack().values
                
                # Rimuovi esplicitamente i valori NaN per evitare errori nei calcoli di NumPy
                correlations_values = correlations_values[~np.isnan(correlations_values)]
                
                col_stat1, col_stat2, col_stat3, col_stat4 = st.columns(4)
                
                with col_stat1:
                    st.metric("Correlazione Media", f"{_fx(np.mean(correlations_values), 3, migliaia=False)}")
                with col_stat2:
                    st.metric("Correlazione Massima", f"{_fx(np.max(correlations_values), 3, migliaia=False)}")
                with col_stat3:
                    st.metric("Correlazione Minima", f"{_fx(np.min(correlations_values), 3, migliaia=False)}")
                with col_stat4:
                    st.metric("Deviazione Standard", f"{_fx(np.std(correlations_values), 3, migliaia=False)}")
                
                # SECONDA RIGA - Nuove metriche avanzate
                col_stat5, col_stat6, col_stat7, col_stat8 = st.columns(4)
                
                with col_stat5:
                    median_corr = np.median(correlations_values)
                    st.metric("Mediana Correlazione", f"{_fx(median_corr, 3, migliaia=False)}",
                             help="Più robusta agli outlier rispetto alla media")
                
                with col_stat6:
                    percentile_25 = np.percentile(correlations_values, 25)
                    st.metric("Percentile 25°", f"{_fx(percentile_25, 3, migliaia=False)}",
                             help="25% delle correlazioni sono inferiori a questo valore")
                
                with col_stat7:
                    percentile_75 = np.percentile(correlations_values, 75)
                    st.metric("Percentile 75°", f"{_fx(percentile_75, 3, migliaia=False)}",
                             help="75% delle correlazioni sono inferiori a questo valore")
                
                with col_stat8:
                    high_corr_count = np.sum(correlations_values > 0.7)
                    total_pairs = len(correlations_values)
                    high_corr_pct = (high_corr_count / total_pairs * 100) if total_pairs > 0 else 0
                    st.metric("Coppie Alta Correlazione", f"{high_corr_count}",
                             delta=f"{_fx(high_corr_pct, 1, migliaia=False)}% del totale",
                             delta_color="inverse",
                             help="Numero di coppie con correlazione > 0.7 (ridotta diversificazione)")
                
                # Interpretazione della diversificazione
                if high_corr_pct > 30:
                    diversification_status = "⚠️ Attenzione: Bassa diversificazione"
                    diversification_color = "warning"
                elif high_corr_pct > 15:
                    diversification_status = "🟡 Diversificazione moderata"
                    diversification_color = "normal"
                else:
                    diversification_status = "✅ Buona diversificazione"
                    diversification_color = "success"
                
                if diversification_color == "warning":
                    st.warning(diversification_status)
                elif diversification_color == "success":
                    st.success(diversification_status)
                else:
                    st.info(diversification_status)
                
                # Matrice di correlazione - RIGA COMPLETA
                fig = go.Figure(data=go.Heatmap(
                    z=corr_matrix.values,
                    x=corr_matrix.columns,
                    y=corr_matrix.index,
                    colorscale='RdYlGn',
                    zmid=0,
                    zmin=-1,
                    zmax=1,
                    texttemplate='%{z:.3f}',
                    textfont={"size": 10},
                    colorbar=dict(
                        title="Correlazione",
                        tickvals=[-1, -0.5, 0, 0.5, 1],
                        ticktext=['-1.0', '-0.5', '0.0', '0.5', '1.0']
                    ),
                    hovertemplate='%{y} vs %{x}<br>Correlazione: %{z:.4f}<extra></extra>'
                ))
                
                fig.update_layout(
                    title="Matrice di Correlazione degli ETF",
                    xaxis_title="ETF",
                    yaxis_title="ETF",
                    height=600,
                    xaxis={'side': 'bottom'},
                    yaxis={'autorange': 'reversed'}
                )
                
                st.plotly_chart(fig, use_container_width=True)
                
                # Dettagli correlazioni - DUE COLONNE AFFIANCATE
                corr_df = pd.DataFrame(correlations_data)
                
                col_high, col_low = st.columns(2)
                
                with col_high:
                    st.subheader("🔴 ETF più correlati")
                    top_corr = corr_df.nlargest(5, 'correlation_coefficient')
                    
                    for _, row in top_corr.iterrows():
                        st.text(f"{row['etf_symbol_1']} ↔ {row['etf_symbol_2']}")
                        st.caption(f"Correlazione: {_fx(row['correlation_coefficient'], 4, migliaia=False)} | Sample: {row['sample_size']}")
                        st.caption(f"Periodo: {row['period_start']} → {row['period_end']}")
                        st.divider()
                
                with col_low:
                    st.subheader("🟢 ETF meno correlati")
                    low_corr = corr_df.nsmallest(5, 'correlation_coefficient')
                    
                    for _, row in low_corr.iterrows():
                        st.text(f"{row['etf_symbol_1']} ↔ {row['etf_symbol_2']}")
                        st.caption(f"Correlazione: {_fx(row['correlation_coefficient'], 4, migliaia=False)} | Sample: {row['sample_size']}")
                        st.caption(f"Periodo: {row['period_start']} → {row['period_end']}")
                        st.divider()
                
        except Exception as e:
            st.error(f"❌ Errore nel recupero delle correlazioni: {e}")
    
    with tab2:
        st.subheader("🔗 Calcolo Correlazione tra due ETF")
        from finance_info import get_correlation_between_two_etfs
        
        etf_list = [etf['etf_ticker'] for etf in get_etf_list()]
        
        col_corr1, col_corr2 = st.columns(2)
        with col_corr1:
            etf1 = st.selectbox("Seleziona il primo ETF", etf_list, key="etf1_corr")
        with col_corr2:
            etf2 = st.selectbox("Seleziona il secondo ETF", etf_list, key="etf2_corr")

        if st.button("Calcola Correlazione", use_container_width=True):
            if etf1 and etf2:
                if etf1 == etf2:
                    st.warning("Seleziona due ETF diversi per calcolare la correlazione.")
                else:
                    correlation = get_correlation_between_two_etfs(etf1, etf2)
                    if isinstance(correlation, str):
                        st.error(correlation)
                    else:
                        # Interpretazione della correlazione
                        if abs(correlation) > 0.8:
                            interpretation = "Molto forte"
                            color = "🔴"
                        elif abs(correlation) > 0.6:
                            interpretation = "Forte"
                            color = "🟠"
                        elif abs(correlation) > 0.4:
                            interpretation = "Moderata"
                            color = "🟡"
                        else:
                            interpretation = "Debole"
                            color = "🟢"
                        
                        col_m1, col_m2 = st.columns(2)
                        with col_m1:
                            st.metric(f"Correlazione tra {etf1} e {etf2}", f"{_fx(correlation, 4, migliaia=False)}")
                        with col_m2:
                            st.metric("Interpretazione", f"{color} {interpretation}")
    
    # --- RESTO DELLA DASHBOARD ---
    st.divider()
    
    with st.container():
        st.info("🚧 Sezione in costruzione - Disponibile nella prossima versione")

        col1, col2 = st.columns(2)
        
        with col1:
            st.subheader("📈 Metriche Pianificate")
            st.markdown("""
            - **Sortino Ratio**: Focalizzato sulla volatilità al ribasso
            - **Beta vs Benchmark**: Sensibilità al mercato
            - **Alpha**: Rendimento aggiuntivo vs benchmark
            - **R²**: Bontà della correlazione con benchmark
            """)
            
        with col2:
            st.subheader("📉 Analisi di Rischio")
            st.markdown("""
            - **Value at Risk (VaR)**: Perdita massima attesa
            - **Maximum Drawdown**: Massimo calo storico
            - **Stress Test**: Performance in scenari critici
            """)