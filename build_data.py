"""Reads raw/*.json, groups the same product across stores, writes site/data/products.json"""
import json, re, glob
from collections import Counter, defaultdict
from pathlib import Path

# Categories (any part of the name, lower case) that are not grocery/household items.
EXCLUDE = ["fashion", "electronic", "computer", "mobile accessories", "kitchenware", "luggage",
           "magazine", "school", "car interior", "batteries", "loyalty coins", "grilling"]
FUZZY = 0.75  # how similar two names must be (0-1) when barcodes/exact names don't match

# Unified categories. Each listing is tested level by level (sub-category, section, category, product name);
# the first level that matches one of these keyword rules decides, rules are tried in this order.
RULES = [
 ("Frozen Food", r"frozen|ice cream|french fries|pop bar|\bwalls\b|paratha|nuggets"),
 ("Baby Care", r"baby|infant|diaper|formula milk"),
 ("Pet Care", r"\bpet\b"),
 ("Pharmacy & Wellness", r"pharmacy|medicine|herbal|nutrition|supplement|vitamin|lozenge|husk|optical|sexual|contracept"),
 ("Health & Beauty", r"health & beauty|hair|skin|facial|face wash|shampoo|soap|toothpaste|tooth|oral|fragrance|deodorant|makeup|cosmetic|body|feminine|grooming|shaving|razor|sanitary|personal|lotion|moisturi|cream & moist"),
 ("Household & Cleaning", r"laundry|household|cleaning|detergent|bleach|tissue|disposable|air fresh|pest|garbage|toilet|kitchen|insecticide|dishwash|surface|home care"),
 ("Dry Fruits & Nuts", r"dry fruit|dried fruit|nuts|dates"),
 ("Tea & Coffee", r"\btea\b|coffee|whitener"),
 ("Canned & Jarred Food", r"canned|\bjar\b|bottled|olives"),
 ("Breakfast & Spreads", r"spread|\bjam|marmalade|honey"),
 ("Meat & Poultry", r"meat|poultry|beef|mutton|fish|seafood|chicken"),
 ("Vegetables", r"vegetable|vege\b"),
 ("Fruits", r"\bfruits?\b"),
 ("Bakery", r"bakery|bread|\bbun|cake|rusk|muffin|croissant|sandwich|savory"),
 ("Dairy & Eggs", r"dairy|milk|yog|cheese|butter|cream|raita|margarine|\beggs?\b"),
 ("Beverages", r"beverage|juice|drink|soda|water|squash|cordial|syrup|energy|nectar"),
 ("Noodles & Pasta", r"noodle|pasta|macaroni|vermicelli|spaghetti"),
 ("Spices, Sauces & Cooking Needs", r"spice|masala|herb|recipe|pickle|sauce|ketchup|vinegar|dressing|paste|seasoning|mayonnaise|essence|colour|color|baking|cooking mix"),
 ("Breakfast & Spreads", r"cereal|oats|breakfast|spread|jam|honey|marmalade|flakes|dessert|custard"),
 ("Snacks & Confectionery", r"snack|chips|biscuit|wafer|chocolate|candy|candies|gum|jell|marshmallow|nimco|popcorn|cracker|confection|sweet|mint|toffee"),
 ("Staples (Rice, Flour, Oil, Sugar)", r"rice|flour|atta|pulses|grain|sugar|salt|oil|ghee|staples|lentil|daal|sweetener"),
]
RULES = [(c, re.compile(p)) for c, p in RULES]

def classify(category, section, sub, name):
    for text in (sub, section, category, name):
        t = (text or "").lower()
        if not t:
            continue
        for c, rx in RULES:
            if rx.search(t):
                return c
    return "Other"


# Stores' own (house) brands. Their brand word is ignored when matching, so e.g. Imtiaz "Ponam Dal Mash 1000g"
# can be compared with another store's plain or own-brand "Dal Mash 1Kg".
HOUSE = {"imtiaz": {"ponam", "imtiaz"}, "chaseup": {"chase", "up", "chaseup"},
         "spar": {"spar"}, "binhashim": {"bh", "bin", "hashim", "almarwah"}, "kifayah": {"kifayah", "safwa"}}
# Spelling variants of the same word
SYN = {"maash": "mash", "maah": "mash", "masur": "masoor", "musoor": "masoor", "masar": "masoor",
       "mung": "moong", "mong": "moong", "channa": "chana", "chanay": "chana", "kabli": "kabuli", "lobya": "lobia",
       "jeera": "zeera", "dhaniya": "dhania", "chili": "chilli", "chilly": "chilli", "peper": "pepper",
       "ilaichi": "elaichi", "haldi": "turmeric", "aata": "atta", "ata": "atta", "flour": "atta", "chaki": "chakki", "chakky": "chakki", "dal": "daal", "dhal": "daal", "dhall": "daal",
       "sabit": "whole", "sabut": "whole", "sabat": "whole", "sabot": "whole", "saboot": "whole",
       "sela": "sella", "cookin": "cooking", "selah": "sella", "chhilka": "chilka", "dhulli": "dhuli", "chikla": "chilka", "kali": "black", "safaid": "white", "kabuli": "white", "kala": "black", "lal": "red"}

# Soft drinks: the company name (Pepsi, Coca-Cola) is not part of the product; "Pepsi 7Up" is 7Up.
SODA = {"7up", "mirinda", "dew", "pepsi", "sprite", "fanta", "coke", "cola", "coca"}
# Edible oil / ghee: the pack type (bottle, poly bag / pouch, tin) is a different product.
OIL_ED = {"cooking", "canola", "sunflower", "corn", "soya", "soybean", "olive", "vegetable", "mustard", "palm", "banaspati", "ghee", "blended"}
NOT_ED = {"hair", "body", "baby", "massage", "essential", "castor", "skin", "face", "engine", "lotion", "cream", "shampoo"}
PACKW = {"tin", "can", "jerry", "jerrycan", "pouch", "poly", "polybag", "bag", "sachet", "stand", "up", "bottle", "petbottle", "pet", "pillow", "standing"}
PULSES = {"daal", "chana", "lobia", "moong", "masoor", "mash", "rajma", "moth", "arhar"}

UNITS = {"kg": ("g", 1000), "g": ("g", 1), "gm": ("g", 1), "gram": ("g", 1), "grams": ("g", 1),
         "l": ("ml", 1000), "ltr": ("ml", 1000), "litre": ("ml", 1000), "liter": ("ml", 1000),
         "ml": ("ml", 1), "pcs": ("pc", 1), "pc": ("pc", 1), "pieces": ("pc", 1), "piece": ("pc", 1)}
SIZE = re.compile(r"(?:(\d+)\s*x\s*)?(\d+(?:\.\d+)?)[\s-]*(kg|gm|grams|gram|g|ltr|litre|liter|ml|l|pcs|pc|pieces|piece)\b", re.I)
STOP = {"pack", "of", "the", "and", "with", "for", "in", "a", "pcs", "pc", "tetra", "bottle", "pouch", "box", "bag", "packet", "pkt"}


PACK = re.compile(r"\b(\d+)\s*(?:pcs|pc|pieces|piece|packs|pack|s)\b|\bx\s*(\d+)\b")
PLUS = re.compile(r"\s*\+\s*(\d+(?:\.\d+)?)\s*(kg|gm|grams|gram|g|ltr|litre|liter|ml|l)\b", re.I)
RS = re.compile(r"\brs\.?\s*(\d+)")
MULTI = {"twin": 2, "double": 2, "triple": 3}


def parse(name, house=()):
    """-> (name words, first word, size key).
    Size key keeps the pack structure: '120g' (one piece) is NOT the same as '6x20g' (six pieces of 20g)
    or '50g+50g' (two pieces); extras such as price marks, '(Pak)' and 'family' are added to the key."""
    n = name.lower().replace("'", "").replace("\u2019", "")
    n = re.sub(r"\b7\s*-?\s*up\b", "7up", n)
    key, count, parts, unit = "", 1, [], ""
    m = SIZE.search(n)
    if m:
        unit, f = UNITS[m.group(3).lower()]
        count = int(m.group(1) or 1)
        parts = [float(m.group(2)) * f]
        end = m.end()
        while True:  # "50g+50g" = two pieces
            m2 = PLUS.match(n, end)
            if not m2:
                break
            parts.append(float(m2.group(1)) * UNITS[m2.group(2).lower()][1])
            end = m2.end()
        n = n[:m.start()] + " " + n[end:]
        if unit == "pc":  # "6 pcs" is just a count
            count, parts, unit = count * int(parts[0]), [], ""
    rsm = RS.search(n)
    if rsm:
        n = n[:rsm.start()] + " " + n[rsm.end():]
    m = PACK.search(n)
    if m:
        if count == 1:
            count = int(m.group(1) or m.group(2))
        n = n[:m.start()] + " " + n[m.end():]
    for w, c in MULTI.items():
        if re.search(rf"\b{w}\b", n) and count == 1:
            count = c
    if len(parts) > 1:
        key = "+".join(f"{round(p)}{unit}" for p in parts)
    elif parts:
        key = f"{count}x{round(parts[0])}{unit}" if count > 1 else f"{round(parts[0])}{unit}"
    elif count > 1:
        key = f"x{count}"
    if rsm:
        key += f"rs{rsm.group(1)}"
    if re.search(r"\(pak\)", n):  # locally made version, priced differently from the imported one
        key += "pak"
    for w in ("family", "jumbo", "mega", "economy"):  # bigger pack variants
        if re.search(rf"\b{w}\b", n):
            key += w
    n = re.sub(r"\bb-?9\b", " ", n)  # chana variety code "B-9"
    raw_t = re.findall(r"[a-z0-9]+", n)
    own_brand = any(t in house for t in raw_t)  # the store's own brand (Ponam, Chase Up, Spar, Almarwah, ...)
    words = [SYN.get(t, t) for t in raw_t
             if t not in STOP and t not in house and not re.fullmatch(r"\d+mm", t)]
    if {"7up", "mirinda", "dew"} & set(words):  # "Pepsi 7Up" = "7Up", "Pepsi Mirinda" = "Mirinda"
        words = [w for w in words if w != "pepsi"]
    if {"sprite", "fanta"} & set(words):
        words = [w for w in words if w not in ("coca", "cola", "coke")]
    if SODA & set(words):
        words = [w for w in words if w not in ("soft", "drink", "drinks", "carbonated", "pet", "petbottle", "bp")]
    if {"oil", "ghee", "banaspati"} & set(words) and OIL_ED & set(words) and not NOT_ED & set(words):
        if re.search(r"\b(tin|can|jerry\s?can|jerrycan)\b", n):
            pk = "tin"
        elif re.search(r"\b(pouch|poly\s?bag|polybag|bag|sachet|stand\s?up)\b", n):
            pk = "pouch"
        elif re.search(r"\b(bottle|petbottle|pet)\b", n):
            pk = "bottle"
        elif parts:  # not written on the name: large packs are usually tins, small ones bottles (oil) or pouches (ghee)
            big = parts[0] * max(count, 1) > 3000
            pk = "tin" if big else ("pouch" if {"ghee", "banaspati"} & set(words) else "bottle")
        else:
            pk = ""
        if pk:
            key += "|" + pk
        words = [w for w in words if w not in PACKW]
    if own_brand and "rice" in words:  # own-brand rice: the grade word is not a different product ("Ponam Supreme Sela Rice")
        words = [w for w in words if w not in ("supreme", "premium", "special")]
    if set(words) & PULSES:  # grade words that are just the usual quality of a plain daal / pulse
        words = [w for w in words if w not in ("special", "washed", "dhuli", "supreme", "premium")]
    if "mash" in words:  # whole mash is black; "Mash Sabit" = "Black Mash Whole"
        words = [w for w in words if w != "black"]
    if "whole" in words:  # "Daal Masoor Sabit" = "Masoor Whole": the word daal is not a separate product here
        words = [w for w in words if w != "daal"]
    toks = {t[:-1] if len(t) > 3 and t.endswith("s") else t for t in words}
    first = words[0] if words else ""
    if "domex" in words:  # Domex products differ only by size and bottle colour, not by the words each store uses
        green = re.search(r"green|multi\s*-?\s*purpose|surface", n)
        return {"domex", "green" if green else "blue"}, key, "domex"
    return toks, key, first


def resolve_price(it):
    """Bin Hashim lists many items with a main price of 0 but sells them 'Per Unit' and 'Per Pack'.
    We show the pack (carton) price exactly as the store lists it, and keep the per-unit price for a footnote
    (packinfo = [units per carton, price per unit]). If the pack size equals the weight/volume in the name
    (e.g. '1X5 LITRE', uom 5) the pack IS the item, so there is nothing to footnote."""
    u, pk, uom = it.get("unit") or 0, it.get("pack") or 0, it.get("uom") or 0
    if (it["sale"] or it["price"]) > 0 or not (u or pk):
        return
    m = SIZE.search(it["name"].lower())
    written = float(m.group(2)) * int(m.group(1) or 1) if m else 0
    pack_is_item = bool(m) and uom > 1 and abs(written - uom) < 1e-6 and \
        m.group(3).lower() in ("kg", "l", "ltr", "litre", "liter", "pcs", "pc", "pieces", "piece")
    it["price"] = pk or u
    if pk and u and uom > 1 and not pack_is_item:
        it["packinfo"] = [uom, u]


def barcodes(raw):
    return [b for b in re.split(r"[,\s]+", raw or "") if b.isdigit() and 8 <= len(b) <= 14
            and not b.startswith("1000000")]


raw, stores, asof, counts, manual, kgroups = [], [], {}, {}, {}, {}
import datetime, os, zipfile
for zf in sorted(glob.glob("manual/kifayah*_images*.zip")):  # flyer pictures travel as zips so they upload in one step
    Path("site/kifayah").mkdir(parents=True, exist_ok=True)
    zipfile.ZipFile(zf).extractall("site/kifayah")
for zf in sorted(glob.glob("manual/imtiaz_offline_images*.zip")):
    Path("site/imtiaz_offline").mkdir(parents=True, exist_ok=True)
    zipfile.ZipFile(zf).extractall("site/imtiaz_offline")
today = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=5)).strftime("%Y-%m-%d")  # Karachi date
# Online stores come from the daily scrape (raw/); flyer stores are typed in once (manual/) and expire on their own date.
for f in sorted(glob.glob("raw/*.json") + glob.glob("manual/*.json"), key=lambda x: os.path.basename(x)):
    d = json.load(open(f, encoding="utf-8"))
    offline = bool(d.get("offline"))  # flyer prices of a store that is also scraped online: only products the online shop lacks are kept
    if offline:
        if d.get("valid_until") and today > d["valid_until"]:
            print(f"{d['store']}: offline flyer ended {d['valid_until']}, left out")
            continue
        d["store"] += "~off"
        d["scraped_at"] = d["as_of"] = d.get("as_of") or today
    elif f.startswith("manual"):
        if d.get("valid_until") and today > d["valid_until"]:
            print(f"{d['store']}: flyer offers ended {d['valid_until']}, left out")
            continue
        grp = d.get("group", "A")  # a store can have several flyer price sets (A = first flyer; B = second flyer for other branches)
        kgroups[grp] = {"until": d.get("valid_until"), "as_of": d["as_of"]}
        if grp == "A" or d["store"] not in manual:
            manual[d["store"]] = {"until": d.get("valid_until"), "as_of": d["as_of"]}
        d["scraped_at"] = d["as_of"]
    if d["store"] not in stores:  # a second flyer of the same store shares its store number
        stores.append(d["store"])
    asof.setdefault(d["store"], d["scraped_at"])  # when each store was last scraped
    for it in d["items"]:
        if any(x in it["category"].lower() for x in EXCLUDE):
            continue
        resolve_price(it)
        it["store"] = stores.index(d["store"])
        it["grp"] = "" if offline else (d.get("group", "A") if f.startswith("manual") else "")
        it["off"] = offline
        it["note"] = it.get("note") or ""
        if it["grp"] != "B" and not offline:
            counts[d["store"]] = counts.get(d["store"], 0) + 1  # grocery products listed by each store
        it["ucat"] = it.get("ucat") or classify(it["category"], it["section"], it["sub"], it["name"])
        # Spar lists "Daal Moong Chilka" twice without a size: the dearer one is the 1 kg pack, the cheaper one the 500 g pack
        if d["store"] == "spar" and it["name"].strip().lower() == "spar daal moong chilka bag":
            if it.get("sku") == "KES-004487":  # Spar titles it "Chilka" without a size, but the photo shows Daal Moong Sabut (500 g)
                it["name"] = "SPAR Daal Moong Sabut Bag 500Gm"
            else:
                it["name"] += " 1Kg" if (it["sale"] or it["price"]) >= 350 else " 500Gm"
        pname = it.get("match_as") or it["name"]
        if it["ucat"] == "Beverages":
            pname = re.sub(r"\bcans?\b", "tin", pname, flags=re.I)  # beverages: "can" = "tin"
        it["toks"], it["size"], it["first"] = parse(pname, HOUSE.get(d["store"].split("~")[0], ()))  # match_as: the first flyer's name for the same product
        it["own"] = any(t in HOUSE.get(d["store"].split("~")[0], ()) for t in re.findall(r"[a-z0-9]+", it["name"].lower().replace("'", "")))
        raw.append(it)

parent = list(range(len(raw)))
has = [{it["store"]} for it in raw]  # stores present in each group (root)
def find(i):
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i
def union(a, b, force=False):
    ra, rb = find(a), find(b)
    if ra == rb or (has[ra] & has[rb] and not force):  # never merge two listings from the same store
        return
    parent[rb] = ra
    has[ra] |= has[rb]

# image corrections (the store's own photo is wrong): item name -> name of the item whose photo to use
IMG_FROM = {("chaseup", "Chase Up Moong Chilka Daal 1Kg"): "Chase Up Moong Chilka Daal 500Gm"}
for (sk, nm), src in IMG_FROM.items():
    a = [it for it in raw if stores[it["store"]] == sk and it["name"] == nm]
    b = [it for it in raw if stores[it["store"]] == sk and it["name"] == src and it.get("image")]
    if a and b:
        for it in a:
            it["image"] = b[0]["image"]

PKG = re.compile(r"\b(pouch|pouches|bottle|btl|tin|jar|can|tube|sachet|refill|carton|tetra|box|pet)\b", re.I)
def pkg(x):
    # in beverages a "can" and a "tin" are the same packaging
    ws = (m.lower() for m in PKG.findall(x["name"]))
    return frozenset("tin" if (w == "can" and x.get("ucat") == "Beverages") else w for w in ws)

def ratio_ok(a, b):
    pa, pb = a["sale"] or a["price"], b["sale"] or b["price"]
    return pa > 0 and pb > 0 and max(pa, pb) <= 1.5 * min(pa, pb) and pkg(a) == pkg(b)

def sameprod(a, b):
    """Same store, same words, same size: one product listed twice, the lower price is probably a promotion.
    A price about 2x, 3x, 4x... higher is a multi-pack / carton sold under the same name: a different product.
    So: needs a size in the name, and the prices must be within 1.5x of each other."""
    pa, pb = a["sale"] or a["price"], b["sale"] or b["price"]
    # "Softlan 1000ml" and "Softlan Pouch 1000ml" are different products (the unnamed one is usually the bottle)
    return bool(a["size"]) and pa > 0 and pb > 0 and max(pa, pb) <= 1.5 * min(pa, pb) and pkg(a) == pkg(b)

# 1) same barcode, 2) same words + same size
seen = {}
for i, it in enumerate(raw):
    keys = [("bc", b) for b in barcodes(it["barcode"])]
    if it["toks"]:
        keys.append(("nm", frozenset(it["toks"]), it["size"]))
    if it["sku"] and str(it["sku"]) != "0":  # same store, same SKU and same price = the same listing twice
        keys.append(("sku", it["store"], str(it["sku"]), it["sale"] or it["price"]))
    for k in keys:
        if k in seen:  # identical pulses listed twice by one store are the same product
            union(i, seen[k], force=(k[0] == "sku" or (k[0] == "nm" and (((bool(it["toks"] & PULSES) or "|" in it["size"]) and ratio_ok(it, raw[seen[k]])) or sameprod(it, raw[seen[k]])))))
        else:
            seen[k] = i

# 2b) one store listing the same product twice, differing only by a generic word ("Tea", "Pkt"): the same product
SAMEGEN = {"tea", "pack", "packet", "pkt", "pouch", "pouches", "pp"}
sg = {}
for i, it in enumerate(raw):
    t = frozenset(it["toks"] or ()) - SAMEGEN
    if t:
        k = (it["store"], t, it["size"])
        if k in sg:
            if sameprod(it, raw[sg[k]]):
                union(i, sg[k], force=True)
        else:
            sg[k] = i

# 3) similar words, same size
bysize = defaultdict(list)
for i, it in enumerate(raw):
    bysize[it["size"]].append(i)
for size, idx in bysize.items():
    inv = defaultdict(list)
    for i in idx:
        for t in raw[i]["toks"]:
            inv[t].append(i)
    for i in idx:
        a = raw[i]["toks"]
        if len(a) < 2:
            continue
        cand = defaultdict(int)
        for t in a:
            if len(inv[t]) <= 400:  # ignore very common words
                for j in inv[t]:
                    if j > i and raw[j]["store"] != raw[i]["store"]:
                        cand[j] += 1
        for j, c in cand.items():
            b = raw[j]["toks"]
            bj = raw[j]
            fi, fj = raw[i]["first"], bj["first"]
            if c >= 2 and len(a & b) / len(a | b) >= FUZZY and fi[:5] in " ".join(b) and fj[:5] in " ".join(a):
                union(i, j)

# 4) matches the owner confirmed by hand (manual/links/links.json): [{"kifayah": "<flyer name>", "with": [["<store key>", "<listing name>"], ...]}]
if os.path.exists("manual/links/links.json"):
    nz = lambda x: re.sub(r"\s+", " ", x.lower()).strip()
    for L in json.load(open("manual/links/links.json", encoding="utf-8")):
        a = [i for i, it in enumerate(raw) if stores[it["store"]] == "kifayah" and nz(it["name"]) == nz(L["kifayah"])]
        for sk, nm in L["with"]:
            b = [i for i, it in enumerate(raw) if stores[it["store"]] == sk and nz(it["name"]) == nz(nm)]
            if not a or not b:
                print("link not found:", L["kifayah"], "<->", sk, nm)
                continue
            for i in a:
                for j in b:
                    union(i, j)

# 5) a flyer B / C item = the same product as the flyer A (or B) item of that store when the names (or match_as) are the same,
#    or when the words and the size are identical; each branch keeps its own price list
nz2 = lambda x: re.sub(r"\s+", " ", x.lower()).strip()
byname, bykey = {}, {}
for i, it in enumerate(raw):
    if it.get("grp") in ("A", "B"):
        byname.setdefault((it["store"], nz2(it["name"])), i)
        bykey.setdefault((it["store"], frozenset(it["toks"]), it["size"]), i)
for j, it in enumerate(raw):
    if it.get("grp") in ("B", "C"):
        i = byname.get((it["store"], nz2(it.get("match_as") or it["name"])))
        if i is None and it["grp"] == "C":
            i = bykey.get((it["store"], frozenset(it["toks"]), it["size"]))
        if i is not None and i != j:
            union(i, j, force=True)

groups = defaultdict(list)
for i, it in enumerate(raw):
    groups[find(i)].append(it)

FREE = re.compile(r"(?:\+|\bget\b|\bwith\b|\bbuy\b)\s*(?:\d+\S*\s+)?(?:\w+\s+){0,2}free\b|\b\d+\s*(?:gm?|g|ml|ltr|kg|pcs?|'?s)\s+free\b|\bfree\s+(?:gift|stationery|toy|bag|cup|mug|bottle|tumbler|item)\b|\bbonus\s+(?:pack|offer)\b", re.I)
def promo(x):
    """Label for an online listing whose name or description mentions an offer."""
    t = x["name"] + " " + x["note"]
    if FREE.search(t) and not re.search(r"gluten|bpa|bis free|free\s*&", t, re.I):
        return "Free item"
    m = re.search(r"\b(offer|promo\w*|discount\w*|deal)\b", t, re.I)
    return {"offer": "Offer", "deal": "Offer", "discount": "Discount"}.get(m.group(1).lower(), "Promotion") if m else ""
DBG = {"dropped": [], "samestore": []}
products = []
for items in groups.values():
    offs = [i for i in items if i["off"]]
    if offs:  # offline flyer item: keep only if the online shop of the same store does not list the product
        base = {stores[i["store"]].split("~")[0] for i in offs}
        if any(not i["off"] and stores[i["store"]] in base for i in items):
            DBG["dropped"].append([[i["name"], i["sale"] or i["price"]] for i in offs] + [["ONLINE: " + i["name"], i["sale"] or i["price"]] for i in items if not i["off"] and stores[i["store"]] in base])
            items = [i for i in items if not i["off"]]
    best = {}  # one listing per store (and flyer price list): the cheapest available one (a price of 0 means "not available")
    rank = lambda x: ((x["sale"] or x["price"]) <= 0, x["sale"] or x["price"], promo(x) != "Free item")  # lowest price; on a tie, the listing with a free item
    _c = Counter((i["store"], i["grp"]) for i in items)
    if any(v > 1 for v in _c.values()):  # a store listing the same product more than once: keep the lowest price
        DBG["samestore"].append([[stores[i["store"]], i["grp"], i["name"], i["sale"] or i["price"]] for i in items if _c[(i["store"], i["grp"])] > 1])
    for it in items:
        bk = (it["store"], it["grp"])
        if bk not in best or rank(it) < rank(best[bk]):
            best[bk] = it
    rep = max(items, key=lambda x: (stores[x["store"]] not in manual, len(x["name"])))  # flyer names only if no online store lists it
    offers = [[s, o["sku"], o["price"], o["sale"], o["image"], int(o["in_stock"] and (o["sale"] or o["price"]) > 0), o["name"], o.get("path", ""), o.get("packinfo"), o["grp"], "" if (o["grp"] or o["off"]) else promo(o)]
              + ([{k: o[k] for k in ("b", "x", "f") if o.get(k)}] if any(o.get(k) for k in ("b", "x", "f")) else [])  # o[11]: delivery branches that list it (b), where it is out of stock (x), where its offer applies (f)
              for (s, _g), o in sorted(best.items(), key=lambda kv: (kv[0][0], kv[0][1]))]
    brand = rep["brand"] if rep["brand"] not in (0, "0") else ""
    hw = HOUSE.get(stores[rep["store"]], ())
    shown = re.sub(r"^(?:\s*(?:" + "|".join(sorted(hw, key=len, reverse=True)) + r")\b[\s\-]*)+", "", rep["name"], flags=re.I).strip() if hw else rep["name"]
    if any(t in PULSES for t in (rep["toks"] or ())):
        shown = re.sub(r"\b(special|washed|dhuli)\b", "", shown, flags=re.I)
        shown = re.sub(r"\s{2,}", " ", shown).strip()  # "Daal Mash Special 1Kg" -> "Daal Mash 1Kg"
    if "rice" in (rep["toks"] or ()) and any(i.get("own") for i in items):  # own-brand rice: hide the grade word
        shown = re.sub(r"\b(supreme|premium|special)\b", "", shown, flags=re.I)
        shown = re.sub(r"\s{2,}", " ", shown).strip()
    if {"7up", "mirinda", "dew", "sprite", "fanta"} & set(rep["toks"] or ()):  # soft drinks: leave out the company name
        shown = re.sub(r"\b(pepsi|coca[- ]?cola|coca|cola|coke|soft drink|pet ?bottle)\b", "", shown, flags=re.I)
        shown = re.sub(r"\s{2,}", " ", shown).strip()
    pkm = re.search(r"\|(tin|pouch|bottle)$", rep["size"])
    if pkm and not re.search(r"\b(tin|can|pouch|poly|bag|bottle|carton)\b", shown, re.I):  # edible oil: say which pack type this is
        shown += " (" + pkm.group(1).title() + ")"
    if shown.isupper():
        shown = shown.title()  # ALL-CAPS store names read better in title case
    if len(shown) < 3 or brand in ("Ponam", "Spar", "Chase Up", "Spar Pulses", "Spar Vegetable"):
        brand = ""  # a store's own brand is not shown as the product's brand
    ucat = Counter(i["ucat"] for i in items).most_common(1)[0][0]
    pic = next((x[4] for x in offers if x[4]), "")  # a branch price list without photos (Hyderi) borrows the product's photo
    for x in offers:
        if not x[4]:
            x[4] = pic
    products.append([shown if len(shown) >= 3 else rep["name"], brand, rep["size"].split("|")[0], ucat, offers])

# Default order: products sold in the most stores first (4, then 3, 2, 1), A-Z inside each group;
# names that start with a number (7Up) come last inside their group.
# A store with two flyer price sets (groups A and B) appears once in the store list; its offers keep the group in o[9].
uniq = []
for k in stores:
    if k.split("~")[0] not in uniq:
        uniq.append(k.split("~")[0])
for p in products:
    for o in p[4]:
        o[0] = uniq.index(stores[o[0]].split("~")[0])
stores = uniq
products.sort(key=lambda p: (-len({o[0] for o in p[4]}), p[0][:1].isdigit(), p[0].lower()))
if os.environ.get("BUILD_DEBUG"):
    json.dump(DBG, open(os.environ["BUILD_DEBUG"], "w"), ensure_ascii=False)
out = Path("site/data")
out.mkdir(parents=True, exist_ok=True)
stamp = max((json.load(open(f))["scraped_at"] for f in glob.glob("raw/*.json")), default="")
(out / "products.json").write_text(json.dumps(
    {"updated": stamp, "stores": stores, "asof": asof, "counts": counts, "manual": manual, "kgroups": kgroups, "products": products}, separators=(",", ":")), encoding="utf-8")
print(f"{len(raw)} grocery listings -> {len(products)} products; "
      f"{sum(len({o[0] for o in p[4]}) > 1 for p in products)} sold by 2+ stores "
      f"({sum(len(p[4]) > 2 for p in products)} by 3+, {sum(len(p[4]) > 3 for p in products)} by all 4)")

# Table files for Excel / Power BI (rewritten on every run):
#   products_wide.csv = one row per product, one price column per store
#   store_prices.csv  = one row per store price (includes the store SKU)
import csv
names = {"imtiaz": "Imtiaz", "chaseup": "Chase Up", "binhashim": "Bin Hashim", "spar": "Spar", "kifayah": "Kifayah"}
sn = [names.get(k, k) for k in stores]
price = lambda o: o[3] if o[3] else o[2]
with open(out / "products_wide.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["Product", "Brand", "Size", "Category", "Stores listing it"] + sn + ["Lowest price", "Cheapest store", "Highest price", "Gap %"])
    for p in products:
        by = {o[0]: o for o in reversed(p[4])}  # first flyer (A) wins the single Kifayah column
        live = [(price(o), o[0]) for o in p[4] if price(o) > 0 and o[5]] or [(price(o), o[0]) for o in p[4] if price(o) > 0]
        lo, hi = (min(live), max(live)) if live else ((0, 0), (0, 0))
        w.writerow([p[0], p[1], p[2], p[3], len(p[4])] + [price(by[i]) if i in by else "" for i in range(len(stores))]
                   + [lo[0] or "", sn[lo[1]] if live else "", hi[0] or "", round((hi[0] / lo[0] - 1) * 100, 1) if live and lo[0] and len(live) > 1 else ""])
with open(out / "store_prices.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["Product", "Category", "Store", "Store's product name", "SKU", "Regular price", "Sale price", "Price used", "In stock", "Store path", "Price group"])
    for p in products:
        for o in p[4]:
            w.writerow([p[0], p[3], sn[o[0]], o[6], o[1], o[2], o[3] or "", price(o), "Yes" if o[5] else "No", o[7], o[9]])
