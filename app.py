 import os, json, time, threading, requests
from collections import Counter
from flask import Flask, jsonify

# ---- Réglages (à ajuster) ----
MIN_LIQ = 5000       # liquidité minimale en $
MIN_AGE_MIN = 3      # âge minimal du token en minutes
MAX_TOP10 = 25       # % max détenu par les 10 plus gros holders (hors pools)
MIN_SCORE = 55       # score minimal pour afficher un token
MIN_LIQ_PRE = 2000    # liquidité minimale pour un token pas encore migré (courbe Pump.fun)
MAX_H1_UP = 300      # rejet si le prix a pris plus de +300 % en 1h (déjà parti)
MAX_H1_DOWN = -50    # rejet si le prix a perdu plus de 50 % en 1h (chute)
MAX_VOL_RATIO = 4    # rejet si volume 1h > 4x le market cap (faux volume probable)
RECHECK_MIN = 5      # minutes avant de revérifier que les holders augmentent
MIN_GROWTH_PCT_MIN = 1   # croissance minimale des holders : 1 % par minute écoulée
MAX_PAR_TOUR = 12     # nouveaux tokens analysés par tour (puis retour aux revérifications)
DATA_FILE = os.environ.get("DATA_FILE", "data.json")
DEX = "https://api.dexscreener.com"
RC = "https://api.rugcheck.xyz/v1/tokens"
GECKO = "https://api.geckoterminal.com/api/v2/networks/solana"

app = Flask(__name__)
STATS, LAST_ERR = Counter(), [""]   # diagnostic : pourquoi les tokens sont rejetés
RETRY = {}   # nombre de nouvelles tentatives par token
FOUND, SEEN, WAIT, CAND = [], set(), {}, {}   # WAIT : token vu -> heure ; CAND : candidats à revérifier


def no(reason):
    STATS[reason] += 1
    return None


def get(url, tries=3):
    """Appel API avec nouvelles tentatives (limite de requêtes 429, erreur réseau, réponse vide)."""
    err = "?"
    for i in range(tries):
        try:
            r = requests.get(url, timeout=10, headers={"accept": "application/json"})
            if r.status_code == 200:
                return r.json()
            err = f"HTTP {r.status_code}"
            if r.status_code in (400, 404):      # inutile de réessayer tout de suite
                break
        except Exception as e:
            err = str(e)
        if i < tries - 1:
            time.sleep(2 * (i + 1))
    raise Exception(f"{url.split('/')[2]} {err}")


def safe_url(u):
    return u if isinstance(u, str) and u.startswith(("https://", "http://")) else None


def new_solana_mints():
    out = []
    for path in ("/token-profiles/latest/v1", "/token-boosts/latest/v1"):
        try:
            for t in get(DEX + path):
                if t.get("chainId") == "solana":
                    out.append(t["tokenAddress"])
        except Exception as e:
            print("source error:", e)
    for kind in ("new_pools", "trending_pools", "dexes/pump-fun/pools"):   # GeckoTerminal : toutes les nouvelles pools
        try:
            for x in get(f"{GECKO}/{kind}").get("data", []):
                tid = (((x.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id", "")
                if tid.startswith("solana_"):
                    out.append(tid[len("solana_"):])
        except Exception as e:
            print("gecko error:", e)
    return list(dict.fromkeys(out))


def rug_data(mint, pre=False):
    """Holders, top10, insiders, LP verrouillé. None = token rejeté."""
    r = get(f"{RC}/{mint}/report")
    if r.get("rugged") or any(x.get("level") == "danger" for x in (r.get("risks") or [])):
        return None
    pools, lp = set(), 0
    for m in r.get("markets") or []:
        pools |= {m.get("pubkey"), m.get("liquidityA"), m.get("liquidityB")}
        lp = max(lp, (m.get("lp") or {}).get("lpLockedPct") or 0)
    holders = r.get("topHolders") or []
    top = [h for h in holders if h.get("address") not in pools and h.get("owner") not in pools]
    if pre and top and top[0].get("pct", 0) >= 50:   # la courbe de bonding détient l'essentiel du supply
        top = top[1:]
    top = top[:10]
    return {
        "holders": r.get("totalHolders"),
        "top10": sum(h.get("pct", 0) for h in top) if top else None,
        "insiders": sum(h.get("pct", 0) for h in holders if h.get("insider")) if holders else None,
        "lp": lp,
    }


def copies(symbol, mint):
    """Nombre d'autres tokens Solana avec le même symbole (copies)."""
    try:
        ps = get(f"{DEX}/latest/dex/search?q={symbol}", 1).get("pairs") or []
    except Exception:
        return 0
    return len({p["baseToken"]["address"] for p in ps
                if p.get("chainId") == "solana"
                and (p["baseToken"].get("symbol") or "").lower() == symbol.lower()
                and p["baseToken"]["address"] != mint})


def analyse(mint):
    r = get(f"{DEX}/latest/dex/tokens/{mint}")
    pairs = [p for p in (r.get("pairs") or []) if p.get("chainId") == "solana"]
    if not pairs:
        return no("sans paire")
    p = max(pairs, key=lambda x: (x.get("liquidity") or {}).get("usd", 0))
    pre = (p.get("dexId") or "").lower() == "pumpfun"      # pas encore migré
    liq = (p.get("liquidity") or {}).get("usd", 0)
    vol = (p.get("volume") or {}).get("h1", 0)
    mc = p.get("marketCap") or p.get("fdv") or 0
    tx = (p.get("txns") or {}).get("h1", {})
    buys, sells = tx.get("buys", 0), tx.get("sells", 0)
    created = p.get("pairCreatedAt")
    age = (time.time() * 1000 - created) / 60000 if created else None
    if liq < (MIN_LIQ_PRE if pre else MIN_LIQ) or mc <= 0:
        return no("liquidité")
    if age is not None and age < MIN_AGE_MIN:        # trop récent : à revoir quand il aura l'âge
        return {"young": (MIN_AGE_MIN - age) * 60 + 5}
    h1 = (p.get("priceChange") or {}).get("h1")
    if h1 is not None and (h1 > MAX_H1_UP or h1 < MAX_H1_DOWN):   # déjà parti ou en chute
        return no("pump/chute")
    if vol / mc > MAX_VOL_RATIO:                                    # faux volume probable
        return no("faux volume")

    rug = rug_data(mint, pre)
    if rug is None:
        return no("RugCheck danger")
    h, t10, ins = rug["holders"], rug["top10"], rug["insiders"]
    if t10 is not None and t10 > MAX_TOP10:
        return no("top10 trop haut")

    info = p.get("info") or {}
    soc = {s.get("type"): safe_url(s.get("url")) for s in (info.get("socials") or [])}
    web = safe_url(((info.get("websites") or [{}])[0]).get("url"))
    sym = p["baseToken"].get("symbol") or "?"
    n = copies(sym, mint)

    ratio = buys / (buys + sells) if buys + sells else 0.5
    score = min(25, (h or 0) / 20)                                   # plus de holders = plus de confiance
    score += 8 if t10 is None else (20 if t10 <= 15 else 12)         # top 10 holders
    score += 7 if ins is None else (15 if ins <= 5 else 8 if ins <= 15 else 3 if ins <= 25 else 0)
    score += 10 if (rug["lp"] >= 90 or pre) else 0                            # LP brûlé / verrouillé
    score += min(10, vol / mc * 10)                                  # volume vs market cap
    score += max(0, min(10, (ratio - 0.5) * 40))                     # achats vs ventes
    score += (5 if soc.get("twitter") else 0) + (3 if soc.get("telegram") else 0) + (2 if web else 0)
    if h and (buys + sells) / h > 15:
        score -= 10   # peu de holders pour beaucoup de transactions
    if n >= 10:
        score -= 10                                                  # beaucoup de copies
    return {
        "mint": mint, "name": p["baseToken"].get("name"), "symbol": sym,
        "score": max(0, round(score)), "mcap": mc, "liq": liq, "vol": vol,
        "buys": buys, "sells": sells, "age": round(age) if age is not None else None,
        "pre": pre, "holders": h, "h1": h1, "top10": t10, "insiders": ins, "lp": rug["lp"], "copies": n,
        "twitter": soc.get("twitter"), "telegram": soc.get("telegram"), "web": web,
        "axiom": f"https://axiom.trade/meme/{p['pairAddress']}",
        "t": int(time.time()),
    }


def save():
    try:
        with open(DATA_FILE, "w") as f:
            json.dump({"found": FOUND, "seen": list(SEEN)[-5000:]}, f)
    except Exception as e:
        print("save error:", e)


def load():
    try:
        with open(DATA_FILE) as f:
            d = json.load(f)
        FOUND.extend(d.get("found", []))
        SEEN.update(d.get("seen", []))
    except Exception:
        pass


def safe(fn, *a):
    try:
        return fn(*a)
    except Exception as e:
        print(fn.__name__, "error:", e)
        STATS["erreur API"] += 1
        LAST_ERR[0] = f"{fn.__name__}: {e}"


def try_analyse(m):
    try:
        return analyse(m)
    except Exception as e:
        print("analyse error:", e)
        STATS["erreur API"] += 1
        LAST_ERR[0] = f"analyse: {e}"
        return {"err": True}


def mc_now(mint):
    ps = [p for p in (get(f"{DEX}/latest/dex/tokens/{mint}").get("pairs") or []) if p.get("chainId") == "solana"]
    if not ps:
        return 0
    p = max(ps, key=lambda x: (x.get("liquidity") or {}).get("usd", 0))
    return p.get("marketCap") or p.get("fdv") or 0


def track():
    """Relève le market cap 1h et 6h après chaque call."""
    changed = False
    for t in FOUND:
        for key, mins in (("mc_1h", 60), ("mc_6h", 360)):
            if key not in t and t.get("call") and time.time() - t["call"] >= mins * 60:
                v = safe(mc_now, t["mint"])
                if v is not None:
                    t[key], changed = v, True
                time.sleep(1)
    if changed:
        save()


def refresh():
    """Met à jour le market cap actuel de chaque token appelé (30 tokens par requête)."""
    mints = [t["mint"] for t in FOUND if t.get("mc_call")]
    for i in range(0, len(mints), 30):
        chunk = mints[i:i + 30]
        data = safe(get, f"{DEX}/tokens/v1/solana/{','.join(chunk)}")
        if not isinstance(data, list):
            continue
        best = {}
        for p in data:
            a = (p.get("baseToken") or {}).get("address")
            liq = lambda x: (x.get("liquidity") or {}).get("usd", 0)
            if a and (a not in best or liq(p) > liq(best[a])):
                best[a] = p
        for t in FOUND:
            p = best.get(t["mint"])
            if p and t["mint"] in chunk:
                mc = p.get("marketCap") or p.get("fdv") or 0
                t["mc_now"] = mc
                t["mc_max"] = max(t.get("mc_max", t["mc_call"]), mc)
        time.sleep(1)


def step():
    for m in new_solana_mints():
        if m not in SEEN and m not in WAIT and m not in CAND:
            WAIT[m] = 0                                  # à analyser tout de suite
    for m, c in list(CAND.items()):                   # 2e passage (prioritaire) : les holders augmentent-ils ?
        if time.time() - c["t"] < RECHECK_MIN * 60:
            continue
        del CAND[m]
        t = try_analyse(m)
        if t and "err" in t and c.get("n", 0) < 2:       # erreur réseau : on réessaie au prochain tour
            c["n"] = c.get("n", 0) + 1
            CAND[m] = c
            time.sleep(1.5)
            continue
        if t and ("young" in t or "err" in t):
            t = None
        h0, h1 = c["h0"], (t or {}).get("holders")
        mins = (time.time() - c["t"]) / 60
        if t and t["score"] >= MIN_SCORE and (h0 is None or h1 is None or h1 >= h0 * (1 + MIN_GROWTH_PCT_MIN * mins / 100)):
            t.update(call=int(time.time()), mc_call=t["mcap"], h0=h0)
            FOUND.insert(0, t)
            del FOUND[200:]
            save()
            STATS["appelés"] += 1
        else:
            STATS["écarté à la revérif"] += 1
        time.sleep(1.5)
    n = 0
    for m, at in list(WAIT.items()):
        if time.time() < at:                             # token trop récent : on attend son âge
            continue
        if n >= MAX_PAR_TOUR:                            # on revient régulièrement aux revérifications
            break
        n += 1
        t = try_analyse(m)
        if t and "err" in t and RETRY.get(m, 0) < 3:
            RETRY[m] = RETRY.get(m, 0) + 1
            WAIT[m] = time.time() + 60                   # erreur réseau ou limite : on réessaie dans 1 min
        elif t and "young" in t:
            WAIT[m] = time.time() + t["young"]
        else:
            del WAIT[m]
            SEEN.add(m)
            if t and "score" in t and t["score"] >= MIN_SCORE:
                CAND[m] = {"t": time.time(), "h0": t["holders"]}
                STATS["1er passage OK"] += 1
            elif t and "score" in t:
                STATS["score bas"] += 1
        time.sleep(1.5)
    track()
    refresh()


def scanner():
    load()
    while True:
        step()
        time.sleep(30)


@app.route("/api/debug")
def debug():
    return jsonify({"vus": len(SEEN), "en_attente": len(WAIT), "en_reverif": len(CAND),
                    "compteurs": dict(STATS), "derniere_erreur": LAST_ERR[0]})


@app.route("/api/stats")
def stats():
    out = {"calls": len(FOUND)}
    for key in ("mc_1h", "mc_6h"):
        m = sorted(t[key] / t["mc_call"] for t in FOUND if key in t and t.get("mc_call"))
        n = len(m)
        out[key] = {"n": n, "up": round(100 * sum(x >= 1 for x in m) / n) if n else None,
                    "x2": round(100 * sum(x >= 2 for x in m) / n) if n else None,
                    "median": round(m[n // 2], 2) if n else None}
    return jsonify(out)


@app.route("/api/tokens")
def tokens():
    return jsonify(FOUND)


PAGE = r"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Token Scanner</title><style>
body{margin:0;background:#0d1117;color:#e6edf3;font-family:system-ui,sans-serif;padding:12px}
h1{font-size:20px;margin:4px 0 12px}
.c{background:#161b22;border:1px solid #30363d;border-radius:12px;padding:12px;margin-bottom:10px}
.r{display:flex;justify-content:space-between;align-items:center}
.s{background:#238636;border-radius:8px;padding:2px 10px;font-weight:700}
.m{color:#8b949e;font-size:13px;margin:6px 0;word-break:break-all}
a,button{display:inline-block;background:#1f6feb;color:#fff;border:0;border-radius:8px;padding:8px 12px;
text-decoration:none;font-size:14px;margin:0 6px 6px 0}
a.g{background:#30363d}
.b{display:flex;flex-wrap:wrap;align-items:center}
.pnl{margin-left:auto;font-size:20px;font-weight:700;padding:0 4px 6px 8px}.up{color:#3fb950}.dn{color:#f85149}
</style></head><body><h1>Tokens repérés</h1><div class="b"><button data-f="all">Tous</button><button data-f="pre">Pré-migration</button><button data-f="mig">Migrés</button></div>
<div id="st" class="c m">Résultats : en attente...</div><div id="l">Analyse en cours...</div>
<script>
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const f=n=>n>=1e6?(n/1e6).toFixed(1)+"M":n>=1e3?(n/1e3).toFixed(1)+"k":Math.round(n);
const p=v=>v==null?"?":v.toFixed(1)+"%";
let flt="all";
const pc=(a,b)=>a!=null&&b?Math.round((a/b-1)*100):null;
const pnl=t=>{const v=pc(t.mc_now,t.mc_call);return v==null?"":`<span class="pnl ${v>=0?"up":"dn"}">${v>=0?"+":""}${v}%</span>`};
const x=(a,b)=>a!=null&&b?"x"+(a/b).toFixed(2):"...";
const link=(u,t)=>u?`<a class="g" href="${esc(u)}" target="_blank" rel="noopener">${t}</a>`:"";
async function load(){
 const d=await (await fetch("/api/tokens")).json();
 document.getElementById("l").innerHTML=d.filter(t=>flt=="all"||(flt=="pre"?t.pre:!t.pre)).map(t=>`<div class="c">
 <div class="r"><b>${esc(t.symbol)} <small>${esc(t.name)} · ${t.pre?"Pré-migration":"Migré"}</small></b><span class="s">${t.score}</span></div>
 <div class="m">MC $${f(t.mcap)} · Liq $${f(t.liq)} · Vol 1h $${f(t.vol)} · Âge ${t.age==null?"?":t.age+" min"}</div>
 <div class="m">Top10 ${p(t.top10)} · Insiders ${p(t.insiders)} · Holders ${t.holders==null?"?":t.holders}${t.h0&&t.holders?" ("+(t.holders>=t.h0?"+":"")+Math.round((t.holders/t.h0-1)*100)+"%)":""} · LP ${t.pre?"courbe":Math.round(t.lp)+"%"} · Copies ${t.copies} · Prix 1h ${t.h1==null?"?":t.h1+"%"}</div>
 <div class="m">Appelé à MC $${t.mc_call?f(t.mc_call):"?"} · Pic ${x(t.mc_max,t.mc_call)} · 1h ${x(t.mc_1h,t.mc_call)} · 6h ${x(t.mc_6h,t.mc_call)}</div>
 <div class="m">${t.buys} achats / ${t.sells} ventes · ${esc(t.mint)}</div>
 <div class="b"><button data-m="${esc(t.mint)}">Copier</button>
 <a href="${esc(t.axiom)}" target="_blank" rel="noopener">Axiom</a>
 ${link("https://app.bubblemaps.io/sol/token/"+t.mint,"Bubblemap")}
 ${link("https://rugcheck.xyz/tokens/"+t.mint,"RugCheck")}
 ${link(t.twitter,"X")}${link(t.telegram,"Telegram")}${link(t.web,"Site")}${pnl(t)}</div></div>`).join("")||"Aucun token pour l'instant...";
}
document.addEventListener("click",e=>{const m=e.target.dataset&&e.target.dataset.m;if(m)navigator.clipboard.writeText(m);const fl=e.target.dataset&&e.target.dataset.f;if(fl){flt=fl;load();}});
async function stats(){const d=await (await fetch("/api/stats")).json();const g=await (await fetch("/api/debug")).json();const l=(k,n)=>d[k].n?`${n} : ${d[k].n} tokens · ${d[k].up}% en hausse · ${d[k].x2}% ≥ x2 · médiane x${d[k].median}`:`${n} : pas encore de données`;document.getElementById("st").innerHTML=`${d.calls} calls<br>${l("mc_1h","1h")}<br>${l("mc_6h","6h")}<br><small>Diagnostic : ${g.vus} vus · ${g.en_attente} en attente · ${g.en_reverif} en revérif · ${Object.entries(g.compteurs).map(([k,v])=>esc(k)+" "+v).join(" · ")}${g.derniere_erreur?" · dernière erreur : "+esc(g.derniere_erreur):""}</small>`;}
load();stats();setInterval(load,15000);setInterval(stats,60000);
</script></body></html>"""


@app.route("/")
def home():
    return PAGE


if __name__ == "__main__":
    threading.Thread(target=scanner, daemon=True).start()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
