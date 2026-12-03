"""Decides which pages to check, what is worth an alert, and what to remember between passes.

Nothing here touches Chrome, the network or the clock: everything comes in as arguments, so the
whole decision can be tested with made-up pages.
"""
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from . import stores

DEFAULTS = {
    "want": {"models": ["digital", "disc", "pro"], "bundles": True, "console_only": True, "refurbished": False},
    # List prices in December 2026 were $749.99, $819.99 and $1,099.99. Anything above the ceiling
    # is treated as a reseller's markup and ignored.
    "price_ceiling": {"digital": 800, "disc": 870, "pro": 1150, "bundle_extra": 150},
    "seconds_between_checks": 75,
    "seconds_between_checks_by_store": {},
    "london_drugs_postal_code": "",
    "warn_after_failures": 3,
    "daily_summary_hour": 9,
    "deal_feed": {
        "enabled": True,
        "url": "https://forums.redflagdeals.com/feed/forum/9",
        "seconds_between_checks": 180,
        "must_mention": ["ps5", "playstation 5"],
        "and_one_of": ["console", "slim", "pro", "digital edition", "disc edition", "bundle", "in stock", "restock"],
        "skip_if": ["portal", "headset", "game only"],
    },
}
MIN_CONSOLE_PRICE = 300       # below this a "console" is an accessory that slipped through
MAX_BACKOFF_SECONDS = 900
MAX_STOCK_ALERTS_PER_PASS = 4


def setting(config: dict, *path):
    """config[a][b]... falling back to DEFAULTS."""
    for source in (config, DEFAULTS):
        node = source
        try:
            for key in path:
                node = node[key]
            return node
        except (KeyError, TypeError):
            continue
    raise KeyError(".".join(path))


def store_name(entry: dict) -> str:
    return stores.store_for(entry["url"])[0]


def pages_due(config: dict, state: dict, now: float) -> List[dict]:
    """The configured pages whose store is due for a check (each store has its own pace)."""
    next_check = {name: s.get("next", 0) for name, s in (state.get("stores") or {}).items()}
    return [e for e in config.get("pages", []) if next_check.get(store_name(e), 0) <= now + 5]


def wanted(config: dict, name: str, model: Optional[str] = None, bundle: Optional[bool] = None) -> bool:
    """Is this product one of the models, and the bundle-or-not, that the user asked for?"""
    want = {**DEFAULTS["want"], **(config.get("want") or {})}
    guessed_model, guessed_bundle = stores.classify(name)
    model = model or guessed_model
    bundle = guessed_bundle if bundle is None else bundle
    if model != "any" and model not in want["models"]:
        return False
    return bool(want["bundles"]) if bundle else bool(want["console_only"])


def ceiling_for(config: dict, name: str, entry: dict) -> float:
    if entry.get("max_price"):
        return float(entry["max_price"])
    ceilings = {**DEFAULTS["price_ceiling"], **(config.get("price_ceiling") or {})}
    model, bundle = stores.classify(name)
    model = entry.get("model") if entry.get("model") in ceilings else model
    return float(ceilings.get(model, ceilings["pro"])) + (float(ceilings["bundle_extra"]) if bundle else 0)


def verdict(config: dict, entry: dict, f: stores.Finding) -> Tuple[bool, str]:
    """(worth an alert?, reason). The reason is what the log and `status` show."""
    allow_refurb = bool(setting(config, "want", "refurbished"))
    if f.listed and not stores.is_ps5_console(f.name, allow_refurb):
        return False, "not a PS5 console"
    if not f.in_stock:
        return False, "not in stock"
    if not f.sold_by_store:
        return False, f"sold by a reseller ({f.seller})"
    if not wanted(config, f.name, None if f.listed else entry.get("model"), None if f.listed else entry.get("bundle")):
        return False, "not a model or bundle you asked for"
    if f.price is not None:
        if f.price < MIN_CONSOLE_PRICE:
            return False, f"price ${f.price:,.2f} is too low to be a console"
        top = ceiling_for(config, f.name, {} if f.listed else entry)
        if f.price > top:
            return False, f"price ${f.price:,.2f} is above your ${top:,.0f} ceiling"
    return True, "buyable"


def _price_text(f: stores.Finding) -> str:
    return f"${f.price:,.2f}" if f.price is not None else "price not shown"


def digest(config: dict, state: dict, results: List[Tuple[dict, object]], feed_items: Optional[List[dict]],
           now: float, local: datetime, chrome_error: Optional[str] = None,
           timings: Optional[Dict[str, float]] = None) -> Tuple[List[dict], dict, List[str]]:
    """Turn one pass into alerts, the state to remember, and log lines.

    results: (page entry, list of Findings or an Exception) for every page loaded this pass.
    feed_items: deal-feed threads [{id, title, url}], or None when the feed was not read this pass.
    chrome_error: set when Chrome itself could not be driven (then results is empty).
    """
    alerts: List[dict] = []
    log: List[str] = []
    live_before: Dict[str, dict] = dict(state.get("live") or {})
    live: Dict[str, dict] = {}
    pages: Dict[str, dict] = {u: dict(v) for u, v in (state.get("pages") or {}).items()}
    store_state: Dict[str, dict] = {n: dict(v) for n, v in (state.get("stores") or {}).items()}
    warn_after = int(setting(config, "warn_after_failures"))

    failed = [(e, r) for e, r in results if isinstance(r, Exception)]
    read_ok = [(e, r) for e, r in results if not isinstance(r, Exception)]
    # No internet (waking from sleep, Wi-Fi down): every page fails in the same pass. That is not the
    # stores blocking us, so nothing is counted against them and everything is retried next pass.
    offline = len(failed) >= 3 and not read_ok
    if offline:
        log.append(f"OFFLINE  all {len(failed)} pages failed at once; treating it as no internet. Retrying next pass.")

    # --- Chrome itself ---------------------------------------------------------------------------
    chrome = dict(state.get("chrome") or {})
    if chrome_error:
        chrome["fails"] = chrome.get("fails", 0) + 1
        log.append(f"PROBLEM  Chrome: {chrome_error}")
        if chrome["fails"] >= warn_after and not chrome.get("warned"):
            chrome["warned"] = True
            alerts.append({"kind": "warning", "priority": "normal", "title": "Restock watch cannot control Chrome",
                           "body": f"{chrome_error[:200]}\nNothing that needs Chrome is being checked.", "url": ""})
    elif results:
        if chrome.get("warned"):
            alerts.append({"kind": "ok", "priority": "low", "title": "Restock watch can control Chrome again",
                           "body": "Checks have resumed.", "url": ""})
        chrome = {"fails": 0}

    # --- What each page showed -------------------------------------------------------------------
    stock_alerts: List[dict] = []
    seen_keys = set()
    # A product page is read more carefully than a listing row, so it wins when both show the product.
    direct = {f.key for _, findings in read_ok for f in findings if not f.listed}
    for entry, findings in read_ok:
        page = pages.setdefault(entry["url"], {})
        if page.get("warned"):
            alerts.append({"kind": "ok", "priority": "low",
                           "title": f"Restock watch can read {entry.get('name') or store_name(entry)} again",
                           "body": "That page is being checked again.", "url": entry["url"]})
        page.update({"fails": 0, "warned": False, "last_ok": now})
        for f in findings:
            if f.key in seen_keys or (f.listed and f.key in direct):
                continue  # the same product on two listing pages, or on its own page as well
            seen_keys.add(f.key)
            ok, reason = verdict(config, entry, f)
            log.append(f"{'BUYABLE ' if ok else '   -    '} {f.store:<16} {_price_text(f):>16}  {f.name[:70]}"
                       f"  [{reason}; {'; '.join(f.notes)[:90]}]")
            if not ok:
                continue
            since = live_before.get(f.key, {}).get("since", now)
            live[f.key] = {"name": f.name, "store": f.store, "price": f.price, "url": f.url, "since": since}
            if f.key not in live_before:
                stock_alerts.append({
                    "kind": "stock", "priority": "urgent", "url": f.url,
                    "title": f"IN STOCK at {f.store}: {f.name[:80]}",
                    "body": f"{_price_text(f)} at {f.store}. " + "; ".join(f.notes)})

    if not offline:
        for entry, error in failed:
            page = pages.setdefault(entry["url"], {})
            page["fails"] = page.get("fails", 0) + 1
            label = entry.get("name") or store_name(entry)
            log.append(f"PROBLEM  {label}: {error}")
            if page["fails"] >= warn_after and not page.get("warned"):
                page["warned"] = True
                alerts.append({"kind": "warning", "priority": "normal", "url": entry["url"],
                               "title": f"Restock watch cannot read {label}",
                               "body": f"{page['fails']} checks in a row failed: {str(error)[:160]}\n"
                                       "A restock on that page would be missed until it recovers."})

    # A page that failed (or was not due) keeps what it had, so a hiccup does not cause a repeat alert.
    checked_ok_urls = {e["url"] for e, _ in read_ok}
    for key, item in live_before.items():
        if key not in live and item.get("page") not in checked_ok_urls:
            live[key] = item
    for entry, findings in read_ok:
        for f in findings:
            if f.key in live:
                live[f.key]["page"] = entry["url"]

    if len(stock_alerts) > MAX_STOCK_ALERTS_PER_PASS:
        extra = stock_alerts[MAX_STOCK_ALERTS_PER_PASS:]
        stock_alerts = stock_alerts[:MAX_STOCK_ALERTS_PER_PASS]
        stock_alerts.append({"kind": "stock", "priority": "urgent", "url": extra[0]["url"],
                             "title": f"...and {len(extra)} more in stock",
                             "body": "\n".join(a["title"] for a in extra)})
    alerts = stock_alerts + alerts

    # --- Pacing: each store waits its interval; a store whose pages all failed backs off -----------
    if not offline:
        by_store: Dict[str, List[bool]] = {}
        for entry, r in results:
            by_store.setdefault(store_name(entry), []).append(not isinstance(r, Exception))
        base_default = float(setting(config, "seconds_between_checks"))
        per_store = setting(config, "seconds_between_checks_by_store") or {}
        for name, oks in by_store.items():
            s = store_state.setdefault(name, {})
            base = float(per_store.get(name, base_default))
            if any(oks):
                s.update({"fails": 0, "next": now + base, "last_ok": now, "ok": s.get("ok", 0) + 1})
            else:
                s["fails"] = s.get("fails", 0) + 1
                s["failed"] = s.get("failed", 0) + 1
                s["next"] = now + min(base * 2 ** (s["fails"] - 1), MAX_BACKOFF_SECONDS)

    # --- Deal feed --------------------------------------------------------------------------------
    feed_state = dict(state.get("feed") or {})
    if feed_items is not None:
        feed_cfg = {**DEFAULTS["deal_feed"], **(config.get("deal_feed") or {})}
        seen = list(feed_state.get("seen") or [])
        first_time = "seen" not in feed_state
        for item in feed_items:
            if item["id"] in seen:
                continue
            seen.append(item["id"])
            if not first_time and feed_match(item["title"], feed_cfg):
                alerts.append({"kind": "deal", "priority": "normal", "url": item["url"],
                               "title": "Forum post: " + item["title"][:90], "body": item["title"]})
        feed_state = {"seen": seen[-1500:], "next": now + float(feed_cfg["seconds_between_checks"])}

    # --- Daily summary, so silence means "nothing in stock" and not "the watcher died" -------------
    day = local.date().isoformat()
    counts = dict(state.get("counts") or {"passes": 0, "since": day})
    counts["passes"] = counts.get("passes", 0) + (1 if results or chrome_error else 0)
    summary_day = state.get("summary_day") or day  # first run: start counting, summarise tomorrow
    if local.hour >= int(setting(config, "daily_summary_hour")) and summary_day != day:
        troubled = [e.get("name") or store_name(e) for e in config.get("pages", [])
                    if pages.get(e["url"], {}).get("warned")]
        body = (f"{counts['passes']} passes since the last summary across {len(config.get('pages', []))} pages. "
                + (f"Buyable now: {', '.join(v['name'] for v in live.values())}. " if live else "Nothing buyable. ")
                + (f"Not readable: {', '.join(troubled)}." if troubled else "All pages readable."))
        alerts.append({"kind": "summary", "priority": "low", "title": "Restock watch is running", "body": body, "url": ""})
        counts, summary_day = {"passes": 0, "since": day}, day

    new_state = {"live": live, "pages": pages, "stores": store_state, "chrome": chrome, "feed": feed_state,
                 "counts": counts, "summary_day": summary_day, "last_pass": now,
                 "timings": timings or state.get("timings") or {}}
    return alerts, new_state, log


def feed_match(title: str, feed_cfg: dict) -> bool:
    t = stores.plain(title)

    def has(words):
        return any(stores.has_word(t, stores.plain(w)) for w in words)
    return has(feed_cfg["must_mention"]) and not has(feed_cfg["skip_if"]) and \
        (not feed_cfg.get("and_one_of") or has(feed_cfg["and_one_of"]))


def feed_due(config: dict, state: dict, now: float) -> bool:
    feed_cfg = {**DEFAULTS["deal_feed"], **(config.get("deal_feed") or {})}
    return bool(feed_cfg.get("enabled")) and (state.get("feed") or {}).get("next", 0) <= now + 5
