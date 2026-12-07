# -*- coding: utf-8 -*-
"""华佗GPT 本地服务客户端：统一处理超时、重试、错误分类与友好提示。

设计要点（对应 API对接说明.md 第 6/7/8 节）：
1. 显式超时（默认 600 秒），绝不裸调。
2. 失败自动重试 1 次（网络类错误才重试，参数类错误不重试）。
3. 错误分类成可直接展示给小程序端的中文提示，避免把 traceback 抛给前端。
"""
import json
from pathlib import Path
import re
import socket
import time
import urllib.error
import urllib.request
from urllib.parse import quote

from . import config


class LlmError(Exception):
    """带 code 与用户友好提示的异常。code 供网关映射 HTTP 状态码。"""

    def __init__(self, code, message, detail=""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def to_dict(self):
        return {"code": self.code, "message": self.message, "detail": self.detail}


# ---------------- 错误分类 ----------------
def _classify(exc):
    """把底层异常翻译成 (code, 用户友好提示, 详情)。"""
    if isinstance(exc, urllib.error.HTTPError):
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:500]
        except Exception:
            pass
        if config.LLM_PROVIDER == 'openai':
            detail = _redact(detail)
            if exc.code == 401:
                return ('MODEL_AUTH_ERROR', 'GPT API 密钥无效或已过期，请检查后端密钥配置。', detail)
            if exc.code == 403:
                return ('MODEL_ACCESS_DENIED', '当前 GPT API 账户无权访问该模型，请检查账户和模型权限。', detail)
            if exc.code == 429:
                return ('MODEL_RATE_LIMIT', 'GPT API 额度不足或请求过于频繁，请检查额度或稍后再试。', detail)
        if exc.code == 404:
            return ("MODEL_ENDPOINT_NOT_FOUND",
                    "模型服务地址不对（404），请确认端口与路径是否为 /v1/chat/completions", detail)
        if exc.code == 400:
            return ("MODEL_BAD_REQUEST",
                    "模型服务拒绝了这次请求（400），通常是上下文超长或参数不合法", detail)
        if exc.code >= 500:
            return ("MODEL_SERVER_ERROR",
                    "模型服务内部出错了（%d），请稍后重试；持续报错请看黑窗口日志" % exc.code, detail)
        return ("MODEL_HTTP_ERROR", "模型服务返回错误（%d）" % exc.code, detail)

    if isinstance(exc, socket.timeout) or isinstance(exc, TimeoutError):
        if config.LLM_PROVIDER == 'openai':
            return ('MODEL_TIMEOUT', '等待 GPT API 响应超时，请检查网络或稍后重试。', '')
        return ("MODEL_TIMEOUT",
                "模型思考太久没有返回结果（已等待 %d 秒）。这台机器是纯 CPU 推理，"
                "建议关掉占内存的软件（Edge 多标签、微信）后再试，或把问题描述得更简短" % config.LLM_TIMEOUT_SEC,
                "")

    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        text = str(reason) if reason is not None else str(exc)
        if config.LLM_PROVIDER == 'openai':
            return ('MODEL_UNREACHABLE', '无法连接 GPT API，请检查后端网络和服务地址。', _redact(text))
        if isinstance(reason, socket.timeout) or "timed out" in text.lower():
            return ("MODEL_TIMEOUT",
                    "连接模型服务超时。请确认黑窗口（llama-server）还开着，且机器内存充足", text)
        return ("MODEL_UNREACHABLE",
                "连不上本地模型服务。请双击「启动华佗GPT.bat」并等 /health 返回 200 后再试", text)

    if isinstance(exc, ConnectionResetError) or "reset" in str(exc).lower():
        if config.LLM_PROVIDER == 'openai':
            return ('MODEL_CONNECTION_RESET', '与 GPT API 的连接被重置，请检查网络或稍后重试。', _redact(str(exc)))
        return ("MODEL_CONNECTION_RESET",
                "与模型服务的连接被重置。常见原因：黑窗口被关闭、或机器内存不足被系统终止", str(exc))

    if isinstance(exc, json.JSONDecodeError):
        return ("MODEL_BAD_JSON",
                "模型服务返回的内容不是合法 JSON，可能是服务异常，请重试", str(exc))

    return ("MODEL_UNKNOWN_ERROR", "调用模型服务时发生未知错误，请重试或联系成员2 查看服务日志", repr(exc))


# ---------------- 健康检查 ----------------
def health(timeout=None):
    """GET /health。返回 (ok: bool, info: dict)。"""
    if config.LLM_PROVIDER == 'openai':
        return model_identity(timeout=timeout or config.LLM_HEALTH_TIMEOUT_SEC)
    timeout = timeout or config.LLM_HEALTH_TIMEOUT_SEC
    url = config.LLM_BASE_URL + config.LLM_HEALTH_PATH
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
            ok = getattr(r, "status", 200) == 200
            return ok, {"status": getattr(r, "status", 200), "body": body}
    except Exception as e:
        code, msg, detail = _classify(e)
        return False, {"status": None, "code": code, "message": msg, "detail": detail}


def model_identity(base_url=None, timeout=5):
    """A healthy HTTP endpoint is insufficient: verify the served weights."""
    if config.LLM_PROVIDER == 'openai':
        info = {'base': config.LLM_BASE_URL, 'models': [], 'required_family': 'openai',
                'provider': 'openai', 'model': config.LLM_MODEL_ID}
        try:
            base = _openai_config(base_url)
            req = urllib.request.Request(base + '/models/' + quote(config.LLM_MODEL_ID, safe=''), headers=_openai_headers())
            with _cloud_open(req, timeout) as response:
                body = json.load(response)
            actual = str(body.get('id') or '')
            if actual != config.LLM_MODEL_ID:
                raise LlmError('MODEL_IDENTITY_MISMATCH', 'GPT API 返回的模型与配置不一致。', actual)
            info.update(models=[actual], status=200, access_verified=True)
            return True, info
        except LlmError as error:
            info.update(code=error.code, message=error.message, detail=_redact(error.detail))
        except Exception as error:
            code, message, detail = _classify(error)
            info.update(code=code, message=message, detail=_redact(detail))
        return False, info
    base = (base_url or config.LLM_BASE_URL).rstrip('/')
    try:
        with urllib.request.urlopen(base + '/v1/models', timeout=timeout) as response:
            body = json.load(response)
        identities = [str(item.get('id') or item.get('name') or '')
                      for item in body.get('data', body.get('models', []))]
        with urllib.request.urlopen(base + '/props', timeout=timeout) as response:
            props = json.load(response)
        expected = Path(config.PROJECT_ROOT) / 'models' / 'HuatuoGPT2-7B-Q4_K.gguf'
        actual = str(props.get('model_path') or '')
        path_matches = bool(actual) and Path(actual).resolve() == expected.resolve()
        ok = path_matches and bool(identities) and all('huatuo' in name.casefold() for name in identities)
        return ok, {'base': base, 'models': identities, 'required_family': 'huatuo',
                    'model_path': actual, 'expected_model_path': str(expected), 'weights_path_matches': path_matches}
    except Exception as error:
        return False, {'base': base, 'models': [], 'required_family': 'huatuo', 'error': type(error).__name__}


def _redact(text):
    value = str(text)
    if config.OPENAI_API_KEY:
        value = value.replace(config.OPENAI_API_KEY, '[REDACTED]')
    return re.sub(r'sk-[A-Za-z0-9_-]+', '[REDACTED]', value)


class _NoCloudRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise LlmError('MODEL_REDIRECT_REJECTED', 'GPT API 地址发生重定向，请检查配置的最终服务地址。')


def _cloud_open(request, timeout):
    # Keep system proxy settings, but never forward the credential to a redirect.
    return urllib.request.build_opener(_NoCloudRedirect()).open(request, timeout=timeout)


def _openai_config(base_url=None):
    if not config.LLM_MODEL_ID:
        raise LlmError('MODEL_CONFIG_ERROR', '请在 model-config.json 的 openai.model 填写可用的 GPT 模型名称。')
    if not config.OPENAI_API_KEY:
        raise LlmError('MODEL_CONFIG_ERROR', '未设置后端环境变量 %s，请先配置 GPT API 密钥。' % config.OPENAI_API_KEY_ENV)
    base = (base_url or config.LLM_BASE_URL).rstrip('/')
    if base != config.LLM_BASE_URL:
        raise LlmError('MODEL_CONFIG_ERROR', 'GPT 请求地址与选中配置不同，已拒绝发送 API 密钥。')
    return base


def _openai_headers():
    return {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + config.OPENAI_API_KEY}


def _grammar_choices(grammar):
    """Recognize only the flat literal alternatives used by decision calls."""
    if not grammar or '\n' in grammar or not grammar.startswith('root ::= '):
        return None
    rest = grammar[len('root ::= '):].strip()
    choices = []
    decoder = json.JSONDecoder()
    try:
        while rest:
            value, end = decoder.raw_decode(rest)
            if not isinstance(value, str):
                return None
            choices.append(value)
            rest = rest[end:].strip()
            if not rest:
                return choices
            if not rest.startswith('|'):
                return None
            rest = rest[1:].strip()
    except ValueError:
        return None
    return None


def _openai_chat(messages, max_tokens, max_retries, timeout, extra_body=None, base_url=None):
    base = _openai_config(base_url)
    messages = [dict(message) for message in messages]
    extra = dict(extra_body or {})
    grammar = extra.get('grammar', '')
    choices = _grammar_choices(grammar)
    json_object = bool(extra.get('_json_object') or (grammar and not choices))
    # Grammar and sampling extensions belong to llama.cpp. Express the same
    # response shape in the prompt and validate it after the cloud response.
    if choices:
        messages.insert(0, {'role': 'system', 'content': '只输出以下一个完整标签，不加引号、标点或解释：' + '、'.join(choices)})
    elif json_object:
        messages.insert(0, {'role': 'system', 'content': '只输出一个完整 JSON 对象，遵守任务要求的字段与类型，不加说明或代码围栏。'})
    payload = {'model': config.LLM_MODEL_ID, 'messages': messages, 'store': False,
               'max_completion_tokens': max(int(max_tokens), config.OPENAI_MAX_COMPLETION_TOKENS)}
    if config.OPENAI_REASONING_EFFORT:
        payload['reasoning_effort'] = config.OPENAI_REASONING_EFFORT
    if json_object:
        payload['response_format'] = {'type': 'json_object'}
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    for attempt in range(max_retries + 1):
        started = time.monotonic()
        try:
            req = urllib.request.Request(base + config.LLM_CHAT_PATH, data=data, headers=_openai_headers())
            with _cloud_open(req, timeout) as response:
                body = json.load(response)
            actual = str(body.get('model') or '')
            # A dated snapshot is a valid resolution of an explicitly configured alias.
            if actual != config.LLM_MODEL_ID and not re.fullmatch(re.escape(config.LLM_MODEL_ID) + r'-\d{4}-\d{2}-\d{2}', actual):
                raise LlmError('MODEL_IDENTITY_MISMATCH', 'GPT API 返回的模型与选中配置不一致。', _redact(actual))
            result = body['choices'][0]
            message = result['message']
            if message.get('refusal'):
                raise LlmError('MODEL_REFUSAL', 'GPT 未能完成这次请求，请调整描述后重试。')
            if result.get('finish_reason') != 'stop':
                raise LlmError('MODEL_INCOMPLETE', 'GPT 未返回完整答复，请增大输出预算或重新提问。', str(result.get('finish_reason')))
            content = message.get('content')
            if not isinstance(content, str) or not content.strip():
                raise LlmError('MODEL_EMPTY_RESPONSE', 'GPT 没有返回可用的文本，请重试或检查模型配置。')
            if choices and content.strip() not in choices:
                raise LlmError('MODEL_INVALID_CHOICE', 'GPT 未返回允许的分类标签，请重试。')
            if json_object:
                if not isinstance(json.loads(content), dict):
                    raise LlmError('MODEL_BAD_JSON', 'GPT 未返回要求的 JSON 对象，请重试。')
            return content, {'elapsed_sec': round(time.monotonic() - started, 2),
                'attempts': attempt + 1, 'usage': body.get('usage', {}), 'model': actual,
                'provider': 'openai', 'transport': 'openai_chat'}
        except LlmError:
            raise
        except (KeyError, IndexError, TypeError):
            raise LlmError('MODEL_BAD_RESPONSE', 'GPT API 返回格式不符合约定，请检查服务地址。')
        except Exception as error:
            code, message, detail = _classify(error)
            retryable = code in ('MODEL_TIMEOUT', 'MODEL_UNREACHABLE', 'MODEL_SERVER_ERROR', 'MODEL_CONNECTION_RESET')
            if attempt >= max_retries or not retryable:
                raise LlmError(code, message, _redact(detail))
            time.sleep(config.LLM_RETRY_BACKOFF_SEC)


def _huatuo_messages(messages):
    """Huatuo's native <问>/<答> template omits system-role messages."""
    instructions = '\n\n'.join(str(m.get('content', '')) for m in messages if m.get('role') == 'system')
    visible = [dict(m) for m in messages if m.get('role') != 'system']
    if instructions:
        for message in visible:
            if message.get('role') == 'user':
                message['content'] = instructions + '\n\n当前任务输入：\n' + str(message.get('content', ''))
                break
        else:
            visible.insert(0, {'role': 'user', 'content': instructions})
    return visible


# ---------------- 主调用 ----------------
def chat(messages, max_tokens=400, temperature=None, max_retries=None, timeout=None,
         extra_body=None, base_url=None):
    """调用 /v1/chat/completions，返回 (content, meta)。

    meta 含 elapsed/tokens/attempts，便于记录响应时间（成员3 的测试要这个数据）。

    extra_body：额外并入请求体的字段，目前用于 `grammar`（llama.cpp 原生 GBNF 文法）。
    **注意不要用 OpenAI 的 response_format**——实测在这个中文模型上会 400
    （Unexpected empty grammar stack），详见 out/probe-response-format.md。
    """
    temperature = config.LLM_TEMPERATURE if temperature is None else temperature
    max_retries = config.LLM_MAX_RETRIES if max_retries is None else max_retries
    timeout = timeout or config.LLM_TIMEOUT_SEC

    if config.LLM_PROVIDER == 'openai':
        return _openai_chat(messages, max_tokens, max_retries, timeout, extra_body, base_url)

    # All clinical, semantic, review and discussion calls use Huatuo only.
    identity_ok, identity = model_identity(base_url)
    if not identity_ok:
        raise LlmError('MODEL_IDENTITY_MISMATCH', '本项目只允许使用原华佗GPT权重。', json.dumps(identity, ensure_ascii=False))
    messages = _huatuo_messages(messages)
    payload = {
        "model": config.LLM_MODEL_ID,
        "messages": messages,
        "temperature": temperature,
        "top_k": config.LLM_TOP_K,
        "top_p": config.LLM_TOP_P,
        # llama-server 支持 repeat_penalty；部分版本叫 repeat_penalty，写进去不生效也不报错
        "repeat_penalty": config.LLM_REPEAT_PENALTY,
        "max_tokens": max_tokens,
    }
    if extra_body:
        payload.update(extra_body)
    # Huatuo was trained with explicit <问>/<答> turns. llama-server's chat
    # template adds an end-of-turn after a JSON prefill, which made multi-line
    # grammars repeat empty schema values or reject reports without a reason.
    # Use the proven native prompt for every constrained task, not just labels.
    native_choice = bool(extra_body and extra_body.get('grammar'))
    if native_choice:
        prompt = ''.join(('<问>：' if message.get('role') == 'user' else '<答>：')
                         + str(message.get('content', '')) + '\n' for message in messages) + '<答>：'
        payload.pop('messages', None)
        payload.pop('model', None)
        payload.update(prompt=prompt, n_predict=payload.pop('max_tokens'), cache_prompt=True,
                       stop=['<问>：', '<问>:'])
    url = (base_url or config.LLM_BASE_URL) + ('/completion' if native_choice else config.LLM_CHAT_PATH)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    last_err = None
    attempts = 0
    for i in range(max_retries + 1):
        attempts = i + 1
        t0 = time.time()
        try:
            req = urllib.request.Request(
                url, data=data, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                resp = json.load(r)
            elapsed = time.time() - t0
            actual_model = str(resp.get("model") or (config.LLM_MODEL_ID if native_choice else ""))
            if 'huatuo' not in actual_model.casefold():
                raise LlmError('MODEL_IDENTITY_MISMATCH', '本项目只允许使用华佗GPT，当前模型不符。', actual_model)
            content = resp.get('content', '') if native_choice else resp['choices'][0]['message']['content']
            usage = {'prompt_tokens': resp.get('tokens_evaluated',0), 'completion_tokens': resp.get('tokens_predicted',0)} if native_choice else resp.get('usage', {})
            return content, {
                "elapsed_sec": round(elapsed, 2),
                "attempts": attempts,
                "usage": usage,
                "model": actual_model,
                "transport": "huatuo_native_choice" if native_choice else "huatuo_chat",
                "finish_reason": resp.get('stop_type') if native_choice else resp['choices'][0].get('finish_reason'),
            }
        except LlmError:
            raise
        except Exception as e:
            last_err = e
            code, msg, detail = _classify(e)
            # 参数/地址类错误重试没有意义，直接抛
            if code in ("MODEL_BAD_REQUEST", "MODEL_ENDPOINT_NOT_FOUND"):
                raise LlmError(code, msg, detail)
            if i < max_retries:
                time.sleep(config.LLM_RETRY_BACKOFF_SEC)

    code, msg, detail = _classify(last_err)
    raise LlmError(code, msg, detail)


def chat_with_system(system_prompt, user_text, max_tokens=400, history=None, extra_body=None,
                     assistant_prefix=None, temperature=None, timeout=None, max_retries=None):
    """便捷封装：system + 历史轮次 + 当前用户输入。

    assistant_prefix：在用户话后面再垫一条「助手已开口」的消息（实测传 "{" 即可）。
    **这是本仓库里最有效的格式约束手段**——它既不是 OpenAI 的 response_format
    （在本模型上必 400），也不是 GBNF grammar（实测吐空白），而是在对话层面
    告诉模型「你已经开始写 JSON 了」，于是它就顺着写下去。
    实测：结构化成功率 0/10 → 10/10，耗时反而更短（见 out/probe-prefill.txt）。
    """
    if config.LLM_PROVIDER == 'openai':
        messages = [{'role': 'system', 'content': system_prompt}]
        messages.extend({'role': h['role'], 'content': h['content']} for h in (history or []))
        messages.append({'role': 'user', 'content': user_text})
        extra = dict(extra_body or {})
        if assistant_prefix and assistant_prefix.lstrip().startswith('{'):
            extra['_json_object'] = True
        return chat(messages, max_tokens=max_tokens, extra_body=extra,
                    temperature=temperature, timeout=timeout, max_retries=max_retries)
    # HuatuoGPT2's deployed template accepts user/assistant only; system
    # messages are silently omitted by llama-server. Carry the task contract
    # in an explicit user turn so constraints are present in the actual prompt.
    messages = []
    for h in (history or []):
        messages.append({"role": h["role"], "content": h["content"]})
    messages.append({"role": "user", "content": system_prompt + "\n\n当前任务输入：\n" + user_text})
    if assistant_prefix:
        messages.append({"role": "assistant", "content": assistant_prefix})
    return chat(messages, max_tokens=max_tokens, extra_body=extra_body,
                temperature=temperature, timeout=timeout, max_retries=max_retries)
