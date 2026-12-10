"""Formattazione numerica all'italiana per tutta l'interfaccia.

Migliaia con il punto, decimali con la virgola: 1234567.891 -> "1.234.567,89".

- `f(x, spec)`: come format(x, spec) di Python, poi scambia i separatori.
  Accetta le stesse specifiche usate nelle f-string (",.2f", "+.2f", ".0f"...).
- `eur`, `num`, `pct`: scorciatoie per i casi piu' comuni.
- `stile(df, formati)`: Styler pandas con formattazione italiana per colonna,
  da passare a st.dataframe (l'ordinamento resta numerico).
- `configura_plotly()`: imposta i separatori italiani nei template Plotly.
"""
import math

_TRAD = str.maketrans({",": ".", ".": ","})


def _vuoto(x):
    if x is None:
        return True
    try:
        return isinstance(x, float) and math.isnan(x)
    except TypeError:
        return False


def f(x, spec=",.2f", vuoto="n/d"):
    """format(x, spec) con separatori italiani. Valori mancanti -> `vuoto`."""
    if _vuoto(x):
        return vuoto
    try:
        testo = format(float(x), spec)
    except (TypeError, ValueError):
        return str(x)
    return testo.translate(_TRAD)


def fx(x, dec=2, migliaia=True, segno=False, perc=False, vuoto="n/d"):
    """Equivalente italiano di una specifica f-string numerica:
    {x:,.2f} -> fx(x, 2); {x:+.1f} -> fx(x, 1, False, True); {x:.1%} -> fx(x, 1, False, perc=True)."""
    spec = ("+" if segno else "") + ("," if migliaia else "") + f".{dec}" + ("%" if perc else "f")
    return f(x, spec, vuoto)


def num(x, dec=2, segno=False, vuoto="n/d"):
    return f(x, ("+" if segno else "") + f",.{dec}f", vuoto)


def eur(x, dec=2, segno=False, vuoto="n/d"):
    """'€ 1.234,56' (con segno opzionale: '€ +1.234,56')."""
    t = num(x, dec, segno, vuoto)
    return t if t == vuoto else f"€ {t}"


def pct(x, dec=2, segno=False, vuoto="n/d"):
    """'12,34%' (x gia' in punti percentuali)."""
    t = num(x, dec, segno, vuoto)
    return t if t == vuoto else f"{t}%"


def stile(df, formati):
    """Styler con formattazione italiana.

    formati: {colonna: spec} dove spec e' una specifica Python (",.2f"),
    oppure una funzione valore -> stringa. Le colonne assenti vengono ignorate.
    Accetta anche uno Styler gia' costruito (es. con colori).
    """
    styler = df if hasattr(df, "data") and hasattr(df, "format") else df.style
    cols = styler.data.columns
    mappa = {}
    for col, spec in formati.items():
        if col in cols:
            mappa[col] = spec if callable(spec) else (lambda v, s=spec: f(v, s, vuoto=""))
    return styler.format(mappa)


_SPEC_NOMINATE = {
    "eur": lambda v: eur(v, vuoto=""),
    "eur4": lambda v: eur(v, 4, vuoto=""),
    "pct": lambda v: pct(v, vuoto=""),
    "pct1": lambda v: pct(v, 1, vuoto=""),
    "int": lambda v: num(v, 0, vuoto=""),
}


def tabella(dati, formati=None):
    """Styler pronto per st.dataframe con TUTTE le colonne numeriche in
    formato italiano.

    Default: colonne con soli valori interi -> '1.234'; altrimenti '1.234,56'.
    `formati` sovrascrive per colonna: spec Python (",.4f"), un nome tra
    'eur' / 'eur4' / 'pct' / 'pct1' / 'int', oppure una funzione.
    Accetta un DataFrame o uno Styler gia' costruito (i colori restano).
    """
    import pandas as pd
    styler = dati if hasattr(dati, "data") and hasattr(dati, "format") else dati.style
    df = styler.data
    formati = dict(formati or {})
    mappa = {}
    for col in df.columns:
        if col in formati:
            spec = formati[col]
            spec = _SPEC_NOMINATE.get(spec, spec)
            mappa[col] = spec if callable(spec) else (lambda v, s=spec: f(v, s, vuoto=""))
        elif pd.api.types.is_numeric_dtype(df[col]) and not pd.api.types.is_bool_dtype(df[col]):
            serie = pd.to_numeric(df[col], errors="coerce").dropna()
            interi = bool(len(serie)) and bool((serie == serie.round()).all())
            mappa[col] = (lambda v: f(v, ",.0f", vuoto="")) if interi else (lambda v: f(v, ",.2f", vuoto=""))
    return styler.format(mappa)


def configura_plotly():
    """Separatori italiani (decimali ',', migliaia '.') in ogni grafico Plotly:
    assi, hover e texttemplate.

    Il tema Streamlit sostituisce il template della figura al rendering, quindi
    il separatore va impostato come attributo di layout della figura stessa:
    avvolgo st.plotly_chart una sola volta (idempotente).
    """
    import streamlit as st
    if getattr(st.plotly_chart, "_separatori_it", False):
        return
    originale = st.plotly_chart

    def plotly_chart_it(figure_or_data, *args, **kwargs):
        try:
            figure_or_data.update_layout(separators=",.")
        except Exception:
            pass
        return originale(figure_or_data, *args, **kwargs)

    plotly_chart_it._separatori_it = True
    st.plotly_chart = plotly_chart_it
