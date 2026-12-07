"""Tests for the store readers and the alert decisions. No Chrome and no network needed:

    python3 -m unittest discover -s tests

The page fixtures are written by hand to match what each store's page showed in early December 2026.
"""
import json
import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from restock import chrome, engine, feed, notify, stores  # noqa: E402

FILLER = "PlayStation 5 console. " * 12   # real pages are long; readers treat very short pages as not loaded


def page(text="", buttons=(), structured=(), links=(), title="PS5", amazon=None):
    return {"url": "", "title": title, "text": FILLER + "\n" + text,
            "buttons": [list(b) for b in buttons], "structured": [json.dumps(s) for s in structured],
            "links": [list(link) for link in links], "amazon": amazon or {}}


def offer(state, price):
    return {"@type": "Product", "offers": {"price": price, "availability": "https://schema.org/" + state}}


def entry(url, name="PS5 Digital (store)", **more):
    return {"url": url, "name": name, **more}


class Readers(unittest.TestCase):
    def one(self, url, pg, name="PS5 Digital (store)"):
        found = stores.read(pg, entry(url, name))
        self.assertEqual(len(found), 1)
        return found[0]

    def test_store_is_recognised_from_the_address(self):
        self.assertEqual(stores.store_for("https://www.bestbuy.ca/en-ca/product/x/1")[0], "Best Buy")
        self.assertEqual(stores.store_for("https://www.londondrugs.com/products/x/p/L1")[0], "London Drugs")
        self.assertEqual(stores.store_for("https://shop.example.com/ps5")[1], stores.read_generic)

    def test_bot_checks_and_empty_pages_are_problems_not_verdicts(self):
        with self.assertRaises(stores.PageProblem):
            stores.read(page("Please verify you are human"), entry("https://www.visions.ca/x"))
        with self.assertRaises(stores.PageProblem):
            stores.read({"text": "", "buttons": []}, entry("https://www.ebgames.ca/x"))

    def test_a_tab_on_the_wrong_site_is_a_problem(self):
        pg = page("$749.99\nIn stock", [("Add to cart", True)])
        pg["url"] = "https://www.costco.ca/p/-/something/1"
        with self.assertRaises(stores.PageProblem):
            stores.read(pg, entry("https://www.ebgames.ca/shop/x-1"))
        pg["url"] = "https://www.ebgames.ca/shop/x-1?attribute_values=1"
        self.assertTrue(stores.read(pg, entry("https://www.ebgames.ca/shop/x-1"))[0].in_stock)

    def test_half_loaded_pages_are_problems(self):
        # Seen on a first run: names and prices on screen, stock labels not there yet.
        listing = "https://www.bestbuy.ca/en-ca/category/ps5-consoles/17583383?path=bestbuyonly"
        text = "5 results\nPlayStation 5 Slim 1TB Console\n(2,112)\n$819.99\n$819.99\nPlayStation 5 Pro Console\n$1,099.99\nEnd of results"
        links = [("https://www.bestbuy.ca/en-ca/product/playstation-5-slim-1tb-console/19446111", "PlayStation 5 Slim 1TB Console"),
                 ("https://www.bestbuy.ca/en-ca/product/playstation-5-pro-console/19492009", "PlayStation 5 Pro Console")]
        for url, pg in ((listing, page(text, links=links)),
                        ("https://www.bestbuy.ca/en-ca/product/playstation-5-pro-console/19492009", page("Menu\nShop", [("Menu", True)])),
                        ("https://www.ebgames.ca/shop/x-1", page("PlayStation 5 Pro")),
                        ("https://www.ebgames.ca/shop/x-1", page("Verifying", title="Just a moment..."))):
            with self.assertRaises(stores.PageProblem):
                stores.read(pg, entry(url))

    def test_bestbuy_product_page(self):
        url = "https://www.bestbuy.ca/en-ca/product/playstation-5-slim-1tb-console/19446111"
        sold_out = page("Sold and shipped by Best Buy\n$819.99\nSold out in nearby stores",
                        [("Add to Cart", False), ("Add to Cart", False), ("Pick Up at Store", False),
                         ("Add to Cart", True), ("Add to Cart", True)],          # the enabled ones are accessories
                        [offer("OutOfStock", 819.99)])
        f = self.one(url, sold_out)
        self.assertEqual((f.in_stock, f.price, f.sold_by_store), (False, 819.99, True))
        restocked = page("Sold and shipped by Best Buy\n$819.99", [("Add to Cart", True)], [offer("InStock", 819.99)])
        self.assertTrue(self.one(url, restocked).in_stock)
        pickup_only = page("Sold and shipped by Best Buy\n$819.99",
                           [("Add to Cart", False), ("Pick Up at Store", True)], [offer("OutOfStock", 819.99)])
        self.assertTrue(self.one(url, pickup_only).in_stock)
        reseller = page("Sold and shipped by Galaxy Gadgets\n$1,799.99", [("Add to Cart", True)], [offer("InStock", 1799.99)])
        self.assertFalse(self.one(url, reseller).sold_by_store)

    def test_bestbuy_listing_page(self):
        url = "https://www.bestbuy.ca/en-ca/category/ps5-consoles/17583383?path=bestbuyonly"
        text = ("5 results\nBest Buy Only\nPlayStation 5 Slim 1TB Console\n(2,112)\n$819.99\n$819.99\nPlus $4.15 in EHF\nSold out\n"
                "Certified Refurbished - PlayStation 5 Slim 1TB Console\n(9)\n$699.99\n$699.99\nSold out\n"
                "PlayStation 5 Pro Console\n(5,579)\n$1099.99\n$1,099.99\nAvailable to ship\nEnd of results\nCategories")
        links = [("https://www.bestbuy.ca/en-ca/product/playstation-5-slim-1tb-console/19446111", "PlayStation 5 Slim 1TB Console"),
                 ("https://www.bestbuy.ca/en-ca/product/playstation-5-slim-1tb-console/19446111?icmp=reviews#reviews", "(2,112)"),
                 ("https://www.bestbuy.ca/en-ca/product/certified-refurbished-playstation-5-slim-1tb-console/19970410",
                  "Certified Refurbished - PlayStation 5 Slim 1TB Console"),
                 ("https://www.bestbuy.ca/en-ca/product/playstation-5-pro-console/19492009", "PlayStation 5 Pro Console")]
        found = stores.read(page(text, links=links), entry(url, "Best Buy PS5 consoles"))
        self.assertEqual([(f.name, f.in_stock, f.price) for f in found],
                         [("PlayStation 5 Slim 1TB Console", False, 819.99),
                          ("Certified Refurbished - PlayStation 5 Slim 1TB Console", False, 699.99),
                          ("PlayStation 5 Pro Console", True, 1099.99)])
        self.assertTrue(all(f.listed for f in found))
        self.assertTrue(found[2].url.endswith("/19492009"))
        with self.assertRaises(stores.PageProblem):
            stores.read(page("0 results"), entry(url))

    WALMART_LISTING = ("Online shopping at Walmart Canada(3)\nPlayStation Portal™ Remote Player\nAdd\n$31996\ncurrent price $319.96\n"
                       "PlayStation Portal™ Remote Player\nFree delivery, today\n"
                       "PlayStation®5 Disc Console Slim – 1TB PLUS 007 First Light (PlayStation 5), Bundle\n$90496\n"
                       "current price $904.96\nPlayStation®5 Disc Console Slim – 1TB PLUS 007 First Light (PlayStation 5), Bundle\n{status}\n"
                       "PlayStation®5 Digital Edition – 825GB\n$74996\ncurrent price $749.96\nPlayStation®5 Digital Edition – 825GB\n"
                       "Out of stock\nYour data, your choice\nFree delivery and pickup information")
    WALMART_LINKS = [("https://www.walmart.ca/en/ip/PlayStation-Portal-Remote-Player/6000207131736?classType=REGULAR",
                      "PlayStation Portal™ Remote Player"),
                     ("https://www.walmart.ca/en/ip/PlayStation-5-Disc-Console-Slim-Bundle/2SSA764TF8A9?classType=REGULAR",
                      "PlayStation®5 Disc Console Slim – 1TB PLUS 007 First Light (PlayStation 5), Bundle"),
                     ("https://www.walmart.ca/en/ip/PlayStation-5-Digital-Edition/ABC123", "PlayStation®5 Digital Edition – 825GB")]

    def test_walmart_listing_page(self):
        url = "https://www.walmart.ca/en/shop/ps5-consoles/2351952797394?facet=pgls_mp_seller_name%3AWalmart"
        sold = stores.read(page(self.WALMART_LISTING.format(status="Out of stock"), links=self.WALMART_LINKS), entry(url))
        self.assertEqual([(f.in_stock, f.price) for f in sold], [(True, 319.96), (False, 904.96), (False, 749.96)])
        live = stores.read(page(self.WALMART_LISTING.format(status="Add\nFree delivery, tomorrow"), links=self.WALMART_LINKS),
                           entry(url))
        self.assertEqual([f.in_stock for f in live], [True, True, False])
        self.assertEqual(live[1].seller, "Walmart")
        self.assertEqual(live[1].url, "https://www.walmart.ca/en/ip/PlayStation-5-Disc-Console-Slim-Bundle/2SSA764TF8A9")

    def test_walmart_product_page_trusts_structured_data_only(self):
        url = "https://www.walmart.ca/en/ip/6000208547598"
        other_products = [("Add to cart - PlayStation 5 Pro 2TB SSD", True)] * 6
        f = self.one(url, page("$1,099.96", other_products, [offer("OutOfStock", 1099.96)], title="PlayStation®5 Pro Console - Walmart.ca"),
                     name="PS5 Pro (Walmart)")
        self.assertFalse(f.in_stock)
        f = self.one(url, page("Sold and shipped by\nAlwaysTech\n$2,589.96", other_products, [offer("InStock", 2589.96)]))
        self.assertEqual((f.in_stock, f.sold_by_store, f.seller), (True, False, "AlwaysTech"))
        f = self.one(url, page("Sold and shipped by\nWalmart\n$1,099.96", [], [offer("InStock", 1099.96)]))
        self.assertEqual((f.in_stock, f.sold_by_store), (True, True))
        with self.assertRaises(stores.PageProblem):
            stores.read(page("still loading"), entry(url))

    def test_costco_product_page(self):
        url = "https://www.costco.ca/p/-/playstation-5-bundle/4201007419"
        sold = page("$874.99\nOut of Stock\nItem out of stock for delivery at A1A 1A1.",
                    [("Delivery Out of Stock", True)], [offer("OutOfStock", 874.99)])
        self.assertEqual((self.one(url, sold).in_stock, self.one(url, sold).price), (False, 874.99))
        live = page("$874.99\nDelivery", [("Add to Cart", True)], [offer("InStock", 874.99)])
        self.assertTrue(self.one(url, live).in_stock)

    STAPLES_SOLD = ("Out of Stock\nNOTIFY ME\nSimilar item available for delivery\n1 available\nAdd to Cart\n"
                    "Delivery currently unavailable\nOut of stock at your store\nPickup in store at 1 Main Street\n"
                    "Check other stores\n0 in stock\nOh no, this item is unavailable.\n$749.99")

    def test_staples_reads_the_fulfilment_block(self):
        url = "https://www.staples.ca/products/3140351-en-sony-playstation-5-digital-edition-console"
        # As seen sold out: cart buttons for similar items are live, and the pickup wording varies by store.
        sold = page(self.STAPLES_SOLD, [("NOTIFY ME", False), ("Add to Cart", True), ("Add to Cart", True)])
        self.assertFalse(self.one(url, sold).in_stock)
        pickup = page("$749.99\nDelivery currently unavailable\nPickup in store at 1 Main Street\n3 in stock")
        f = self.one(url, pickup)
        self.assertEqual((f.in_stock, f.unconfirmed), (True, False), "a pickup count is positive evidence")
        with self.assertRaises(stores.PageProblem):
            stores.read(page("$749.99\nAdd to Cart", [("Add to Cart", True)]), entry(url))

    def test_staples_delivery_is_weak_evidence(self):
        url = "https://www.staples.ca/products/3140351-en-sony-playstation-5-digital-edition-console"
        delivery = page("$749.99\nPickup in store at 1 Main Street\nCheck other stores\n0 in stock", [("Add to Cart", True)])
        f = self.one(url, delivery)
        self.assertEqual((f.in_stock, f.unconfirmed), (True, True), "no sold-out wording: held for a second read")
        # Part way through loading: the pickup line is there, the delivery line is not, the rest is.
        for missing in ("Delivery currently unavailable\n", "Oh no, this item is unavailable.\n"):
            half = page(self.STAPLES_SOLD.replace(missing, ""), [("NOTIFY ME", False), ("Add to Cart", True)])
            self.assertFalse(self.one(url, half).in_stock, "any one sold-out sign is enough")

    def test_ebgames_visions_canadacomputers(self):
        eb = "https://www.ebgames.ca/shop/playstation-5-digital-edition-slim-120914"
        self.assertFalse(self.one(eb, page("$749.99\nOut of Stock\nGet notified when back in stock", [("Add to cart", True)])).in_stock)
        self.assertTrue(self.one(eb, page("$749.99\nIn stock", [("Add to cart", True)])).in_stock)
        vi = "https://www.visions.ca/playstation-5-digital-edition"
        self.assertFalse(self.one(vi, page("$749.99\nOnline Availability: Out of stock")).in_stock)
        self.assertTrue(self.one(vi, page("$749.99\nOnline Availability: In stock", [("Add to Cart", True)])).in_stock)
        cc = "https://www.canadacomputers.com/en/playstation/247955/x.html"
        self.assertFalse(self.one(cc, page("$749.99\nSold out online\nSold Out at All Locations", [("Pickup", True)])).in_stock)
        self.assertTrue(self.one(cc, page("$749.99\nAvailable online", [("Add to Cart", True)])).in_stock)

    def test_visions_search_page(self):
        url = "https://www.visions.ca/catalogsearch/result?q=PlayStation%205"
        text = ("Search results for: 'PlayStation 5'\n1-4out of4results found\nSORT BY\nRelevance\n"
                "Pulse Wireless Headset PlayStation5 - Midnight Black (1000053474)\n$139.99\nIn Stock\nFree Shipping\n"
                "PlayStation 5 Slim Digital Edition 825GB Console (1000049898)\n$749.99\nFree Shipping\n"
                "PlayStation 5 Pro Console (1000050805)\n$1,099.99\n{pro}Free Shipping\n1\nFREE Shipping On Orders Over $35*")
        links = [("https://www.visions.ca/playstation-5-pro-console-1000050805", "PlayStation 5 Pro Console (1000050805)")]
        sold = stores.read(page(text.format(pro=""), links=links, title="Search results for: 'PlayStation 5' | Visions"), entry(url))
        self.assertEqual([(f.name, f.in_stock, f.price) for f in sold],
                         [("Pulse Wireless Headset PlayStation5 - Midnight Black", True, 139.99),
                          ("PlayStation 5 Slim Digital Edition 825GB Console", False, 749.99),
                          ("PlayStation 5 Pro Console", False, 1099.99)])
        self.assertEqual(sold[2].url, "https://www.visions.ca/playstation-5-pro-console-1000050805")
        self.assertTrue(sold[1].url.endswith("#1000049898"), "no link found: the search page itself, marked with the number")
        self.assertFalse(engine.verdict(CONFIG, entry(url), sold[0])[0], "the headset is in stock but is not a console")
        live = stores.read(page(text.format(pro="In Stock\n"), links=links), entry(url))
        self.assertEqual(engine.verdict(CONFIG, entry(url), live[2]), (True, "buyable"))
        with self.assertRaises(stores.PageProblem):
            stores.read(page("Search results for: 'PlayStation 5'"), entry(url))

    LD_PICKER = ("Select Store\nFind a Store Near You\nSEARCH STORES\n3 Stores Nearby\nAvailable for pickup today\n"
                 "Harbour Centre\n~ 2.19 km\n100 Example Street\n(250) 555-0100\nMore Info\nDirections\n{a}\nIn-Store Pickup\nSet Store\n"
                 "Hillside\n~ 4.84 km\n200 Example Road\nMore Info\nDirections\n{b}\nIn-Store Pickup\nSet Store\n"
                 "Uptown\n~ 5.56 km\nNot In Stock\nSet Store\n"
                 "Sold In Stores Only\nAvailability:\nNot In Stock at My Store\n$749.99")

    def test_london_drugs_reads_every_nearby_store(self):
        url = "https://www.londondrugs.com/products/sony-playstation-5-digital-edition-slim/p/L2533235"
        none = self.one(url, page(self.LD_PICKER.format(a="Not In Stock", b="Not In Stock")), name="PS5 Digital (London Drugs)")
        self.assertEqual((none.in_stock, none.price, none.notes), (False, 749.99, ["none of 3 nearby stores has it"]))
        some = self.one(url, page(self.LD_PICKER.format(a="Not In Stock", b="In Stock")), name="PS5 Digital (London Drugs)")
        self.assertTrue(some.in_stock)
        self.assertEqual(some.name, "PS5 Digital (London Drugs) - in stock at Hillside")
        self.assertEqual([n for n, _ in stores.london_drugs_stores(page(self.LD_PICKER.format(a="x", b="y"))["text"])],
                         ["Harbour Centre", "Hillside", "Uptown"])

    def test_london_drugs_without_the_picker(self):
        url = "https://www.londondrugs.com/products/x/p/L1"
        self.assertFalse(self.one(url, page("Sold In Stores Only\nNot In Stock at My Store\n$749.99")).in_stock)
        self.assertTrue(self.one(url, page("Sold In Stores Only\nIn Stock at My Store\n$749.99")).in_stock)
        with self.assertRaises(stores.PageProblem):
            stores.read(page("Sold In Stores Only\nSet your store to see product availability"), entry(url))

    def test_amazon_uses_its_own_buy_box(self):
        url = "https://www.amazon.ca/dp/B0FRGMYJMG"
        noise = [("Add to Cart", True), ("Add all 3 to Cart", True)]   # other products' buttons are always there
        gone = self.one(url, page("Currently unavailable.", noise, amazon={"cart": False, "price": "", "seller": ""}))
        self.assertFalse(gone.in_stock)
        live = self.one(url, page("In Stock", noise, amazon={"cart": True, "price": "$749.99", "seller": "Shipper / Seller Amazon.ca"}))
        self.assertEqual((live.in_stock, live.price, live.sold_by_store), (True, 749.99, True))
        resold = self.one(url, page("In Stock", noise, amazon={"cart": True, "price": "$1,299.00", "seller": "Sold by AlwaysTech"}))
        self.assertEqual((resold.in_stock, resold.sold_by_store), (True, False))
        unnamed = self.one(url, page("In Stock\nBest Sellers Rank: 4", noise, amazon={"cart": True, "price": "$749.99"}))
        self.assertTrue(unnamed.sold_by_store)

    def test_names(self):
        ok, no = self.assertTrue, self.assertFalse
        ok(stores.is_ps5_console("PlayStation 5 Slim 1TB Console"))
        ok(stores.is_ps5_console("PlayStation®5 Digital Edition – 825GB"))
        ok(stores.is_ps5_console("PlayStation®5 Disc Console Slim – 1TB PLUS DualSense™ Wireless Controller – Midnight Black - For PS5, PC, MAC & Mobile, Gaming Bundle"))
        no(stores.is_ps5_console("PlayStation Portal™ Remote Player for PS5® Console - Midnight Black"))
        no(stores.is_ps5_console("DualSense Wireless Controller for PS5"))
        no(stores.is_ps5_console("Certified Refurbished - PlayStation 5 Slim 1TB Console"))
        ok(stores.is_ps5_console("Certified Refurbished - PlayStation 5 Slim 1TB Console", allow_refurbished=True))
        self.assertEqual(stores.classify("PlayStation®5 Pro Console"), ("pro", False))
        self.assertEqual(stores.classify("PlayStation 5 Slim Digital Edition 825GB Console"), ("digital", False))
        self.assertEqual(stores.classify("PlayStation®5 console – 1TB PLUS EA Sports FC 26 (PlayStation 5) Bundle"), ("disc", True))
        self.assertEqual(stores.money("$1,099.99"), 1099.99)
        self.assertEqual(stores.money(850), 850.0)
        self.assertIsNone(stores.money(""))


def finding(store="Staples", name="PS5 Digital (Staples)", url="https://www.staples.ca/products/1", in_stock=True,
            price=749.99, **more):
    return stores.Finding(store=store, name=name, url=url, in_stock=in_stock, price=price, **more)


NOON = datetime(2026, 12, 3, 12, 0, 0)
T0 = 1_800_000_000.0
STAPLES = {"url": "https://www.staples.ca/products/1", "name": "PS5 Digital (Staples)"}
EB = {"url": "https://www.ebgames.ca/shop/2", "name": "PS5 Pro (EB Games)"}
VISIONS = {"url": "https://www.visions.ca/3", "name": "PS5 Digital (Visions)"}
CONFIG = {"pages": [STAPLES, EB, VISIONS], "deal_feed": {"enabled": False}}


def run(results, state=None, config=CONFIG, feed_items=None, now=T0, local=NOON, **more):
    return engine.digest(config, state or {}, results, feed_items, now, local, **more)


class Decisions(unittest.TestCase):
    def test_verdict_reasons(self):
        v = lambda f, e=STAPLES, c=CONFIG: engine.verdict(c, e, f)  # noqa: E731
        self.assertEqual(v(finding()), (True, "buyable"))
        self.assertEqual(v(finding(in_stock=False))[1], "not in stock")
        self.assertIn("reseller", v(finding(sold_by_store=False, seller="AlwaysTech"))[1])
        self.assertIn("above your $800 ceiling", v(finding(price=1299.0))[1])
        self.assertIn("too low", v(finding(price=49.97))[1])
        self.assertTrue(v(finding(price=None))[0], "a missing price must not hide a restock")
        only_pro = {**CONFIG, "want": {"models": ["pro"], "bundles": True, "console_only": True}}
        self.assertEqual(v(finding(), c=only_pro)[1], "not a model or bundle you asked for")
        no_bundles = {**CONFIG, "want": {"models": ["digital", "disc", "pro"], "bundles": False, "console_only": True}}
        self.assertFalse(v(finding(name="PS5 Disc bundle with 2nd controller (Costco)", price=874.99), c=no_bundles)[0])
        self.assertTrue(v(finding(name="PS5 Disc bundle with 2nd controller (Costco)", price=874.99))[0], "bundle ceiling")
        self.assertFalse(v(finding(name="PlayStation Portal™ Remote Player", price=319.96, listed=True))[0])
        self.assertTrue(v(finding(name="PlayStation 5 Pro Console", price=1099.99, listed=True))[0])
        self.assertTrue(v(finding(price=1500.0), e={**STAPLES, "max_price": 1600})[0], "a page can set its own ceiling")

    def test_alert_once_then_again_only_after_it_goes_away(self):
        alerts, state, _ = run([(STAPLES, [finding()])])
        self.assertEqual([a["title"] for a in alerts], ["IN STOCK at Staples: PS5 Digital (Staples)"])
        self.assertEqual(alerts[0]["url"], STAPLES["url"])
        alerts, state, _ = run([(STAPLES, [finding()])], state, now=T0 + 80)
        self.assertEqual(alerts, [])
        alerts, state, _ = run([(STAPLES, [finding(in_stock=False)])], state, now=T0 + 160)
        self.assertEqual((alerts, state["live"]), ([], {}))
        alerts, state, _ = run([(STAPLES, [finding()])], state, now=T0 + 240)
        self.assertEqual(len(alerts), 1)

    def test_a_product_page_outranks_its_listing_row(self):
        row = finding(in_stock=True, listed=True, name="PlayStation 5 Slim Digital Edition")
        own = finding(in_stock=False)
        alerts, _, log = run([(EB, [row]), (STAPLES, [own])])
        self.assertEqual(alerts, [])
        self.assertEqual(len([ln for ln in log if "Staples" in ln]), 1)

    def test_weak_evidence_needs_two_reads_in_a_row(self):
        weak = lambda: finding(unconfirmed=True)  # noqa: E731
        alerts, state, log = run([(STAPLES, [weak()])])
        self.assertEqual(alerts, [])
        self.assertTrue(any(ln.startswith("WAITING") for ln in log))
        self.assertEqual(state["live"], {})
        gone_alerts, gone, log = run([(STAPLES, [finding(in_stock=False)])], state, now=T0 + 80)
        self.assertEqual((gone_alerts, gone["pending"], gone["live"]), ([], {}, {}), "a one-read blip never alerts")
        self.assertTrue(any(ln.startswith("DROPPED") for ln in log))
        _, skipped, _ = run([(EB, [finding("EB Games", "x", EB["url"], False)])], state, now=T0 + 40)
        self.assertEqual(len(skipped["pending"]), 1, "still waiting while its page was not read")
        problem = stores.PageProblem("Staples: the stock section had not loaded")
        _, failed, _ = run([(STAPLES, problem)], state, now=T0 + 80)
        self.assertEqual(len(failed["pending"]), 1, "a failed read neither confirms nor drops it")
        alerts, state, _ = run([(STAPLES, [weak()])], state, now=T0 + 80)
        self.assertEqual([a["title"] for a in alerts], ["IN STOCK at Staples: PS5 Digital (Staples)"])
        self.assertIn("two reads in a row", alerts[0]["body"])
        self.assertEqual(alerts[0]["page"], STAPLES["url"])
        self.assertEqual(state["pending"], {})
        alerts, state, _ = run([(STAPLES, [weak()])], state, now=T0 + 160)
        self.assertEqual(alerts, [], "already alerted")
        strong, _, _ = run([(STAPLES, [finding()])])
        self.assertEqual(len(strong), 1, "ordinary findings still alert at once")

    def test_a_failed_page_keeps_what_it_had_and_warns_after_three(self):
        _, state, _ = run([(STAPLES, [finding()]), (EB, [finding("EB Games", "PS5 Pro (EB Games)", EB["url"], False)])])
        problem = stores.PageProblem("Staples: the stock section had not loaded")
        for i in (1, 2):
            alerts, state, _ = run([(STAPLES, problem), (EB, [finding("EB Games", "x", EB["url"], False)])], state, now=T0 + 80 * i)
            self.assertEqual(alerts, [])
            self.assertEqual(len(state["live"]), 1, "still remembered, so no repeat alert when it reads again")
        alerts, state, _ = run([(STAPLES, problem), (EB, [finding("EB Games", "x", EB["url"], False)])], state, now=T0 + 240)
        self.assertEqual([a["title"] for a in alerts], ["Restock watch cannot read PS5 Digital (Staples)"])
        alerts, state, _ = run([(STAPLES, problem)], state, now=T0 + 320)
        self.assertEqual(alerts, [], "warned once, not every pass")
        alerts, state, _ = run([(STAPLES, [finding()])], state, now=T0 + 400)
        self.assertEqual([a["title"] for a in alerts], ["Restock watch can read PS5 Digital (Staples) again"])

    def test_a_store_can_have_a_quiet_period_before_its_warning(self):
        bb = {"url": "https://www.bestbuy.ca/en-ca/category/ps5-consoles/1", "name": "Best Buy PS5 consoles"}
        config = {"pages": [bb, STAPLES], "deal_feed": {"enabled": False}}
        denied = stores.PageProblem("Best Buy: the page is a bot check")
        fine = (STAPLES, [finding(in_stock=False)])
        state, seen = {}, []
        for minute in range(0, 115, 5):
            alerts, state, _ = run([(bb, denied), fine], state, config=config, now=T0 + 60 * minute)
            seen += [a["title"] for a in alerts]
        self.assertEqual(seen, [], "nothing for the first two hours")
        back, recovered, _ = run([(bb, [finding("Best Buy", "x", bb["url"], False)]), fine], state, config=config, now=T0 + 60 * 116)
        self.assertEqual(back, [], "it came back inside the quiet period, so no message either way")
        for minute in range(115, 130, 5):
            alerts, state, _ = run([(bb, denied), fine], state, config=config, now=T0 + 60 * minute)
            seen += [a["title"] for a in alerts]
        self.assertEqual(seen, ["Restock watch cannot read Best Buy PS5 consoles"], "one message once it passes two hours")
        alerts, state, _ = run([(bb, [finding("Best Buy", "x", bb["url"], False)]), fine], state, config=config, now=T0 + 60 * 140)
        self.assertEqual([a["title"] for a in alerts], ["Restock watch can read Best Buy PS5 consoles again"])
        none = {**config, "warn_after_minutes_by_store": {"Best Buy": 0}}
        state, seen = {}, []
        for i in range(3):
            alerts, state, _ = run([(bb, denied), fine], state, config=none, now=T0 + 300 * i)
            seen += alerts
        self.assertEqual(len(seen), 1, "set to 0, Best Buy warns after three failed checks like any other store")

    def test_no_internet_counts_against_nobody(self):
        problem = stores.PageProblem("the page was empty or did not finish loading")
        state = {}
        for i in range(5):
            alerts, state, log = run([(STAPLES, problem), (EB, problem), (VISIONS, problem)], state, now=T0 + 80 * i)
            self.assertEqual(alerts, [])
        self.assertTrue(any(ln.startswith("OFFLINE") for ln in log))
        self.assertEqual(state["stores"], {})
        self.assertEqual([p.get("fails", 0) for p in state["pages"].values()], [0, 0, 0])

    def test_a_weak_connection_does_not_blame_the_stores(self):
        problem = stores.PageProblem("the page was empty or did not finish loading")
        cc = {"url": "https://www.canadacomputers.com/4", "name": "PS5 Disc (Canada Computers)"}
        config = {"pages": [STAPLES, EB, VISIONS, cc], "deal_feed": {"enabled": False}}
        state, seen = {}, []
        for i in range(30):   # 40 minutes of passes where three of four stores fail
            alerts, state, log = run([(STAPLES, problem), (EB, problem), (VISIONS, problem), (cc, [finding(
                "Canada Computers", cc["name"], cc["url"], False)])], state, config=config, now=T0 + 80 * i)
            seen += [a["title"] for a in alerts]
        self.assertTrue(any(ln.startswith("WEAK") for ln in log))
        self.assertEqual(seen, ["Restock watch has a poor connection"], "one message, not one per store")
        self.assertEqual(state["stores"]["Staples"].get("fails", 0), 0)
        self.assertEqual(state["stores"]["Staples"]["next"], T0 + 80 * 29 + 75, "no back-off")
        alerts, state, _ = run([(STAPLES, [finding(in_stock=False)]), (EB, [finding("EB Games", "x", EB["url"], False)])],
                               state, config=config, now=T0 + 80 * 31)
        self.assertEqual([a["title"] for a in alerts], ["Restock watch connection is back"])
        # A restock seen on a page that did load still alerts during a weak spell.
        alerts, _, _ = run([(STAPLES, problem), (EB, problem), (VISIONS, problem), (cc, [finding(
            "Canada Computers", cc["name"], cc["url"], True, 819.99)])], {}, config=config)
        self.assertEqual([a["kind"] for a in alerts], ["stock"])

    def test_one_store_failing_alone_is_still_reported(self):
        problem = stores.PageProblem("Amazon: the page is a bot check")
        amazon = [{"url": f"https://www.amazon.ca/dp/B00000000{i}", "name": f"PS5 Pro {i} (Amazon.ca)"} for i in range(5)]
        config = {"pages": amazon + [STAPLES], "deal_feed": {"enabled": False}}
        state, seen = {}, []
        for i in range(3):
            alerts, state, _ = run([(e, problem) for e in amazon] + [(STAPLES, [finding(in_stock=False)])],
                                   state, config=config, now=T0 + 80 * i)
            seen += [a["title"] for a in alerts]
        self.assertEqual(seen, ["Restock watch cannot read 5 pages at Amazon"])
        self.assertGreater(state["stores"]["Amazon"]["fails"], 0)
        alerts, _, _ = run([(e, [finding("Amazon", e["name"], e["url"], False)]) for e in amazon], state,
                           config=config, now=T0 + 1000)
        self.assertEqual([a["title"] for a in alerts], ["Restock watch can read 5 pages at Amazon again"])

    def test_pacing_and_back_off(self):
        problem = stores.PageProblem("EB Games: the page is a bot check")
        _, state, _ = run([(STAPLES, [finding(in_stock=False)]), (EB, problem)])
        self.assertEqual(state["stores"]["Staples"]["next"], T0 + 75)
        self.assertEqual(state["stores"]["EB Games"]["next"], T0 + 75)
        self.assertEqual(engine.pages_due(CONFIG, state, T0 + 30), [VISIONS], "a store never checked is due at once")
        self.assertEqual(engine.pages_due(CONFIG, state, T0 + 72), [STAPLES, EB, VISIONS])
        _, state, _ = run([(EB, problem)], state, now=T0 + 80)
        self.assertEqual(state["stores"]["EB Games"]["next"], T0 + 80 + 150, "doubles while it keeps failing")
        slow = {**CONFIG, "seconds_between_checks_by_store": {"Staples": 300}}
        _, state, _ = run([(STAPLES, [finding(in_stock=False)])], {}, config=slow)
        self.assertEqual(state["stores"]["Staples"]["next"], T0 + 300)

    def test_a_store_can_limit_pages_per_check(self):
        listing = {"url": "https://www.bestbuy.ca/en-ca/category/ps5/1", "name": "Best Buy PS5 consoles", "every_check": True}
        products = [{"url": f"https://www.bestbuy.ca/en-ca/product/x/{i}", "name": f"PS5 Pro {i} (Best Buy)"} for i in (1, 2, 3)]
        config = {"pages": [listing] + products + [STAPLES], "deal_feed": {"enabled": False},
                  "seconds_between_checks": 0, "pages_per_check_by_store": {"Best Buy": 2}}
        only_listing = engine.pages_due({**config, "pages_per_check_by_store": {}}, {}, T0)
        self.assertEqual(only_listing, [listing, STAPLES], "by default Best Buy loads its category page alone")
        state, turns = {}, []
        for i in range(6):
            due = engine.pages_due(config, state, T0 + i)
            self.assertEqual(due[0], listing)
            self.assertIn(STAPLES, due)
            turns += [e["url"][-1] for e in due if e in products]
            _, state, _ = run([(e, [finding("x", e["name"], e["url"], False)]) for e in due], state, config=config, now=T0 + i)
        self.assertEqual(turns, ["1", "2", "3", "1", "2", "3"], "one product page per check, in turn")
        no_limit = {**config, "pages_per_check_by_store": {"Best Buy": 0}}
        self.assertEqual(len(engine.pages_due(no_limit, {}, T0)), 5)

    def test_chrome_trouble_warns_once(self):
        state, seen = {}, []
        for i in range(4):
            alerts, state, _ = run([], state, now=T0 + 80 * i, chrome_error="not allowed to send Apple events")
            seen += [a["title"] for a in alerts]
        self.assertEqual(seen, ["Restock watch cannot control Chrome"])
        alerts, state, _ = run([(STAPLES, [finding(in_stock=False)])], state, now=T0 + 400)
        self.assertEqual([a["title"] for a in alerts], ["Restock watch can control Chrome again"])

    def test_many_restocks_at_once_are_capped(self):
        found = [finding(url=f"https://www.staples.ca/products/{i}", name=f"PS5 Digital {i}") for i in range(7)]
        alerts, _, _ = run([(STAPLES, found)])
        self.assertEqual(len(alerts), 5)
        self.assertEqual(alerts[-1]["title"], "...and 3 more in stock")

    def test_deal_feed(self):
        config = {**CONFIG, "deal_feed": {"enabled": True}}
        self.assertTrue(engine.feed_due(config, {}, T0))
        old = [{"id": "1", "title": "[Staples] PS5 Slim Digital in stock $749", "url": "u1"}]
        alerts, state, _ = run([], config=config, feed_items=old)
        self.assertEqual(alerts, [], "the first read only notes what is already there")
        self.assertFalse(engine.feed_due(config, state, T0 + 60))
        new = old + [{"id": "2", "title": "[Amazon] Astro Bot (PS5) $49", "url": "u2"},
                     {"id": "3", "title": "[Costco] PlayStation 5 Pro console bundle back in stock", "url": "u3"},
                     {"id": "4", "title": "PlayStation Portal for PS5 console $249", "url": "u4"}]
        alerts, state, _ = run([], state, config=config, feed_items=new, now=T0 + 200)
        self.assertEqual([a["url"] for a in alerts], ["u3"])

    def test_daily_summary(self):
        _, state, _ = run([(STAPLES, [finding(in_stock=False)])], local=datetime(2026, 12, 3, 8, 0))
        alerts, state, _ = run([(STAPLES, [finding(in_stock=False)])], state, now=T0 + 80, local=datetime(2026, 12, 3, 22, 0))
        self.assertEqual(alerts, [], "the first day only starts the count")
        alerts, state, _ = run([(STAPLES, [finding(in_stock=False)])], state, now=T0 + 160, local=datetime(2026, 12, 4, 8, 59))
        self.assertEqual(alerts, [])
        alerts, state, _ = run([(STAPLES, [finding(in_stock=False)])], state, now=T0 + 240, local=datetime(2026, 12, 4, 9, 1))
        self.assertEqual([a["kind"] for a in alerts], ["summary"])
        self.assertIn("4 passes", alerts[0]["body"])
        self.assertIn("Nothing buyable", alerts[0]["body"])
        alerts, _, _ = run([(STAPLES, [finding(in_stock=False)])], state, now=T0 + 320, local=datetime(2026, 12, 4, 15, 0))
        self.assertEqual(alerts, [])


class Plumbing(unittest.TestCase):
    def test_chrome_reply(self):
        sep = "\n" + chrome.TAB_BREAK + "\n"
        reply = "42" + chrome.HEAD_BREAK + "start=Safari.app seturl3>Chrome" + sep + json.dumps({"text": "hi"}) + sep + \
            "ERROR JavaScript through AppleScript is turned off" + sep + "{}\n"
        window, trail, pages = chrome.parse_reply(reply, 4)
        self.assertEqual((window, trail), (42, "start=Safari.app seturl3>Chrome"))
        self.assertEqual(pages[0], {"text": "hi"})
        self.assertIn("Allow JavaScript from Apple Events", str(pages[1]))
        self.assertIsInstance(pages[2], chrome.ChromeError)
        self.assertIsInstance(pages[3], chrome.ChromeError)
        with self.assertRaises(chrome.ChromeError):
            chrome.load(["https://x.test/it's"], "/tmp/unused")
        self.assertNotIn("\n", chrome.READ_PAGE_JS)

    def test_every_page_keeps_its_own_tab(self):
        every = ["https://a.test/1", "https://b.test/2", "https://c.test/3", "https://d.test/4"]
        self.assertEqual(chrome.plan(every[1:3], every), (every, "0110"))
        self.assertEqual(chrome.plan(every, every), (every, "1111"))
        self.assertEqual(chrome.plan(every[:2]), (every[:2], "11"), "no full list given: the pages are the tabs")
        slots, mask = chrome.plan(["https://new.test/9", every[0]], every)
        self.assertEqual((slots[-1], mask), ("https://new.test/9", "10001"), "an unlisted page goes on the end")

    def test_feed_parsing(self):
        atom = ('<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>t1</id><title>[Staples] PS5 in stock</title>'
                '<link href="https://forums.example/t1"/></entry></feed>')
        self.assertEqual(feed.parse(atom), [{"id": "t1", "title": "[Staples] PS5 in stock", "url": "https://forums.example/t1"}])
        rss = "<rss><channel><item><title>PS5 Pro</title><link>https://forums.example/t2</link><guid>g2</guid></item></channel></rss>"
        self.assertEqual(feed.parse(rss), [{"id": "g2", "title": "PS5 Pro", "url": "https://forums.example/t2"}])
        with self.assertRaises(ValueError):
            feed.parse('<!DOCTYPE x [<!ENTITY a "b">]><feed/>')

    def test_alert_channels(self):
        self.assertEqual(notify.channels({}), [])
        both = {"ntfy_topic": "t", "imessage_to": ["+12505550123"], "email": {"to": ["a@b.c"], "username": "", "password": ""}}
        self.assertEqual(notify.channels(both), ["ntfy", "imessage"])
        alert = {"title": "IN STOCK at Staples: PS5", "body": "$749.99 at Staples.", "url": "https://s/p"}
        self.assertEqual(notify.as_text(alert), "IN STOCK at Staples: PS5\n$749.99 at Staples.\nhttps://s/p")
        sent = []
        original = dict(notify.SENDERS)
        notify.SENDERS.update({"ntfy": lambda s, a: sent.append("ntfy"),
                               "imessage": lambda s, a: (_ for _ in ()).throw(RuntimeError("Messages is closed"))})
        try:
            self.assertEqual(notify.send(both, {**alert, "kind": "stock"}), [("ntfy", ""), ("imessage", "RuntimeError: Messages is closed")])
            self.assertEqual(notify.send(both, {**alert, "kind": "summary"}), [("ntfy", "")], "summaries are push only")
        finally:
            notify.SENDERS.update(original)

    def test_stock_only_topic_gets_stock_alerts_and_nothing_else(self):
        settings = {"ntfy_topic": "mine", "ntfy_stock_only_topics": ["friend"]}
        self.assertEqual(notify.ntfy_topics(settings, {"kind": "stock"}), ["mine", "friend"])
        for kind in ("warning", "ok", "summary", "deal"):
            self.assertEqual(notify.ntfy_topics(settings, {"kind": kind}), ["mine"])
        self.assertEqual(notify.ntfy_topics({"ntfy_stock_only_topics": "friend"}, {"kind": "warning"}), [])
        self.assertEqual(notify.channels({"ntfy_stock_only_topics": ["friend"]}), ["ntfy"])

    def test_example_config_is_usable(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "config.example.json")) as f:
            example = json.load(f)
        self.assertGreater(len(example["pages"]), 10)
        for e in example["pages"]:
            self.assertTrue(e["url"].startswith("https://"))
            self.assertNotIn("'", e["url"])
            self.assertIsNot(stores.store_for(e["url"])[1], stores.read_generic, e["url"])
            if "/category/" not in e["url"] and "/shop/" not in e["url"]:
                self.assertTrue(engine.wanted(example, e["name"]), e["name"])
        self.assertEqual(example["london_drugs_postal_code"], "")
        self.assertEqual(example["alerts"]["ntfy_topic"], "")


if __name__ == "__main__":
    unittest.main()
