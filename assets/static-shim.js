(function () {
  // 静态站没有后端：把 /api/xxx 的请求翻译成同目录下的快照文件。
  // 映射由 demo-map.js 提供（生成时写入），这里只负责查表 + 拼相对地址。
  var base = document.baseURI;
  var map = window.__API_MAP__ || {};
  var realFetch = window.fetch ? window.fetch.bind(window) : null;

  function resolve(path) {
    var clean = String(path || '').split('?')[0].split('#')[0];
    var file = map[clean];
    if (!file) return null;
    return new URL('api/' + file, base).toString();
  }

  window.fetch = function (input, init) {
    var url = typeof input === 'string' ? input : (input && input.url) || '';
    var mapped = resolve(url);
    if (mapped) return realFetch(mapped, init);
    if (String(url).indexOf('/api/') === 0) {
      // 快照里没有的接口（比如写操作的 POST）：返回一个如实说明的假响应，
      // 而不是让页面弹一个看不懂的网络错误。
      return Promise.resolve(new Response(
        JSON.stringify({ ok: false, demo: true, error: '静态演示站不支持写操作' }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      ));
    }
    return realFetch(input, init);
  };
})();
