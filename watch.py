#!/usr/bin/env python3
"""canada-ps5-restock-watch: watches Canadian store pages in Chrome and alerts your phone when a PS5 is buyable.

    python3 watch.py setup        choose models, alerts and (optionally) a London Drugs postal code
    python3 watch.py check        check every page once and show what each one says (sends alerts)
    python3 watch.py check --dry-run     the same, without sending alerts or remembering anything
    python3 watch.py test-alert   send a test alert on every channel you set up
    python3 watch.py install      keep it running in the background while you are logged in
    python3 watch.py status       what the background watcher has seen lately
    python3 watch.py snapshot     save exactly what each page showed, for fixing a store's rule
    python3 watch.py uninstall    stop the background watcher

Needs macOS, Google Chrome and the Python 3 that comes with Apple's developer tools. Nothing to install.
"""
import argparse
import getpass
import json
import os
import plistlib
import re
import secrets
import string
import subprocess
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
from restock import chrome, engine, feed, notify, stores  # noqa: E402

CONFIG = os.path.join(ROOT, "config.json")
EXAMPLE = os.path.join(ROOT, "config.example.json")
STATE_DIR = os.path.join(ROOT, "state")
STATE = os.path.join(STATE_DIR, "state.json")
LOCK = os.path.join(STATE_DIR, "pass.lock")
LABEL = "ca.canada-ps5-restock-watch"
PLIST = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")
LOG = os.path.expanduser("~/Library/Logs/canada-ps5-restock-watch.log")
SECONDS_BETWEEN_PASSES = 20  # launchd starts the next pass this long after the previous one ends


def read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


EVIDENCE_DIR = os.path.join(STATE_DIR, "evidence")
EVIDENCE_KEPT = 40


def save_evidence(items) -> None:
    """Save what a page showed at the moment it looked in stock. Keeps the newest 40 files."""
    if not items:
        return
    try:
        os.makedirs(EVIDENCE_DIR, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for n, (entry, page) in enumerate(items):
            label = re.sub(r"[^a-z0-9]+", "-", engine.store_name(entry).lower()).strip("-")
            write_json(os.path.join(EVIDENCE_DIR, f"{stamp}-{label}-{n}.json"), {"entry": entry, "page": page})
        for old in sorted(os.listdir(EVIDENCE_DIR))[:-EVIDENCE_KEPT]:
            os.remove(os.path.join(EVIDENCE_DIR, old))
    except OSError as error:
        print(f"PROBLEM  could not save evidence: {error}")


def write_json(path, data, private=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    if private:
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def load_config():
    if not os.path.exists(CONFIG):
        sys.exit("No config.json yet. Run:  python3 watch.py setup")
    try:
        return read_json(CONFIG, {})
    except ValueError as error:
        sys.exit(f"config.json is not valid JSON: {error}")


def take_lock(wait_message: bool) -> bool:
    """One pass at a time: two passes would fight over the same Chrome tabs."""
    os.makedirs(STATE_DIR, exist_ok=True)
    try:
        if time.time() - os.path.getmtime(LOCK) < 180:
            if wait_message:
                print("Another pass is running right now (the background watcher?). Try again in a minute.")
            return False
    except OSError:
        pass
    with open(LOCK, "w") as f:
        f.write(str(os.getpid()))
    return True


def release_lock():
    try:
        os.remove(LOCK)
    except OSError:
        pass


def run_pass(config, dry_run=False, verbose=True, everything=False):
    """One pass: load the pages that are due, judge them, send alerts, remember the result."""
    state = {} if dry_run else read_json(STATE, {})
    now = time.time()
    entries = list(config.get("pages", [])) if everything else engine.pages_due(config, state, now)
    timings, results, chrome_error, trail, raw_pages = {}, [], None, "", []
    if entries:
        if verbose:
            print(f"Loading {len(entries)} pages in Chrome (about 60 to 90 seconds)...", flush=True)
        started = time.monotonic()
        try:
            raw_pages, trail = chrome.load([e["url"] for e in entries], STATE_DIR,
                                           postal_code=engine.setting(config, "london_drugs_postal_code"),
                                           all_urls=[e["url"] for e in config.get("pages", [])])
        except chrome.ChromeError as error:
            chrome_error = str(error)
        timings["chrome"] = round(time.monotonic() - started, 1)
        for entry, page in zip(entries, raw_pages):
            if entry.get("look_only"):
                continue  # loaded and saved in last-pages.json for study, never judged or alerted on
            if isinstance(page, Exception):
                results.append((entry, page))
                continue
            try:
                results.append((entry, stores.read(page, entry)))
            except Exception as error:  # noqa: BLE001 - one page failing must not stop the others
                results.append((entry, error))

    feed_items = None
    extra_log = []
    if engine.feed_due(config, state, now):
        started = time.monotonic()
        try:
            feed_items = feed.fetch(engine.setting(config, "deal_feed", "url"))
        except Exception as error:  # noqa: BLE001
            extra_log.append(f"PROBLEM  deal feed: {type(error).__name__}: {error}")
        timings["feed"] = round(time.monotonic() - started, 1)

    alerts, new_state, log = engine.digest(config, state, results, feed_items, now, datetime.now(),
                                           chrome_error=chrome_error, timings=timings)
    log += extra_log

    if ">Chrome" in trail:
        with open(os.path.join(STATE_DIR, "focus.log"), "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + trail + "\n")
    if raw_pages:  # keep what the last pass saw, so a surprising verdict can be explained afterwards
        write_json(os.path.join(STATE_DIR, "last-pages.json"),
                   [{"entry": e, "page": p if isinstance(p, dict) else {"error": str(p)}}
                    for e, p in zip(entries, raw_pages)])
    # Keep the page behind every stock alert and every held sighting, so a wrong one can be studied.
    keep = {a.get("page") for a in alerts if a.get("kind") == "stock"}
    keep |= {v.get("page") for k, v in (new_state.get("pending") or {}).items() if k not in (state.get("pending") or {})}
    if not dry_run:
        save_evidence([(e, p) for e, p in zip(entries, raw_pages) if e["url"] in keep and isinstance(p, dict)])
    if entries or feed_items is not None:
        report = [time.strftime("%Y-%m-%d %H:%M:%S") + f"  pages {len(entries)}  alerts {len(alerts)}  timings {timings}"]
        report += log + [f"ALERT    {a['title']}" for a in alerts]
        with open(os.path.join(STATE_DIR, "dry-run.txt" if dry_run else "last-pass.txt"), "w") as f:
            f.write("\n".join(report) + "\n")

    shown = log if verbose else [ln for ln in log if ln.startswith(("BUYABLE", "PROBLEM", "OFFLINE"))]
    if shown or alerts:
        print(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')}  {len(entries)} pages, {len(alerts)} alert(s), {timings}")
        print("\n".join(shown), flush=True)
    for alert in alerts:
        print(f"ALERT    [{alert['priority']}] {alert['title']}")
        if dry_run:
            continue
        for channel, error in notify.send(config.get("alerts") or {}, alert):
            if error:
                print(f"PROBLEM  could not send by {channel}: {error}")
    if not dry_run:
        write_json(STATE, new_state)
        if alerts and not notify.channels(config.get("alerts") or {}):
            print("PROBLEM  no alert channel is set up. Run: python3 watch.py setup")
    return alerts, log


# ---------------------------------------------------------------------------------------------
# Commands

def cmd_check(args):
    config = load_config()
    if not take_lock(wait_message=True):
        return 1
    try:
        run_pass(config, dry_run=args.dry_run, verbose=True, everything=True)
    finally:
        release_lock()
    if args.dry_run:
        print("\nDry run: nothing was sent or remembered.")
    return 0


def cmd_run(_args):
    """What the background job calls: one quiet pass of whatever is due."""
    config = load_config()
    if not take_lock(wait_message=False):
        return 0
    try:
        run_pass(config, verbose=False)
    finally:
        release_lock()
    return 0


def cmd_test_alert(_args):
    config = load_config()
    settings = config.get("alerts") or {}
    active = notify.channels(settings)
    if not active:
        print("No alert channel is set up yet. Run: python3 watch.py setup")
        return 1
    alert = {"kind": "stock", "priority": "urgent", "title": "Restock watch test",
             "body": "If this reached your phone, alerts work. A real alert links to the product page.",
             "url": "https://www.playstation.com/en-ca/ps5/"}
    failed = False
    for channel, error in notify.send(settings, alert):
        print(f"{channel}: {'sent' if not error else 'FAILED: ' + error}")
        failed = failed or bool(error)
    return 1 if failed else 0


def cmd_snapshot(_args):
    config = load_config()
    if not take_lock(wait_message=True):
        return 1
    try:
        entries = config.get("pages", [])
        print(f"Loading {len(entries)} pages in Chrome (about 60 to 90 seconds)...", flush=True)
        try:
            pages, _ = chrome.load([e["url"] for e in entries], STATE_DIR,
                                   postal_code=engine.setting(config, "london_drugs_postal_code"))
        except chrome.ChromeError as error:
            print("Chrome could not be driven:", error)
            return 1
    finally:
        release_lock()
    saved = []
    for entry, page in zip(entries, pages):
        print(f"\n== {entry.get('name') or entry['url'][:80]}")
        if isinstance(page, Exception):
            print("   could not read the tab:", page)
            continue
        saved.append({"entry": entry, "page": page})
        print("   title:", (page.get("title") or "")[:90])
        try:
            for f in stores.read(page, entry):
                ok, reason = engine.verdict(config, entry, f)
                price = f"${f.price:,.2f}" if f.price is not None else "no price"
                print(f"   {'BUYABLE' if ok else 'no':8} {price:>11}  {f.name[:60]}  [{reason}; {'; '.join(f.notes)}]")
        except Exception as error:  # noqa: BLE001
            print("   PROBLEM:", error)
        words = ("cart", "buy", "stock", "notify", "avail", "pick", "ship", "sold", "store")
        buttons = [f"{label} ({'on' if on else 'off'})" for label, on in (page.get("buttons") or [])
                   if any(w in label.lower() for w in words)]
        print("   buttons:", "; ".join(buttons[:12]) or "(none that look relevant)")
        lines = [ln for ln in stores.lines_of(page)
                 if any(w in ln.lower() for w in ("stock", "sold out", "unavailable", "available", "notify"))]
        print("   stock wording:", " / ".join(ln[:70] for ln in lines[:8]) or "(none)")
    path = os.path.join(STATE_DIR, "snapshot.json")
    write_json(path, saved)
    print(f"\nSaved what each page showed to {path}")
    print("That file can include the store, postal code or account name shown on those pages. Check it before sharing.")
    return 0


def cmd_status(_args):
    config = load_config()
    state = read_json(STATE, {})
    if not state:
        print("No passes recorded yet. Run: python3 watch.py check   (or: python3 watch.py install)")
        return 0
    now = time.time()

    def ago(ts):
        if not ts:
            return "never"
        s = int(now - ts)
        return f"{s}s ago" if s < 120 else f"{s // 60} min ago" if s < 7200 else f"{s // 3600} h ago"
    installed = os.path.exists(PLIST)
    print(f"Background watcher: {'installed' if installed else 'not installed'}.  Last pass: {ago(state.get('last_pass'))}."
          f"  Timings: {state.get('timings')}")
    print(f"Alert channels: {', '.join(notify.channels(config.get('alerts') or {})) or 'NONE SET UP'}")
    live = state.get("live") or {}
    print("Buyable right now: " + (", ".join(f"{v['name']} at {v['store']}" for v in live.values()) or "nothing"))
    print("\nPages:")
    for entry in config.get("pages", []):
        page = (state.get("pages") or {}).get(entry["url"], {})
        mark = "PROBLEM" if page.get("fails") else "ok     "
        print(f"  {mark} {(entry.get('name') or entry['url'])[:58]:58} last read {ago(page.get('last_ok'))}"
              + (f", {page['fails']} failed in a row" if page.get("fails") else ""))
    last = os.path.join(STATE_DIR, "last-pass.txt")
    if os.path.exists(last):
        print(f"\nWhat the last pass saw is in {last}")
    return 0


def ask(question, default=""):
    answer = input(f"{question}{' [' + default + ']' if default else ''}: ").strip()
    return answer or default


def yes(question, default=True):
    answer = input(f"{question} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
    return default if not answer else answer.startswith("y")


def cmd_setup(_args):
    if os.path.exists(CONFIG):
        config = load_config()
    else:
        config = read_json(EXAMPLE, {"pages": []})
        config.pop("_readme", None)
    print("Setting up canada-ps5-restock-watch. Press Enter to keep what is in [brackets].\n")

    want = {**engine.DEFAULTS["want"], **(config.get("want") or {})}
    print("1. Which PS5 do you want?")
    print("   digital = Digital Edition, disc = console with a disc drive, pro = PS5 Pro")
    while True:
        words = [w for w in re.split(r"[,\s]+", ask("   Models", ", ".join(want["models"])).lower()) if w]
        if words == ["all"]:
            words = ["digital", "disc", "pro"]
        if words and all(w in ("digital", "disc", "pro") for w in words):
            break
        print("   Choose from: digital, disc, pro (or all).")
    want["models"] = [m for m in ("digital", "disc", "pro") if m in words]
    want["bundles"] = yes("   Alert for bundles (console sold with a game or extra controller)?", want["bundles"])
    want["console_only"] = yes("   Alert for the console on its own?", want["console_only"])
    if not (want["bundles"] or want["console_only"]):
        print("   That would silence every alert, so both stay on.")
        want["bundles"] = want["console_only"] = True
    config["want"] = want

    print("\n2. London Drugs sells the PS5 in stores only. Give a postal code and every nearby store is checked.")
    postal = ask("   Postal code (Enter to skip)", config.get("london_drugs_postal_code", "")).upper()
    if postal and not re.fullmatch(r"[A-Z]\d[A-Z] ?\d[A-Z]\d", postal):
        print("   That does not look like a Canadian postal code, so it was left blank.")
        postal = ""
    config["london_drugs_postal_code"] = postal

    alerts = dict(config.get("alerts") or {})
    print("\n3. Phone push through the free ntfy app (recommended: fast, and it works when you are away).")
    print("   Install ntfy on your phone, then subscribe there to the same topic name you give here.")
    topic = alerts.get("ntfy_topic", "")
    if not topic and yes("   Make a random, hard-to-guess topic name for you?", True):
        topic = "ps5-" + "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(16))
        print(f"   Your topic is:  {topic}")
    else:
        while True:
            topic = ask("   ntfy topic (Enter to skip)", topic)
            if not re.search(r"[^A-Za-z0-9_-]", topic):
                break
            print("   A topic is letters, numbers, - and _ only. A display name is set in the app.")
    alerts["ntfy_topic"] = topic
    print("   A second topic can carry only the \"in stock\" alerts, with no warnings or daily summary.")
    print("   Give that one to anyone else who wants to know about restocks.")
    extra = alerts.get("ntfy_stock_only_topics") or []
    extra = [extra] if isinstance(extra, str) else list(extra)
    if not extra and yes("   Make a stock-only topic?", False):
        extra = ["ps5-stock-" + "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(16))]
    if extra:
        print(f"   Stock-only topic:  {', '.join(extra)}")
    alerts["ntfy_stock_only_topics"] = extra

    print("\n4. Text message by iMessage, sent from this Mac's Messages app.")
    print("   Good for texting someone else. A text to your own number may arrive without a notification.")
    current = alerts.get("imessage_to") or []
    current = [current] if isinstance(current, str) else current
    numbers = [n for n in re.split(r"[,\s]+", ask("   Phone numbers like +12505550123 or Apple ID emails, comma separated (Enter to skip)",
                                                  ", ".join(current))) if n]
    alerts["imessage_to"] = [n for n in numbers if re.fullmatch(r"[A-Za-z0-9+@._-]+", n)]

    print("\n5. Email. With Gmail this needs an app password, not your normal password:")
    print("   Google Account > Security > 2-Step Verification (turn on) > App passwords > create one.")
    mail = dict(alerts.get("email") or {})
    to = mail.get("to") or []
    to = ", ".join([to] if isinstance(to, str) else to)
    to = ask("   Send alerts to which email address(es)? (Enter to skip)", to)
    if to:
        mail["to"] = [a for a in re.split(r"[,\s]+", to) if "@" in a]
        mail["username"] = ask("   Gmail address to send from", mail.get("username", ""))
        if not mail.get("password") or yes("   Replace the saved app password?", False):
            mail["password"] = getpass.getpass("   App password (typing is hidden): ").replace(" ", "")
        mail.setdefault("smtp_host", "smtp.gmail.com")
        mail.setdefault("smtp_port", 465)
        alerts["email"] = mail
    else:
        alerts.pop("email", None)
    config["alerts"] = alerts

    write_json(CONFIG, config, private=True)
    active = notify.channels(alerts)
    print(f"\nSaved to config.json. Alert channels: {', '.join(active) or 'none'}."
          f"  Watching {len(config.get('pages', []))} pages.")
    if not active:
        print("With no channel, alerts only appear in the log. Run setup again to add one.")
    print("Next:  python3 watch.py test-alert      then:  python3 watch.py check --dry-run")
    return 0


def cmd_install(_args):
    load_config()
    job = {
        "Label": LABEL,
        "ProgramArguments": [sys.executable if sys.executable.startswith("/usr/bin") else "/usr/bin/python3",
                             os.path.join(ROOT, "watch.py"), "run"],
        "StartInterval": SECONDS_BETWEEN_PASSES,
        "RunAtLoad": True,
        "StandardOutPath": LOG,
        "StandardErrorPath": LOG,
        "ProcessType": "Background",
    }
    os.makedirs(os.path.dirname(PLIST), exist_ok=True)
    with open(PLIST, "wb") as f:
        plistlib.dump(job, f)
    target = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{target}/{LABEL}"], capture_output=True)
    done = subprocess.run(["launchctl", "bootstrap", target, PLIST], capture_output=True, text=True)
    if done.returncode != 0:
        print("launchctl could not start the job:", (done.stderr or "").strip())
        return 1
    print("Installed. It checks while you are logged in and the Mac is awake.")
    print(f"Log:     {LOG}")
    print("Status:  python3 watch.py status")
    print("macOS may ask once whether python3 may control Google Chrome (and Messages). Allow it.")
    return 0


def cmd_uninstall(_args):
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"], capture_output=True)
    try:
        os.remove(PLIST)
    except OSError:
        pass
    print("Background watcher removed. Your config.json and state are untouched.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("setup").set_defaults(run=cmd_setup)
    check = sub.add_parser("check")
    check.add_argument("--dry-run", action="store_true")
    check.set_defaults(run=cmd_check)
    sub.add_parser("run").set_defaults(run=cmd_run)
    sub.add_parser("test-alert").set_defaults(run=cmd_test_alert)
    sub.add_parser("snapshot").set_defaults(run=cmd_snapshot)
    sub.add_parser("status").set_defaults(run=cmd_status)
    sub.add_parser("install").set_defaults(run=cmd_install)
    sub.add_parser("uninstall").set_defaults(run=cmd_uninstall)
    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return 0
    if sys.platform != "darwin" and args.command in ("check", "run", "snapshot", "install", "uninstall"):
        print("This command needs macOS: it drives Google Chrome through AppleScript.")
        return 1
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
