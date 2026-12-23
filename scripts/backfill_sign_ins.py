"""Fill user_sign_ins from the old logs, for sign-ins made before it existed.

The security log recorded who signed in (login_success, login_2fa_required,
login_failed, ...) but not from where; the request log recorded every POST to
/login with its address and browser but not who it was. Each security event is
paired with the POST to /login or /login/2FA nearest before it (within 5 s).
Events with no such request are skipped.

Rows are written with source='backfill'; running it again replaces them.
login_2fa_required only shows the password was right and a code was sent, so
those rows have success NULL ("code sent").

    venv/bin/python scripts/backfill_sign_ins.py            # dry run: counts only
    venv/bin/python scripts/backfill_sign_ins.py --write    # replace the backfilled rows

The server must have been started once since UserSignIn was added, so the table exists.
"""
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta

DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'instance', 'Data.db')
FMT = '%Y-%m-%d %H:%M:%S.%f'

# security log event -> (method, success, which login page the POST went to)
EVENTS = {
    'login_2fa_required': ('password_2fa', None, '/login'),
    'login_failed': ('wrong_password', False, '/login'),
    'login_disabled_attempt': ('account_disabled', False, '/login'),
    'login_2fa_failed': ('wrong_2fa_code', False, '/login/2'),
    'login_2fa_disabled_attempt': ('account_disabled', False, '/login/2'),
}
SUCCESS_METHODS = {'local_bypass': 'local_bypass', 'trusted_device': 'trusted_device',
                   'password_2fa_disabled': 'password', 'password_2fa': 'password_2fa'}


def _ts(text):
    text = text if '.' in text else text + '.000000'
    return datetime.strptime(text[:26], FMT)


def main(write):
    conn = sqlite3.connect(DB)
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='user_sign_ins'").fetchone():
        sys.exit('user_sign_ins does not exist yet: restart the server once, then run this again.')
    users = {name: uid for uid, name in conn.execute('SELECT id, username FROM user')}
    user_ids = set(users.values())

    rows, unmatched, unknown = [], 0, 0
    q = ("SELECT created_at, message FROM security_logs WHERE message LIKE '{\"event\": \"login%' "
         "ORDER BY created_at")
    for created_at, message in conn.execute(q).fetchall():
        try:
            event = json.loads(message)
        except ValueError:
            continue
        name = event.get('event')
        if name == 'login_success':
            method = SUCCESS_METHODS.get(event.get('method'), event.get('method') or 'unknown')
            success, page = True, ('/login/2' if method == 'password_2fa' else '/login')
        elif name in EVENTS:
            method, success, page = EVENTS[name]
        else:
            continue
        uid = event.get('user_id')
        if uid is None and event.get('username') is not None:
            uid = users.get(event['username'])
        try:
            uid = int(uid)
        except (TypeError, ValueError):
            uid = None
        if uid not in user_ids:
            unknown += 1
            continue

        when = _ts(created_at)
        req = conn.execute(
            "SELECT client_ip, headers_json, path FROM request_logs WHERE method = 'POST' AND path LIKE ? "
            "AND created_at BETWEEN ? AND ? ORDER BY created_at DESC LIMIT 1",
            (page + '%', (when - timedelta(seconds=5)).strftime(FMT), (when + timedelta(seconds=1)).strftime(FMT)),
        ).fetchone()
        if not req or req[0] in (None, '', 'unknown', 'system'):
            unmatched += 1
            continue
        try:
            ua = (json.loads(req[1] or '{}').get('User-Agent') or '')[:512] or None
        except ValueError:
            ua = None
        rows.append((uid, created_at, req[0][:64], ua, method, success, 'backfill'))

    print(f'{len(rows)} sign-in rows matched to an address, {unmatched} events with no matching request, '
          f'{unknown} for usernames/ids that are not accounts')
    by_user = {}
    for r in rows:
        by_user.setdefault(r[0], set()).add(r[2])
    for uid, ips in sorted(by_user.items()):
        name = next((n for n, i in users.items() if i == uid), '?')
        print(f'  #{uid} {name}: {sum(1 for r in rows if r[0] == uid)} rows, {len(ips)} address(es)')

    if not write:
        print('Dry run: nothing written. Add --write to store them.')
        return
    with conn:
        conn.execute("DELETE FROM user_sign_ins WHERE source = 'backfill'")
        conn.executemany('INSERT INTO user_sign_ins (user_id, created_at, ip_address, user_agent, method, success, source) '
                         'VALUES (?, ?, ?, ?, ?, ?, ?)', rows)
    print(f'Wrote {len(rows)} rows.')


if __name__ == '__main__':
    main('--write' in sys.argv)
