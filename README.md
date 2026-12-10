# 静态演示站

这个目录是 `tools/make_static_site.py` 生成的一次性快照，没有任何后端。

本地预览：`python -m http.server 5100`，然后打开 http://127.0.0.1:5100/

部署：把本目录整个上传到任意静态托管（GitHub Pages / Netlify / 对象存储）即可，子路径部署也能用。

数据来自某一次真实采集的快照，不会更新；要新数据请重新生成。
