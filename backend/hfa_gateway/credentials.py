"""Local, per-Windows-user application credentials. No files or browser access."""
import ctypes as ct
from ctypes import wintypes as wt
import sys

_TARGETS = {
    'openai': 'ShenGangMedicalAssistant/OpenAI',
    'deepseek': 'ShenGangMedicalAssistant/DeepSeek',
}
_GENERIC = 1
_LOCAL_MACHINE = 2  # Same Windows user on this computer only; no roaming.
_NOT_FOUND = 1168


class _Credential(ct.Structure):
    _fields_ = [
        ('Flags', wt.DWORD), ('Type', wt.DWORD), ('TargetName', wt.LPWSTR),
        ('Comment', wt.LPWSTR), ('LastWritten', wt.FILETIME),
        ('CredentialBlobSize', wt.DWORD), ('CredentialBlob', ct.c_void_p),
        ('Persist', wt.DWORD), ('AttributeCount', wt.DWORD),
        ('Attributes', ct.c_void_p), ('TargetAlias', wt.LPWSTR), ('UserName', wt.LPWSTR),
    ]


_PCred = ct.POINTER(_Credential)


def _api():
    if sys.platform != 'win32':
        raise OSError('需要 Windows 凭据管理器。')
    lib = ct.WinDLL('advapi32.dll', use_last_error=True)
    lib.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.POINTER(_PCred)]
    lib.CredReadW.restype = wt.BOOL
    lib.CredWriteW.argtypes = [_PCred, wt.DWORD]
    lib.CredWriteW.restype = wt.BOOL
    lib.CredDeleteW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD]
    lib.CredDeleteW.restype = wt.BOOL
    lib.CredFree.argtypes = [ct.c_void_p]
    lib.CredFree.restype = None
    return lib


def load(provider):
    lib = _api()
    ptr = _PCred()
    if not lib.CredReadW(_TARGETS[provider], _GENERIC, 0, ct.byref(ptr)):
        error = ct.get_last_error()
        if error == _NOT_FOUND:
            return ''
        raise ct.WinError(error)
    try:
        entry = ptr.contents
        if not entry.CredentialBlob or not 0 < entry.CredentialBlobSize <= 2560:
            raise OSError('本机凭据不可用。')
        try:
            key = ct.string_at(entry.CredentialBlob, entry.CredentialBlobSize).decode('utf-16-le')
        except UnicodeError:
            raise OSError('本机凭据不可用。') from None
        if not key.isascii() or not key.isprintable() or ' ' in key:
            raise OSError('本机凭据格式无效。')
        return key
    finally:
        lib.CredFree(ptr)


def save(provider, key):
    lib = _api()
    data = key.encode('utf-16-le')
    if not 0 < len(data) <= 2560:
        raise OSError('密钥长度超出 Windows 凭据限制。')
    blob = ct.create_string_buffer(data)
    try:
        entry = _Credential(Type=_GENERIC, TargetName=_TARGETS[provider], UserName=provider,
                            CredentialBlob=ct.addressof(blob), CredentialBlobSize=len(data),
                            Persist=_LOCAL_MACHINE, Comment='深港医助 API')
        if not lib.CredWriteW(ct.byref(entry), 0):
            raise ct.WinError(ct.get_last_error())
    finally:
        ct.memset(blob, 0, ct.sizeof(blob))


def remove(provider):
    lib = _api()
    if lib.CredDeleteW(_TARGETS[provider], _GENERIC, 0):
        return True
    error = ct.get_last_error()
    if error == _NOT_FOUND:
        return False
    raise ct.WinError(error)
