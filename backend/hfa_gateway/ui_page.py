# -*- coding: utf-8 -*-
"""网关自带的一个极简对话页（GET / 直接打开），支持**多轮追问**。

为什么要它：llama-server 自带的网页（8080）直连模型，没有高危规则、没有 JSON 兜底、
没有科室筛选；而这个页面走网关（8090），看到的就是最终产品形态。

多轮怎么工作（与后端约定一致）：
    · 同一个 session_id 连续发话，网关会累积对话历史与已收集的信息；
    · 第 1 轮通常只追问（phase=ask），第 2 轮起信息足够就出五字段小结（phase=summary）；
    · 命中考题级高危信号时**跳过追问直接出小结**（例如胸闷、咳血、孕期出血）；
    · 想立刻出小结就勾「直接出小结」，等价于 force_summary=true。

零依赖单文件 HTML：不引 CDN、不要构建，打开就能用。
"""

HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>HFA 跨境问诊 · 测试台</title>
<style>
  :root { --ink:#1f2329; --sub:#646a73; --line:#e5e6eb; --bg:#f2f4f7;
          --blue:#1f4fd7; --red:#c0392b; --amber:#b26a00; --grey:#7a7f87; }
  * { box-sizing: border-box; }
  html, body { height:100%; }
  body { margin:0; background:var(--bg); color:var(--ink); display:flex;
         flex-direction:column; font-family:"Microsoft YaHei","PingFang SC",system-ui,sans-serif; }
  header { background:#fff; border-bottom:1px solid var(--line); padding:14px 20px;
           display:flex; align-items:center; gap:14px; }
  header h1 { font-size:16px; margin:0; }
  header .tip { color:var(--sub); font-size:12px; }
  header .grow { flex:1; }
  header button { background:#fff; color:var(--blue); border:1px solid var(--blue);
                  border-radius:6px; padding:6px 12px; font-size:13px; cursor:pointer; }
  #thread { flex:1; overflow-y:auto; padding:20px; }
  .wrap { max-width:820px; margin:0 auto; }
  .msg { margin-bottom:16px; display:flex; flex-direction:column; }
  .msg.user { align-items:flex-end; }
  .who { font-size:11px; color:var(--sub); margin-bottom:4px; letter-spacing:.5px; }
  .bubble { max-width:88%; padding:12px 14px; border-radius:10px; font-size:15px;
            line-height:1.7; white-space:pre-wrap; word-break:break-word; }
  .user .bubble { background:var(--blue); color:#fff; }
  .bot .bubble { background:#fff; border:1px solid var(--line); }
  .banner { border-radius:8px; padding:10px 12px; font-size:14px; font-weight:600;
            margin-bottom:10px; }
  .banner.high { background:#fdecea; color:var(--red); border:1px solid #f5c6c1; }
  .banner.mid  { background:#fff4e5; color:var(--amber); border:1px solid #ffd8a8; }
  .banner.low  { background:#eef2f6; color:var(--grey); border:1px solid #dde2e8; }
  .field { border-top:1px solid var(--line); padding:9px 0; }
  .field:first-of-type { border-top:0; }
  .k { font-size:11px; color:var(--sub); margin-bottom:4px; }
  .tags { display:flex; gap:6px; flex-wrap:wrap; }
  .tag { background:#eef3ff; color:var(--blue); border-radius:6px; padding:3px 9px; font-size:13px; }
  details { margin-top:8px; }
  summary { color:var(--sub); font-size:12px; cursor:pointer; }
  pre { background:#f5f6f8; border:1px solid var(--line); border-radius:8px;
        padding:10px; font-size:11px; overflow:auto; max-height:260px; }
  .meta { font-size:11px; color:#9aa0a8; margin-top:6px; }
  footer { background:#fff; border-top:1px solid var(--line); padding:12px 20px; }
  .bar { max-width:820px; margin:0 auto; display:flex; gap:10px; align-items:flex-end; }
  textarea { flex:1; min-height:52px; max-height:150px; resize:vertical; padding:12px;
             border:1px solid var(--line); border-radius:8px; font-size:15px;
             font-family:inherit; line-height:1.5; }
  textarea:focus { outline:none; border-color:var(--blue); }
  .col { display:flex; flex-direction:column; gap:6px; align-items:stretch; }
  button.send { background:var(--blue); color:#fff; border:0; border-radius:8px;
                padding:11px 22px; font-size:15px; cursor:pointer; white-space:nowrap; }
  button.send:disabled { background:#a8b4d8; cursor:default; }
  label.chk { font-size:12px; color:var(--sub); cursor:pointer; user-select:none; white-space:nowrap; }
  #status { font-size:12px; color:var(--sub); text-align:right; }
</style>
</head>
<body>
<header>
  <h1>HFA 跨境问诊 · 测试台</h1>
  <span class="tip">支持初诊、专家专长、费用与等待比较、预约和来源查询</span>
  <span class="grow"></span>
  <button id="reset">新对话</button>
</header>

<div id="thread"><div class="wrap" id="list"></div></div>

<footer>
  <div class="bar">
    <textarea id="text" placeholder="输入病人说的话，回车发送（Shift+Enter 换行）。例如：我阿婆七十三歲，尋晚話胸口悶、抖唔到氣…"></textarea>
    <div class="col">
      <button class="send" id="send">发送</button>
      <label class="chk"><input type="checkbox" id="force"> 直接出小结</label>
    </div>
  </div>
  <div class="bar"><span id="status"></span></div>
</footer>

<script>
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var sid = 'ui-' + Date.now();
  var round = 0;

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
  function setStatus(t) { $('status').textContent = t || ''; }

  function scrollDown() {
    var t = $('thread');
    t.scrollTop = t.scrollHeight;
  }

  function addUser(text) {
    var d = document.createElement('div');
    d.className = 'msg user';
    d.innerHTML = '<div class="who">病人</div><div class="bubble">' + esc(text) + '</div>';
    $('list').appendChild(d);
    scrollDown();
  }

  function addBot(html, meta) {
    var d = document.createElement('div');
    d.className = 'msg bot';
    d.innerHTML = '<div class="who">系统</div><div class="bubble">' + html + '</div>' +
                  (meta ? '<div class="meta">' + esc(meta) + '</div>' : '');
    $('list').appendChild(d);
    scrollDown();
    return d;
  }

  function bannerOf(d) {
    var urg = (d.json && d.json['就诊紧急度']) || '';
    if (urg.indexOf('立即') >= 0 || urg.indexOf('120') >= 0) {
      return '<div class="banner high">※ ' + esc(d.risk_rule || '命中高危信号') +
             '　→　' + esc(urg) + '</div>';
    }
    if (urg.indexOf('尽快') >= 0) {
      return '<div class="banner mid">【请注意】' + esc(d.risk_rule || '需尽快就医') +
             '　→　' + esc(urg) + '</div>';
    }
    if (urg) {
      return '<div class="banner low">【提示】' + esc(urg) + '</div>';
    }
    return '';
  }

  function renderSummary(d) {
    var j = d.json || {};
    var depts = (j['建议科室'] || []).map(function (x) {
      return '<span class="tag">' + esc(x) + '</span>';
    }).join(' ');
    var tips = (j['就诊提示'] || []).map(function (x, i) {
      return (i + 1) + ' ' + esc(x);
    }).join('<br>');
    return bannerOf(d) +
      '<div class="field"><div class="k">病情摘要</div><div>' + esc(j['病情摘要'] || '') + '</div></div>' +
      '<div class="field"><div class="k">风险提示</div><div>' + esc(j['风险提示'] || '') + '</div></div>' +
      '<div class="field"><div class="k">建议科室</div><div class="tags">' + depts + '</div></div>' +
      '<div class="field"><div class="k">就诊紧急度</div><div>' + esc(j['就诊紧急度'] || '') + '</div></div>' +
      '<div class="field"><div class="k">就诊提示</div><div>' + tips + '</div></div>';
  }

  function renderProject(d) {
    var sources = (d.project_data && d.project_data.sources) || [];
    var cards = sources.map(function (source) {
      var f = source.fields || {};
      var title = Object.keys(f).map(function (key) { return f[key]; }).filter(Boolean).join(' · ');
      var links = (source.hyperlinks || []).map(function (link) { return typeof link === 'string' ? link : link.url; });
      var embedded = title.match(/https?:\/\/[^\s<>]+/g) || [];
      links = links.concat(embedded).filter(function (url, i, all) {
        return /^https?:\/\//i.test(url || '') && all.indexOf(url) === i;
      });
      return '<div class="field"><div>' + esc(title) + '</div><div class="meta">' +
        esc((source.source_file || '') + ' · ' + (source.source_sheet || '') + ' · 第' + source.source_row + '行') +
        '</div>' + links.map(function (url) {
          return '<div><a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(url) + '</a></div>';
        }).join('') + '</div>';
    }).join('');
    return esc(d.reply || '') + (cards ? '<details><summary>展开资料来源（' + sources.length + '）</summary>' + cards + '</details>' : '');
  }

  function send() {
    var ta = $('text');
    var text = (ta.value || '').trim();
    if (!text) { setStatus('先说一句话'); return; }
    var btn = $('send');
    btn.disabled = true;
    ta.value = '';
    addUser(text);
    var t0 = Date.now();
    var timer = setInterval(function () {
      setStatus('正在整理… 已等 ' + Math.round((Date.now() - t0) / 1000) + ' 秒');
    }, 1000);
    setStatus('正在整理… 已等 0 秒');

    fetch('/api/triage/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sid, text: text, force_summary: $('force').checked })
    }).then(function (r) { return r.json(); }).then(function (data) {
      clearInterval(timer);
      btn.disabled = false;
      round += 1;
      if (!data.ok) {
        setStatus('出错');
        addBot('<b>请求失败：</b>' + esc((data.error && data.error.message) || '未知错误'));
        return;
      }
      var d = data.data || {};
      var sec = ((Date.now() - t0) / 1000).toFixed(1);
      var who = (d.phase === 'summary')
        ? '第 ' + round + ' 轮 · 小结 · ' + sec + ' 秒 · ' + (d.strategy || '')
        : '第 ' + round + ' 轮 · ' + (d.project_data ? '资料查询' : '追问') + ' · ' + sec + ' 秒';
      if (d.project_data) {
        addBot(renderProject(d), who);
      } else if (d.phase === 'summary' && d.json) {
        addBot(renderSummary(d) +
               '<details><summary>原始返回</summary><pre>' +
               esc(JSON.stringify(data, null, 2)) + '</pre></details>', who);
      } else {
        addBot(esc(d.reply || '(空回复)'), who);
      }
      setStatus('完成，用时 ' + sec + ' 秒');
    }).catch(function (e) {
      clearInterval(timer);
      btn.disabled = false;
      setStatus('连不上网关');
      addBot('<b>连不上网关。</b>请双击「启动后端网关.bat」确认 8090 在跑。<br>' + esc(e));
    });
  }

  $('send').onclick = send;
  $('text').addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
  });
  $('reset').onclick = function () {
    sid = 'ui-' + Date.now();
    round = 0;
    $('list').innerHTML = '';
    setStatus('已开始新对话');
  };

  addBot('你好，我是本机的问诊测试台。<br>' +
         '可以查询各科专家擅长、医院费用和等待时间、预约方法及资料来源。<br>' +
         '直接把病人说的话打进来就行——一次只问一句也可以，我会追问。<br>' +
         '<span style="color:#9aa0a8;font-size:13px">' +
         '提示：胸闷、咳血、孕期出血这类高危信号命中时会跳过追问、直接给结论。</span>');
})();
</script>
</body>
</html>
"""
