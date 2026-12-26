"""Les mails, par le serveur SMTP du service. Réglage : dict(serveur, port, mode, compte, mdp, de) ; mode « starttls », « tls » ou « clair »."""
import re, smtplib, ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

import ia

MODES = {"starttls": "STARTTLS, port 587 le plus souvent", "tls": "TLS dès l'ouverture, port 465", "clair": "sans chiffrement, réseau interne seulement"}
ADRESSE = re.compile(r"[\w.+'-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+", re.A)


class Panne(Exception):
    """À montrer telle quelle : ni mot de passe, ni réponse brute du serveur."""


def regler(serveur, port, mode, compte, mdp, de, avant=None):
    """Le réglage tapé, vérifié. Un mot de passe gardé ne part que vers le serveur et le compte pour lesquels il a été donné."""
    if not re.fullmatch(r"[A-Za-z0-9.:-]{1,253}", serveur): raise Panne("Il manque le nom du serveur, comme smtp.exemple.fr.")
    if not port.isdigit() or not 0 < int(port) < 65536: raise Panne("Le port est un nombre, souvent 587, 465 ou 25.")
    if mode not in MODES: raise Panne("Il manque le chiffrement.")
    if not ADRESSE.fullmatch(de): raise Panne("Il manque l'adresse d'expédition, comme imprimatur@exemple.fr.")
    m = dict(serveur=serveur, port=int(port), mode=mode, compte=compte, mdp=mdp, de=de)
    if compte and not mdp and avant and all(avant[k] == m[k] for k in ("serveur", "port", "compte")): m["mdp"] = avant["mdp"]
    if mode == "clair":
        if compte: raise Panne("Sans chiffrement, le mot de passe circulerait en clair : prends STARTTLS ou TLS, ou n'indique pas de compte.")
        try: hors = ia.dehors(f"smtp://[{serveur}]" if ":" in serveur else f"smtp://{serveur}")
        except ia.Panne as e: raise Panne(str(e)) from None
        if hors: raise Panne("Un serveur extérieur demande un chiffrement : STARTTLS ou TLS.")
    return m


def envoyer(m, a, objet, corps):
    e = EmailMessage(); e["From"], e["To"], e["Subject"] = f"Imprimatur <{m['de']}>", a, re.sub(r"\s+", " ", objet)[:200]; e["Date"], e["Message-ID"], e["Auto-Submitted"] = formatdate(localtime=True), make_msgid(domain=m["de"].split("@")[1]), "auto-generated"; e.set_content(corps)
    sur = ssl.create_default_context()
    try:
        with (smtplib.SMTP_SSL(m["serveur"], m["port"], timeout=30, context=sur) if m["mode"] == "tls" else smtplib.SMTP(m["serveur"], m["port"], timeout=30)) as s:
            if m["mode"] == "starttls": s.starttls(context=sur)
            if m["compte"]: s.login(m["compte"], m["mdp"])
            s.send_message(e)
    except smtplib.SMTPAuthenticationError: raise Panne("Compte ou mot de passe refusé.") from None
    except smtplib.SMTPNotSupportedError: raise Panne("Ce serveur ne propose pas ce chiffrement, ou pas de connexion par mot de passe.") from None
    except smtplib.SMTPRecipientsRefused: raise Panne("Le serveur refuse l'adresse du destinataire.") from None
    except smtplib.SMTPSenderRefused: raise Panne("Le serveur refuse l'adresse d'expédition.") from None
    except ssl.SSLCertVerificationError: raise Panne("Le certificat du serveur n'est pas reconnu.") from None
    except (smtplib.SMTPException, OSError, ValueError): raise Panne("Le serveur de mails ne répond pas comme prévu : vérifie le nom, le port et le chiffrement.") from None
