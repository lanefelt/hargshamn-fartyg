"""Daglig fartygsrapport för Hargshamn via e-post.

Läser loggen i data/ och aktuella AIS-positioner och skickar en sammanfattning.
Inställningarna ligger som hemliga värden i repot (Settings > Secrets and variables > Actions):
SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, MAIL_FROM och JOTFORM_API_KEY.
MAIL_TO (valfritt) är fasta mottagare, flera adresser separeras med komma. De får också en rad
om vilka som får mejlet.
Övriga mottagare hämtas från formuläret "Prenumerera på fartygslistan". Senaste anmälan per
adress gäller, och bara adresser på @hargshamn.se och @sveahamn.se tas med.
"""
import os, sys, smtplib, ssl, json, re, gzip, urllib.request
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(__file__))
import logg
import batlista
import kajplan

TZ = ZoneInfo('Europe/Stockholm')
PAGE = 'https://hargshamn.hamnlogg.se/'
FORM_ID = '263273393605056'
FORM_URL = PAGE + '#prenumerera'
DOMAINS = re.compile(r'^[^@\s]+@(hargshamn|sveahamn)\.se$', re.I)


def subscribers():
    key = os.environ.get('JOTFORM_API_KEY')
    if not key:
        return []
    url = 'https://eu-api.jotform.com/form/%s/submissions?apiKey=%s&limit=1000&orderby=created_at,ASC' % (FORM_ID, key)
    with urllib.request.urlopen(url, timeout=60) as r:
        subs = json.load(r).get('content', [])
    active = {}
    for sub in sorted(subs, key=lambda x: x.get('created_at', '')):
        if sub.get('status') == 'DELETED':
            continue
        mail, choice = None, ''
        for a in (sub.get('answers') or {}).values():
            if a.get('type') == 'control_email' and a.get('answer'):
                mail = a['answer'].strip().lower()
            elif a.get('type') in ('control_radio', 'control_dropdown') and a.get('answer'):
                choice = str(a['answer'])
        if not mail or not DOMAINS.match(mail):
            continue
        if choice.startswith('Avsluta'):
            active.pop(mail, None)
        else:
            active[mail] = True
    return sorted(active)


def t(s):
    return datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc) if s else None


def nolink(x):
    # icke-brytande bindestreck och ordfogare: telefonens e-postapp gör inte datumet till en länk och raden bryts inte mitt i
    return x.replace('-', '&#8209;').replace(' ', '&#8288;&nbsp;&#8288;').replace(':', '&#8288;:&#8288;')


# telefonernas e-postappar gör datum och klockslag till blå länkar. Sista passet på hela mejlet lägger osynliga
# tecken (U+200C) mellan siffrorna i alla datum och tider i texten, så att appen inte känner igen dem, och
# stilen i huvudet neutraliserar det som ändå blir länkar i Apple Mail.
_MON = r'(?:jan|feb|mar|apr|maj|jun|jul|aug|sep|okt|nov|dec)[a-zåäö]*'
_RUN = re.compile(r'\d[\d\-\u2011:./]*\d')
_DM = re.compile(r'(\d{1,2})[ \u00a0](' + _MON + r')', re.I)
_MAIL = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')
ZW = '\u200c'


def _antilink_text(x):
    x = x.replace('&#8209;', '\u2011').replace('&#8288;', '')
    x = _DM.sub(lambda m: m.group(1) + ZW + '\u00a0' + ZW + m.group(2), x)
    x = _MAIL.sub(lambda m: m.group(0).replace('@', ZW + '@' + ZW).replace('.', ZW + '.' + ZW), x)
    return _RUN.sub(lambda m: ZW.join(m.group(0)) if re.search(r'[\-\u2011:./]', m.group(0)) else m.group(0), x)


def antilink(html):
    # bara text mellan taggar, aldrig attribut eller stilar
    parts = re.split(r'(<[^>]*>)', html)
    inside = False
    for i, p in enumerate(parts):
        if p.startswith('<'):
            tag = p[1:7].lower()
            if tag.startswith('style') or tag.startswith('title'):
                inside = True
            elif tag.startswith('/style') or tag.startswith('/title'):
                inside = False
            continue
        if not inside and p:
            parts[i] = _antilink_text(p)
    return ''.join(parts)


HEADFIX = ('<meta name="format-detection" content="telephone=no,date=no,address=no,email=no,url=no">'
           '<meta name="x-apple-disable-message-reformatting">'
           '<style>a[x-apple-data-detectors]{color:inherit!important;text-decoration:none!important;font-size:inherit!important;'
           'font-family:inherit!important;font-weight:inherit!important;line-height:inherit!important}</style>')


def fmt(s):
    d = t(s)
    return nolink(d.astimezone(TZ).strftime('%y-%m-%d %H:%M')) if d else ''


def dur(h):
    if h is None:
        return ''
    return ('%.1f tim' % h if h < 48 else '%.1f dygn' % (h / 24)).replace('.', ',')


NAVY, CYAN, BLUE, INK, MUTED, LINE, BG = '#0B1F33', '#2BA8E0', '#0A629E', '#1F2933', '#52606D', '#D9E2EC', '#F4F7FA'
GREEN, ORANGE = '#2E7D32', '#C2410C'
DEST = re.compile(r'HARG|SE\s*HAN', re.I)
DAGAR = ['Måndag', 'Tisdag', 'Onsdag', 'Torsdag', 'Fredag', 'Lördag', 'Söndag']
MAN = ['januari', 'februari', 'mars', 'april', 'maj', 'juni', 'juli', 'augusti', 'september', 'oktober', 'november', 'december']
MID = {209: 'Cypern', 210: 'Cypern', 212: 'Cypern', 211: 'Tyskland', 218: 'Tyskland', 215: 'Malta', 229: 'Malta', 248: 'Malta',
       249: 'Malta', 256: 'Malta', 219: 'Danmark', 220: 'Danmark', 230: 'Finland', 232: 'Storbritannien', 233: 'Storbritannien',
       234: 'Storbritannien', 235: 'Storbritannien', 236: 'Gibraltar', 244: 'Nederländerna', 245: 'Nederländerna',
       246: 'Nederländerna', 247: 'Italien', 250: 'Irland', 255: 'Portugal', 257: 'Norge', 258: 'Norge', 259: 'Norge',
       261: 'Polen', 265: 'Sverige', 266: 'Sverige', 271: 'Turkiet', 273: 'Ryssland', 275: 'Lettland', 276: 'Estland',
       277: 'Litauen', 304: 'Antigua och Barbuda', 305: 'Antigua och Barbuda', 308: 'Bahamas', 309: 'Bahamas', 311: 'Bahamas',
       351: 'Panama', 352: 'Panama', 353: 'Panama', 354: 'Panama', 355: 'Panama', 356: 'Panama', 357: 'Panama', 370: 'Panama',
       371: 'Panama', 372: 'Panama', 373: 'Panama', 538: 'Marshallöarna', 563: 'Singapore', 564: 'Singapore', 565: 'Singapore',
       566: 'Singapore', 636: 'Liberia', 637: 'Liberia', 314: 'Barbados', 341: 'Saint Kitts och Nevis', 375: 'Saint Vincent',
       376: 'Saint Vincent', 377: 'Saint Vincent', 477: 'Hongkong'}


ISO = {'Cypern': 'cy', 'Tyskland': 'de', 'Malta': 'mt', 'Danmark': 'dk', 'Finland': 'fi', 'Storbritannien': 'gb', 'Gibraltar': 'gi',
       'Nederländerna': 'nl', 'Italien': 'it', 'Irland': 'ie', 'Portugal': 'pt', 'Norge': 'no', 'Polen': 'pl', 'Sverige': 'se',
       'Turkiet': 'tr', 'Ryssland': 'ru', 'Lettland': 'lv', 'Estland': 'ee', 'Litauen': 'lt', 'Antigua och Barbuda': 'ag',
       'Bahamas': 'bs', 'Panama': 'pa', 'Marshallöarna': 'mh', 'Singapore': 'sg', 'Liberia': 'lr', 'Barbados': 'bb',
       'Saint Kitts och Nevis': 'kn', 'Saint Vincent': 'vc', 'Hongkong': 'hk'}
IKON = PAGE + 'ikoner/'


def typ(st):
    st = st or 0
    return 'Lastfartyg' if 70 <= st < 80 else 'Tankfartyg' if 80 <= st < 90 else 'Fartyg'


def cap(x):
    return re.sub(r'(^|[\s\-/])(\S)', lambda m: m.group(1) + m.group(2).upper(), (x or '').strip().lower())


DESTS = {}
LENS = {}  # mmsi -> längd i meter från Digitraffic


def info(mmsi, st=None):
    """Typ, flagg och storlek. Storleken hämtas från Digitraffic och kan saknas."""
    parts = [typ(st)]
    try:
        flag = MID.get(int(str(mmsi)[:3]))
        if flag:
            parts.append(flag)
    except ValueError:
        pass
    size = ''
    try:
        v = logg.get('/vessels/' + str(mmsi))
        ln = (v.get('referencePointA') or 0) + (v.get('referencePointB') or 0)
        br = (v.get('referencePointC') or 0) + (v.get('referencePointD') or 0)
        if ln and br:
            size = '%d × %d m' % (ln, br)
        if ln:
            LENS[str(mmsi)] = ln
        DESTS[str(mmsi)] = v.get('destination') or ''
        if st is None:
            parts[0] = typ(v.get('shipType'))
    except Exception:
        pass
    return ' · '.join(parts), size


def eta(e, now):
    if not e:
        return None
    mo, d, h, mi = (e >> 16) & 15, (e >> 11) & 31, (e >> 6) & 31, e & 63
    if not mo or not d or h > 23 or mi > 59:
        return None
    try:
        x = datetime(now.year, mo, d, h, mi, tzinfo=timezone.utc)
    except ValueError:
        return None
    if x < now - timedelta(days=180):
        x = x.replace(year=now.year + 1)
    return x


def on_the_way(ships, now):
    """Last- och tankfartyg som angett Hargshamn som destination och inte redan är här."""
    try:
        since = int((now - timedelta(days=7)).timestamp() * 1000)
        out = []
        for v in logg.get('/vessels?from=%d' % since):
            m = str(v.get('mmsi'))
            if m in ships or not DEST.search(v.get('destination') or '') or not (70 <= (v.get('shipType') or 0) < 90):
                continue
            e = eta(v.get('eta'), now)
            if e and e < now - timedelta(hours=12):
                continue
            out.append((e, (v.get('name') or 'MMSI ' + m).strip(), m, v.get('shipType')))
        return sorted(out, key=lambda x: x[0] or now + timedelta(days=999))
    except Exception as ex:
        print('Kunde inte hämta fartyg på väg:', ex)
        return []


# rubrikerna ligger på färgade fält, som på kort 6: (ikon, textfärg, fältfärg)
HEADICON = {'VID KAJ': ('kaj', '#2E7D32', '#E3F1E4'), 'PÅ REDDEN': ('redd', '#C2410C', '#FBE9DF'), 'PÅ VÄG IN': ('vag', '#1A7FAE', '#DFF2FA'),
            'LÄNGRE FRAM ENLIGT BÅTLISTAN': ('plan', NAVY, '#E6EBF1'), 'KAJBELÄGGNING': ('plan', NAVY, '#E6EBF1'),
            'LOTSPLAN': ('lots', BLUE, '#E2EEF7'), 'VÄDER OCH VATTEN': ('vader', '#1A7FAE', '#DFF2FA'),
            'SENASTE DYGNET': ('hist', NAVY, '#E6EBF1'), 'I SIFFROR': ('siffror', NAVY, '#E6EBF1')}


def head(text, c, n=None, sub=''):
    """Avsnittsrubrik på ett färgat fält med rund ikon, antal och en grå underrubrik vid behov."""
    ic, fg, bg = HEADICON.get(text) or next((v for k, v in HEADICON.items() if text.endswith(k)), (None, c, '#E6EBF1'))
    cnt = ('<span style="font-size:12px;font-weight:bold;color:%s;background:#ffffff;border:1px solid %s;border-radius:10px;'
           'padding:1px 8px;margin-left:6px;letter-spacing:0">%d</span>' % (fg, fg, n)) if n is not None else ''
    img = ('<td width="32" valign="middle" style="line-height:0"><img src="%s%s.png" width="24" height="24" alt="" style="display:block;border:0"></td>' % (IKON, ic)) if ic else ''
    sub = ('<div style="font-size:11px;font-weight:normal;letter-spacing:0;color:%s;margin-top:2px">%s</div>' % (MUTED, sub)) if sub else ''
    return ('<table role="presentation" width="100%%" cellspacing="0" cellpadding="0" style="margin:26px 0 10px"><tr>'
            '<td style="background:%s;border-radius:8px;padding:8px 12px"><table role="presentation" cellspacing="0" cellpadding="0"><tr>%s'
            '<td valign="middle" style="font-size:14px;font-weight:bold;letter-spacing:1.5px;color:%s;font-family:Arial,Helvetica,sans-serif">%s%s%s</td>'
            '</tr></table></td></tr></table>') % (bg, img, fg, text, cnt, sub)


def dg_tag(st):
    """Farligt gods enligt AIS: andra siffran 1-4 i fartygstypen = kategori X, Y, Z, OS (tidigare A-D)."""
    st = st or 0
    d, f = st % 10, st // 10
    if f not in (2, 4, 6, 7, 8, 9) or not 1 <= d <= 4:
        return ''
    new, old = (('X', 'A'), ('Y', 'B'), ('Z', 'C'), ('OS', 'D'))[d - 1]
    return (' <span style="font-size:10px;font-weight:bold;letter-spacing:1px;color:#8A3F00;background:#FFE3C2;'
            'padding:2px 6px;border-radius:3px;vertical-align:2px;white-space:nowrap">FARLIGT GODS KAT. %s (%s)</span>') % (new, old)


def card(c, name, tag, pin, sub, right='', foot='', dg='', land=''):
    """Fartygskort: namn, typ och flagga med land på en rad, kajskylt, detaljer och lotsrad."""
    pin = ('<div style="font-size:13px;color:%s;margin-top:6px">%s</div>' % (INK, pin)) if pin else ''
    sub = ('<div style="font-size:12px;color:%s;margin-top:3px">%s</div>' % (MUTED, sub)) if sub else ''
    foot = ('<div style="font-size:12px;color:%s;margin-top:8px;padding-top:7px;border-top:1px dashed %s;line-height:1.6">%s</div>' % (INK, LINE, foot)) if foot else ''
    fl = ''
    if land:
        code = ISO.get(land)
        img = ('<img src="%sflaggor/%s.png" width="16" height="12" alt="" style="border:1px solid %s;vertical-align:-1px;margin-right:5px">' % (IKON, code, LINE)) if code else ''
        fl = '%s<b style="font-size:10px;letter-spacing:1px">%s</b>' % (img, land.upper())
    if fl or sub:
        # flagga, land, storlek och destination som en löpande rad, så att den bryts snyggt i mobilen
        rest = sub.replace('<div style="font-size:12px;color:%s;margin-top:3px">' % MUTED, '').replace('</div>', '') if sub else ''
        fl = '<div style="font-size:12px;color:%s;margin-top:3px;line-height:17px">%s%s%s</div>' % (MUTED, fl, ' &middot; ' if fl and rest else '', rest)
        sub = ''
    title = ('<table role="presentation" cellspacing="0" cellpadding="0"><tr>'
             '<td valign="middle" style="font-size:17px;font-weight:bold;color:%s;padding-right:8px;line-height:22px">%s</td>'
             '<td valign="middle" style="padding-right:8px"><span style="display:inline-block;font-size:10px;font-weight:bold;letter-spacing:1px;color:%s;background:#F0F4F8;padding:2px 6px;border-radius:3px">%s</span></td>'
             '<td valign="middle">%s</td></tr></table>%s') % (NAVY, name, c, tag.upper(), dg, fl)
    return ('<div style="background:#ffffff;border-radius:8px;padding:14px 16px;margin:0 0 10px;font-family:Arial,Helvetica,sans-serif">'
            '<table role="presentation" width="100%%" cellspacing="0" cellpadding="0"><tr><td valign="top">%s%s%s</td>'
            '<td align="right" valign="top" style="font-size:15px;font-weight:bold;color:%s;white-space:nowrap;padding-left:8px">%s</td></tr></table>%s</div>'
            ) % (title, pin, sub, NAVY, right, foot)


def empty(text):
    return '<div style="background:#ffffff;border-radius:8px;padding:12px 16px;margin:0 0 10px;font-size:13px;color:%s">%s</div>' % (MUTED, text)


def stat(n, label, c):
    return ('<td width="33%%" style="padding:0 3px"><div style="background:#ffffff;border-radius:8px;padding:12px 4px;text-align:center;border-bottom:4px solid %s">'
            '<div style="font-size:30px;font-weight:bold;color:%s;line-height:1;font-family:Arial,Helvetica,sans-serif">%d</div>'
            '<div style="font-size:10px;font-weight:bold;letter-spacing:.5px;color:%s;margin-top:6px;font-family:Arial,Helvetica,sans-serif">%s</div></div></td>') % (c, NAVY, n, MUTED, label)


def timeline(events, now):
    """Händelser senaste dygnet, nyast först, grupperade på i dag och i går."""
    if not events:
        return empty('Inga ankomster eller avgångar senaste dygnet.')
    today = now.astimezone(TZ).date()
    ic = {'in': 'kaj', 'ut': 'avg', 'redd': 'redd'}
    out, group = '', None
    for when, kind, txt in sorted(events, key=lambda x: x[0], reverse=True):
        local = when.astimezone(TZ)
        g = 'I natt och i morse' if local.date() == today else 'I går'
        if g != group:
            out += '<div style="font-size:11px;font-weight:bold;letter-spacing:2px;color:%s;margin:%s 0 8px">%s</div>' % (MUTED, '4px' if group is None else '14px', g.upper())
            group = g
        out += ('<table role="presentation" width="100%%" cellspacing="0" cellpadding="0" style="margin-bottom:10px"><tr>'
                '<td width="48" valign="middle" style="font-size:14px;font-weight:bold;color:%s;font-family:Arial,Helvetica,sans-serif">%s</td>'
                '<td width="30" valign="middle" align="center" style="line-height:0"><img src="%s%s.png" width="26" height="26" alt="" style="display:block;border:0"></td>'
                '<td valign="middle" style="font-size:14px;padding-left:10px;color:%s;font-family:Arial,Helvetica,sans-serif">%s</td></tr></table>') % (
            NAVY, local.strftime('%H:%M'), IKON, ic[kind], INK, txt)
    return '<div style="background:#ffffff;border-radius:8px;padding:14px 16px 4px">%s</div>' % out


def getj(url, headers=None):
    # digitraffic svarar 406 om anropet inte accepterar gzip, därför begärs gzip och packas upp här
    req = urllib.request.Request(url, headers={'User-Agent': 'HargsHamnKMA/1.0', 'Accept-Encoding': 'gzip', **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        if r.headers.get('Content-Encoding') == 'gzip':
            raw = gzip.decompress(raw)
        return json.loads(raw)


DIRS = ['N', 'NNO', 'NO', 'ONO', 'O', 'OSO', 'SO', 'SSO', 'S', 'SSV', 'SV', 'VSV', 'V', 'VNV', 'NV', 'NNV']
WARN_AREAS = re.compile(r'Uppsala|Östhammar|Ålands hav|Bottenhavet|Norra Östersjön|Norra Kvarken', re.I)
GUST_HI = 14
ODOR = (70, 110)  # östlig vind blåser in över samhället Hargshamn väster om hamnen


def weather(now):
    """Väder, vattenstånd, varningar och vintersjöfart. Det som inte går att hämta utelämnas."""
    w = {}
    try:
        fc = getj('https://opendata-download-metfcst.smhi.se/api/category/snow1g/version/1/geotype/point/lon/18.489/lat/60.169/data.json')
        ts = [(datetime.strptime(x['time'], '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc), x['data']) for x in fc['timeSeries']]
        ts = [x for x in ts if x[0] > now - timedelta(hours=1)]
        w['now'] = ts[0][1]
        day = [x for x in ts if x[0] <= now + timedelta(hours=24)]
        w['gust_max'] = max(day, key=lambda x: x[1].get('wind_speed_of_gust', 0))
        w['temps'] = (min(d['air_temperature'] for _, d in day), max(d['air_temperature'] for _, d in day))
        per, cur = [], None
        for t_, d in day:
            if ODOR[0] <= d.get('wind_from_direction', -1) <= ODOR[1]:
                if cur and t_ - cur[1] <= timedelta(hours=1):
                    cur[1] = t_
                else:
                    cur = [t_, t_]
                    per.append(cur)
            else:
                cur = None
        w['odor'] = per
    except Exception as e:
        print('Prognos saknas:', e)
    try:
        v = getj('https://opendata-download-ocobs.smhi.se/api/version/latest/parameter/12/station/2179/period/latest-day/data.json').get('value') or []
        if v:
            last = v[-1]
            prev = next((x for x in v if x['date'] >= last['date'] - 6 * 3600e3), None)
            w['sea'] = (float(last['value']), float(last['value']) - float(prev['value']) if prev else 0)
    except Exception as e:
        print('Vattenstånd saknas:', e)
    try:
        out = []
        for x in getj('https://opendata-download-warnings.smhi.se/ibww/api/version/1/warning.json'):
            if (x.get('event') or {}).get('code') == 'WATER_SHORTAGE':
                continue
            for a in x.get('warningAreas') or []:
                name = (a.get('areaName') or {}).get('sv') or ''
                if WARN_AREAS.search(name):
                    out.append('%s: %s, %s' % (((a.get('warningLevel') or {}).get('sv') or 'Varning'), x['event']['sv'], name))
        w['warn'] = out
    except Exception as e:
        print('Varningar saknas:', e)
    try:
        j = getj('https://meri.digitraffic.fi/api/winter-navigation/v2/locations', {'Digitraffic-User': 'HargsHamnKMA/1.0'})
        h = next((f['properties'] for f in j.get('features', []) if f['properties'].get('locodeList') == 'SEHAN'), None)
        if h is not None:
            def p(x):
                return datetime.fromisoformat(x).astimezone(timezone.utc) if x else None
            r = h.get('restrictions') or []
            cur = next((x for x in r if p(x['startTime']) <= now and (not x.get('endTime') or p(x['endTime']) > now)), None)
            nxt = sorted([x for x in r if p(x['startTime']) > now], key=lambda x: x['startTime'])
            w['ice'] = (cur, nxt[0] if nxt else None, p)
    except Exception as e:
        print('Vintersjöfart saknas:', e)
    return w


def ice_txt(x):
    m = re.match(r'^([IVAB]+(?:\s*[ABC])?)\s+(\d+)', x.get('textCompilation') or '', re.I)
    if m:
        return 'isbrytarassistans bara för fartyg med isklass %s eller högre och minst %s dwt' % (m.group(1), '{:,}'.format(int(m.group(2))).replace(',', ' '))
    return 'restriktion ' + (x.get('textCompilation') or '')


def n1(x):
    return ('%.1f' % x).replace('.', ',')


def weather_block(w, now):
    rows = []
    if 'now' in w:
        d = w['now']
        rows.append(('Vind i hamnen', '%s m/s från %s, byar %s m/s. %s °C.' % (
            n1(d['wind_speed']), DIRS[round((d['wind_from_direction'] % 360) / 22.5) % 16], n1(d['wind_speed_of_gust']), n1(d['air_temperature']))))
    if 'gust_max' in w:
        t_, d = w['gust_max']
        g = d['wind_speed_of_gust']
        txt = 'Starkaste byarna %s m/s kl. %s.' % (n1(g), t_.astimezone(TZ).strftime('%H:%M'))
        if g >= GUST_HI:
            txt = '<b style="color:%s">%s Kuling eller mer.</b>' % (ORANGE, txt)
        lo, hi = w['temps']
        rows.append(('Kommande dygn', txt + ' Temperatur %s till %s °C.' % (n1(lo), n1(hi))))
    if 'odor' in w:
        if w['odor']:
            hm = lambda x: x.astimezone(TZ).strftime('%H:%M')
            txt = '<b style="color:#B91C1C">Risk för lukt mot samhället Hargshamn.</b> Östlig vind (70–110°) väntas %s.' % ', '.join(
                '%s–%s' % (hm(a), hm(b + timedelta(hours=1))) for a, b in w['odor'])
        else:
            txt = 'Ingen östlig vind mot samhället väntas det kommande dygnet.'
        rows.append(('Lukt', txt))
    if 'sea' in w:
        v, dv = w['sea']
        trend = 'oförändrat' if abs(dv) < 2 else ('stiger' if dv > 0 else 'sjunker')
        rows.append(('Vattenstånd', '%s%d cm mot medelvattenstånd i Forsmark, %s.' % ('+' if v > 0 else '', round(v), trend)))
    if 'ice' in w:
        cur, nxt, p = w['ice']
        txt = ('Restriktion sedan %s: %s.' % (p(cur['startTime']).astimezone(TZ).strftime('%y-%m-%d'), ice_txt(cur))) if cur else 'Inga trafikrestriktioner för Hargshamn.'
        if nxt:
            txt += ' Från %s: %s.' % (p(nxt['startTime']).astimezone(TZ).strftime('%y-%m-%d'), ice_txt(nxt))
        rows.append(('Vintersjöfart', txt))
    if not rows and not w.get('warn'):
        return empty('Väderuppgifterna kunde inte hämtas i morse.')
    out = ''.join(
        '<tr><td valign="top" style="padding:7px 0;border-bottom:1px solid %s;font-size:11px;font-weight:bold;letter-spacing:1px;color:%s;width:110px;font-family:Arial,Helvetica,sans-serif">%s</td>'
        '<td style="padding:7px 0 7px 8px;border-bottom:1px solid %s;font-size:14px;color:%s;font-family:Arial,Helvetica,sans-serif">%s</td></tr>' % (LINE, MUTED, k.upper(), LINE, INK, v)
        for k, v in rows)
    warn = ''.join('<div style="background:#FFF4E0;border-left:4px solid #E8A33D;padding:8px 10px;font-size:13px;margin-top:8px">%s</div>' % x for x in w.get('warn', []))
    return '<div style="background:#ffffff;border-radius:8px;padding:6px 16px 10px"><table role="presentation" width="100%%" cellspacing="0" cellpadding="0">%s</table>%s</div>' % (out, warn)


def lots_for(lots, name):
    n = (name or '').strip().upper()
    return sorted([c for c in lots if c['name'] == n], key=lambda c: c.get('planned') or '')


def kaj_txt(c):
    return 'kaj %d %s' % (c['kaj'], c.get('kajnamn') or '') if c and c.get('kaj') else ''


def status_tag(st):
    # samma färger som märkena på webbsidan
    fg, bg = {'Bekräftad': ('#2E7D32', '#E3F1E4'), 'Pågående': ('#2E7D32', '#E3F1E4'), 'Preliminär': ('#9A5B00', '#FFF4E0'),
              'Avslutad': ('#ffffff', '#52606D'), 'Definitiv': ('#0A629E', '#E2EEF7')}.get(st, (MUTED, '#F0F4F8'))
    return pill((st or '').upper(), fg, bg)


def pill(txt, fg, bg):
    return ('<span style="display:inline-block;font-size:10px;font-weight:bold;letter-spacing:1px;color:%s;background:%s;'
            'padding:2px 6px;border-radius:3px;white-space:nowrap">%s</span>') % (fg, bg, txt)


def dir_pill(d):
    # samma bredd på IN och UT
    fg, ic, txt = ('#2E7D32', 'in', 'IN') if d == 'in' else ('#0A629E', 'ut', 'UT')
    # texten under ikonen, som på kort 6, så att kolumnen blir smal
    return ('<table role="presentation" cellspacing="0" cellpadding="0"><tr><td align="center" style="line-height:0">'
            '<img src="%s%s.png" width="18" height="18" alt="" style="display:block;border:0;margin:0 auto"></td></tr>'
            '<tr><td align="center" style="padding-top:2px;font-size:9px;font-weight:bold;letter-spacing:1px;line-height:10px;color:%s;font-family:Arial,Helvetica,sans-serif">%s</td></tr></table>') % (IKON, ic, fg, txt)


def kaj_pin(c, prefix):
    """Skylt med kajnumret och kajens namn. prefix 'Planerad' ger tillägget planerad."""
    if not (c and c.get('kaj')):
        return ''
    return ('<span style="display:inline-block;font-size:10px;font-weight:bold;letter-spacing:1px;color:#ffffff;background:%s;'
            'padding:2px 7px;border-radius:3px;margin-right:6px">KAJ %d</span>%s%s') % (
        NAVY, c['kaj'], c.get('kajnamn') or '', ', planerad' if prefix == 'Planerad' else '')


def lots_in(inn):
    return ('Lots in beställd <b style="color:%s">%s</b>&nbsp; %s' % (NAVY, fmt(inn['planned']), status_tag(inn.get('status')))) if inn else ''


def lots_table(lots, now, pidx=None, used=None):
    show = sorted([c for c in lots if c.get('status') != 'Avslutad' and c.get('planned')
                   and now - timedelta(hours=6) < t(c['planned']) < now + timedelta(days=4)], key=lambda c: c['planned'])
    if not show:
        return empty('Inga beställda lotsningar till eller från Hargshamn de närmaste dagarna.')
    return lots_rows(show, False, pidx, used)


def lots_done(lots, now):
    """De fem senast avslutade lotsningarna det senaste dygnet, nyast först."""
    done = [c for c in lots if c.get('status') == 'Avslutad' and (c.get('finished') or c.get('planned'))
            and t(c.get('finished') or c['planned']) > now - timedelta(hours=24)]
    done.sort(key=lambda c: c.get('finished') or c['planned'], reverse=True)
    return lots_rows(done[:5], True) if done else ''


def lots_rows(show, done, pidx=None, used=None):
    def when(c):
        return fmt(c.get('finished') or c.get('started') or c['planned']) if done else fmt(c['planned'])

    def sub(c):
        k = kaj_txt(c)
        k = k[:1].upper() + k[1:]
        if done and c.get('started'):
            lo = 'Lots ombord ' + fmt(c['started']) + ('–' + nolink(t(c['finished']).astimezone(TZ).strftime('%H:%M')) if c.get('finished') else '')
            k = k + '<br>' + lo if k else lo
        return k

    def bx(c):
        p = (pidx or {}).get(pnorm(c['name']))
        if not p or done:
            return ''
        if used is not None:
            used.add(pnorm(c['name']))
        col, lab = cargo_kind(p.get('last'))
        return ('<div style="font-size:12px;color:%s;margin-top:2px"><span style="display:inline-block;width:8px;height:8px;border-radius:4px;background:%s;vertical-align:0"></span>'
                '&nbsp; <b style="color:%s">%s</b>%s</div>') % (
            MUTED, col, NAVY, p.get('last') or 'Last ej angiven', (' · ' + p['kund']) if p.get('kund') and p['kund'] != p.get('last') else '')
    # en rad per lotsning i två kolumner, så att det får plats i en mobil: ikonen till vänster,
    # tid och status överst, sedan fartyget, kajen och lasten
    rows = ''.join(
        '<tr><td width="34" valign="top" style="padding:10px 0;border-bottom:1px solid %s">%s</td>'
        '<td valign="top" style="padding:10px 0 10px 8px;border-bottom:1px solid %s;font-family:Arial,Helvetica,sans-serif">'
        '<table role="presentation" width="100%%" cellspacing="0" cellpadding="0"><tr>'
        '<td valign="middle" style="font-size:13px;font-weight:bold;color:%s;white-space:nowrap">%s</td>'
        '<td align="right" valign="middle">%s</td></tr></table>'
        '<div style="font-size:14px;font-weight:bold;color:%s;margin-top:3px">%s</div>'
        '<div style="font-size:12px;color:%s;margin-top:1px">%s</div>%s</td></tr>' % (
            LINE, dir_pill(c['dir']), LINE, NAVY, when(c), status_tag(c.get('status')),
            INK, c['name'], MUTED, sub(c), bx(c))
        for c in show)
    return '<div style="background:#ffffff;border-radius:8px;padding:2px 16px 4px"><table role="presentation" width="100%%" cellspacing="0" cellpadding="0">%s</table></div>' % rows


def sanctions_block():
    """Röd ruta överst om sanktionskontrollen (scripts/sanktion.py) har träffar."""
    hits = (logg.load('sanktion.json', {}) or {}).get('hits') or {}
    if not hits:
        return ''
    who = {'EU': 'EU', 'UK': 'Storbritannien', 'US': 'USA (OFAC)'}
    rows = ''.join('<div style="margin-top:4px"><b>%s</b>%s, %s: %s %s</div>' % (
        h['name'], (' (IMO %s)' % h['imo']) if h.get('imo') else '', h.get('var', ''),
        'finns på' if h.get('sure') else 'namnet matchar, IMO saknas, kontrollera:',
        ', '.join(who.get(k, k) + ((' ' + r) if r else '') for k, r in sorted(h['lists'].items())))
        for h in hits.values())
    red = any(h.get('sure') and 'EU' in h['lists'] for h in hits.values())
    return ('<div style="background:%s;color:%s;border-radius:8px;padding:12px 16px;margin:14px 0 0;font-size:13px;line-height:1.5;font-family:Arial,Helvetica,sans-serif">'
            '<div style="font-size:11px;font-weight:bold;letter-spacing:1px">SANKTIONSKONTROLL</div>%s'
            '<div style="margin-top:6px;font-size:12px">Kontrollera uppgifterna mot listan innan beslut.</div></div>') % (
        '#FCEBEB' if red else '#FFF4E0', '#791F1F' if red else '#7A4800', rows)


VD = ['må', 'ti', 'on', 'to', 'fr', 'lö', 'sö']


def pnorm(x):
    return re.sub(r'[^A-ZÅÄÖ0-9]', '', (x or '').upper())


def plan_days(c):
    if c.get('fran') and c.get('till'):
        n = (datetime.strptime(c['till'], '%Y-%m-%d') - datetime.strptime(c['fran'], '%Y-%m-%d')).days + 1
        return '%d %s vid kaj' % (n, 'dag' if n == 1 else 'dagar')
    return ''


CARGO = [  # första träff vinner, ordningen spelar roll (RT-flis är returbränsle, inte biobränsle)
    (('RDF', 'SRF', 'RT-FLIS', 'RETUR', 'AVFALL'), '#6B7F3A', 'Returbränsle'),
    (('SÅG', 'VIRKE', 'PLANK', 'TRÄ'), '#A0632B', 'Sågade trävaror'),
    (('MASSAVED', 'TIMMER', 'RUNDVIRKE', 'MASSA'), '#3F6E4A', 'Rundvirke'),
    (('FLIS', 'PELLET', 'BIO', 'TORV', 'BARK'), '#B5651D', 'Biobränsle'),
    (('VETE', 'KORN', 'HAVRE', 'RÅG', 'RAPS', 'SPANNMÅL', 'MALT'), '#C99A2E', 'Spannmål'),
    (('SKROT', 'STÅL', 'PLÅT', 'JÄRN', 'METALL'), '#5B6B7A', 'Metall och skrot'),
    (('PUMICE', 'STEN', 'GRUS', 'SAND', 'KALK', 'MINERAL', 'DOLOMIT', 'MALM'), '#7A6F64', 'Mineraler'),
    (('CEMENT', 'BETONG'), '#8A8F96', 'Cement'),
    (('SALT',), '#4F7FA6', 'Salt'),
    (('PROJEKT',), '#8C5A9E', 'Projektlast'),
    (('GÖDSEL', 'GÖDNING'), '#5E8B3A', 'Gödsel'),
]


def cargo_kind(last):
    """Färg och kategori för lasten. Färgen används som en kant eller prick, inga ikoner (de kan ge skräppostpoäng)."""
    u = (last or '').upper()
    return next(((col, lab) for keys, col, lab in CARGO if any(k in u for k in keys)), (MUTED, 'Övrig last'))


def plan_meta(c, with_kaj=False):
    d = datetime.strptime(c['eta'], '%Y-%m-%d') if c.get('eta') else None
    parts = [('ETA ' + VD[d.weekday()] + ' ' + nolink(d.strftime('%y-%m-%d'))) if d and not c.get('i_hamn') else '']
    if with_kaj and c.get('kaj'):
        parts.append(('Kaj %s %s' % (c['kaj'], c.get('kajnamn') or '')).strip())
    if not c.get('i_hamn'):
        parts.append(plan_days(c))
    return ' · '.join(p for p in parts if p)


def cargo_box(c, meta=''):
    """Ruta med lastens kategori, last och kund. Bara i mejlet, aldrig på sidan."""
    col, lab = cargo_kind(c.get('last'))
    last = c.get('last') or 'Last ej angiven'
    kund = ('<span style="color:%s;font-weight:normal"> &middot; %s</span>' % (MUTED, c['kund'])) if c.get('kund') and c['kund'] != c.get('last') else ''
    meta = ('<span style="color:%s;font-weight:normal;font-size:12px"> &middot; %s</span>' % (MUTED, meta)) if meta else ''
    return ('<div style="margin-top:6px;font-size:13px;font-weight:bold;color:%s;font-family:Arial,Helvetica,sans-serif">'
            '<span style="display:inline-block;width:8px;height:8px;border-radius:4px;background:%s;vertical-align:1px"></span>&nbsp; %s%s%s</div>') % (
        NAVY, col, last, kund, meta)


def plan_line(c, with_kaj=False):
    """Båtlistans uppgifter i ett fartygskort: last och kund i en ruta, ETA och dagar vid kaj under."""
    return cargo_box(c, plan_meta(c, with_kaj))


def plan_block(plan, now, used=()):
    """Anlöp i båtlistan som inte redan syns i ett fartygskort, med last och kund (bara i mejlet, aldrig på sidan)."""
    if plan is None:
        return ''
    if plan.get('error'):
        return head('LÄNGRE FRAM ENLIGT BÅTLISTAN', NAVY) + empty('Båtlistan kunde inte läsas i morse (%s). Kontrollera att Björsbos mall inte har ändrats.' % plan['error'])
    today = now.astimezone(TZ).date().isoformat()
    # med kommer anlöp med ETA från i dag, och anlöp som har bokade kajdagar framåt även om ETA saknas eller redan passerat,
    # så att samma fartyg står här som i kajbeläggningen
    def kommande(c):
        return (c.get('eta') and c['eta'] >= today) or (c.get('kaj') and c.get('till') and c['till'] >= today)
    calls = sorted([c for c in plan['calls'] if kommande(c) and pnorm(c['name']) not in used],
                   key=lambda c: c['eta'] if c.get('eta') and c['eta'] >= today else c.get('fran') or c['till'])
    vd = VD
    out = head('LÄNGRE FRAM ENLIGT BÅTLISTAN', NAVY)
    if not calls:
        return out + empty('Inga fler kommande anlöp i den senaste båtlistan.')
    rows = ''
    for c in calls:
        if c.get('eta') and c['eta'] >= today:
            d = datetime.strptime(c['eta'], '%Y-%m-%d')
            when = 'ETA %s %s' % (vd[d.weekday()], d.strftime('%y-%m-%d'))
        else:
            d = datetime.strptime(c.get('fran') or c['till'], '%Y-%m-%d')
            when = 'Kaj bokad %s %s' % (vd[d.weekday()], d.strftime('%y-%m-%d'))
        kaj = ('Kaj %s %s' % (c['kaj'], c.get('kajnamn') or '')).strip() if c.get('kaj') else 'Kaj ej angiven'
        rows += ('<tr><td style="padding:10px 0;border-bottom:1px solid %s;font-family:Arial,Helvetica,sans-serif">'
                 '<table role="presentation" width="100%%" cellspacing="0" cellpadding="0"><tr>'
                 '<td style="font-size:14px;font-weight:bold;color:%s">%s</td>'
                 '<td align="right" style="font-size:12px;font-weight:bold;color:%s;white-space:nowrap">%s</td></tr></table>'
                 '<div style="font-size:12px;color:%s;margin-top:2px">%s</div>%s</td></tr>') % (
            LINE, NAVY, c['name'], NAVY, when, MUTED,
            ' · '.join(x for x in (kaj, plan_days(c), '' if c.get('eta') and c['eta'] >= today else 'ETA saknas i båtlistan' if not c.get('eta') else 'ETA i båtlistan har passerat') if x), cargo_box(c))
    mott = t(plan['received']).astimezone(TZ).strftime('%y-%m-%d %H:%M') if plan.get('received') else ''
    return out + ('<div style="background:#ffffff;border-radius:8px;padding:4px 16px 6px"><table role="presentation" width="100%%" cellspacing="0" cellpadding="0">%s</table>'
                  '%s</div>') % (rows, '')


def plan_banner(plan, now):
    """En rad överst om vilken båtlista uppgifterna bygger på. Orange om listan är äldre än 7 dagar eller inte gick att läsa."""
    if plan is None:
        return ''
    if plan.get('error'):
        txt, warn = 'Båtlistan kunde inte läsas i morse. Last, kund och ETA från båtlistan saknas i rapporten.', True
    elif plan.get('received'):
        r = t(plan['received']).astimezone(TZ)
        dagar = (now.astimezone(TZ).date() - r.date()).days
        txt = 'Last, kund och ETA bygger på senast mottagna båtlista, %s.' % nolink(r.strftime('%Y-%m-%d'))
        warn = dagar > 7
        if warn:
            txt += ' Listan är %d dagar gammal, kontrollera med Björsbo.' % dagar
    else:
        return ''
    if warn:
        return ('<div style="background:#FFF4E0;border-left:4px solid #E8A33D;padding:7px 10px;font-size:12px;color:%s;'
                'font-family:Arial,Helvetica,sans-serif">%s</div>') % (INK, txt)
    return '<div style="font-size:12px;color:%s;padding:2px 6px 0;font-family:Arial,Helvetica,sans-serif">%s</div>' % (MUTED, txt)


def plan_note(plan):
    mott = t(plan['received']).astimezone(TZ).strftime('%y-%m-%d %H:%M') if plan.get('received') else ''
    return '<div style="font-size:11px;color:%s;padding:2px 4px 0">Last och kund enligt Björsbo Shippings båtlista, mottagen %s. Visas bara i detta mejl, aldrig på webbsidan.</div>' % (MUTED, mott)


def build(now, ships, anlop, coming, lots=None, wx=None, plan=None):
    day = now - timedelta(hours=24)
    quay = [(m, s) for m, s in ships.items() if s.get('arrival') or s.get('before_log')]
    redd = [(m, s) for m, s in ships.items() if s.get('anchor_start') and not s.get('arrival') and not s.get('before_log')]
    lots, wx = lots or [], wx or {}
    known = {(s.get('name') or '').strip().upper() for s in ships.values()} | {n.strip().upper() for _, n, _, _ in coming}
    expected = [c for c in sorted(lots, key=lambda c: c.get('planned') or '')
                if c['dir'] == 'in' and c.get('status') != 'Avslutad' and c['name'] not in known]

    pidx = {pnorm(c['name']): c for c in (plan or {}).get('calls', [])}
    used = set()

    def bl(name, with_kaj=False):
        c = pidx.get(pnorm(name))
        if not c:
            return ''
        used.add(pnorm(name))
        return plan_line(c, with_kaj)

    # avvikelser, kajbeläggning och månadssiffror
    byname = {}
    for m, s in ships.items():
        byname[(s.get('name') or '').strip().upper()] = m
    for e_, n_, m_, _ in coming:
        byname[n_.strip().upper()] = m_
    for r in anlop or []:
        if r.get('name') and r.get('mmsi'):
            byname.setdefault(r['name'].strip().upper(), r['mmsi'])
    need = {c['name'].strip().upper() for c in lots if c.get('kaj')} | {c['name'].strip().upper() for c in (plan or {}).get('calls', []) if c.get('kaj')} | set(byname)
    lens = {}
    for n_ in need:
        m_ = byname.get(n_)
        if m_:
            if str(m_) not in LENS:
                info(m_)
            if LENS.get(str(m_)):
                lens[n_] = LENS[str(m_)]
    qk = {}
    for m, s in quay:
        if s.get('arrival'):
            ls = lots_for(lots, s['name'])
            k_ = next((c for c in ls if c['dir'] == 'ut' and c.get('kaj')), None) or next((c for c in reversed(ls) if c['dir'] == 'in' and c.get('kaj')), None)
            kk = (k_ or {}).get('kaj') or (pidx.get(pnorm(s['name'])) or {}).get('kaj')
            if kk:
                qk[s['name'].strip().upper()] = (kk, t(s['arrival']))
    lotsU = [dict(c, name=c['name'].strip().upper()) for c in lots]
    planU = {'calls': [dict(c, name=c['name'].strip().upper()) for c in (plan or {}).get('calls', [])]} if plan else None
    devs = kajplan.deviations(now, [(s['name'].strip().upper(), t(s['arrival'])) for m, s in quay if s.get('arrival')],
                              [(s['name'].strip().upper(), t(s['anchor_start'])) for m, s in redd], lotsU, planU,
                              {(s.get('name') or '').strip().upper() for s in ships.values()} | {n_.strip().upper() for _, n_, _, _ in coming}
                              | {r['name'].strip().upper() for r in (anlop or []) if r.get('name') and r.get('arrival') and t(r['arrival']) > now - timedelta(days=10)})
    occ = kajplan.occupancy(now, qk, lotsU, planU, lens=lens)
    body = sanctions_block() + kajplan.dev_block(devs) + head('VID KAJ', GREEN, len(quay))
    for m, s in sorted(quay, key=lambda x: x[1].get('arrival') or ''):
        lab, size = info(m, s.get('shipType'))
        typ_, *rest = lab.split(' · ')
        ls = lots_for(lots, s['name'])
        ut = next((c for c in ls if c['dir'] == 'ut' and c.get('status') != 'Avslutad'), None)
        k = ut or next((c for c in reversed(ls) if c['dir'] == 'in'), None)
        if s.get('before_log') or not s.get('arrival'):
            tid, ank = 'sedan före loggstart', 'Låg vid kaj när loggen startade'
        else:
            w = logg.hours(s.get('anchor_start'), s['arrival'])
            tid = dur((now - t(s['arrival'])).total_seconds() / 3600)
            ank = 'Ankom %s · %s' % (fmt(s['arrival']), ('väntade %s på redden' % dur(w)) if w else 'ingen väntan på redden')
        pin = ' · '.join(x for x in ((kaj_pin(k, 'Förtöjd vid') or 'Vid kaj, kajnummer okänt'), tid) if x)
        dest = DESTS.get(str(m), '')
        dep = ('Avgår enligt lotsplanen <b style="color:%s">%s</b>%s&nbsp; %s' % (
            NAVY, fmt(ut['planned']), (' till <b style="color:%s">%s</b>' % (NAVY, cap(dest))) if dest and not DEST.search(dest) else '',
            status_tag(ut.get('status')))) if ut else ''
        body += card(GREEN, s['name'], typ_, pin, ' · '.join([size] if size else []), '', ank + ('<br>' + dep if dep else '') + bl(s['name']), dg_tag(s.get('shipType')), rest[0] if rest else '')
    if not quay:
        body += empty('Inget fartyg vid kaj just nu.')

    body += head('PÅ REDDEN', ORANGE, len(redd))
    for m, s in sorted(redd, key=lambda x: x[1]['anchor_start']):
        lab, size = info(m, s.get('shipType'))
        typ_, *rest = lab.split(' · ')
        h = (now - t(s['anchor_start'])).total_seconds() / 3600
        inn = next((c for c in lots_for(lots, s['name']) if c['dir'] == 'in' and c.get('status') != 'Avslutad'), None)
        dest = DESTS.get(str(m), '')
        sub = ' · '.join(([size] if size else []) + (['Destination ' + cap(dest)] if dest else []))
        foot = 'Ligger still sedan ' + fmt(s['anchor_start']) + ('<br>' + lots_in(inn) if inn else '') + bl(s['name'], not inn)
        body += card(ORANGE, s['name'], typ_, kaj_pin(inn, 'Planerad'), sub, dur(h), foot, dg_tag(s.get('shipType')), rest[0] if rest else '')
    if not redd:
        body += empty('Inga fartyg väntar på redden.')

    body += head('PÅ VÄG IN', CYAN, len(coming) + len(expected))
    for e, name, m, st in coming[:6]:
        lab, size = info(m, st)
        typ_, *rest = lab.split(' · ')
        inn = next((c for c in lots_for(lots, name) if c['dir'] == 'in' and c.get('status') != 'Avslutad'), None)
        dest = DESTS.get(str(m), '')
        sub = ' · '.join(([size] if size else []) + (['Destination ' + cap(dest)] if dest else []))
        # ETA på två rader, så att kortets titelrad får plats i en mobil
        right = ('<span style="font-size:10px;letter-spacing:1px;color:%s">ETA</span><br><span style="font-size:13px">%s</span>' % (
            MUTED, nolink(e.astimezone(TZ).strftime('%y-%m-%d %H:%M')))) if e else '<span style="font-size:12px">ETA saknas</span>'
        body += card(CYAN, name, typ_, kaj_pin(inn, 'Planerad'), sub, right, (lots_in(inn) or '') + bl(name, not inn), dg_tag(st), rest[0] if rest else '')
    for c in expected:
        body += card(CYAN, c['name'], 'Lotsplan', kaj_pin(c, 'Planerad'), 'Syns inte i AIS-området än', '', lots_in(c) + bl(c['name']))
    if not coming and not expected:
        body += empty('Inget fartyg har angett Hargshamn som destination.')
    lt = lots_table(lots, now, pidx, used)
    body += plan_block(plan, now, used)
    body += head('KAJBELÄGGNING', NAVY, sub='Sju dagar framåt enligt lotsplanen, båtlistan och AIS') + kajplan.gantt_compact(now, occ)
    body += head('LOTSPLAN', BLUE) + lt
    done = lots_done(lots, now)
    if done:
        body += ('<div style="font-size:11px;font-weight:bold;letter-spacing:2px;color:%s;margin:14px 4px 8px">AVSLUTADE SENASTE DYGNET</div>' % MUTED) + done
    body += head('VÄDER OCH VATTEN', CYAN) + weather_block(wx, now)

    ev = []
    for m, s in ships.items():
        if s.get('arrival') and t(s['arrival']) >= day:
            w = logg.hours(s.get('anchor_start'), s['arrival'])
            ev.append((t(s['arrival']), 'in', '<b>%s</b> kom till kaj%s' % (s['name'], ', efter %s på redden' % dur(w) if w else '')))
        if s.get('anchor_start') and t(s['anchor_start']) >= day:
            ev.append((t(s['anchor_start']), 'redd', '<b>%s</b> la sig på redden' % s['name']))
    for a in anlop:
        if t(a['departure']) >= day:
            q = a.get('hours_at_quay')
            ev.append((t(a['departure']), 'ut', '<b>%s</b> lämnade kaj%s' % (a['name'], ' efter %s' % dur(q) if q else '')))
        if a.get('arrival') and t(a['arrival']) >= day:
            ev.append((t(a['arrival']), 'in', '<b>%s</b> kom till kaj' % a['name']))
        if a.get('anchor_start') and t(a['anchor_start']) >= day:
            ev.append((t(a['anchor_start']), 'redd', '<b>%s</b> la sig på redden' % a['name']))
    body += head('SENASTE DYGNET', BLUE) + timeline(ev, now)
    if anlop:
        mon = ['JANUARI', 'FEBRUARI', 'MARS', 'APRIL', 'MAJ', 'JUNI', 'JULI', 'AUGUSTI', 'SEPTEMBER', 'OKTOBER', 'NOVEMBER', 'DECEMBER'][now.astimezone(TZ).month - 1]
        body += head(mon + ' I SIFFROR', NAVY, sub='Från månadens början till i dag') + kajplan.month_stats(anlop, now)

    body += ('<div style="margin:20px 0 8px"><a href="%s" style="display:block;background:%s;color:#ffffff;text-decoration:none;text-align:center;'
             'font-weight:bold;font-size:15px;padding:13px;border-radius:6px;font-family:Arial,Helvetica,sans-serif">Öppna kartan och hela listan</a></div>') % (PAGE, NAVY)
    body += ('<div style="font-size:11px;color:%s;padding:8px 4px 4px;line-height:1.5">Källa: Fintraffic, digitraffic.fi, AIS-data under licensen CC BY 4.0. '
             'Lotsningar: Sjöfartsverkets publika lotsplan, planeringsstöd som inte kan läggas till grund för anspråk mot Sjöfartsverket. '
             'Väder och vattenstånd: SMHI. Vintersjöfart: Sjöfartsverket och Fintraffic. %s'
             'Tiderna är svensk tid.<br><a href="%s" style="color:%s">Avsluta eller ändra prenumerationen</a></div>'
             '<!--ADMIN-->') % (MUTED, 'Båtlista: Björsbo Shipping. Last och kund visas bara i detta mejl, aldrig på webbsidan. ' if plan else '', FORM_URL, MUTED)

    lede = '%s fartyg vid kaj' % (['Inget', 'Ett', 'Två', 'Tre', 'Fyra', 'Fem', 'Sex'][len(quay)] if len(quay) < 7 else len(quay))
    lede += ', %s väntar på redden.' % (['inget', 'ett', 'två', 'tre', 'fyra', 'fem', 'sex'][len(redd)] if len(redd) < 7 else len(redd)) if redd else '.'
    nxt = sorted([c for c in lots if c.get('status') != 'Avslutad' and c.get('planned') and now < t(c['planned']) < now + timedelta(hours=36)],
                 key=lambda c: c['planned'])
    if nxt:
        c = nxt[0]
        lede += ' Nästa lotsning: %s %s %s.' % (c['name'], 'in' if c['dir'] == 'in' else 'ut', fmt(c['planned']))
    lokal = now.astimezone(TZ)
    datum_txt = '%s %d %s' % (DAGAR[lokal.weekday()], lokal.day, MAN[lokal.month - 1])
    top = ('<tr><td style="background:%s;border-radius:10px 10px 0 0;padding:22px 20px 20px;font-family:Arial,Helvetica,sans-serif">'
           '<div style="font-size:11px;font-weight:bold;letter-spacing:3px;color:%s">HARGS HAMN &middot; MORGONLÄGE</div>'
           '<div style="font-size:26px;font-weight:bold;margin-top:6px;color:#ffffff">%s</div>'
           '<div style="font-size:14px;color:#B9CCE0;margin-top:4px">%s</div></td></tr>') % (NAVY, CYAN, datum_txt, lede)
    top += ('<tr><td style="background:%s;padding:14px 6px 2px"><table role="presentation" width="100%%" cellspacing="0" cellpadding="0"><tr>%s%s%s</tr></table></td></tr>') % (
        BG, stat(len(quay), 'VID KAJ', GREEN), stat(len(redd), 'PÅ REDDEN', ORANGE), stat(len(coming) + len(expected), 'PÅ VÄG', CYAN))
    pb = plan_banner(plan, now)
    if pb:
        top += '<tr><td style="background:%s;padding:8px 10px 0">%s</td></tr>' % (BG, pb)
    top += '<tr><td style="background:%s;padding:0 12px 18px;border-radius:0 0 10px 10px;font-family:Arial,Helvetica,sans-serif">%s</td></tr>' % (BG, body)
    html = ('<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">' + HEADFIX + '</head>'
            '<body style="margin:0;padding:0;background:#E9EEF3"><table role="presentation" width="100%%" cellspacing="0" cellpadding="0" style="background:#E9EEF3">'
            '<tr><td align="center" style="padding:16px 10px"><table role="presentation" width="100%%" cellspacing="0" cellpadding="0" '
            'style="max-width:600px;font-family:Arial,Helvetica,sans-serif;color:%s">%s</table></td></tr></table></body></html>') % (INK, top)
    text = 'Fartyg i Hargshamn, %s\n%s\nVid kaj: %s\nPå redden: %s\nSe %s' % (
        datum_txt, lede, ', '.join(s['name'] for _, s in quay) or 'inga', ', '.join(s['name'] for _, s in redd) or 'inga', PAGE)
    return antilink(html), text


def plan_full():
    """Båtlistan med last och kund direkt ur brevlådan. None om den inte går att hämta."""
    try:
        return batlista.latest(full=True)
    except Exception as ex:
        print('Båtlistan kunde inte hämtas:', ex)
        return {'error': str(ex), 'calls': []}


def main():
    need = ['SMTP_HOST', 'SMTP_PORT', 'SMTP_USER', 'SMTP_PASS', 'MAIL_FROM']
    if not all(os.environ.get(k) for k in need):
        print('Inställningar saknas, inget skickas.')
        return
    fixed = sorted({m.strip().lower() for m in (os.environ.get('MAIL_TO') or '').split(',') if m.strip()})
    subs = [m for m in subscribers() if m not in fixed]
    to = fixed + subs
    if not to:
        print('Inga mottagare.')
        return
    now = datetime.now(timezone.utc)
    state = logg.load('state.json', {'ships': {}})
    ships = state.get('ships', {})
    html, text = build(now, ships, logg.load('anlop.json', []), on_the_way(ships, now),
                       logg.load('lots.json', {}).get('calls', []), weather(now), plan_full())
    datum = now.astimezone(TZ).strftime('%Y-%m-%d')

    # de fasta mottagarna (MAIL_TO) får också en rad om vilka som får mejlet
    admin = ('<p style="font-size:11px;color:#52606D;border-top:1px solid #D9E2EC;padding:8px 4px 0;margin:8px 0 0">'
             'Bara till dig: i dag skickat till %d mottagare: %s</p>') % (len(to), ', '.join(to))
    # Ett mejl per mottagare med mottagaren i To. Mejl till avsändaren själv med alla i Bcc
    # är ett typiskt skräppostmönster och fick rapporten att hamna i skräpposten.
    msgs = []
    for rcpt in to:
        msg = EmailMessage()
        msg['Subject'] = 'Fartyg i Hargshamn %s' % datum
        msg['From'] = os.environ['MAIL_FROM']
        msg['To'] = rcpt
        msg['Date'] = formatdate(localtime=False)
        msg['Message-ID'] = make_msgid(domain=os.environ['MAIL_FROM'].split('@')[-1].strip('> '))
        msg.set_content(text)
        msg.add_alternative(html.replace('<!--ADMIN-->', admin) if rcpt in fixed else html, subtype='html')
        msgs.append(msg)
    port = int(os.environ['SMTP_PORT'])
    if port == 465:
        with smtplib.SMTP_SSL(os.environ['SMTP_HOST'], port, context=ssl.create_default_context()) as s:
            s.login(os.environ['SMTP_USER'], os.environ['SMTP_PASS'])
            for m in msgs: s.send_message(m)
    else:
        with smtplib.SMTP(os.environ['SMTP_HOST'], port) as s:
            s.starttls(context=ssl.create_default_context())
            s.login(os.environ['SMTP_USER'], os.environ['SMTP_PASS'])
            for m in msgs: s.send_message(m)
    print('Skickat till %d mottagare.' % len(to))


if __name__ == '__main__':
    main()
