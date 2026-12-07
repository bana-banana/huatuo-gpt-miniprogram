# -*- coding: utf-8 -*-
"""HFA 后端 API 网关（标准库实现，零第三方依赖，交接给同学可直接跑）。

启动：
    python -m hfa_gateway.server

接口：
    GET  /                          内置测试台网页（浏览器直接打开就能对话，走的是本网关）
    GET  /api/health                本服务 + 模型服务健康状态
    POST /api/triage/chat           病情初诊多轮对话 {"session_id":"x","text":"...","force_summary":false}
    POST /api/price                 价格估算 {"text":"...","pay_condition":"自费","force_plan":true}
    GET  /api/fee-table             返回本地费用表（供前端核对、供对接同学检查数据）
    GET  /api/fx                    人民币→港币汇率（深港跨境用；带缓存与降级，永远返回 200）
    GET  /api/visit-fee             挂号与诊查费档位（目录里真实存在的几笔，不是推算值）
    GET  /api/context-budget        三种 Prompt 的上下文占用，联调前先看这个

设计说明（给前端同学的交接要点）：
  * 统一返回 {"ok":true,"data":{...}} 或 {"ok":false,"error":{"code":..,"message":..}}；
    message 是可以直接显示给用户的中文，不需要前端再翻译。
  * 已开启 CORS 与 OPTIONS 预检，微信开发者工具里直接请求即可。
  * 模型是纯 CPU 推理，单请求可能 20~60 秒，前端 request 超时请设为 120000ms（120 秒）。

上线用的两个环境变量（**不设就是本地联调行为，一切照旧**）：
  * HFA_API_TOKEN         设置后，除 /api/health 外的 /api/* 必须带请求头 X-HFA-Token，
                          否则 401 UNAUTHORIZED。网关一旦挂到公网就必须设，否则谁都能白嫖模型。
  * HFA_MAX_CONCURRENT    设置后限制同时进行的推理请求数（如 1）；超出的立刻回 503 BUSY，
                          前端提示"稍后再试"即可。纯 CPU 推理一次就能吃满一个核，
                          公网暴露时不限流，一个人连点就能把机器打死。
"""
import json
import os
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

# 允许 `python hfa_gateway/server.py` 与 `python -m hfa_gateway.server` 两种启动方式
if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from hfa_gateway import (catalog, config, crossborder, fee_table, fx, llm_client, price, project_data,
                             prompt_builder, semantic_flow, triage, ui_page, visit_fee)
else:
    from . import (ui_page, catalog, config, crossborder, fee_table, fx, llm_client, price, project_data,
                   prompt_builder, semantic_flow, triage, visit_fee)

from hfa_gateway import conversation_scope

_sessions = {}
_sessions_lock = threading.Lock()
# Idle sessions expire after 30 minutes; cap at 1000, evict least recently used.
# Triage state and its shared price context are removed together on next access.
_SESSION_TTL = 1800
_SESSION_LIMIT = 1000
_session_seen = {}

# ---------- 上线开关 ----------
API_TOKEN = os.environ.get("HFA_API_TOKEN", "").strip()
try:
    MAX_CONCURRENT = int(os.environ.get("HFA_MAX_CONCURRENT", "0") or 0)
except ValueError:
    MAX_CONCURRENT = 0
_slots = threading.BoundedSemaphore(MAX_CONCURRENT) if MAX_CONCURRENT > 0 else None
_PUBLIC_PATHS = ("/api/health", "/health")


def _get_triage(sid):
    with _sessions_lock:
        now = time.monotonic()
        for key in list(_sessions):
            if now - _session_seen.get(key, 0) > _SESSION_TTL:
                _sessions.pop(key, None)
                _session_seen.pop(key, None)
        if sid not in _sessions and len(_sessions) >= _SESSION_LIMIT:
            oldest = min(_sessions, key=lambda key: _session_seen.get(key, 0))
            _sessions.pop(oldest, None)
            _session_seen.pop(oldest, None)
        _session_seen[sid] = now
        s = _sessions.get(sid)
        if s is None:
            s = triage.TriageSession(session_id=sid)
            _sessions[sid] = s
        return s


class Handler(BaseHTTPRequestHandler):
    server_version = "HFA-Gateway/1.0"
    protocol_version = "HTTP/1.1"

    # ---------- 通用 ----------
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type, Authorization, X-HFA-Token")

    def _auth_bad(self):
        """口令校验：返回 (status, code, message) 表示拒绝，返回 None 表示通过。"""
        if not API_TOKEN:
            return None
        if urlparse(self.path).path in _PUBLIC_PATHS:
            return None
        if (self.headers.get("X-HFA-Token") or "").strip() == API_TOKEN:
            return None
        return (401, "UNAUTHORIZED",
                "缺少或错误的访问口令（请求头 X-HFA-Token），请在客户端配置后重试")

    def _slot_take(self):
        return True if _slots is None else _slots.acquire(blocking=False)

    def _slot_give(self):
        if _slots is not None:
            _slots.release()

    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        # 请求体没被读过的分支（语音占位接口、404、参数校验失败…）必须关掉连接：
        # HTTP/1.1 是长连接，剩下的字节留在 socket 里，下一个复用这条连接的请求会被
        # BaseHTTPRequestHandler 当成「坏请求行」直接回 400，客户端只会看到一条莫名其妙的错。
        # 2026-10-31 实测复现：POST /api/voice/transcribe 之后紧接着 GET /api/fee-table，
        # 同一个连接上就是 400（或 ECONNRESET）。
        unread = (self.headers.get("Content-Length") or "0").strip() not in ("", "0")
        self.send_response(status)
        if unread and not getattr(self, "_body_consumed", False):
            self.close_connection = True
            self.send_header("Connection", "close")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _ok(self, data, status=200):
        self._send_json({"ok": True, "data": data}, status)

    def _err(self, code, message, status=400, detail=""):
        request_id = uuid.uuid4().hex[:12]
        # Record the failure category without copying patient text, model
        # prompts, API credentials or internal review details into access logs.
        self.log_error("request_id=%s code=%s status=%s", request_id, code, status)
        self._send_json({"ok": False, "error": {"code": code, "message": message, "detail": detail,
                                                "request_id": request_id}}, status)

    def _send_html(self, html, status=200):
        body = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            self._body_consumed = True
            return {}
        raw = self.rfile.read(length)
        self._body_consumed = True
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValueError("请求体必须是 UTF-8 编码的 JSON")

    def _drain_body(self):
        """把请求体读掉丢弃，保证这条长连接还能继续用。"""
        length = int(self.headers.get("Content-Length") or 0)
        if length > 0 and not getattr(self, "_body_consumed", False):
            try:
                self.rfile.read(length)
            except Exception:
                pass
        self._body_consumed = True

    def log_message(self, fmt, *args):
        sys.stdout.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))
        sys.stdout.flush()

    def handle_one_request(self):
        # Handler 对象会复用于 HTTP/1.1 长连接，但“体已读”只属于当前请求。
        self._body_consumed = False
        return super().handle_one_request()

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ---------- GET ----------
    def do_GET(self):
        path = urlparse(self.path).path
        bad = self._auth_bad()
        if bad:
            return self._err(bad[1], bad[2], bad[0])
        try:
            if path in ("/", "/index.html", "/ui"):
                return self._send_html(ui_page.HTML)

            if path in ("/api/health", "/health"):
                ok, info = llm_client.health() if config.MODEL_ENABLED else (False, {"message": "本地联调模式未启用模型"})
                if not config.MODEL_ENABLED or config.LLM_PROVIDER == 'openai':
                    # Cloud health already verifies the selected model. Reuse it
                    # instead of making a second identical authenticated request.
                    semantic_ok, semantic_info = ok, dict(info)
                else:
                    semantic_ok, semantic_info = semantic_flow.health()
                return self._ok({
                    "gateway": "ok",
                    "model_service": "ok" if ok else "down",
                    "model_base": config.LLM_BASE_URL,
                    "model_provider": config.LLM_PROVIDER,
                    "model_id": config.LLM_MODEL_ID,
                    "detail": info,
                    "sessions": len(_sessions),
                    "routing_version": catalog.get().referral_rules['version'],
                    "hospital_departments": len(catalog.get().departments),
                    "routing_departments": len(catalog.get().routing_departments),
                    "project_data": project_data.stats(),
                    "semantic_version": semantic_flow.VERSION,
                    "scope_version": conversation_scope.VERSION,
                    "semantic_service": "ok" if semantic_ok else "down",
                    "semantic_detail": semantic_info,
                    "active_flow": "semantic" if config.MODEL_ENABLED else "data_only",
                    "demo_data": config.DEMO_DATA,
                    "required_model_family": config.LLM_MODEL_FAMILY,
                    "model_identity": semantic_info.get("models", []),
                    "ready": ok and semantic_ok,
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                }, 200 if ok and semantic_ok else 503)

            if path == "/api/fee-table":
                table, drugs, issues = fee_table.load_member3()
                q = parse_qs(urlparse(self.path).query)
                kw = (q.get("q") or [""])[0].strip()
                limit = 20
                try:
                    limit = max(1, min(200, int((q.get("limit") or ["20"])[0])))
                except ValueError:
                    pass
                if kw:
                    sample = [it.to_dict() for it in table.items if kw in it.name][:limit]
                else:
                    sample = [it.to_dict() for it in table.items[:limit]]
                return self._ok({
                    "count": len(table.items),
                    "drug_count": len(drugs.items),
                    "items": sample,
                    "returned": len(sample),
                    "query": kw,
                    "issues": issues,
                    "manifest": catalog.get().manifest,
                    "source_note": config.DATA_LABEL + "；金额仅供联调或资料核对，不代表医院结算价。",
                })

            if path in ("/api/fx", "/fx"):
                # 深港跨境：把人民币目录价折成港币看。汇率只在这里出，
                # 前端不自己写死；行情挂了走缓存再走兜底，所以这个接口不会失败。
                q = parse_qs(urlparse(self.path).query)
                force = (q.get("refresh") or ["0"])[0].lower() in ("1", "true", "yes")
                return self._ok(fx.get_rate(force=force))

            if path in ("/api/visit-fee", "/api/visit_fee"):
                # 病人问"看病多少钱"时，目录里没有能代表总价的一条。
                # 这里只列"进门就要先交的那几笔"（挂号费、诊查费），逐条来自目录，不推算、不取平均。
                result = visit_fee.build()
                if config.DEMO_DATA:
                    result["note"] = "虚构金额，仅用于联调界面；不代表医院收费。"
                return self._ok(result)

            if path == "/api/project-data":
                if not config.MODEL_ENABLED:
                    return self._err("MODEL_DISABLED", "本地联调模式未启用模型。", 503)
                q = (parse_qs(urlparse(self.path).query).get('q') or [''])[0].strip()
                if not q: return self._err('EMPTY_TEXT','请提供查询问题。',400)
                sid=(parse_qs(urlparse(self.path).query).get('session_id') or [str(uuid.uuid4())])[0]
                if not self._slot_take():
                    return self._err('BUSY','当前使用人数较多，请稍后再试。',503)
                try:
                    result=conversation_scope.respond(_get_triage(sid),q)
                finally:
                    self._slot_give()
                return self._ok(result)

            if path == "/api/project-data/specialties":
                return self._ok({'specialties': project_data.stats().get('departments', []),
                                 'version': project_data.stats().get('version')})

            if path == "/api/cross-border":
                q = (parse_qs(urlparse(self.path).query).get('q') or [''])[0].strip()
                hit = crossborder.match(q)
                return self._ok({'reply': crossborder.answer(hit), 'hit': crossborder.public_hit(hit)})

            if path == "/api/cross-border/specialties":
                return self._ok({'specialties': crossborder.specialties()})

            if path == "/api/context-budget":
                kb_sample = "（这里放真实检索结果，用于估算注入量）" * 20
                return self._ok({
                    "triage": prompt_builder.context_budget_report(config.PROMPT_TRIAGE, kb_sample),
                    "price": prompt_builder.context_budget_report(config.PROMPT_PRICE, kb_sample),
                    "context_limit": config.LLM_CONTEXT_TOKENS,
                })

            return self._err("NOT_FOUND", "接口不存在：%s" % path, 404)
        except llm_client.LlmError as e:
            return self._err(e.code,'这次未能完成回答，请稍后再试。',503)
        except Exception:
            return self._err('GATEWAY_ERROR','这次未能完成回答，请稍后再试。',500)

    # ---------- POST ----------
    def do_POST(self):
        path = urlparse(self.path).path

        # ---- 语音识别（占位接口，如实说明未接入）----
        # 小程序端已按 multipart 上传 mp3 实现好了调用方，后端这边没有任何 ASR 引擎。
        # 这里必须放在解析 JSON 之前：multipart 不是 JSON，走下面会误报成 400 BAD_JSON。
        # 也不编一句中文冒充识别结果——凭空生成的病历比一句报错危险得多。
        if path in ("/api/voice/transcribe", "/api/voice"):
            bad = self._auth_bad()
            if bad:
                self._drain_body()
                return self._err(bad[1], bad[2], bad[0])
            # 请求体（mp3 二进制）必须读掉：不读的话这条长连接上会残留字节，
            # 下一个复用它的请求会被判成坏请求行，客户端只看到一条 400。
            self._drain_body()
            return self._err(
                "VOICE_UNAVAILABLE",
                "后端尚未接入语音识别，请改用键盘输入文字。"
                "文字输入走的是同一条问诊链路，结果完全一样。",
                501,
            )

        try:
            body = self._read_json()
        except ValueError as e:
            return self._err("BAD_JSON", str(e), 400)

        bad = self._auth_bad()
        if bad:
            return self._err(bad[1], bad[2], bad[0])

        if path in ("/api/triage/chat", "/api/price") and not config.MODEL_ENABLED:
            return self._err("MODEL_DISABLED", "本地联调模式未启用模型。", 503)

        try:
            if path == "/api/triage/chat":
                text = (body.get("text") or "").strip()
                if not text:
                    return self._err("EMPTY_TEXT", "请提供 text 字段（用户说的那句话）", 400)
                sid = body.get("session_id") or str(uuid.uuid4())
                sess = _get_triage(sid)
                if not self._slot_take():
                    return self._err("BUSY", "当前排队的人较多，请稍后再试", 503)
                try:
                    r = conversation_scope.respond(sess,text,force_summary=bool(body.get("force_summary")))
                finally:
                    self._slot_give()
                r["session_id"] = sid
                return self._ok(r)

            if path == "/api/price":
                text = (body.get("text") or "").strip()
                if not text:
                    return self._err("EMPTY_TEXT", "请提供 text 字段（就诊目的或症状）", 400)
                sid = body.get("session_id") or str(uuid.uuid4())
                sess = _get_triage(sid)
                ps = price.PriceSession(context=sess.context)
                if not self._slot_take():
                    return self._err("BUSY", "当前排队的人较多，请稍后再试", 503)
                try:
                    r = conversation_scope.respond(sess,text,endpoint='price',
                        pay_condition=body.get('pay_condition'),force_plan=bool(body.get('force_plan')))
                finally:
                    self._slot_give()
                r["session_id"] = sid
                return self._ok(r)

            return self._err("NOT_FOUND", "接口不存在：%s" % path, 404)

        except llm_client.LlmError as e:
            # 模型侧错误 → 503，message 已是可展示的中文
            return self._err(e.code, e.message, 503, e.detail)
        except ValueError as e:
            return self._err("BAD_REQUEST", str(e), 400)
        except Exception as e:
            return self._err("GATEWAY_ERROR", "网关内部错误：%s" % e, 500, traceback.format_exc(limit=3))


def main():
    print("=" * 60)
    print("HFA 后端 API 网关")
    print("  监听：http://%s:%d" % (config.SERVER_HOST, config.SERVER_PORT))
    print("  模型：%s" % config.LLM_BASE_URL)
    ok, info = llm_client.health() if config.MODEL_ENABLED else (False, {"message": "本地联调模式未启用模型"})
    print("  模型健康检查：%s  %s" % ("OK" if ok else "FAIL", info.get("body") or info.get("message")))
    items, drugs, issues = fee_table.load_member3()
    print("  收费目录：%d 条　药品目录：%d 条"
          % (len(items.items), len(drugs.items)))
    print("  科室：%d 个　专家：%d 位"
          % (len(catalog.get().departments), len(catalog.get().experts)))
    for it in issues[:5]:
        print("    [%s] %s" % (it["level"], it["msg"]))
    print("=" * 60)
    srv = ThreadingHTTPServer((config.SERVER_HOST, config.SERVER_PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[stop] 收到中断，正在退出")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
