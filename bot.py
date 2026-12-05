"""Trap Verdict Telegram bot (requests long-polling). Needs TELEGRAM_BOT_TOKEN."""
import os, sys, json, time, threading, requests
import scanner, db, watch

HERE = os.path.dirname(os.path.abspath(__file__))
ADMIN_ID = os.environ.get('TELEGRAM_ADMIN_ID')  # optional: restrict /stats
WELCOME = (
    "🛡 Trap Verdict\n"
    "Paste any Solana contract address (CA) for an instant Trap Verdict.\n\n"
    "/watch <CA> — live exit alerts (free trial: 1 coin)\n"
    "/watches — list your active watches\n"
    "/unwatch <CA> — stop watching\n"
    "/top — today's trending-coin trap count\n"
    "/pro — Hold Watch Pro ($19/mo) waitlist, unlimited watches\n\n"
    "Not financial advice. SAFE never means safe."
)
CHECKLIST_PDF = os.path.join(HERE, 'checklist', 'trap-checklist.pdf')
CHECKLIST_CAPTION = (
    "Your free Memecoin Trap Checklist 🔒\n\n"
    "Checks 1–6 are built into this bot. Paste any Solana contract address here "
    "and get a SAFE / CAUTION / TRAP verdict in seconds."
)
_checklist_file_id = None


def parse_command(text):
    text = (text or '').strip()
    cmd, _, arg = text.partition(' ')
    return cmd.split('@')[0].lower(), arg.strip()


def is_checklist_start(text):
    cmd, arg = parse_command(text)
    return cmd == '/start' and arg.lower() == 'checklist'


def top_summary():
    try:
        s = json.load(open(os.path.join(HERE, 'reports', 'top50_latest.json')))['summary']
        return (f"🔥 {s['TRAP']}/{s['total_scanned']} trending Solana coins flagged as TRAP "
                f"({s['CAUTION']} caution, {s['SAFE']} no obvious traps)\nScanned {s['generated_at']}")
    except Exception:
        return 'No Top 50 scan yet. Run top50_scan.py first.'


def handle(c, uid, username, text, quotes=None):
    """Returns reply text. Pure of Telegram I/O so it is testable.

    quotes: optional {ca: pair} map so /watches can be tested without a network call.
    """
    text = (text or '').strip()
    cmd, arg = parse_command(text)
    db.touch_user(c, uid, username)
    if cmd == '/start' or cmd == '/help':
        if is_checklist_start(text):
            db.record_event(c, uid, 'checklist')
        return WELCOME
    if cmd == '/pro':
        new = db.add_waitlist(c, uid, username)
        return ('✅ You are on the Hold Watch Pro waitlist ($19/mo). Early members get first access.' if new
                else '✅ You are already on the Hold Watch Pro waitlist.')
    if cmd == '/top':
        return top_summary()
    if cmd == '/stats':
        if ADMIN_ID and str(uid) != ADMIN_ID:
            return 'Not authorised.'
        return 'Day 7 metrics: ' + json.dumps(db.stats(c))
    if cmd == '/watch':
        if not scanner.is_valid_ca(arg):
            return 'Usage: /watch <Solana CA>'
        if db.active_watches(c, uid) >= 1:
            db.add_waitlist(c, uid, username)
            return ('🔔 Free trial covers 1 coin. Join the Hold Watch Pro ($19/mo) waitlist for unlimited watches: /pro.\n'
                    'You have been added to the waitlist. /watches to see your current coin, /unwatch <CA> to swap.')
        r = scanner.scan(arg, with_holders=False)
        p = r.get('pair')
        if not p:
            return 'Could not find market data for that CA, so I cannot set a baseline.'
        fake = p['mcap_usd'] > 0 and p['liq_usd'] > p['mcap_usd']
        db.add_watch(c, uid, arg, p['liq_usd'], p['mcap_usd'], symbol=p.get('symbol'), fake_liq=fake)
        db.record_scan(c, uid, username, arg, r['verdict'])
        return (f"🔔 Watching ${p['symbol']}. Baseline liq ${p['liq_usd']:,.0f}, mcap ${p['mcap_usd']:,.0f}.\n"
                "I'll DM you if LP drains ≥25% (or falls under $1,000), market cap dumps ≥35%, "
                "or a fake-liquidity (liq > mcap) flip appears. Checked every 60s.")
    if cmd == '/unwatch':
        if not scanner.is_valid_ca(arg):
            return 'Usage: /unwatch <Solana CA>'
        if db.unwatch(c, uid, arg):
            return f'✅ Stopped watching {arg}. /watch <CA> to add another (free trial: 1 coin).'
        return 'You are not watching that CA. /watches to see your list.'
    if cmd == '/watches':
        rows = db.list_active_watches(c, uid)
        if quotes is None and rows:
            try:
                quotes = scanner.fetch_pairs_batch([w['ca'] for w in rows])
            except Exception:
                quotes = {}
        return watch.format_watch_list(rows, quotes or {})
    if scanner.is_valid_ca(text):
        r = scanner.scan(text)
        db.record_scan(c, uid, username, text, r['verdict'])
        return scanner.format_telegram_card(r)
    return 'Paste a Solana contract address, or send /start.'


def _send(api, chat_id, text):
    requests.post(api + 'sendMessage', json={'chat_id': chat_id, 'text': text,
                  'disable_web_page_preview': True}, timeout=20)


def _send_checklist(api, chat_id):
    """Send the trap checklist PDF, reusing a cached Telegram file_id when possible."""
    global _checklist_file_id
    if _checklist_file_id:
        r = requests.post(api + 'sendDocument', json={
            'chat_id': chat_id, 'document': _checklist_file_id, 'caption': CHECKLIST_CAPTION,
        }, timeout=20)
        try:
            if r.json().get('ok'):
                return True
        except Exception:
            pass
        _checklist_file_id = None
    if not os.path.isfile(CHECKLIST_PDF):
        return False
    with open(CHECKLIST_PDF, 'rb') as f:
        r = requests.post(
            api + 'sendDocument',
            data={'chat_id': chat_id, 'caption': CHECKLIST_CAPTION},
            files={'document': ('Memecoin-Trap-Checklist.pdf', f, 'application/pdf')},
            timeout=60,
        )
    data = r.json()
    if data.get('ok'):
        _checklist_file_id = data['result']['document']['file_id']
        return True
    raise RuntimeError(data)


def main():
    token = os.environ.get('TELEGRAM_BOT_TOKEN')
    if not token:
        print('TELEGRAM_BOT_TOKEN is not set. Get one from @BotFather, then run:\n  TELEGRAM_BOT_TOKEN=xxx python3 bot.py')
        sys.exit(1)
    api = f'https://api.telegram.org/bot{token}/'
    c = db.conn(); offset = None
    threading.Thread(target=watch.poller_loop,
                     args=(lambda uid, text: _send(api, uid, text), 60),
                     daemon=True).start()
    print('Trap Verdict bot running (Hold Watch 60s poller on)...', flush=True)
    while True:
        try:
            r = requests.get(api + 'getUpdates', params={'timeout': 30, 'offset': offset}, timeout=40).json()
            for u in r.get('result', []):
                offset = u['update_id'] + 1
                m = u.get('message') or {}
                if not m.get('text'):
                    continue
                f = m['from']
                try:
                    reply = handle(c, f['id'], f.get('username'), m['text'])
                    if is_checklist_start(m['text']):
                        _send_checklist(api, m['chat']['id'])
                        continue
                except Exception as e:
                    reply = f'Scan failed, try again shortly. ({type(e).__name__})'
                _send(api, m['chat']['id'], reply)
        except Exception as e:
            print('poll error', e, flush=True); time.sleep(3)


if __name__ == '__main__':
    main()
