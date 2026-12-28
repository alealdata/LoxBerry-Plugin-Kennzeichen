# -*- coding: utf-8 -*-
"""E-mail through the mail server configured in LoxBerry (System -> Mailserver): a MIME message for `sendmail -t` (msmtp).

The recipient is always the address entered in LoxBerry; the plugin knows no login and offers no other address."""
import email.message
import email.utils
import html
import json
import os
import re
import subprocess

SENDMAIL = ("/usr/sbin/sendmail", "/usr/bin/msmtp", "/usr/local/bin/msmtp")


def settings(lbhome):
    try:
        with open(os.path.join(lbhome, "config", "system", "mail.json"), encoding="utf-8") as f:
            smtp = (json.load(f) or {}).get("SMTP") or {}
    except (OSError, ValueError, AttributeError):
        smtp = {}
    on = str(smtp.get("ACTIVATE_MAIL", "")).lower() in ("1", "true", "on", "yes", "enabled")
    return {"active": on and bool(smtp.get("EMAIL")), "to": str(smtp.get("EMAIL") or ""), "from": str(smtp.get("EMAIL_FROM") or smtp.get("EMAIL") or "")}


def plain(page):
    """readable text out of the simple HTML of the privacy statement"""
    page = re.sub(r"\s+", " ", page)
    for a, b in ((r"<h4>", "\n\n"), (r"</h4>|</p>", "\n"), (r"<li>", "\n- "), (r"<[^>]+>", "")):
        page = re.sub(a, b, page)
    return html.unescape("\n".join(x.strip() for x in page.split("\n"))).strip() + "\n"


def send(lbhome, subject, text, picture=None):
    """-> error text, empty = handed over to the mail server"""
    s = settings(lbhome)
    if not s["active"]:
        return "Im LoxBerry ist kein Mailserver eingerichtet"
    binary = next((p for p in SENDMAIL if os.path.exists(p)), None)
    if not binary:
        return "sendmail fehlt auf dem LoxBerry"
    try:
        m = email.message.EmailMessage()
        m["From"] = email.utils.formataddr(("LoxBerry Kennzeichenerkennung", s["from"]))
        m["To"], m["Subject"] = s["to"], " ".join(subject.split())
        m["Date"], m["Message-ID"] = email.utils.formatdate(localtime=True), email.utils.make_msgid(domain="kennzeichen.loxberry")
        m.set_content(text)
        if picture:
            m.add_attachment(picture, maintype="image", subtype="jpeg", filename="Lichthupe.jpg")
        p = subprocess.run([binary, "-t", "-i"], input=m.as_bytes(), capture_output=True, timeout=60)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return "Mailversand nicht möglich (%s)" % type(e).__name__
    return "" if p.returncode == 0 else "Der Mailserver hat die E-Mail nicht angenommen (Code %d)" % p.returncode
