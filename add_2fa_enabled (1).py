#!/usr/bin/env python3
"""
Add a per-account "2FA enabled" switch to Seleno.

What it does (all in one run):
  1. DB:        adds user.two_fa_enabled (BOOLEAN NOT NULL DEFAULT 1) to
                instance/Data.db. Every existing and future account has it ON.
                A timestamped copy of the DB is made first.
  2. Model:     models/user.py       -> new `two_fa_enabled` column.
  3. Login:     controllers/auth.py  -> accounts with the flag OFF log in with
                their password only; no emailed code is asked for.
  4. Profile:   templates/profile.html -> shows Enabled / Disabled.

There is no UI to change the flag yet. Manage it in the DB, e.g.:
    sqlite3 instance/Data.db "UPDATE user SET two_fa_enabled = 0 WHERE username = 'alice';"
    sqlite3 instance/Data.db "UPDATE user SET two_fa_enabled = 1 WHERE username = 'alice';"

Usage (run from the Seleno repo root, or pass the path):
    python add_2fa_enabled.py                 # apply
    python add_2fa_enabled.py --dry-run       # show what would change
    python add_2fa_enabled.py /path/to/Seleno

Safe to re-run: steps that are already applied are skipped. If any code anchor
cannot be found (the files changed upstream), nothing is written at all.
Stop the server before running, and restart it afterwards.
"""
import argparse
import difflib
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

COLUMN = "two_fa_enabled"

# ---------------------------------------------------------------- code edits
# Each edit: (relative path, "already applied" marker, anchor text, replacement)
# The anchor must occur exactly once in the file.

MODEL_ANCHOR = "    current_2fa_code = db.Column(EncryptedString(64))\n"
MODEL_NEW = MODEL_ANCHOR + (
    "    # Whether this account is asked for an emailed 2FA code at login.\n"
    "    # On by default; switched per account in the DB for now (no UI yet).\n"
    "    two_fa_enabled = db.Column(db.Boolean, default=True, server_default='1', nullable=False)\n"
)

AUTH_ANCHOR = (
    "            else:\n"
    "                # Regular 2FA flow for other connections\n"
)
AUTH_NEW = (
    "            elif not user.two_fa_enabled:\n"
    "                # 2FA switched off for this account (set in the DB): password is enough\n"
    "                login_user(user, remember=True)\n"
    "                flash(_('Login successful!'), 'success')\n"
    "                sec_logger.info(json.dumps({'event': 'login_success', 'user_id': user.id, 'method': 'password_2fa_disabled'}))\n"
    "                return redirect(url_for('home.home'))\n"
    + AUTH_ANCHOR
)

PROFILE_ANCHOR = (
    '<p class="small text-muted">Email-based 2FA is enabled for your account.</p>\n'
)
_I = " " * 28  # indentation of that line in profile.html
PROFILE_NEW = (
    "{% if current_user.two_fa_enabled %}\n"
    f'{_I}<p class="small text-muted"><span class="badge bg-success">Enabled</span> '
    "A code is emailed to you when you log in from a device that isn't trusted.</p>\n"
    f"{_I}{{% else %}}\n"
    f'{_I}<p class="small text-muted"><span class="badge bg-secondary">Disabled</span> '
    "No email code is asked for when you log in.</p>\n"
    f"{_I}{{% endif %}}\n"
)

EDITS = [
    ("models/user.py", "two_fa_enabled = db.Column", MODEL_ANCHOR, MODEL_NEW),
    ("controllers/auth.py", "elif not user.two_fa_enabled", AUTH_ANCHOR, AUTH_NEW),
    ("templates/profile.html", "current_user.two_fa_enabled", PROFILE_ANCHOR, PROFILE_NEW),
]


def plan_edit(root: Path, rel: str, marker: str, anchor: str, new: str):
    """Return (path, old_text, new_text or None if already applied)."""
    path = root / rel
    if not path.is_file():
        sys.exit(f"ERROR: {rel} not found under {root}")
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    if marker in text:
        return path, text, None
    count = text.count(anchor)
    if count != 1:
        sys.exit(
            f"ERROR: expected the anchor to appear exactly once in {rel} "
            f"but found {count}. The file has changed upstream; nothing was written."
        )
    return path, text, text.replace(anchor, new, 1)


def find_db(root: Path) -> Path:
    return root / "instance" / "Data.db"


def db_has_column(db: Path) -> bool:
    con = sqlite3.connect(db)
    try:
        cols = [r[1] for r in con.execute('PRAGMA table_info("user")')]
    finally:
        con.close()
    if not cols:
        sys.exit('ERROR: no "user" table in the database.')
    return COLUMN in cols


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", nargs="?", default=".", help="Seleno repo root (default: current directory)")
    ap.add_argument("--dry-run", action="store_true", help="show changes without writing anything")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    if not (root / "Server.py").is_file() or not (root / "models" / "user.py").is_file():
        sys.exit(f"ERROR: {root} doesn't look like the Seleno repo root (Server.py / models/user.py missing).")

    # --- validate everything before touching anything
    planned = [(rel, *plan_edit(root, rel, marker, anchor, new)) for rel, marker, anchor, new in EDITS]

    db = find_db(root)
    have_db = db.is_file()
    need_column = False
    if have_db:
        need_column = not db_has_column(db)
    else:
        print(f"NOTE: {db} doesn't exist yet. Code will be patched; the column is created by the app "
              f"on first start (db.create_all) because the model now defines it.")

    # --- report / apply code edits
    for rel, path, old, new in planned:
        if new is None:
            print(f"[skip] {rel}: already patched")
            continue
        print(f"[edit] {rel}")
        if args.dry_run:
            diff = difflib.unified_diff(old.splitlines(True), new.splitlines(True), f"a/{rel}", f"b/{rel}", n=1)
            sys.stdout.writelines(diff)
        else:
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(new)

    # --- DB
    if have_db:
        if not need_column:
            print(f"[skip] database: user.{COLUMN} already exists")
        elif args.dry_run:
            print(f'[db]   would run: ALTER TABLE "user" ADD COLUMN {COLUMN} BOOLEAN NOT NULL DEFAULT 1')
        else:
            backup = db.with_name(f"{db.name}.bak-{datetime.now():%Y%m%d-%H%M%S}")
            shutil.copy2(db, backup)
            print(f"[db]   backup written: {backup}")
            con = sqlite3.connect(db)
            try:
                with con:
                    con.execute(f'ALTER TABLE "user" ADD COLUMN {COLUMN} BOOLEAN NOT NULL DEFAULT 1')
                total, on = con.execute(f'SELECT COUNT(*), SUM({COLUMN}) FROM "user"').fetchone()
            finally:
                con.close()
            print(f"[db]   added user.{COLUMN}; {on or 0}/{total} existing accounts have 2FA on")

    print("\nDry run only, nothing written." if args.dry_run else "\nDone. Restart the Seleno server.")
    print("To turn 2FA off for one account:")
    print("  sqlite3 instance/Data.db \"UPDATE user SET two_fa_enabled = 0 WHERE username = 'NAME';\"")


if __name__ == "__main__":
    main()
