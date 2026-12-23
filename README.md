# xhslink

把小红书分享链接变成不含分享者信息的链接，并在Telegram里通过Instant View显示完整笔记。基于[fxrednote](https://github.com/seriaati/fxrednote)。

## 使用

把分享链接发给bot，它会回复`https://你的域名/{笔记ID}`。也可以在任意聊天中输入`@bot用户名 链接`，直接发出转换后的链接。

| 发给bot的内容 | 结果 |
|---|---|
| `xhslink.com`、`xhslink.cn`或`r.rednote.com`短链接，可以带整段分享文案 | 返回新链接 |
| 带`xsec_token`的`xiaohongshu.com`或`rednote.com`笔记链接 | 返回新链接 |
| 不带`xsec_token`的笔记链接 | 笔记以前保存过就返回新链接，否则提示重新复制分享链接 |

一条消息只处理第一个链接。每人每分钟最多10次请求，所有人合计最多60次，超出的请求不会得到回复。上限在`xhslink/bot.py`开头修改。

访问新链接时，按访问者跳转到不同位置：

| 访问者 | 跳转到 | 内容 |
|---|---|---|
| Telegram | `/iv/{笔记ID}/{版本}` | Instant View页面，包含正文、全部图片和视频。视频笔记的链接预览可以直接播放。Live Photo和超过20MB的视频显示静态图，图下有视频链接 |
| Discord等其他爬虫 | `/embed/{笔记ID}/{版本}` | 预览卡片 |
| 普通访客 | `https://www.xiaohongshu.com/discovery/item/{笔记ID}` | 小红书原文 |

网页端只读取已保存的笔记，只有bot会请求小红书。

### Guest mode

Guest mode让别人在bot不在的群里也能`@`它。Telegram只允许在Fragment上购买过附加username的bot开启。bot启动时会尝试开启，被拒绝时在日志中记录原因，其他功能不受影响。

## 部署

需要一个已启用HTTPS的域名，以及能访问小红书和Telegram的服务器。

1. 在[@BotFather](https://t.me/BotFather)创建bot，拿到token。
2. 复制`.env.example`为`.env`，填写`BASE_URL`和`BOT_TOKEN`。
3. 把域名反向代理到`127.0.0.1:8000`。
4. 启动服务：

   ```bash
   docker compose up -d --build
   ```

webhook、inline mode、输入提示、命令和简介会在启动时自动设置。

不使用Docker时，`deploy/xhslink.service`是一份systemd配置，代码放在`/opt/xhslink`，环境变量放在`/etc/xhslink.env`，端口为60082。

### Cloudflare缓存

页面地址里的版本是抓取时间，笔记更新后地址随之改变，所以页面的缓存时间是一年。Cloudflare默认不缓存HTML，需要添加两条规则：

- Cache Rule：主机名匹配且路径以`/iv/`或`/embed/`开头时，设为可缓存，Edge TTL使用源站的`Cache-Control`。
- URL Rewrite Rule：主机名匹配时清空query string，避免用随机参数绕过缓存。

修改页面模板后，要在Cloudflare清除这个域名的缓存，已缓存的页面才会更新。

## 维护

- 笔记保存在SQLite里，位置由`DATABASE_PATH`指定，默认是`data/notes.db`。新链接不含`xsec_token`，丢失数据库后已发出的链接就无法重新生成预览，需要备份。
- 图片和视频不经过本服务，页面直接引用小红书CDN上无需签名的地址。地址规则在`xhslink/rednote.py`的`IMAGE_URL`和`VIDEO_URL`。
- Instant View利用了Telegram的Medium模板，原理见[这篇文章](https://nikstar.me/post/instant-view/)。
- Telegram会缓存预览。修改页面后，把链接发给[@WebpageBot](https://t.me/WebpageBot)可以强制刷新。

## License

AGPL-3.0
