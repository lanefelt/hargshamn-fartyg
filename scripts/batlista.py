"""Båtlista för Hargshamn, läst från mäklarens Excel.

Björsbo Shipping skickar sin lista "Väntade fartyg" som Excel-bilaga. Brevlådan
batlista@hamnlogg.se står bland mottagarna. Skriptet hämtar det senaste mejlet
med en Excel-bilaga, läser Hargshamn-delen av fliken "Båtlista" och sparar
data/plan.json för fartygssidan.

Bara uppgifter som får visas öppet sparas: fartyg, ETA, kaj och planerade dagar
vid kaj. Last och kund sparas aldrig i repot. Morgonrapporten hämtar dem direkt
ur brevlådan med full=True och tar bara med dem i mejlet.

Går filen inte att läsa ligger förra listan kvar och ett larm skickas en gång
per mejl till MAIL_TO.

Kräver BATLISTA_PASS (och openpyxl). Saknas lösenordet görs ingenting.
"""
import email, email.header, imaplib, io, json, os, re, smtplib, ssl, sys
from datetime import datetime, date, timezone
from email.message import EmailMessage
from email.utils import parsedate_to_datetime

IMAP_HOST = 'imap.one.com'
USER = 'batlista@hamnlogg.se'
SENDERS = ('bjorsboshipping.se', 'lexprocura.se', 'lanefelt.se', 'hargshamn.se')   # Björsbo, samt vidarebefordran vid test
DATA = os.path.join(os.path.dirname(__file__), '..', 'data')
KAJNAMN = {1: 'Lilla kajen', 2: 'Malmkajen', 3: 'RoRo-rampen', 4: 'Stora kajen', 5: 'Nya Västra kajen', 6: 'Nya Östra kajen'}


class FormatFel(Exception):
    pass


def latest_mail():
    """(xlsx-bytes, filnamn, mottaget, message-id) för det senaste mejlet med Excel-bilaga, eller None."""
    pw = os.environ.get('BATLISTA_PASS')
    if not pw:
        return None
    m = imaplib.IMAP4_SSL(IMAP_HOST, 993, ssl_context=ssl.create_default_context())
    try:
        m.login(USER, pw)
        m.select('INBOX', readonly=True)
        ok, data = m.search(None, 'ALL')
        ids = data[0].split()
        for i in reversed(ids[-60:]):   # nyast först, de senaste 60 räcker
            ok, msgd = m.fetch(i, '(RFC822)')
            msg = email.message_from_bytes(msgd[0][1])
            frm = (msg.get('From') or '').lower()
            if not any(s in frm for s in SENDERS):
                continue
            for part in msg.walk():
                fn = part.get_filename() or ''
                try:
                    fn = str(email.header.make_header(email.header.decode_header(fn)))
                except Exception:
                    pass
                if fn.lower().endswith('.xlsx'):
                    try:
                        rec = parsedate_to_datetime(msg.get('Date')).astimezone(timezone.utc)
                    except Exception:
                        rec = datetime.now(timezone.utc)
                    return part.get_payload(decode=True), fn, rec, (msg.get('Message-ID') or str(i)).strip()
        return None
    finally:
        try:
            m.logout()
        except Exception:
            pass


def _d(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return None


def parse(xlsx):
    """Hargshamn-raderna i fliken Båtlista: namn, eta, i_hamn, kaj, kajnamn, last, kund, fran, till."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(xlsx), data_only=True)
    ws = next((w for w in wb.worksheets if w.title.strip().lower().startswith('båtlista')), wb.worksheets[0])
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    hi = next((i for i, r in enumerate(rows) if r and str(r[0] or '').strip().lower() == 'fartyg'), None)
    if hi is None:
        raise FormatFel('hittar inte rubrikraden "Fartyg"')
    hdr = [str(c or '').strip().lower().rstrip('*').strip() for c in rows[hi]]
    def col(*names):
        for n in names:
            if n in hdr:
                return hdr.index(n)
        return None
    c_eta, c_kaj, c_last, c_kund = col('eta'), col('kaj'), col('last'), col('övrigt', 'kund')
    if c_eta is None or c_kaj is None:
        raise FormatFel('saknar kolumnen ETA eller kaj')
    # datumraden ovanför rubrikerna ger datum för dagkolumnerna
    drow = next((rows[i] for i in range(hi - 1, -1, -1) if sum(isinstance(c, (datetime, date)) for c in rows[i]) >= 5), None)
    days = {j: _d(c) for j, c in enumerate(drow or []) if j > max(c_eta, c_kaj) and _d(c)}
    out, sec = [], None
    for r in rows[hi + 1:]:
        a = str(r[0] or '').strip()
        if not a:
            continue
        if a.startswith('*'):
            break
        rest = [c for c in r[1:] if c not in (None, '') and str(c).strip()]
        if not rest:   # rubrikrad för en hamn, till exempel HALLSTAVIK eller HARGSHAMN
            sec = a.upper()
            continue
        if sec != 'HARGSHAMN':
            continue
        eta_v = r[c_eta]
        kaj = r[c_kaj]
        try:
            kaj = int(str(kaj).strip()) if kaj not in (None, '') else None
        except ValueError:
            kaj = None
        busy = sorted(d for j, d in days.items() if j < len(r) and 'I' in str(r[j] or '').upper())
        out.append({
            'name': a.upper(),
            'eta': _d(eta_v).isoformat() if _d(eta_v) else None,
            'i_hamn': isinstance(eta_v, str) and 'HAMN' in eta_v.upper(),
            'kaj': kaj, 'kajnamn': KAJNAMN.get(kaj),
            'last': str(r[c_last]).strip() if c_last is not None and r[c_last] else '',
            'kund': str(r[c_kund]).strip() if c_kund is not None and r[c_kund] else '',
            'fran': busy[0].isoformat() if busy else None, 'till': busy[-1].isoformat() if busy else None,
        })
    if sec is None or not out:
        raise FormatFel('hittar ingen Hargshamn-del med fartyg')
    return out


def latest(full=False):
    """Senaste båtlistan. full=False tar bort last och kund."""
    got = latest_mail()
    if not got:
        return None
    x, fn, rec, mid = got
    calls = parse(x)
    if not full:
        calls = [{k: v for k, v in c.items() if k not in ('last', 'kund')} for c in calls]
    return {'received': rec.strftime('%Y-%m-%dT%H:%M:%SZ'), 'file': fn, 'id': mid, 'calls': calls}


def alert(text):
    need = ['SMTP_HOST', 'SMTP_PORT', 'SMTP_USER', 'SMTP_PASS', 'MAIL_FROM']
    if not all(os.environ.get(k) for k in need):
        print('Kan inte larma, SMTP saknas.')
        return
    to = [x.strip() for x in (os.environ.get('MAIL_TO') or '').split(',') if x.strip()]
    msg = EmailMessage()
    msg['Subject'] = 'Båtlistan gick inte att läsa'
    msg['From'] = os.environ['MAIL_FROM']
    msg['To'] = ', '.join(to)
    msg.set_content(text)
    with smtplib.SMTP(os.environ['SMTP_HOST'], int(os.environ['SMTP_PORT'])) as s:
        s.starttls(context=ssl.create_default_context())
        s.login(os.environ['SMTP_USER'], os.environ['SMTP_PASS'])
        s.send_message(msg)


def main():
    if not os.environ.get('BATLISTA_PASS'):
        print('BATLISTA_PASS saknas, båtlistan uppdateras inte.')
        return
    path = os.path.join(DATA, 'plan.json')
    old = {}
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            old = json.load(f)
    got = latest_mail()
    if not got:
        print('Inget mejl med båtlista i brevlådan än.')
        return
    x, fn, rec, mid = got
    if mid == old.get('id') and old.get('calls'):
        print('Båtlistan oförändrad (%s).' % fn)
        return
    try:
        calls = [{k: v for k, v in c.items() if k not in ('last', 'kund')} for c in parse(x)]
    except Exception as ex:
        print('Kunde inte läsa båtlistan:', ex)
        if old.get('fel_id') != mid:
            try:
                alert('Den senaste båtlistan från Björsbo (%s, mottagen %s) gick inte att läsa: %s.\n\n'
                      'Förra listan ligger kvar på fartygssidan. Troligen har mallen ändrats.' % (fn, rec.strftime('%Y-%m-%d %H:%M UTC'), ex))
            except Exception as e2:
                print('Larmet kunde inte skickas:', e2)
            old['fel_id'] = mid
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(old, f, ensure_ascii=False, indent=1)
        return
    out = {'updated': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'source': 'Björsbo Shipping',
           'received': rec.strftime('%Y-%m-%dT%H:%M:%SZ'), 'file': fn, 'id': mid, 'calls': calls}
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print('Båtlistan sparad: %d fartyg från %s.' % (len(calls), fn))


if __name__ == '__main__':
    if len(sys.argv) > 1:   # test: python batlista.py fil.xlsx
        print(json.dumps(parse(open(sys.argv[1], 'rb').read()), ensure_ascii=False, indent=1))
    else:
        main()
