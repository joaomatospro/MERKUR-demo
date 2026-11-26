# MERKUR (demo)

MERKUR is a life-organiser web app I built for myself and my partner: budget, work hours, projects,
mountain trips, gear, books, recipes, cocktails, groceries and to-dos in one place. It runs on my own Mac,
not in the cloud, and we open it from our phones through a private network.

This repository is the demo version. **All the people, money, places and notes in it are made up.**
Alex and Sam are fictional, and the pictures are drawn in code (`demo/art.html`), not taken from shops.

![Home](docs/screenshots/desk-home.jpg)

## Try it (macOS or Linux, Python 3.9+)

```sh
git clone https://github.com/joaomatospro/MERKUR-demo.git
cd MERKUR-demo
./demo.command          # builds the fake data the first time, then opens http://localhost:8790
```

Log in as **alex** or **sam**, password **merkur-demo**. Run `./demo.command --reset` to start over.
The demo keeps everything in `demo-data/`, which git ignores. Nothing is installed and nothing is sent online
unless you use a lookup button (book by ISBN, cocktail photos, shop link).

## What's inside

| | |
|---|---|
| **Budget** | Payday-to-payday months, bills, a daily allowance that re-spreads what's left, loans and money owed to friends, bank CSV/XLSX import |
| **Agenda** | Clock in/out per person, 40 h week target, extra-hours balance, month calendar and chart |
| **Projects** | Workshop/tech projects with parts lists, budget vs spent, photo albums |
| **Expeditions** | Mountain trip planner: team, shared gear and pack weights, day-by-day altitude plan, huts, map (GPX), budget, checklist |
| **Lists** | Gear (mountaineering, camping, snow, EDC), tech inventory, books (ISBN lookup), wishlist with "whose wish", groceries by aisle, to-dos, notes |
| **Kitchen** | Recipes, desserts, and 69 classic cocktails with a "what can I make with my bar" filter |
| **Extras** | Inbox that sorts dropped text/links with a local AI model (LM Studio), two-way sync with an Obsidian vault, Face ID / Touch ID login (WebAuthn), recovery codes |

## How it's built

- Pure Python 3 standard library: `http.server`, `sqlite3`, no frameworks and no `pip install`. About 11 000 lines.
- Pages are rendered on the server as HTML. CSS is layered (base style, then glass, HUD, sidebar and layout layers), with a little plain JavaScript.
- One SQLite file. Most lists share one `items` table (a kind plus JSON fields), so a new field needs no migration.
- Security: PBKDF2 password hashes, hashed session tokens, same-origin checks on every form post, login lockout, passkeys,
  and a private TLS certificate for https over Tailscale. The app never listens on the open internet.
- 53 automated tests: `python3 -m unittest discover -s tests`

## Screenshots

| | |
|---|---|
| ![Budget](docs/screenshots/desk-budget.jpg) | ![Agenda](docs/screenshots/desk-agenda.jpg) |
| ![Project](docs/screenshots/desk-project.jpg) | ![Expedition](docs/screenshots/desk-expedition.jpg) |
| ![Expedition gear](docs/screenshots/desk-expedition-gear.jpg) | ![Mountaineering gear](docs/screenshots/desk-mountaineering.jpg) |
| ![Cocktails](docs/screenshots/desk-cocktails.jpg) | ![Wishlist](docs/screenshots/desk-wishlist.jpg) |

Phone:

<p>
<img src="docs/screenshots/phone-home.jpg" width="190" alt="Home on a phone">
<img src="docs/screenshots/phone-budget.jpg" width="190" alt="Budget on a phone">
<img src="docs/screenshots/phone-expedition.jpg" width="190" alt="Expedition on a phone">
<img src="docs/screenshots/phone-groceries.jpg" width="190" alt="Groceries on a phone">
</p>

The full app guide (phone access, logins, Face ID) is in [docs/app-guide.md](docs/app-guide.md).

---
Designed and built by João Matos. The name comes from the Merkur offshore wind farm (54.03° N · 6.55° E).
