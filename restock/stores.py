"""Reads what a store page showed and decides what on it can be bought right now.

Each store has its own reader, chosen by the page's web address. A reader takes the page as Chrome
reported it (see chrome.py) and returns one Finding per product on the page. Product pages give
one finding; listing pages (a Best Buy category, a Walmart search) give one per product listed.

Every rule here was written against pages as they looked in early December 2026, almost all of
them while sold out. Stores change their pages without notice. `python3 watch.py snapshot` shows
what each reader sees, which is the starting point for fixing a rule.
"""
import json
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse


class PageProblem(Exception):
    """The page could not be judged: a bot check, an empty page, or stock details that never loaded."""


@dataclass
class Finding:
    store: str
    name: str
    url: str
    in_stock: bool
    price: Optional[float] = None
    sold_by_store: bool = True      # False when a marketplace reseller is the seller
    seller: str = ""
    notes: List[str] = field(default_factory=list)
    listed: bool = False            # True when it came from a listing page, not a page chosen by the user
    unconfirmed: bool = False       # True when "in stock" rests on sold-out wording being absent, which a
                                    # half-loaded page also shows. Alerted only if the next read agrees.

    @property
    def key(self) -> str:
        return f"{self.store}|{self.url}"


# ---------------------------------------------------------------------------------------------
# Shared helpers

BOT_CHECK_WORDS = ("captcha", "are you a human", "verify you are human", "access denied", "robot check",
                   "unusual traffic", "checking your browser", "press & hold", "pardon our interruption",
                   "enter the characters you see", "type the characters you see", "just a moment")
BUY_WORDS = ("add to cart", "add to bag", "add to basket", "buy now")
NOT_A_BUY_BUTTON = ("protection", "warranty", "wish", "gift card")
BUYABLE_SCHEMA_STATES = ("instock", "limitedavailability", "onlineonly", "instoreonly", "preorder")


def money(value) -> Optional[float]:
    """'$1,099.99' -> 1099.99. Numbers pass through. Anything unreadable -> None."""
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(value or ""))
    return float(m.group(0).replace(",", "")) if m else None


def visible_text(page: dict) -> str:
    return page.get("text") or ""


def lines_of(page: dict) -> List[str]:
    return [ln.strip() for ln in visible_text(page).splitlines() if ln.strip()]


def check_loaded(page: dict, store: str) -> str:
    """The page's lower-cased text, or PageProblem if it is a bot check or did not load."""
    low = visible_text(page).lower()
    if any(w in low or w in (page.get("title") or "").lower() for w in BOT_CHECK_WORDS):
        raise PageProblem(f"{store}: the page is a bot check")
    if len(low) < 200:
        raise PageProblem(f"{store}: the page was empty or did not finish loading")
    return low


def offers(page: dict) -> List[dict]:
    """Every offer in the page's structured product data (schema.org JSON-LD)."""
    found: List[dict] = []

    def walk(node):
        if isinstance(node, dict):
            if "availability" in node or "price" in node or "lowPrice" in node:
                found.append(node)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    for block in page.get("structured") or []:
        try:
            walk(json.loads(block))
        except ValueError:
            continue
    return found


def structured_in_stock(page: dict) -> Optional[bool]:
    """True/False from structured data, or None when the page has none."""
    states = [str(o.get("availability", "")).rsplit("/", 1)[-1].lower() for o in offers(page) if o.get("availability")]
    if not states:
        return None
    return any(s in BUYABLE_SCHEMA_STATES for s in states)


def structured_price(page: dict) -> Optional[float]:
    for o in offers(page):
        p = money(o.get("price") if o.get("price") is not None else o.get("lowPrice"))
        if p:
            return p
    return None


def first_console_price(text: str) -> Optional[float]:
    """The first dollar amount of at least $300 in the text: the console's price, not an accessory's."""
    for m in re.finditer(r"\$\s?(\d[\d,]*\.\d\d)", text):
        p = float(m.group(1).replace(",", ""))
        if p >= 300:
            return p
    return None


def page_price(page: dict) -> Optional[float]:
    return structured_price(page) or first_console_price(visible_text(page))


def buy_buttons(page: dict) -> List[Tuple[str, bool]]:
    """(label, enabled) for every add-to-cart style button, in page order."""
    out = []
    for label, enabled in page.get("buttons") or []:
        low = label.lower()
        if any(w in low for w in BUY_WORDS) and not any(w in low for w in NOT_A_BUY_BUTTON):
            out.append((label, bool(enabled)))
    return out


def title_name(page: dict) -> str:
    """A product name from the page title, with the store's suffix removed."""
    title = (page.get("title") or "").strip()
    for cut in (" | ", " : Amazon", " - Walmart", " - Canada Computers", ": Amazon"):
        if cut in title:
            title = title.split(cut)[0]
    return title.strip() or "PS5"


def plain(name: str) -> str:
    """Lower-case with symbols removed, for matching words in product names."""
    return re.sub(r"[^a-z0-9]+", " ", name.lower().replace("®", "").replace("™", "")).strip()


def has_word(text: str, word: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text) is not None


def is_ps5_console(name: str, allow_refurbished: bool = False) -> bool:
    """Is this product a PS5 console (alone or in a bundle), as opposed to a game or an accessory?"""
    n = plain(name)
    if not any(w in n for w in ("playstation 5", "playstation5", "ps5")):
        return False
    if not any(w in n for w in ("console", "digital edition", "disc edition")):
        return False
    if any(w in n for w in ("portal", "remote player", "for ps5 console", "console cover")) or has_word(n, "skin"):
        return False
    if not allow_refurbished and (any(w in n for w in ("refurbished", "open box", "pre owned")) or has_word(n, "used")):
        return False
    return True


def classify(name: str) -> Tuple[str, bool]:
    """(model, is_bundle) from a product name. No 'pro' or 'digital' in the name means the disc console."""
    n = plain(name)
    model = "pro" if has_word(n, "pro") else "digital" if has_word(n, "digital") else "disc"
    return model, any(has_word(n, w) for w in ("bundle", "plus", "pack", "ensemble"))


def _finding(store: str, entry: dict, page: dict, in_stock: bool, notes: Iterable[str],
             price: Optional[float] = None, sold_by_store: bool = True, seller: str = "",
             name: str = "") -> Finding:
    return Finding(store=store, name=name or entry.get("name") or title_name(page), url=entry["url"],
                   in_stock=bool(in_stock), price=price if price is not None else page_price(page),
                   sold_by_store=sold_by_store, seller=seller, notes=list(notes))


MAX_LINES_PER_PRODUCT = 16


def _blocks_by_product(page: dict, link_pattern: str) -> List[Tuple[str, str, List[str]]]:
    """For a listing page: (product name, product url, the text lines belonging to that product).

    Product names come from the page's product links. A product's lines run from the first line
    that equals its name to the first line that equals a different product's name.
    """
    names: Dict[str, str] = {}
    for href, text in page.get("links") or []:
        if re.search(link_pattern, href) and len(text) > 8 and not text.startswith("("):
            names.setdefault(text, href.split("?")[0])
    lines = lines_of(page)
    starts = []
    for n in names:
        # Link text is cut at 160 characters, so a very long name matches the start of its line.
        at = next((i for i, ln in enumerate(lines) if ln == n or (len(n) >= 150 and ln.startswith(n))), None)
        if at is not None:
            starts.append((at, n))
    starts.sort()
    out = []
    for i, (start, name) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(lines)
        # A product's own lines are few; the cap keeps footer text out of the last product's block.
        out.append((name, names[name], lines[start:min(end, start + MAX_LINES_PER_PRODUCT)]))
    return out


# ---------------------------------------------------------------------------------------------
# Store readers

def read_amazon(page: dict, entry: dict) -> List[Finding]:
    """Amazon.ca product page. Only Amazon's own buy box counts: the page is full of other products'
    cart buttons. Checked on a live in-stock page (3 Dec 2026): buy box, price and seller all read."""
    low = check_loaded(page, "Amazon")
    box = page.get("amazon") or {}
    seller = (box.get("seller") or "").strip()
    if not seller:
        m = re.search(r"\bsold by\s*[:\n]?\s*([^\n]{2,60})", visible_text(page), re.I)
        seller = m.group(1).strip() if m else ""
    notes = ["buy box is live" if box.get("cart") else "no buy box"]
    if "currently unavailable" in low:
        notes.append("page says currently unavailable")
    # No seller shown at all: treated as Amazon's own, and the price ceiling does the filtering.
    return [_finding("Amazon", entry, page, bool(box.get("cart")), notes,
                     price=money(box.get("price")) if box.get("price") else None,
                     sold_by_store=("amazon" in seller.lower()) if seller else True,
                     seller=seller or "not shown")]


BESTBUY_SOLD_OUT = ("sold out", "sold out online", "coming soon")
BESTBUY_AVAILABLE = ("available to ship", "available at nearby stores", "available online", "available for", "in stock")


def read_bestbuy(page: dict, entry: dict) -> List[Finding]:
    low = check_loaded(page, "Best Buy")
    if "/product/" not in entry["url"]:
        return _bestbuy_listing(page, entry)
    # Product page. Sold out (3 Dec 2026): structured data says OutOfStock, the first "Add to Cart"
    # and "Pick Up at Store" buttons are disabled, and later enabled cart buttons belong to accessories.
    from_data = structured_in_stock(page)
    carts = buy_buttons(page)
    main_cart_on = bool(carts) and carts[0][1]
    pickups = [on for label, on in (page.get("buttons") or []) if label.lower().startswith("pick up at store")]
    pickup_on = bool(pickups) and bool(pickups[0])
    if from_data is None and not carts and not pickups:
        raise PageProblem("Best Buy: the product page had not loaded its stock section")
    notes = [f"structured data: {'in stock' if from_data else 'out of stock' if from_data is False else 'none'}",
             f"main cart button {'enabled' if main_cart_on else 'disabled'}",
             f"store pickup {'enabled' if pickup_on else 'disabled'}"]
    m = re.search(r"sold and shipped by ([^\n]{2,60})", visible_text(page), re.I)
    seller = m.group(1).strip() if m else ""
    return [_finding("Best Buy", entry, page, bool(from_data) or main_cart_on or pickup_on, notes,
                     sold_by_store=("best buy" in seller.lower()) if seller else True, seller=seller)]


def _bestbuy_listing(page: dict, entry: dict) -> List[Finding]:
    """A Best Buy category or search page. Use the 'Best Buy Only' filter so resellers are left out.
    Sold out (3 Dec 2026): each product's lines include a line reading exactly 'Sold out'."""
    blocks = _blocks_by_product(page, r"/product/")
    if not blocks:
        raise PageProblem("Best Buy: the listing showed no products")
    out, labelled = [], 0
    for name, url, lines in blocks:
        lowered = [ln.lower() for ln in lines]
        sold_out = any(ln in BESTBUY_SOLD_OUT for ln in lowered)
        available = any(ln.startswith(BESTBUY_AVAILABLE) for ln in lowered)
        labelled += sold_out or available
        note = "listing shows sold out" if sold_out else "listing shows it available" if available \
            else "listing shows no sold-out label"
        out.append(Finding("Best Buy", name, url, in_stock=not sold_out,
                           price=first_console_price("\n".join(lines)) or money(next(
                               (ln for ln in lines[1:] if ln.startswith("$")), None)),
                           sold_by_store="marketplace" not in " ".join(lowered),
                           notes=[note], listed=True))
    # The labels arrive after the product names. With none on the page at all, a missing
    # "Sold out" proves nothing, so this is a page that has not finished loading.
    if not labelled:
        raise PageProblem("Best Buy: the listing had not loaded its availability labels")
    return out


def read_walmart(page: dict, entry: dict) -> List[Finding]:
    low = check_loaded(page, "Walmart")
    if "/ip/" not in entry["url"]:
        return _walmart_listing(page, entry)
    # Product page. The page carries dozens of "Add to cart" buttons for other products, so only
    # the structured data is trusted. Resellers are common: read who sells it when shown.
    from_data = structured_in_stock(page)
    if from_data is None:
        raise PageProblem("Walmart: the product page had no stock data")
    m = re.search(r"sold (?:and|&) shipped by\s*\n?\s*([^\n]{2,60})", visible_text(page), re.I) \
        or re.search(r"\bsold by\s*\n?\s*([^\n]{2,60})", visible_text(page), re.I)
    seller = m.group(1).strip() if m else ""
    return [_finding("Walmart", entry, page, from_data,
                     [f"structured data: {'in stock' if from_data else 'out of stock'}"],
                     sold_by_store=("walmart" in seller.lower()) if seller else True,
                     seller=seller or "not shown")]


def _walmart_listing(page: dict, entry: dict) -> List[Finding]:
    """A Walmart category or search page. Filter it to 'Sold & shipped by Walmart' in the browser and
    use that address, or resellers at inflated prices will be listed too.
    Sold out (3 Dec 2026): the product's lines include 'Out of stock'. In stock (seen on other
    products the same day): an 'Add' line and delivery or pickup lines instead."""
    blocks = _blocks_by_product(page, r"/ip/")
    if not blocks:
        raise PageProblem("Walmart: the listing showed no products")
    walmart_only = "seller_name%3awalmart" in entry["url"].lower() or "seller_name:walmart" in entry["url"].lower()
    out = []
    for name, url, lines in blocks:
        joined = "\n".join(lines).lower()
        sold_out = "out of stock" in joined
        offered = "add" in [ln.lower() for ln in lines] or "delivery" in joined or "pickup" in joined
        m = re.search(r"current price \$?(\d[\d,]*\.\d\d)", joined)
        out.append(Finding("Walmart", name, url, in_stock=(not sold_out) and offered,
                           price=float(m.group(1).replace(",", "")) if m else None,
                           sold_by_store=True, seller="Walmart" if walmart_only else "not shown",
                           notes=["listing says out of stock" if sold_out else
                                  "listing offers it" if offered else "listing shows no way to buy"],
                           listed=True))
    return out


def read_costco(page: dict, entry: dict) -> List[Finding]:
    """Costco.ca product page. Stock is shown for the delivery postal code set in the browser.
    Sold out (3 Dec 2026): structured data OutOfStock and 'Delivery Out of Stock' buttons."""
    check_loaded(page, "Costco")
    from_data = structured_in_stock(page)
    carts = [on for _, on in buy_buttons(page)]
    if from_data is None and not carts and "out of stock" not in visible_text(page).lower():
        raise PageProblem("Costco: the stock section had not loaded")
    notes = [f"structured data: {'in stock' if from_data else 'out of stock' if from_data is False else 'none'}",
             "cart button enabled" if any(carts) else "no enabled cart button"]
    return [_finding("Costco", entry, page, bool(from_data) or any(carts), notes)]


def read_staples(page: dict, entry: dict) -> List[Finding]:
    """Staples.ca product page. Its product data says 'available' regardless of stock, and the page
    always has cart buttons for 'similar items', so neither is used. The fulfilment block is read
    instead. Sold out (2 to 7 Dec 2026): an 'Out of Stock' line, a NOTIFY ME button, 'Delivery
    currently unavailable', and '0 in stock' for pickup at the store chosen in the browser.

    A pickup count above zero is positive evidence. Delivery has no wording seen yet for the
    in-stock case, so it is inferred from every sold-out sign being gone. The page fills in those
    signs in stages, and false alerts came from reads taken part way (6 and 7 Dec 2026), so a
    delivery-only verdict is marked unconfirmed and must be seen on two reads in a row."""
    low = check_loaded(page, "Staples")
    if not ("pickup in store" in low or "check other stores" in low or "delivery currently" in low):
        raise PageProblem("Staples: the stock section had not loaded")
    lines = [ln.lower() for ln in lines_of(page)]
    signs = [name for name, there in (
        ("out of stock line", "out of stock" in lines),
        ("notify me button", "notify me" in lines or any(b[0].strip().lower() == "notify me" for b in page.get("buttons") or [])),
        ("delivery unavailable", "delivery currently unavailable" in low),
        ("item unavailable", "this item is unavailable" in low),
        ("out of stock at your store", "out of stock at your store" in low)) if there]
    pickup = re.search(r"(?<![\d.,$])([1-9]\d*) in stock", low)
    delivery = not signs
    found = _finding("Staples", entry, page, bool(delivery or pickup),
                     ["delivery: no sold-out wording on the page" if delivery else "sold-out signs: " + ", ".join(signs[:3]),
                      "pickup at the browser's chosen store: " + (pickup.group(0) if pickup else "none")])
    found.unconfirmed = bool(delivery and not pickup)
    return [found]


def read_ebgames(page: dict, entry: dict) -> List[Finding]:
    """EB Games Canada product page. Sold out (2 Dec 2026): 'Out of Stock' and 'Get notified when
    back in stock', while an 'Add to cart' button stays on the page."""
    low = check_loaded(page, "EB Games")
    notify = "get notified when back in stock" in low
    cart = any(on for _, on in buy_buttons(page))
    if not notify and not cart and "out of stock" not in low:
        raise PageProblem("EB Games: the page had not loaded its stock section")
    return [_finding("EB Games", entry, page, cart and not notify,
                     ["cart button enabled" if cart else "no enabled cart button",
                      "page offers back-in-stock notification" if notify else "no sold-out notice"])]


def london_drugs_stores(text: str) -> Optional[List[Tuple[str, bool]]]:
    """[(store name, has stock)] from London Drugs' store picker, or None if the list is not there.

    The picker reads '5 Stores Nearby', then a block per store that ends with a 'Set Store' button,
    with a 'Not In Stock' line in the blocks that have none (3 Dec 2026).
    """
    m = re.search(r"(\d+) stores? nearby", text, re.I)
    if not m:
        return None
    blocks = re.split(r"\n\s*set store\s*(?:\n|$)", text[m.end():], flags=re.I)[:int(m.group(1))]
    stores = []
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        # The name is the line above the '~ 2.19 km' distance; the first block also starts with a filter label.
        km = next((i for i, ln in enumerate(lines) if re.match(r"~\s*[\d.,]+\s*km", ln, re.I)), 0)
        stores.append((lines[km - 1] if km else lines[0], "not in stock" not in block.lower()))
    return stores or None


def read_londondrugs(page: dict, entry: dict) -> List[Finding]:
    """London Drugs product page. The PS5 is sold in stores only, so there is never a cart button.
    With a postal code configured, the watcher opens the store picker and every nearby store is
    read. Otherwise only the store set in the browser is read ('Not In Stock at My Store')."""
    low = check_loaded(page, "London Drugs")
    stores = london_drugs_stores(visible_text(page))
    if stores is not None:
        have = [name for name, ok in stores if ok]
        note = ("in stock at " + ", ".join(have)) if have else f"none of {len(stores)} nearby stores has it"
        f = _finding("London Drugs", entry, page, bool(have), [note])
        if have:
            f.name += " - " + note
        return [f]
    if "not in stock at my store" in low:
        return [_finding("London Drugs", entry, page, False, ["not in stock at my store (nearby stores not listed)"])]
    if "in stock at my store" in low:
        return [_finding("London Drugs", entry, page, True, ["in stock at my store"])]
    raise PageProblem("London Drugs: no store is set in Chrome and the nearby-store list did not load")


def _visions_listing(page: dict, entry: dict) -> List[Finding]:
    """A Visions search or category page. Seen 3 Dec 2026: each product is a line ending in its
    ten-digit number in brackets, then its price, then a line 'In Stock' only when it can be
    bought. Sold-out products show no stock line at all, so 'In Stock' is required."""
    lines = lines_of(page)
    if not any("results found" in ln.lower() for ln in lines):
        raise PageProblem("Visions: the search results had not loaded")
    links = {}
    for href, _ in page.get("links") or []:
        m = re.search(r"-(\d{9,})(?:[?#]|$)", href)
        if m:
            links.setdefault(m.group(1), href.split("?")[0])
    starts = [(i, m) for i, m in ((i, re.match(r"^(.{8,}?)\s*\((\d{9,})\)$", ln)) for i, ln in enumerate(lines)) if m]
    out = []
    for n, (i, m) in enumerate(starts):
        end = starts[n + 1][0] if n + 1 < len(starts) else len(lines)
        block = lines[i + 1:min(end, i + 6)]
        in_stock = any(ln.lower().startswith("in stock") for ln in block)
        out.append(Finding("Visions", m.group(1).strip(), links.get(m.group(2)) or f"{entry['url']}#{m.group(2)}",
                           in_stock=in_stock, price=money(next((ln for ln in block if ln.startswith("$")), None)),
                           notes=["listing says in stock" if in_stock else "listing shows no in-stock line"],
                           listed=True))
    if not out:
        raise PageProblem("Visions: the search results showed no products")
    return out


def read_visions(page: dict, entry: dict) -> List[Finding]:
    """Visions Electronics product page. Sold out (2 Dec 2026): 'Online Availability: Out of stock'."""
    low = check_loaded(page, "Visions")
    if "/catalogsearch/" in entry["url"] or "search results for" in (page.get("title") or "").lower():
        return _visions_listing(page, entry)
    sold_out = "online availability: out of stock" in low
    cart = any(on for _, on in buy_buttons(page))
    return [_finding("Visions", entry, page, cart and not sold_out,
                     ["online availability: out of stock" if sold_out else "no sold-out line",
                      "cart button enabled" if cart else "no enabled cart button"])]


def read_canadacomputers(page: dict, entry: dict) -> List[Finding]:
    """Canada Computers product page. Sold out (2 Dec 2026): 'Sold out online'."""
    low = check_loaded(page, "Canada Computers")
    sold_out = "sold out online" in low
    cart = any(on for _, on in buy_buttons(page))
    return [_finding("Canada Computers", entry, page, cart and not sold_out,
                     ["sold out online" if sold_out else "no sold-out line",
                      "cart button enabled" if cart else "no enabled cart button"])]


def read_generic(page: dict, entry: dict) -> List[Finding]:
    """Any other store: in stock when structured data says so or an add-to-cart button is enabled.
    Untuned, so expect mistakes; write a reader for the store if you rely on it."""
    store = urlparse(entry["url"]).hostname or "store"
    check_loaded(page, store)
    from_data = structured_in_stock(page)
    cart = any(on for _, on in buy_buttons(page))
    return [_finding(store, entry, page, bool(from_data) or (from_data is None and cart),
                     [f"structured data: {from_data}", "cart button enabled" if cart else "no enabled cart button"])]


READERS: Dict[str, Tuple[str, Callable[[dict, dict], List[Finding]]]] = {
    "amazon.ca": ("Amazon", read_amazon),
    "bestbuy.ca": ("Best Buy", read_bestbuy),
    "walmart.ca": ("Walmart", read_walmart),
    "costco.ca": ("Costco", read_costco),
    "staples.ca": ("Staples", read_staples),
    "ebgames.ca": ("EB Games", read_ebgames),
    "londondrugs.com": ("London Drugs", read_londondrugs),
    "visions.ca": ("Visions", read_visions),
    "canadacomputers.com": ("Canada Computers", read_canadacomputers),
}


def store_for(url: str) -> Tuple[str, Callable[[dict, dict], List[Finding]]]:
    """(store name, reader) for a page address."""
    host = (urlparse(url).hostname or "").lower()
    for domain, pair in READERS.items():
        if host == domain or host.endswith("." + domain):
            return pair
    return host or "store", read_generic


def read(page: dict, entry: dict) -> List[Finding]:
    """Findings for one page. Raises PageProblem when the page cannot be judged."""
    name, reader = store_for(entry["url"])
    shown = page.get("url") or ""
    # A tab can be left on another site (a tab that would not reload, a redirect to somewhere
    # else). Reading one store's page with another store's rules must never produce a verdict.
    if shown.startswith("http") and reader is not read_generic and store_for(shown)[1] is not reader:
        raise PageProblem(f"{name}: the tab was showing a different site ({shown[:60]})")
    return reader(page, entry)
