"""Underlag för statistiksidan (kort 8).

Läser de avslutade anlöpen i data/anlop.json och kompletterar varje anlöp med
  kaj och kajnamn          från lotsplanen (data/lots.json), annars tomt
  lots in planerad/faktisk  för att se om lotsningen gick enligt plan
  fartygstyp och längd      från Digitraffic
Uppehåll vid kaj kortare än två timmar slås ihop till ett anlöp (AIS-avbrott).
Resultatet sparas i data/anlop_kpi.json. Uppgifter som en gång har hittats
behålls, eftersom lotsplanen bara sparas i 90 dagar.
"""
import os, sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(__file__))
import logg

MERGE_H = 2


def t(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00')) if s else None


def norm(n):
    return ' '.join((n or '').upper().split())


def lots_match(calls, name, when, direction, before_h, after_h):
    """Lotsning för fartyget i angiven riktning nära en tidpunkt."""
    if not when:
        return None
    best = None
    for c in calls:
        if c.get('dir') != direction or norm(c.get('name')) != norm(name):
            continue
        ref = t(c.get('started') or c.get('finished') or c.get('planned'))
        if not ref:
            continue
        d = (ref - when).total_seconds() / 3600
        if -before_h <= d <= after_h and (best is None or abs(d) < best[0]):
            best = (abs(d), c)
    return best[1] if best else None


def vessel(mmsi, cache):
    if mmsi in cache:
        return cache[mmsi]
    try:
        v = logg.get('/vessels/%s' % mmsi)
        ln = (v.get('referencePointA') or 0) + (v.get('referencePointB') or 0)
        cache[mmsi] = {'shipType': v.get('shipType'), 'length': ln or None}
    except Exception:
        cache[mmsi] = {}
    return cache[mmsi]


def merge(anlop):
    """Slår ihop anlöp där samma fartyg lämnat kajen kortare än MERGE_H timmar."""
    out = []
    for a in sorted(anlop, key=lambda x: x.get('departure') or ''):
        prev = next((p for p in reversed(out) if p['mmsi'] == a['mmsi']), None)
        if prev and a.get('arrival') and prev.get('departure') and \
                0 <= (t(a['arrival']) - t(prev['departure'])).total_seconds() / 3600 < MERGE_H:
            prev['departure'] = a['departure']
            if prev.get('arrival'):
                prev['hours_at_quay'] = logg.hours(prev['arrival'], a['departure'])
            continue
        out.append(dict(a))
    return out


def main():
    anlop = merge(logg.load('anlop.json', []))
    calls = (logg.load('lots.json', {}) or {}).get('calls') or []
    old = {(x['mmsi'], x.get('departure')): x for x in logg.load('anlop_kpi.json', [])}
    cache = {}
    out = []
    for a in anlop:
        if a.get('before_log') or not a.get('arrival') or not a.get('departure'):
            continue                      # ankomsten saknas, räknas inte
        key = (a['mmsi'], a['departure'])
        e = dict(old.get(key) or {})
        e.update({k: a.get(k) for k in ('mmsi', 'name', 'imo', 'anchor_start', 'arrival', 'departure', 'hours_at_quay', 'hours_waiting')})
        if not e.get('kaj'):
            arr, dep = t(a['arrival']), t(a['departure'])
            inn = lots_match(calls, a['name'], arr, 'in', 12, 3)
            ut = lots_match(calls, a['name'], dep, 'ut', 6, 6)
            k = inn if inn and inn.get('kaj') else ut
            if k and k.get('kaj'):
                e['kaj'], e['kajnamn'] = k['kaj'], k.get('kajnamn')
            if inn:
                e['lots_in_planned'], e['lots_in_started'] = inn.get('planned'), inn.get('started')
            if ut:
                e['lots_ut_planned'], e['lots_ut_started'] = ut.get('planned'), ut.get('started')
        if 'shipType' not in e:
            e.update(vessel(a['mmsi'], cache))
        out.append(e)
    out.sort(key=lambda x: x['arrival'])
    if out != logg.load('anlop_kpi.json', []):
        logg.save('anlop_kpi.json', out)
    print('Statistik: %d anlöp, %d med kaj' % (len(out), sum(1 for x in out if x.get('kaj'))))


if __name__ == '__main__':
    main()
