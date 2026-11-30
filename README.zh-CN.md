# 抖音私信 `get_by_conversation` 抓取 + 解码工具

[English](README.md) | 简体中文

用你自己已登录的会话抓取 `POST https://imapi.douyin.com/v1/message/get_by_conversation`（网页版 IM SDK，cmd 301），
并把 protobuf 解码成 JSON 和纯文本聊天记录。
只依赖 Python 3.7+ 标准库。

| 文件 | 作用 |
|---|---|
| `capture_snippet.js` | 粘贴到 douyin.com 页面的 DevTools 控制台里，被动记录请求和响应 |
| `fetch_im.py` | 可复用的翻页器：你的 cookie + 一条抓到的请求作为模板 → 拉取所有分页 |
| `decode_im.py` | 无 schema 的 protobuf 解析器 + 推断出的字段映射 → JSON、merged.json、transcript.txt |
| `tests/make_sample.py` | 合成数据和本地 mock 服务器（不含真实数据） |

## 1. 抓取（浏览器）

为什么不用 CDP：Chrome 136+ 在默认用户配置上会忽略 `--remote-debugging-port`，所以脚本无法
连上你平时已登录的 Chrome。改为让控制台代码片段直接在页面里运行。

1. 在 douyin.com 打开群聊，打开 DevTools → Console，粘贴 `capture_snippet.js`。
2. 向上滚动聊天记录，让 SDK 加载更早的分页（每加载一页会打印 `[imdump] #n ...`）。
3. 运行 `copy(JSON.stringify(__imDumps))` 后粘贴到 `dumps.json`，或运行 `__imDumpSave()` 直接下载。

如果什么都没打印，可能是 SDK 在代码片段运行之前就保存了自己对 `XMLHttpRequest.prototype.send` 的引用。
这时先粘贴代码片段，然后刷新页面，尽早再粘贴一次。也可以从 DevTools → Network → Response（base64）
复制一条响应保存为 `page.b64`，解码器同样能读取。

**`dumps.json` 包含原始请求体，其中有你的 IM token。不要分享它。**

## 2. 用 cookie 拉取更多分页（可选）

```bash
python3 fetch_im.py --template dumps.json --cookie-file cookie.txt -o im_out
```

cookie 的来源（按顺序，先找到的生效）：`--cookie-file`，否则用 `fetch_im.py` 顶部的 `COOKIE = ''` 这一行，否则用 `$DOUYIN_COOKIE`。
获取方法：打开 DevTools → Network，任选一个 douyin.com 的请求，复制请求头里 `Cookie` 的值。
把 `USER_AGENT` 设为你浏览器的 `navigator.userAgent`。

工作原理：从 `dumps.json` 中取最新一条抓到的 get_by_conversation 请求，原样复用它的 URL（包括页面的 query 参数）和 protobuf 请求体，只修改 `8 → 301 → 5`（anchor/游标）和 `2`（sequence_id）两个字段。然后沿着 `next_cursor` 一直翻页，直到 `has_more` 为 false。默认每次请求间隔 1.5 秒，最多翻 `--max-pages` 页（默认 50）。
参数：`--cursor` 指定起点（默认用模板里的 anchor）。`--conversation-id`、`--conversation-short-id` 和 `--conversation-type` 用来指定其他会话。`--limit` 设置每页条数。
它不会生成签名。当服务器拒绝复用的 URL/token 时（403，或返回的不是 protobuf），会把响应保存到 `last_error_response.bin` 并停止。遇到这种情况请重新抓取一个模板。
结果保存在 `im_out/fetched_dumps.json`，并会自动解码。
**一旦填写了 `COOKIE` 这一行，`fetch_im.py` 就包含了你的登录会话，请像对待密码一样对待它。**

## 3. 解码

```bash
python3 decode_im.py dumps.json [more.json page.bin page.b64 x.req.bin ...] -o im_out [--raw]
```

`im_out/` 中的输出：
- `responses/<log_id>.json`：每条响应一个文件，包含解码后的 Response 和对应的 Request（token 已脱敏），以及 `checks`。
- `responses/<log_id>.raw.json`（加 `--raw` 时）：完全无 schema 的树，以**原始字段编号**为键。
- `merged.json`：按会话汇总的全部消息，按 `server_message_id` 去重（`version` 最高的保留），按 `index_in_conversation_v2` 排序，并附带统计摘要。
- `transcript.txt`：每条消息一行，格式为 `HH:MM:SS  sender_uid  文本 | [表情名 / id] | [图片 oid] | [type N] …`。`//` 后面是备注：回复、表情回应和 `edited`（已编辑）。日期分隔行为 `--- YYYY-MM-DD ---`。

时间戳会转换为 Asia/Singapore 时区（`create_time_local`）。Python < 3.9 上使用固定的
UTC+8，自 1982 年以来与新加坡时间完全一致。

每个会话会打印以下检查结果：
- 所有字节都被解析：剩余或越界都会直接报错
- 每条 `content` 都能解析为 JSON
- 消息数 == `max_index_v2 − min_index_v2 + 1`，分别按单页和合并后检查，并给出缺失的 `index_v2` 数量。不一致通常意味着有消息被删除或撤回。
- 消息数量、各类型数量、时间范围，以及最早一页的 `has_more` 和 `next_cursor`。

## 字段映射（推断所得：名称是猜的，编号是线上实际数据）

没有可用的 `.proto`。下面所有名称都是根据观察到的数据手工推断的。未列出的字段
保存在 `unknown_fields` 中，格式为 `{"<编号>": [值]}`，会递归解码，绝不丢弃。
同样的映射表就是 `decode_im.py` 顶部的那些 `*` 字典。用 `--raw` 只看编号。

Request：`1 cmd · 2 sequence_id · 3 sdk_version · 4 token · 5 refer · 6 inbox_type · 7 build_number · 8 body · 9 device_id · 11 device_platform · 14 version_code · 15 headers[{1 key, 2 value}] · 18 auth_type · 21 biz · 22 access`
Request body `8 → 301`：`1 conversation_id · 2 conversation_type · 3 conversation_short_id · 4 direction · 5 anchor · 6 limit`

Response：`1 cmd · 2 sequence_id · 3 status_code · 4 error_desc · 5 inbox_type · 6 body · 7 log_id · 10 start_time_ms · 11 end_time_ms · 14 server_timing`
Response body `6 → 301`：`1 messages[] · 2 next_cursor · 3 has_more · 5 cursor_info {1 min_index_v2, 2 max_index_v2, 3 min_index, 4 max_index, 5 conversation_short_id, 6 conversation_id}`

Message：

| # | 名称 | 说明 |
|---|---|---|
| 1 | conversation_id | |
| 2 | conversation_type | 2 = 群聊 |
| 3 | server_message_id | |
| 4 | index_in_conversation | |
| 5 | conversation_short_id | |
| 6 | message_type | 7 文本，5 表情，27 图片；其他类型原样保留 |
| 7 | sender | uid |
| 8 | content | JSON 字符串，已解析 |
| 9 | ext | `[{1 key, 2 value}]` → dict；看起来像 JSON 的值会被解析 |
| 10 | create_time_ms | + `create_time_local`（额外添加） |
| 11 | version | |
| 12 | status | |
| 13 | order_in_conversation | |
| 14 | sec_sender | |
| 15 | reactions | `[{1 key, 2 {1 [{1 user_uid, 3 time}]}}]` → `[{key, users:[…]}]` |
| 17 | index_in_conversation_v2 | |
| 18 | reply_to | `{1 server_message_id, 2 info (JSON), 3 type, 8 index, 9 index_v2}` |

未知的 length-delimited 值按以下规则处理（无 schema）：不含控制字符的 UTF-8 视为字符串；否则尝试解析为能消耗全部字节的嵌套消息；都不行则输出为 `{"bytes_b64": …}`。
`fixed32`/`fixed64` 会同时写出整数和浮点两种解读。varint 按有符号 int64 解释。

## 测试

```bash
python3 tests/make_sample.py /tmp/s && python3 decode_im.py /tmp/s/dumps.json -o /tmp/s/out
```
