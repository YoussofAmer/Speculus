# Congress reader

A three-panel boilerplate: documents from the [Congress.gov API](https://github.com/LibraryOfCongress/api.congress.gov)
on the left, the open document in the middle, and your annotations on the right.

## Run

Needs Python 3.9+ and nothing else.

    cp .env.example .env    # then paste in your API key
    python3 server.py       # http://localhost:8000

Get a free key at https://api.congress.gov/sign-up/. Without one the app uses
`DEMO_KEY`, which works but hits its rate limit quickly.

## Files

- `server.py`: serves `public/`, proxies the API (keeping the key off the page), fetches document text and handles accounts, annotations and votes
- `categories.py`: the categories and the words that sort bills into them; edit the words to tune it
- `auth.py`: password hashing, session tokens and login throttling
- `db.py`: the SQLite tables (`users`, `sessions`, `bills`, `bill_versions`, `annotations`, `votes`) and every query
- `public/app.js`: the three panels and their events
- `public/highlights.js`: selections, character offsets and `<mark>` rendering
- `public/layout.js`: finds the paragraphs, headings and tables in a bill's plain text
- `public/store.js`: the page's copy of the annotations, saved to the server as they change
- `public/style.css`: colours are variables at the top; light and dark follow the system

## Good to know

- Everything is stored in `glasslaw.db`, created on first run and ignored by git. Back it up to keep your notes.
- Notes are private until their author makes them public. Public notes never name the author; they show
  only the author's trust score: votes for minus votes against, totalled separately for left (blue),
  moderate (purple) and conservative (red) voters.
- Before putting this online: serve it over HTTPS, add `Secure` to the session cookie, and add password resets.
- Annotations belong to one text version of a bill, because positions differ between versions.
- The API has no keyword search for bills, so the filter box and category counts only cover documents already loaded.
- Until a bill is opened, its category is a guess from the words in its title or its committee, so some are wrong.
- The server listens on localhost only and is meant for development.
