"""Daily scraper: writes raw/<store>.json for each store. Run: python scrape.py [store]"""
import json, re, sys, time, datetime
from pathlib import Path
import requests

# Branch ids were captured with the delivery area set to Bahadurabad, Karachi.
STORES = {
    "imtiaz":    {"base": "https://shop.imtiaz.com.pk",      "rest": 55126, "br": 54934, "app": "imtiaz"},
    "chaseup":   {"base": "https://www.chaseupgrocery.com",  "rest": 55525, "br": 56119, "app": "chaseup"},
    "binhashim": {"base": "https://www.binhashimonline.pk",  "rest": 55248, "br": 55203, "app": "binhashimpharmacysupermarket"},
    "spar":      {"base": "https://store.spar.pk",           "rest": 54955, "br": 54346, "app": "spar"},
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


def scrape(name, cfg):
    base = cfg["base"]
    # The stores' API refuses requests without these headers (found by recording the browser).
    S.headers.update({"rest-id": str(cfg["rest"]), "app-name": cfg["app"],
                      "timezone": "Asia/Karachi", "Accept-Language": "en-PK"})
    ids = {"restId": cfg["rest"], "rest_brId": cfg["br"], "delivery_type": 0}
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
                    print(f"   {name}: {len(items)} items so far ({sub.get('name')})", flush=True)
    LOG.append(f"HIDDEN (not active at this branch, left out): {hidden}")
    print(f"   {name}: {hidden} items left out because they are not active at this branch")
    return items


if __name__ == "__main__":
    Path("raw").mkdir(exist_ok=True)
    todo = sys.argv[1:] or list(STORES)
    for name in todo:
        print("==", name)
        LOG.clear()
        items = scrape(name, STORES[name])
        Path("raw").mkdir(exist_ok=True)
        Path(f"raw/{name}_log.txt").write_text("\n".join(LOG), encoding="utf-8")
        if len(items) < 50:  # protect yesterday's data if a store blocks us
            print(f"   only {len(items)} items - not saving {name}")
            continue
        Path(f"raw/{name}.json").write_text(json.dumps({
            "store": name, "scraped_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "items": items}), encoding="utf-8")
        print(f"   saved {len(items)} items")
