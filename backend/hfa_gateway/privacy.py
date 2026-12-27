"""Ephemeral per-tab permissions; no patient identifiers in tokens or URLs."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import re
import secrets
import threading
import time
import unicodedata

from . import config

VERSION = '2026-12-27.billing'
TTL = 15 * 60
TURN_LIMIT = 105
MAX_SESSIONS = 64
# Reject rather than silently editing clinical text. This filter is not anonymisation.
IDENTIFIERS = re.compile(
    r'(?:\d[ \t().+-]*){8,}|[a-z]{1,2}\d{6}\(?[\da]\)?|[a-z]\d{7,9}'
    r'|[\w.+-]+@[\w.-]+|https?://|sk-[\w-]{8,}'
    r'|我叫(?!不醒|不动|不動|不出)|我姓|姓名[:：为是 ]*[\u4e00-\u9fffa-z]|(?:住址|地址|家住|住在|住址是)[:： ]*[^，。？！,?]{2,}'
    r'|(?:身份证|身份證|護照|护照|病历号|病歷號|就诊卡|就診卡|医保卡|醫保卡|微信号|微信號|电话|電話|手機|手机|邮箱|電郵)(?:号|號|码|碼)?[：:是为 ]*[a-z0-9]{3,}'
    r'|(?:街|巷|路|道|栋|棟|室|座|村|楼|樓)\s*\d+\s*(?:号|號|室|单元|樓|楼|座|栋|棟)'
    r'|(?:19|20)\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}', re.I)


def identifiable(text):
    normalized = unicodedata.normalize('NFKC', text)
    return bool(IDENTIFIERS.search(''.join(c for c in normalized if unicodedata.category(c) != 'Cf')))


class ConsentExpired(Exception):
    pass


@dataclass
class Grant:
    expires: float
    provider: str
    session: object = None
    lock: object = field(default_factory=threading.Lock)


_grants = {}
_lock = threading.Lock()
_turn = ContextVar('turn', default=None)


def _forget(entry):
    # Break the back-reference from clinical context after the last active turn.
    if entry.session is not None:
        entry.session.context.triage_session = None
        entry.session = None


def _discard_locked(token):
    entry = _grants.pop(token, None)
    if entry and not entry.lock.locked():
        _forget(entry)


def sweep():
    with _lock:
        for token, entry in list(_grants.items()):
            if entry.expires <= time.monotonic():
                _discard_locked(token)


def grant(provider):
    if provider != config.MODEL.provider:
        raise ConsentExpired
    sweep()
    with _lock:
        if len(_grants) >= MAX_SESSIONS:
            return None
        token = secrets.token_urlsafe(32)
        _grants[token] = Grant(time.monotonic() + TTL, provider)
        return token


def revoke(token):
    with _lock:
        _discard_locked(token)


def lookup(token):
    with _lock:
        entry = _grants.get(token)
        if not entry or entry.provider != config.MODEL.provider or entry.expires <= time.monotonic():
            _discard_locked(token)
            raise ConsentExpired
        return entry


@contextmanager
def processing(token):
    entry = lookup(token)
    if not entry.lock.acquire(blocking=False):
        raise BlockingIOError
    marker = _turn.set((token, time.monotonic() + TURN_LIMIT))
    try:
        with _lock:
            if _grants.get(token) is not entry or entry.expires <= time.monotonic():
                raise ConsentExpired
            entry.expires = time.monotonic() + TTL
        yield entry
        lookup(token)
    finally:
        _turn.reset(marker)
        with _lock:
            if _grants.get(token) is not entry:
                _forget(entry)
            entry.lock.release()


def remaining():
    """Re-check before every model request, including review and follow-ups."""
    ctx = _turn.get()
    if not ctx:
        raise ConsentExpired
    token, deadline = ctx
    lookup(token)
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds
