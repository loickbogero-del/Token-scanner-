import os, json, time, threading, requests
from datetime import datetime, timedelta, timezone
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from flask import Flask, jsonify
try:
    import websocket      # pip install websocket-client (flux Pump.fun en direct)
except ImportError:
    websocket = None

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo(os.environ.get("TZ_NAME", "Europe/Paris"))     # le winrate repart de zéro à 00h00 heure de Paris
except Exception:
    TZ = timezone(timedelta(hours=1))                             # secours : GMT+1

# ---- Réglages (à ajuster) ----
CHECKLIST = True      # règle de la vidéo « check a coin in 20 seconds » : un seul contrôle rouge = on sort
CHK_TOP10 = 15        # contrôle 1 : top 10 holders sous 15 %
CHK_DEV_COINS = 10    # contrôle 2 : tokens créés par le dev, « quelques-uns, pas des centaines » (vérifié seulement si connu)
CHK_SNIPERS = 5       # contrôle 3 : snipers et bundlers proches de 0 % (vérifié seulement avec la clé Helius)
CHK_BUNDLERS = 5
CHK_INSIDERS = 15     # insiders sous 15 %
CHK_DEV = 5           # le dev détient 5 % ou moins
WIN_PCT = 70          # un call est "bon" si le token atteint au moins +70 % depuis l'appel
TIERS = (70, 100, 200, 300, 500, 1000)   # paliers du classement (gain maximal atteint, en %)
MAX_FOUND = 500       # nombre de calls gardés en mémoire
REFRESH_OLD_MAX = 150   # calls de plus d'1 h rafraîchis (toutes les 20 s) pour suivre leur pic de la journée
MIN_LIQ = 30000       # liquidité minimale en $
PUMP_ONLY = True      # seulement les tokens Pump.fun (adresse finissant par "pump") : ceux que liste Axiom dans Pulse
PUMP_FEED = True      # + flux en direct des nouveaux tokens et migrations Pump.fun (PumpPortal, gratuit)
TRENDING_ONLY = True  # True : seulement les tokens Solana du Trending (GeckoTerminal), analysés dès leur arrivée
INSTANT_CALL = TRENDING_ONLY   # appel direct après l'analyse, sans revérification
REANALYSE_MIN = 10    # un token rejeté qui reste en Trending est réanalysé toutes les 10 minutes
IGNORE = {"So11111111111111111111111111111111111111112", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
          "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"}   # SOL, USDC, USDT
MIN_AGE_MIN = 0 if TRENDING_ONLY else 2      # âge minimal du token en minutes
USE_TOP10 = False     # True : rejette les tokens dont le top 10 est trop concentré (désactivé)
MAX_TOP10 = 25       # % max détenu par les 10 plus gros holders (hors pools)
LOWCAP_MC = 7000      # un token sous 7 000 $ de market cap est un "low cap"
MIN_LIQ_LOW = 10000    # liquidité minimale pour un low cap
MIN_SCORE_LOW = 45    # score minimal pour un low cap
MIN_TX_5M = 5         # activité minimale sur 5 minutes : transactions...
MIN_VOL_5M = 7500      # ... et volume en $ (sinon le token est considéré comme mort)
MIN_ACCEL = 0.25      # rejet si l'activité des 5 dernières minutes est tombée sous 25 % du rythme de l'heure
MAX_DROP_M5 = -25     # un token qui perd 25 % ou plus en 5 min est appelé, mais affiché en 🔴
MIN_HISTORY_MIN = 2   # âge minimal (minutes) avant de juger l'activité d'un token ; seuils réduits proportionnellement sous 5 min
MAX_DROP_H6 = -60     # rejet si le prix a perdu plus de 60 % en 6 h
MAX_DROP_H24 = -75    # rejet si le prix a perdu plus de 75 % en 24 h
TRADE_USD = 100       # taille d'achat de référence pour mesurer l'impact sur le prix
MAX_IMPACT = 15       # rejet si un achat de 100 $ déplace le prix de plus de 15 % (liquidité trop fine)
ALLOW_RED = True      # True : les 🔴 sont appelés aussi (ils restent affichés en rouge)
MAX_AGE_MIN = 90      # âge maximal d'un token appelé, en minutes (mettre 99999 pour désactiver)
MIN_SCORE = 40       # score minimal pour afficher un token
MIN_LIQ_PRE = 2000    # liquidité minimale pour un token pas encore migré (courbe Pump.fun)
MAX_H1_UP = 300      # rejet si le prix a pris plus de +300 % en 1h (déjà parti)
MAX_H1_DOWN = -50    # rejet si le prix a perdu plus de 50 % en 1h (chute)
MAX_VOL_RATIO = 4    # rejet si volume 1h > 4x le market cap (faux volume probable)
RECHECK_MIN = 3      # minutes avant de revérifier que les holders augmentent
HOLDER_GROWTH = False  # True : les holders doivent aussi augmenter entre les deux passages (désactivé)
MIN_GROWTH_PCT_MIN = 1   # croissance minimale des holders : 1 % par minute écoulée
MAX_PAR_TOUR = 40     # nouveaux tokens analysés par tour (puis retour aux revérifications)
MAX_DEV = 10          # % max détenu par le créateur avant pénalité
MAX_DEV_REJECT = 30   # rejet si le créateur détient plus de 30 %
MAX_SNIPERS = 25      # % max détenu par les snipers (estimation Helius)
MAX_NETWORK = 15      # rejet si un réseau de wallets liés compte 15 wallets ou plus (cf. Bubblemap)
REFRESH_SEC = 3       # rafraîchissement des prix des tokens appelés
REFRESH_MAX = 60      # nombre de tokens appelés rafraîchis (les plus récents)
MAX_BUNDLERS = 30     # % max détenu par les bundlers (estimation Helius)
HELIUS_MAX_PER_DAY = 120   # tokens vérifiés par jour via Helius (≈ 200 crédits chacun ; le plan gratuit donne 1 million de crédits par mois)
HELIUS = os.environ.get("HELIUS_API_KEY")      # optionnel : snipers, bundlers, wallets uniques
SMART = {w.strip() for w in os.environ.get("SMART_WALLETS", "").split(",") if w.strip()}   # wallets à suivre
DATA_FILE = os.environ.get("DATA_FILE", "data.json")
DEX = "https://api.dexscreener.com"
RC = "https://api.rugcheck.xyz/v1/tokens"
GECKO = "https://api.geckoterminal.com/api/v2/networks/solana"

app = Flask(__name__)
STATS, LAST_ERR = Counter(), [""]   # diagnostic : pourquoi les tokens sont rejetés
LAST = {"src": 0, "ref": 0, "old": 0, "sweep": 0}   # dernière interrogation des sources / dernier rafraîchissement des prix
REJ = []   # derniers tokens écartés à la revérification (pour comprendre pourquoi)
FEED = {"n": 0}   # messages reçus du flux Pump.fun
SEEN_AT = {}   # token -> heure de sa dernière analyse
RETRY = {}   # nombre de nouvelles tentatives par token
FEEDSET = {}   # tokens du flux Pump.fun -> heure d'arrivée (gardés 40 min)
CREATOR, CREATED, PRE = {}, Counter(), {}   # flux Pump.fun : créateur de chaque token, tokens par créateur, tokens à pré-filtrer
FOUND, SEEN, WAIT, CAND = [], set(), {}, {}   # WAIT : token vu -> heure ; CAND : candidats à revérifier


def no(reason):
    STATS[reason] += 1
    return None


SESSION = requests.Session()     # connexions réutilisées : bien moins de CPU qu'une nouvelle connexion à chaque appel
SESSION.mount("https://", requests.adapters.HTTPAdapter(pool_connections=10, pool_maxsize=20))
COOL = {}                       # site -> heure de fin de pause


class Pause(Exception):
    """Le site vient d'échouer plusieurs fois : on le laisse respirer au lieu de le marteler."""


class Miss(Exception):
    """Réponse 400/404 (token inconnu) : ce n'est pas une panne du site."""


def get(url, tries=2):
    """Appel API. Après des échecs (timeout, 429, erreur serveur), le site est mis en pause 20 s."""
    host = url.split("/")[2]
    if COOL.get(host, 0) > time.time():
        raise Pause(f"{host} en pause")
    err = "?"
    for i in range(tries):
        delay = 2 * (i + 1)
        try:
            r = SESSION.get(url, timeout=10, headers={"accept": "application/json"})
            if r.status_code == 200:
                return r.json()
            err = f"HTTP {r.status_code}"
            if r.status_code in (400, 404):      # token inconnu : ce n'est pas une panne du site
                raise Miss(f"{host} {err}")
            if r.status_code == 429:
                try:
                    delay = min(float(r.headers.get("Retry-After") or 0), 45) or 20 * (i + 1)
                except ValueError:
                    delay = 20 * (i + 1)
        except Miss:
            raise
        except Exception as e:
            err = str(e)
        if i < tries - 1:
            time.sleep(delay)
    COOL[host] = time.time() + 20
    raise Exception(f"{host} {err}")


PAIRS = {}            # token -> (heure, paires DexScreener) : 1 appel pour 30 tokens au lieu de 1 par token
PAIRS_TTL = 180


def prefetch(mints):
    """Charge les paires de 30 tokens en un seul appel DexScreener."""
    now = time.time()
    need = [m for m in mints if not (PAIRS.get(m) and now - PAIRS[m][0] < PAIRS_TTL)]
    for i in range(0, len(need), 30):
        chunk = need[i:i + 30]
        data = safe(get, f"{DEX}/tokens/v1/solana/{','.join(chunk)}")
        if not isinstance(data, list):
            continue
        by = {}
        for p in data:
            a = (p.get("baseToken") or {}).get("address")
            if a and p.get("chainId") == "solana":
                by.setdefault(a, []).append(p)
        for m in chunk:
            PAIRS[m] = (time.time(), by.get(m, []))
        time.sleep(1)
    if len(PAIRS) > 2000:
        for k in [k for k, (t, _) in PAIRS.items() if time.time() - t > 300]:
            del PAIRS[k]


def pairs_of(mint):
    if not (PAIRS.get(mint) and time.time() - PAIRS[mint][0] < PAIRS_TTL):
        prefetch([mint])
    if mint not in PAIRS:
        if COOL.get("api.dexscreener.com", 0) > time.time():
            raise Pause("api.dexscreener.com en pause")
        raise Exception("dexscreener: paires indisponibles")
    return PAIRS[mint][1]


def safe_url(u):
    return u if isinstance(u, str) and u.startswith(("https://", "http://")) else None


def new_solana_mints():
    out = []
    if not TRENDING_ONLY:
        for path in ("/token-profiles/latest/v1", "/token-boosts/latest/v1"):
            try:
                for t in get(DEX + path):
                    if t.get("chainId") == "solana":
                        out.append(t["tokenAddress"])
            except Exception as e:
                print("source error:", e)
    kinds = (("trending_pools?duration=5m", "trending_pools?duration=5m&page=2", "trending_pools?duration=1h")
             if TRENDING_ONLY else ("new_pools", "trending_pools", "dexes/pump-fun/pools"))
    for kind in kinds:
        try:
            for x in get(f"{GECKO}/{kind}").get("data", []):
                tid = (((x.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id", "")
                if tid.startswith("solana_") and tid[len("solana_"):] not in IGNORE and (not PUMP_ONLY or tid.endswith("pump")):
                    out.append(tid[len("solana_"):])
        except Exception as e:
            print("gecko error:", e)
    return list(dict.fromkeys(out))


def rug_data(mint, pre=False, hint=None, lowcap=False):
    """Holders, top10, insiders, LP verrouillé. None = token rejeté."""
    r = get(f"{RC}/{mint}/report")
    danger = [x for x in (r.get("risks") or []) if x.get("level") == "danger"]
    ignore = ([] if USE_TOP10 else ["top 10", "holder", "ownership"]) + (["liquidity", "lp "] if lowcap else [])
    danger = [x for x in danger if not any(k in (x.get("name") or "").lower() for k in ignore)]   # concentration : affichée, ne bloque pas
    if r.get("rugged") or danger:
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
    creator = r.get("creator") or hint
    pcts = {}
    for h in holders:
        for k in (h.get("owner"), h.get("address")):
            if k:
                pcts[k] = max(pcts.get(k, 0), h.get("pct", 0))
    nets = r.get("insiderNetworks")
    has_net = nets is not None or "graphInsidersDetected" in r
    sizes = [n.get("size", 0) for n in (nets or [])]
    return {
        "net_max": max(sizes or [0]) if has_net else None,      # plus gros réseau de wallets liés
        "net_wallets": sum(sizes) if has_net else None,
        "creator": creator, "pcts": pcts, "owners": set(pcts),
        "dev": pcts.get(creator, 0) if holders else None,       # part du supply détenue par le créateur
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


def helius_swappers(pair):
    """Wallets des 100 derniers swaps et % de wallets différents (bas = wash trading)."""
    txs = get(f"https://api.helius.xyz/v0/addresses/{pair}/transactions?api-key={HELIUS}&limit=100&type=SWAP", 2)
    pay = [t["feePayer"] for t in txs if t.get("feePayer") and not t.get("transactionError")]
    return set(pay), (round(100 * len(set(pay)) / len(pay)) if pay else None)


def helius_early(pair, creator, pcts):
    """Snipers et bundlers (ESTIMATION) : wallets des tout premiers swaps et leur part parmi les top holders."""
    rpc = f"https://mainnet.helius-rpc.com/?api-key={HELIUS}"
    sig = requests.post(rpc, json={"jsonrpc": "2.0", "id": 1, "method": "getSignaturesForAddress",
                                   "params": [pair, {"limit": 1000}]}, timeout=10).json().get("result") or []
    if not sig or len(sig) >= 1000:                    # historique incomplet : pas d'estimation
        return None
    first = [x["signature"] for x in sig[-40:] if not x.get("err")]
    txs = requests.post(f"https://api.helius.xyz/v0/transactions?api-key={HELIUS}",
                        json={"transactions": first}, timeout=15).json()
    txs = sorted((t for t in txs if t.get("feePayer")), key=lambda t: t.get("slot", 0))
    if not txs:
        return None
    s0, by_slot = txs[0]["slot"], {}
    for t in txs:
        by_slot.setdefault(t["slot"], set()).add(t["feePayer"])
    snip = {t["feePayer"] for t in txs if t["slot"] - s0 <= 2 and t["feePayer"] != creator}
    bund = {w for ws in by_slot.values() if len(ws) >= 3 for w in ws if w != creator}
    pct = lambda ws: round(sum(pcts.get(w, 0) for w in ws), 1)
    return {"snipers": pct(snip), "bundlers": pct(bund)}


HEL_CACHE, HEL_DAY = {}, {"d": "", "n": 0}


def helius_info(pair, creator, pcts):
    """Appels Helius avec cache de 30 min et plafond quotidien, pour ne pas épuiser les crédits."""
    hit = HEL_CACHE.get(pair)
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    if HEL_DAY["d"] != today:
        HEL_DAY.update(d=today, n=0)
    if HEL_DAY["n"] >= HELIUS_MAX_PER_DAY:
        STATS["helius : plafond du jour atteint"] += 1
        return set(), None, None
    HEL_DAY["n"] += 1
    sw, uniq = safe(helius_swappers, pair) or (set(), None)
    hel = safe(helius_early, pair, creator, pcts)
    out = (sw, uniq, hel)
    if uniq is not None or hel:
        HEL_CACHE[pair] = (time.time(), out)
    return out


def analyse(mint):
    pairs = pairs_of(mint)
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
    v5 = (p.get("volume") or {}).get("m5", 0)
    win = min(age, 60) if age else 60
    tx5 = (p.get("txns") or {}).get("m5") or {}
    n5 = (tx5.get("buys") or 0) + (tx5.get("sells") or 0)
    pc = p.get("priceChange") or {}
    accel = (v5 / min(5, win)) / (vol / win) if vol and win else None      # > 1 : le rythme s'accélère
    lowcap = 0 < mc <= LOWCAP_MC
    if liq < min_liq_for(pre, mc) or mc <= 0:
        return no("liquidité")
    if age is not None and age < MIN_AGE_MIN:        # trop récent : à revoir quand il aura l'âge
        return {"young": (MIN_AGE_MIN - age) * 60 + 5}
    if age is not None and age > MAX_AGE_MIN:
        return no("trop ancien")
    h1 = (p.get("priceChange") or {}).get("h1")
    if h1 is not None and (h1 > MAX_H1_UP or h1 < MAX_H1_DOWN):   # déjà parti ou en chute
        return no("pump/chute")
    if vol / mc > MAX_VOL_RATIO:                                    # faux volume probable
        return no("faux volume")
    d = dead_reason(p, age)
    if d:
        return no(d)
    if accel is not None and accel < MIN_ACCEL:
        return no("volume qui s'éteint")

    rug = rug_data(mint, pre, CREATOR.get(mint), lowcap)
    if rug is None:
        return no("RugCheck danger")
    h, t10, ins = rug["holders"], rug["top10"], rug["insiders"]
    if USE_TOP10 and t10 is not None and t10 > MAX_TOP10 and not lowcap:      # un low cap concentré est quand même envoyé (en couleur)
        return no("top10 trop haut")
    dev = rug["dev"]
    if dev is not None and dev > MAX_DEV_REJECT:
        return no("créateur détient trop")
    if rug["net_max"] is not None and rug["net_max"] >= MAX_NETWORK:
        return no("réseau de wallets liés")
    pair, swappers, uniq, hel = p.get("pairAddress"), set(), None, None
    if HELIUS and pair:
        swappers, uniq, hel = helius_info(pair, rug["creator"], rug["pcts"])
    smart = len(SMART & (rug["owners"] | swappers))
    # --- checklist « 20 secondes » : None = non vérifiable (pas rouge), False = rouge ---
    dev_n = CREATED.get(rug["creator"] or CREATOR.get(mint)) if (PUMP_FEED or not TRENDING_ONLY) else None   # connu seulement avec le flux Pump.fun (tokens vus pendant que le bot tourne)
    checks = [("Top 10", t10, None if t10 is None else t10 < CHK_TOP10),
              ("Dev (part)", dev, None if dev is None else dev <= CHK_DEV),
              ("Insiders", ins, None if ins is None else ins <= CHK_INSIDERS),
              ("Snipers", hel and hel["snipers"], None if not hel else hel["snipers"] <= CHK_SNIPERS),
              ("Bundlers", hel and hel["bundlers"], None if not hel else hel["bundlers"] <= CHK_BUNDLERS),
              ("Tokens du dev", dev_n, None if dev_n is None else dev_n <= CHK_DEV_COINS)]
    if CHECKLIST:
        bad = [c[0] for c in checks if c[2] is False]
        if bad:
            return no("checklist : " + bad[0])
    checks_out = [{"n": n, "v": v, "ok": ok} for n, v, ok in checks]

    info = p.get("info") or {}
    soc = {s.get("type"): safe_url(s.get("url")) for s in (info.get("socials") or [])}
    web = safe_url(((info.get("websites") or [{}])[0]).get("url"))
    sym = p["baseToken"].get("symbol") or "?"
    n = 0

    ratio = buys / (buys + sells) if buys + sells else 0.5
    score = min(25, (h or 0) / 20)                                   # plus de holders = plus de confiance
    score += (8 if t10 is None else (20 if t10 <= 15 else 12)) if USE_TOP10 else 12   # top 10 neutre si désactivé         # top 10 holders
    score += 7 if ins is None else (15 if ins <= 5 else 8 if ins <= 15 else 3 if ins <= 25 else 0)
    score += 10 if (rug["lp"] >= 90 or pre) else 0                            # LP brûlé / verrouillé
    score += min(10, vol / mc * 10)                                  # volume vs market cap
    score += max(0, min(10, (ratio - 0.5) * 40))                     # achats vs ventes
    score += (5 if soc.get("twitter") else 0) + (3 if soc.get("telegram") else 0) + (2 if web else 0)
    if h and (buys + sells) / h > 15:
        score -= 10   # peu de holders pour beaucoup de transactions
    if rug["net_max"] is not None and rug["net_max"] >= 8:
        score -= 15                                                  # gros réseau de wallets liés
    score += min(15, smart * 8)                                      # smart wallets présents
    if dev is not None:
        score += 5 if dev <= 5 else (-10 if dev > MAX_DEV else 0)    # part du créateur
    created_n = CREATED.get(rug["creator"] or CREATOR.get(mint), 0)
    if created_n >= 3:
        score -= 10                                                  # créateur qui enchaîne les tokens
    if uniq is not None and uniq < 50:
        score -= 10                                                  # peu de wallets différents : wash trading
    if hel:
        score -= 10 if hel["snipers"] > MAX_SNIPERS else 0
        score -= 10 if hel["bundlers"] > MAX_BUNDLERS else 0
    if accel is not None:
        score += 8 if accel >= 1.5 else (3 if accel >= 0.8 else -8)  # le rythme accélère ou ralentit
    if score >= (MIN_SCORE_LOW if lowcap else MIN_SCORE):                          # copies : on ne cherche que si le token peut encore passer
        n = copies(sym, mint)
    if n >= 10:
        score -= 10                                                  # beaucoup de copies
    return {
        "mint": mint, "name": p["baseToken"].get("name"), "symbol": sym,
        "score": max(0, min(100, round(score))), "mcap": mc, "liq": liq, "vol": vol,
        "buys": buys, "sells": sells, "age": round(age) if age is not None else None,
        "pre": pre, "lowcap": lowcap, "creator": rug["creator"], "checks": checks_out, "impact": round(200 * TRADE_USD / liq, 1) if liq else None,
        "tx5": n5, "vol5": v5, "pc5": pc.get("m5"), "pc6": pc.get("h6"), "net_max": rug["net_max"], "net_wallets": rug["net_wallets"], "dev": dev, "smart": smart, "uniq": uniq, "accel": round(accel, 2) if accel is not None else None,
        "snipers": hel and hel["snipers"], "bundlers": hel and hel["bundlers"], "creator_n": created_n or None,
        "holders": h, "h1": h1, "top10": t10, "insiders": ins, "lp": rug["lp"], "copies": n,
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
    except Pause:
        return None
    except Exception as e:
        print(fn.__name__, "error:", e)
        STATS["erreur API"] += 1
        LAST_ERR[0] = f"{fn.__name__}: {e}"


def try_analyse(m):
    try:
        return analyse(m)
    except Pause:
        return {"pause": True}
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
    now = time.time()
    mints = [t["mint"] for t in FOUND if t.get("mc_call") and now - t.get("call", 0) < 3600][:REFRESH_MAX]
    if now - LAST["old"] >= 20:                           # les calls plus anciens gardent leur pic à jour (winrate)
        LAST["old"] = now
        mints += [t["mint"] for t in FOUND if t.get("mc_call") and 3600 <= now - t.get("call", 0) < 86400][:REFRESH_OLD_MAX]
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
                lq = (p.get("liquidity") or {}).get("usd", 0)
                t["alerts"] = ([f"liquidité {round((lq / t['liq'] - 1) * 100)} %"] if t.get("liq") and lq < 0.7 * t["liq"] else []) \
                    + (["-50 % depuis le pic"] if mc < 0.5 * t["mc_max"] else [])
                tx = (p.get("txns") or {}).get("m5")
                if tx is not None and (tx.get("buys") or 0) + (tx.get("sells") or 0) == 0:
                    t["alerts"].append("plus d'activité (token mort ?)")
        time.sleep(1)


def on_feed_message(msg):
    try:
        d = json.loads(msg)
    except Exception:
        return
    m = d.get("mint")
    if not m or (PUMP_ONLY and not m.endswith("pump")):
        return
    FEED["n"] += 1
    if len(FEEDSET) < 5000:
        FEEDSET.setdefault(m, time.time())
    c = d.get("traderPublicKey")
    if d.get("txType") == "create" and c:
        CREATOR[m] = c
        CREATED[c] += 1
        if len(CREATOR) > 20000:
            CREATOR.pop(next(iter(CREATOR)))
    if len(PRE) < 5000 and m not in SEEN:
        PRE.setdefault(m, time.time())


def pump_feed():
    """Flux en direct des nouveaux tokens et migrations Pump.fun (PumpPortal, gratuit)."""
    if websocket is None:
        print("websocket-client non installé : flux Pump.fun désactivé")
        return

    def on_open(ws):
        ws.send(json.dumps({"method": "subscribeNewToken"}))
        ws.send(json.dumps({"method": "subscribeMigration"}))

    while True:
        try:
            websocket.WebSocketApp("wss://pumpportal.fun/api/data", on_open=on_open,
                                   on_message=lambda ws, msg: on_feed_message(msg)).run_forever(ping_interval=20)
        except Exception as e:
            print("feed error:", e)
        time.sleep(5)


def dead_reason(p, age=None):
    """Tokens morts ou qui s'éteignent : plus d'activité récente, prix effondré, liquidité trop fine."""
    tx5 = (p.get("txns") or {}).get("m5") or {}
    n5 = (tx5.get("buys") or 0) + (tx5.get("sells") or 0)
    v5 = (p.get("volume") or {}).get("m5") or 0
    liq = (p.get("liquidity") or {}).get("usd") or 0
    pc = p.get("priceChange") or {}
    w = 5 if age is None else min(5, age)             # minutes d'historique réellement disponibles
    if (age is None or age >= MIN_HISTORY_MIN) and (n5 < MIN_TX_5M * w / 5 or v5 < MIN_VOL_5M * w / 5):
        return "mort (plus d'activité)"
    if (pc.get("h6") is not None and pc["h6"] < MAX_DROP_H6) or (pc.get("h24") is not None and pc["h24"] < MAX_DROP_H24):
        return "effondré"
    if liq and 200 * TRADE_USD / liq > MAX_IMPACT:        # impact ≈ achat / (liquidité / 2)
        return "liquidité trop fine"


def min_liq_for(pre, mc):
    return MIN_LIQ_LOW if 0 < mc <= LOWCAP_MC else (MIN_LIQ_PRE if pre else MIN_LIQ)


def can_call(t):
    return t.get("lowcap") or ALLOW_RED or risk_level(t) != "red"


def ok_score(t):
    return t["score"] >= (MIN_SCORE_LOW if t.get("lowcap") else MIN_SCORE)


def risk_level(t):
    """Même logique que les couleurs de la page : 'red', 'orange', 'green' ou 'blue'."""
    g = t.get
    n = sum([USE_TOP10 and (g("top10") or 0) > 20, (g("insiders") or 0) > 15, (g("dev") or 0) > 10, (g("snipers") or 0) > 25,
             (g("bundlers") or 0) > 15, g("uniq") is not None and g("uniq") < 50, (g("copies") or 0) >= 10,
             (g("creator_n") or 0) >= 3, (g("impact") or 0) > 5, (g("pc5") is not None and g("pc5") <= MAX_DROP_M5), (not g("pre")) and g("lp") is not None and g("lp") < 90,
             g("accel") is not None and g("accel") < 0.8, (g("net_max") or 0) >= 8])
    crit = (g("pc5") is not None and g("pc5") <= MAX_DROP_M5) or (g("net_max") or 0) >= 15 or (g("dev") or 0) > 20 or (g("snipers") or 0) > 40 or (g("uniq") is not None and g("uniq") < 35)
    return "red" if crit or n >= 3 else ("orange" if n else ("green" if g("score", 0) >= 75 else "blue"))


def best_liq(m):
    return max([(p.get("liquidity") or {}).get("usd", 0) for p in PAIRS.get(m, (0, []))[1]] or [0])


def cheap_reject(p):
    """Filtres qui n'ont besoin que des données DexScreener (avant d'appeler RugCheck)."""
    pre = (p.get("dexId") or "").lower() == "pumpfun"
    liq = (p.get("liquidity") or {}).get("usd", 0)
    mc = p.get("marketCap") or p.get("fdv") or 0
    if liq < min_liq_for(pre, mc) or mc <= 0:
        return "liquidité"
    created = p.get("pairCreatedAt")
    if created and (time.time() * 1000 - created) / 60000 > MAX_AGE_MIN:
        return "trop ancien"
    h1 = (p.get("priceChange") or {}).get("h1")
    if h1 is not None and (h1 > MAX_H1_UP or h1 < MAX_H1_DOWN):
        return "pump/chute"
    if (p.get("volume") or {}).get("h1", 0) / mc > MAX_VOL_RATIO:
        return "faux volume"
    return dead_reason(p, (time.time() * 1000 - created) / 60000 if created else None)


def feed_sweep():
    """Toutes les 5 min, les tokens récents du flux repassent au pré-filtre : un token Pump.fun peut décoller plus tard."""
    if time.time() - LAST["sweep"] < 300:
        return
    LAST["sweep"] = time.time()
    called = {t["mint"] for t in FOUND}
    for m, t0 in list(FEEDSET.items()):
        if time.time() - t0 > 2400:
            del FEEDSET[m]
        elif m not in called and m not in WAIT and m not in CAND:
            PRE.setdefault(m, time.time() - 600)


def prescreen():
    """Filtre rapide (30 tokens par requête DexScreener) avant l'analyse complète."""
    ready = [m for m, t in PRE.items() if time.time() - t >= MIN_AGE_MIN * 60 + 60]
    for i in range(0, min(len(ready), 300), 30):
        chunk = ready[i:i + 30]
        prefetch(chunk)
        for m in chunk:
            if m not in PAIRS:
                continue                               # appel échoué : on réessaie au prochain tour
            if not PAIRS[m][1]:                        # pas encore indexé par DexScreener : on réessaie jusqu'à 10 min
                if time.time() - PRE[m] > 600:
                    del PRE[m]
                    no("sans paire")
                continue
            del PRE[m]
            why = cheap_reject(max(PAIRS[m][1], key=lambda x: (x.get("liquidity") or {}).get("usd", 0)))
            if why:
                no(why)
            elif (m not in SEEN or time.time() - SEEN_AT.get(m, 0) >= 240) and m not in WAIT and m not in CAND:
                WAIT[m] = 0
    for m, t in list(PRE.items()):
        if time.time() - t > 3600:
            del PRE[m]


def step():
    feed_sweep()
    prescreen()
    if time.time() - LAST["src"] >= 20:                  # sources interrogées toutes les 20 s
        LAST["src"] = time.time()
        called = {t["mint"] for t in FOUND}
        for m in new_solana_mints():
            if m in WAIT or m in CAND or m in called or (PUMP_ONLY and not m.endswith("pump")):
                continue
            if m in SEEN and (not TRENDING_ONLY or time.time() - SEEN_AT.get(m, 0) < REANALYSE_MIN * 60):
                continue
            WAIT[m] = 0                                  # à analyser tout de suite
    prefetch([m for m, c in CAND.items() if time.time() - c["t"] >= RECHECK_MIN * 60][:MAX_PAR_TOUR])
    for m, c in list(CAND.items()):                   # 2e passage (prioritaire) : les holders augmentent-ils ?
        if time.time() - c["t"] < RECHECK_MIN * 60:
            continue
        del CAND[m]
        t = try_analyse(m)
        if t and "err" in t and c.get("n", 0) < 2:       # erreur réseau : on réessaie au prochain tour
            c["n"] = c.get("n", 0) + 1
            CAND[m] = c
            time.sleep(1)
            continue
        if t and ("young" in t or "err" in t or "pause" in t):
            t = None
        h0, h1 = c["h0"], (t or {}).get("holders")
        mins = (time.time() - c["t"]) / 60
        # croissance exigée : 1 %/min (max 5 %) pour un token jeune ; pour un token de plus de 30 min, les holders ne doivent pas baisser
        need = 0 if t and (t.get("age") or 0) > 30 else min(MIN_GROWTH_PCT_MIN * mins, 5)
        grew = (not HOLDER_GROWTH) or h0 is None or h1 is None or h1 >= h0 * (1 + need / 100)
        why = ("analyse indisponible" if not t else "score bas" if not ok_score(t)
               else "rouge" if not can_call(t) else None if grew else "holders stagnent")
        if why is None:
            t.update(call=int(time.time()), mc_call=t["mcap"], h0=h0)
            FOUND.insert(0, t)
            del FOUND[MAX_FOUND:]
            save()
            STATS["appelés"] += 1
        else:
            STATS["revérif : " + why] += 1
            REJ.append(f"{(t or {}).get('symbol', '?')} : {why} (holders {h0}→{h1} en {mins:.0f} min)")
            del REJ[:-5]
        time.sleep(1)
    ready = sorted([m for m, at in WAIT.items() if time.time() >= at], key=best_liq, reverse=True)[:MAX_PAR_TOUR]
    prefetch(ready)                                      # les plus liquides d'abord ; puis retour aux revérifications
    with ThreadPoolExecutor(max_workers=4) as ex:        # 4 analyses en même temps (RugCheck est lent)
        results = list(ex.map(try_analyse, ready))
    for m, t in zip(ready, results):
        if t and "pause" in t:
            WAIT[m] = time.time() + 20                   # site en pause : on réessaie plus tard, sans compter d'échec
        elif t and "err" in t and RETRY.get(m, 0) < 3:
            RETRY[m] = RETRY.get(m, 0) + 1
            WAIT[m] = time.time() + 60                   # erreur réseau ou limite : on réessaie dans 1 min
        elif t and "young" in t:
            WAIT[m] = time.time() + t["young"]
        else:
            del WAIT[m]
            SEEN.add(m)
            SEEN_AT[m] = time.time()
            if t and "score" in t and ok_score(t):
                if can_call(t):        # un 🔴 n'est appelé que s'il est low cap
                    if INSTANT_CALL:                 # appel direct, sans revérification
                        t.update(call=int(time.time()), mc_call=t["mcap"], h0=t["holders"])
                        FOUND.insert(0, t)
                        del FOUND[MAX_FOUND:]
                        save()
                        STATS["appelés"] += 1
                    else:
                        CAND[m] = {"t": time.time(), "h0": t["holders"]}
                        STATS["1er passage OK"] += 1
                else:
                    STATS["rouge (non appelé)"] += 1
            elif t and "score" in t:
                STATS["score bas"] += 1
    track()
    if time.time() - LAST["ref"] >= REFRESH_SEC:
        LAST["ref"] = time.time()
        refresh()


def backlog():
    now = time.time()
    return any(now >= at for at in WAIT.values()) or any(now - c["t"] >= RECHECK_MIN * 60 for c in CAND.values())


def scanner():
    load()
    while True:
        try:
            step()
        except Exception as e:                           # une erreur imprévue ne doit pas tuer le bot
            print("step error:", e)
            STATS["erreur interne"] += 1
            LAST_ERR[0] = f"step: {e}"
        time.sleep(2)


@app.route("/api/debug")
def debug():
    return jsonify({"vus": len(SEEN), "en_attente": len(WAIT), "en_reverif": len(CAND),
                    "compteurs": dict(STATS), "derniere_erreur": LAST_ERR[0],
                    "flux": FEED["n"], "mode": "pump" if PUMP_ONLY else ("trending" if TRENDING_ONLY else "complet"), "helius": bool(HELIUS), "helius_jour": HEL_DAY["n"], "pre": len(PRE), "ws": websocket is not None, "rej": REJ})


FEATS = {
    "pré-migration": lambda t: bool(t.get("pre")),
    "low cap": lambda t: bool(t.get("lowcap")),
    "smart wallet": lambda t: (t.get("smart") or 0) > 0,
    "top10 ≤ 15 %": lambda t: (t.get("top10") if t.get("top10") is not None else 99) <= 15,
    "insiders ≤ 5 %": lambda t: (t.get("insiders") if t.get("insiders") is not None else 99) <= 5,
    "créateur ≤ 5 %": lambda t: (t.get("dev") if t.get("dev") is not None else 99) <= 5,
    "accélération ≥ 1.5": lambda t: (t.get("accel") or 0) >= 1.5,
    "holders ≥ 500": lambda t: (t.get("holders") or 0) >= 500,
    "score ≥ 75": lambda t: t.get("score", 0) >= 75,
}


@app.route("/api/learn")
def learn():
    """Pour chaque critère : multiple médian à 1h des tokens qui l'ont, contre ceux qui ne l'ont pas."""
    rows = [t for t in FOUND if t.get("mc_1h") is not None and t.get("mc_call")]
    med = lambda x: round(x[len(x) // 2], 2) if x else None
    out = []
    for k, fn in FEATS.items():
        a = sorted(t["mc_1h"] / t["mc_call"] for t in rows if fn(t))
        b = sorted(t["mc_1h"] / t["mc_call"] for t in rows if not fn(t))
        out.append({"critere": k, "avec": len(a), "med_avec": med(a), "sans": len(b), "med_sans": med(b)})
    return jsonify(out)


def peak_pct(t):
    """Gain maximal atteint depuis l'appel, en % (100 = le token a fait x2)."""
    mc, top = t.get("mc_call"), max(t.get("mc_max") or 0, t.get("mc_now") or 0)
    return round((top / mc - 1) * 100) if mc and top else None


def now_pct(t):
    return round((t["mc_now"] / t["mc_call"] - 1) * 100) if t.get("mc_now") and t.get("mc_call") else None


def day_stats(offset=0):
    """Winrate et classement des calls d'une journée (00h00 à 24h00, heure de Paris). offset=1 : hier."""
    d0 = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=offset)
    a, b = d0.timestamp(), (d0 + timedelta(days=1)).timestamp()
    rows = [(t, peak_pct(t)) for t in FOUND if a <= (t.get("call") or 0) < b and t.get("mc_call")]
    rows = [(t, g) for t, g in rows if g is not None]
    mature = [(t, g) for t, g in rows if time.time() - t["call"] >= 1800]      # calls de plus de 30 min
    pct = lambda x, y: round(100 * x / y) if y else None
    good, mgood = sum(g >= WIN_PCT for _, g in rows), sum(g >= WIN_PCT for _, g in mature)
    return {"calls": len(rows), "good": good, "winrate": pct(good, len(rows)),
            "mature": len(mature), "mature_good": mgood, "mature_winrate": pct(mgood, len(mature)),
            "tiers": [{"gain": k, "n": sum(g >= k for _, g in rows)} for k in TIERS],
            "top": [{"symbol": t.get("symbol"), "peak": g, "now": now_pct(t)} for t, g in sorted(rows, key=lambda x: -x[1])[:10]]}


@app.route("/api/winrate")
def winrate():
    return jsonify({"today": day_stats(0), "yesterday": day_stats(1), "win_pct": WIN_PCT})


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


TOK = {"t": 0, "body": "[]"}


@app.route("/api/tokens")
def tokens():
    if time.time() - TOK["t"] >= 1:                      # un seul calcul par seconde, même avec plusieurs visiteurs
        TOK.update(t=time.time(), body=json.dumps(FOUND[:100]))
    return app.response_class(TOK["body"], mimetype="application/json")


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
.s-green{background:#238636}.s-blue{background:#1f6feb}.s-orange{background:#9e6a03}.s-red{background:#da3633}
.c.green{border-color:#3fb950;box-shadow:0 0 8px #3fb95066}.c.blue{border-color:#388bfd}
.c.orange{border-color:#d29922;box-shadow:0 0 8px #d2992266}.c.red{border-color:#f85149;box-shadow:0 0 10px #f8514988;background:#1f1214}
.pnl{margin-left:auto;font-size:20px;font-weight:700;padding:0 4px 6px 8px}.up{color:#3fb950}.dn{color:#f85149}
</style></head><body><h1>Tokens repérés</h1><div class="b"><button data-f="all">Tous</button><button data-f="pre">Pré-migration</button><button data-f="mig">Migrés</button><button data-f="nored">Masquer les 🔴</button></div>
<div class="m">🟢 Solide · 🔵 Correct · 🟠 À surveiller · 🔴 Danger (3 signaux de risque ou plus, ou un signal grave)</div>
<div id="wr" class="c m">Winrate : en attente...</div>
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
const COL={green:"#3fb950",blue:"#58a6ff",orange:"#d29922",red:"#f85149"};
const LBL={green:"🟢 Solide",blue:"🔵 Correct",orange:"🟠 À surveiller",red:"🔴 Danger"};
let hideRed=false;
const risk=t=>{
 const F=[],al=t.alerts&&t.alerts.length;
 const fall=t.pc5!=null&&t.pc5<=-25;
 if(fall)F.push("Chute en cours ("+t.pc5+"% en 5 min)");
 if(t.insiders!=null&&t.insiders>15)F.push("Insiders "+t.insiders.toFixed(0)+"%");
 if(t.dev!=null&&t.dev>10)F.push("Créateur "+t.dev.toFixed(0)+"%");
 if(t.impact>5)F.push("Liquidité fine (impact "+t.impact+"%)");
 if(t.net_max>=8)F.push("Réseau de "+t.net_max+" wallets liés");
 if(t.snipers>25)F.push("Snipers≈ "+t.snipers.toFixed(0)+"%");
 if(t.bundlers>15)F.push("Bundlers≈ "+t.bundlers.toFixed(0)+"%");
 if(t.uniq!=null&&t.uniq<50)F.push("Peu de wallets différents ("+t.uniq+"%)");
 if(t.copies>=10)F.push("Copie de token ("+t.copies+")");
 if(t.creator_n>=3)F.push("Créateur qui enchaîne les tokens");
 if(!t.pre&&t.lp!=null&&t.lp<90)F.push("LP non verrouillé");
 if(t.accel!=null&&t.accel<0.8)F.push("Rythme qui ralentit");
 if(al)F.push("⚠ "+t.alerts.join(", "));
 const crit=fall||t.net_max>=15||t.dev>20||t.snipers>40||(t.uniq!=null&&t.uniq<35)||al;
 const lvl=(crit||F.length>=3)?"red":F.length?"orange":(t.score>=75?"green":"blue");
 return {lvl,F};
};
let busy=false,last="";
async function load(){
 if(busy)return;busy=true;
 try{
 const raw=await (await fetch("/api/tokens")).text();
 const key=raw+flt+hideRed;
 if(key===last)return;
 last=key;
 const d=JSON.parse(raw);
 document.getElementById("l").innerHTML=d.filter(t=>(flt=="all"||(flt=="pre"?t.pre:!t.pre))&&!(hideRed&&risk(t).lvl=="red")).map(t=>{const r=risk(t);return `<div class="c ${r.lvl}">
 <div class="r"><b>${esc(t.symbol)} <small>${esc(t.name)} · ${t.pre?"Pré-migration":"Migré"}${t.lowcap?" · Low cap":""}</small></b><span class="s s-${r.lvl}">${t.score}</span></div>
 <div class="m" style="color:${COL[r.lvl]}">${LBL[r.lvl]} — ${r.F.length?esc(r.F.join(" · ")):"aucun signal de risque"}</div>
 <div class="m">MC $${f(t.mcap)} · Liq $${f(t.liq)} · Vol 1h $${f(t.vol)} · Âge ${t.age==null?"?":t.age+" min"}</div>
 <div class="m">Top10 ${p(t.top10)} · Insiders ${p(t.insiders)} · Holders ${t.holders==null?"?":t.holders}${t.h0&&t.holders?" ("+(t.holders>=t.h0?"+":"")+Math.round((t.holders/t.h0-1)*100)+"%)":""} · LP ${t.pre?"courbe":Math.round(t.lp)+"%"} · Copies ${t.copies} · Prix 1h ${t.h1==null?"?":t.h1+"%"}</div>
 <div class="m">Dev ${p(t.dev)} · Réseaux liés ${t.net_max==null?"?":t.net_max+" wallets"} · Smart wallets ${t.smart||0} · Snipers≈ ${p(t.snipers)} · Bundlers≈ ${p(t.bundlers)} · Wallets uniques ${t.uniq==null?"?":t.uniq+"%"} · Accél. ${t.accel==null?"?":"x"+t.accel.toFixed(1)}${t.creator_n?" · Créateur : "+t.creator_n+" tokens":""}</div>
 <div class="m">Checklist : ${(t.checks||[]).map(c=>(c.ok===true?"✅":c.ok===false?"❌":"❔")+" "+esc(c.n)+" "+(c.v==null?"non vérifié":(c.n=="Tokens du dev"?c.v:Number(c.v).toFixed(1)+"%"))).join(" · ")||"—"}</div>
 <div class="m">Activité 5 min : ${t.tx5==null?"?":t.tx5} tx · $${t.vol5==null?"?":f(t.vol5)} · Prix 5 min ${t.pc5==null?"?":t.pc5+"%"} · 6 h ${t.pc6==null?"?":t.pc6+"%"} · Impact d'un achat de 100 $ ≈ ${t.impact==null?"?":t.impact+"%"}</div>
 <div class="m">Appelé à MC $${t.mc_call?f(t.mc_call):"?"} · Pic ${x(t.mc_max,t.mc_call)} · 1h ${x(t.mc_1h,t.mc_call)} · 6h ${x(t.mc_6h,t.mc_call)}</div>
 <div class="m">${t.buys} achats / ${t.sells} ventes · ${esc(t.mint)}</div>
 <div class="b"><button data-m="${esc(t.mint)}">Copier</button>
 <a href="${esc(t.axiom)}" target="_blank" rel="noopener">Axiom</a>
 ${link("https://app.bubblemaps.io/sol/token/"+t.mint,"Bubblemap")}
 ${link("https://rugcheck.xyz/tokens/"+t.mint,"RugCheck")}
 ${link(t.creator?"https://solscan.io/account/"+t.creator:null,"Dev (Solscan)")}${link(t.twitter,"X")}${link(t.telegram,"Telegram")}${link(t.web,"Site")}${pnl(t)}</div></div>`}).join("")||"Aucun token pour l'instant...";
 }finally{busy=false}
}
document.addEventListener("click",e=>{const m=e.target.dataset&&e.target.dataset.m;if(m)navigator.clipboard.writeText(m);const fl=e.target.dataset&&e.target.dataset.f;if(fl=="nored"){hideRed=!hideRed;e.target.textContent=hideRed?"Afficher les 🔴":"Masquer les 🔴";load();}else if(fl){flt=fl;load();}});
async function stats(){const d=await (await fetch("/api/stats")).json();const g=await (await fetch("/api/debug")).json();const ln=await (await fetch("/api/learn")).json();const lr=ln.filter(r=>r.avec>=5&&r.sans>=5).map(r=>esc(r.critere)+" : x"+r.med_avec+" contre x"+r.med_sans).join(" · ")||"pas assez de données (5 tokens avec et 5 sans chaque critère)";const l=(k,n)=>d[k].n?`${n} : ${d[k].n} tokens · ${d[k].up}% en hausse · ${d[k].x2}% ≥ x2 · médiane x${d[k].median}`:`${n} : pas encore de données`;document.getElementById("st").innerHTML=`${d.calls} calls<br>${l("mc_1h","1h")}<br>${l("mc_6h","6h")}<br><small>Ce qui marche (1h) : ${lr}</small><br><small>Diagnostic : ${g.mode=="pump"?"Pump.fun seulement (Trending + flux "+(g.ws?g.flux+" reçus":"INACTIF")+")":g.mode=="trending"?"Mode Trending (GeckoTerminal)":"flux Pump.fun "+(g.ws?g.flux+" reçus":"INACTIF")} · Helius ${g.helius?"actif ("+g.helius_jour+" tokens vérifiés aujourd'hui)":"inactif (clé manquante)"} · ${g.vus} vus · ${g.en_attente} en attente · ${g.en_reverif} en revérif · ${Object.entries(g.compteurs).map(([k,v])=>esc(k)+" "+v).join(" · ")}${g.derniere_erreur?" · dernière erreur : "+esc(g.derniere_erreur):""}${g.rej&&g.rej.length?" · derniers écartés : "+esc(g.rej.join(" ; ")):""}</small>`;}
async function wr(){
 const d=await (await fetch("/api/winrate")).json(),t=d.today,y=d.yesterday;
 const w=(n,c)=>n==null?"—":n+" %";
 const tiers=t.tiers.map(x=>"≥ +"+x.gain+" % : <b>"+x.n+"</b>").join(" · ");
 const top=t.top.map((r,i)=>(i+1)+". "+esc(r.symbol)+" +"+r.peak+" %"+(r.now==null?"":" (maintenant "+(r.now>=0?"+":"")+r.now+" %)")).join("<br>");
 document.getElementById("wr").innerHTML=`<b>Winrate du jour : ${w(t.winrate)}</b> (${t.good} bons calls sur ${t.calls}) · bon call = pic ≥ +${d.win_pct} %<br>Calls de plus de 30 min : ${w(t.mature_winrate)} (${t.mature_good}/${t.mature})<br>Classement (gain maximal atteint) : ${tiers}<br>${top?"Meilleurs calls :<br>"+top+"<br>":""}Hier : ${w(y.winrate)} (${y.good}/${y.calls}) · remise à zéro à 00h00 (heure de Paris)`;
}
load();stats();wr();setInterval(load,1000);setInterval(stats,60000);setInterval(wr,3000);
</script></body></html>"""


@app.route("/")
def home():
    return PAGE


if __name__ == "__main__":
    threading.Thread(target=scanner, daemon=True).start()
    if PUMP_FEED or not TRENDING_ONLY:
        threading.Thread(target=pump_feed, daemon=True).start()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
