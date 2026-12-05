"""Zero-key Solana token trap analyzer (DexScreener + Tatum / public Solana RPC)."""
import time, requests

DS = 'https://api.dexscreener.com/tokens/v1/solana/'
OFFICIAL = 'https://api.mainnet-beta.solana.com'
TATUM = 'https://solana-mainnet.gateway.tatum.io'
SYSTEM_PROGRAM = '11111111111111111111111111111111'
B58 = set('123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz')
UA = {'user-agent': 'trap-verdict/1'}
RPC_PACE = 0.05
RPC_TIMEOUT = 8


def is_valid_ca(s):
    return isinstance(s, str) and 32 <= len(s) <= 44 and all(c in B58 for c in s)


def rpc(method, params, retries=2):
    # Tatum first for holder queries (public RPC 429s on getTokenLargestAccounts).
    if method in ('getTokenLargestAccounts', 'getMultipleAccounts'):
        urls = [TATUM, OFFICIAL]
    else:
        urls = [OFFICIAL, TATUM]
    last = None
    for url in urls:
        try:
            return _rpc(url, method, params, retries)
        except RuntimeError as e:
            last = e
    raise last or RuntimeError(f'RPC {method} failed')


def _rpc(url, method, params, retries):
    last = None
    for i in range(retries):
        try:
            time.sleep(RPC_PACE)
            r = requests.post(url, json={'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params},
                              headers=UA, timeout=RPC_TIMEOUT)
            if r.status_code == 429:
                last = '429'; time.sleep(0.4 + i); continue
            d = r.json()
            if 'error' in d:
                last = d['error']
                # Don't burn retries on a hard "not found"
                msg = str(d['error'])
                if 'could not find' in msg.lower() or 'not found' in msg.lower():
                    raise RuntimeError(f'RPC {method} failed: {last}')
                time.sleep(0.4 + i); continue
            return d['result']
        except RuntimeError:
            raise
        except Exception as e:
            last = str(e); time.sleep(0.4 + i)
    raise RuntimeError(f'RPC {method} failed: {last}')


def _parse_pair(p):
    created = p.get('pairCreatedAt')
    tx = p.get('txns') or {}
    return {
        'symbol': (p.get('baseToken') or {}).get('symbol'),
        'name': (p.get('baseToken') or {}).get('name'),
        'price_usd': float(p.get('priceUsd') or 0),
        'mcap_usd': float(p.get('marketCap') or p.get('fdv') or 0),
        'liq_usd': float((p.get('liquidity') or {}).get('usd') or 0),
        'vol_24h': float((p.get('volume') or {}).get('h24') or 0),
        'vol_1h': float((p.get('volume') or {}).get('h1') or 0),
        'buys_24h': (tx.get('h24') or {}).get('buys'), 'sells_24h': (tx.get('h24') or {}).get('sells'),
        'buys_1h': (tx.get('h1') or {}).get('buys'), 'sells_1h': (tx.get('h1') or {}).get('sells'),
        'age_hours': round((time.time() * 1000 - created) / 3.6e6, 1) if created else None,
        'dex': p.get('dexId'), 'pair_address': p.get('pairAddress'), 'url': p.get('url'),
    }


def fetch_pairs_batch(cas, chunk=30):
    """Best (highest-liquidity) pair per token. Batches up to 30 mints per DexScreener call."""
    out = {}
    cas = [c for c in cas if is_valid_ca(c)]
    for i in range(0, len(cas), chunk):
        part = cas[i:i + chunk]
        data = None
        for attempt in range(3):
            try:
                r = requests.get(DS + ','.join(part), headers=UA, timeout=20)
                if r.status_code == 429:
                    time.sleep(1.5 * (attempt + 1)); continue
                data = r.json()
                break
            except Exception:
                time.sleep(0.8)
        for p in data or []:
            if not isinstance(p, dict):
                continue
            ca = (p.get('baseToken') or {}).get('address')
            if ca not in part:
                continue
            liq = float((p.get('liquidity') or {}).get('usd') or 0)
            prev = out.get(ca)
            if not prev or liq > prev['liq_usd']:
                parsed = _parse_pair(p)
                out[ca] = parsed
        time.sleep(0.15)
    return out


def fetch_pair(ca):
    return fetch_pairs_batch([ca]).get(ca)


def fetch_mint(ca):
    res = rpc('getAccountInfo', [ca, {'encoding': 'jsonParsed'}])
    v = (res or {}).get('value')
    if not v:
        return None
    parsed = (v.get('data') or {}).get('parsed') if isinstance(v.get('data'), dict) else None
    if not parsed or parsed.get('type') != 'mint':
        return None
    info = parsed['info']
    return {'mint_authority': info.get('mintAuthority'), 'freeze_authority': info.get('freezeAuthority'),
            'supply': int(info.get('supply', 0)), 'decimals': info.get('decimals', 0)}


def fetch_concentration(ca, supply, pair_address=None):
    """Top non-LP holder % and top-10 % (program-owned/pool accounts excluded)."""
    res = rpc('getTokenLargestAccounts', [ca])
    accts = (res or {}).get('value', [])[:12]
    if not accts or not supply:
        return None
    addrs = [a['address'] for a in accts]
    toks = (rpc('getMultipleAccounts', [addrs, {'encoding': 'jsonParsed'}]) or {}).get('value', [])
    owners = []
    for t in toks:
        try:
            owners.append(t['data']['parsed']['info']['owner'])
        except Exception:
            owners.append(None)
    ovals = (rpc('getMultipleAccounts', [[o for o in owners if o], {'encoding': 'base64', 'dataSlice': {'offset': 0, 'length': 0}}]) or {}).get('value', [])
    it = iter(ovals); excl = set()
    for i, o in enumerate(owners):
        if not o:
            continue
        ov = next(it, None)
        if o == pair_address or addrs[i] == pair_address or (ov and ov.get('owner') != SYSTEM_PROGRAM):
            excl.add(i)
    holders = []
    for i, a in enumerate(accts):
        amt = int(a.get('amount', 0))
        holders.append({'addr': a['address'], 'owner': owners[i] if i < len(owners) else None,
                        'pct': amt / supply * 100, 'lp': i in excl})
    real = [h for h in holders if not h['lp']]
    return {'top1_pct': round(real[0]['pct'], 2) if real else 0.0,
            'top10_pct': round(sum(h['pct'] for h in real[:10]), 2),
            'excluded_lp_accounts': len(excl)}


# Known bridge/issuer-controlled authorities (observed on live scans; Wormhole-style bridged mints, xStocks issuer).
ISSUER_AUTHORITIES = {
    'FvULawNPGBbuwYus74ECaQoV1oH9Tk6XPN7VPN51NYds',  # bridged ZEC / QTC / STRK / NEAR mint authority (worm2Zo… program in mint txs)
    '7pt9tkctJPK7PPNQJ77GKg8ZffSF6QxoMiCFYHxrtaCj',  # xStocks (Backed) mint authority
    'JDq14BWvqCRFNu1krb12bcRpbGtJZ1FLEakMw6FdxJNs',  # xStocks (Backed) freeze authority
}
ISSUER_NAME_HINTS = ('xstock', 'wormhole', 'portal', 'debridge', 'wrapped', 'coinbase wrapped', '(portal)')
ISSUER_MIN_MCAP, ISSUER_MIN_LIQ = 10_000_000, 100_000
ISSUER_NOTE = 'Issuer/bridged token (mint/freeze controlled by bridge/issuer, not a memecoin rug)'


def is_issuer_token(pair, mint):
    """Known bridge/issuer authority, or name hint on a token with an active authority."""
    if not mint:
        return False
    auths = {mint.get('mint_authority'), mint.get('freeze_authority')} - {None}
    if not auths:
        return False
    if auths & ISSUER_AUTHORITIES:
        return True
    name = ((pair or {}).get('name') or '').lower()
    return any(h in name for h in ISSUER_NAME_HINTS)


def classify(pair, mint, conc):
    """Pure logic. Returns (verdict, flags, reasons). flags = list of trigger keys."""
    flags, reasons, red, yellow = [], [], 0, 0
    issuer_known = is_issuer_token(pair, mint)
    if pair:
        liq, mc = pair['liq_usd'], pair['mcap_usd']
        # Bridged supply makes DexScreener mcap unreliable (e.g. ZEC: mcap $23k vs 148k holders), so skip liq>mcap there.
        if mc > 0 and liq > mc and not issuer_known:
            flags.append('liq>mcap'); red += 1
            reasons.append(f'🚩 Fake-liquidity signature: liquidity ${liq:,.0f} > market cap ${mc:,.0f}')
        if liq < 1000:
            flags.append('dead_lp'); red += 1
            reasons.append(f'🚩 Dead/tiny LP: only ${liq:,.0f} liquidity')
        elif liq < 5000:
            flags.append('thin_lp'); yellow += 1
            reasons.append(f'⚠️ Thin LP: ${liq:,.0f} liquidity, exiting will move price hard')
        s, b = pair.get('sells_24h'), pair.get('buys_24h')
        if b is not None and s is not None and b + s >= 50 and s == 0:
            flags.append('no_sells'); yellow += 1
            reasons.append(f'⚠️ {b} buys, 0 sells in 24h (honeypot pattern?)')
    else:
        flags.append('no_pair'); yellow += 1
        reasons.append('⚠️ No DexScreener pair found, no market data')
    if mint:
        if mint.get('mint_authority'):
            flags.append('mintAuthority'); red += 1
            reasons.append(f"🚩 Mint authority ACTIVE ({mint['mint_authority'][:6]}…): dev can print unlimited supply")
        if mint.get('freeze_authority'):
            flags.append('freezeAuthority'); red += 1
            reasons.append(f"🚩 Freeze authority ACTIVE ({mint['freeze_authority'][:6]}…): dev can freeze your tokens")
    else:
        flags.append('no_mint_data'); yellow += 1
        reasons.append('⚠️ Could not read on-chain mint data')
    if conc:
        t1, t10 = conc['top1_pct'], conc['top10_pct']
        if t1 >= 50:
            flags.append('extreme_concentration'); red += 1
            reasons.append(f'🚩 One non-LP wallet holds {t1:.1f}% of supply')
        elif t1 >= 20 or t10 >= 60:
            flags.append('high_concentration'); yellow += 1
            reasons.append(f'⚠️ Concentrated: top holder {t1:.1f}%, top 10 hold {t10:.1f}%')
    # Issuer/bridged downgrade: only mint/freeze authority triggers (no liq>mcap, dead LP, extreme concentration).
    auth_flags = {'mintAuthority', 'freezeAuthority'}
    red_flags = {f for f in flags if f in ('liq>mcap', 'dead_lp', 'extreme_concentration') or f in auth_flags}
    if red and red_flags & auth_flags and not (red_flags - auth_flags):
        big = pair and pair['mcap_usd'] >= ISSUER_MIN_MCAP and pair['liq_usd'] >= ISSUER_MIN_LIQ
        if issuer_known or big:
            red -= len(red_flags & auth_flags); yellow += 1
            flags.append('issuer_bridged')
            reasons = [r for r in reasons if not r.startswith('🚩 Mint authority') and not r.startswith('🚩 Freeze authority')]
            reasons.insert(0, '⚠️ ' + ISSUER_NOTE)
    if not conc:
        reasons.append('ℹ️ Holder concentration unavailable (RPC rate-limited)')
    verdict = 'TRAP' if red else ('CAUTION' if yellow else 'SAFE')
    if verdict == 'SAFE':
        reasons.append('✅ No obvious structural traps detected (mint/freeze renounced, liq < mcap, no extreme concentration). Still high risk.')
    return verdict, flags, reasons


def scan(ca, with_holders=True, pair=None):
    out = {'ca': ca, 'ts': int(time.time()), 'errors': []}
    if not is_valid_ca(ca):
        out.update(verdict='INVALID', flags=[], reasons=['Not a valid Solana address'], pair=None, mint=None, concentration=None)
        return out
    if pair is None:
        pair = fetch_pair(ca)
    mint = conc = None
    try:
        mint = fetch_mint(ca)
    except Exception as e:
        out['errors'].append(str(e))
    if with_holders and mint:
        try:
            conc = fetch_concentration(ca, mint['supply'], (pair or {}).get('pair_address'))
        except Exception as e:
            out['errors'].append(str(e))
    v, flags, reasons = classify(pair, mint, conc)
    out.update(verdict=v, flags=flags, reasons=reasons[:4] if v != 'SAFE' else reasons[:4], pair=pair, mint=mint, concentration=conc)
    out['all_reasons'] = reasons
    out['pumpfun'] = bool(pair and pair.get('dex') == 'pumpfun') and 'bonding curve (not graduated)' or (
        'graduated' if pair and (ca.endswith('pump')) and pair.get('dex') != 'pumpfun' else None)
    return out


def _money(x):
    return f'${x:,.0f}' if x >= 100 else f'${x:,.4f}'


def format_telegram_card(r):
    if r['verdict'] == 'INVALID':
        return '❌ That does not look like a valid Solana contract address.'
    icon = {'TRAP': '🔴 TRAP', 'CAUTION': '🟡 CAUTION', 'SAFE': '🟢 NO OBVIOUS TRAPS'}[r['verdict']]
    p = r.get('pair')
    head = f"{icon}\n"
    if p:
        head += f"${p['symbol']} ({p['name']})\n"
        head += f"MCap {_money(p['mcap_usd'])} | Liq {_money(p['liq_usd'])} | Vol24h {_money(p['vol_24h'])}\n"
        if p.get('age_hours') is not None:
            head += f"Age {p['age_hours']}h | {p['dex']} | B/S 24h {p['buys_24h']}/{p['sells_24h']}\n"
        if r.get('pumpfun'):
            head += f"pump.fun: {r['pumpfun']}\n"
    head += '\n' + '\n'.join(r['reasons'][:4])
    if r.get('concentration'):
        c = r['concentration']
        head += f"\n\nHolders (ex-LP): top1 {c['top1_pct']}% | top10 {c['top10_pct']}%"
    if p and p.get('url'):
        head += f"\n\n{p['url']}"
    head += f"\n\nCA: {r['ca']}"
    head += '\n\nNot financial advice. No scan guarantees safety.\n🔔 Get exit alerts if LP drains or dev dumps: /watch <CA> (Hold Watch Pro $19/mo: /pro)'
    return head


if __name__ == '__main__':
    import sys, json
    for ca in sys.argv[1:]:
        r = scan(ca); print(format_telegram_card(r)); print(json.dumps({k: r[k] for k in ('verdict', 'flags')}))
