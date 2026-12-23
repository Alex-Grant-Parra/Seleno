"""Everything the server holds on one user, for the admin's "User data" page and
its exports (a subject access request, say).

Rows are found by looking at the models rather than by a fixed list, so a new
table with a foreign key to user.id shows up here without changes:

- the user's own row (secrets such as the password hash are left out);
- every row of every table that names the user in a user column (a foreign key
  to user.id, or an integer column named like ``*_user_id`` / ``changed_by``);
- rows left by the same email address without an account link (guest orders,
  contact messages sent while logged out); emails are encrypted with a random
  nonce, so these tables are read through and compared after decryption;
- the rows that hang off those (a contact thread's replies, an order's items,
  a checkout's transactions and events);
- sign-ins (models.user.UserSignIn): when, from which IP address and browser;
- security log entries that carry the user's id or username;
- files on disk: camera_photos/<id>/ and contact attachments.
"""
import csv
import io
import json
import os
import re
import zipfile
from datetime import date, datetime

from sqlalchemy import inspect as sa_inspect, or_

from app.db import db

REPO = os.path.realpath(os.path.join(os.path.dirname(__file__), '..'))
CAMERA_PHOTOS_DIR = os.path.join(REPO, 'camera_photos')

# Never shown or exported: they would let someone log in or act as the user
_REDACT_KEYS = {'password', 'totp_secret', 'current_2fa_code', 'token_hash', 'device_fingerprint'}
REDACTED = '[redacted]'

# Rows that belong with a parent row already collected: (parent table, child table, child column)
_CHILDREN = [
    ('contact_message', 'contact_message_entry', 'contact_id'),
    ('store_orders', 'store_order_items', 'order_id'),
    ('sumup_checkouts', 'sumup_transactions', 'checkout_record_id'),
    ('sumup_checkouts', 'sumup_events', 'checkout_record_id'),
]

# Friendlier headings than the table names; anything else gets its table name tidied up
_TITLES = {
    'account_status_history': 'Account status history',
    'booking_audit_events': 'Booking audit events',
    'capture_plans': 'Capture plans',
    'client_release_submission': 'Client release reviews',
    'contact_message': 'Contact messages',
    'contact_message_entry': 'Contact message thread entries',
    'frame_meta': 'Album frames',
    'photos': 'Photos',
    'projects': 'Projects',
    'saved_capture_plans': 'Saved capture plans',
    'stacks': 'Stacks',
    'store_orders': 'Store orders',
    'store_order_items': 'Store order items',
    'sumup_checkouts': 'Payment checkouts',
    'sumup_transactions': 'Payment transactions',
    'sumup_events': 'Payment events',
    'telescope_availability_blocks': 'Telescope availability blocks',
    'telescope_booking_locks': 'Telescope booking locks',
    'telescope_bookings': 'Telescope bookings',
    'telescope_shares': 'Telescope shares',
    'telescopes': 'Telescopes',
    'trusted_device': 'Trusted devices',
    'uploads': 'Telescope uploads',
}

_MODEL_MODULES = (
    'models.user', 'models.album', 'models.booking', 'models.capture_plan', 'models.client_release',
    'models.contact', 'models.contact_thread', 'models.payment', 'models.photo', 'models.store',
    'models.tables', 'models.telescope_offline', 'models.telescope_share', 'models.trusted_device',
)


def _load_models():
    # Make sure every model is mapped, whichever blueprints this process has imported
    import importlib
    for name in _MODEL_MODULES:
        try:
            importlib.import_module(name)
        except Exception:
            pass
    models = {}
    for mapper in db.Model.registry.mappers:
        table = getattr(mapper.class_, '__table__', None)
        if table is not None and table.name not in models:
            models[table.name] = mapper.class_
    return models


def _is_redacted(key):
    k = key.lower()
    return k in _REDACT_KEYS or 'secret' in k or 'password' in k or k.endswith('_hash')


def _plain(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f'<{len(value)} bytes>'
    return value


def _row_dict(obj):
    out = {}
    for attr in sa_inspect(type(obj)).column_attrs:
        key = attr.key
        try:
            value = getattr(obj, key)
        except Exception as exc:  # a value that will not decrypt, say
            value = f'<unreadable: {exc.__class__.__name__}>'
        if _is_redacted(key):
            value = REDACTED if value not in (None, '') else None
        elif key.endswith('_json') and isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                pass
        out[key] = _plain(value)
    return out


def _user_columns(model):
    # The columns of this model that hold a user id
    cols = []
    for attr in sa_inspect(model).column_attrs:
        col = attr.columns[0]
        refs_user = any(fk.column.table.name == 'user' and fk.column.name == 'id' for fk in col.foreign_keys)
        named_like = attr.key.endswith('user_id') or attr.key == 'changed_by'
        if refs_user or named_like:
            cols.append(attr)
    return cols


def _pk(obj):
    return tuple(sa_inspect(obj).identity or ())


def _title(table):
    return _TITLES.get(table) or table.replace('_', ' ').capitalize()


class _Section:
    def __init__(self, table):
        self.table = table
        self.title = _title(table)
        self.rows = {}   # pk -> row dict (with _matched_on)

    def add(self, obj, reason):
        key = _pk(obj)
        row = self.rows.get(key)
        if row is None:
            row = _row_dict(obj)
            row['_matched_on'] = []
            self.rows[key] = row
        if reason not in row['_matched_on']:
            row['_matched_on'].append(reason)
        return row

    def as_dict(self):
        rows = list(self.rows.values())
        columns = []
        for row in rows:
            for k in row:
                if k not in columns:
                    columns.append(k)
        if '_matched_on' in columns:   # last, so the record's own columns come first
            columns.remove('_matched_on')
            columns.append('_matched_on')
        return {'table': self.table, 'title': self.title, 'count': len(rows), 'columns': columns, 'rows': rows}


_LOG_ID_RE = r'user_id"?\s*[:=]\s*"?{id}(?![0-9])'
_LOG_NAME_RE = r'"username"\s*:\s*{name}'


def _security_events(user):
    """Security log entries that carry this user's id or username."""
    from models.logging import SecurityLog, WebsocketSecurityLog
    id_re = re.compile(_LOG_ID_RE.format(id=int(user.id)))
    name_re = re.compile(_LOG_NAME_RE.format(name=re.escape(json.dumps(user.username))))
    events = []

    def matches(*texts):
        blob = '\n'.join(t for t in texts if t)
        return bool(id_re.search(blob) or name_re.search(blob))

    like = ['%user_id%', '%"username"%']
    q = SecurityLog.query.filter(or_(*[c.like(p) for c in (SecurityLog.message, SecurityLog.details_json,
                                                           SecurityLog.payload_json) for p in like]))
    for row in q.order_by(SecurityLog.created_at.desc()).limit(20000):
        if matches(row.message, row.details_json, row.payload_json):
            events.append({
                'source': 'security_logs', 'id': row.id, 'created_at': _plain(row.created_at),
                'level': row.level, 'event_type': row.event_type, 'client_ip': row.client_ip,
                'path': row.path, 'user_agent': row.user_agent, 'message': row.message,
                'details': row.details_json, 'payload': row.payload_json,
            })
    q = WebsocketSecurityLog.query.filter(or_(*[WebsocketSecurityLog.payload_json.like(p) for p in like]))
    for row in q.order_by(WebsocketSecurityLog.created_at.desc()).limit(20000):
        if matches(row.payload_json):
            events.append({
                'source': 'websocket_security_logs', 'id': row.id, 'created_at': _plain(row.created_at),
                'level': row.level, 'event_type': row.event, 'client_ip': row.client_ip,
                'path': None, 'user_agent': None, 'message': None, 'details': None,
                'payload': row.payload_json,
            })
    events.sort(key=lambda e: e['created_at'] or '', reverse=True)
    return events


def _event_summary(event):
    # A short readable line for the page: the event name and the rest of its fields
    for text in (event.get('message'), event.get('payload'), event.get('details')):
        if not text:
            continue
        try:
            data = json.loads(text)
        except ValueError:
            return text
        if isinstance(data, dict):
            name = data.pop('event', None) or event.get('event_type') or ''
            rest = ', '.join(f'{k}={v}' for k, v in data.items())
            return f'{name}: {rest}' if rest else name
        return text
    return event.get('event_type') or ''


def _inside(path, root):
    try:
        return os.path.commonpath([os.path.realpath(path), root]) == root
    except ValueError:
        return False


def _files(user, sections):
    """Files on disk that belong to the user: (absolute path, path in the export, size, mtime)."""
    found = {}
    user_dir = os.path.join(CAMERA_PHOTOS_DIR, str(int(user.id)))
    if os.path.isdir(user_dir):
        for dirpath, dirnames, filenames in os.walk(user_dir):
            dirnames.sort()
            for name in sorted(filenames):
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, user_dir)
                found[os.path.realpath(full)] = ('camera_photos/' + rel.replace(os.sep, '/'), 'Camera photos & album')
    for table in ('contact_message', 'contact_message_entry'):
        section = sections.get(table)
        if not section:
            continue
        for row in section.rows.values():
            path = row.get('file_path')
            if path and os.path.isfile(path) and _inside(path, REPO):
                name = row.get('original_filename') or os.path.basename(path)
                found.setdefault(os.path.realpath(path),
                                 (f'contact_attachments/{table}-{row.get("id")}-{os.path.basename(name)}',
                                  'Contact attachments'))
    out = []
    for full, (arcname, kind) in found.items():
        try:
            st = os.stat(full)
        except OSError:
            continue
        out.append({'path': full, 'arcname': arcname, 'kind': kind, 'size': st.st_size,
                    'modified': datetime.utcfromtimestamp(st.st_mtime).isoformat()})
    out.sort(key=lambda f: f['arcname'])
    return out


def collect_user_data(user, generated_by=None):
    """Everything held on ``user``, as plain JSON-able data."""
    models = _load_models()
    user_model = models.get('user')
    sections = {}

    def section(table):
        if table not in sections:
            sections[table] = _Section(table)
        return sections[table]

    # Rows that name the user in a user column
    for table, model in sorted(models.items()):
        if table == 'user':
            continue
        cols = _user_columns(model)
        if not cols:
            continue
        rows = model.query.filter(or_(*[c.class_attribute == user.id for c in cols])).all()
        for obj in rows:
            for c in cols:
                if getattr(obj, c.key) == user.id:
                    section(table).add(obj, c.key)

    # Rows left under the same email without an account link
    email = (user.email or '').strip().lower()
    if email:
        for table, model in sorted(models.items()):
            if table == 'user' or 'email' not in {a.key for a in sa_inspect(model).column_attrs}:
                continue
            for obj in model.query.all():
                try:
                    other = (obj.email or '').strip().lower()
                except Exception:
                    continue
                if other == email:
                    section(table).add(obj, 'email')

    # Rows that belong to rows already collected
    for parent, child, column in _CHILDREN:
        model = models.get(child)
        if model is None or parent not in sections:
            continue
        parent_ids = [row['id'] for row in sections[parent].rows.values() if row.get('id') is not None]
        if not parent_ids:
            continue
        for obj in model.query.filter(getattr(model, column).in_(parent_ids)).all():
            section(child).add(obj, f'{parent}.{column}')

    events = _security_events(user)
    for e in events:
        e['summary'] = _event_summary(e)
    files = _files(user, sections)

    profile = _row_dict(user) if user_model is not None else {}
    profile['account_age_days'] = user.account_age_days()
    profile['is_enabled'] = user.is_enabled()

    # Sign-ins get a section of their own (and the per-address summary) instead of a generic table
    sign_in_section = sections.pop('user_sign_ins', None)
    sign_ins = sorted(sign_in_section.as_dict()['rows'] if sign_in_section else [],
                      key=lambda r: r.get('created_at') or '', reverse=True)
    for row in sign_ins:
        row.pop('_matched_on', None)

    ips = {}

    def seen(ip, when, signed_in=False, failed=False, user_agent=None):
        if not ip:
            return
        entry = ips.setdefault(ip, {'ip': ip, 'sign_ins': 0, 'failed': 0, 'log_events': 0,
                                    'first_seen': when, 'last_seen': when, 'last_user_agent': None})
        if signed_in:
            entry['sign_ins'] += 1
        elif failed:
            entry['failed'] += 1
        else:
            entry['log_events'] += 1
        entry['first_seen'] = min(entry['first_seen'] or when or '', when or '')
        if (when or '') >= (entry['last_seen'] or ''):
            entry['last_seen'] = when
            entry['last_user_agent'] = user_agent or entry['last_user_agent']

    for row in sign_ins:
        seen(row.get('ip_address'), row.get('created_at'), signed_in=row.get('success') is not False,
             failed=row.get('success') is False, user_agent=row.get('user_agent'))
    for e in events:
        seen(e.get('client_ip'), e['created_at'], user_agent=e.get('user_agent'))

    ordered = sorted(sections.values(), key=lambda s: s.title)
    return {
        'generated_at': datetime.utcnow().isoformat(timespec='seconds') + 'Z',
        'generated_by': generated_by,
        'user': profile,
        'sections': [s.as_dict() for s in ordered],
        'sign_ins': sign_ins,
        'security_events': events,
        'ip_addresses': sorted(ips.values(), key=lambda i: i['last_seen'] or '', reverse=True),
        'files': [{k: f[k] for k in ('arcname', 'kind', 'size', 'modified')} for f in files],
        'files_total_bytes': sum(f['size'] for f in files),
        'redacted_fields_note': 'Passwords, 2FA secrets and token/device hashes are never exported.',
        '_file_paths': {f['arcname']: f['path'] for f in files},
    }


def export_json(data):
    public = {k: v for k, v in data.items() if not k.startswith('_')}
    return json.dumps(public, indent=2, ensure_ascii=False, default=str)


def _csv_text(columns, rows):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(columns)
    for row in rows:
        out = []
        for c in columns:
            v = row.get(c)
            if isinstance(v, (dict, list)):
                v = json.dumps(v, ensure_ascii=False, default=str)
            out.append('' if v is None else v)
        writer.writerow(out)
    return buf.getvalue()


def write_zip(data, fileobj, include_files=False):
    """data.json, a CSV per section and, if asked, the user's files."""
    with zipfile.ZipFile(fileobj, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('data.json', export_json(data))
        zf.writestr('profile.csv', _csv_text(list(data['user'].keys()), [data['user']]))
        for s in data['sections']:
            zf.writestr(f'tables/{s["table"]}.csv', _csv_text(s['columns'], s['rows']))
        if data['ip_addresses']:
            zf.writestr('ip_addresses.csv', _csv_text(['ip', 'sign_ins', 'failed', 'log_events', 'first_seen',
                                                       'last_seen', 'last_user_agent'], data['ip_addresses']))
        if data['sign_ins']:
            zf.writestr('sign_ins.csv', _csv_text(['created_at', 'ip_address', 'method', 'success', 'user_agent',
                                                   'source', 'id'], data['sign_ins']))
        if data['security_events']:
            cols = ['source', 'id', 'created_at', 'level', 'event_type', 'client_ip', 'path',
                    'user_agent', 'summary', 'message', 'details', 'payload']
            zf.writestr('security_events.csv', _csv_text(cols, data['security_events']))
        if data['files']:
            zf.writestr('files.csv', _csv_text(['arcname', 'kind', 'size', 'modified'], data['files']))
        if include_files:
            for arcname, path in data['_file_paths'].items():
                try:
                    # Photos and RAWs are compressed already: store them as they are
                    zf.write(path, 'files/' + arcname, compress_type=zipfile.ZIP_STORED)
                except OSError:
                    pass
