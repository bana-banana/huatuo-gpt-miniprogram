"""Loopback-only web and API server. Start with python -m hfa_gateway.server."""
import json
import os
import secrets
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hfa_gateway import (config, conversation_scope, crossborder, fee_table, fx,
                         llm_client, privacy, project_data, triage, visit_fee)

WEB = Path(__file__).resolve().parents[2] / 'web'
STATIC = {
    'index.html': 'text/html; charset=utf-8', 'styles.css': 'text/css; charset=utf-8',
    'icon.svg': 'image/svg+xml', 'manifest.webmanifest': 'application/manifest+json',
    **{name + '.js': 'text/javascript; charset=utf-8'
       for name in ('runtime-config', 'services', 'record-views', 'privacy', 'app')},
}
API_TOKEN = os.getenv('HFA_API_TOKEN', '').strip()
_slots = threading.BoundedSemaphore(2)
_status_lock = threading.Lock()
_status = None


def health(*, force=False):
    global _status
    with _status_lock:
        if (force or not _status or time.monotonic() - _status[0] >= 60
                or _status[1]['model_provider'] != config.MODEL.provider
                or _status[1]['model_id'] != config.MODEL.id):
            ready, info = llm_client.model_identity()
            _status = time.monotonic(), {
                'gateway': 'ok', 'ready': ready, 'model_provider': config.MODEL.provider,
                'model_id': config.MODEL.id, 'code': info.get('code', ''),
                'message': info.get('message', ''), 'demo_data': config.DEMO_DATA,
                'privacy_version': privacy.VERSION, 'idle_seconds': privacy.TTL,
            }
        return dict(_status[1])


def public_answer(result):
    # A model's intermediate decisions, patient ledger, and internal sources
    # must never be returned even if a future pipeline adds new fields.
    if result.get('semantic_review', {}).get('approved') is not True:
        raise llm_client.LlmError('REVIEW_FAILED', '核验未完成。')
    data = {'phase': result['phase'], 'reply': result['reply']}
    if data['phase'] == 'summary':
        report = result['json']
        data['json'] = {key: report[key] for key in
                        ('病情摘要', '就诊紧急度', '建议科室', '风险提示', '就诊提示')}
    return data


def local_price(text):
    # This feature never needs the patient's chat history, insurance, or remote models.
    fees, drugs, _ = fee_table.load_member3()
    result = fee_table.aggregate([{'项目名称': text}], fees, drugs)
    if not result['合计']['覆盖项目数']:
        return {'phase': 'ask', 'reply': '本地目录暂无该项目价格，请向医院核实。'}
    fields = ('本地项目名称', '小计下限', '小计上限', '数量', '状态', '单位')
    rows = [{k: row.get(k) for k in fields} for row in result['明细']]
    return {'phase': 'plan', 'bill': {'明细': rows, '合计': result['合计']}}


class Gateway(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR may silently steal a running preview's port.
    allow_reuse_address = False
    allow_reuse_port = False

    def server_bind(self):
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def service_actions(self):
        privacy.sweep()

    def handle_error(self, request, client_address):
        # Socket exceptions may embed remote input. Do not emit tracebacks.
        pass


class Handler(BaseHTTPRequestHandler):
    server_version = 'HFA'
    sys_version = ''
    timeout = 12

    def log_message(self, *args):
        pass  # Base handler logs query strings and addresses by default.

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store, private')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Permissions-Policy', 'microphone=(), camera=(), geolocation=(self)')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; script-src 'self'; connect-src 'self'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                         "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        super().end_headers()

    def _allowed(self, post=False):
        port = self.server.server_port
        host = self.headers.get('Host')
        if host not in (f'127.0.0.1:{port}', f'localhost:{port}'):
            return False
        origin = self.headers.get('Origin')
        if (post or origin is not None) and origin != 'http://' + host:
            return False
        if API_TOKEN and self.path.startswith('/api/') and self.path != '/api/health':
            return secrets.compare_digest(self.headers.get('X-HFA-Token', '').encode(), API_TOKEN.encode())
        return True

    def _send(self, data, status=200, mime='application/json; charset=utf-8'):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _ok(self, data, status=200):
        self._send({'ok': True, 'data': data}, status)

    def _err(self, status, code, message=None):
        if message is None:
            message = {
                'BUSY': '本机正在处理其他请求，请稍后重试。',
                'GATEWAY_ERROR': '本机服务处理出错，请稍后重试。',
                'NOT_FOUND': '未找到该服务，请从本机启动入口重新打开页面。',
                'LOCAL_ONLY': '请从本机深港医助页面操作。',
            }.get(code, '请求格式不正确，请刷新本机页面后重试。')
        self._send({'ok': False, 'error': {'code': code, 'message': message}}, status)

    def send_error(self, code, message=None, explain=None):
        self._err(code, 'HTTP_ERROR', '不支持此请求。')

    def do_GET(self):
        if not self._allowed():
            return self._err(403, 'LOCAL_ONLY')
        if '?' in self.path:
            return self._err(400, 'NO_QUERY', '请勿将信息放入网址。')
        try:
            name = 'index.html' if self.path in ('/', '/ui') else self.path[1:]
            if name in STATIC:
                return self._send((WEB / name).read_bytes(), mime=STATIC[name])
            if self.path in ('/api/health', '/health'):
                data = health()
                return self._ok(data, 200 if data['ready'] else 503)
            if self.path == '/api/fee-table':
                table, _, _ = fee_table.load_member3()
                return self._ok({'count': len(table.items), 'items': [i.to_dict() for i in table.items[:20]],
                                 'source_note': config.DATA_LABEL})
            if self.path in ('/api/fx', '/fx'):
                return self._ok(fx.get_rate())
            if self.path in ('/api/visit-fee', '/api/visit_fee'):
                data = visit_fee.build()
                if config.DEMO_DATA:
                    data['note'] = '虚构联调示例，不代表实际收费。'
                return self._ok(data)
            if self.path == '/api/project-data/specialties':
                return self._ok({'specialties': project_data.stats().get('departments', [])})
            if self.path == '/api/cross-border/specialties':
                return self._ok({'specialties': crossborder.specialties()})
            self._err(404, 'NOT_FOUND')
        except Exception:
            self._err(500, 'GATEWAY_ERROR')

    def do_POST(self):
        if not self._allowed(post=True):
            return self._err(403, 'LOCAL_ONLY', '请从本机深港医助页面操作。')
        if self.path not in ('/api/consent', '/api/revoke', '/api/triage/chat', '/api/price',
                             '/api/cross-border', '/api/project-data'):
            return self._err(404, 'NOT_FOUND')
        if self.headers.get_content_type() != 'application/json':
            return self._err(415, 'JSON_ONLY')
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 4096 or self.headers.get('Transfer-Encoding'):
                return self._err(413, 'INVALID_SIZE')
            body = json.loads(self.rfile.read(size).decode('utf-8'))
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self._err(400, 'BAD_JSON')
        token = self.headers.get('X-Consultation', '')
        try:
            if self.path == '/api/revoke':
                privacy.revoke(token)
                return self._ok({'revoked': True})
            if self.path == '/api/consent':
                if (set(body) != {'version', 'health', 'provider', 'transfer'}
                        or body['version'] != privacy.VERSION or body['health'] is not True
                        or body['transfer'] is not True or body['provider'] != config.MODEL.provider):
                    return self._err(403, 'CONSENT_REQUIRED', f'请刷新页面，分别确认健康信息处理和向 {config.MODEL.label} 传输。')
                status = health()
                if not status['ready']:
                    return self._err(503, status['code'], status['message'])
                token = privacy.grant(body['provider'])
                if not token:
                    return self._err(503, 'BUSY')
                return self._ok({'token': token, 'idle_seconds': privacy.TTL})

            # No client-generated session ID and no arbitrary API parameters.
            privacy.lookup(token)
            if set(body) != {'text'} or not isinstance(body['text'], str):
                return self._err(400, 'BAD_FIELDS')
            text = body['text'].strip()
            if not 0 < len(text) <= 500 or any(0xd800 <= ord(c) <= 0xdfff for c in text):
                return self._err(400, 'BAD_TEXT', '请输入 1 至 500 个字。')
            if privacy.identifiable(text):
                return self._err(422, 'IDENTIFIER', '请移除姓名、号码、住址或其他身份信息，再发送。')
            if not _slots.acquire(blocking=False):
                return self._err(503, 'BUSY')
            try:
                with privacy.processing(token) as entry:
                    if self.path == '/api/price':
                        result = local_price(text)
                    elif self.path == '/api/cross-border':
                        result = {'reply': crossborder.answer(crossborder.match(text))}
                    else:
                        if entry.session is None:
                            entry.session = triage.TriageSession()
                        answer = conversation_scope.respond(entry.session, text)
                        result = public_answer(answer)
                self._ok(result)
            finally:
                _slots.release()
        except privacy.ConsentExpired:
            self._err(403, 'CONSENT_EXPIRED', '本次授权已结束，请重新确认。')
        except BlockingIOError:
            self._err(409, 'BUSY', '上一条消息仍在处理中。')
        except TimeoutError:
            self._err(504, 'MODEL_TIMEOUT', llm_client.public_error('MODEL_TIMEOUT'))
        except llm_client.LlmError as exc:
            self._err(503, exc.code, llm_client.public_error(exc.code))
        except Exception:
            self._err(500, 'GATEWAY_ERROR')


def main():
    with Gateway((config.SERVER_HOST, config.SERVER_PORT), Handler) as server:
        print(f'深港医助 · http://127.0.0.1:{server.server_port}/ · {config.MODEL.id}')
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
