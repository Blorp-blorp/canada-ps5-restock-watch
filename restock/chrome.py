"""Loads store pages in a real Google Chrome window on this Mac and reports what each page shows.

Why a real browser: several Canadian retailers refuse plain scripted requests (HTTP 403, bot
checks) or fill in stock with page scripts after loading. A normal Chrome window on a home
connection sees what a shopper sees.

How: one AppleScript call per pass. It keeps a dedicated Chrome window with one tab per page,
reloads every tab from inside the page, waits for them to settle, then runs a small script in
each tab that returns the visible text, the buttons and their enabled state, product links and
any structured product data.

One-time setup in Chrome: View > Developer > Allow JavaScript from Apple Events.
macOS also asks once whether this program may control Google Chrome.
"""
import json
import os
import subprocess
from typing import List, Optional, Tuple

TAB_BREAK = "<<<RESTOCK-WATCH-TAB>>>"
HEAD_BREAK = "|||"

# Runs inside each tab. Returns a JSON string describing what the page shows.
_READ_PAGE = """
JSON.stringify({
  url: location.href,
  title: document.title,
  text: (document.body ? document.body.innerText : '').slice(0, 40000),
  structured: [...document.querySelectorAll('script[type="application/ld+json"]')]
    .map(s => s.textContent).slice(0, 12),
  buttons: [...document.querySelectorAll('button,input[type=submit],a[role=button]')]
    .map(e => [
      (e.innerText || e.value || e.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ').slice(0, 60),
      !(e.disabled || e.getAttribute('aria-disabled') === 'true')
    ])
    .filter(b => b[0].length > 1).slice(0, 400),
  links: [...document.querySelectorAll('a[href]')]
    .map(a => [a.href, (a.innerText || a.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ').slice(0, 160)])
    .filter(l => l[1].length > 3 && /\\/product\\/|\\/ip\\/|\\/p\\/|\\/dp\\/|\\/products\\/|-\\d{9,}([?#]|$)|\\/shop\\/[a-z0-9-]+-\\d+/.test(l[0]))
    .slice(0, 200),
  amazon: {
    cart: !!document.querySelector('#add-to-cart-button:not([disabled]),#buy-now-button:not([disabled])'),
    price: ((document.querySelector('#corePrice_feature_div .a-offscreen,#corePriceDisplay_desktop_feature_div .a-offscreen,#apex_desktop .a-offscreen,#price_inside_buybox') || {}).textContent || ''),
    seller: ((document.querySelector('#merchantInfoFeature_feature_div,[offer-display-feature-name="desktop-merchant-info"],#sellerProfileTriggerId') || {}).innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 80)
  }
}).replace(/[^\\x20-\\x7e]/g, c => '\\\\u' + ('0000' + c.charCodeAt(0).toString(16)).slice(-4))
"""
READ_PAGE_JS = " ".join(line.strip() for line in _READ_PAGE.strip().splitlines())

# London Drugs sells the PS5 in stores only and shows stock for one store at a time. Its store
# picker lists every nearby store with a status, so on that tab we open the picker and search a
# postal code before reading. POSTAL is replaced with the configured postal code. The timers are
# generous because the picker renders after the click and background tabs run timers slowly.
_LONDON_DRUGS_PREP = """
(function () {
  try {
    var postal = POSTAL;
    var opener = [...document.querySelectorAll('a,button')].find(function (e) {
      return /check availability at other stores|set your store/i.test(e.innerText || '');
    });
    if (opener) opener.click();
    setTimeout(function () {
      var box = document.querySelector('input[name="searchTerm"]');
      if (!box) return;
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(box, postal);
      box.dispatchEvent(new Event('input', {bubbles: true}));
      box.dispatchEvent(new Event('change', {bubbles: true}));
      setTimeout(function () {
        var go = [...document.querySelectorAll('button')].find(function (b) {
          return /search stores/i.test(b.innerText || '');
        });
        if (go) go.click();
      }, 400);
    }, 1300);
    return 'ok';
  } catch (e) { return 'error ' + e; }
})()
"""
LONDON_DRUGS_PREP_JS = " ".join(line.strip() for line in _LONDON_DRUGS_PREP.strip().splitlines())

# argv: window id (0 = none yet), max seconds to wait for loading, the read script,
# the London Drugs prep script ("" for none), which tabs to reload this pass (one "1" or "0"
# per tab), then one URL per tab. Every configured page keeps its own tab, in the order of the
# config, so the window always looks the same. A tab that is not due this pass is left alone.
APPLESCRIPT = '''
on run argv
  set winId to (item 1 of argv) as integer
  set maxWait to (item 2 of argv) as integer
  set readJs to item 3 of argv
  set prepJs to item 4 of argv
  set due to item 5 of argv
  set urls to items 6 thru -1 of argv
  set tabBreak to linefeed & "''' + TAB_BREAK + '''" & linefeed

  -- Whoever is in front when we start stays in front. After each step we check which app is in
  -- front; if Chrome has come forward we hand focus straight back, and note the step.
  set frontApp to ""
  try
    set frontApp to (path to frontmost application as text)
  end try
  set trail to "start=" & my shortName(frontApp)
  -- armed: this pass did something that makes Chrome come forward (a new window, a new tab,
  -- setting a tab's address). Only then is focus handed back. An ordinary pass reloads from
  -- inside the pages, which never raises Chrome, so if Chrome is in front the person put it there.
  set armed to false
  set wid to 0
  set slow to 0

  tell application "Google Chrome"
    set w to missing value
    if winId is not 0 then
      try
        set w to window id winId
        get id of w
      on error
        set w to missing value
      end try
    end if
    if w is missing value then
      set w to make new window
      set armed to true
      set wid to (id of w)
      set URL of active tab of w to (item 1 of urls)
      set trail to trail & my giveBack(frontApp, "newwindow", armed, wid)
    end if
    set wid to (id of w)
    if (count of tabs of w) < (count of urls) then
      set armed to true
      repeat while (count of tabs of w) < (count of urls)
        tell w to make new tab
      end repeat
      set trail to trail & my giveBack(frontApp, "newtabs", armed, wid)
    end if

    -- Reload from inside the page: setting a tab's URL from AppleScript brings Chrome to the
    -- front, running JavaScript in the tab does not. Setting the URL is the fallback for a tab
    -- JavaScript cannot run in (a new tab, an error page) or one that is on a different page.
    repeat with i from 1 to (count of urls)
     if (character i of due) is "1" then
      set u to (item i of urls)
      set viaPage to false
      set cur to ""
      try
        set cur to (URL of tab i of w)
      end try
      -- After the Mac sleeps, Chrome puts background tabs to sleep and they stop answering
      -- scripts. Once three tabs have failed to answer, stop asking the rest and wake them.
      if cur starts with "http" and slow < 3 then
        try
          with timeout of 4 seconds
            execute tab i of w javascript "window.location.replace('" & u & "')"
          end timeout
          set viaPage to true
        on error
          set slow to slow + 1
        end try
      end if
      if not viaPage then
        set armed to true
        -- A sleeping tab that is already on the right page is reloaded, which is quieter than
        -- setting its address. Anything else gets its address set.
        set woke to false
        try
          if cur starts with "http" and (my base(cur)) is (my base(u)) then
            reload tab i of w
            set woke to true
          end if
        end try
        if woke then
          set trail to trail & my giveBack(frontApp, "reload" & i, armed, wid)
        else
          set URL of tab i of w to u
          set trail to trail & my giveBack(frontApp, "seturl" & i, armed, wid)
        end if
      end if
     end if
    end repeat

    set waited to 0
    repeat while waited < maxWait
      delay 1
      set waited to waited + 1
      set trail to trail & my giveBack(frontApp, "load" & waited, armed, wid)
      set busy to false
      repeat with i from 1 to (count of urls)
        if (character i of due) is "1" then
          if loading of tab i of w then set busy to true
        end if
      end repeat
      if not busy and waited > 3 then exit repeat
    end repeat
    -- "Loaded" only means the first document arrived. Stores fill in stock and price afterwards.
    -- Running JavaScript in a background tab takes a second or more per tab, so polling every tab
    -- until it settles costs minutes. A fixed pause is used, and the readers in stores.py report
    -- any page that is still half loaded as a problem.
    repeat 8 times
      delay 1
      set trail to trail & my giveBack(frontApp, "settle", armed, wid)
    end repeat

    if prepJs is not "" then
      set didPrep to false
      repeat with i from 1 to (count of urls)
        if (character i of due) is "1" and (item i of urls) contains "londondrugs.com" then
          try
            execute tab i of w javascript prepJs
            set didPrep to true
          end try
        end if
      end repeat
      if didPrep then
        repeat 8 times
          delay 1
          set trail to trail & my giveBack(frontApp, "prep", armed, wid)
        end repeat
      end if
    end if

    set out to ((id of w) as text) & "''' + HEAD_BREAK + '''" & trail
    repeat with i from 1 to (count of urls)
     if (character i of due) is "1" then
      try
        with timeout of 8 seconds
          set r to (execute tab i of w javascript readJs)
        end timeout
        if r is missing value then set r to "{}"
      on error errMsg
        set r to "ERROR " & errMsg
      end try
      set out to out & tabBreak & r
     end if
    end repeat
  end tell
  set lastNote to my giveBack(frontApp, "read", armed, wid)
  return out & lastNote
end run

-- Put the original app back in front, but only when this pass raised Chrome itself and the
-- watcher's own window is the one in front.
on giveBack(frontApp, stepName, armed, wid)
  try
    if not armed then return ""
    if frontApp is "" then return ""
    set nowApp to (path to frontmost application as text)
    if nowApp is frontApp then return ""
    if nowApp does not contain "Google Chrome" then return ""
    -- Chrome is in front. If the window in front is not the watcher's, the person is using
    -- their own Chrome window, so leave them there.
    set frontWin to 0
    try
      tell application "Google Chrome" to set frontWin to (id of window 1)
    end try
    if frontWin is not wid then return ""
    activate application frontApp
    return " " & stepName & ">Chrome"
  on error
    return ""
  end try
end giveBack

-- An address without its query string, for comparing where a tab is with where it should be.
on base(t)
  set o to (offset of "?" in t)
  if o is 0 then return t
  return text 1 thru (o - 1) of t
end base

on shortName(p)
  try
    set AppleScript's text item delimiters to ":"
    set parts to text items of p
    set AppleScript's text item delimiters to ""
    repeat with i from (count of parts) to 1 by -1
      if (item i of parts) is not "" then return (item i of parts)
    end repeat
  end try
  return p
end shortName
'''

SETUP_HINT = "In Chrome, turn on View > Developer > Allow JavaScript from Apple Events."


class ChromeError(Exception):
    """Chrome itself could not be driven (not installed, permission refused, script error)."""


def parse_reply(stdout: str, expected: int) -> Tuple[int, str, List[object]]:
    """(window id, focus trail, one page dict or Exception per tab) from the AppleScript's output."""
    parts = stdout.rstrip("\n").split("\n" + TAB_BREAK + "\n")
    head, _, trail = parts[0].partition(HEAD_BREAK)
    try:
        window_id = int(head.strip() or 0)
    except ValueError:
        raise ChromeError("unexpected reply from Chrome: " + parts[0][:80])
    pages: List[object] = []
    for raw in parts[1:]:
        if raw.startswith("ERROR "):
            hint = " " + SETUP_HINT if ("Apple Events" in raw or "JavaScript" in raw) else ""
            pages.append(ChromeError(raw[6:200] + hint))
            continue
        try:
            page = json.loads(raw, strict=False)
            pages.append(page if isinstance(page, dict) and page else ChromeError("the tab returned nothing"))
        except ValueError as err:
            pages.append(ChromeError(f"unreadable reply from a tab ({len(raw)} characters, {str(err)[:70]})"))
    while len(pages) < expected:
        pages.append(ChromeError("no reply for this tab"))
    return window_id, trail.strip(), pages[:expected]


def plan(urls: List[str], all_urls: Optional[List[str]] = None) -> Tuple[List[str], str]:
    """(the URL for each tab, a '1' or '0' per tab saying whether to reload it this pass)."""
    slots = list(dict.fromkeys(all_urls)) if all_urls else []
    slots += [u for u in dict.fromkeys(urls) if u not in slots]
    wanted = set(urls)
    return slots, "".join("1" if u in wanted else "0" for u in slots)


def load(urls: List[str], state_dir: str, postal_code: str = "", max_wait: int = 20,
         all_urls: Optional[List[str]] = None) -> Tuple[List[object], str]:
    """Reload the given URLs in the watcher's Chrome window and read them.

    all_urls is every configured page, in config order: each one owns the tab at its position, so
    the window keeps the same layout whichever pages are due. urls are the ones to reload now.
    Returns (one page dict or Exception per URL in urls, focus trail). Remembers the window between
    passes in state_dir. Raises ChromeError if Chrome cannot be driven at all.
    """
    if not urls:
        return [], ""
    slots, mask = plan(urls, all_urls)
    for u in slots:
        if "'" in u or "\\" in u or not u.startswith("http"):
            raise ChromeError("this address cannot be loaded safely: " + u[:80])
    os.makedirs(state_dir, exist_ok=True)
    id_file = os.path.join(state_dir, "chrome-window-id")
    try:
        with open(id_file) as f:
            window_id = int(f.read().strip())
    except (OSError, ValueError):
        window_id = 0
    prep = LONDON_DRUGS_PREP_JS.replace("POSTAL", json.dumps(postal_code)) if postal_code else ""
    try:
        res = subprocess.run(
            ["/usr/bin/osascript", "-e", APPLESCRIPT, str(window_id), str(max_wait), READ_PAGE_JS, prep, mask, *slots],
            capture_output=True, text=True, timeout=max_wait + 160)
    except FileNotFoundError:
        raise ChromeError("osascript was not found. This program needs macOS.")
    except subprocess.TimeoutExpired:
        raise ChromeError("Chrome did not answer in time")
    if res.returncode != 0:
        err = (res.stderr or "").strip()
        if "Apple Events" in err or "JavaScript" in err:
            err += "  " + SETUP_HINT
        raise ChromeError(err[:400] or "osascript failed")
    in_tab_order = [u for u, bit in zip(slots, mask) if bit == "1"]
    window_id, trail, replies = parse_reply(res.stdout, len(in_tab_order))
    by_url = dict(zip(in_tab_order, replies))
    pages = [by_url.get(u, ChromeError("no reply for this tab")) for u in urls]
    with open(id_file, "w") as f:
        f.write(str(window_id))
    return pages, trail
