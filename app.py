import os, time, threading, requests
from flask import Flask, jsonify

# ---- Réglages (à ajuster) ----
MIN_LIQ = 5000       # liquidité minimale en $
MIN_AGE_MIN = 5      # âge minimal du token en minutes
MAX_TOP10 = 25       # % max détenu par les 10 plus gros holders (hors pools)
MIN_SCORE = 55       # score minimal pour afficher un token
DEX = "https://api.dexscreener.com"
RC = "https://api.rugcheck.xyz/v1/tokens"

app = Flask(__name__)
FOUND, SEEN = [], set()


def get(url):
    return requests.get(url, timeout=10).json()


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
    return list(dict.fromkeys(out))


def rug_data(mint):
    """Holders, top10, insiders, LP verrouillé. None = token rejeté."""
    r = get(f"{RC}/{mint}/report")
    if r.get("rugged") or any(x.get("level") == "danger" for x in (r.get("risks") or [])):
        return None
    pools, lp = set(), 0
    for m in r.get("markets") or []:
        pools |= {m.get("pubkey"), m.get("liquidityA"), m.get("liquidityB")}
        lp = max(lp, (m.get("lp") or {}).get("lpLockedPct") or 0)
    holders = r.get("topHolders") or []
    top = [h for h in holders if h.get("address") not in pools and h.get("owner") not in pools][:10]
    return {
        "holders": r.get("totalHolders"),
        "top10": sum(h.get("pct", 0) for h in top) if top else None,
        "insiders": sum(h.get("pct", 0) for h in holders if h.get("insider")) if holders else None,
        "lp": lp,
    }


def copies(symbol, mint):
    """Nombre d'autres tokens Solana avec le même symbole (copies)."""
    try:
        ps = get(f"{DEX}/latest/dex/search?q={symbol}").get("pairs") or []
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
        return None
    p = max(pairs, key=lambda x: (x.get("liquidity") or {}).get("usd", 0))
    liq = (p.get("liquidity") or {}).get("usd", 0)
    vol = (p.get("volume") or {}).get("h1", 0)
    mc = p.get("marketCap") or p.get("fdv") or 0
    tx = (p.get("txns") or {}).get("h1", {})
    buys, sells = tx.get("buys", 0), tx.get("sells", 0)
    created = p.get("pairCreatedAt")
    age = (time.time() * 1000 - created) / 60000 if created else None
    if liq < MIN_LIQ or mc <= 0 or (age is not None and age < MIN_AGE_MIN):
        return None

    rug = rug_data(mint)
    if rug is None:
        return None
    h, t10, ins = rug["holders"], rug["top10"], rug["insiders"]
    if t10 is not None and t10 > MAX_TOP10:
        return None

    info = p.get("info") or {}
    soc = {s.get("type"): safe_url(s.get("url")) for s in (info.get("socials") or [])}
    web = safe_url(((info.get("websites") or [{}])[0]).get("url"))
    sym = p["baseToken"].get("symbol") or "?"
    n = copies(sym, mint)

    ratio = buys / (buys + sells) if buys + sells else 0.5
    score = min(25, (h or 0) / 20)                                   # plus de holders = plus de confiance
    score += 8 if t10 is None else (20 if t10 <= 15 else 12)         # top 10 holders
    score += 7 if ins is None else (15 if ins <= 5 else 8 if ins <= 15 else 3 if ins <= 25 else 0)
    score += 10 if rug["lp"] >= 90 else 0                            # LP brûlé / verrouillé
    score += min(10, vol / mc * 10)                                  # volume vs market cap
    score += max(0, min(10, (ratio - 0.5) * 40))                     # achats vs ventes
    score += (5 if soc.get("twitter") else 0) + (3 if soc.get("telegram") else 0) + (2 if web else 0)
    if n >= 10:
        score -= 10                                                  # beaucoup de copies
    return {
        "mint": mint, "name": p["baseToken"].get("name"), "symbol": sym,
        "score": max(0, round(score)), "mcap": mc, "liq": liq, "vol": vol,
        "buys": buys, "sells": sells, "age": round(age) if age is not None else None,
        "holders": h, "top10": t10, "insiders": ins, "lp": rug["lp"], "copies": n,
        "twitter": soc.get("twitter"), "telegram": soc.get("telegram"), "web": web,
        "axiom": f"https://axiom.trade/meme/{p['pairAddress']}",
        "t": int(time.time()),
    }


def scanner():
    while True:
        for m in new_solana_mints():
            if m in SEEN:
                continue
            SEEN.add(m)
            try:
                t = analyse(m)
            except Exception as e:
                print("analyse error:", e)
                continue
            if t and t["score"] >= MIN_SCORE:
                FOUND.insert(0, t)
                del FOUND[200:]
            time.sleep(1.5)
        time.sleep(30)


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
</style></head><body><h1>Tokens repérés</h1><div id="l">Analyse en cours...</div>
<script>
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const f=n=>n>=1e6?(n/1e6).toFixed(1)+"M":n>=1e3?(n/1e3).toFixed(1)+"k":Math.round(n);
const p=v=>v==null?"?":v.toFixed(1)+"%";
const link=(u,t)=>u?`<a class="g" href="${esc(u)}" target="_blank" rel="noopener">${t}</a>`:"";
async function load(){
 const d=await (await fetch("/api/tokens")).json();
 document.getElementById("l").innerHTML=d.length?d.map(t=>`<div class="c">
 <div class="r"><b>${esc(t.symbol)} <small>${esc(t.name)}</small></b><span class="s">${t.score}</span></div>
 <div class="m">MC $${f(t.mcap)} · Liq $${f(t.liq)} · Vol 1h $${f(t.vol)} · Âge ${t.age==null?"?":t.age+" min"}</div>
 <div class="m">Top10 ${p(t.top10)} · Insiders ${p(t.insiders)} · Holders ${t.holders==null?"?":t.holders} · LP ${Math.round(t.lp)}% · Copies ${t.copies}</div>
 <div class="m">${t.buys} achats / ${t.sells} ventes · ${esc(t.mint)}</div>
 <button data-m="${esc(t.mint)}">Copier</button>
 <a href="${esc(t.axiom)}" target="_blank" rel="noopener">Axiom</a>
 ${link("https://app.bubblemaps.io/sol/token/"+t.mint,"Bubblemap")}
 ${link("https://rugcheck.xyz/tokens/"+t.mint,"RugCheck")}
 ${link(t.twitter,"X")}${link(t.telegram,"Telegram")}${link(t.web,"Site")}</div>`).join(""):"Aucun token pour l'instant...";
}
document.addEventListener("click",e=>{const m=e.target.dataset&&e.target.dataset.m;if(m)navigator.clipboard.writeText(m);});
load();setInterval(load,15000);
</script></body></html>"""


@app.route("/")
def home():
    return PAGE


if __name__ == "__main__":
    threading.Thread(target=scanner, daemon=True).start()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
