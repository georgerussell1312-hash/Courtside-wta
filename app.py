"""Courtside WTA: a women's tennis statistics dashboard."""
import html
import io
from urllib.parse import quote

import pandas as pd
import plotly.express as px
import requests
import streamlit as st

# Jeff Sackmann's own repository went offline in 2026, so this reads an archive copy (CC BY-NC-SA 4.0).
BASE = "https://raw.githubusercontent.com/Aneeshers/tennis-sackmann-archive/main/wta"
HEADERS = {"User-Agent": "CourtsideWTA/1.0 (educational Streamlit app)"}
LAST_SEASON, FIRST_SEASON = 2026, 2007
COLORS = {"Hard": "#3B8BD4", "Clay": "#D2693C", "Grass": "#4C9F5A"}
ROUNDS = {r: i for i, r in enumerate(["Q1", "Q2", "Q3", "Q4", "ER", "RR", "R128", "R64", "R32", "R16", "QF", "SF", "BR", "F"])}
STATS = ["ace", "df", "svpt", "1stIn", "1stWon", "2ndWon", "SvGms", "bpSaved", "bpFaced"]
WIKI_EVENTS = {"Brisbane": "Brisbane International", "Australian Open": "Australian Open",
               "Indian Wells": "Indian Wells Open", "Roland Garros": "French Open",
               "Wimbledon": "Wimbledon Championships", "Us Open": "US Open (tennis)",
               "US Open": "US Open (tennis)", "Miami": "Miami Open (tennis)", "Madrid": "Madrid Open (tennis)",
               "Rome": "Italian Open (tennis)"}

st.set_page_config(page_title="Courtside WTA", page_icon="🎾", layout="wide")
st.markdown("""<style>
@import url('https://fonts.googleapis.com/css2?family=Barlow:wght@400;600&family=Barlow+Condensed:wght@700&display=swap');
html,body,.stApp{font-family:'Barlow',sans-serif} h1,h2,h3{font-family:'Barlow Condensed',sans-serif!important}
.hero{border:2px solid #F2F6F8;background:#1D5C87;padding:6px}
.hero>div{border:2px solid #F2F6F8;display:flex;gap:18px;align-items:center;padding:14px;flex-wrap:wrap}
.hero img{width:110px;height:130px;object-fit:cover;object-position:top}
.hero h1{margin:0;padding:0;font-size:2.6rem}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:8px;margin:12px 0}
.card{background:#17324A;border-bottom:3px solid #D7E84A;padding:10px}
.card b{display:block;font:700 1.9rem 'Barlow Condensed',sans-serif}
</style>""", unsafe_allow_html=True)


@st.cache_data(ttl=21600, show_spinner=False)
def read_csv(name):
    """Download one CSV. Errors are raised, so failed downloads are never cached."""
    r = requests.get(f"{BASE}/{name}", headers=HEADERS, timeout=30)
    r.raise_for_status()
    return pd.read_csv(io.BytesIO(r.content), low_memory=False)


def prepare(df):
    for col in ["tourney_id", "tourney_name", "surface", "tourney_date", "round", "score", "winner_id",
                "loser_id", "winner_name", "loser_name", "winner_ioc", "loser_ioc", "winner_rank", "loser_rank"]:
        if col not in df:
            df[col] = None
    for col in [f"{p}_{s}" for p in "wl" for s in STATS]:
        df[col] = pd.to_numeric(df[col], errors="coerce") if col in df else float("nan")
    df["date"] = pd.to_datetime(df["tourney_date"].astype("Int64").astype(str), format="%Y%m%d", errors="coerce")
    df["tourney_name"] = df["tourney_name"].fillna("Unknown").str.strip()
    df.loc[df["tourney_name"].str.lower() == "us open", "tourney_name"] = "US Open"
    return df


@st.cache_data(ttl=21600, show_spinner="Loading match data…")
def load_season(year):
    return prepare(read_csv(f"wta_matches_{year}.csv"))


def player_view(df, pid):
    """One row per match, seen from the chosen player's side."""
    parts = []
    for me, other, p, won in [("winner", "loser", "w", True), ("loser", "winner", "l", False)]:
        x = df[df[f"{me}_id"] == pid]
        out = x[["date", "tourney_id", "tourney_name", "surface", "round", "score"]].copy()
        out["opponent"], out["rank"], out["won"] = x[f"{other}_name"], x[f"{me}_rank"], won
        out["ioc"] = x[f"{me}_ioc"]
        for s in STATS:
            out[s] = x[f"{p}_{s}"]
        parts.append(out)
    out = pd.concat(parts, ignore_index=True)
    out = out[~out["score"].fillna("").str.upper().str.contains("W/O|WALKOVER")]  # not played
    out["order"] = out["round"].map(ROUNDS).fillna(-1)
    return out.sort_values(["date", "order"], ascending=False).reset_index(drop=True)


def ratio(m, top, bottom):
    """Weighted percentage using only matches where every needed number exists."""
    x = m.dropna(subset=top + bottom)
    den = sum(x[c].sum() * sign for c, sign in zip(bottom, [1, -1]))
    return f"{100 * sum(x[c].sum() for c in top) / den:.1f}%" if den > 0 else "N/A"


def summary(m):
    n, w = len(m), int(m["won"].sum())
    return {"Record": f"{w}-{n - w}", "Win %": f"{100 * w / n:.1f}%" if n else "N/A", "Matches": n}


def serve(m):
    def total(c):
        return int(m[c].sum()) if m[c].notna().any() else "N/A"

    def avg(c):
        return f"{m[c].mean():.1f}" if m[c].notna().any() else "N/A"

    x = m.dropna(subset=["SvGms", "bpFaced", "bpSaved"])
    games = x["SvGms"].sum()
    held = f"{100 * (games - (x.bpFaced - x.bpSaved).sum()) / games:.1f}%" if games > 0 else "N/A"
    second = m.dropna(subset=["2ndWon", "svpt", "1stIn"])
    pts = (second.svpt - second["1stIn"]).sum()
    return {"Aces": total("ace"), "Aces per match": avg("ace"), "Double faults": total("df"),
            "Double faults per match": avg("df"), "1st serve in": ratio(m, ["1stIn"], ["svpt"]),
            "1st serve points won": ratio(m, ["1stWon"], ["1stIn"]),
            "2nd serve points won": f"{100 * second['2ndWon'].sum() / pts:.1f}%" if pts > 0 else "N/A",
            "Service games won": held}


def cards(d):
    st.markdown('<div class="grid">' + "".join(
        f'<div class="card"><b>{v}</b>{k}</div>' for k, v in d.items()) + "</div>", unsafe_allow_html=True)


def table(m):
    if m.empty:
        st.info("No matches to show.")
        return
    t = m.assign(Result=m.won.map({True: "W", False: "L"}), Week=m.date.dt.strftime("%d %b %Y"))
    t = t.rename(columns={"tourney_name": "Tournament", "opponent": "Opponent", "round": "Round",
                          "surface": "Surface", "score": "Score (winner first)"})
    st.dataframe(t[["Week", "Tournament", "Opponent", "Round", "Surface", "Result", "Score (winner first)"]].fillna("N/A"),
                 hide_index=True, width="stretch")


def chart(fig):
    fig.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                      margin=dict(l=10, r=10, t=45, b=10), height=330)
    st.plotly_chart(fig, width="stretch", theme=None, config={"displayModeBar": False})


@st.cache_data(ttl=86400, show_spinner=False)
def wiki_json(title):
    r = requests.get("https://en.wikipedia.org/api/rest_v1/page/summary/" + quote(title.replace(" ", "_"), safe=""),
                     headers=HEADERS, timeout=8)
    r.raise_for_status()
    return r.json()


def wiki_image(title):
    """Image from a tennis-related Wikipedia page, or None."""
    for t in (title, f"{title} (tennis)"):
        try:
            d = wiki_json(t)
            if "tennis" in f"{d.get('description', '')} {d.get('extract', '')}".lower():
                return d.get("thumbnail", {}).get("source")
        except (requests.RequestException, ValueError):
            pass
    return None


def current_rank(pid):
    try:
        r = read_csv("wta_rankings_current.csv")
        r = r[r.ranking_date == r.ranking_date.max()]
        hit = r[r.player == pid]
        if hit.empty:
            return "N/A"
        return f"#{int(hit['rank'].iloc[0])} (as of {pd.to_datetime(str(int(r.ranking_date.max()))):%d %b %Y})"
    except Exception:
        return "N/A"


# ---------- Sidebar ----------
st.sidebar.title("🎾 Courtside WTA")
season = st.sidebar.selectbox("Season", range(LAST_SEASON, FIRST_SEASON - 1, -1))
try:
    data = load_season(season)
except Exception as e:
    st.error(f"Could not load the {season} season. Check your connection, then reload the page. Details: {e}")
    st.stop()

people = pd.concat([data[["winner_id", "winner_name"]].set_axis(["id", "name"], axis=1),
                    data[["loser_id", "loser_name"]].set_axis(["id", "name"], axis=1)]).dropna().drop_duplicates("id")
if people.empty:
    st.warning("This season has no player data.")
    st.stop()
names = dict(zip(people["id"], people["name"]))
ids = sorted(names, key=names.get)
# Keep the chosen player when the season changes.
previous = st.session_state.get("pid")
pid = st.sidebar.selectbox("Player (type to search)", ids, format_func=names.get,
                           index=ids.index(previous) if previous in ids else 0)
st.session_state["pid"] = pid
page = st.sidebar.radio("View", ["Overview", "Recent form", "Serve", "Surfaces", "Tournament history"])

matches = player_view(data, pid)
name = names[pid]

# ---------- Profile ----------
photo = wiki_image(name)
img = f'<img src="{html.escape(photo)}" alt="{html.escape(name)}">' if photo else ""
ioc = matches.ioc.dropna()
ranks = matches["rank"].dropna()
rank_then = f"#{int(ranks.iloc[0])}" if len(ranks) else "N/A"
st.markdown(f'<div class="hero"><div>{img}<span><h1>{html.escape(name)}</h1>'
            f'Nationality: {html.escape(str(ioc.iloc[0])) if len(ioc) else "N/A"}<br>'
            f'Latest ranking: {current_rank(pid)}<br>Rank at last {season} match: {rank_then}</span></div></div>',
            unsafe_allow_html=True)

if page == "Overview":
    st.header(f"{season} season")
    cards({**summary(matches), "Tournaments": matches.tourney_id.nunique()})
    if len(matches):
        trend = matches.iloc[::-1].reset_index(drop=True)
        trend["Wins minus losses"] = trend.won.map({True: 1, False: -1}).cumsum()
        chart(px.line(trend, y="Wins minus losses", hover_data=["tourney_name", "opponent"],
                      title="Season momentum", labels={"index": "Match"}, color_discrete_sequence=["#D7E84A"]))
    table(matches)

elif page == "Recent form":
    st.header("Recent form")
    n = st.radio("Last matches", [5, 10, 15, 20], format_func=lambda v: f"L{v}", horizontal=True)
    recent = matches.head(n)
    st.caption(f"Showing {len(recent)} matches from {season}.")
    s = serve(recent)
    cards({**summary(recent), **{k: s[k] for k in ["Aces per match", "Double faults per match", "1st serve in"]}})
    if len(recent):
        r = recent.iloc[::-1].reset_index(drop=True)
        r["Match"] = r.index + 1
        chart(px.bar(r, x="Match", y=["ace", "df"], barmode="group", title="Aces and double faults",
                     hover_data=["opponent"], color_discrete_sequence=["#D7E84A", "#D2693C"]))
    table(recent)

elif page == "Serve":
    st.header(f"{season} serve")
    cards(serve(matches))
    st.caption(f"Serve data exists for {matches.svpt.notna().sum()} of {len(matches)} matches.")
    pct = {k: float(v[:-1]) for k, v in serve(matches).items() if str(v).endswith("%")}
    if pct:
        chart(px.bar(x=list(pct.values()), y=list(pct), orientation="h", range_x=[0, 100],
                     labels={"x": "%", "y": ""}, color_discrete_sequence=["#3B8BD4"]))

elif page == "Surfaces":
    st.header(f"{season} by surface")
    rows = []
    for surface in COLORS:
        m = matches[matches.surface == surface]
        s = serve(m)
        rows.append({"Surface": surface, **summary(m), "Aces": s["Aces"], "Double faults": s["Double faults"]})
    res = pd.DataFrame(rows).astype(str)
    st.dataframe(res, hide_index=True, width="stretch")
    res["pct"] = pd.to_numeric(res["Win %"].str.rstrip("%"), errors="coerce")
    chart(px.bar(res, x="Surface", y="pct", color="Surface", color_discrete_map=COLORS, range_y=[0, 100],
                 labels={"pct": "Win %"}, title="Win percentage"))

else:
    st.header("Tournament history")
    start = st.select_slider("Search from season", range(FIRST_SEASON, LAST_SEASON + 1), value=2018)
    frames, failed = [], []
    for year in range(start, LAST_SEASON + 1):
        try:
            frames.append(load_season(year))
        except Exception:
            failed.append(str(year))
    if failed:
        st.warning("History is incomplete. These seasons did not load: " + ", ".join(failed))
    if not frames:
        st.stop()
    every = pd.concat(frames, ignore_index=True)
    events = sorted(every.tourney_name.unique())
    event = st.selectbox("Tournament", events, index=events.index("Australian Open") if "Australian Open" in events else 0)
    logo = wiki_image(WIKI_EVENTS.get(event, event))
    if logo:
        st.image(logo, width=130)
    h = player_view(every[every.tourney_name == event], pid)
    h["year"] = h.date.dt.year.astype("Int64")
    # A title means winning the final of the event.
    best = "N/A"
    if len(h):
        top = h.loc[h.order.idxmax()]
        best = "Champion" if ((h["round"] == "F") & h.won).any() else str(top["round"])
    cards({"Appearances": h.tourney_id.nunique(), **summary(h), "Best result": best})
    if h.empty:
        st.info(f"{name} has no previous appearances at {event} since {start}. Record: 0-0.")
    else:
        rows = []
        for year, g in h.groupby("year"):
            final = g.loc[g.order.idxmax()]
            result = "Champion" if final["round"] == "F" and final.won else final["round"]
            rows.append({"Year": str(year), "Wins": int(g.won.sum()), "Losses": int((~g.won).sum()), "Reached": result})
        by_year = pd.DataFrame(rows)
        chart(px.bar(by_year, x="Year", y=["Wins", "Losses"], title="Results by year",
                     color_discrete_sequence=["#D7E84A", "#D2693C"]))
        st.dataframe(by_year, hide_index=True, width="stretch")
        table(h)

st.caption(f"Latest tournament week in the {season} file: "
           f"{data.date.max():%d %b %Y}. Match data: Jeff Sackmann / Tennis Abstract, "
           "CC BY-NC-SA 4.0, non-commercial use. Images: Wikipedia.")
