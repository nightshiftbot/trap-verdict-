import os, tempfile, scanner, db, bot, watch

P = lambda **k: {**dict(liq_usd=50000, mcap_usd=200000, sells_24h=100, buys_24h=100), **k}
M = lambda **k: {**dict(mint_authority=None, freeze_authority=None, supply=10**9, decimals=6), **k}
C = {'top1_pct': 3.0, 'top10_pct': 20.0}


def test_liq_gt_mcap():
    v, f, _ = scanner.classify(P(liq_usd=300000), M(), C); assert v == 'TRAP' and 'liq>mcap' in f
def test_mint_authority():
    v, f, _ = scanner.classify(P(), M(mint_authority='Abc'), C); assert v == 'TRAP' and 'mintAuthority' in f
def test_freeze_authority():
    v, f, _ = scanner.classify(P(), M(freeze_authority='Abc'), C); assert v == 'TRAP' and 'freezeAuthority' in f
def test_clean_safe():
    v, _, r = scanner.classify(P(), M(), C); assert v == 'SAFE' and 'high risk' in r[-1]
def test_caution_concentration():
    v, f, _ = scanner.classify(P(), M(), {'top1_pct': 25, 'top10_pct': 40}); assert v == 'CAUTION'
def test_extreme_conc_dead_lp():
    assert scanner.classify(P(), M(), {'top1_pct': 60, 'top10_pct': 90})[0] == 'TRAP'
    assert 'dead_lp' in scanner.classify(P(liq_usd=200, mcap_usd=5000), M(), C)[1]
def test_issuer_bridged_caution():
    # known bridge authority: ZEC-like (liq > mcap artifact), QTC-like, STRK-like -> CAUTION
    br = M(mint_authority='FvULawNPGBbuwYus74ECaQoV1oH9Tk6XPN7VPN51NYds')
    v, f, r = scanner.classify(P(liq_usd=3661107, mcap_usd=23330), br, None)
    assert v == 'CAUTION' and 'issuer_bridged' in f and 'liq>mcap' not in f and 'Issuer/bridged token' in r[0]
    v, f, _ = scanner.classify(P(liq_usd=1264330, mcap_usd=15351689), br, C); assert v == 'CAUTION'
    v, f, _ = scanner.classify(P(liq_usd=65961, mcap_usd=283774972), br, C); assert v == 'CAUTION'
    # xStock (name hint + issuer authorities)
    v, _, _ = scanner.classify(P(liq_usd=136875, mcap_usd=83465433, name='SpaceX xStock'),
                               M(mint_authority='Abc', freeze_authority='Def'), None); assert v == 'CAUTION'
    # generic big issuer token: mcap>=10M, liq>=100k, only mint/freeze
    v, f, _ = scanner.classify(P(liq_usd=500000, mcap_usd=50_000_000), M(mint_authority='Zzz'), C)
    assert v == 'CAUTION' and 'issuer_bridged' in f
    # still TRAP: small-cap active mint / freeze, liq>mcap, extreme concentration, dead LP even with issuer authority
    assert scanner.classify(P(liq_usd=50000, mcap_usd=2_000_000), M(mint_authority='Zzz'), C)[0] == 'TRAP'
    assert scanner.classify(P(liq_usd=500000, mcap_usd=5_000_000), M(freeze_authority='Zzz'), C)[0] == 'TRAP'
    assert scanner.classify(P(liq_usd=500000, mcap_usd=50_000_000), M(mint_authority='Zzz'), {'top1_pct': 60, 'top10_pct': 90})[0] == 'TRAP'
    assert scanner.classify(P(liq_usd=60_000_000, mcap_usd=50_000_000), M(mint_authority='Zzz'), C)[0] == 'TRAP'
    assert scanner.classify(P(liq_usd=500, mcap_usd=50_000_000), br, C)[0] == 'TRAP'
    assert scanner.classify(P(liq_usd=300000), M(), C)[0] == 'TRAP'


def test_valid_ca():
    assert scanner.is_valid_ca('So11111111111111111111111111111111111111112') and not scanner.is_valid_ca('0xabc')


def _watch(**k):
    return {**dict(id=1, user_id=9, ca='CAxxxx', symbol='X',
                   baseline_liq=10000, baseline_mcap=50000, baseline_fake_liq=0,
                   last_alert_liq=None, last_alert_mcap=None, fake_liq_alerted=0), **k}


def test_lp_drain_and_dedup():
    w = _watch()
    # -10% is not enough
    a = watch.evaluate_alerts(w, {'liq_usd': 9000, 'mcap_usd': 50000, 'symbol': 'X'})
    assert a == []
    # -25% fires
    a = watch.evaluate_alerts(w, {'liq_usd': 7500, 'mcap_usd': 50000, 'symbol': 'X'})
    assert len(a) == 1 and a[0]['type'] == 'lp_drain' and a[0]['level'] == 7500
    w['last_alert_liq'] = 7500
    # same level does not re-fire
    a = watch.evaluate_alerts(w, {'liq_usd': 7500, 'mcap_usd': 50000, 'symbol': 'X'})
    assert a == []
    # further -25% leg (7500 * 0.75 = 5625) re-fires
    a = watch.evaluate_alerts(w, {'liq_usd': 5600, 'mcap_usd': 50000, 'symbol': 'X'})
    assert len(a) == 1 and a[0]['type'] == 'lp_drain'


def test_lp_below_1000():
    w = _watch(baseline_liq=8000)
    a = watch.evaluate_alerts(w, {'liq_usd': 900, 'mcap_usd': 50000, 'symbol': 'X'})
    assert any(x['type'] == 'lp_drain' for x in a)
    # already-thin baseline under $1k does not instantly fire without a 25% drop
    w2 = _watch(baseline_liq=800)
    a2 = watch.evaluate_alerts(w2, {'liq_usd': 700, 'mcap_usd': 50000, 'symbol': 'X'})
    assert a2 == []


def test_fake_liq_flip_and_dedup():
    w = _watch()
    # not fake
    a = watch.evaluate_alerts(w, {'liq_usd': 10000, 'mcap_usd': 40000, 'symbol': 'X'})
    assert a == []
    a = watch.evaluate_alerts(w, {'liq_usd': 50000, 'mcap_usd': 45000, 'symbol': 'X'})
    assert [x['type'] for x in a] == ['fake_liq']
    w['fake_liq_alerted'] = 1
    a = watch.evaluate_alerts(w, {'liq_usd': 50000, 'mcap_usd': 45000, 'symbol': 'X'})
    assert a == []
    # already fake at baseline does not fire
    w3 = _watch(baseline_liq=20000, baseline_mcap=15000, baseline_fake_liq=1)
    assert watch.evaluate_alerts(w3, {'liq_usd': 25000, 'mcap_usd': 14000, 'symbol': 'X'}) == []


def test_sharp_dump_and_dedup():
    w = _watch(baseline_mcap=100000)
    # -30% is not enough
    assert watch.evaluate_alerts(w, {'liq_usd': 10000, 'mcap_usd': 70000, 'symbol': 'X'}) == []
    a = watch.evaluate_alerts(w, {'liq_usd': 10000, 'mcap_usd': 65000, 'symbol': 'X'})
    assert len(a) == 1 and a[0]['type'] == 'dump'
    w['last_alert_mcap'] = 65000
    assert watch.evaluate_alerts(w, {'liq_usd': 10000, 'mcap_usd': 65000, 'symbol': 'X'}) == []
    # further -25% of last alerted mcap (65000 * 0.75 = 48750)
    a = watch.evaluate_alerts(w, {'liq_usd': 10000, 'mcap_usd': 48000, 'symbol': 'X'})
    assert len(a) == 1 and a[0]['type'] == 'dump'


def test_poll_watches_dedup_and_persist():
    d = tempfile.mkdtemp(); c = db.conn(os.path.join(d, 't.db'))
    wid = db.add_watch(c, 42, 'TokenCA111111111111111111111111111111111', 10000, 50000, symbol='X', fake_liq=False)
    sent = []
    quotes = {'TokenCA111111111111111111111111111111111': {'liq_usd': 6000, 'mcap_usd': 50000, 'symbol': 'X', 'url': 'https://x'}}
    n = watch.poll_watches(lambda u, t: sent.append((u, t)), c=c, quotes=quotes)
    assert n == 1 and sent[0][0] == 42 and 'HOLD WATCH ALERT' in sent[0][1] and 'LP Drain' in sent[0][1]
    row = db.all_active_watches(c)[0]
    assert row['last_alert_liq'] == 6000
    sent.clear()
    n = watch.poll_watches(lambda u, t: sent.append((u, t)), c=c, quotes=quotes)
    assert n == 0 and sent == []  # deduped
    # further -25% from 6000
    quotes['TokenCA111111111111111111111111111111111']['liq_usd'] = 4000
    n = watch.poll_watches(lambda u, t: sent.append((u, t)), c=c, quotes=quotes)
    assert n == 1 and 'LP Drain' in sent[0][1]


def test_db_and_bot():
    d = tempfile.mkdtemp(); c = db.conn(os.path.join(d, 't.db'))
    db.record_scan(c, 1, 'a', 'x', 'TRAP'); db.record_scan(c, 1, 'a', 'y', 'SAFE'); db.record_scan(c, 2, 'b', 'x', 'SAFE')
    assert db.add_waitlist(c, 1, 'a') and not db.add_waitlist(c, 1, 'a')
    s = db.stats(c); assert s['unique_scanners'] == 2 and s['total_scans'] == 3 and s['waitlist'] == 1
    start = bot.handle(c, 9, 'z', '/start')
    assert 'Paste any Solana contract address' in start
    assert '/watch <CA>' in start and '/watches' in start and '/unwatch <CA>' in start and '/top' in start and '/pro' in start
    assert 'waitlist' in bot.handle(c, 9, 'z', '/pro')
    assert '"waitlist": 2' in bot.handle(c, 9, 'z', '/stats')
    ca = 'TokenCA111111111111111111111111111111111'
    db.add_watch(c, 9, ca, 12000, 80000, symbol='PEPE', fake_liq=False)
    listed = bot.handle(c, 9, 'z', '/watches', quotes={})
    assert 'PEPE' in listed and ca in listed and '12,000' in listed
    assert 'Usage: /unwatch' in bot.handle(c, 9, 'z', '/unwatch')
    assert 'Stopped watching' in bot.handle(c, 9, 'z', f'/unwatch {ca}')
    empty = bot.handle(c, 9, 'z', '/watches', quotes={})
    assert 'no active watches' in empty.lower()
    # cap at 1
    db.add_watch(c, 9, ca, 12000, 80000, symbol='PEPE', fake_liq=False)
    msg = bot.handle(c, 9, 'z', '/watch So11111111111111111111111111111111111111112')
    assert 'Free trial covers 1 coin' in msg


def test_checklist_start():
    d = tempfile.mkdtemp(); c = db.conn(os.path.join(d, 't.db'))
    assert not bot.is_checklist_start('/start')
    assert not bot.is_checklist_start('/start foo')
    assert not bot.is_checklist_start('/help checklist')
    assert not bot.is_checklist_start('/pro checklist')
    assert bot.is_checklist_start('/start checklist')
    assert bot.is_checklist_start('/start@TrapVerdictBot checklist')
    assert bot.is_checklist_start('/START CHECKLIST')
    # /start checklist still returns the normal welcome and registers the user
    start = bot.handle(c, 9, 'z', '/start checklist')
    assert 'Paste any Solana contract address' in start
    s = db.stats(c)
    assert s['users'] == 1 and s['checklist_grabs'] == 1 and s['unique_scanners'] == 0
    bot.handle(c, 9, 'z', '/start checklist')
    assert db.stats(c)['checklist_grabs'] == 2
    bot.handle(c, 10, 'y', '/start')
    bot.handle(c, 11, 'x', '/start other')
    s = db.stats(c)
    assert s['users'] == 3 and s['checklist_grabs'] == 2
    c2 = db.conn(os.path.join(d, 'empty.db'))
    assert db.stats(c2)['checklist_grabs'] == 0


def test_send_checklist_caches_file_id():
    calls = []
    class R:
        def json(self):
            return {'ok': True, 'result': {'document': {'file_id': 'fileABC'}}}
    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return R()
    orig = bot.requests.post
    prev = bot._checklist_file_id
    prev_pdf = bot.CHECKLIST_PDF
    fd, tmp_pdf = tempfile.mkstemp(suffix='.pdf')
    os.close(fd)
    bot.requests.post = fake_post
    bot._checklist_file_id = None
    bot.CHECKLIST_PDF = tmp_pdf
    try:
        assert bot._send_checklist('https://api.telegram.org/botTOK/', 123) is True
        url, kw = calls[0]
        assert url.endswith('sendDocument')
        assert kw['files']['document'][0] == 'Memecoin-Trap-Checklist.pdf'
        assert kw['data']['caption'] == bot.CHECKLIST_CAPTION
        assert kw['data']['chat_id'] == 123
        assert bot._checklist_file_id == 'fileABC'
        assert bot._send_checklist('https://api.telegram.org/botTOK/', 456) is True
        url, kw = calls[1]
        assert url.endswith('sendDocument')
        assert kw['json']['document'] == 'fileABC'
        assert kw['json']['chat_id'] == 456
        assert kw['json']['caption'] == bot.CHECKLIST_CAPTION
        assert 'files' not in kw
    finally:
        bot.requests.post = orig
        bot._checklist_file_id = prev
        bot.CHECKLIST_PDF = prev_pdf
        os.remove(tmp_pdf)


def test_live_scan():
    for ca in ['So11111111111111111111111111111111111111112', 'EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v']:
        r = scanner.scan(ca)
        assert r['verdict'] in ('TRAP', 'CAUTION', 'SAFE') and r['mint'], r['errors']
        assert r['pair'] and r['pair']['liq_usd'] > 0
        card = scanner.format_telegram_card(r); assert '/watch' in card and ca in card
        print(ca[:6], r['verdict'], r['flags'])


if __name__ == '__main__':
    n = 0
    for k, f in list(globals().items()):
        if k.startswith('test_'):
            f(); n += 1; print('PASS', k)
    print(f'{n} tests passed')
