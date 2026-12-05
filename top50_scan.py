"""Live Top-50 trending Solana coins trap scan (active LP >= $5,000 only)."""
import json, os, time, collections, requests
import scanner

HERE = os.path.dirname(os.path.abspath(__file__))
REP = os.path.join(HERE, 'reports')
UA = scanner.UA
MIN_LP = 5000
MAJORS = {
    'So11111111111111111111111111111111111111112',
    'EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v',
    'Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB',
    'mSoLzYCxHdYgdzU16g5QSh3i5K3z3KZK7ytfqcJm7So',
    'J1toso1uCk3RLmjorhTtrVwY9HJ7X8V9yYac6Y7kGCPn',
    'bSo13r4TkiE4KumL71LsHTPpL2euVhr4ue2NZfb9bRM',
}


def get(url):
    for i in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=15)
            if r.status_code == 429:
                time.sleep(2 * (i + 1)); continue
            return r.json()
        except Exception:
            time.sleep(0.8)
    return None


def _add(seen, order, ca, src):
    if ca and ca not in seen and ca not in MAJORS and scanner.is_valid_ca(ca):
        seen.add(ca)
        order.append((ca, src))


def collect_candidates():
    seen, order = set(), []
    for src, url in [
        ('boosts_top', 'https://api.dexscreener.com/token-boosts/top/v1'),
        ('boosts_latest', 'https://api.dexscreener.com/token-boosts/latest/v1'),
        ('profiles_latest', 'https://api.dexscreener.com/token-profiles/latest/v1'),
        ('cto_latest', 'https://api.dexscreener.com/community-takeovers/latest/v1'),
    ]:
        data = get(url)
        time.sleep(0.4)
        if not isinstance(data, list):
            continue
        for t in data:
            if isinstance(t, dict) and t.get('chainId') == 'solana':
                _add(seen, order, t.get('tokenAddress') or t.get('address'), src)

    gt_urls = [
        ('gt_trending', 'https://api.geckoterminal.com/api/v2/networks/solana/trending_pools?page={p}'),
        ('gt_new', 'https://api.geckoterminal.com/api/v2/networks/solana/new_pools?page={p}'),
        ('gt_pools', 'https://api.geckoterminal.com/api/v2/networks/solana/pools?page={p}'),
        ('gt_pumpswap', 'https://api.geckoterminal.com/api/v2/networks/solana/dexes/pumpswap/pools?page={p}'),
        ('gt_raydium', 'https://api.geckoterminal.com/api/v2/networks/solana/dexes/raydium/pools?page={p}'),
    ]
    for src, tmpl in gt_urls:
        for page in (1, 2):
            d = get(tmpl.format(p=page)) or {}
            time.sleep(0.7)
            for p in d.get('data', []) or []:
                try:
                    bid = p['relationships']['base_token']['data']['id']
                    ca = bid.replace('solana_', '', 1)
                except Exception:
                    continue
                # Prefer already-liquid pools from GT so we spend fewer DexScreener quotes later
                try:
                    reserve = float((p.get('attributes') or {}).get('reserve_in_usd') or 0)
                except Exception:
                    reserve = 0
                if reserve and reserve < MIN_LP:
                    continue
                _add(seen, order, ca, src)
    return order


def collect(limit=50):
    cands = collect_candidates()
    print(f'candidates {len(cands)} (pre-LP filter)', flush=True)
    quotes = scanner.fetch_pairs_batch([ca for ca, _ in cands])
    picked = []
    for ca, src in cands:
        p = quotes.get(ca)
        if not p or p['liq_usd'] < MIN_LP:
            continue
        picked.append((ca, src, p))
        if len(picked) >= limit:
            break
    return picked


def slim(r):
    p = r['pair']
    c = r.get('concentration') or {}
    return {
        'symbol': p.get('symbol'), 'ca': r['ca'],
        'liq_usd': p['liq_usd'], 'mcap_usd': p['mcap_usd'],
        'top1_pct': c.get('top1_pct'), 'top10_pct': c.get('top10_pct'),
        'flags': r['flags'],
        'reasons': [x.lstrip('🚩⚠️ℹ️ ') for x in r.get('all_reasons', r.get('reasons', [])) if x.startswith('🚩')],
    }


def juicy_key(r):
    flags = r['flags']
    score = 0
    if 'liq>mcap' in flags:
        score += 100
    if 'mintAuthority' in flags:
        score += 50
    if 'freezeAuthority' in flags:
        score += 50
    if 'extreme_concentration' in flags:
        score += 30
    if 'high_concentration' in flags:
        score += 10
    return (-score, -(r.get('pair') or {}).get('liq_usd') or 0)


def main():
    t0 = time.time()
    toks = collect(50)
    print(f'collected {len(toks)} active-LP (>= ${MIN_LP:,}) tokens', flush=True)
    results = []
    for i, (ca, src, pair) in enumerate(toks, 1):
        r = scanner.scan(ca, pair=pair)
        r['source'] = src
        results.append(r)
        p = r.get('pair') or {}
        print(f"{i:2}/{len(toks)} {r['verdict']:7} {p.get('symbol')} {ca[:8]} liq={p.get('liq_usd', 0):.0f} {r['flags']}", flush=True)
    counts = collections.Counter(r['verdict'] for r in results)
    trig = collections.Counter(f for r in results for f in r['flags'])
    traps = [r for r in results if r['verdict'] == 'TRAP' and r.get('pair')]
    examples = sorted(traps, key=juicy_key)[:5]
    elapsed = round(time.time() - t0, 1)
    summary = {
        'generated_at': time.strftime('%Y-%m-%d %H:%M:%S %Z'),
        'elapsed_sec': elapsed,
        'min_lp_usd': MIN_LP,
        'total_scanned': len(results),
        'TRAP': counts['TRAP'], 'CAUTION': counts['CAUTION'], 'SAFE': counts['SAFE'],
        'trigger_counts': dict(trig),
        'examples': [slim(r) for r in examples],
    }
    os.makedirs(REP, exist_ok=True)
    with open(os.path.join(REP, 'top50_latest.json'), 'w') as f:
        json.dump({'summary': summary, 'results': results}, f, indent=1)
    names = {
        'liq>mcap': 'liq > mcap (fake liquidity)',
        'mintAuthority': 'mintAuthority active',
        'freezeAuthority': 'freezeAuthority active',
        'extreme_concentration': 'extreme concentration (top1 >= 50%)',
        'dead_lp': 'dead/tiny LP (< $1k)',
        'thin_lp': 'thin LP (< $5k)',
        'high_concentration': 'high concentration',
        'no_pair': 'no pair found',
        'no_mint_data': 'no mint data',
        'no_sells': 'buys but zero sells',
    }
    md = [
        f"# Top {len(results)} Active-LP Solana Coins: Trap Scan",
        f"_Generated {summary['generated_at']} in {elapsed}s. Filter: LP ≥ ${MIN_LP:,}, majors excluded._",
        '',
        f"**Scanned:** {len(results)} | **TRAP:** {counts['TRAP']} | **CAUTION:** {counts['CAUTION']} | **SAFE:** {counts['SAFE']}",
        '',
        f"**{counts['TRAP']}/{len(results)} actively traded Solana coins flagged as TRAP.**",
        '', '## Trap trigger breakdown', '',
        '| Trigger | Tokens |', '|---|---|',
    ]
    for k, v in trig.most_common():
        md.append(f'| {names.get(k, k)} | {v} |')
    md += ['', '## Top 5 juiciest live TRAP examples', '']
    for e in summary['examples']:
        top = f", top holder {e['top1_pct']}%" if e.get('top1_pct') is not None else ''
        reason = '; '.join(e['reasons'][:2]) or ', '.join(e['flags'])
        md.append(f"- **${e['symbol']}** `{e['ca']}`: liq ${e['liq_usd']:,.0f}, mcap ${e['mcap_usd']:,.0f}{top}. {reason}")
    open(os.path.join(REP, 'top50_latest.md'), 'w').write('\n'.join(md) + '\n')
    print(json.dumps({k: v for k, v in summary.items() if k != 'examples'}, indent=1))
    for e in summary['examples']:
        print(e['symbol'], e['ca'], e['liq_usd'], e['mcap_usd'], e.get('top1_pct'), e['reasons'][:2])
    print(f'elapsed {elapsed}s', flush=True)


if __name__ == '__main__':
    main()
