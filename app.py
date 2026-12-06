import os, time, threading, requests
from flask import Flask, jsonify

MIN_LIQ = 5000      # liquidité minimale en $
MIN_SCORE = 60      # score minimal pour afficher un token
DEX = "https://api.dexscreener.com"

app = Flask(__name__)
FOUND, SEEN = [], set()


def new_solana_mints():
    out = []
    for path in ("/token-profiles/latest/v1", "/token-boosts/latest/v1"):
        try:
            for t in requests.get(DEX + path, timeout=10).json():
                if t.get("chainId") == "solana":
                    out.append(t["tokenAddress"])
        except Exception as e:
            print("source error:", e)
    return list(dict.fromkeys(out))


def analyse(mint):
    r = requests.get(f"{DEX}/latest/dex/tokens/{mint}", timeout=10).json()
    pairs = [p for p in (r.get("pairs") or []) if p.get("chainId") == "solana"]
    if not pairs:
        return None
    p = max(pairs, key=lambda x: (x.get("liquidity") or {}).get("usd", 0))
    liq = (p.get("liquidity") or {}).get("usd", 0)
    vol = (p.get("volume") or {}).get("h1", 0)
    mc = p.get("marketCap") or p.get("fdv") or 0
    tx = (p.get("txns") or {}).get("h1", {})
    buys, sells = tx.get("buys", 0), tx.get("sells", 0)
    if liq < MIN_LIQ or mc <= 0:
        return None
    try:  # filtre anti-rug
        rc = requests.get(f"https://api.rugcheck.xyz/v1/tokens/{mint}/report/summary", timeout=10).json()
    except Exception:
        return None
    if any(x.get("level") == "danger" for x in (rc.get("risks") or [])):
        return None
    ratio = buys / (buys + sells) if buys + sells else 0.5
    score = 40
    score += min(20, liq / 2500)
    score += min(20, vol / mc * 100)
    score += max(0, min(20, (ratio - 0.5) * 80))
    return {
        "mint": mint,
        "name": p["baseToken"].get("name"),
        "symbol": p["baseToken"].get("symbol"),
        "score": round(score),
        "mcap": mc, "liq": liq, "vol": vol, "buys": buys, "sells": sells,
        "axiom": f"https://axiom.trade/meme/{p['pairAddress']}",
        "dex": p.get("url"),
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
            time.sleep(1)
        time.sleep(30)


@app.route("/api/tokens")
def tokens():
    return jsonify(FOUND)


PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Token Scanner</title><style>
body{margin:0;background:#0d1117;color:#e6edf3;font-family:system-ui,sans-serif;padding:12px}
h1{font-size:20px;margin:4px 0 12px}
.c{background:#161b22;border:1px solid #30363d;border-radius:12px;padding:12px;margin-bottom:10px}
.r{display:flex;justify-content:space-between;align-items:center}
.s{background:#238636;border-radius:8px;padding:2px 10px;font-weight:700}
.m{color:#8b949e;font-size:13px;margin:6px 0;word-break:break-all}
a,button{background:#1f6feb;color:#fff;border:0;border-radius:8px;padding:8px 12px;
text-decoration:none;font-size:14px;margin-right:6px}
</style></head><body><h1>Tokens repérés</h1><div id="l">Analyse en cours...</div>
<script>
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const f=n=>n>=1e6?(n/1e6).toFixed(1)+"M":n>=1e3?(n/1e3).toFixed(1)+"k":Math.round(n);
async function load(){
 const d=await (await fetch("/api/tokens")).json();
 document.getElementById("l").innerHTML=d.length?d.map(t=>`<div class="c">
 <div class="r"><b>${esc(t.symbol)||"?"} <small>${esc(t.name)}</small></b><span class="s">${t.score}</span></div>
 <div class="m">MC $${f(t.mcap)} · Liq $${f(t.liq)} · Vol 1h $${f(t.vol)} · ${t.buys} achats / ${t.sells} ventes</div>
 <div class="m">${esc(t.mint)}</div>
 <button data-m="${esc(t.mint)}">Copier</button>
 <a href="${esc(t.axiom)}" target="_blank" rel="noopener">Axiom</a></div>`).join(""):"Aucun token pour l'instant...";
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

