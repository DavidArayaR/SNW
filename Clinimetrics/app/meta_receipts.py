"""Lectura de recibos de WhatsApp en español. Nunca ejecutar ni guardar HTML."""
import re
from datetime import date, datetime, timezone
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser

SENDER = "notification@business.whatsapp.com"
MONTHS = "ene feb mar abr may jun jul ago sep oct nov dic".split()


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.skip = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.skip = False

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def extract(text):
    text = " ".join(text.lower().split())

    def amount(label):
        match = re.search(label + r"\s*:?\s*\$\s*(\d{1,3}(?:\.\d{3})+|\d+)(?=\s|$)", text)
        if not match:
            raise ValueError
        value = int(match[1].replace(".", ""))
        if value > 10**15:
            raise ValueError
        return value

    total, subtotal, vat = map(amount, ("importe facturado", "subtotal", "(?:vat amount|iva)"))
    if not total or subtotal + vat != total:
        raise ValueError
    dates = re.findall(r"\b(\d{1,2})\s+([a-z]{3})[a-z]*\.?,?\s+(\d{4})\b",
                       text.split("intervalo de fechas", 1)[-1])
    start, end = [date(int(y), MONTHS.index(m)+1, int(d)) for d,m,y in dates[:2]]
    if end < start:
        raise ValueError
    return start, end, subtotal, vat, total


def parse_receipt(raw, timestamp):
    mail = BytesParser(policy=policy.default).parsebytes(raw)
    senders = mail.get_all("From", [])
    if len(senders)!=1 or len(senders[0].addresses)!=1 or senders[0].addresses[0].addr_spec.lower()!=SENDER:
        return None
    auth = " ".join(str(mail.get("Authentication-Results","")).lower().split())
    if not (auth.startswith("mx.google.com;") and
            re.search(r"\bdmarc=pass\b[^;]*\bheader\.from=business\.whatsapp\.com(?:[;\s]|$)",auth)):
        return None
    subject = " ".join(str(mail.get("Subject","")).split())
    match = re.fullmatch(r"Tu recibo de WhatsApp para el identificador de la cuenta ([0-9]{5,32})",subject,re.I)
    if not match:
        return None
    received = datetime.fromtimestamp(int(timestamp)/1000,timezone.utc).replace(tzinfo=None)
    for kind in ("plain","html"):
        part = mail.get_body(preferencelist=(kind,))
        if not part:
            continue
        try:
            body = part.get_content()
            if kind == "html":
                parser = Text()
                parser.feed(body)
                body = " ".join(parser.parts)
            return (match[1],received,*extract(body),None)
        except (LookupError, ValueError, TypeError):
            continue
    return (match[1],received,None,None,None,None,None,"FORMATO")
