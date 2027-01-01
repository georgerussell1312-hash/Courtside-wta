"""Courtside WTA: statystyki singlowe z API wtatennis.com."""
import base64
import math
import random
import unicodedata
import html
import io
import re
from pathlib import Path

import pandas as pd
import plotly.express as px
import requests
import streamlit as st
from PIL import Image, ImageDraw, ImageFilter

API = "https://api.wtatennis.com/tennis/players"
PHOTO = "https://wtafiles.blob.core.windows.net/images/headshots/{}.jpg"
HEADERS = {"User-Agent": "Mozilla/5.0 CourtsideWTA"}
ROUNDS = {"Q": "QF", "S": "SF"}
SURFACES = {"Hard": "#3B8BD4", "Clay": "#D2693C", "Grass": "#4C9F5A"}

st.set_page_config(page_title="Courtside WTA", page_icon="🎾", layout="wide")


@st.cache_data(ttl=3600, show_spinner="Pobieram dane z WTA…")
def get_json(url):
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def cut_white(raw):
    """Zamienia białe tło (połączone z górą i bokami zdjęcia) na przezroczyste."""
    img = Image.open(io.BytesIO(raw)).convert("RGBA")
    img.thumbnail((500, 600))
    w, h = img.size
    mask = img.convert("RGB").point(lambda v: 255 if v > 232 else 0).convert("L").point(lambda v: 255 if v == 255 else 0)
    seeds = [(x, 0) for x in range(0, w, 10)] + [(x, y) for x in (0, w - 1) for y in range(0, h, 10)]
    for xy in seeds:
        if mask.getpixel(xy) == 255:
            ImageDraw.floodfill(mask, xy, 128)
    alpha = mask.point(lambda v: 0 if v == 128 else 255)
    img.putalpha(alpha.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1)))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


@st.cache_data(ttl=86400, show_spinner=False)
def photo(pid, name=""):
    # Własne zdjęcie obok app.py, np. aryna-sabalenka.jpg, ma pierwszeństwo.
    slug = name.lower().replace(" ", "-")
    root = Path(__file__).parent
    for folder in (root, root / "photos"):
        for ext in ("png", "jpg", "jpeg", "webp"):
            own = folder / f"{slug}.{ext}"
            if slug and own.exists():
                return own.read_bytes()
    try:
        r = requests.get(PHOTO.format(pid), headers=HEADERS, timeout=8)
        r.raise_for_status()
        return cut_white(r.content) if r.headers.get("content-type", "").startswith("image") else None
    except (requests.RequestException, OSError):
        return None


def ranking():
    """Top 200 rankingu: {id: (nazwisko, kraj, miejsce)}."""
    players = {}
    for page in (0, 1):
        try:
            data = get_json(f"{API}/ranked?type=rankSingles&metric=singles&page={page}&pageSize=100")
        except (requests.RequestException, ValueError):
            break
        if isinstance(data, dict):
            data = next((v for v in data.values() if isinstance(v, list)), [])
        for item in data:
            p = item.get("player") or item
            if p.get("id"):
                players[int(p["id"])] = (p.get("fullName", str(p["id"])), p.get("countryCode", "N/A"),
                                         item.get("ranking") or item.get("rank") or "N/A")
    return players


def extra_rows(pid):
    """Mecze spoza WTA (pokazówki itd.) z pliku extra_matches.csv obok app.py."""
    path = Path(__file__).parent / "extra_matches.csv"
    if not path.exists():
        return []
    try:
        x = pd.read_csv(path, dtype=str).fillna("")
    except (OSError, ValueError):
        return []
    rows = []
    for r in x[x.player_id.str.strip() == str(pid)].itertuples():
        won = r.won.strip().lower() in ("1", "w", "tak")
        score = r.score if won else re.sub(r"(\d+)-(\d+)", r"\2-\1", r.score)  # API podaje wynik od strony zwyciężczyni
        rows.append({"s_d_flag": "S", "winner": 1 if won else 2, "player_1": str(pid), "scores": score,
                     "round_name": r.round or "Pokaz", "tourn_round": "9", "qpm_flag": "M", "tourn_year": r.date[:4],
                     "StartDate": r.date, "Surface": r.surface or "N/A", "rank_2": None,
                     "opponent": {"id": None, "fullName": r.opponent},
                     "tournament": {"tournamentGroup": {"name": r.event}}})
    return rows


def parse(data, pid):
    rows = []
    for m in data.get("matches", []):
        score = str(m.get("scores") or "")
        if m.get("s_d_flag") != "S" or m.get("winner") not in (1, 2) or not re.search(r"\d-\d", score):
            continue
        won = m["winner"] == (1 if str(m.get("player_1")) == str(pid) else 2)
        sets = [(int(a), int(b)) for a, b in re.findall(r"(\d+)-(\d+)", re.sub(r"\(.*?\)", "", score))]
        # Pełny mecz: ktoś wygrał 2 pełne sety i nie było kreczu.
        finished = [s for s in sets if max(s) >= 6 and (abs(s[0] - s[1]) >= 2 or max(s) == 7)]
        full = (len(finished) == len(sets) and max(sum(a > b for a, b in sets), sum(b > a for a, b in sets)) == 2
                and not re.search("ret|def", score, re.I))
        # Wynik w API jest podany od strony zwyciężczyni.
        mine = sets if won else [(b, a) for a, b in sets]
        t = m.get("tournament") or {}
        group = t.get("tournamentGroup") or {}
        opp = m.get("opponent") or {}
        rnd = str(m.get("round_name") or "")
        rows.append({
            "date": str(m.get("StartDate") or "")[:10], "year": int(m.get("tourn_year") or 0),
            "main": m.get("qpm_flag") == "M", "order": int(m.get("tourn_round") or 0),
            "event": str(group.get("name") or m.get("TournamentName") or "N/A").title(),
            "surface": str(m.get("Surface") or "N/A").title(), "round": ROUNDS.get(rnd, rnd),
            "gid": group.get("id"), "opp_id": opp.get("id"), "opponent": opp.get("fullName", "N/A"),
            "opp_rank": m.get("rank_2") if m.get("rank_2") not in (0, 9999) else None,
            "won": won, "score": score, "full": full,
            "my_score": "  ".join(f"{a}-{b}" for a, b in mine) + (" (krecz)" if re.search("ret", score, re.I) else ""),
            "games": sum(a + b for a, b in mine) if full else None,
            "my_games": sum(a for a, _ in mine) if full else None,
            "sets": len(sets) if full else None,
            "first_set": (mine[0][0] > mine[0][1]) if full else None,
            "tiebreak": any({a, b} == {6, 7} for a, b in sets) if full else None,
        })
    df = pd.DataFrame(rows)
    return df.sort_values(["date", "main", "order"], ascending=False).reset_index(drop=True) if rows else df


def all_matches(pid):
    """WTA oddaje mecze porcjami: zbiera kolejne strony i ostatnie sezony, bez powtórek."""
    found = {}

    def add(query):
        before = len(found)
        for m in get_json(f"{API}/{pid}/matches{query}").get("matches", []):
            key = tuple(str(m.get(k)) for k in ("StartDate", "tourn_nbr", "tourn_round", "qpm_flag",
                                                "s_d_flag", "player_2", "scores"))
            found[key] = m
        return len(found) > before

    add("")
    for query in ["?page={}&pageSize=100"] + [f"?year={y}&page={{}}&pageSize=100" for y in (2026, 2025, 2024)]:
        for page in range(20):
            try:
                if not add(query.format(page)) and page:
                    break
            except (requests.RequestException, ValueError):
                break
    return {"matches": list(found.values())}


def card(name, pid, recent, label, values, line):
    """Karta w stylu bota do typowania: linia, skuteczność i słupki."""
    hits = [v > line for v in values]
    top = max(values + [line]) * 1.1
    bars = "".join(f'<i style="height:{max(100 * v / top, 3):.0f}%;background:{"#33a566" if h else "#b03a30"}">'
                   f'<b>{v:g}</b></i>' for v, h in zip(values, hits))
    img = photo(pid, name)
    img = f'<img src="data:image/jpeg;base64,{base64.b64encode(img).decode()}">' if img else ""
    st.markdown(f"""<div class="bot">
<div class="head">{img}<span>{html.escape(name)}</span><small>ostatni rywal:<br>{html.escape(str(recent.opponent.iloc[0]))}</small></div>
<div class="two"><div class="box"><em>LINIA</em><strong>{line + 0.5:g}+</strong>{label}</div>
<div class="box cream"><strong>{100 * sum(hits) / len(hits):.0f}%</strong>trafień w ostatnich {len(hits)}</div></div>
<div class="box"><div class="bars">{bars}<u style="bottom:{100 * line / top:.0f}%"></u></div>
{line + 0.5:g}+ w {sum(hits)} z {len(hits)} (od lewej najstarszy)</div>
<div class="box"><strong class="small">{sum(values) / len(values):.1f}</strong> średnio, {label.lower()}</div></div>""",
                unsafe_allow_html=True)


CSS = """<style>
@import url('https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@600;700&display=swap');
.stat{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:10px 0}
.stat div{background:#16253f;border-bottom:4px solid #f28c28;border-radius:12px;padding:12px 16px;color:#cfd6e4}
.stat b{display:block;color:#fff;font:700 2.4rem 'Barlow Condensed',sans-serif}
.mrow{display:flex;gap:12px;align-items:center;background:#16253f;border-radius:12px;padding:10px 12px;margin:6px 0}
.mrow small{color:#9fb0c8}.sc{margin-left:auto;font:700 1.2rem 'Barlow Condensed',sans-serif;white-space:nowrap}
.badge{font-weight:700;border-radius:8px;padding:4px 11px;color:#fff}.w{background:#33a566}.l{background:#b03a30}
.stApp{background:#0b1f18}[data-testid="stSidebar"]{background:#102c22}
.bot{max-width:520px;border:2px solid #f0c566;border-radius:20px;padding:10px;background:#102c22;color:#fff}
.head{display:flex;gap:10px;align-items:center;background:#7f201c;border-radius:12px;padding:10px;font-weight:700}
.head img{width:84px;height:96px;margin:-10px 0 -10px -4px;object-fit:cover;object-position:top}
.head small{margin-left:auto;text-align:right;font-weight:400}
.two{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.box{background:#16392b;border-radius:12px;padding:12px;margin-top:8px}
.box em{display:block;color:#f0c566;font-style:normal;font-weight:700}
.box strong{display:block;font-size:3.2rem;line-height:1.2}
.box strong.small{display:inline;font-size:1.8rem}
.cream{background:#f6e4bd;color:#8a1f1a;text-align:center;border-block:8px solid #b03a30}
.bars{position:relative;display:flex;gap:4px;align-items:flex-end;height:130px;margin:18px 0 6px}
.bars i{flex:1;position:relative;border-radius:4px 4px 0 0}
.bars i b{position:absolute;top:-18px;width:100%;text-align:center;font-size:.75rem;font-style:normal}
.bars u{position:absolute;left:0;right:0;border-top:2px dashed #f0c566}
</style>"""


BRISBANE = """1 1 RYBAKINA, Elena KAZ
2 Bye
3 MARIA, Tatjana GER
4 BOULTER, Katie GBR
5 STEARNS, Peyton USA
6 SONMEZ, Zeynep TUR
7 Bye
8 15 KALINSKAYA, Anna
9 9 OSAKA, Naomi JPN
10 Bye
11 LI, Ann USA
12 SAMSONOVA, Liudmila
13 ALEXANDROVA, Ekaterina
14 BEJLEK, Sara CZE
15 Bye
16 7 KOSTYUK, Marta UKR
17 3 SABALENKA, Aryna
18 Bye
19 Q Qualifier
20 WC PRESTON, Taylah AUS
21 PAOLINI, Jasmine ITA
22 KALININA, Anhelina UKR
23 Bye
24 13 BOUZKOVA, Marie CZE
25 11 ZHENG, Qinwen CHN
26 Bye
27 Q Qualifier
28 TAGGER, Lilli AUT
29 STARODUBTSEVA, Yuliia UKR
30 Q Qualifier
31 Bye
32 8 SHNAIDER, Diana
33 6 SWIATEK, Iga POL
34 Bye
35 POTAPOVA, Anastasia AUT
36 Q Qualifier
37 BARTUNKOVA, Nikola CZE
38 FRECH, Magdalena POL
39 Bye
40 10 FERNANDEZ, Leylah CAN
41 14 OSTAPENKO, Jelena LAT
42 Bye
43 RAKHIMOVA, Kamilla UZB
44 WC KASATKINA, Daria AUS
45 WC JOINT, Maya AUS
46 Q Qualifier
47 Bye
48 4 PEGULA, Jessica USA
49 5 MUCHOVA, Karolina CZE
50 Bye
51 WC JONES, Emerson AUS
52 BUCSA, Cristina ESP
53 PARKS, Alycia USA
54 RUSE, Elena-Gabriela ROU
55 Bye
56 12 ANISIMOVA, Amanda USA
57 16 NAVARRO, Emma USA
58 Bye
59 Q Qualifier
60 SNIGUR, Daria UKR
61 KRUEGER, Ashlyn USA
62 BIRRELL, Kimberly AUS
63 Bye
64 2 ANDREEVA, Mirra
"""


def key(name):
    """'RYBAKINA, Elena' albo 'Elena Rybakina' -> 'elenarybakina' (bez polskich znaków i wielkości liter)."""
    if "," in name:
        last, first = name.split(",", 1)
        name = f"{first} {last}"
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub("[^a-z]", "", plain.lower())


def parse_draw(text):
    """64 miejsca: nazwisko, 'Bye' albo 'Qualifier'. Bierze pierwsze wystąpienie każdego numeru."""
    slots = {}
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"^(\d{1,2}) (?:(?:\d{1,2}|WC|Q|LL|SE|PR|Alt) )?(?:(Bye)|(Qualifier)|([^,]+, .+?))(?: [A-Z]{3})?$", line)
        if m and 1 <= int(m[1]) <= 64 and int(m[1]) not in slots:
            slots[int(m[1])] = "Bye" if m[2] else "Kwalifikantka" if m[3] else m[4].strip()
    return [slots.get(i) for i in range(1, 65)]


def strength(name, players):
    """Siła zawodniczki: ranking (logarytm) i forma z ostatnich 15 meczów."""
    pid = next((i for i, p in players.items() if key(p[0]) == key(name)), None)
    rank = players[pid][2] if pid and str(players[pid][2]).isdigit() else 120
    form = 0.5
    if pid:
        try:
            recent = parse(all_matches(pid), pid).head(15)
            form = recent.won.mean() if len(recent) >= 5 else 0.5
        except (requests.RequestException, ValueError, AttributeError):
            pass
    return -150 * math.log10(int(rank)) + 200 * (form - 0.5), int(rank), form


def win_prob(a, b):
    return 1 / (1 + 10 ** ((b - a) / 400))


def simulate(slots, rating, runs=4000):
    rng, titles = random.Random(1), {}
    for _ in range(runs):
        field = list(slots)
        while len(field) > 1:
            nxt = []
            for a, b in zip(field[::2], field[1::2]):
                if a == "Bye" or b == "Bye":
                    nxt.append(b if a == "Bye" else a)
                else:
                    nxt.append(a if rng.random() < win_prob(rating[a], rating[b]) else b)
            field = nxt
        titles[field[0]] = titles.get(field[0], 0) + 1
    return {k: 100 * v / runs for k, v in titles.items()}


def pct(series):
    s = series.dropna()
    return f"{100 * s.astype(float).mean():.0f}% ({int(s.sum())}/{len(s)})" if len(s) else "N/A"


def stats(df):
    full = df[df.full]
    cards = {
        "Bilans": f"{int(df.won.sum())}-{int((~df.won).sum())}", "Wygrane mecze": pct(df.won),
        "Wygrany 1. set": pct(full.first_set), "Wygrane 2:0": pct(full.won & (full.sets == 2)),
        "Mecze 3-setowe": pct(full.sets == 3), "Mecze z tie-breakiem": pct(full.tiebreak),
        "Śr. gemów w meczu": f"{full.games.mean():.1f}" if len(full) else "N/A",
        "Śr. gemów zawodniczki": f"{full.my_games.mean():.1f}" if len(full) else "N/A",
    }
    st.markdown('<div class="stat">' + "".join(f"<div>{k}<b>{v}</b></div>" for k, v in cards.items()) + "</div>",
                unsafe_allow_html=True)


def match_list(df):
    """Ostatnie mecze z wynikiem od strony zawodniczki."""
    for m in df.itertuples():
        rank = f" (#{int(m.opp_rank)})" if pd.notna(m.opp_rank) else ""
        st.markdown(f'''<div class="mrow"><span class="badge {"w" if m.won else "l"}">{"W" if m.won else "L"}</span>
<span><b>{html.escape(str(m.opponent))}{rank}</b><br><small>{html.escape(str(m.event))} · {html.escape(str(m.round))} ·
{m.surface} · {m.date}</small></span><span class="sc">{html.escape(m.my_score)}</span></div>''', unsafe_allow_html=True)


def table(df):
    t = df.assign(W=df.won.map({True: "W", False: "L"}))
    t = t[["date", "event", "round", "surface", "opponent", "opp_rank", "W", "score", "games"]]
    t.columns = ["Start turnieju", "Turniej", "Runda", "Kort", "Rywalka", "Ranking rywalki", "W/L",
                 "Wynik (zwyciężczyni)", "Gemy"]
    st.dataframe(t, hide_index=True, width="stretch")


def serve_stats(m, pid):
    """Statystyki serwisowe jednego meczu albo None, gdy WTA ich nie ma."""
    base = f"https://api.wtatennis.com/tennis/tournaments/{int(m.gid)}/{m.year}/matches"
    want = [tuple(map(int, s)) for s in re.findall(r"(\d+)-(\d+)", re.sub(r"\(.*?\)", "", m.score))]
    try:
        for x in get_json(base)["matches"]:
            ids = (str(x.get("PlayerIDA")), str(x.get("PlayerIDB")))
            if x.get("DrawMatchType") != "S" or set(ids) != {str(pid), str(int(m.opp_id))}:
                continue
            # Te same rywalki mogą grać dwa razy w turnieju (np. WTA Finals), więc porównujemy też wynik.
            got = re.findall(r"(\d+)-(\d+)", re.sub(r"\(.*?\)", "", str(x.get("ScoreString"))))
            got = [tuple(map(int, s)) for s in got]
            if got not in (want, [(b, a) for a, b in want]):
                continue
            rows = get_json(f"{base}/{x['MatchID']}/stats")
            d = next(r for r in rows if r.get("setnum") == 0)
            k = "a" if ids[0] == str(pid) else "b"
            o = "b" if k == "a" else "a"
            return {"Data turnieju": m.date, "Turniej": m.event, "Rywalka": m.opponent,
                    "Asy": d["aces" + k], "Asy rywalki": d["aces" + o], "Podwójne błędy": d["dblflt" + k],
                    "serve": d["totservplayed" + k], "in": d["ptsplayed1stserv" + k],
                    "won1": d["ptswon1stserv" + k], "won": d["ptstotwonserv" + k]}
    except (requests.RequestException, ValueError, KeyError, TypeError, StopIteration):
        return None
    return None


st.sidebar.title("🎾 Courtside WTA")
players = ranking()
if players:
    pid = st.sidebar.selectbox("Zawodniczka (wpisz, żeby szukać)", list(players), format_func=lambda i: players[i][0])
else:
    st.sidebar.warning("Nie udało się pobrać rankingu. Wpisz ID zawodniczki.")
    pid = int(st.sidebar.number_input("ID WTA", value=320760, step=1))
try:
    raw = all_matches(pid)
    raw["matches"] += extra_rows(pid)
    career = parse(raw, pid)
except (requests.RequestException, ValueError) as e:
    st.error(f"WTA nie odpowiada. Odśwież stronę za chwilę. Szczegóły: {e}")
    st.stop()
if career.empty:
    st.info("Brak meczów singlowych dla tej zawodniczki.")
    st.stop()

st.markdown(CSS, unsafe_allow_html=True)
name, country, rank = players.get(pid, (f"ID {pid}", "N/A", "N/A"))
left, right = st.columns([1, 4])
if photo(pid, name):
    left.image(photo(pid, name), width=150)
right.title(name)
right.write(f"Kraj: {country} | Ranking: {rank} | Ostatni turniej w danych od: {career.date.iloc[0]}")

season = st.sidebar.selectbox("Sezon", ["Wszystkie"] + sorted(career.year.unique().tolist(), reverse=True), index=1)
surface = st.sidebar.selectbox("Nawierzchnia", ["Wszystkie", *SURFACES])
view = st.sidebar.radio("Widok", ["Profil", "Serwis", "Losowanie", "H2H", "Nawierzchnie", "Turniej"])
df = career if season == "Wszystkie" else career[career.year == season]
if surface != "Wszystkie":
    df = df[df.surface == surface]

if career.year.max() < 2026:
    st.warning(f"WTA oddała mecze tylko do {career.year.max()} roku.")

if view == "Profil":
    n = st.radio("Ostatnie mecze", [5, 10, 15, 20], format_func=lambda v: f"L{v}", horizontal=True)
    recent = df.head(n)
    if recent.empty:
        st.info("Brak meczów dla tych filtrów.")
        st.stop()
    st.caption(f"Ostatnie {len(recent)} meczów. Gemy i sety liczą się tylko z dokończonych spotkań. "
               "Mecze spoza WTA możesz dopisać w pliku extra_matches.csv.")
    stats(recent)
    st.subheader("Ostatnie mecze")
    match_list(recent.head(5))
    with st.expander("Wszystkie mecze z tego zakresu"):
        table(recent)
    st.divider()
    st.subheader("Linie do typowania")
    kinds = {"Gemy w meczu": ("games", 21.5), "Gemy zawodniczki": ("my_games", 11.5),
             "Asy": ("Asy", 3.5), "Podwójne błędy": ("Podwójne błędy", 2.5)}
    kind = st.selectbox("Co sprawdzasz?", list(kinds))
    field, default = kinds[kind]
    line = st.number_input("Linia", 0.5, 40.5, default, 1.0)
    base = df[df.full]
    if field in ("games", "my_games"):
        recent = base.head(10)
        values = [float(v) for v in recent[field]]
    else:
        recent = base.head(10)
        got = [(i, serve_stats(m, pid)) for i, m in zip(recent.index, recent.itertuples())
               if pd.notna(m.gid) and pd.notna(m.opp_id)]
        got = [(i, g) for i, g in got if g]
        recent = recent.loc[[i for i, _ in got]]
        values = [float(g[field]) for _, g in got]
    if values:
        card(name, pid, recent, kind, values[::-1], line)
    else:
        st.info("N/A: brak danych dla tych filtrów.")
elif view == "Losowanie":
    st.caption("Losowanie z oficjalnego PDF WTA (Brisbane 2027). Wklej inne, żeby sprawdzić kolejny turniej.")
    text = st.text_area("Tekst losowania (numer, nazwisko)", BRISBANE, height=120)
    slots = parse_draw(text)
    if None in slots:
        st.error(f"Nie rozpoznałem miejsc: {[i + 1 for i, s in enumerate(slots) if s is None][:10]}")
        st.stop()
    with st.spinner("Liczę siłę zawodniczek (pierwszy raz potrwa chwilę)…"):
        known = {}
        for s in set(slots) - {"Bye", "Kwalifikantka"}:
            known[s] = strength(s, players)
    rating = {s: v[0] for s, v in known.items()}
    rating["Kwalifikantka"] = -150 * math.log10(120)
    rating["Bye"] = 0
    odds = simulate(slots, rating)
    rows = []
    for a, b in zip(slots[::2], slots[1::2]):
        if "Bye" in (a, b):
            continue
        p = win_prob(rating[a], rating[b])
        rows.append({"Zawodniczka A": a.title(), "Zawodniczka B": b.title(),
                     "Szansa A": f"{100 * p:.0f}%", "Szansa B": f"{100 * (1 - p):.0f}%"})
    st.subheader("Pierwsza runda")
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.subheader("Szansa na tytuł")
    top = pd.DataFrame([{"Zawodniczka": k.title(), "Ranking": known[k][1], "Forma (15 meczów)": f"{100 * known[k][2]:.0f}%",
                         "Szansa %": round(v, 1), "Kurs fair": round(100 / v, 1)}
                        for k, v in sorted(odds.items(), key=lambda x: -x[1])[:12] if k in known])
    st.dataframe(top, hide_index=True, width="stretch")
    st.caption("To prosta symulacja: ranking i forma z ostatnich 15 meczów, 4000 losowań drabinki. Nie zna "
               "kontuzji, nawierzchni ani zmęczenia i nie była testowana na starych turniejach. "
               "Kwalifikantki mają przyjęty ranking 120. Kurs fair to 100 podzielone przez szansę.")
elif view == "Serwis":
    n = st.radio("Ostatnie mecze", [5, 10, 15, 20], horizontal=True)
    found = []
    with st.spinner("Pobieram statystyki meczów…"):
        for m in df.head(n).itertuples():
            if pd.notna(m.gid) and pd.notna(m.opp_id):
                found.append(serve_stats(m, pid))
    found = [f for f in found if f]
    st.caption(f"Statystyki serwisu znalezione dla {len(found)} z {len(df.head(n))} meczów.")
    if not found:
        st.info("N/A: brak statystyk serwisu dla tych meczów.")
        st.stop()
    sv = pd.DataFrame(found)
    total = sv[["serve", "in", "won1", "won"]].sum()
    share = lambda a, b: f"{100 * a / b:.1f}%" if b else "N/A"
    values = {"Asy na mecz": f"{sv['Asy'].mean():.1f}", "Podwójne na mecz": f"{sv['Podwójne błędy'].mean():.1f}",
              "1. serwis w korcie": share(total["in"], total.serve),
              "Punkty po 1. serwisie": share(total.won1, total["in"]),
              "Punkty po 2. serwisie": share(total.won - total.won1, total.serve - total["in"])}
    for col, (label, value) in zip(st.columns(5), values.items()):
        col.metric(label, value)
    for what in ["Asy", "Podwójne błędy"]:
        line = st.slider(f"Linia: {what.lower()}", 0.5, 20.5, 4.5 if what == "Asy" else 3.5, 1.0)
        st.metric(f"{what} over {line}", pct(sv[what] > line))
        st.plotly_chart(px.bar(sv.iloc[::-1], y=what, hover_data=["Rywalka", "Turniej"]), width="stretch")
    st.dataframe(sv.drop(columns=["serve", "in", "won1", "won"]), hide_index=True, width="stretch")
elif view == "H2H":
    rivals = career.dropna(subset=["opp_id"]).drop_duplicates("opp_id").sort_values("opponent")
    names = dict(zip(rivals.opp_id, rivals.opponent))
    other = st.selectbox("Rywalka (tylko te, z którymi grała)", list(names), format_func=names.get)
    h2h = career[career.opp_id == other]  # cała kariera, bez filtrów
    st.caption("H2H obejmuje całą karierę i wszystkie nawierzchnie.")
    stats(h2h)
    table(h2h)
elif view == "Nawierzchnie":
    base = career if season == "Wszystkie" else career[career.year == season]
    for s in SURFACES:
        st.subheader(s)
        part = base[base.surface == s]
        if len(part):
            stats(part)
        else:
            st.write("0-0, brak meczów.")
else:
    events = sorted(set(career.event) | {"Australian Open", "Roland Garros", "Wimbledon", "Us Open"})
    event = st.selectbox("Turniej", events)
    h = career[career.event == event]  # wszystkie sezony
    if h.empty:
        st.info("0-0, brak wcześniejszych występów.")
    else:
        title = ((h["round"] == "F") & h.won).any()
        order = ["R128", "R64", "R32", "R16", "QF", "SF", "F"]
        reached = [r for r in order if r in set(h[h.main]["round"])]
        st.metric("Najlepszy wynik", "Tytuł" if title else (reached[-1] if reached else "Kwalifikacje / grupa"))
        st.metric("Występy", h.year.nunique())
        stats(h)
        by_year = h.groupby("year").won.agg(Wygrane="sum", Mecze="count")
        by_year["Porażki"] = by_year.Mecze - by_year.Wygrane
        st.plotly_chart(px.bar(by_year.reset_index(), x="year", y=["Wygrane", "Porażki"]), width="stretch")
        table(h)

st.caption("Dane: wtatennis.com (nieoficjalne użycie API). Krecze i niedokończone mecze nie liczą się "
           "do statystyk gemów i setów. Statystyki nie gwarantują wygranej.")
