"""Makes an account a moderator, who can hide reported notes and comments.

    .venv/bin/python make_moderator.py USERNAME             # in the database that .env names: the live one
    .venv/bin/python make_moderator.py USERNAME --remove

There is no page for this on the site, so nobody can give themselves the role there.
"""
import sys

import db
import server

names = [a for a in sys.argv[1:] if a != "--remove"]
if len(names) != 1:
    sys.exit(__doc__)
server.load_env()
db.init()
on = "--remove" not in sys.argv
if not db.set_moderator(names[0], on):
    sys.exit(f"There is no account called {names[0]}.")
print(f"{names[0]} is {'now' if on else 'no longer'} a moderator. Reload the page to see the change.")
