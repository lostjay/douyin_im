#!/usr/bin/env python3
"""Page through a Douyin IM conversation (get_by_conversation, cmd 301) using your own cookie.

Needs one request captured from your browser as a template (dumps.json from capture_snippet.js):
the protobuf body carries the SDK token / device_id, and the URL carries the page's query params.
Only the cursor (and sequence_id) are changed between pages. No signatures are generated; if the
server rejects the reused URL, the script stops and tells you.

Usage:
  python3 fetch_im.py --template dumps.json                 # cookie from COOKIE below / $DOUYIN_COOKIE
  python3 fetch_im.py --template dumps.json --cookie-file cookie.txt --max-pages 20 -o im_out
Then everything fetched is in <out>/fetched_dumps.json and already decoded into <out>/.
"""
import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

import decode_im as d

# Paste your douyin.com Cookie header value here (or use $DOUYIN_COOKIE / --cookie-file).
# Treat this file as a secret once filled in.
COOKIE = ''
# Ideally the exact User-Agent of the browser the cookie came from (navigator.userAgent).
USER_AGENT = ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36')


def get_field(fields, fno):
    for f in fields:
        if f[0] == fno:
            return f
    return None


def set_field(fields, fno, wt, val):
    for i, f in enumerate(fields):
        if f[0] == fno:
            fields[i] = (fno, wt, val)
            return
    fields.append((fno, wt, val))


def rewrite_request(req, anchor=None, seq=None, conv_id=None, conv_type=None, short_id=None, limit=None):
    """Return a copy of a captured Request with 8 -> 301 -> {1,2,3,5,6} and 2 (sequence_id) replaced."""
    top = d.walk(req)
    body = d.walk(get_field(top, 8)[2])
    g = d.walk(get_field(body, 301)[2])
    for fno, val in ((1, conv_id), (2, conv_type), (3, short_id), (5, anchor), (6, limit)):
        if val is not None:
            if fno == 1:
                set_field(g, 1, 2, val.encode())
            else:
                set_field(g, fno, 0, val)
    set_field(body, 301, 2, d.encode(g))
    set_field(top, 8, 2, d.encode(body))
    if seq is not None:
        set_field(top, 2, 0, seq)
    return d.encode(top)


def load_template(path):
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    for e in reversed(data if isinstance(data, list) else [data]):  # newest first
        if not (e.get('req') and e.get('url')):
            continue
        req = base64.b64decode(e['req'])
        try:
            r = d.decode(req, d.REQUEST)
        except d.DecodeError:
            continue
        if r.get('cmd') == 301 and isinstance(r.get('body'), dict) and 'get_by_conversation' in r['body']:
            return e['url'], req, r
    sys.exit('no usable get_by_conversation request (with req + url) found in %s' % path)


def post(url, body, cookie):
    rq = urllib.request.Request(url, data=body, method='POST', headers={
        'Content-Type': 'application/x-protobuf',
        'Accept': 'application/x-protobuf',
        'Cookie': cookie,
        'User-Agent': USER_AGENT,
        'Origin': 'https://www.douyin.com',
        'Referer': 'https://www.douyin.com/',
    })
    try:
        with urllib.request.urlopen(rq, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--template', required=True, help='dumps.json containing at least one captured request')
    ap.add_argument('--cookie-file', help='file containing the Cookie header value')
    ap.add_argument('-o', '--out', default='im_out')
    ap.add_argument('--cursor', type=int, help='start cursor (default: the template request\'s own anchor)')
    ap.add_argument('--conversation-id', help='override conversation (default: from template)')
    ap.add_argument('--conversation-type', type=int)
    ap.add_argument('--conversation-short-id', type=int)
    ap.add_argument('--limit', type=int, help='page size (default: template\'s, usually 50)')
    ap.add_argument('--max-pages', type=int, default=50)
    ap.add_argument('--delay', type=float, default=1.5, help='seconds between requests (default 1.5)')
    a = ap.parse_args()

    cookie = COOKIE or os.environ.get('DOUYIN_COOKIE', '')
    if a.cookie_file:
        with open(a.cookie_file, encoding='utf-8') as f:
            cookie = f.read().strip()
    if not cookie:
        sys.exit('no cookie: fill COOKIE in fetch_im.py, set $DOUYIN_COOKIE, or pass --cookie-file')

    url, req, tpl = load_template(a.template)
    t = tpl['body']['get_by_conversation']
    anchor = a.cursor if a.cursor is not None else t.get('anchor', 0)
    seq = tpl.get('sequence_id') or 0
    print('template: conversation %s, direction %s, anchor %s, limit %s' % (
        a.conversation_id or t.get('conversation_id'), t.get('direction'), anchor, a.limit or t.get('limit')))

    os.makedirs(a.out, exist_ok=True)
    dump_path = os.path.join(a.out, 'fetched_dumps.json')
    dumps, seen = [], set()
    for page in range(a.max_pages):
        seq += 1
        body = rewrite_request(req, anchor=anchor, seq=seq, conv_id=a.conversation_id,
                               conv_type=a.conversation_type, short_id=a.conversation_short_id, limit=a.limit)
        status, raw = post(url, body, cookie)
        try:
            resp, _ = d.decode_response(raw)
        except d.DecodeError:
            resp = None
        if status != 200 or resp is None:
            with open(os.path.join(a.out, 'last_error_response.bin'), 'wb') as f:
                f.write(raw)
            print('page %d: HTTP %s, body not a protobuf Response (%d bytes, saved to last_error_response.bin).\n'
                  'Likely an expired cookie/token or a signed URL the server no longer accepts: '
                  'capture a fresh template in the browser.' % (page + 1, status, len(raw)))
            break
        dumps.append({'url': url, 'ts': int(time.time() * 1000), 'via': 'fetch_im',
                      'status': status, 'req': base64.b64encode(body).decode(),
                      'res': base64.b64encode(raw).decode()})
        with open(dump_path, 'w', encoding='utf-8') as f:
            json.dump(dumps, f)

        g = d.gbc(resp) or {}
        n = len(g.get('messages', []))
        print('page %d: status_code %s %s, %d messages, has_more %s, next_cursor %s' % (
            page + 1, resp.get('status_code'), resp.get('error_desc'), n, g.get('has_more'), g.get('next_cursor')))
        if resp.get('status_code') not in (None, 0):
            print('server returned an error status; stopping')
            break
        nxt = g.get('next_cursor')
        if not g.get('has_more') or nxt is None or nxt == anchor or nxt in seen:
            break
        seen.add(anchor)
        anchor = nxt
        time.sleep(a.delay)

    if dumps:
        print()
        d.run([dump_path], a.out)


if __name__ == '__main__':
    main()
