"""Daily scraper: writes raw/<store>.json for each store. Run: python scrape.py [store]"""
import json, re, sys, time, datetime
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import requests

# "br" is the main delivery branch (captured with the delivery area set to Bahadurabad, Karachi); "branches" lists
# every Karachi delivery branch of the store. Prices are the same in all of them, but the products listed,
# their stock and some offers differ, so each branch is scanned and the results are merged (see merge()).
STORES = {
    "imtiaz":    {"base": "https://shop.imtiaz.com.pk",      "rest": 55126, "br": 54934, "app": "imtiaz",
                 "branches": {54934: "Korangi Warehouse", 54940: "Global", 54943: "Clifton"}},
    "chaseup":   {"base": "https://www.chaseupgrocery.com",  "rest": 55525, "br": 56119, "app": "chaseup",
                 "branches": {56119: "Johar", 56246: "Sea View", 56247: "Nazimabad"}},
    "binhashim": {"base": "https://www.binhashimonline.pk",  "rest": 55248, "br": 55203, "app": "binhashimpharmacysupermarket"},
    "spar":      {"base": "https://store.spar.pk",           "rest": 54955, "br": 54346, "app": "spar",
                 "branches": {54346: "Sharfabad", 55045: "KDA", 55121: "NNZ", 56242: "DHA"}},
}
DELAY, PER_PAGE, MAX_PAGES = 0.3, 30, 60
# Lists such as "Earn Loyalty Coins" or "Promotions" repeat products that also sit in their real category
COLLECTION = re.compile(r"loyalty|promotion|top selling|best seller|featured|deal|offer|new arrival", re.I)
LOG = []
S = requests.Session()
S.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
})


OFFER_RE = re.compile(r"\b(offer|promo\w*|discount\w*|free|bonus|deal)\b", re.I)

def slug(text, sid):
    """Store page address piece, e.g. 'Pulses & Grains', 40517 -> 'pulses--grains-40517'"""
    return re.sub(r"[^a-z0-9 -]", "", (text or "").lower().strip()).replace(" ", "-") + f"-{sid}"


def pack_info(r):
    """For items whose main price is 0 (Bin Hashim sells them 'Per Unit' or 'Per Pack'):
    -> (price per unit, price per pack, units per pack)"""
    unit = pack = 0.0
    for opt in r.get("dish_options") or []:
        for so in opt.get("dish_sub_options") or []:
            nm = (so.get("name") or "").lower()
            if "unit" in nm:
                unit = float(so.get("price") or 0)
            elif "pack" in nm:
                pack = float(so.get("price") or 0)
    pack = pack or float(r.get("base_price") or 0)
    try:
        uom = int(float(r.get("tp_uom") or 0))
    except ValueError:
        uom = 0
    return unit, pack, uom


def get(url, params):
    base = url.split("/api/")[0]
    S.headers["Referer"] = base + "/"
    params = {**params, "source": ""}
    why = ""
    for attempt in range(4):
        try:
            r = S.get(url, params=params, timeout=40)
            if r.status_code == 200:
                time.sleep(DELAY)
                return r.json().get("data") or []
            why = f"HTTP {r.status_code}: {r.text[:150]!r}"
        except Exception as e:
            why = f"error: {e}"
        time.sleep(2 * (attempt + 1))
    print("   gave up:", url.split("?")[0], "->", why)
    LOG.append(f"FAILED {url.split('?')[0]} {params} -> {why}")
    return []


def scrape(name, cfg, br=None):
    base = cfg["base"]
    br = br or cfg["br"]
    # The stores' API refuses requests without these headers (found by recording the browser).
    S.headers.update({"rest-id": str(cfg["rest"]), "app-name": cfg["app"],
                      "timezone": "Asia/Karachi", "Accept-Language": "en-PK"})
    ids = {"restId": cfg["rest"], "rest_brId": br, "delivery_type": 0}
    items, seen, hidden, pos = [], set(), 0, {}
    for menu in get(f"{base}/api/menu-section", ids):
        for sec in menu.get("section", []):
            secs = get(f"{base}/api/sub-section", {**ids, "sectionId": sec["id"]})
            LOG.append(f"SECTION {menu.get('name')} > {sec.get('name')} (id {sec['id']}): "
                       f"{sum(len(x.get('dish_sub_sections', [])) for x in secs)} sub-sections")
            for sec2 in secs:
                for sub in sec2.get("dish_sub_sections", []):
                    before = len(items)
                    for page in range(1, MAX_PAGES + 1):
                        rows = get(f"{base}/api/items-by-subsection", {
                            **ids, "sub_section_id": sub["id"], "page_no": page,
                            "per_page": PER_PAGE, "start": (page - 1) * PER_PAGE, "limit": PER_PAGE})
                        for r in rows:  # first seen in a promotion list? use the real category once we meet it
                            k = pos.get(r["id"])
                            if k is not None and COLLECTION.search(items[k]["category"]) \
                                    and not COLLECTION.search(menu.get("name") or ""):
                                items[k].update(category=menu.get("name", ""), section=sec.get("name", ""),
                                                sub=sub.get("name", ""),
                                                path="/catalog/" + "/".join([slug(menu.get("name"), menu.get("id")),
                                                    slug(sec.get("name"), sec["id"]), slug(sub.get("name"), sub["id"])]))
                        new = [r for r in rows if r["id"] not in seen]
                        if not new:
                            break
                        for r in new:
                            seen.add(r["id"])
                            price = float(r.get("price") or 0)
                            disc = float(r.get("discount_price") or 0)
                            bs = r.get("dish_branch_status")
                            if bs:  # the branch's own settings decide the price and whether the item is listed
                                if str(bs.get("status")) != "1":
                                    hidden += 1  # not active at this branch: the store's website does not list it
                                    continue
                                if float(bs.get("price") or 0) > 0:
                                    price = float(bs["price"])
                                if bs.get("price_overrided"):
                                    disc = float(bs.get("discount_price") or 0)
                            desc = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(r.get("description") or "")))
                            om = OFFER_RE.search(desc)  # keep only the part of the description that mentions an offer
                            note = desc[max(0, om.start() - 60):om.end() + 100].strip() if om else ""
                            u, pk, uom = pack_info(r) if price <= 0 and disc <= 0 else (0, 0, 0)
                            items.append({
                                "id": r["id"], "sku": r.get("tp_deal_code") or "",
                                "barcode": r.get("tp_product_code") or "",
                                "name": (r.get("name") or "").strip(), "brand": r.get("brand_name") or "",
                                "price": price, "sale": disc if 0 < disc < price else 0,
                                "image": r.get("img_url") or "",
                                "in_stock": bool(r.get("availability")),
                                **({"note": note} if note else {}),
                                **({"unit": u, "pack": pk, "uom": uom} if price <= 0 and disc <= 0
                                   and (u or pk) else {}),
                                "category": menu.get("name", ""), "section": sec.get("name", ""),
                                "sub": sub.get("name", ""),
                                "path": "/catalog/" + "/".join([slug(menu.get("name"), menu.get("id")),
                                        slug(sec.get("name"), sec["id"]), slug(sub.get("name"), sub["id"])]),
                            })
                            pos[r["id"]] = len(items) - 1
                    LOG.append(f"   sub {sub.get('name')} (id {sub['id']}): {len(items) - before} items")
                    pass
    LOG.append(f"HIDDEN (not active at branch {br}, left out): {hidden}")
    print(f"   {name}/{br}: {hidden} items left out because they are not active at this branch")
    return items


def merge(name, cfg, results):
    """results: {branch id: items scraped at that branch}. The main branch's list is the base; every item gets
       b = branches that list it (only when not all), x = branches where it is listed but out of stock,
       f = branches where its offer applies (only when it differs). Products listed only at other branches are added."""
    ok = [b for b in cfg["branches"] if len(results.get(b, [])) >= 50]
    main = cfg["br"]
    key = lambda it: it["id"]  # the same item has the same id in every branch (SKUs repeat within a branch)
    has_offer = lambda it: bool(it.get("note")) or it["sale"] > 0
    merged, idx = [], {}
    for b in [main] + [x for x in ok if x != main]:
        for it in results[b]:
            k = key(it)
            if k not in idx:
                idx[k] = len(merged)
                merged.append({**it, "_at": {}})
            m = merged[idx[k]]
            m["_at"][b] = it
            if not m.get("note") and it.get("note"):
                m["note"] = it["note"]
            if not m["sale"] and it["sale"]:
                m["sale"] = it["sale"]
    for m in merged:
        at = m.pop("_at")
        listed = sorted(at)
        stock = [b for b in listed if at[b]["in_stock"]]
        m["in_stock"] = bool(stock)
        if len(listed) < len(ok):
            m["b"] = listed
        oos = [b for b in listed if b not in stock]
        if oos and stock:
            m["x"] = oos
        off = [b for b in listed if has_offer(at[b])]
        if off and len(off) < len(listed):
            m["f"] = off
    return merged, ok


def run_store(name, cfg):
    S.headers.update({"rest-id": str(cfg["rest"]), "app-name": cfg["app"],
                      "timezone": "Asia/Karachi", "Accept-Language": "en-PK"})
    brs = list(cfg.get("branches") or {cfg["br"]: ""})
    if len(brs) == 1:
        return scrape(name, cfg), {cfg["br"]: cfg.get("branches", {}).get(cfg["br"], "")}
    with ThreadPoolExecutor(max_workers=len(brs)) as ex:  # all branches at the same time
        futs = {b: ex.submit(scrape, name, cfg, b) for b in brs}
        results = {b: f.result() for b, f in futs.items()}
    for b in brs:
        LOG.append(f"BRANCH {b} {cfg['branches'][b]}: {len(results[b])} items")
    if len(results.get(cfg["br"], [])) < 50:
        return results.get(cfg["br"], []), {}
    items, ok = merge(name, cfg, results)
    LOG.append(f"MERGED: {len(items)} items; branches kept: {ok}")
    return items, {b: cfg["branches"][b] for b in ok}


if __name__ == "__main__":
    Path("raw").mkdir(exist_ok=True)
    todo = sys.argv[1:] or list(STORES)
    for name in todo:
        print("==", name)
        LOG.clear()
        items, branches = run_store(name, STORES[name])
        Path("raw").mkdir(exist_ok=True)
        Path(f"raw/{name}_log.txt").write_text("\n".join(LOG), encoding="utf-8")
        if len(items) < 50:  # protect yesterday's data if a store blocks us
            print(f"   only {len(items)} items - not saving {name}")
            continue
        Path(f"raw/{name}.json").write_text(json.dumps({
            "store": name, "scraped_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "branches": {str(k): v for k, v in branches.items()}, "items": items}), encoding="utf-8")
        print(f"   saved {len(items)} items")
