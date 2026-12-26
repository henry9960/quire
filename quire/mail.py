"""Send to Kindle by email, using the person's own mail account."""
from __future__ import annotations

import ctypes
import re
import smtplib
import socket
import ssl
import sys
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

from . import keychain
from .util import QuireError, human_size, safe_name

TARGET = "Quire/smtp"
AMAZON_LIMIT = 50_000_000
# What Amazon's email service accepts and Quire can supply.
TYPES = {"epub": ("application", "epub+zip"), "pdf": ("application", "pdf"), "txt": ("text", "plain"),
         "html": ("text", "html"), "docx": ("application", "vnd.openxmlformats-officedocument.wordprocessingml.document")}


def valid_kindle_address(address: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9._%+\-]+@(?:free\.)?kindle\.(?:com|cn)", address or ""))


class _Credential(ctypes.Structure):
    _fields_ = [("Flags", ctypes.c_uint32), ("Type", ctypes.c_uint32), ("TargetName", ctypes.c_wchar_p),
                ("Comment", ctypes.c_wchar_p), ("LastWritten", ctypes.c_uint64), ("Size", ctypes.c_uint32),
                ("Blob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", ctypes.c_uint32), ("AttributeCount", ctypes.c_uint32),
                ("Attributes", ctypes.c_void_p), ("TargetAlias", ctypes.c_wchar_p), ("UserName", ctypes.c_wchar_p)]


def _advapi():
    if sys.platform != "win32":
        raise QuireError("Saving a password needs Windows Credential Manager or a Mac's Keychain.")
    return ctypes.WinDLL("advapi32", use_last_error=True)


def save_password(user: str, password: str, target: str = TARGET) -> None:
    """Keep the password in Windows Credential Manager or the Mac's Keychain, never in Quire's own files."""
    if sys.platform == "darwin":
        return keychain.save(user, password, target)
    data = password.encode("utf-16-le")
    blob = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    c = _Credential(Type=1, TargetName=target, Size=len(data), Blob=blob, Persist=2, UserName=user)
    if not _advapi().CredWriteW(ctypes.byref(c), 0):
        raise QuireError("Windows wouldn't save the password.")


def load_password(target: str = TARGET) -> str | None:
    if sys.platform == "darwin":
        return keychain.load(target)
    if sys.platform != "win32":
        return None
    lib, p = _advapi(), ctypes.POINTER(_Credential)()
    if not lib.CredReadW(target, 1, 0, ctypes.byref(p)):
        return None
    try:
        return ctypes.string_at(p.contents.Blob, p.contents.Size).decode("utf-16-le") if p.contents.Size else ""
    finally:
        lib.CredFree(p)


def has_password(target: str = TARGET) -> bool:
    return keychain.has(target) if sys.platform == "darwin" else load_password(target) is not None


def forget_password(target: str = TARGET) -> None:
    if sys.platform == "darwin":
        keychain.forget(target)
    elif sys.platform == "win32":
        _advapi().CredDeleteW(target, 1, 0)


class Vault:
    """Windows Credential Manager or the Mac's Keychain, for passwords other than the mail one."""
    save, load, forget = staticmethod(save_password), staticmethod(load_password), staticmethod(forget_password)


def check_settings(s: dict) -> dict:
    out = {"kindle": str(s.get("kindle") or "").strip(), "sender": str(s.get("sender") or "").strip(),
           "host": str(s.get("host") or "").strip(), "user": str(s.get("user") or "").strip() or str(s.get("sender") or "").strip()}
    if not valid_kindle_address(out["kindle"]):
        raise QuireError("Enter the Kindle's own address, which ends in @kindle.com.")
    if not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", out["sender"]):
        raise QuireError("Enter the email address you'll send from.")
    if not re.fullmatch(r"[A-Za-z0-9.\-]+", out["host"]):
        raise QuireError("Enter your mail provider's outgoing (SMTP) server, such as smtp.gmail.com.")
    try:
        out["port"] = int(s.get("port") or 465)
    except (TypeError, ValueError) as e:
        raise QuireError("The port has to be a number, usually 465 or 587.") from e
    if out["port"] not in range(1, 65536):
        raise QuireError("The port has to be a number, usually 465 or 587.")
    return out


def connect(s: dict, password: str) -> smtplib.SMTP:
    """An encrypted, signed-in connection. Quire never sends a password in the clear."""
    context = ssl.create_default_context()
    # Looking up its own name takes a Mac up to a minute, and this is what is sent when it has none.
    me = "[127.0.0.1]" if sys.platform == "darwin" else None
    try:
        if s["port"] == 465:
            server = smtplib.SMTP_SSL(s["host"], s["port"], me, timeout=60, context=context)
        else:
            server = smtplib.SMTP(s["host"], s["port"], me, timeout=60)
            server.starttls(context=context)
        server.login(s["user"], password)
        return server
    except smtplib.SMTPAuthenticationError as e:
        raise QuireError("Your mail provider refused the sign-in. Gmail, iCloud and Yahoo need an app password, "
                         "not your normal one.") from e
    except UnicodeError as e:
        raise QuireError("Mail servers only take plain letters, numbers and symbols in a password. Use an app password.") from e
    except smtplib.SMTPNotSupportedError as e:
        raise QuireError("That mail server doesn't offer an encrypted connection, so nothing was sent.") from e
    except ssl.SSLError as e:
        raise QuireError("A secure connection to the mail server couldn't be made. Try port 465 or 587.") from e
    except (socket.timeout, TimeoutError, socket.gaierror, ConnectionError, OSError, smtplib.SMTPException) as e:
        raise QuireError(f"The mail server {s['host']} couldn't be reached. Check the address and port.") from e


DROPPED = "The connection to the mail server dropped. Check whether the book arrived before trying again."


class MaybeSent(QuireError):
    """The server had the message when the connection failed, so the book may well arrive."""


def send(s: dict, password: str, path: Path, title: str, fmt: str) -> None:
    size = path.stat().st_size
    if fmt not in TYPES:
        raise QuireError(f"Send to Kindle doesn't accept {fmt.upper()} files.")
    if size * 1.37 > AMAZON_LIMIT:
        raise QuireError(f"This book is {human_size(size)}, too big for email. Use USB, or Amazon's Send to Kindle page.")
    msg = EmailMessage()
    msg["From"], msg["To"] = s["sender"], s["kindle"]
    msg["Subject"], msg["Date"] = safe_name(title, 100), formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=s["sender"].split("@")[1])
    msg.set_content("Sent by Quire.")
    msg.add_attachment(path.read_bytes(), maintype=TYPES[fmt][0], subtype=TYPES[fmt][1], filename=f"{safe_name(title, 80)}.{fmt}")
    data = msg.as_bytes()
    server = connect(s, password)
    try:
        limit = server.esmtp_features.get("size", "")
        if limit.isdigit() and int(limit) and len(data) > int(limit):
            raise QuireError(f"Your mail provider only accepts messages up to {human_size(int(limit))}, and this one is "
                             f"{human_size(len(data))}.")
        server.send_message(msg)
    except smtplib.SMTPServerDisconnected as e:
        raise MaybeSent(DROPPED) from e
    except smtplib.SMTPException as e:
        raise QuireError(f"The mail server didn't accept the message ({type(e).__name__}).") from e
    except OSError as e:
        raise MaybeSent(DROPPED) from e
    finally:
        try:
            server.quit()
        except (smtplib.SMTPException, OSError):
            pass
