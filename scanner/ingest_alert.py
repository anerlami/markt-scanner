#!/usr/bin/env python3
"""
TradingView-Alarm-Import für den Markt-Scanner (Andreas Fuchs).

Liest eine TradingView-Alarm-Mail (Body) und schreibt den H12/H1-Setup-Zustand je Markt
in alerts_state.json (gleicher Ordner wie dieses Skript). scanner_data.py liest diese Datei
und baut daraus die H12/H1-Schritte – ohne eigene Sweep-Erkennung.

Aufrufe:
  ingest_alert.py --date 2027-01-01T15:00:04Z --subject "Meldung: BTCUSD" < body.txt
  ingest_alert.py --batch mails.json          # JSON-Liste [{date, subject, body}, ...]
  Optionen: --state PFAD (Standard: alerts_state.json neben diesem Skript), --dry-run, --quiet

Ausgabe (stdout, JSON): je Mail {"result": "applied"|"duplicate"|"ignored", "market", "event", ...}
"""
import argparse, hashlib, html, json, os, re, sys
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import unquote
from zoneinfo import ZoneInfo

VIENNA = ZoneInfo("Europe/Vienna")
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_STATE = os.path.join(HERE, "alerts_state.json")
HISTORY_MAX = 20
SEEN_MAX = 3000
SCHEMA_VERSION = 2
MAX_AGE_DAYS = 5

# Symbol-/Namensvarianten -> Markt-ID des Scanners
SYMBOL_MAP = {
    "GER40": "GER40", "DE30EUR": "GER40", "DE30": "GER40", "DAX": "GER40", "GER30": "GER40", "DE40": "GER40",
    "NAS100": "NAS100", "NAS100USD": "NAS100", "US100": "NAS100", "NDX": "NAS100",
    "SPX500": "SPX500", "SPX500USD": "SPX500", "US500": "SPX500", "SPX": "SPX500",
    "XAUUSD": "XAUUSD", "XAU": "XAUUSD", "GOLD": "XAUUSD",
    "BTCUSD": "BTCUSD", "BTC": "BTCUSD",
    "EURUSD": "EURUSD", "EURJPY": "EURJPY", "GBPJPY": "GBPJPY", "USDCAD": "USDCAD",
    "AUDCAD": "AUDCAD", "EURCAD": "EURCAD",
}


def clean_body(body):
    """HTML oder Text -> Liste nicht-leerer Zeilen (Entities dekodiert, unsichtbare Zeichen entfernt)."""
    t = body or ""
    if re.search(r"<(html|body|div|table|br|p)\b", t, re.I):
        t = re.sub(r"(?is)<(script|style).*?</\1>", " ", t)
        t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</td>", "\n", t)
        t = re.sub(r"<[^>]+>", " ", t)
    t = html.unescape(t)
    t = t.replace("\u034f", "").replace("\u200c", "").replace("\u00a0", " ").replace("\u200b", "")
    return [ln.strip() for ln in t.splitlines() if ln.strip()]


def alert_text(lines):
    """Nachrichtentext des Alarms: Zeilen zwischen '<Symbol>-Alarm wurde ausgelöst' und 'Chart öffnen'."""
    start = None
    for i, ln in enumerate(lines):
        if re.search(r"-?\s*Alarm wurde ausgelöst", ln) and "(" in ln:
            start = i
    if start is None:
        for i, ln in enumerate(lines):
            if "Alarm wurde ausgelöst" in ln:
                start = i
    end = len(lines)
    for i, ln in enumerate(lines):
        if start is not None and i > start and (ln.startswith("Chart öffnen") or ln.startswith("Viele Dank") or ln.startswith("Vielen Dank")):
            end = i
            break
    if start is None:
        # Kein TradingView-Rahmen (z. B. nur der Nachrichtentext übergeben): alles bis 'Chart öffnen'
        seg = lines[:end] if end < len(lines) else lines
    else:
        seg = lines[start + 1:end]
    return seg


def chart_symbol(body):
    m = re.search(r"symbol=([^&\s)\"']+)", body or "")
    return unquote(m.group(1)) if m else None


def map_symbol(*cands):
    for c in cands:
        if not c:
            continue
        s = str(c).upper().strip()
        if ":" in s:
            s = s.split(":", 1)[1]
        s = s.replace("/", "").replace(" ", "")
        if s in SYMBOL_MAP:
            return SYMBOL_MAP[s]
    return None


def parse_num(s):
    """Zahl mit Punkt oder Komma als Dezimaltrenner; Tausenderpunkte (7.337,9 / 49.027,55) werden erkannt."""
    if s is None:
        return None
    s = s.strip().replace("\u202f", "").replace(" ", "")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


NUM = r"[-+]?\d[\d.,]*"


def field(text, label):
    m = re.search(r"(?im)^\s*" + label + r"\s*:?\s*(" + NUM + r")", text)
    return parse_num(m.group(1)) if m else None


def line_after(text, label):
    m = re.search(r"(?im)^\s*" + label + r"\s*:\s*(.+?)\s*$", text)
    return m.group(1).strip() if m else None


def parse_date(s):
    s = (s or "").strip()
    if not s:
        raise ValueError("Datum fehlt")
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        dt = parsedate_to_datetime(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=VIENNA)  # ohne Zone: Wiener Zeit annehmen
    return dt.astimezone(timezone.utc)


def direction_word(w):
    w = (w or "").lower()
    if w.startswith("bull") or w in ("buy", "long", "kauf"):
        return 1
    if w.startswith("bär") or w.startswith("baer") or w in ("sell", "short", "verkauf"):
        return -1
    return 0


def classify(seg, subject, body):
    """-> dict(kind, dir, ...) ; kind in sweep|msb|entry|invalid|ignored"""
    text = "\n".join(seg)
    low = text.lower()
    subj = (subject or "").strip()
    chart = chart_symbol(body)
    # Symbol: Chart-Link, sonst erste Zeile des Textes, sonst Betreff
    first = seg[0] if seg else ""
    m_head = re.match(r"^\s*([A-Za-z0-9:/.]+)\s*:", text)
    subj_sym = re.sub(r"^Meldung:\s*", "", subj).split()[0] if subj.startswith("Meldung:") and len(subj.split()) > 1 else None
    market = map_symbol(chart, m_head.group(1) if m_head else None, first, subj_sym)
    info = dict(market=market, chart_symbol=chart, text=text)

    manual = {"achtung entry", "sweep"}
    subj_name = re.sub(r"^Meldung:\s*", "", subj, flags=re.I).strip().lower()
    if subj_name in manual or any(ln.strip().lower() in manual for ln in seg):
        return dict(info, kind="ignored", reason="manueller Alarm", manual=True)

    if re.search(r"\bkreuzend\b|\bcrossing\b|\bkreuzt\b", subj + " " + text, re.I) and "sweep" not in low and "structure" not in low:
        return dict(info, kind="ignored", reason="Preisalarm")
    if "·" in text and re.search(r"(demand|supply)-zone", low):
        return dict(info, kind="ignored", reason="Zonen-Alarm (anderer Indikator)")

    m = re.search(r"(?im)^\s*(?:\S+:\s*)?(Bullisch\w*|Bärisch\w*|Baerisch\w*)\s+(H\d+|D|W|M\d+)?\s*(?:LQ|Liquidity)[- ]?Sweep\b(.*)$", text)
    if m:
        tf = (m.group(2) or "").upper() or None
        rest = m.group(3) or ""
        lvl = None
        lm = re.search(r"(oberhalb|unterhalb)\s+(?:des|der)\s+(.+)$", rest.strip(), re.I)
        if lm:
            lvl = lm.group(2).strip()
        wait = None
        wm = re.search(r"(?i)warte auf\s+(\S+)\s+(MSB|Market Structure)", text)
        if wm:
            wait = wm.group(1).upper()
        return dict(info, kind="sweep", dir=direction_word(m.group(1)), tf=tf, level_name=lvl, setup_type=line_after(text, "Setup"),
                    trend=line_after(text, "Trend"), sweep_type=line_after(text, "Art des Sweeps"),
                    extra=line_after(text, "Zusatz"), wait_for=wait)

    m = re.search(r"(?im)^\s*(?:\S+:\s*)?(Bullisch\w*|Bärisch\w*|Baerisch\w*)\s+(?:Market Structure Shift|Market Structure Break|MSB|MSS)\b(?:\s+im\s+(\S+))?", text)
    if m:
        st = line_after(text, "Art des Sweeps")
        setup = line_after(text, "Setup")
        htf_sweep = bool(st and re.search(r"sweep", st, re.I) and not re.search(r"kein", st, re.I)
                         and re.search(r"htf|h12|h4|d1|daily|extrem|fractal|premium|discount|sweep", st, re.I))
        return dict(info, kind="msb", dir=direction_word(m.group(1)), tf=(m.group(2) or "").upper() or None,
                    setup_type=setup, trend=line_after(text, "Trend"), sweep_type=st, htf_sweep=htf_sweep,
                    orderblock=line_after(text, "Orderblock"),
                    entry=field(text, "Entry"), sl=field(text, r"(?:Stopp?[- ]?Loss|SL)"),
                    tp=field(text, r"(?:Take[- ]?Profit|TP\s*1?)"), tp2=field(text, r"(?:Take[- ]?Profit\s*2|TP\s*2)"))

    if re.search(r"(?i)invalid|ungültig", text):
        d = 1 if re.search(r"(?i)bull", text) else (-1 if re.search(r"(?i)bär|bear", text) else 0)
        return dict(info, kind="invalid", dir=d, setup_type=line_after(text, "Setup"))

    m = re.search(r"(?im)^\s*(buy|sell|long|short)\s*$", text)
    if m:
        return dict(info, kind="entry", dir=direction_word(m.group(1)), entry_kind=m.group(1).lower(), setup_type=line_after(text, "Setup"))
    if re.search(r"(?i)\bentry\b", text) or re.search(r"(?i)\bentry\b", subj):
        d = 1 if re.search(r"(?i)\b(buy|long)\b", text) else (-1 if re.search(r"(?i)\b(sell|short)\b", text) else 0)
        return dict(info, kind="entry", dir=d, entry_kind="entry", setup_type=line_after(text, "Setup"),
                    entry=field(text, "Entry"), sl=field(text, r"(?:Stopp?[- ]?Loss|SL)"), tp=field(text, r"(?:Take[- ]?Profit|TP)"))
    return dict(info, kind="ignored", reason="kein LS-PRO-Alarm erkannt")


def acquire_lock(path):
    import fcntl
    f = open(os.path.join(os.path.dirname(os.path.abspath(path)), ".alerts_state.lock"), "a")
    fcntl.flock(f.fileno(), fcntl.LOCK_EX)
    return f


def load_state(path):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
    else:
        st = {}
    st.setdefault("version", SCHEMA_VERSION)
    st.setdefault("markets", {})
    st.setdefault("seen", [])
    st.setdefault("unmapped", [])
    return st


def save_state(path, st):
    st["version"] = SCHEMA_VERSION
    st["seen"] = st["seen"][-SEEN_MAX:]
    st["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def acquire_lock(path):
    import fcntl
    f = open(os.path.join(os.path.dirname(os.path.abspath(path)), ".alerts_state.lock"), "a")
    fcntl.flock(f.fileno(), fcntl.LOCK_EX)
    return f


def norm_setup(v):
    return re.sub(r"[\s/_\-]", "", (v or "")).upper()


def is_h12h1_label(v):
    return norm_setup(v) == "H12H1"


def is_h12h1_setup(s):
    if not s or not s.get("active"):
        return False
    sw = s.get("sweep") or {}
    if sw.get("generic"):
        return False
    if s.get("setup_type"):
        return is_h12h1_label(s.get("setup_type"))
    return (sw.get("tf") or "").upper() == "H12"


def close_setup(m, iso, reason, result=None):
    # Beendetes Setup nach previous verschieben und den Markt zurücksetzen.
    s = m.get("setup")
    if not s:
        return
    old = dict(s)
    old["active"] = False
    old["closed"] = dict(time=iso, reason=reason)
    m["previous"] = ((m.get("previous") or []) + [old])[-5:]
    m["setup"] = None
    if result:
        m["last_trade"] = dict(result=result, time=iso, dir=s.get("dir"), setup_type=s.get("setup_type") or "H12 / H1")


def setup_live(s, dt):
    if not is_h12h1_setup(s) or s.get("invalidated"):
        return False
    last = (s.get("last_event") or {}).get("time") or s.get("start_time")
    return (dt - datetime.fromisoformat(last)).total_seconds() <= MAX_AGE_DAYS * 86400


def ignore_reason(s, ev, dt):
    # None = Alarm gehört zu H12/H1 und wird angewendet; sonst Begründung.
    kind = ev["kind"]
    d = ev.get("dir", 0)
    label = ev.get("setup_type")
    live = setup_live(s, dt)
    if label and not is_h12h1_label(label):
        return f"Setup {label} ist kein H12/H1-Setup"
    if kind == "sweep":
        if (ev.get("tf") or "").upper() != "H12" or ev.get("generic") or not d:
            return "kein gerichteter H12-Sweep"
        return None
    if kind == "msb":
        if ev.get("tf") and ev.get("tf") != "H1":
            return f"Market Structure Shift im {ev.get('tf')} ist kein H1-Bruch"
        if label and is_h12h1_label(label):
            return None
        if live and not s.get("msb") and d and d == s.get("dir"):
            return None
        return "Market Structure Shift gehört zu keinem aktiven H12/H1-Setup"
    if kind == "entry":
        if not live:
            return "Entry ohne aktives H12/H1-Setup"
        if not d or d != s.get("dir"):
            return "Entry passt nicht zur Richtung des aktiven H12/H1-Setup"
        return None
    if kind == "invalid":
        if not live:
            return "Invalidierung ohne aktives H12/H1-Setup"
        if d and d != s.get("dir"):
            return "Invalidierung passt nicht zur Richtung des aktiven H12/H1-Setups"
        return None
    return "kein LS-PRO-Alarm erkannt"


def new_setup(direction):
    return dict(active=True, dir=direction, setup_type=None, start_time=None, start_kind=None,
                sweep=None, msb=None, entry_alert=None, levels=None, trend=None, sweep_type=None,
                invalidated=None, last_event=None)


def apply_event(st, ev, dt, subject):
    mk = ev["market"]
    m = st["markets"].setdefault(mk, dict(setup=None, history=[]))
    iso = dt.isoformat(timespec="seconds")
    kind = ev["kind"]
    d = ev.get("dir", 0)
    s = m.get("setup")
    action = None

    reason = ignore_reason(s, ev, dt)
    if reason:
        hist = dict(time=iso, kind=kind, dir=d, subject=subject, text=ev["text"], action="ignored", ignored=True, reason=reason)
        m["history"] = (m.get("history", []) + [hist])[-HISTORY_MAX:]
        return "ignored: " + reason

    def archive(reason):
        close_setup(m, iso, reason)

    if s and not setup_live(s, dt):
        archive("abgelaufen oder kein H12/H1-Setup")
        s = None

    if kind in ("sweep", "msb"):
        if s and s.get("active"):
            if d and s.get("dir") and d != s["dir"]:
                archive("gegenläufiger Alarm")
                s = None
            elif kind == "sweep" and s.get("msb"):
                # neuer Sweep nach bereits erfolgtem Bruch: neues Setup
                archive("neuer Sweep")
                s = None
            elif kind == "msb" and s.get("msb"):
                archive("neuer Market Structure Shift")
                s = None
        if not s or not s.get("active"):
            s = new_setup(d)
            s["start_time"] = iso
            s["start_kind"] = kind
        if not s.get("dir") and d:
            s["dir"] = d
        s["setup_type"] = "H12 / H1"
        if kind == "sweep":
            s["sweep"] = dict(time=iso, dir=d, tf=ev.get("tf"), level_name=ev.get("level_name"),
                              sweep_type=ev.get("sweep_type"), trend=ev.get("trend"), extra=ev.get("extra"),
                              wait_for=ev.get("wait_for"), generic=bool(ev.get("generic")), text=ev["text"])
            if ev.get("sweep_type"):
                s["sweep_type"] = ev["sweep_type"]
            if ev.get("trend"):
                s["trend"] = ev["trend"]
        else:
            s["msb"] = dict(time=iso, dir=d, tf=ev.get("tf"), text=ev["text"])
            s["setup_type"] = "H12 / H1"
            if ev.get("trend"):
                s["trend"] = ev["trend"]
            if ev.get("sweep_type"):
                s["sweep_type"] = ev["sweep_type"]
            s["orderblock"] = ev.get("orderblock")
            if ev.get("htf_sweep") and not s.get("sweep"):
                s["sweep"] = dict(time=iso, dir=d, tf="HTF", level_name=None, sweep_type=ev.get("sweep_type"),
                                  trend=ev.get("trend"), extra=None, wait_for=None, generic=False,
                                  from_msb=True, text=ev["text"])
            if ev.get("entry") is not None or ev.get("sl") is not None or ev.get("tp") is not None:
                s["levels"] = dict(entry=ev.get("entry"), sl=ev.get("sl"), tp=ev.get("tp"), tp2=ev.get("tp2"),
                                   time=iso, source="MSB-Alarm")
        action = "setup"
    elif kind == "entry":
        if s and s.get("active"):
            if d and s.get("dir") and d != s["dir"]:
                action = "entry_gegenläufig_ignoriert"
            else:
                s["entry_alert"] = dict(time=iso, dir=d, kind=ev.get("entry_kind"), text=ev["text"])
                if ev.get("entry") is not None:
                    lv = s.get("levels") or dict(entry=None, sl=None, tp=None, tp2=None)
                    lv.update(entry=ev.get("entry"), time=iso, source="Entry-Alarm")
                    if ev.get("sl") is not None:
                        lv["sl"] = ev["sl"]
                    if ev.get("tp") is not None:
                        lv["tp"] = ev["tp"]
                    s["levels"] = lv
                action = "entry"
        else:
            action = "entry_ohne_setup"
    elif kind == "invalid":
        close_setup(m, iso, "Invalidierungs-Alarm", result="ungültig")
        action = "invalidiert"
    if s is not None and action in ("setup", "entry"):
        s["last_event"] = dict(time=iso, kind=kind, dir=d, subject=subject, text=ev["text"])
        m["setup"] = s
    hist = dict(time=iso, kind=kind, dir=d, subject=subject, text=ev["text"], action=action)
    m["history"] = (m.get("history", []) + [hist])[-HISTORY_MAX:]
    return action


def ingest_one(st, date, subject, body):
    dt = parse_date(date)
    lines = clean_body(body)
    seg = alert_text(lines)
    ev = classify(seg, subject, body)
    key_text = "\n".join(seg)
    key = hashlib.sha1((dt.isoformat(timespec="seconds") + "|" + (subject or "").strip() + "|" + key_text).encode("utf-8")).hexdigest()
    res = dict(date=dt.isoformat(timespec="seconds"), subject=subject, market=ev.get("market"), event=ev["kind"])
    if key in st["seen"]:
        res["result"] = "duplicate"
        return res
    if ev["kind"] == "ignored":
        st["seen"].append(key)
        res.update(result="ignored", reason=ev.get("reason"))
        return res
    if not ev.get("market"):
        st["seen"].append(key)
        st["unmapped"] = (st["unmapped"] + [dict(time=dt.isoformat(timespec="seconds"), subject=subject, text=key_text)])[-50:]
        res.update(result="ignored", reason="Symbol keinem Markt zugeordnet")
        return res
    action = apply_event(st, ev, dt, subject)
    st["seen"].append(key)
    if action and action.startswith("ignored: "):
        res.update(result="ignored", reason=action[len("ignored: "):], dir=ev.get("dir"))
    else:
        res.update(result="applied", action=action, dir=ev.get("dir"))
    return res


def main():
    ap = argparse.ArgumentParser(description="TradingView-Alarm in alerts_state.json übernehmen")
    ap.add_argument("--date", help="Datum der Mail (ISO 8601, z. B. 2027-01-01T15:00:04Z; ohne Zone = Wiener Zeit)")
    ap.add_argument("--subject", default="", help="Betreff der Mail")
    ap.add_argument("--batch", help="JSON-Datei mit Liste [{date, subject, body}, ...]")
    ap.add_argument("--state", default=DEFAULT_STATE)
    ap.add_argument("--dry-run", action="store_true", help="nur parsen, nichts schreiben")
    ap.add_argument("--rebuild", action="store_true", help="mit --batch: Zustand aus dieser Liste komplett neu aufbauen")
    a = ap.parse_args()
    if a.rebuild and not a.batch:
        ap.error("--rebuild nur zusammen mit --batch")
    lock = acquire_lock(a.state)
    st = dict(version=SCHEMA_VERSION, markets={}, seen=[], unmapped=[]) if a.rebuild else load_state(a.state)
    results = []
    if a.batch:
        items = json.load(open(a.batch, encoding="utf-8"))
        items = sorted(items, key=lambda x: parse_date(x["date"]))
        for it in items:
            results.append(ingest_one(st, it["date"], it.get("subject", ""), it.get("body", "")))
    else:
        if not a.date:
            ap.error("--date ist erforderlich (oder --batch)")
        body = sys.stdin.read()
        results.append(ingest_one(st, a.date, a.subject, body))
    if not a.dry_run and (a.rebuild or any(r["result"] != "duplicate" for r in results)):
        save_state(a.state, st)
    lock.close()
    print(json.dumps(results if a.batch else results[0], ensure_ascii=False))


if __name__ == "__main__":
    main()
