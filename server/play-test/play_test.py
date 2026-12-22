#!/usr/bin/env python3
"""Sign-ups for the Google Play test. Standard library only.

  play_test.py serve               receive sign-ups on 127.0.0.1 (nginx forwards POST /play-test/join)
  play_test.py list                every sign-up: id, address, state, dates
  play_test.py watch               print the id of each person waiting, and of each new one as it arrives
  play_test.py state ID STATE      waiting | invited | asked | rejected
  play_test.py delete ADDRESS      forget one person
  play_test.py purge               forget everybody, when the test is over

The web side can only add. Reading is these commands, on the server, as root or the service's user.
Addresses are never written to a log.
"""
import json
import os
import re
import sqlite3
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = os.environ.get("PLAY_TEST_DB", "/var/lib/daylo-play-test/signups.db")
PORT = int(os.environ.get("PLAY_TEST_PORT", "8095"))
ORIGIN = os.environ.get("PLAY_TEST_ORIGIN", "https://daylo.henfrydls.com")
MAX_BODY = 1024
MAX_PER_DAY = int(os.environ.get("PLAY_TEST_MAX_PER_DAY", "300"))
STATES = ("waiting", "invited", "asked", "rejected")
ADDRESS = re.compile(
    r"[A-Za-z0-9_%+-]+(?:\.[A-Za-z0-9_%+-]+)*"
    r"@(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z]{2,}"
)


def connect():
    os.umask(0o077)  # the file and its journal are for this user alone
    db = sqlite3.connect(DB, timeout=10)
    db.execute("pragma secure_delete = on")  # a deleted address is overwritten, not just unlinked
    db.execute(
        "create table if not exists signups (id integer primary key autoincrement,"
        " email text not null unique, state text not null default 'waiting',"
        " created integer not null, changed integer not null)"
    )
    return db


def clean(value):
    """The address in lower case, or None if it is not one."""
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    local = value.split("@")[0]
    ok = len(value) <= 254 and len(local) <= 64 and ADDRESS.fullmatch(value)
    return value if ok else None


def add(email):
    """False when the day's limit is reached. Somebody already on the list is not added twice."""
    now = int(time.time())
    db = connect()
    try:
        with db:
            db.execute("begin immediate")
            if db.execute("select 1 from signups where email = ?", (email,)).fetchone():
                return True
            today = db.execute("select count(*) from signups where created > ?", (now - 86400,)).fetchone()[0]
            if today >= MAX_PER_DAY:
                return False
            db.execute("insert into signups (email, created, changed) values (?, ?, ?)", (email, now, now))
            return True
    finally:
        db.close()


class Handler(BaseHTTPRequestHandler):
    timeout = 10
    server_version = "play-test"
    sys_version = ""

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = True

    def do_POST(self):
        if self.path != "/play-test/join":
            return self.reply(404, {"error": "not found"})
        # A form on another site cannot send JSON or our Origin without the browser stopping it.
        if self.headers.get("Origin") != ORIGIN:
            return self.reply(403, {"error": "origin"})
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, {"error": "type"})
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self.reply(411, {"error": "length"})
        if not 0 < size <= MAX_BODY:
            return self.reply(413, {"error": "size"})
        try:
            body = json.loads(self.rfile.read(size))
        except (ValueError, RecursionError):
            return self.reply(400, {"error": "email"})
        if not isinstance(body, dict):
            return self.reply(400, {"error": "email"})
        if body.get("website"):  # the field people never see: a robot filled it in, and is told nothing
            return self.reply(202, {"ok": True})
        email = clean(body.get("email"))
        if email is None:
            return self.reply(400, {"error": "email"})
        try:
            added = add(email)
        except sqlite3.Error as error:
            print(f"could not save a sign-up: {type(error).__name__}", file=sys.stderr, flush=True)
            return self.reply(500, {"error": "server"})
        # The same answer for a new address and a known one, so nobody can ask who is on the list.
        return self.reply(202, {"ok": True}) if added else self.reply(429, {"error": "busy"})

    def log_message(self, *args):
        pass


def waiting():
    db = connect()
    try:
        return [row[0] for row in db.execute("select id from signups where state = 'waiting' order by id")]
    finally:
        db.close()


def watch(every=5):
    """Ids only, so an address never travels in a notification. Started again, it repeats whoever still waits."""
    told = set()
    while True:
        for i in waiting():
            if i not in told:
                told.add(i)
                print(f"waiting {i}", flush=True)
        time.sleep(every)


def main(args):
    if args == ["serve"]:
        connect().close()
        ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    elif args == ["list"]:
        day = lambda t: time.strftime("%Y-%m-%d %H:%M", time.localtime(t))
        for i, email, state, created, changed in connect().execute("select * from signups order by id"):
            print(i, email, state, day(created), day(changed), sep="\t")
    elif args == ["watch"]:
        watch()
    elif len(args) == 3 and args[0] == "state" and args[2] in STATES:
        with connect() as db:
            done = db.execute("update signups set state = ?, changed = ? where id = ?",
                              (args[2], int(time.time()), args[1])).rowcount
        print(f"{done} changed")
        return 0 if done else 1
    elif len(args) == 2 and args[0] == "delete":
        with connect() as db:
            done = db.execute("delete from signups where email = ?", (args[1].strip().lower(),)).rowcount
        print(f"{done} deleted")
        return 0 if done else 1
    elif args == ["purge"]:
        with connect() as db:
            done = db.execute("delete from signups").rowcount
        print(f"{done} deleted")
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
