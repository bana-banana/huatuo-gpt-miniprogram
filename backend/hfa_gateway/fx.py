# -*- coding: utf-8 -*-
"""港币汇率（深港跨境展示用）。

为什么放后端而不是前端写死：
  * 目录价是人民币，折算比例是所有金额共用的同一个乘数，写死在前端页面里
    意味着每次调整都要重新发版、还得等用户更新小程序；
  * 前后端各存一份，迟早会算出两个不一样的数，账单口径必须唯一。

三条设计约束：
  * **不是结算汇率**。真实结算由医院与支付渠道按当日报价完成，这里只用于行前预算，
    所以每个响应都带 disclaimer，前端必须把它显示出来。
  * 外部行情挂了不能连累前端：取不到就用上一次的缓存，再取不到就用 config 里的兜底值，
    **任何情况下都返回结果**，不抛异常、不返回 5xx。
  * 缓存 6 小时（config.FX_TTL_SEC），避免每次打开页面都去打一趟外网。
"""
import json
import threading
import time
import urllib.request

from . import config

_lock = threading.Lock()
_cache = {"payload": None, "fetched_at": 0.0, "error": ""}


def _now_text():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _round4(value):
    try:
        return round(float(value), 4)
    except (TypeError, ValueError):
        return None


def _fallback_payload(reason):
    return {
        "base": "CNY",
        "quote": "HKD",
        "cnyToHkd": config.FX_FALLBACK_CNY_TO_HKD,
        "asOf": config.FX_FALLBACK_AS_OF,
        "state": "fallback",
        "stale": True,
        "source": "config.FX_FALLBACK_CNY_TO_HKD",
        "fetchedAt": _now_text(),
        "ttlSec": config.FX_TTL_SEC,
        "disclaimer": config.FX_DISCLAIMER,
        "note": reason,
    }


def _fetch_live():
    """向公开行情源取一次 CNY→HKD。失败返回 None，由上层降级。"""
    req = urllib.request.Request(
        config.FX_URL,
        headers={"User-Agent": "HFA-Gateway/1.0", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=config.FX_TIMEOUT_SEC) as resp:
        raw = resp.read()
    body = json.loads(raw.decode("utf-8"))
    rate = _round4(((body.get("rates") or {}).get("HKD")))
    if not rate or rate <= 0:
        raise ValueError("行情源没有返回 HKD 汇率")
    # open.er-api.com 给的是 UTC 时间串，取日期部分即可
    as_of = ""
    stamp = body.get("time_last_update_utc") or ""
    if isinstance(stamp, str) and len(stamp) >= 16:
        try:
            as_of = time.strftime("%Y-%m-%d", time.strptime(stamp[:16].strip(), "%a, %d %b %Y"))
        except ValueError:
            as_of = ""
    if not as_of:
        as_of = time.strftime("%Y-%m-%d")
    return {
        "base": "CNY",
        "quote": "HKD",
        "cnyToHkd": rate,
        "asOf": as_of,
        "state": "live",
        "stale": False,
        "source": config.FX_URL,
        "fetchedAt": _now_text(),
        "ttlSec": config.FX_TTL_SEC,
        "disclaimer": config.FX_DISCLAIMER,
        "note": "",
    }


def get_rate(force=False):
    """返回汇率字典。永远成功：live → cached → fallback 三级降级。"""
    if not config.FX_ENABLED:
        payload = _fallback_payload("后端已关闭外部行情（HFA_FX=0）")
        return payload

    with _lock:
        payload = _cache["payload"]
        age = time.time() - _cache["fetched_at"]
        fresh = payload is not None and age < config.FX_TTL_SEC
        if fresh and not force:
            cached = dict(payload)
            # 缓存期内的值仍算 live（就是几小时前取到的那一个），
            # 只是把「多久之前取的」一并告诉调用方，方便它自己决定要不要标注。
            cached["state"] = "live"
            cached["cacheAgeSec"] = int(age)
            return cached

        try:
            live = _fetch_live()
            _cache["payload"] = live
            _cache["fetched_at"] = time.time()
            _cache["error"] = ""
            return dict(live)
        except Exception as exc:                       # noqa: BLE001 - 行情失败一律降级
            _cache["error"] = "%s: %s" % (type(exc).__name__, exc)

        if payload is not None:
            stale = dict(payload)
            stale["state"] = "cached"
            stale["stale"] = True
            stale["note"] = "外部行情暂时取不到，返回上一次成功获取的值（%s）" % _cache["error"]
            return stale

        return _fallback_payload("外部行情取不到且没有缓存（%s）" % _cache["error"])
