"""Popular Movies / Popular Shows rows for Nuvio, limited to titles that really play.

Candidates: what is being downloaded most right now (Torrent Catalogs "Top seeded"), so leaks
that people are watching are included. Each candidate is looked up once in the real AIOStreams
addon (same filters as the TV: no cams, no fakes, no in-theater movies). Only titles that return
at least one playable copy are published. Runs on GitHub Actions, never on the home connection,
so it does not use the home stream allowance.

Env: AIO_MANIFEST (secret, the main AIOStreams manifest URL). DRY=1 skips lookups (local test).
"""
import json, os, sys, time, urllib.parse, urllib.request

SRC = 'https://torrent-catalogs.strem.fun'
ROWS = [('movie', 'top-movies', 'playable-popular-movies', 'Popular Movies'),
        ('series', 'top-series', 'playable-popular-shows', 'Popular Shows')]
PAGES = 3              # 20 titles per page from the source
KEEP = 40              # max titles per row
MAX_LOOKUPS = 70       # per run; public instance allows ~100 up front, +1/minute
RECHECK_OK_DAYS = 3    # re-verify titles that played
STATE, OUT = 'state.json', 'docs'
DRY = os.environ.get('DRY') == '1'
AIO = '' if DRY else os.environ['AIO_MANIFEST'].strip().replace('/manifest.json', '')


class RateLimited(Exception):
    pass


def get(url, timeout=60):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def candidates(t, cid):
    out, seen = [], set()
    for p in range(PAGES):
        url = f'{SRC}/catalog/{t}/{cid}.json' if p == 0 else f'{SRC}/catalog/{t}/{cid}/skip={p * 20}.json'
        try:
            metas = get(url).get('metas') or []
        except Exception as e:
            print(f'source page {p} failed: {type(e).__name__}')
            break
        for m in metas:
            if m.get('id', '').startswith('tt') and m['id'] not in seen:
                seen.add(m['id'])
                out.append(m)
        if len(metas) < 20:
            break
    return out


def playable(t, iid):
    """True if the TV would get at least one real copy (episode 1x1 for shows)."""
    if DRY:
        return True
    vid = iid if t == 'movie' else f'{iid}:1:1'
    streams = get(f'{AIO}/stream/{t}/{urllib.parse.quote(vid)}.json', timeout=90).get('streams') or []
    if any('rate-limit' in (s.get('title') or s.get('description') or '').lower() for s in streams):
        raise RateLimited()
    # real results carry a filename; notes (no digital release, errors) do not
    return any((s.get('behaviorHints') or {}).get('filename') for s in streams)


def main():
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    now, lookups, limited = time.time(), 0, False
    rows = {}
    for t, cid, _, _ in ROWS:
        rows[t] = candidates(t, cid)
        print(f'{t}: {len(rows[t])} candidates')
    # Order lookups: never checked first, then failed ones, then stale passes; rank order within each.
    def due(t, m):
        s = state.get(f"{t}:{m['id']}")
        if not s:
            return 0
        if not s['ok']:
            return 1
        return 2 if now - s['at'] > RECHECK_OK_DAYS * 86400 else None
    queue = sorted(((due(t, m), i, t, m) for t in rows for i, m in enumerate(rows[t]) if due(t, m) is not None),
                   key=lambda x: (x[0], x[1]))
    for _, _, t, m in queue:
        if lookups >= MAX_LOOKUPS or limited:
            break
        try:
            ok = playable(t, m['id'])
            state[f"{t}:{m['id']}"] = {'ok': ok, 'at': now, 'name': m.get('name')}
            lookups += 1
            print(f"  {'OK ' if ok else 'no '} {t} {m.get('name')}")
        except RateLimited:
            limited = True
            print('rate limited - stopping lookups, keeping previous results')
        except Exception as e:
            print(f"  err {t} {m.get('name')}: {type(e).__name__}")
        if not DRY:
            time.sleep(2)
    os.makedirs(f'{OUT}/catalog/movie', exist_ok=True)
    os.makedirs(f'{OUT}/catalog/series', exist_ok=True)
    manifest = {'id': 'local.popular.rows', 'version': '1.0.0', 'name': 'Popular Rows',
                'description': 'Most-watched titles that have a real playable copy',
                'resources': ['catalog'], 'types': ['movie', 'series'], 'idPrefixes': ['tt'],
                'catalogs': [{'type': t, 'id': oid, 'name': name} for t, _, oid, name in ROWS]}
    json.dump(manifest, open(f'{OUT}/manifest.json', 'w'), indent=1)
    for t, _, oid, name in ROWS:
        keep = [m for m in rows[t] if (state.get(f"{t}:{m['id']}") or {}).get('ok')][:KEEP]
        slim = [{k: m[k] for k in ('id', 'type', 'name', 'poster', 'background', 'logo', 'description',
                                    'releaseInfo', 'imdbRating', 'genres') if m.get(k)} for m in keep]
        for s in slim:
            s['type'] = t
        json.dump({'metas': slim}, open(f'{OUT}/catalog/{t}/{oid}.json', 'w'), indent=1)
        print(f'{name}: {len(slim)} published')
    # keep state small: only titles still in the source lists
    live = {f"{t}:{m['id']}" for t in rows for m in rows[t]}
    json.dump({k: v for k, v in state.items() if k in live}, open(STATE, 'w'), indent=1, sort_keys=True)
    print(f'lookups this run: {lookups}')
    if not any(rows.values()):
        sys.exit('source returned nothing')


if __name__ == '__main__':
    main()
