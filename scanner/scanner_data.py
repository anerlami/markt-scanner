#!/usr/bin/env python3
"""
Markt-Scanner Daten (Andreas Fuchs) – Snapshot-Generator.

Holt echte OHLC-Daten von Yahoo Finance (Proxys für Broker-CFDs), berechnet je Markt
auf H4 (aus H1 zusammengefasst, 4h-Raster in Europe/Vienna) und Daily die Kennzahlen
und schreibt /workspace/scanner/scanner_data.json.

Aufruf:  /workspace/us100_trades/.venv/bin/python /workspace/scanner/scanner_data.py
"""
import json, math, sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import pandas as pd
import yfinance as yf

VIENNA = ZoneInfo("Europe/Vienna")
import os
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scanner_data.json")

# Märkte = aktuelle TradingView-Alarme (Konto Anerlami), Stand 01.01.2027 laut Trading Experte.
# alert_levels: nur Preisalarme, die aktuell noch in der Alarmliste stehen (beide ausgelöst, "nur einmal").
MARKETS = [
    dict(id="GER40", name="DAX / GER40", tv="OANDA:DE30EUR", yahoo="^GDAXI", proxy="Yahoo ^GDAXI (Xetra-Index, nur Handelszeit)", kind="index", alerts=[]),
    dict(id="NAS100", name="NAS100", tv="OANDA:NAS100USD", yahoo="NQ=F", proxy="Yahoo NQ=F (Nasdaq-100-Future)", kind="index", alerts=[]),
    dict(id="SPX500", name="S&P 500 / SPX500", tv="OANDA:SPX500USD", yahoo="ES=F", proxy="Yahoo ES=F (S&P-500-Future)", kind="index", alert_ref="^GSPC",
         alerts=[dict(level=7337.9, label="SPX500USD Kreuzend 7.337,9", status="ausgelöst 30.12.2026 18:50, nur einmal")]),
    dict(id="XAUUSD", name="Gold / XAUUSD", tv="OANDA:XAUUSD", yahoo="GC=F", proxy="Yahoo GC=F (Gold-Future)", kind="gold", alerts=[]),
    dict(id="BTCUSD", name="Bitcoin / BTCUSD", tv="BITSTAMP:BTCUSD", yahoo="BTC-USD", proxy="Yahoo BTC-USD", kind="crypto", alerts=[]),
    dict(id="EURUSD", name="EUR/USD", tv="OANDA:EURUSD", yahoo="EURUSD=X", proxy="Yahoo EURUSD=X", kind="forex", alerts=[]),
    dict(id="EURJPY", name="EUR/JPY", tv="OANDA:EURJPY", yahoo="EURJPY=X", proxy="Yahoo EURJPY=X", kind="forex", alerts=[]),
    dict(id="GBPJPY", name="GBP/JPY", tv="FX:GBPJPY", yahoo="GBPJPY=X", proxy="Yahoo GBPJPY=X", kind="forex", alerts=[]),
    dict(id="USDCAD", name="USD/CAD", tv="OANDA:USDCAD", yahoo="USDCAD=X", proxy="Yahoo USDCAD=X", kind="forex",
         alerts=[dict(level=1.44239, label="USDCAD Kreuzend 1,44239", status="ausgelöst 30.12.2026 17:36, nur einmal")]),
    dict(id="AUDCAD", name="AUD/CAD", tv="OANDA:AUDCAD", yahoo="AUDCAD=X", proxy="Yahoo AUDCAD=X", kind="forex", alerts=[]),
    dict(id="EURCAD", name="EUR/CAD", tv="OANDA:EURCAD", yahoo="EURCAD=X", proxy="Yahoo EURCAD=X", kind="forex", alerts=[]),
]

# Letzte ausgelöste Liquidity-School-Alarme seit dem Neuaufsetzen am 30.12.2026 (Gmail fuchs.steyer, TradingView-Mails). Zeiten in Wiener Zeit.
LAST_ALERTS = {
    "USDCAD": dict(time="30.12.2026 16:00", text="Bärischer Market Structure Shift im H1, Pro-Trend, Entry 1,44282, SL 1,44442, TP 1,44042"),
    "SPX500": dict(time="31.12.2026 04:00", text="Bullischer Market Structure Shift im H1, Counter-Trend, Entry 7.338,4, SL 7.327,6, TP 7.354,6"),
    "BTCUSD": dict(time="31.12.2026 17:00", text="Bärischer Market Structure Shift im H1, Pro-Trend, Entry 50.615,64, SL 51.176,29, TP 49.774,665"),
    "XAUUSD": dict(time="31.12.2026 12:18", text="\u201esell\u201c; davor 12:00: Bärischer Market Structure Shift im H1, Pro-Trend, Entry 3.555,51, SL 3.574,085, TP 3.527,6475"),
    "AUDCAD": dict(time="31.12.2026 16:19", text="\u201ebuy\u201c; davor 16:00: Bullischer Market Structure Shift im H1, Counter-Trend, Entry 0,93639, SL 0,9349, TP 0,938625"),
    "GBPJPY": dict(time="31.12.2026 11:00", text="Bullischer H12 LQ Sweep unterhalb des Fractal Lows, Pro-KMs, Sweep im bullischen Orderblock, warte auf H4 MSB"),
}

def r(x, n=2):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return None
    return round(float(x), n)

def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()

def rsi(close, n=14):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1/n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1/n, adjust=False).mean()
    rs = up / dn.replace(0, float("nan"))
    return 100 - 100 / (1 + rs)

def atr(df, n=14):
    pc = df.Close.shift(1)
    tr = pd.concat([df.High - df.Low, (df.High - pc).abs(), (df.Low - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1/n, adjust=False).mean()

def swings(df, k=2):
    hs, ls = [], []
    H, L = df.High.values, df.Low.values
    for i in range(k, len(df) - k):
        if H[i] == max(H[i-k:i+k+1]) and H[i] > max(H[i-k:i]):
            hs.append((i, float(H[i])))
        if L[i] == min(L[i-k:i+k+1]) and L[i] < min(L[i-k:i]):
            ls.append((i, float(L[i])))
    return hs, ls

def structure(df):
    hs, ls = swings(df)
    if len(hs) < 2 or len(ls) < 2:
        return dict(label="unklar", dir=0, hh=None, hl=None)
    hh = hs[-1][1] > hs[-2][1]
    hl = ls[-1][1] > ls[-2][1]
    if hh and hl:
        return dict(label="höhere Hochs und höhere Tiefs", dir=1, hh=True, hl=True)
    if (not hh) and (not hl):
        return dict(label="tiefere Hochs und tiefere Tiefs", dir=-1, hh=False, hl=False)
    return dict(label=("höheres Hoch, aber tieferes Tief" if hh else "tieferes Hoch, aber höheres Tief"), dir=0, hh=hh, hl=hl)

def tf_metrics(df):
    c = df.Close
    e50, e200 = ema(c, 50), ema(c, 200)
    rs = rsi(c, 14)
    roc = (c / c.shift(10) - 1) * 100
    a = atr(df, 14)
    atr_pct = a / c * 100
    atr_med = atr_pct.rolling(100, min_periods=30).median()
    # Donchian 20 der vorangehenden Kerzen (ohne die aktuelle) für Ausbruch, inkl. aktueller für Position
    up_prev = df.High.shift(1).rolling(20).max()
    lo_prev = df.Low.shift(1).rolling(20).min()
    up = df.High.rolling(20).max()
    lo = df.Low.rolling(20).min()
    last = -1
    close = float(c.iloc[last])
    pos = (close - float(lo.iloc[last])) / (float(up.iloc[last]) - float(lo.iloc[last])) if float(up.iloc[last]) > float(lo.iloc[last]) else 0.5
    brk = 0
    if close > float(up_prev.iloc[last]):
        brk = 1
    elif close < float(lo_prev.iloc[last]):
        brk = -1
    st = structure(df.iloc[-120:])
    vol = None
    if "Volume" in df and float(df.Volume.iloc[-20:].sum()) > 0:
        base = float(df.Volume.iloc[-21:-1].mean())
        if base > 0:
            vol = float(df.Volume.iloc[last]) / base
    t = df.index[last]
    return dict(
        bars=int(len(df)),
        last_bar=t.isoformat(),
        close=close,
        ema50=float(e50.iloc[last]),
        ema200=float(e200.iloc[last]),
        rsi=float(rs.iloc[last]),
        roc10=float(roc.iloc[last]),
        atr=float(a.iloc[last]),
        atr_pct=float(atr_pct.iloc[last]),
        atr_pct_median=float(atr_med.iloc[last]) if not math.isnan(float(atr_med.iloc[last])) else None,
        don_up=float(up.iloc[last]),
        don_lo=float(lo.iloc[last]),
        don_pos=float(pos),
        don_break=brk,
        structure=st,
        vol_ratio=vol,
    )

def trend_dir(m):
    c, e50, e200 = m["close"], m["ema50"], m["ema200"]
    if c > e50 > e200 or (c > e200 and e50 > e200 and c > e50):
        return 1
    if c < e50 < e200 or (c < e200 and e50 < e200 and c < e50):
        return -1
    if e50 > e200 and c > e200:
        return 1
    if e50 < e200 and c < e200:
        return -1
    return 0

def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))

def fmt(x, kind):
    if x is None:
        return "–"
    if kind == "forex":
        s = f"{x:,.5f}" if x < 10 else f"{x:,.3f}"
    elif kind == "crypto" or abs(x) >= 1000:
        s = f"{x:,.2f}" if abs(x) < 100000 else f"{x:,.0f}"
    else:
        s = f"{x:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")

def de(x, n=1):
    if x is None:
        return "–"
    return f"{x:.{n}f}".replace(".", ",")

def load(ticker):
    tk = yf.Ticker(ticker)
    h = tk.history(period="120d", interval="1h", auto_adjust=False)
    d = tk.history(period="3y", interval="1d", auto_adjust=False)
    if h.empty or d.empty:
        raise RuntimeError(f"keine Daten für {ticker}")
    h = h[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
    d = d[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
    h.index = h.index.tz_convert(VIENNA)
    return h, d

def build_h4(h, now):
    h4 = h.resample("4h", origin="epoch", label="left", closed="left").agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna(subset=["Close"])
    # nur abgeschlossene 4h-Kerzen
    h4 = h4[h4.index + pd.Timedelta(hours=4) <= pd.Timestamp(now)]
    # letzte H1-Kerze könnte noch laufen: wenn die letzte H1 jünger als 60 min ist, ist sie unfertig -> zugehörige H4 verwerfen
    last_h1 = h.index[-1]
    if last_h1 + pd.Timedelta(hours=1) > pd.Timestamp(now):
        h4 = h4[h4.index + pd.Timedelta(hours=4) <= last_h1]
    return h4

def drop_incomplete_daily(d, kind, now):
    today = pd.Timestamp(now).tz_convert(VIENNA).date()
    idx_dates = [pd.Timestamp(x).date() for x in d.index]
    if idx_dates and idx_dates[-1] >= today:
        # Krypto läuft 24/7, Forex-Tag bei Yahoo endet 00:00 UTC; am laufenden Tag ist die Tageskerze unfertig
        if kind in ("crypto", "forex"):
            d = d.iloc[:-1]
    return d

def score_market(mk, h4m, dm, now):
    kind = mk["kind"]
    price = h4m["close"]
    d4, dD = trend_dir(h4m), trend_dir(dm)
    s4, sD = h4m["structure"]["dir"], dm["structure"]["dir"]

    # Richtung aus Trend (EMA) und Struktur auf H4 und Daily
    votes = [d4 * 1.0, dD * 1.0, s4 * 0.5, sD * 0.5]
    dir_raw = sum(votes) / 3.0  # -1..1
    direction = 1 if dir_raw >= 0.34 else (-1 if dir_raw <= -0.34 else 0)

    # 1 Marktstruktur 0..25
    agree = 0.0
    if direction != 0:
        agree = sum(1 for v, w in [(d4, 1), (dD, 1), (s4, 0.5), (sD, 0.5)] if v == direction) / 3.0
        agree = clamp(agree)
    struktur = 25 * agree if direction != 0 else 25 * clamp(abs(dir_raw)) * 0.5

    # 2 Momentum 0..20 (RSI/ROC in Richtung)
    def mom_part(m):
        rsi_c = clamp((m["rsi"] - 50) / 20, -1, 1)
        roc_c = clamp(m["roc10"] / (2.0 * max(m["atr_pct"], 0.01) * math.sqrt(10)), -1, 1)
        return 0.6 * rsi_c + 0.4 * roc_c
    mom = 0.6 * mom_part(h4m) + 0.4 * mom_part(dm)
    if direction != 0:
        momentum = 20 * clamp(mom * direction)
    else:
        momentum = 20 * clamp(abs(mom)) * 0.3

    # 3 Donchian 0..15
    def don_part(m):
        if direction == 1:
            return 1.0 if m["don_break"] == 1 else clamp((m["don_pos"] - 0.5) / 0.5)
        if direction == -1:
            return 1.0 if m["don_break"] == -1 else clamp((0.5 - m["don_pos"]) / 0.5)
        return 0.3
    donchian = 15 * (0.6 * don_part(h4m) + 0.4 * don_part(dm))

    # 4 Risiko 0..15: ruhige Volatilität = hoch; ATR% relativ zum eigenen Median
    ratio = None
    if h4m["atr_pct_median"]:
        ratio = h4m["atr_pct"] / h4m["atr_pct_median"]
    if ratio is None:
        risiko = 7.5
    elif ratio <= 1.0:
        risiko = 15.0
    elif ratio >= 2.0:
        risiko = 0.0
    else:
        risiko = 15.0 * (2.0 - ratio)
    # Überdehnung: Kurs weit von EMA50 (H4) in ATR
    ext = abs(price - h4m["ema50"]) / h4m["atr"] if h4m["atr"] else 0
    if ext > 3:
        risiko *= 0.6

    # 5 Volumen 0..10 (neutral 5 wenn nicht verfügbar)
    vr = h4m["vol_ratio"]
    volumen = 5.0 if vr is None else 10 * clamp((vr - 0.5) / 1.0)

    # 6 Alarmnähe 0..15: Abstand zum nächsten bekannten Preisalarm in H4-ATR; ohne Preisalarm neutral 7,5
    alert_info = None
    alarm = 7.5
    ref_price = price
    ref_note = None
    if mk["alerts"] and mk.get("alert_ref"):
        # Preisalarm hängt am Kassaindex; Future hat Basis -> Abstand mit dem Kassakurs messen
        ref = yf.Ticker(mk["alert_ref"]).history(period="5d", interval="1h", auto_adjust=False)
        ref_price = float(ref.Close.dropna().iloc[-1])
        ref_note = f"{mk['alert_ref']} {fmt(ref_price, kind)}"
    if mk["alerts"]:
        best = min(mk["alerts"], key=lambda a: abs(ref_price - a["level"]))
        dist = ref_price - best["level"]
        dist_atr = abs(dist) / h4m["atr"] if h4m["atr"] else None
        alert_info = dict(level=best["level"], label=best["label"], status=best["status"], dist=dist, ref_price=ref_price, ref_note=ref_note,
                          dist_pct=dist / best["level"] * 100, dist_atr=dist_atr)
        alarm = 15 * clamp(1 - (dist_atr or 0) / 3.0)

    total = struktur + momentum + donchian + risiko + volumen + alarm
    engines = dict(struktur=r(struktur, 1), momentum=r(momentum, 1), donchian=r(donchian, 1), risiko=r(risiko, 1),
                   volumen=r(volumen, 1), alarm=r(alarm, 1))

    # Datenfrische
    last_bar_end = pd.Timestamp(h4m["last_bar"]) + pd.Timedelta(hours=4)
    age_h = (pd.Timestamp(now) - last_bar_end).total_seconds() / 3600
    if kind == "crypto":
        fresh = "aktuell" if age_h <= 4 else ("verzögert" if age_h <= 12 else "veraltet")
    else:
        fresh = "aktuell" if age_h <= 12 else ("letzter Handelsschluss" if age_h <= 96 else "veraltet")

    # Signal
    reasons = []
    if fresh == "veraltet":
        signal = "BLOCKIERT"; reasons.append("Kursdaten veraltet")
    elif ratio is not None and ratio >= 2.0:
        signal = "BLOCKIERT"; reasons.append(f"Volatilität extrem: ATR {de(ratio,2)}× Median")
    elif direction == 0:
        signal = "BEOBACHTEN"; reasons.append("keine klare Trendrichtung")
    elif direction == -1 and (h4m["rsi"] < 30 or ext > 4):
        signal = "BEOBACHTEN"; reasons.append(f"Abwärtstrend überdehnt (RSI H4 {de(h4m['rsi'])}, {de(ext)} ATR von der EMA50), Rücksetzer-Risiko")
    elif direction == 1 and (h4m["rsi"] > 70 or ext > 4):
        signal = "BEOBACHTEN"; reasons.append(f"Aufwärtstrend überdehnt (RSI H4 {de(h4m['rsi'])}, {de(ext)} ATR von der EMA50), Rücksetzer-Risiko")
    elif total >= 65 and d4 == direction and dD == direction:
        signal = "LONG-BEREIT" if direction == 1 else "SHORT-BEREIT"
    else:
        signal = "BEOBACHTEN"
        if total < 65:
            reasons.append(f"Score {de(total,0)} unter 65")
        if d4 != direction or dD != direction:
            reasons.append("H4- und Daily-Trend nicht einig")

    return dict(direction=direction, dir_raw=r(dir_raw, 2), score=r(total, 0), engines=engines, signal=signal,
                reasons=reasons, atr_ratio=r(ratio, 2), extension_atr=r(ext, 2), freshness=fresh, age_h=r(age_h, 1),
                alert=alert_info, vol_ratio=r(vr, 2), last_h4_end=last_bar_end.isoformat())

def trace(mk, h4m, dm, sc):
    kind = mk["kind"]
    t = []
    dn = {1: "aufwärts", -1: "abwärts", 0: "seitwärts/gemischt"}
    t.append(f"H4-Trend {dn[trend_dir(h4m)]}: Kurs {fmt(h4m['close'], kind)}, EMA50 {fmt(h4m['ema50'], kind)}, EMA200 {fmt(h4m['ema200'], kind)}.")
    t.append(f"Daily-Trend {dn[trend_dir(dm)]}: Kurs {fmt(dm['close'], kind)}, EMA50 {fmt(dm['ema50'], kind)}, EMA200 {fmt(dm['ema200'], kind)}.")
    t.append(f"Struktur H4: {h4m['structure']['label']}; Daily: {dm['structure']['label']}.")
    t.append(f"Momentum: RSI H4 {de(h4m['rsi'])}, Daily {de(dm['rsi'])}; ROC10 H4 {de(h4m['roc10'])} %, Daily {de(dm['roc10'])} %.")
    db = {1: "Ausbruch über das 20er-Hoch", -1: "Ausbruch unter das 20er-Tief", 0: "innerhalb der Spanne"}
    t.append(f"Donchian 20 H4: {db[h4m['don_break']]}, Position {de(h4m['don_pos']*100,0)} % der Spanne ({fmt(h4m['don_lo'], kind)} – {fmt(h4m['don_up'], kind)}).")
    if sc["atr_ratio"] is not None:
        t.append(f"Risiko: ATR H4 {de(h4m['atr_pct'],2)} % vom Kurs, das ist {de(sc['atr_ratio'],2)}× der Median; Abstand zur EMA50 {de(sc['extension_atr'])} ATR.")
    if sc["vol_ratio"] is not None:
        t.append(f"Volumen H4: {de(sc['vol_ratio'],2)}× des Schnitts der letzten 20 Kerzen.")
    else:
        t.append("Volumen: für diesen Markt liefert die Datenquelle kein Volumen, neutral gewertet.")
    if sc["alert"]:
        a = sc["alert"]
        side = "über" if a["dist"] > 0 else "unter"
        src = f"Kassakurs {a['ref_note']}" if a.get("ref_note") else "Kurs"
        t.append(f"Preisalarm {a['label']} ({a['status']}): {src} {de(abs(a['dist_pct']),2)} % {side} der Marke, {de(a['dist_atr'])} H4-ATR entfernt.")
    la = LAST_ALERTS.get(mk["id"])
    if la:
        t.append(f"Letzter TradingView-Alarm {la['time']}: {la['text']}.")
    sig = sc["signal"]
    why = ("; ".join(sc["reasons"])) if sc["reasons"] else "Trend auf H4 und Daily einig und Score mindestens 65"
    t.append(f"Ergebnis: Score {int(sc['score'])} von 100 → {sig} ({why}).")
    return t

# ---------------------------------------------------------------------------
# H12/H1-Strategie (Liquidity School H12H1)
# Quellen: /workspace/strategie_q1_2025/regeln.txt und liquidity_faq.txt (+ FAQ-Auswertung faq_regeln.md)
#
# Festgelegte Regeln (Dokumente sind teils vage, Wahl jeweils angegeben):
# - H12-Raster wie TradingView: Forex/CFD ab 17:00 New York (= 23/11 Uhr Wien), Krypto ab 00:00 UTC; Tag/Woche ebenso, nur abgeschlossene H12-Kerzen.
# - H12-Swing: Fractal mit 2 Kerzen links und rechts; bestätigt erst nach Schluss der 2. rechten Kerze.
# - Liquiditätslevel für Kerze i: jüngstes bestätigtes H12-Fractal-Hoch/-Tief vor i, das seit seiner
#   Entstehung von keiner H12-Kerze über-/unterschritten wurde; zusätzlich Vortageshoch/-tief (PDH/PDL)
#   und Vorwochenhoch/-tief (PWH/PWL), sofern seit Periodenbeginn noch nicht genommen.
# - Sweep: H12-Kerze sticht mit dem Docht über/unter ein Level und schließt wieder auf der Innenseite.
#   Bullisch = Tief unter einem Tief-Level und Schluss darüber; bärisch = Hoch über einem Hoch-Level und
#   Schluss darunter. Sticht eine Kerze beide Seiten, gilt das als Doppelsweep -> ungültig.
# - Sweep-Extrem: tiefster Tief/höchstes Hoch vom Sweep bis zum MSB (bzw. bis jetzt).
# - H1-MSB nach dem Sweep: bullisch, wenn eine abgeschlossene H1-Kerze über dem letzten bestätigten
#   H1-Fractal-Hoch (2/2) vor dem Sweep-Extrem schließt; bärisch spiegelbildlich. Gezählt werden nur
#   H1-Kerzen nach Schluss der Sweep-H12-Kerze (Regel "nicht vor Kerzenschluss handeln").
# - MSB-Zone: vom Sweep-Extrem bis zum gebrochenen H1-Strukturlevel. Entry = 50 % der MSB-Zone (Limit).
# - SL = Sweep-Extrem (kein zusätzlicher Puffer definiert). TP1 = 1R, TP2 = 2R (Regel: 1RR bis max. 2RR).
# - Ungültig: TP2 vor dem Entry erreicht (FAQ: Order wird gelöscht, wenn das CRV-Ziel vor dem Entry kommt),
#   neuer gegenläufiger H12-Sweep, oder Sweep älter als 10 H12-Kerzen (~5 Tage) ohne Entry.
# - Nach Entry: SL getroffen -> UNGÜLTIG; TP2 erreicht -> ABGESCHLOSSEN (TP2); TP1 erreicht -> Vermerk.
# - Montag-Sperre: ist heute Montag (Wien) oder fällt der Entry auf einen Montag, wird das markiert.
# - Nicht automatisch geprüft: News-Sperre (2 h vor/nach News), Absicherung Weekly/Monthly, Zielbereich.
# ---------------------------------------------------------------------------
H12_MAX_AGE_BARS = 10

def closed_h1(h, now):
    x = h[h.index + pd.Timedelta(hours=1) <= pd.Timestamp(now)]
    return x

SESSION = {"tz": "America/New_York", "start_h": 17}  # TradingView-Forex/CFD: Tag beginnt 17:00 New York = 23:00 Wien

def set_session(kind):
    global SESSION
    if kind == "crypto":
        SESSION = {"tz": "UTC", "start_h": 0}      # TradingView-Krypto: 00:00 UTC
    else:
        SESSION = {"tz": "America/New_York", "start_h": 17}

def session_day(t):
    x = pd.Timestamp(t).tz_convert(SESSION["tz"]) + pd.Timedelta(hours=24 - SESSION["start_h"]) if SESSION["start_h"] else pd.Timestamp(t).tz_convert(SESSION["tz"])
    return x.date()

def build_h12(h1):
    loc = h1.tz_convert(SESSION["tz"]) if h1.index.tz is not None else h1
    # Kerzenbeginn nach lokaler Session-Uhrzeit (DST-fest): Stunde auf (start_h + k*12) abrunden
    li = loc.index.floor("h")
    shift = pd.to_timedelta(((li.hour - SESSION["start_h"]) % 12), unit="h")
    key = li - shift
    h12 = loc.groupby(key).agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna(subset=["Close"])
    h12.index = pd.DatetimeIndex(h12.index).tz_convert(VIENNA)
    if len(h1):
        last_end = h1.index[-1] + pd.Timedelta(hours=1)
        h12 = h12[h12.index + pd.Timedelta(hours=12) <= last_end]
    return h12

def fractals(df, k=2):
    H, L = df.High.values, df.Low.values
    fh, fl = [], []
    for i in range(k, len(df) - k):
        if H[i] > max(H[i-k:i]) and H[i] >= max(H[i+1:i+k+1]):
            fh.append((i, float(H[i]), i + k))  # index, level, confirmation index
        if L[i] < min(L[i-k:i]) and L[i] <= min(L[i+1:i+k+1]):
            fl.append((i, float(L[i]), i + k))
    return fh, fl

def h12_levels(h12, i, fh, fl):
    highs, lows = [], []
    H, L = h12.High.values, h12.Low.values
    # jüngstes ungebrochenes Fractal-Hoch
    for (j, lvl, conf) in reversed(fh):
        if conf >= i:
            continue
        if j + 1 < i and H[j+1:i].max() > lvl:
            break  # schon genommen
        highs.append(("H12-Fractal-Hoch", lvl))
        break
    for (j, lvl, conf) in reversed(fl):
        if conf >= i:
            continue
        if j + 1 < i and L[j+1:i].min() < lvl:
            break
        lows.append(("H12-Fractal-Tief", lvl))
        break
    t = h12.index[i]
    dates = pd.Series([session_day(x) for x in h12.index])
    day = session_day(t)
    prev_days = sorted({d for d in dates if d < day})
    if prev_days:
        pd_ = prev_days[-1]
        mask = (dates == pd_).values
        pdh, pdl = float(H[mask].max()), float(L[mask].min())
        today = (dates == day).values
        before = today & (h12.index < t)
        if not (before.any() and H[before].max() > pdh):
            highs.append(("Vortageshoch", pdh))
        if not (before.any() and L[before].min() < pdl):
            lows.append(("Vortagestief", pdl))
    wk = pd.Timestamp(session_day(t)).isocalendar()
    weeks = [pd.Timestamp(session_day(x)).isocalendar() for x in h12.index]
    cur = (wk.year, wk.week)
    prevw = sorted({(w.year, w.week) for w in weeks if (w.year, w.week) < cur})
    if prevw:
        pw = prevw[-1]
        mask = [(w.year, w.week) == pw for w in weeks]
        mask = pd.Series(mask).values
        pwh, pwl = float(H[mask].max()), float(L[mask].min())
        inweek = pd.Series([(w.year, w.week) == cur for w in weeks]).values & (h12.index < t)
        if not (inweek.any() and H[inweek].max() > pwh):
            highs.append(("Vorwochenhoch", pwh))
        if not (inweek.any() and L[inweek].min() < pwl):
            lows.append(("Vorwochentief", pwl))
    return highs, lows

def h12_trend(h12):
    fh, fl = fractals(h12)
    if len(fh) < 2 or len(fl) < 2:
        return 0
    hh = fh[-1][1] > fh[-2][1]
    hl = fl[-1][1] > fl[-2][1]
    if hh and hl:
        return 1
    if (not hh) and (not hl):
        return -1
    return 0

def detect_sweeps(h12, n=2, max_age=220):
    """HTF-LQ-Sweeps wie Liquidity School PRO (Nachbau aus /workspace/lq_backtest/backtest_h12h1.py):
    Levels = aktive H12-Fraktale (strikt, 2/2, nicht per Schluss gebrochen) + Extrem der aktuellen Dealing Range.
    Fraktal-Sweeps zaehlen nur im Discount (bullisch) bzw. Premium (baerisch) der Range; Doppelsweep ungueltig;
    KMS-Bruch auf H12 setzt alle Sweeps zurueck. KEIN Vortag/Vorwoche."""
    H, L, C = h12.High.values, h12.Low.values, h12.Close.values
    def fr_hi(k):
        if k < 2*n: return False
        c = k - n; v = H[c]
        return all(H[j] < v for j in range(k-2*n, k+1) if j != c)
    def fr_lo(k):
        if k < 2*n: return False
        c = k - n; v = L[c]
        return all(L[j] > v for j in range(k-2*n, k+1) if j != c)
    trend = 0; rhi = rlo = run_hi = run_lo = last_fh = last_fl = float("nan")
    rhi_i = rlo_i = run_hi_i = run_lo_i = -10**9
    fhs, fls, out = [], [], []
    isn = lambda x: x != x
    for k in range(len(h12)):
        hi, lo, cl = float(H[k]), float(L[k]), float(C[k])
        if isn(run_hi) or hi > run_hi: run_hi, run_hi_i = hi, k
        if isn(run_lo) or lo < run_lo: run_lo, run_lo_i = lo, k
        fhs = [(b_, p_) for b_, p_ in fhs if k - b_ <= max_age]
        fls = [(b_, p_) for b_, p_ in fls if k - b_ <= max_age]
        eq = rlo + 0.5*(rhi - rlo) if not (isn(rhi) or isn(rlo)) else float("nan")
        sw_lo = [(b_, p_) for b_, p_ in fls if lo < p_ and cl > p_]
        br_lo = [(b_, p_) for b_, p_ in fls if cl <= p_]
        sw_hi = [(b_, p_) for b_, p_ in fhs if hi > p_ and cl < p_]
        br_hi = [(b_, p_) for b_, p_ in fhs if cl >= p_]
        # Range-Extrem zaehlt erst, wenn es als Swing bestaetigt ist (mind. n Kerzen danach), wie im Original-Indikator
        ext_bull = (not isn(rlo)) and lo < rlo and cl > rlo and (k - rlo_i) > n
        ext_bear = (not isn(rhi)) and hi > rhi and cl < rhi and (k - rhi_i) > n
        bull = ext_bull or bool(sw_lo); bear = ext_bear or bool(sw_hi)
        brk_up = (not isn(last_fh)) and cl > last_fh and trend != 1
        brk_dn = (not isn(last_fl)) and cl < last_fl and trend != -1
        if bull and bear:
            out.append(dict(i=k, dir=0, double=True))
        else:
            if bull:
                lvl = rlo if ext_bull else min(p_ for _, p_ in sw_lo)
                if ext_bull or ((not isn(eq)) and (lvl <= eq or cl <= eq)):
                    out.append(dict(i=k, dir=1, level_name=("Range-Tief (Extrem)" if ext_bull else "H12-Swing-Tief"), level=lvl, extreme=lo))
            if bear:
                lvl = rhi if ext_bear else max(p_ for _, p_ in sw_hi)
                if ext_bear or ((not isn(eq)) and (lvl >= eq or cl >= eq)):
                    out.append(dict(i=k, dir=-1, level_name=("Range-Hoch (Extrem)" if ext_bear else "H12-Swing-Hoch"), level=lvl, extreme=hi))
        if br_lo:
            fls = [x for x in fls if x not in set(br_lo)]
        if br_hi:
            fhs = [x for x in fhs if x not in set(br_hi)]
        if brk_up:
            trend = 1; rlo, rlo_i = run_lo, run_lo_i; rhi, rhi_i = hi, k; run_hi, run_hi_i = hi, k; last_fh = float("nan"); out = []
        elif brk_dn:
            trend = -1; rhi, rhi_i = run_hi, run_hi_i; rlo, rlo_i = lo, k; run_lo, run_lo_i = lo, k; last_fl = float("nan"); out = []
        else:
            if trend == 1 and (isn(rhi) or hi > rhi): rhi, rhi_i = hi, k
            elif trend == -1 and (isn(rlo) or lo < rlo): rlo, rlo_i = lo, k
        if trend == 0 and not (brk_up or brk_dn):
            pass
        if fr_hi(k):
            last_fh = float(H[k-n]); fhs.append((k-n, last_fh))
        if fr_lo(k):
            last_fl = float(L[k-n]); fls.append((k-n, last_fl))
    return out

def h1_pivots(h1, k=2):
    return fractals(h1, k)

def ts_de(t):
    return pd.Timestamp(t).tz_convert(VIENNA).strftime("%d.%m. %H:%M")

def h12h1_setup(h1, now, kind):
    set_session(kind)
    h12 = build_h12(h1)
    res = dict(state="KEIN SETUP", dir=0, notes=[], monday_block=pd.Timestamp(now).tz_convert(VIENNA).weekday() == 0,
               h12_bars=int(len(h12)), grid=("H12 01–13 / 13–01 Uhr Wien (00:00 UTC, wie TradingView-Krypto)" if kind == "crypto" else "H12 23–11 / 11–23 Uhr Wien (Tagesbeginn 17:00 New York, wie TradingView)"))
    if len(h12) < 12 or len(h1) < 60:
        res["notes"].append("zu wenig Daten")
        return res
    sweeps = [s for s in detect_sweeps(h12) if not s.get("double")]
    if not sweeps:
        res["notes"].append("kein H12-Sweep in den verfügbaren Daten")
        return res
    sw = sweeps[-1]
    i = sw["i"]
    d = sw["dir"]
    t0 = h12.index[i]
    t_close = t0 + pd.Timedelta(hours=12)
    trend = h12_trend(h12.iloc[:i])
    res.update(dir=d, sweep_time=ts_de(t0) + "–" + pd.Timestamp(t_close).tz_convert(VIENNA).strftime("%d.%m. %H:%M"), sweep_level=sw["level"], sweep_level_name=sw["level_name"],
               sweep_extreme_candle=sw["extreme"], h12_trend=trend,
               kms=("Pro KMS" if trend == d else ("Counter KMS" if trend == -d else "KMS neutral")))
    age = len(h12) - 1 - i
    res["age_h12"] = int(age)
    # gegenläufiger späterer Sweep?
    opp = [s for s in sweeps if s["i"] > i and s["dir"] == -d]
    after = h1[h1.index >= t_close]
    # Sweep-Extrem bis jetzt
    seg_all = h1[h1.index >= t0]
    # H1 Strukturlevel: letztes bestätigtes H1-Fractal vor dem Sweep-Extrem
    fh1, fl1 = h1_pivots(h1)
    ext_idx = int(h1.index.get_indexer([seg_all["Low"].idxmin() if d == 1 else seg_all["High"].idxmax()])[0])
    # Extrem zunächst innerhalb der Sweep-Kerze
    in_candle = h1[(h1.index >= t0) & (h1.index < t_close)]
    ext_time = in_candle["Low"].idxmin() if d == 1 else in_candle["High"].idxmax()
    ext_pos = int(h1.index.get_loc(ext_time))
    if d == 1:
        cands = [(j, lvl) for (j, lvl, conf) in fh1 if conf <= ext_pos]
    else:
        cands = [(j, lvl) for (j, lvl, conf) in fl1 if conf <= ext_pos]
    if not cands:
        res["state"] = "SWEEP ERKANNT (warte auf MSB)"
        res["notes"].append("kein H1-Strukturlevel vor dem Sweep gefunden")
        return res
    lvl_pos, struct = cands[-1]
    res["msb_level"] = struct
    # MSB suchen
    msb_time = None
    extreme = float(in_candle.Low.min()) if d == 1 else float(in_candle.High.max())
    for t, row in after.iterrows():
        if d == 1:
            extreme = min(extreme, float(row.Low))
            if float(row.Close) > struct:
                msb_time = t
                break
        else:
            extreme = max(extreme, float(row.High))
            if float(row.Close) < struct:
                msb_time = t
                break
    res["sweep_extreme"] = extreme
    price = float(h1.Close.iloc[-1])
    res["price_now"] = price
    if msb_time is None:
        res["state"] = "SWEEP ERKANNT (warte auf MSB)"
        after12 = h12.iloc[i+1:]
        sw_ext = float(sw["extreme"])  # Extrem der Sweep-Kerze selbst
        failed = (after12.Close < sw_ext).any() if d == 1 else (after12.Close > sw_ext).any()
        if failed:
            res["state"] = "UNGÜLTIG"; res["notes"].append("H12-Schluss jenseits des Sweep-Extrems vor dem MSB (Sweep gescheitert)")
        elif opp:
            res["state"] = "UNGÜLTIG"; res["notes"].append("neuer gegenläufiger H12-Sweep am " + ts_de(h12.index[opp[0]["i"]]))
        elif age > H12_MAX_AGE_BARS:
            res["state"] = "UNGÜLTIG"; res["notes"].append(f"Sweep älter als {H12_MAX_AGE_BARS} H12-Kerzen ohne MSB")
        return res
    res["msb_time"] = ts_de(msb_time)
    zone_lo, zone_hi = (extreme, struct) if d == 1 else (struct, extreme)
    entry = (zone_lo + zone_hi) / 2
    sl = extreme
    risk = abs(entry - sl)
    tp1 = entry + d * 1.0 * risk
    tp2 = entry + d * 2.0 * risk
    res.update(zone_lo=zone_lo, zone_hi=zone_hi, entry=entry, sl=sl, tp1=tp1, tp2=tp2, risk=risk)
    res["dist_entry"] = price - entry
    res["dist_entry_pct"] = (price - entry) / entry * 100
    # Verlauf nach MSB (Kerzen nach der MSB-Kerze)
    post = h1[h1.index > msb_time]
    filled = None
    state = "MSB BESTÄTIGT – LIMIT @ " + fmt(entry, kind)
    for t, row in post.iterrows():
        hi_, lo_ = float(row.High), float(row.Low)
        if filled is None:
            if d == 1:
                if hi_ >= tp2:
                    state = "UNGÜLTIG"; res["notes"].append("TP2 (2R) vor dem Entry erreicht am " + ts_de(t)); break
                if lo_ <= entry:
                    filled = t
                    if lo_ <= sl:
                        state = "UNGÜLTIG"; res["notes"].append("SL in der Entry-Kerze getroffen am " + ts_de(t)); break
                    state = "ENTRY ERREICHT"
            else:
                if lo_ <= tp2:
                    state = "UNGÜLTIG"; res["notes"].append("TP2 (2R) vor dem Entry erreicht am " + ts_de(t)); break
                if hi_ >= entry:
                    filled = t
                    if hi_ >= sl:
                        state = "UNGÜLTIG"; res["notes"].append("SL in der Entry-Kerze getroffen am " + ts_de(t)); break
                    state = "ENTRY ERREICHT"
        else:
            if d == 1:
                if lo_ <= sl:
                    state = "UNGÜLTIG"; res["notes"].append("SL nach Entry getroffen am " + ts_de(t)); break
                if hi_ >= tp2:
                    res["tp2_time"] = ts_de(t); state = "ABGESCHLOSSEN (TP2)"; res["notes"].append("TP2 nach Entry erreicht am " + ts_de(t)); break
                if hi_ >= tp1 and "tp1_hit" not in res:
                    res["tp1_hit"] = ts_de(t)
            else:
                if hi_ >= sl:
                    state = "UNGÜLTIG"; res["notes"].append("SL nach Entry getroffen am " + ts_de(t)); break
                if lo_ <= tp2:
                    res["tp2_time"] = ts_de(t); state = "ABGESCHLOSSEN (TP2)"; res["notes"].append("TP2 nach Entry erreicht am " + ts_de(t)); break
                if lo_ <= tp1 and "tp1_hit" not in res:
                    res["tp1_hit"] = ts_de(t)
    if filled is not None:
        res["entry_time"] = ts_de(filled)
        if pd.Timestamp(filled).tz_convert(VIENNA).weekday() == 0:
            res["monday_entry"] = True
    if filled is None and state.startswith("MSB"):
        broke = (post.Close < sl).any() if d == 1 else (post.Close > sl).any()
        if broke:
            state = "UNGÜLTIG"; res["notes"].append("H1-Schluss jenseits des Sweep-Extrems vor dem Entry")
        elif opp and opp[0]["i"] > i:
            state = "UNGÜLTIG"; res["notes"].append("neuer gegenläufiger H12-Sweep am " + ts_de(h12.index[opp[0]["i"]]))
        elif age > H12_MAX_AGE_BARS:
            state = "UNGÜLTIG"; res["notes"].append(f"Sweep älter als {H12_MAX_AGE_BARS} H12-Kerzen ohne Entry")
    res["state"] = state
    return res

def h12h1_steps(s):
    """Schrittstatus des zuletzt erkannten H12/H1-Setups, abgeleitet aus dem Engine-Ergebnis."""
    state = s["state"]
    invalid = state == "UNGÜLTIG"
    completed = state == "ABGESCHLOSSEN (TP2)"
    entry_done = bool(s.get("entry_time"))
    tp2_done = completed and entry_done
    steps = [
        dict(key="sweep", label="H12 Sweep", status="pending", detail=(s.get("sweep_time") or "offen")),
        dict(key="msb", label="H1 Bruch (MSB)", status="pending", detail=(s.get("msb_time") or "offen")),
        dict(key="entry", label="Entry 50 %", status="pending", detail="offen"),
        dict(key="tp1", label="TP1", status="pending", detail="offen"),
        dict(key="tp2", label="TP2", status="pending", detail="offen"),
    ]
    done = [
        bool(s.get("sweep_time")),
        bool(s.get("msb_time")),
        entry_done,
        entry_done and (bool(s.get("tp1_hit")) or tp2_done),
        tp2_done,
    ]
    if entry_done:
        steps[2]["detail"] = "erreicht " + s["entry_time"]
    elif s.get("msb_time") and not invalid:
        steps[2]["detail"] = "Limit gesetzt"
    if done[3]:
        steps[3]["detail"] = s.get("tp1_hit") or s.get("tp2_time") or "erreicht"
    if tp2_done:
        steps[4]["detail"] = s.get("tp2_time") or "erreicht"
    for st, ok in zip(steps, done):
        if ok:
            st["status"] = "done"
    if invalid:
        reason = "; ".join(s.get("notes", [])) or "Setup ungültig"
        stopped = reason.startswith("SL ")
        for st in steps:
            if st["status"] == "pending":
                st["detail"] = "entfallen"
        # Ungültigkeit am Schritt markieren, an dem das Setup endete.
        if stopped:
            steps.append(dict(key="invalid", label="Stop-Loss", status="failed", detail=reason))
        else:
            nxt = next((st for st in steps if st["status"] != "done"), None)
            if nxt is not None:
                nxt["status"] = "failed"
                if reason.startswith("TP2"):
                    nxt["detail"] = "verpasst"
                elif "älter als" in reason:
                    nxt["detail"] = "abgelaufen"
                else:
                    nxt["detail"] = "ungültig"
    return steps

def h12h1_with_steps(h1, now, kind):
    s = h12h1_setup(h1, now, kind)
    s["steps"] = h12h1_steps(s)
    return s

def h12_trace(mk, s):
    kind = mk["kind"]
    t = []
    if s["dir"] == 0:
        t.append("H12/H1: " + ("; ".join(s["notes"]) or "kein Setup") + ".")
        return t
    side = "bullischer" if s["dir"] == 1 else "bärischer"
    t.append(f"H12/H1: {side} H12-Sweep am {s['sweep_time']} (Wien), Level {s['sweep_level_name']} {fmt(s['sweep_level'], kind)}, {s['kms']}.")
    if "msb_time" in s:
        t.append(f"H1-MSB am {s['msb_time']}: Schluss {'über' if s['dir']==1 else 'unter'} dem Strukturlevel {fmt(s['msb_level'], kind)}; Sweep-Extrem {fmt(s['sweep_extreme'], kind)}.")
        t.append(f"MSB-Zone {fmt(s['zone_lo'], kind)} – {fmt(s['zone_hi'], kind)}, Entry 50 % = {fmt(s['entry'], kind)}, SL {fmt(s['sl'], kind)}, TP1 (1R) {fmt(s['tp1'], kind)}, TP2 (2R) {fmt(s['tp2'], kind)}.")
        t.append(f"Abstand aktueller Kurs zum Entry: {de(s['dist_entry_pct'], 2)} %.")
    elif "msb_level" in s:
        t.append(f"Noch kein H1-MSB: Strukturlevel {fmt(s['msb_level'], kind)}, bisheriges Sweep-Extrem {fmt(s['sweep_extreme'], kind)}.")
    extra = list(s["notes"])
    if s.get("tp1_hit"):
        extra.append("TP1 erreicht am " + s["tp1_hit"])
    if s.get("monday_entry"):
        extra.append("Entry fiel auf einen Montag (Montags keine Trades)")
    if s.get("monday_block"):
        extra.append("heute Montag: Montag-Sperre")
    t.append(f"H12/H1-Status: {s['state']}" + (f" ({'; '.join(extra)})" if extra else "") + ".")
    return t

def chart_series(h4, n=60):
    ch = h4.iloc[-n:]
    up = h4.High.rolling(20).max().iloc[-n:]
    lo = h4.Low.rolling(20).min().iloc[-n:]
    e50 = ema(h4.Close, 50).iloc[-n:]
    return dict(start=ts_de(ch.index[0]), end=ts_de(ch.index[-1]),
                close=[r(x, 5) for x in ch.Close.tolist()],
                ema50=[r(x, 5) for x in e50.tolist()],
                up=[r(x, 5) for x in up.tolist()],
                lo=[r(x, 5) for x in lo.tolist()])


# =====================================================================================
# H12/H1 NUR aus TradingView-Alarmen (Liquidity School PRO), Stand alerts_state.json
# Geschrieben von ingest_alert.py. Keine eigene Sweep-/MSB-Erkennung aus Kursen mehr.
# =====================================================================================
ALERTS_STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "alerts_state.json")
ALERT_MAX_AGE_DAYS = 5  # Setup läuft 5 Tage nach seinem letzten Alarm ab

def load_alerts_state():
    try:
        with open(ALERTS_STATE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"markets": {}}
    except Exception as e:
        print("alerts_state.json nicht lesbar:", e, file=sys.stderr)
        return {"markets": {}}

def _alert_dt(iso):
    return pd.Timestamp(iso).tz_convert(VIENNA)

def _alert_de(iso):
    return _alert_dt(iso).strftime("%d.%m. %H:%M")

def _empty_steps(detail="offen"):
    return [
        dict(key="sweep", label="H12 Sweep", status="pending", detail=detail),
        dict(key="msb", label="H1 Bruch (MSB)", status="pending", detail=detail),
        dict(key="entry", label="Entry", status="pending", detail=detail),
        dict(key="tp1", label="TP", status="pending", detail=detail),
        dict(key="tp2", label="TP2", status="pending", detail=detail),
    ]

def _after(h1, t0):
    """H1-Kerzen, die nach dem Zeitpunkt t0 enden (die Kerze, in der der Alarm kam, zählt mit)."""
    if h1 is None or not len(h1):
        return h1
    return h1[h1.index + pd.Timedelta(hours=1) > t0]

def _h12h1_from_alerts(mk, h1, now, state):
    kind = mk["kind"]
    nowts = pd.Timestamp(now).tz_convert(VIENNA)
    res = dict(state="KEIN SETUP (kein Alarm)", dir=0, notes=[], source="TradingView-Alarm",
               monday_block=nowts.weekday() == 0)
    m = (state.get("markets") or {}).get(mk["id"]) or {}
    s = m.get("setup")
    if not s or not s.get("active"):
        res["notes"].append("kein TradingView-Alarm von Liquidity School PRO für diesen Markt")
        res["steps"] = _empty_steps("kein Alarm")
        return res

    d = int(s.get("dir") or 0)
    sw, msb, ea = s.get("sweep"), s.get("msb"), s.get("entry_alert")
    lv = s.get("levels") or {}
    entry, sl, tp, tp2 = lv.get("entry"), lv.get("sl"), lv.get("tp"), lv.get("tp2")
    last_iso = (s.get("last_event") or {}).get("time") or s.get("start_time")
    setup_type = s.get("setup_type")
    res.update(dir=d, setup_type=setup_type, sweep_type=s.get("sweep_type"),
               alert_start=_alert_de(s["start_time"]), last_alert_time=_alert_de(last_iso),
               trend_alert=s.get("trend"))
    if s.get("trend"):
        res["kms"] = s["trend"]
    if sw:
        res["sweep_time"] = _alert_de(sw["time"])
        name = sw.get("sweep_type") or "Sweep"
        if sw.get("level_name"):
            name += " · " + ("unterhalb " if d == 1 else "oberhalb ") + sw["level_name"]
        if sw.get("generic"):
            name = "Sweep-Alarm ohne Richtung/Details"
        res["sweep_level_name"] = name
    if msb:
        res["msb_time"] = _alert_de(msb["time"])

    price = float(h1.Close.iloc[-1]) if h1 is not None and len(h1) else None
    res["price_now"] = price
    if entry is not None and price is not None:
        res["dist_entry"] = price - entry
        res["dist_entry_pct"] = (price - entry) / entry * 100

    filled = filled_by_alert = None
    tp_hit = sl_hit = None
    missed = False
    if ea:
        filled = filled_by_alert = _alert_dt(ea["time"])
        res["entry_time"] = _alert_de(ea["time"])
        res["entry_source"] = "Entry-Alarm (" + (ea.get("kind") or "entry") + ")"

    # Proxy-Check: Yahoo-Kurse (z. B. ES=F für SPX500, GC=F für Gold) können vom TradingView-Feed abweichen.
    price_ok = True
    if msb and entry is not None and sl is not None and len(h1):
        ref0 = _alert_dt(msb["time"])
        before = h1[h1.index + pd.Timedelta(hours=1) <= ref0]
        if len(before):
            c0 = float(before.Close.iloc[-1])
            risk0 = abs(entry - sl)
            if risk0 > 0 and abs(c0 - entry) > max(3 * risk0, 0.004 * entry):
                price_ok = False
                res["notes"].append(f"Kursdaten ({mk['proxy']}) weichen vom Alarm-Entry ab (Schluss vor dem Alarm {fmt(c0, kind)}); Entry/TP/SL nicht aus Kursen beurteilt")
    res["price_check"] = price_ok
    if msb and len(h1) and price_ok:
        ref = _alert_dt(msb["time"])
        for t, row in _after(h1, ref).iterrows():
            hi_, lo_ = float(row.High), float(row.Low)
            t_end = t + pd.Timedelta(hours=1)
            if filled is None:
                if entry is None:
                    break
                touched = lo_ <= entry if d == 1 else hi_ >= entry
                if touched:
                    filled = t
                    res["entry_time"] = ts_de(t)
                    res["entry_source"] = "Kurs hat Entry-Level erreicht"
                    # gleiche Kerze: SL zuerst annehmen (konservativ)
                    if sl is not None and ((d == 1 and lo_ <= sl) or (d == -1 and hi_ >= sl)):
                        sl_hit = t
                        break
                    if tp is not None and ((d == 1 and hi_ >= tp) or (d == -1 and lo_ <= tp)):
                        tp_hit = t
                        break
                    continue
                if tp is not None and ((d == 1 and hi_ >= tp) or (d == -1 and lo_ <= tp)):
                    missed = True
                    res["missed_time"] = ts_de(t)
                    break
                if sl is not None and ((d == 1 and lo_ <= sl) or (d == -1 and hi_ >= sl)):
                    sl_hit = t
                    res["sl_before_entry"] = True
                    break
            else:
                if filled_by_alert is not None:
                    if t < filled_by_alert:
                        continue  # erst ab der Kerze, in der der Entry-Alarm kam
                elif t <= filled:
                    continue
                if sl is not None and ((d == 1 and lo_ <= sl) or (d == -1 and hi_ >= sl)):
                    sl_hit = t
                    break
                if tp is not None and ((d == 1 and hi_ >= tp) or (d == -1 and lo_ <= tp)):
                    tp_hit = t
                    break
    if filled is not None and pd.Timestamp(filled).tz_convert(VIENNA).weekday() == 0:
        res["monday_entry"] = True
    if tp_hit is not None:
        res["tp1_hit"] = ts_de(tp_hit)
        res["_close"] = ("TP", pd.Timestamp(tp_hit).tz_convert("UTC").isoformat())
    if sl_hit is not None:
        res["sl_hit"] = ts_de(sl_hit)
        res["_close"] = ("SL", pd.Timestamp(sl_hit).tz_convert("UTC").isoformat())
    if missed:
        res["_close"] = ("verpasst", pd.Timestamp(t).tz_convert("UTC").isoformat())
    if s.get("invalidated"):
        res["_close"] = ("ungültig", s["invalidated"]["time"])

    notes = res["notes"]
    invalid_reason = None
    if s.get("invalidated"):
        invalid_reason = "Invalidierungs-Alarm am " + _alert_de(s["invalidated"]["time"])
    age_days = (nowts - _alert_dt(last_iso)).total_seconds() / 86400
    res["age_days"] = round(age_days, 1)
    expired = age_days > ALERT_MAX_AGE_DAYS
    if invalid_reason:
        res["state"] = "UNGÜLTIG"; notes.append(invalid_reason)
    elif expired:
        res["state"] = "UNGÜLTIG"; notes.append(f"abgelaufen: letzter Alarm vor mehr als {ALERT_MAX_AGE_DAYS} Tagen ({_alert_de(last_iso)})")
    elif sl_hit is not None:
        res["state"] = "UNGÜLTIG"
        notes.append(("SL vor dem Entry durchlaufen am " if res.get("sl_before_entry") else "SL nach Entry getroffen am ") + ts_de(sl_hit) + " (Kursdaten)")
    elif missed:
        res["state"] = "UNGÜLTIG"; notes.append("TP vor dem Entry erreicht am " + res["missed_time"] + " (Kursdaten)")
    elif tp_hit is not None:
        res["state"] = "ABGESCHLOSSEN (TP)"; notes.append("TP nach Entry erreicht am " + ts_de(tp_hit) + " (Kursdaten)")
    elif filled is not None:
        res["state"] = "ENTRY ERREICHT"
    elif msb:
        res["state"] = "MSB BESTÄTIGT – LIMIT @ " + (fmt(entry, kind) if entry is not None else "–")
    elif sw:
        res["state"] = "SWEEP ERKANNT (warte auf MSB)"
        if sw.get("wait_for"):
            notes.append("Alarm: warte auf " + sw["wait_for"] + " MSB")
    else:
        res["state"] = "KEIN SETUP (kein Alarm)"

    side = "bullisch" if d == 1 else ("bärisch" if d == -1 else "ohne Richtung")
    if sw:
        notes.append(f"Quelle TradingView-Alarm: {side} Sweep-Alarm am {res['sweep_time']}" + (f" ({s.get('sweep_type')})" if s.get("sweep_type") else ""))
    if msb:
        notes.append(f"Quelle TradingView-Alarm: {side} Market Structure Shift" + (f" im {msb.get('tf')}" if msb.get("tf") else "") + f" am {res['msb_time']}" + (f", Setup {setup_type}" if setup_type else ""))
        if not sw:
            notes.append("kein H12-Sweep-Alarm zu diesem Setup" + (f" (Art des Sweeps laut Alarm: {s.get('sweep_type')})" if s.get("sweep_type") else ""))
    if lv:
        notes.append("Entry/SL/TP aus dem Alarm: " + " / ".join(fmt(x, kind) if x is not None else "–" for x in (entry, sl, tp)))
    if ea:
        notes.append(f"Entry-Alarm ({ea.get('kind')}) am {_alert_de(ea['time'])}")
    if (msb or ea) and price_ok:
        notes.append("Entry erreicht / TP / SL nach dem Alarm aus den Kursdaten (H1) beurteilt")
    elif (msb or ea) and ea:
        notes.append("Entry erreicht nur laut Entry-Alarm")

    invalid = res["state"] == "UNGÜLTIG"
    steps = _empty_steps()
    if sw:
        steps[0].update(status="done", detail=_alert_de(sw["time"]) + " Alarm")
    elif msb:
        steps[0]["detail"] = "kein Sweep-Alarm"
    if msb:
        steps[1].update(status="done", detail=_alert_de(msb["time"]) + " Alarm")
    elif sw:
        steps[1]["detail"] = "warte auf MSB-Alarm"
    if entry is not None:
        steps[2]["label"] = "Entry " + fmt(entry, kind)
    if filled is not None:
        steps[2].update(status="done", detail="erreicht " + res["entry_time"] + (" (Alarm)" if ea else " (Kurs)"))
    elif msb and not invalid:
        steps[2]["detail"] = "Limit gesetzt"
    if tp is not None:
        steps[3]["label"] = "TP " + fmt(tp, kind)
    if tp_hit is not None:
        steps[3].update(status="done", detail=ts_de(tp_hit) + " (Kurs)")
    if tp2 is not None:
        steps[4]["label"] = "TP2 " + fmt(tp2, kind)
    else:
        steps[4]["detail"] = "kein TP2 im Alarm"
    if sl_hit is not None and filled is not None and not res.get("sl_before_entry"):
        steps.append(dict(key="invalid", label="Stop-Loss", status="failed", detail="SL " + ts_de(sl_hit)))
    elif invalid:
        for st in steps:
            if st["status"] == "pending":
                st["detail"] = "entfallen" if st["key"] != "tp2" else st["detail"]
        nxt = next((st for st in steps if st["status"] != "done" and st["key"] != "tp2"), None)
        if nxt is not None:
            nxt["status"] = "failed"
            nxt["detail"] = "verpasst" if missed else ("abgelaufen" if expired else "ungültig")
    res["steps"] = steps
    res["entry"], res["sl"], res["tp1"] = entry, sl, tp
    if tp2 is not None:
        res["tp2"] = tp2
    return res

def _alerts_module():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import ingest_alert
    return ingest_alert

def _last_trade(m, nowts):
    lt = m.get("last_trade")
    if not lt:
        return None
    age = (nowts - _alert_dt(lt["time"])).total_seconds()
    if age > 24 * 3600:
        return None
    text = f"Letzter Trade: {lt['result']} am {_alert_de(lt['time'])}"
    return dict(result=lt["result"], time=_alert_de(lt["time"]), text=text)

def h12h1_from_alerts(mk, h1, now, state):
    return h12h1_compute(mk, h1, now, state)[0]

def h12h1_compute(mk, h1, now, state):
    ia = _alerts_module()
    nowts = pd.Timestamp(now).tz_convert(VIENNA)
    m = (state.get("markets") or {}).get(mk["id"]) or {}
    s = m.get("setup")
    closed = None
    res = None
    if s and ia.is_h12h1_setup(s):
        res = _h12h1_from_alerts(mk, h1, now, state)
        closed = res.pop("_close", None)
    # Abgelaufene Setups bleiben wie bisher 5 Tage nach dem letzten Alarm ungültig,
    # außer der Trade wurde vorher durch TP/SL/Invalidierung beendet.
    if closed and res is not None:
        last = (s.get("last_event") or {}).get("time") or s.get("start_time")
        if closed[0] != "ungültig" and s.get("invalidated") is None:
            if (_alert_dt(closed[1]) - _alert_dt(last)).total_seconds() > (ALERT_MAX_AGE_DAYS * 86400 + 3600):
                # Setup war vor dem Treffer bereits abgelaufen: kein Trade-Abschluss
                closed = None
    if closed and res is not None:
        m = dict(m)
        m["setup"] = None
        m["last_trade"] = dict(result=closed[0], time=closed[1])
        res = None
        reset = True
    else:
        reset = bool(s is None or not ia.is_h12h1_setup(s)) and bool(m.get("last_trade"))

    if res is None:
        res = dict(state="KEIN SETUP" if reset else "KEIN SETUP (kein Alarm)", dir=0, notes=[],
                   source="TradingView-Alarm", monday_block=nowts.weekday() == 0)
        res["steps"] = _empty_steps("offen" if reset else "kein Alarm")
        if not reset:
            res["notes"].append("kein H12/H1-Alarm von Liquidity School PRO für diesen Markt")
    lt = _last_trade(m, nowts)
    res["last_trade"] = lt
    if lt:
        res["notes"].append(lt["text"])
    return res, closed

def persist_closures(closures):
    ia = _alerts_module()
    lock = ia.acquire_lock(ALERTS_STATE)
    try:
        st = ia.load_state(ALERTS_STATE)
        changed = False
        for mid, original, closed in closures:
            m = (st.get("markets") or {}).get(mid) or {}
            if m.get("setup") == original:
                ia.close_setup(m, closed[1], closed[0] + " erreicht" if closed[0] in ("TP", "SL") else closed[0], result=closed[0])
                m["history"] = (m.get("history", []) + [dict(time=closed[1], kind="closed", dir=original.get("dir"),
                                subject="", text="", action="reset", reason=closed[0])])[-ia.HISTORY_MAX:]
                changed = True
        if changed:
            ia.save_state(ALERTS_STATE, st)
    finally:
        lock.close()

def h12_trace_alerts(mk, s):
    return ["H12/H1 (nur TradingView-Alarme): " + s["state"] + ((" – " + "; ".join(s["notes"])) if s.get("notes") else "") + "."]

def main():
    now = datetime.now(VIENNA)
    alert_state = load_alerts_state()
    closures = []
    out = dict(generated_at=now.isoformat(), stand=now.strftime("%d.%m.%Y %H:%M"), timezone="Europe/Vienna", markets=[], errors=[])
    for mk in MARKETS:
        try:
            h, d = load(mk["yahoo"])
            h4 = build_h4(h, now)
            h1c = closed_h1(h, now)
            setup, closed = h12h1_compute(mk, h, now, alert_state)
            if closed:
                closures.append((mk["id"], alert_state["markets"][mk["id"]]["setup"], closed))
            dd = drop_incomplete_daily(d, mk["kind"], now)
            h4m = tf_metrics(h4)
            dm = tf_metrics(dd)
            sc = score_market(mk, h4m, dm, now)
            spark = [r(x, 5) for x in h4.Close.iloc[-40:].tolist()]
            daily_last = pd.Timestamp(dd.index[-1]).strftime("%d.%m.%Y")
            out["markets"].append(dict(
                id=mk["id"], name=mk["name"], tv=mk["tv"], yahoo=mk["yahoo"], proxy=mk["proxy"], kind=mk["kind"],
                price=r(h4m["close"], 5), price_fmt=fmt(h4m["close"], mk["kind"]),
                h4=clean(h4m), d1=clean(dm), daily_last=daily_last, spark=spark, chart=chart_series(h4),
                last_alert=LAST_ALERTS.get(mk["id"]),
                trace=trace(mk, h4m, dm, sc) + h12_trace_alerts(mk, setup),
                h12h1=setup_clean(setup),
                price_h1=r(float(h1c.Close.iloc[-1]), 5),
                price_h1_fmt=fmt(float(h1c.Close.iloc[-1]), mk["kind"]),
                **sc,
            ))
            print(mk["id"], sc["score"], sc["signal"], sc["engines"], "fresh", sc["freshness"], sc["age_h"])
        except Exception as e:
            out["errors"].append(dict(id=mk["id"], error=str(e)))
            print(mk["id"], "ERROR", e, file=sys.stderr)
    if closures:
        persist_closures(closures)
    out["markets"].sort(key=lambda m: -m["score"])
    for i, m in enumerate(out["markets"]):
        m["rank"] = i + 1
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("geschrieben", OUT, out["stand"])

def setup_clean(s):
    o = {}
    for k, v in s.items():
        o[k] = r(v, 5) if isinstance(v, float) else v
    return o

def clean(m):
    o = {}
    for k, v in m.items():
        if isinstance(v, float):
            o[k] = r(v, 5)
        else:
            o[k] = v
    return o

if __name__ == "__main__":
    main()
