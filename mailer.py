"""Sending the finished EPUB by e-mail through the person's own mail account (SMTP).

Nothing goes through our servers: the app talks straight to Gmail, Outlook, iCloud, Yahoo… with an
*app password* the person creates in their account. The password is kept in the system keychain
(Windows Credential Manager / macOS Keychain) when available.
"""

import json
import os
import re
import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path

import certifi

import paths

KEYRING_SERVICE = "EPUBGenerator"
# Mail services refuse big attachments (Gmail: 25 MB once encoded, which adds a third).
MAX_ATTACHMENT_BYTES = 18 * 1024 * 1024
TIMEOUT_SECONDS = 60
EMAIL_PATTERN = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")

PRESETS = {
    "gmail": {
        "label": "Gmail", "host": "smtp.gmail.com", "port": 465, "security": "ssl",
        "domains": ["gmail.com", "googlemail.com"],
        "help_url": "https://myaccount.google.com/apppasswords",
        "help": "En tu cuenta de Google activa la verificación en dos pasos y crea una «contraseña de aplicación».",
    },
    "outlook": {
        "label": "Outlook / Hotmail", "host": "smtp-mail.outlook.com", "port": 587, "security": "starttls",
        "domains": ["outlook.com", "outlook.es", "hotmail.com", "hotmail.es", "live.com", "msn.com"],
        "help_url": "https://account.live.com/proofs/AppPassword",
        "help": "En tu cuenta de Microsoft activa la verificación en dos pasos y crea una «contraseña de aplicación».",
    },
    "icloud": {
        "label": "iCloud", "host": "smtp.mail.me.com", "port": 587, "security": "starttls",
        "domains": ["icloud.com", "me.com", "mac.com"],
        "help_url": "https://account.apple.com/account/manage",
        "help": "En tu cuenta de Apple, sección Iniciar sesión y seguridad, crea una «contraseña específica de app».",
    },
    "yahoo": {
        "label": "Yahoo", "host": "smtp.mail.yahoo.com", "port": 465, "security": "ssl",
        "domains": ["yahoo.com", "yahoo.es", "ymail.com"],
        "help_url": "https://login.yahoo.com/account/security",
        "help": "En la seguridad de tu cuenta de Yahoo, genera una «contraseña de aplicación».",
    },
}


class MailError(Exception):
    """A problem the person can act on; the message is shown as is."""


# --- Settings --------------------------------------------------------------------


def detect_preset(address: str) -> str:
    domain = address.rsplit("@", 1)[-1].strip().lower() if "@" in address else ""
    return next((key for key, preset in PRESETS.items() if domain in preset["domains"]), "")


def _read_file() -> dict:
    try:
        data = json.loads(paths.SETTINGS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_file(data: dict) -> None:
    paths.SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = paths.SETTINGS_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    os.replace(temporary, paths.SETTINGS_FILE)


def _keyring():
    try:
        import keyring

        return keyring
    except Exception:
        return None


def get_password(address: str) -> str:
    if not address:
        return ""
    store = _keyring()
    if store is not None:
        try:
            value = store.get_password(KEYRING_SERVICE, address)
            if value:
                return value
        except Exception:
            pass
    return _read_file().get("password", "")


def _store_password(address: str, password: str) -> None:
    """Keychain when there is one, otherwise the settings file (only readable by the person)."""
    data = _read_file()
    store = _keyring()
    if store is not None:
        try:
            store.set_password(KEYRING_SERVICE, address, password)
            data.pop("password", None)
            _write_file(data)
            return
        except Exception:
            pass
    data["password"] = password
    _write_file(data)


def load_settings() -> dict:
    data = _read_file()
    return {
        "email": data.get("email", ""),
        "to": data.get("to", ""),
        "provider": data.get("provider", ""),
        "host": data.get("host", ""),
        "port": int(data.get("port") or 0),
        "security": data.get("security", "ssl"),
    }


def public_settings() -> dict:
    settings = load_settings()
    settings["has_password"] = bool(get_password(settings["email"]))
    return settings


def save_settings(data: dict) -> dict:
    """Validate and store what the person typed. A blank password keeps the one already saved."""
    email = str(data.get("email", "")).strip()
    if not EMAIL_PATTERN.match(email):
        raise MailError("Escribe tu dirección de correo completa, por ejemplo nombre@gmail.com.")
    to = str(data.get("to", "")).strip() or email
    if not EMAIL_PATTERN.match(to):
        raise MailError("La dirección donde quieres recibir los libros no es válida.")

    provider = str(data.get("provider", "")).strip() or detect_preset(email)
    if provider and provider != "custom" and provider not in PRESETS:
        raise MailError("Proveedor de correo desconocido.")
    if provider in PRESETS:
        host, port, security = PRESETS[provider]["host"], PRESETS[provider]["port"], PRESETS[provider]["security"]
    else:
        host = str(data.get("host", "")).strip()
        try:
            port = int(data.get("port") or 0)
        except (TypeError, ValueError):
            port = 0
        security = str(data.get("security", "ssl"))
        if not host or not 0 < port < 65536 or security not in ("ssl", "starttls"):
            raise MailError("Indica el servidor de correo saliente (SMTP), el puerto y el tipo de seguridad.")
        provider = "custom"

    previous = _read_file()
    stored = {**previous, "email": email, "to": to, "provider": provider, "host": host, "port": port, "security": security}
    _write_file(stored)

    password = re.sub(r"\s+", "", str(data.get("password", "")))  # app passwords are shown in groups of 4
    if password:
        _store_password(email, password)
    elif not get_password(email):
        raise MailError("Falta la contraseña de aplicación de tu correo.")
    return public_settings()


# --- Sending -----------------------------------------------------------------------


def _connect(settings: dict) -> smtplib.SMTP:
    context = ssl.create_default_context(cafile=certifi.where())
    if settings["security"] == "ssl":
        return smtplib.SMTP_SSL(settings["host"], settings["port"], timeout=TIMEOUT_SECONDS, context=context)
    server = smtplib.SMTP(settings["host"], settings["port"], timeout=TIMEOUT_SECONDS)
    server.starttls(context=context)
    return server


def _friendly(exc: Exception, settings: dict) -> MailError:
    preset = PRESETS.get(settings.get("provider", ""), {})
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        hint = f" {preset['help']}" if preset else ""
        return MailError("El correo rechazó el acceso. Comprueba la dirección y usa una contraseña de aplicación, no la normal." + hint)
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return MailError("El destinatario no es válido o el correo lo rechazó.")
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return MailError("El correo no permite enviar con esa dirección o el archivo es demasiado grande.")
    if isinstance(exc, smtplib.SMTPDataError):
        return MailError("El correo rechazó el mensaje; es posible que el libro pese demasiado.")
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return MailError("El servidor de correo tardó demasiado en responder. Inténtalo de nuevo.")
    if isinstance(exc, ssl.SSLError):
        return MailError("No se pudo establecer una conexión segura con el servidor de correo.")
    if isinstance(exc, (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected)) or (
        isinstance(exc, OSError) and not isinstance(exc, smtplib.SMTPException)
    ):
        return MailError("No se pudo conectar con el servidor de correo. Revisa tu conexión a internet.")
    return MailError("No se pudo enviar el correo: " + (str(exc).strip().splitlines() or ["error desconocido"])[0][:160])


def _send(message: EmailMessage) -> None:
    settings = load_settings()
    password = get_password(settings["email"])
    if not settings["email"] or not settings["host"] or not password:
        raise MailError("Primero configura tu correo en «Ajustes de correo».")
    try:
        with _connect(settings) as server:
            server.login(settings["email"], password)
            server.send_message(message)
    except MailError:
        raise
    except Exception as exc:
        raise _friendly(exc, settings) from exc


def send_epub(to: str, epub_path: str, title: str, author: str = "") -> None:
    to = to.strip()
    if not EMAIL_PATTERN.match(to):
        raise MailError("Escribe una dirección de correo válida para recibir el libro.")
    path = Path(epub_path)
    if not path.is_file():
        raise MailError("El archivo del libro ya no está disponible.")
    size = path.stat().st_size
    if size > MAX_ATTACHMENT_BYTES:
        raise MailError(
            f"El libro pesa {size / 1_048_576:.0f} MB y los servicios de correo no admiten adjuntos tan grandes "
            "(el límite suele ser unos 18 MB). Guárdalo y pásalo por otra vía, o crea el EPUB con menos capítulos."
        )
    settings = load_settings()
    message = EmailMessage()
    message["From"] = formataddr(("EPUBGenerator", settings["email"]))
    message["To"] = to
    message["Subject"] = title or "Tu libro EPUB"
    by = f" de {author}" if author else ""
    message.set_content(f"Aquí tienes «{title}»{by}, creado con EPUBGenerator.\n\nÁbrelo con tu lector de EPUB.")
    message.add_attachment(path.read_bytes(), maintype="application", subtype="epub+zip", filename=path.name)
    _send(message)


def send_test() -> str:
    """A short message to the person's own address; proves the settings work. Returns that address."""
    settings = load_settings()
    to = settings["to"] or settings["email"]
    message = EmailMessage()
    message["From"] = formataddr(("EPUBGenerator", settings["email"]))
    message["To"] = to
    message["Subject"] = "EPUBGenerator: el correo funciona"
    message.set_content("Si lees esto, EPUBGenerator ya puede enviarte tus libros por correo.")
    _send(message)
    return to
