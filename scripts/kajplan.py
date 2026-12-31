"""Avvikelser, kajbeläggning 7 dagar och månadssiffror för morgonrapporten. public=True ger en version utan uppgifter från båtlistan."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo('Europe/Stockholm')
NAVY, INK, MUTED, LINE, BG = '#0B1F33', '#1F2933', '#52606D', '#D9E2EC', '#F4F7FA'
ORANGE, GREEN, CYAN, RED = '#C2410C', '#2E7D32', '#2BA8E0', '#B42318'
# kajlängder enligt hargshamn.se/hamnen; Nya kajen (lotsplanens kaj 5 västra och kaj 6 östra) är en öppen kaj på 200 m enligt hamnen
KAJLEN = {'Lilla kajen': 40, 'Stora kajen': 100, 'Nya kajen': 200, 'Malmkajen': 90, 'Färjeläget': 40}
MARGIN = 20
DEL = {5: 'västra', 6: 'östra'}
VD = ['må', 'ti', 'on', 'to', 'fr', 'lö', 'sö']
F = 'font-family:Arial,Helvetica,sans-serif'


def t(s):
    return datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc) if s else None


def nl(x):
    return x.replace('-', '&#8209;').replace(' ', '&#8288;&nbsp;&#8288;').replace(':', '&#8288;:&#8288;')


def hm(d):
    return nl(d.astimezone(TZ).strftime('%y-%m-%d %H:%M'))


def deviations(now, quay, redd, lots, plan=None, seen=(), public=False):
    """Lista med (rubrik, text). Tomma listan betyder att inget avviker."""
    out = []
    for name, arr in quay:
        ut = [c for c in lots if c['name'] == name and c['dir'] == 'ut' and c.get('planned') and c.get('status') != 'Avslutad']
        for c in ut:
            p = t(c['planned'])
            if p < now - timedelta(hours=1):
                out.append(('Ligger kvar efter planerad avgång', '<b>%s</b> skulle lämna kaj %s enligt lotsplanen men ligger kvar vid kaj.' % (name, hm(p))))
    for name, since in redd:
        h = (now - since).total_seconds() / 3600
        inn = [c for c in lots if c['name'] == name and c['dir'] == 'in' and c.get('status') != 'Avslutad']
        if h > 24 and not inn:
            out.append(('Lång väntan på redden', '<b>%s</b> har legat på redden i %d timmar utan beställd lots in.' % (name, h)))
    if plan and not public:
        for c in plan.get('calls', []):
            if c.get('eta') and not c.get('i_hamn') and c['name'] not in seen:
                d = datetime.strptime(c['eta'], '%Y-%m-%d').replace(tzinfo=TZ)
                # bara de tre senaste dygnen, och inte fartyg som redan har kommit (seen innehåller även nyligen avslutade anlöp)
                if now.astimezone(TZ).date() - timedelta(days=3) <= d.date() < now.astimezone(TZ).date():
                    out.append(('ETA passerad', '<b>%s</b> hade ETA %s i båtlistan men syns inte i AIS-området.' % (c['name'], nl(d.strftime('%y-%m-%d')))))
    return out


def dev_block(items):
    if not items:
        return ''
    rows = ''.join('<div style="padding:7px 0;border-top:1px solid #F2D9B8;font-size:13px;color:%s"><b style="display:block;font-size:10px;letter-spacing:1px;color:%s">%s</b>%s</div>' % (
        INK, ORANGE, h.upper(), txt) for h, txt in items)
    return ('<div style="background:#FFF4E0;border:1px solid #E8A33D;border-radius:8px;padding:8px 14px 4px;margin:14px 0 4px;%s">'
            '<div style="font-size:12px;font-weight:bold;letter-spacing:1px;color:%s;padding-bottom:4px">&#9888; ATT KONTROLLERA (%d)</div>%s</div>') % (F, ORANGE, len(items), rows)


def occupancy(now, quay, lots, plan=None, public=False, lens=None):
    """{kaj: [(start, slut, namn, last)]} för de kommande sju dygnen."""
    # kajerna och deras namn tas från båtlistan i första hand och lotsplanen i andra; bara kajer som förekommer visas
    kn = {}
    for c in lots:
        if c.get('kaj'):
            kn.setdefault(c['kaj'], c.get('kajnamn') or '')
    for c in (plan or {}).get('calls', []):
        if c.get('kaj') and c.get('kajnamn'):
            kn[c['kaj']] = c['kajnamn']
    kn = {k: (n.replace('Nya Västra kajen', 'Nya kajen').replace('Nya Östra kajen', 'Nya kajen')) for k, n in kn.items()}
    for k, _ in quay.values():
        kn.setdefault(k, '')
    occ = {k: [] for k in sorted(kn)}
    occ['_namn'] = kn
    names = {}
    for c in lots:
        if c.get('kaj') and c.get('planned') and c.get('status') != 'Avslutad':
            names.setdefault(c['name'], {})[c['dir']] = c
    for name, (kaj, arr) in quay.items():
        ut = names.get(name, {}).get('ut')
        end = t(ut['planned']) if ut else None
        occ[kaj].append([arr, end, name, '', True])
    for name, d in names.items():
        if name in quay or 'in' not in d:
            continue
        s = t(d['in']['planned'])
        e = t(d['ut']['planned']) if 'ut' in d else None
        occ[d['in']['kaj']].append([s, e, name, '', False])
    if plan:
        known = {x[2] for k, v in occ.items() if k != '_namn' for x in v}
        for c in plan.get('calls', []):
            if not c.get('kaj') or not c.get('fran'):
                continue
            s = datetime.strptime(c['fran'], '%Y-%m-%d').replace(tzinfo=TZ, hour=8)
            e = datetime.strptime(c['till'], '%Y-%m-%d').replace(tzinfo=TZ, hour=18) if c.get('till') else s + timedelta(hours=24)
            if c['name'] in known:
                for kk, v in occ.items():
                    for x in ([] if kk == '_namn' else v):
                        if x[2] == c['name']:
                            x[1] = x[1] or e
                            x[3] = c.get('last') or ''
            elif c['kaj'] in occ:
                occ[c['kaj']].append([s, e, c['name'], c.get('last') or '', False])
    lens = lens or {}
    for k, v in occ.items():
        if k == '_namn':
            continue
        for x in v:
            x[1] = x[1] or x[0] + timedelta(hours=36)
            x += [lens.get(x[2]), DEL.get(k, '')]
            if public:
                x[3] = ''
    # västra och östra delen av Nya kajen är samma kaj
    if 5 in occ or 6 in occ:
        occ[5] = occ.get(5, []) + occ.pop(6, [])
        occ['_namn'][5] = 'Nya kajen'
        occ['_namn'].pop(6, None)
    return occ


def month_stats(anlop, now):
    loc = now.astimezone(TZ)
    m0 = loc.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    p0 = (m0 - timedelta(days=1)).replace(day=1)

    def calc(a, b):
        x = [r for r in anlop if r.get('arrival') and a <= t(r['arrival']) < b]
        q = [r['hours_at_quay'] for r in x if r.get('hours_at_quay')]
        w = [r['hours_waiting'] for r in x if r.get('hours_waiting')]
        return len(x), (sum(q) / len(q) if q else None), len(w), (sum(w) / len(w) if w else None)
    cur, prev = calc(m0, loc + timedelta(days=1)), calc(p0, m0)
    first = min(t(r['arrival']) for r in anlop if r.get('arrival'))
    full_prev = first <= p0

    def box(v, lab, pv, fmtf):
        cmp = ''
        if full_prev and pv is not None and v is not None:
            d = v - pv
            cmp = '<div style="font-size:11px;color:%s;margin-top:3px">%s%s mot förra mån.</div>' % (MUTED, '+' if d > 0 else '', fmtf(d))
        return ('<td width="25%%" valign="top" style="padding:0 3px"><div style="background:#ffffff;border-radius:8px;padding:10px 6px;text-align:center;%s">'
                '<div style="font-size:20px;font-weight:bold;color:%s">%s</div><div style="font-size:10px;font-weight:bold;letter-spacing:.5px;color:%s;margin-top:4px">%s</div>%s</div></td>') % (
            F, NAVY, fmtf(v) if v is not None else '–', MUTED, lab, cmp)
    n = lambda v: '%d' % v
    h = lambda v: ('%.1f' % v).replace('.', ',') + ' h'
    _mon = ['januari', 'februari', 'mars', 'april', 'maj', 'juni', 'juli', 'augusti', 'september', 'oktober', 'november', 'december'][loc.month - 1]
    note = '' if full_prev else '<div style="font-size:11px;color:%s;margin:6px 4px 0;%s">Jämförelse med förra månaden visas när loggen har en hel månad bakåt (loggen startade %s).</div>' % (
        MUTED, F, nl(first.astimezone(TZ).strftime('%Y-%m-%d')))
    return ('<table role="presentation" width="100%%" cellspacing="0" cellpadding="0"><tr>%s%s%s%s</tr></table>%s') % (box(cur[0], 'ANLÖP', prev[0], n), box(cur[1], 'SNITT VID KAJ', prev[1], h),
        box(cur[2], 'VÄNTADE', prev[2], n), box(cur[3], 'SNITT VÄNTAN', prev[3], h), note)


def gantt_compact(now, occ):
    """Överblick för mobilen: en tunn rad med sju dagar per kaj, belagda dygn och en lista med fartygen under."""
    day0 = now.astimezone(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    days = [day0 + timedelta(days=i) for i in range(7)]
    kn = occ.get('_namn', {})
    lab = ''.join('<td align="center" style="font-size:9px;color:%s;padding-bottom:2px;%s">%s</td>' % (NAVY if i == 0 else MUTED, F, VD[d.weekday()]) for i, d in enumerate(days))
    out = ''
    for k in sorted(x for x in occ if x != '_namn'):
        v = [x for x in occ[k] if x[1] > day0 and x[0] < day0 + timedelta(days=7)]
        segs, n = '', 0
        for d in days:
            on = [x for x in v if x[0] < d + timedelta(days=1) and x[1] > d]
            n += bool(on)
            st = day_state(on, KAJLEN.get(kn.get(k)))
            col = {'': '#E4EAF0', 'ett': NAVY if on and on[0][4] else '#4F7FA6', 'delar': '#7FB3D9', 'okand': '#E8A33D', 'krock': '#F05252'}[st]
            segs += '<td style="padding:0 1px"><div style="height:10px;border-radius:2px;background:%s;font-size:0;line-height:0">&nbsp;</div></td>' % col
        items = []
        ql = KAJLEN.get(kn.get(k))
        for x in sorted(v, key=lambda x: x[0]):
            ov = [y for y in v if y[0] < x[1] and y[1] > x[0]]
            st = day_state(ov, ql)
            per = ('nu–%s' % x[1].astimezone(TZ).strftime('%-d/%-m')) if x[4] else '%s–%s' % (x[0].astimezone(TZ).strftime('%-d/%-m'), x[1].astimezone(TZ).strftime('%-d/%-m'))
            extra = ''
            if st == 'krock':
                extra = ' <b style="color:%s">&#9888; ryms inte (%d m)</b>' % (RED, sum(y[5] for y in ov) + MARGIN * (len(ov) - 1))
            elif st == 'okand':
                extra = ' <b style="color:#9A5B00">längd okänd</b>'
            info = ' &middot; '.join(p for p in ((x[6] + ' delen') if x[6] else '', ('%d m' % x[5]) if x[5] else '', x[3]) if p)
            items.append('<b style="color:%s">%s</b> %s%s%s' % (RED if st == 'krock' else NAVY, x[2], per, (' &middot; ' + info) if info else '', extra))
        ql = KAJLEN.get(kn.get(k))
        out += ('<div style="padding:8px 0;border-top:1px solid %s;%s">'
                '<table role="presentation" width="100%%" cellspacing="0" cellpadding="0"><tr><td style="font-size:12px;font-weight:bold;color:%s">Kaj %d%s</td>'
                '<td align="right" style="font-size:11px;color:%s;white-space:nowrap">%s</td></tr></table>'
                '<table role="presentation" width="100%%" cellspacing="0" cellpadding="0" style="margin-top:4px;table-layout:fixed"><tr>%s</tr><tr>%s</tr></table>'
                '%s</div>') % (LINE, F, NAVY, k, (' &middot; <span style="font-weight:normal">%s%s</span>' % (kn[k], (' %d m' % ql) if ql else '')) if kn.get(k) else '', MUTED,
                               ('%d av 7 dygn' % n) if n else 'ledig', lab, segs,
                               ('<div style="font-size:12px;color:%s;margin-top:5px;line-height:17px">%s</div>' % (INK, '<br>'.join(items))) if items else '')
    legend = ('<div style="font-size:11px;color:%s;margin-top:6px;%s"><span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:%s;vertical-align:-1px"></span> vid kaj nu'
              ' &nbsp; <span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:#4F7FA6;vertical-align:-1px"></span> planerad'
              '<br><span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:#7FB3D9;vertical-align:-1px"></span> två fartyg som ryms'
              ' &nbsp; <span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:#E8A33D;vertical-align:-1px"></span> längd okänd'
              ' &nbsp; <span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:#F05252;vertical-align:-1px"></span> ryms inte</div>') % (MUTED, F, NAVY)
    return '<div style="background:#ffffff;border-radius:8px;padding:4px 14px 10px">%s%s</div>' % (out, legend)


def day_state(on, quay_len):
    """'' ledig, 'ett', 'delar' (ryms), 'okand' (längd saknas), 'krock'."""
    if not on:
        return ''
    if len(on) == 1:
        return 'ett'
    L = [x[5] for x in on]
    if None in L or not quay_len:
        return 'okand'
    return 'delar' if sum(L) + MARGIN * (len(L) - 1) <= quay_len else 'krock'
