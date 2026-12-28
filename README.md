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

- `server.py`: serves `public/`, proxies the API (keeping the key off the page) and fetches document text
- `public/app.js`: the three panels and their events
- `public/highlights.js`: selections, character offsets and `<mark>` rendering
- `public/store.js`: annotation storage (localStorage); replace this to add a backend
- `public/style.css`: colours are variables at the top; light and dark follow the system

## Good to know

- Annotations belong to one text version of a bill, because positions differ between versions.
- The API has no keyword search for bills, so the filter box only covers documents already loaded.
- The server listens on localhost only and is meant for development.
