# Changelog

Changes to canada-ps5-restock-watch, newest first. Dates are when the change was made.

## 7 December 2026

**Best Buy warnings wait two hours.** Best Buy refuses the watcher for a stretch and then lets it back in, several times a day. A "cannot read" warning for Best Buy is now sent only when its page has been unreadable for two hours. If it recovers before then, no message is sent. Other stores still warn after three failed checks in a row. The setting is `warn_after_minutes_by_store` in `config.json`.

**Staples needs two checks before an alert.** Staples alerts were arriving for consoles that were sold out. The Staples page fills in its stock section in stages, and a read taken part way looked like stock. The rule now treats any one of five sold-out signs as sold out. A delivery sighting is held and alerted only if the next check, about 75 seconds later, still shows it. A pickup count above zero alerts at once.

**Evidence is kept for every stock alert.** The page behind each stock alert is saved in `state/evidence`, newest 40 files. A wrong alert can now be traced to what the watcher read.

## 4 December 2026

**Tabs that sleep are woken quietly.** After the Mac sleeps, Chrome stops answering scripts in background tabs. The watcher used to set each tab's address to wake it, which pulled Chrome to the front about 20 times. It now reloads the tab in place and stops waiting on tabs after three fail to answer.

**A tab on the wrong site is never judged.** If a tab is showing a different store from the one its page belongs to, the watcher reports a problem. It does not read one store's page with another store's rules.

**Best Buy is checked every five minutes with one page.** Best Buy kept refusing requests at faster rates. The watcher now loads the Best Buy category page alone, once every five minutes. That page lists all three consoles.

## 3 December 2026

**First version.** Watches nine Canadian stores in a Chrome window on a Mac and sends alerts by ntfy, iMessage or email.

**More models covered.** Added the Pro at Staples and Canada Computers, and the Disc and Pro at London Drugs. Visions is now read from its search page, which lists all three consoles on one page.

**Every page keeps its own tab.** Tabs used to shift when a store was being checked less often. Each page now has a fixed tab in the order of the `pages` list.

**Chrome no longer takes focus from you.** The watcher handed focus back to your previous app whenever Chrome was in front during a check, including when you had clicked on Chrome yourself. It now does this only when the watcher itself raised Chrome.

**Stock-only ntfy topic.** A second topic receives the "in stock" alerts and nothing else. Give it to someone who does not want warnings or daily summaries. The setting is `ntfy_stock_only_topics`.

**Weak connections are handled.** When pages at three or more stores fail in the same check, the watcher treats it as a poor connection. It sends one message if that lasts 30 minutes, in place of a warning for every store. A store that fails alone gets one warning, however many of its pages are affected.

**Per-store pace and page limits.** A store can be checked less often than the others and can be limited to a set number of pages per check. The settings are `seconds_between_checks_by_store` and `pages_per_check_by_store`.

**Half-loaded pages are reported as problems.** A page that has not finished loading its stock section can no longer count as in stock or as sold out.
