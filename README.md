# canada-ps5-restock-watch

Watches Canadian store pages for PlayStation 5 consoles and sends an alert to your phone when one can be bought. It runs on a Mac, reloads the pages in Google Chrome about every 90 seconds, and reads what each page shows.

It does not buy anything. It tells you a console is in stock and gives you the link.

## What it checks

| Store | Pages in the starter list |
| --- | --- |
| Best Buy | PS5 console category, plus the Digital, Disc and Pro product pages |
| Walmart | PS5 console category, plus the Pro product page |
| Amazon.ca | Five console and bundle listings |
| Costco | Two bundle pages |
| Staples | Digital, Disc and Pro |
| EB Games | Digital and Pro. The Disc console had no public page when this list was made |
| London Drugs | Digital, Disc and Pro, checked at every store near your postal code |
| Visions | Search page listing the Digital, Disc and Pro consoles |
| Canada Computers | Digital, Disc and Pro |

It also reads the RedFlagDeals hot deals feed every few minutes and alerts on new threads that mention a PS5 console.

You can add or remove pages in `config.json`. Any product page from the stores above works. Pages from other stores get a basic check that is less reliable.

## What you need

- A Mac that stays awake and logged in while you want checks to run
- Google Chrome
- Python 3, which macOS installs the first time you type `python3` in Terminal
- A phone with the free ntfy app, or iMessage, or an email address

Nothing else is installed. The project uses only what ships with Python.

## Install

1. Download the project. On the GitHub page choose Code, then Download ZIP, and unzip it. Move the folder somewhere outside Desktop, Documents and Downloads, for example `~/Projects`. macOS blocks background jobs from reading those three folders.

2. Open Chrome. In the menu bar choose View, then Developer, then turn on "Allow JavaScript from Apple Events". Without this the watcher cannot read any page.

3. Open Terminal and go to the folder.

   ```
   cd ~/Projects/canada-ps5-restock-watch
   ```

4. Answer the setup questions. This writes your private `config.json`.

   ```
   python3 watch.py setup
   ```

5. Send yourself a test alert.

   ```
   python3 watch.py test-alert
   ```

6. Run one check without sending anything. Chrome opens a new window with one tab per page. The first time, macOS asks whether Terminal may control Google Chrome. Choose Allow.

   ```
   python3 watch.py check --dry-run
   ```

   Every page should show a price and "not in stock", or a clear reason it was skipped. If a page shows PROBLEM, see "Sign-ins and store settings" below.

7. Start the background watcher.

   ```
   python3 watch.py install
   ```

   macOS may ask one more time whether python3 may control Google Chrome. Choose Allow.

Each page has its own tab, in the order of the `pages` list. A store that is being checked less often keeps its tab and is reloaded when its turn comes.

Leave the Chrome window it opened alone. You can minimize it or move it to another desktop. Use a different Chrome window, or a different browser, for your own browsing.

## Alerts

You can turn on any mix of the three. Setup asks about each one.

### Phone push with ntfy

This is the fastest option and the one to use if you only pick one.

1. Install the ntfy app from the App Store or Google Play.
2. Run `python3 watch.py setup` and let it generate a topic name, or type your own. A topic uses letters, numbers, hyphens and underscores.
3. In the app, tap the plus button and subscribe to that exact topic name.
4. In the app's settings for that topic, allow notifications. On iPhone also allow them in Settings, then Notifications, then ntfy.

Anyone who knows a topic name can read it and post to it, so use a long random name and keep it to yourself.

To alert someone who only wants to hear about restocks, use a stock-only topic. Setup offers to make one, or add it to `config.json` yourself as `"ntfy_stock_only_topics": ["a-long-random-name"]`. That topic gets the "in stock" alerts and none of the warnings, deal threads or daily summaries. Give that name to the other person and keep your main topic for yourself.

Tapping an alert opens the store page.

### Text message with iMessage

The Mac sends the text from its own Messages app, so Messages must be signed in on the Mac.

1. Open Messages on the Mac and confirm you can send an iMessage by hand.
2. Run `python3 watch.py setup` and enter the phone numbers or Apple ID emails to text, with numbers in the form `+12505550123`.
3. The first send makes macOS ask whether python3 may control Messages. Choose Allow.

A text sent to your own number usually arrives without a sound or banner, because your phone treats it as a message you sent. iMessage works well for alerting someone else. For yourself, ntfy is the better choice.

Recipients need iMessage. Android numbers will not get these texts.

### Email

The watcher sends mail through an account you provide. With Gmail you need an app password, because Google does not accept your normal password from scripts.

1. Go to myaccount.google.com, then Security, and turn on 2-Step Verification if it is off.
2. Search the account page for "App passwords" and create one. Google shows a 16 letter password once.
3. Run `python3 watch.py setup`. Enter the address to send to, your Gmail address as the username, and the app password.

For another mail provider, add `smtp_host` and `smtp_port` to the `email` section of `config.json`. The connection uses SSL, which is port 465 at most providers.

Email is the slowest of the three. Use it as a backup.

The password is stored in `config.json` in plain text. The file is readable only by your Mac user account, and `.gitignore` keeps it out of git. Revoke the app password in your Google account if you stop using this.

## Sign-ins and store settings

The watcher sees exactly what its Chrome window sees. No store needs you to sign in for stock checks to work. Some stores show stock for a location, so set that once in the watcher's Chrome window. Chrome remembers it.

| Store | What to set in the watcher's Chrome window | Sign in needed to check? |
| --- | --- | --- |
| London Drugs | Nothing, if you gave a postal code in setup. The watcher opens the store picker on each pass, searches your postal code and reads every nearby store. Without a postal code, set "My Store" on the page by hand and only that store is checked. | No |
| Costco | Set your delivery postal code when the site asks. Stock is shown for that postal code. | No to check. A membership is needed to buy. |
| Walmart | Set your postal code or store at the top of the page. The starter category page is filtered to items sold by Walmart. | No |
| Staples | Choose your store. Delivery stock is the same everywhere. Pickup stock is for the store you chose. | No |
| Best Buy | On a product page, open the Pick Up tab and enter your postal code. Store pickup is checked within 50 km of it, and Best Buy guesses a default that may be far from you. The starter category page uses the "Best Buy Only" filter so marketplace sellers are left out. | No |
| Amazon.ca | Set your delivery postal code at the top left. | No |
| EB Games, Visions, Canada Computers | Nothing. | No |

Signing in does help you buy faster. If you are signed in at a store in the browser you will use to buy, with a saved address and payment method, checkout takes seconds. On a phone, that means the store's app or your phone browser, since the alert opens there.

Stores sometimes show a "verify you are human" page to the watcher's tabs. The watcher cannot pass those and does not try. It slows down for that store and warns you after three failed reads in a row. Best Buy is the exception. It refuses the watcher for stretches and then lets it back in, so its warning is held until the page has been unreadable for two hours. Change `warn_after_minutes_by_store` in `config.json` to adjust that. Click through the check yourself in that tab and it recovers on the next pass.

## Choosing what to be alerted for

Setup asks which models you want and whether you want bundles, console-only listings or both. You can also edit `config.json` directly.

```json
"want": {"models": ["digital", "disc", "pro"], "bundles": true, "console_only": true, "refurbished": false},
"price_ceiling": {"digital": 800, "disc": 870, "pro": 1150, "bundle_extra": 150}
```

The price ceilings filter out resellers. A listing priced above the ceiling for its model is ignored. Raise the numbers if list prices go up. Prices are in Canadian dollars.

To add a page, add an entry to `pages` with the address and a name that says which model it is.

```json
{"url": "https://www.staples.ca/products/...", "name": "PS5 Disc (Staples)"}
```

## Everyday commands

| Command | What it does |
| --- | --- |
| `python3 watch.py status` | Shows when each page was last read and what is buyable now |
| `python3 watch.py check` | Runs one pass now and sends any alerts |
| `python3 watch.py check --dry-run` | Runs one pass and sends nothing |
| `python3 watch.py test-alert` | Sends a test alert on every channel you set up |
| `python3 watch.py snapshot` | Saves what each page showed, for working out why a page reads wrong |
| `python3 watch.py setup` | Changes your answers |
| `python3 watch.py uninstall` | Stops the background watcher |

The log is at `~/Library/Logs/canada-ps5-restock-watch.log`.

Once a day, at 9 in the morning, you get a short summary by ntfy so you know the watcher is still running. Change `daily_summary_hour` in `config.json` to move it.

## Limits

- It runs only while the Mac is awake and you are logged in. A closed laptop checks nothing. To keep a plugged-in Mac awake, open System Settings, then Battery or Energy, and turn on the option that prevents sleeping when the display is off.
- Each store is checked about every 75 to 90 seconds, and Best Buy every 5 minutes. Popular restocks can sell out faster than that.
- The rules that read each page were tuned in December 2026 while every console was sold out. Expect a false alert or a missed one when a store changes its page. Run `python3 watch.py snapshot` and open an issue with what the page showed, after removing your postal code and account name from the file.
- Best Buy refuses requests from a browser that reloads its pages often. The watcher loads one Best Buy page every 5 minutes: the category page, which shows all three consoles. The three product pages stay in the list but are not loaded unless you raise `pages_per_check_by_store` for Best Buy in `config.json`. If Chrome shows "Access Denied" on bestbuy.ca, delete the bestbuy.ca cookies in Chrome and leave the slower pace in place.
- Staples alerts arrive one check late. Its page gives no clear wording for "in stock for delivery", so that case is judged by the sold-out wording being gone, and it must be seen on two checks in a row before an alert is sent. A pickup count above zero alerts at once.
- The page behind every stock alert is saved in `state/evidence`. If an alert was wrong, that file shows what the watcher saw.
- An alert means the page said the console could be added to a cart. Stock can be gone by the time you tap the link.
- Chrome keeps about 25 tabs open and reloads them all day. Expect some battery and memory use.
- macOS only. The watcher drives Chrome through AppleScript.

## Troubleshooting

**Every page shows "could not read the tab".** Turn on View, Developer, "Allow JavaScript from Apple Events" in Chrome.

**"Not allowed to send Apple events".** Open System Settings, then Privacy and Security, then Automation, and allow Terminal and python3 to control Google Chrome.

**The watcher's window comes to the front.** It should not. Run `python3 watch.py status` and open an issue with the contents of `state/focus.log`.

**No alerts and no daily summary.** Run `python3 watch.py status`. If the last pass was long ago, run `python3 watch.py install` again.

**I closed the watcher's Chrome window.** It opens a new one on the next pass. You may need to set store locations again if you also cleared Chrome's data.

**Lots of pages fail on a weak connection.** When pages at three or more stores fail in the same pass, the watcher treats it as a poor connection and does not warn about each store. If it lasts 30 minutes you get one message. To pause checks, run `python3 watch.py uninstall`, and run `python3 watch.py install` to resume.

**A page always shows PROBLEM.** Open that tab and look. It is usually a bot check, a location prompt, or a product page that no longer exists.

## Uninstall

```
python3 watch.py uninstall
```

Then delete the folder. Nothing else is left behind except the log file named above.

## A note on store terms

This reloads public product pages in your own browser at about the pace of a person refreshing by hand. Store terms of use often restrict automated access. Read them and decide for yourself. Keep the check interval where it is or slower, and do not run this on many machines.

## Changes

See [CHANGELOG.md](CHANGELOG.md).

## Credit

The idea came from [onigamark/ps5-tracker](https://github.com/onigamark/ps5-tracker). This project is a separate codebase written from scratch.

## Licence

MIT. See `LICENSE`.
