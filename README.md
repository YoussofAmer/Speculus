# Speculus

A three-panel boilerplate: documents from the [Congress.gov API](https://github.com/LibraryOfCongress/api.congress.gov)
on the left, the open document in the middle, and your annotations on the right.

## Run

Needs Python 3.9+ and nothing else (SQLite 3.35+, which comes with it).

    cp .env.example .env    # then paste in your API key
    python3 server.py       # http://localhost:8000

Get a free key at https://api.congress.gov/sign-up/. Without one the app uses
`DEMO_KEY`, which works but hits its rate limit quickly.

## Put it online for free

[Render](https://render.com) runs the site and [Neon](https://neon.com) keeps the database.

1. In Neon, create a project and copy its connection string (it starts with `postgresql://`).
2. In Render, choose **New > Blueprint** and pick this repository. Render reads `render.yaml`.
3. When asked, paste the Neon string as `DATABASE_URL` and your Congress.gov key as `CONGRESS_API_KEY`.

Free Render sites sleep after 15 minutes without visitors and take up to a minute to wake.

## Files

- `server.py`: serves `public/`, proxies the API (keeping the key off the page), fetches document text and handles accounts, annotations, votes, comments and the inbox
- `categories.py`: the categories and the words that sort bills into them; edit the words to tune it
- `bill_status.py`: works out how far a bill got (introduced, passed, vetoed...) for the coloured tags
- `sources.py`: reads committee reports for the studies they cite and how they explain each section of a bill
- `title_words.txt`: words and word pairs common in bill titles, used for search suggestions; `make_title_words.py` rebuilds it
- `auth.py`: password hashing, session tokens, recovery codes and login throttling
- `db.py`: the tables (`users`, `sessions`, `bills`, `bill_versions`, `annotations`, `votes`, `comments`, `notifications`, `reports`, `strikes`, `suspensions`) and every query
- `profanity.py`: the swear word and slur filter; edit its lists to tune it (they contain offensive words)
- `load_notable_bills.py`: saves the text of well-known bills and recent laws, so that they open fast and are in the sitemap
- `notable_bills.py`: the notable bills on the home page, by topic, and the names people know them by
- `make_moderator.py`: gives an account the moderator role, or takes it away
- `public/app.js`: the three panels and their events
- `public/highlights.js`: selections, character offsets and `<mark>` rendering
- `public/layout.js`: finds the paragraphs, headings and tables in a bill's plain text
- `public/store.js`: the page's copy of the annotations, saved to the server as they change
- `public/style.css`: colours are variables at the top; the frame is dark and the reading panel is light unless the visitor switches it
- `public/paper.js`: draws the torn paper behind the reading panel
- `public/theme.js`: the reading panel's light or dark switch
- `public/panels.js`: the handles that resize the side panels
- `public/icon.svg`: the browser tab icon
- `public/robots.txt`: what search engines may crawl

## Good to know

- Locally, everything is stored in `speculus.db`, created on first run and ignored by git. Back it up to keep
  your notes. With `DATABASE_URL` set, everything is stored in that PostgreSQL database instead.
  That needs the driver in `requirements.txt`; if you installed it in `.venv`, start with `.venv/bin/python server.py`.
- Notes are private until their author makes them public. Public notes never name the author; they show
  only the author's trust score: votes for minus votes against, totalled separately for left-wing (blue),
  moderate (purple) and right-wing (red) voters. Upvotes and downvotes on notes are those votes.
- Highlights have one neutral colour. Each public note has a bar from blue to red placed by who upvoted it:
  (right-wing minus left-wing) divided by all upvotes. Moderates pull it to the middle; downvotes do not move it.
- Each browser can make one account. A random cookie tells browsers apart, so a private window or cleared cookies get
  around it. Deleting an account frees the browser, unless the account was suspended.
- Logins and requests that may ask Congress.gov are limited per browser, with a higher limit per network so that a class can
  use the site together (`LIMITS` in `server.py`). The counts are kept in memory and start again with the server.
- Limits: 20,000 characters per note, 10,000 per highlight, 2,000 notes per account. Notes can only be added to bills whose
  text this server has downloaded itself.
- A note needs at least one source (a web link) before it can be public. The server checks that it is a link,
  not that the page supports the note. Notes that were public before this rule stay, marked as having no source.
- A public note says "Edited" with the time once its words or sources change, even if it was private in between.
  Locking its comments does not count.
- Comments need no source and are anonymous too: people are "Reader 1", "Reader 2" within one note. Only the writer
  can edit a comment. The note's author can delete any comment on it, or lock them all. Limit: 20 per person per 10 minutes.
- Swear words and slurs are refused in public notes, source titles, links and comments, including common disguises
  (sh1t, f.u.c.k, f**k). Private notes are not checked, and neither is quoted bill text. English only, and some
  disguises will get through, so reporting still matters. Mild words such as "damn" are allowed.
- Logged-in readers can report a public note or comment. Reports wait for a moderator, who hides it or keeps it;
  nothing is hidden automatically, because a group could use that to silence people. Moderators do not see who wrote
  or reported anything. To make someone a moderator, run `.venv/bin/python make_moderator.py USERNAME`.
- Moderators see how many things by the same writer were hidden, and can suspend that writer for 7 days, 30 days or
  until it is lifted. Nothing is automatic. A suspended person can read, keep private notes and delete things, but not
  publish, comment, vote or report. Someone can still get around it by making another account.
- The inbox lists comments and upvotes on your notes. An open page checks every 2 minutes while someone is using it.
- `PUBLIC=1` accepts outside visitors, sends login cookies over HTTPS only, and allows 100 new accounts per
  network address per day.
- A forgotten password can only be reset with the account's recovery code, which is shown once, when the account is made.
  Only its hash is stored, so nobody can look it up. It works once: a reset logs the account out everywhere and gives a new
  code. Logged-in people can replace theirs with their password; accounts made before this existed have none until they do.
- Annotations belong to one text version of a bill, because positions differ between versions.
- The Congress.gov API has no title search, so the search box uses GovInfo's search (same API key) plus bills already saved
  in the database. It covers every Congress since 1993 and also accepts numbers such as "HR 3684". Half-typed words
  are finished from `title_words.txt`, a list of words common in bill titles; `make_title_words.py` rebuilds it.
  A law whose bill was first published under another name can be missed until someone opens or lists that bill.
- Every bill has its own address, such as `/bill/119/hr/1`, with `?version=` for an older text. The server fills
  `index.html` with that bill's title and text, so search engines can read it without `/api/`; `app.js` takes over from there.
  `/sitemap.xml` lists the bills whose newest text is saved. If the site moves, change its address in `SITE`
  (`server.py`), `index.html` and `robots.txt`.
- Category counts only cover documents already loaded.
- Until a bill is opened, its category is a guess from the words in its title or its committee, so some are wrong.
- Without `PUBLIC=1` the server listens on localhost only.
