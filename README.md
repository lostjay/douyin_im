# Douyin IM `get_by_conversation` dump + decoder

English | [简体中文](README.zh-CN.md)

Tools to capture `POST https://imapi.douyin.com/v1/message/get_by_conversation` (web IM SDK, cmd 301)
from your own logged-in session, and to decode the protobuf into JSON and a plain-text transcript.
Python 3.7+ standard library only.

| file | what |
|---|---|
| `capture_snippet.js` | paste into the DevTools console of a douyin.com tab; passively records requests/responses |
| `fetch_im.py` | reusable pager: your cookie + one captured request as a template → all pages |
| `decode_im.py` | schema-less protobuf walker + inferred field maps → JSON, merged.json, transcript.txt |
| `tests/make_sample.py` | synthetic data and a local mock server (no real data) |

## 1. Capture (browser)

Why not CDP: Chrome 136+ ignores `--remote-debugging-port` on the default profile, so a script cannot
attach to your normal logged-in Chrome. The console snippet runs inside it instead.

1. Open the group chat on douyin.com, open DevTools → Console, paste `capture_snippet.js`.
2. Scroll the chat upward so the SDK loads older pages (`[imdump] #n ...` is logged for each).
3. Run `copy(JSON.stringify(__imDumps))` and paste into `dumps.json`, or run `__imDumpSave()` to download it.

If nothing gets logged, the SDK probably kept its own reference to `XMLHttpRequest.prototype.send`
from before the snippet ran. In that case, paste the snippet, then reload the page and paste it again
early. Or copy a response from DevTools → Network → Response (base64) into `page.b64`. The decoder reads that too.

**`dumps.json` contains your raw request bodies, which include the IM token. Don't share it.**

## 2. Fetch more pages with your cookie (optional)

```bash
python3 fetch_im.py --template dumps.json --cookie-file cookie.txt -o im_out
```

The cookie comes from (first match wins): `--cookie-file`, otherwise the `COOKIE = ''` line at the top of `fetch_im.py`, otherwise `$DOUYIN_COOKIE`.
To get it, open DevTools → Network, pick any douyin.com request and copy the `Cookie` request header value.
Set `USER_AGENT` to your browser's `navigator.userAgent`.

How it works: it takes the newest captured get_by_conversation request from `dumps.json`. It reuses that request's URL, including the page's query params, and its protobuf body as-is. The only fields it changes are `8 → 301 → 5` (anchor/cursor) and `2` (sequence_id). It then follows `next_cursor` until `has_more` is false. It pauses 1.5 s between requests by default and stops after `--max-pages` (default 50).
Options: `--cursor` sets the start point (the default is the template's anchor). `--conversation-id`, `--conversation-short-id` and `--conversation-type` target another chat. `--limit` sets the page size.
It does not generate signatures. When the server rejects the reused URL/token (403, or a body that isn't a protobuf), it saves that body to `last_error_response.bin` and stops. Capture a fresh template when that happens.
Results are saved to `im_out/fetched_dumps.json` and decoded automatically.
**Once the `COOKIE` line is filled in, `fetch_im.py` holds your session. Treat it like a password.**

## 3. Decode

```bash
python3 decode_im.py dumps.json [more.json page.bin page.b64 x.req.bin ...] -o im_out [--raw]
```

Output in `im_out/`:
- `responses/<log_id>.json` holds one file per response: the decoded Response and its decoded Request (token redacted), plus `checks`.
- `responses/<log_id>.raw.json` (with `--raw`) is a purely schema-less tree keyed by **raw field numbers**.
- `merged.json` holds all messages per conversation, deduplicated by `server_message_id` (the highest `version` wins) and sorted by `index_in_conversation_v2`, plus a summary.
- `transcript.txt` has one line per message, in the form `HH:MM:SS  sender_uid  text | [sticker name / id] | [image oid] | [type N] …`. Notes follow `//`: replies, reactions and `edited`. Date separators appear as `--- YYYY-MM-DD ---`.

Timestamps are converted to Asia/Singapore (`create_time_local`). On Python < 3.9 this uses a fixed
UTC+8, which is exact for Singapore since 1982.

Checks printed per conversation:
- every byte consumed: the walker raises on any leftover or overrun
- every `content` parses as JSON
- page count == `max_index_v2 − min_index_v2 + 1`, per page and merged, with the count of missing `index_v2` values. A mismatch usually means deleted or recalled messages.
- message count, type counts, time range, `has_more` and `next_cursor` of the oldest page.

## Field maps (INFERRED: names are guesses; numbers are what's on the wire)

No `.proto` is available. Every name below was inferred by hand from observed data. Any field not listed
is kept under `unknown_fields` as `{"<number>": [values]}`, decoded recursively, and never dropped. The
same tables are the `*` dicts at the top of `decode_im.py`. Use `--raw` to see numbers only.

Request: `1 cmd · 2 sequence_id · 3 sdk_version · 4 token · 5 refer · 6 inbox_type · 7 build_number · 8 body · 9 device_id · 11 device_platform · 14 version_code · 15 headers[{1 key, 2 value}] · 18 auth_type · 21 biz · 22 access`
Request body `8 → 301`: `1 conversation_id · 2 conversation_type · 3 conversation_short_id · 4 direction · 5 anchor · 6 limit`

Response: `1 cmd · 2 sequence_id · 3 status_code · 4 error_desc · 5 inbox_type · 6 body · 7 log_id · 10 start_time_ms · 11 end_time_ms · 14 server_timing`
Response body `6 → 301`: `1 messages[] · 2 next_cursor · 3 has_more · 5 cursor_info {1 min_index_v2, 2 max_index_v2, 3 min_index, 4 max_index, 5 conversation_short_id, 6 conversation_id}`

Message:

| # | name | notes |
|---|---|---|
| 1 | conversation_id | |
| 2 | conversation_type | 2 = group |
| 3 | server_message_id | |
| 4 | index_in_conversation | |
| 5 | conversation_short_id | |
| 6 | message_type | 7 text, 5 sticker, 27 image; others kept |
| 7 | sender | uid |
| 8 | content | JSON string, parsed |
| 9 | ext | `[{1 key, 2 value}]` → dict; JSON-looking values parsed |
| 10 | create_time_ms | + `create_time_local` (added) |
| 11 | version | |
| 12 | status | |
| 13 | order_in_conversation | |
| 14 | sec_sender | |
| 15 | reactions | `[{1 key, 2 {1 [{1 user_uid, 3 time}]}}]` → `[{key, users:[…]}]` |
| 17 | index_in_conversation_v2 | |
| 18 | reply_to | `{1 server_message_id, 2 info (JSON), 3 type, 8 index, 9 index_v2}` |

Schema-less rules for unknown length-delimited values: UTF-8 without control characters becomes a string. Otherwise the decoder tries a nested message that consumes every byte. Anything else becomes `{"bytes_b64": …}`.
For `fixed32`/`fixed64` it writes both the integer and the float reading. Varints are interpreted as signed int64.

## Test

```bash
python3 tests/make_sample.py /tmp/s && python3 decode_im.py /tmp/s/dumps.json -o /tmp/s/out
```
