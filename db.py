import sqlite3, os, time
DB = os.environ.get('TRAP_DB', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'trap_verdict.db'))

def conn(path=None):
    path = path or DB
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    c = sqlite3.connect(path, check_same_thread=False, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA journal_mode=WAL')
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users(user_id INTEGER PRIMARY KEY, username TEXT, first_seen INTEGER, scan_count INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS scans(id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, user_id INTEGER, ca TEXT, verdict TEXT);
    CREATE TABLE IF NOT EXISTS watches(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, ca TEXT, added_at INTEGER, baseline_liq REAL, baseline_mcap REAL, status TEXT DEFAULT 'active');
    CREATE TABLE IF NOT EXISTS waitlist(user_id INTEGER PRIMARY KEY, username TEXT, joined_at INTEGER);
    CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, user_id INTEGER, source TEXT);
    """)
    cols = {r[1] for r in c.execute('PRAGMA table_info(watches)')}
    for col, typ in [
        ('symbol', 'TEXT'),
        ('baseline_fake_liq', 'INTEGER DEFAULT 0'),
        ('last_alert_liq', 'REAL'),
        ('last_alert_mcap', 'REAL'),
        ('fake_liq_alerted', 'INTEGER DEFAULT 0'),
    ]:
        if col not in cols:
            c.execute(f'ALTER TABLE watches ADD COLUMN {col} {typ}')
    c.commit()
    return c

def touch_user(c, uid, username=None):
    c.execute('INSERT OR IGNORE INTO users(user_id,username,first_seen) VALUES(?,?,?)', (uid, username, int(time.time())))
    c.commit()

def record_event(c, uid, source):
    c.execute('INSERT INTO events(ts,user_id,source) VALUES(?,?,?)', (int(time.time()), uid, source))
    c.commit()

def record_scan(c, uid, username, ca, verdict):
    touch_user(c, uid, username)
    c.execute('INSERT INTO scans(ts,user_id,ca,verdict) VALUES(?,?,?,?)', (int(time.time()), uid, ca, verdict))
    c.execute('UPDATE users SET scan_count=scan_count+1 WHERE user_id=?', (uid,)); c.commit()

def add_waitlist(c, uid, username):
    touch_user(c, uid, username)
    cur = c.execute('INSERT OR IGNORE INTO waitlist(user_id,username,joined_at) VALUES(?,?,?)', (uid, username, int(time.time())))
    c.commit(); return cur.rowcount == 1

def add_watch(c, uid, ca, liq, mcap, symbol=None, fake_liq=False):
    c.execute(
        'INSERT INTO watches(user_id,ca,added_at,baseline_liq,baseline_mcap,symbol,baseline_fake_liq) VALUES(?,?,?,?,?,?,?)',
        (uid, ca, int(time.time()), liq, mcap, symbol, 1 if fake_liq else 0),
    )
    c.commit()
    return c.execute('SELECT last_insert_rowid()').fetchone()[0]

def active_watches(c, uid):
    return c.execute("SELECT COUNT(*) FROM watches WHERE user_id=? AND status='active'", (uid,)).fetchone()[0]

def list_active_watches(c, uid):
    return [dict(r) for r in c.execute("SELECT * FROM watches WHERE user_id=? AND status='active' ORDER BY added_at", (uid,))]

def all_active_watches(c):
    return [dict(r) for r in c.execute("SELECT * FROM watches WHERE status='active'")]

def unwatch(c, uid, ca):
    cur = c.execute("UPDATE watches SET status='stopped' WHERE user_id=? AND ca=? AND status='active'", (uid, ca))
    c.commit()
    return cur.rowcount > 0

def update_watch_alerts(c, watch_id, last_alert_liq=None, last_alert_mcap=None, fake_liq_alerted=None):
    if last_alert_liq is not None:
        c.execute('UPDATE watches SET last_alert_liq=? WHERE id=?', (last_alert_liq, watch_id))
    if last_alert_mcap is not None:
        c.execute('UPDATE watches SET last_alert_mcap=? WHERE id=?', (last_alert_mcap, watch_id))
    if fake_liq_alerted is not None:
        c.execute('UPDATE watches SET fake_liq_alerted=? WHERE id=?', (1 if fake_liq_alerted else 0, watch_id))
    c.commit()

def stats(c):
    q = lambda s: c.execute(s).fetchone()[0]
    return {'unique_scanners': q('SELECT COUNT(DISTINCT user_id) FROM scans'), 'total_scans': q('SELECT COUNT(*) FROM scans'),
            'users': q('SELECT COUNT(*) FROM users'), 'waitlist': q('SELECT COUNT(*) FROM waitlist'),
            'active_watches': q("SELECT COUNT(*) FROM watches WHERE status='active'"),
            'checklist_grabs': q("SELECT COUNT(*) FROM events WHERE source='checklist'")}
