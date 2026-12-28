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

- `server.py`: serves `public/`, proxies the API (keeping the key off the page), fetches document text and saves annotations
- `db.py`: the SQLite tables (`bills`, `bill_versions`, `annotations`) and every query
- `public/app.js`: the three panels and their events
- `public/highlights.js`: selections, character offsets and `<mark>` rendering
- `public/store.js`: the page's copy of the annotations, saved to the server as they change
- `public/style.css`: colours are variables at the top; light and dark follow the system

## Good to know

- Everything is stored in `glasslaw.db`, created on first run and ignored by git. Back it up to keep your notes.
- There are no accounts yet: anyone who can reach the server can read and change every note.
- Annotations belong to one text version of a bill, because positions differ between versions.
- The API has no keyword search for bills, so the filter box only covers documents already loaded.
- The server listens on localhost only and is meant for development.
