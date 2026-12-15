# 深港医助网页版

**2026-12-15 导入** · 来源：`深港医助网页版.zip`。本目录保存压缩包中的 8 个原始文件，另附本说明。原微信小程序位于 [`../miniprogram/`](../miniprogram/)，两个前端的 `app.js` 和配置文件不能混用。

## 本地预览

在仓库根目录运行：

```sh
python -m http.server 8000 --bind 127.0.0.1 --directory web
```

在浏览器打开 [http://127.0.0.1:8000/](http://127.0.0.1:8000/)。入口是 [index.html](index.html)，无需安装前端依赖。按 `Ctrl+C` 停止服务。

网页版的 [runtime-config.js](runtime-config.js) 默认使用 `mock` 模式，可用演示数据预览，无需启动网关或模型。切换到 `api` 模式前，请先核对网关地址和接口路径。请勿把真实令牌写入公开的网页文件。

## 核对来源

原压缩包 SHA-256：`9bc215b0c7b20e6aa485c09ac15d464fd11a9a2fe60d023b40f904c18d3219f7`
