"""Hold Watch alert evaluation and polling (pure logic + DexScreener batch quotes)."""
import time
import scanner
import db

LP_DRAIN_PCT = 0.25
DUMP_PCT = 0.35
REFIRE_PCT = 0.25
DEAD_LP = 1000.0


def _pct_drop(old, new):
    if not old or old <= 0:
        return 0.0
    return (old - new) / old


def is_fake_liq(liq, mcap):
    return mcap > 0 and liq > mcap


def evaluate_alerts(watch, current):
    """Return a list of alert dicts: {type, level, headline, detail}.

    Types: lp_drain, dump, fake_liq.
    Dedup: each type fires once, then only again on a further -25% leg down
    (fake_liq fires once until it clears).
    """
    alerts = []
    liq = float(current.get('liq_usd') or 0)
    mcap = float(current.get('mcap_usd') or 0)
    base_liq = float(watch.get('baseline_liq') or 0)
    base_mcap = float(watch.get('baseline_mcap') or 0)
    last_liq = watch.get('last_alert_liq')
    last_mcap = watch.get('last_alert_mcap')
    fake_alerted = bool(watch.get('fake_liq_alerted'))
    base_fake = bool(watch.get('baseline_fake_liq'))

    # LP drain: first fire at -25% from baseline or drop below $1,000
    # (below $1k only if baseline was at or above $1k).
    drain = False
    if last_liq is None:
        if base_liq > 0 and liq <= base_liq * (1 - LP_DRAIN_PCT):
            drain = True
        elif base_liq >= DEAD_LP and liq < DEAD_LP:
            drain = True
    else:
        if float(last_liq) > 0 and liq <= float(last_liq) * (1 - REFIRE_PCT):
            drain = True
    if drain:
        drop = _pct_drop(base_liq, liq) * 100
        if liq < DEAD_LP and (last_liq is None or float(last_liq) >= DEAD_LP):
            detail = (f'Liquidity fell to ${liq:,.0f} (under $1,000) from a baseline of ${base_liq:,.0f}'
                      f' ({drop:.0f}% down).')
        else:
            detail = (f'Liquidity fell {drop:.0f}% from ${base_liq:,.0f} → ${liq:,.0f}.')
        alerts.append({'type': 'lp_drain', 'level': liq, 'headline': 'LP Drain', 'detail': detail})

    # Sharp dump: first fire at -35% from baseline mcap, then further -25% legs
    dump = False
    if last_mcap is None:
        if base_mcap > 0 and mcap <= base_mcap * (1 - DUMP_PCT):
            dump = True
    else:
        if float(last_mcap) > 0 and mcap <= float(last_mcap) * (1 - REFIRE_PCT):
            dump = True
    if dump:
        drop = _pct_drop(base_mcap, mcap) * 100
        detail = f'Market cap fell {drop:.0f}% from ${base_mcap:,.0f} → ${mcap:,.0f}.'
        alerts.append({'type': 'dump', 'level': mcap, 'headline': 'Sharp Dump', 'detail': detail})

    # Fake-liquidity flip: liq > mcap becomes true when it wasn't at watch start
    now_fake = is_fake_liq(liq, mcap)
    if now_fake and not base_fake and not fake_alerted:
        detail = (f'Fake-liquidity signature flipped on: liquidity ${liq:,.0f} is now greater than '
                  f'market cap ${mcap:,.0f}.')
        alerts.append({'type': 'fake_liq', 'level': 1, 'headline': 'Fake-Liquidity Flip', 'detail': detail})

    return alerts


def format_alert(watch, current, alert):
    symbol = current.get('symbol') or watch.get('symbol') or '?'
    ca = watch.get('ca', '')
    url = current.get('url') or f'https://dexscreener.com/solana/{ca}'
    return (
        f"🚨 HOLD WATCH ALERT — ${symbol}\n\n"
        f"{alert['headline']}\n{alert['detail']}\n\n"
        f"CA: {ca}\n{url}\n\n"
        "Not financial advice. /watches to review, /unwatch <CA> to stop."
    )


def format_watch_list(rows, quotes=None):
    quotes = quotes or {}
    if not rows:
        return 'You have no active watches. /watch <CA> to add one (free trial: 1 coin).'
    lines = [f'👁 Your watches ({len(rows)}/1 free)']
    for w in rows:
        ca = w['ca']
        q = quotes.get(ca) or {}
        sym = q.get('symbol') or w.get('symbol') or '?'
        base_liq, base_mcap = float(w['baseline_liq'] or 0), float(w['baseline_mcap'] or 0)
        lines.append(f'\n${sym}')
        lines.append(f'CA: {ca}')
        if q:
            liq, mcap = float(q['liq_usd']), float(q['mcap_usd'])
            liq_d = _pct_drop(base_liq, liq) * 100
            mc_d = _pct_drop(base_mcap, mcap) * 100
            lines.append(f'LP ${liq:,.0f} now vs ${base_liq:,.0f} baseline ({liq_d:+.0f}%)')
            lines.append(f'MCap ${mcap:,.0f} now vs ${base_mcap:,.0f} baseline ({mc_d:+.0f}%)')
        else:
            lines.append(f'Baseline LP ${base_liq:,.0f}, mcap ${base_mcap:,.0f} (no live quote)')
    lines.append('\n/unwatch <CA> to stop. Unlimited watches: /pro ($19/mo waitlist).')
    return '\n'.join(lines)


def poll_watches(send_fn, c=None, quotes=None):
    """Check all active watches once. send_fn(user_id, text). Returns alert count."""
    close = False
    if c is None:
        c = db.conn()
        close = True
    try:
        watches = db.all_active_watches(c)
        if not watches:
            return 0
        cas = list({w['ca'] for w in watches})
        if quotes is None:
            quotes = scanner.fetch_pairs_batch(cas)
        sent = 0
        for w in watches:
            q = quotes.get(w['ca'])
            if not q:
                continue
            alerts = evaluate_alerts(w, q)
            if not alerts:
                continue
            kw = {}
            for a in alerts:
                send_fn(w['user_id'], format_alert(w, q, a))
                sent += 1
                if a['type'] == 'lp_drain':
                    kw['last_alert_liq'] = a['level']
                elif a['type'] == 'dump':
                    kw['last_alert_mcap'] = a['level']
                elif a['type'] == 'fake_liq':
                    kw['fake_liq_alerted'] = 1
            db.update_watch_alerts(c, w['id'], **kw)
        return sent
    finally:
        if close:
            c.close()


def poller_loop(send_fn, interval=60):
    print(f'Hold Watch poller started (every {interval}s)', flush=True)
    while True:
        try:
            n = poll_watches(send_fn)
            if n:
                print(f'Hold Watch sent {n} alert(s)', flush=True)
        except Exception as e:
            print('watch poller error', type(e).__name__, e, flush=True)
        time.sleep(interval)
