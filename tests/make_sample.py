#!/usr/bin/env python3
"""Synthetic test data + a local mock server. Not real Douyin data.

  python3 tests/make_sample.py OUTDIR          # writes OUTDIR/dumps.json and OUTDIR/page1.bin
  python3 tests/make_sample.py --serve PORT    # mock imapi endpoint for fetch_im.py
"""
import base64
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import decode_im as d  # noqa: E402

CONV = '0:1:fake_group:999'
BASE_T = 1763950000000  # ms


def V(fno, v):
    return (fno, 0, v)


def S(fno, s):
    return (fno, 2, s.encode() if isinstance(s, str) else s)


def M(fno, fields):
    return (fno, 2, d.encode(fields))


def message(i, mtype, content, extra=()):
    return M(1, [S(1, CONV), V(2, 2), V(3, 7000000000000000000 + i), V(4, i), V(5, 999), V(6, mtype),
                 V(7, 100 + i % 3), S(8, json.dumps(content, ensure_ascii=False)),
                 V(10, BASE_T + i * 61000), V(11, 1), V(12, 0), V(13, i * 10), S(14, 'MS4w_fake_%d' % i),
                 V(17, i)] + list(extra))


def build_message(i):
    if i % 7 == 3:
        return message(i, 5, {'display_name': '[smile]', 'sticker_id': 'stk%d' % i})
    if i % 7 == 5:
        return message(i, 27, {'resource_url': {'oid': 'tos-cn-i-fake/%d' % i}})
    if i % 11 == 0:
        return message(i, 1234, {'text': 'unknown type\nwith newline'}, [V(99, 42)])  # unknown field 99
    extra = []
    if i % 4 == 0:
        extra.append(M(15, [S(1, 'e:love'), M(2, [M(1, [V(1, 101), V(3, BASE_T // 1000)]),
                                                  M(1, [V(1, 102), V(3, BASE_T // 1000 + 5)])])]))
    if i % 6 == 0:
        extra.append(M(18, [V(1, 7000000000000000000 + i - 1),
                            S(2, json.dumps({'nickname': 'Alice', 'content': json.dumps({'text': 'earlier msg'})})),
                            V(3, 7), V(8, i - 1), V(9, i - 1)]))
    if i % 5 == 0:
        extra.append(M(9, [S(1, 's:edit_info'), S(2, json.dumps({'edit_time': BASE_T}))]))
    extra.append(M(9, [S(1, 'a:plain'), S(2, 'not json')]))
    return message(i, 7, {'text': 'hello %d 😀' % i}, extra)


def response(lo, hi, has_more, log_id):
    page = [message_ for message_ in (build_message(i) for i in range(hi, lo - 1, -1))]
    gbc = page + [V(2, lo - 1), V(3, 1 if has_more else 0),
                  M(5, [V(1, lo), V(2, hi), V(3, lo), V(4, hi), V(5, 999), S(6, CONV)])]
    return d.encode([V(1, 301), V(2, 1), V(3, 0), S(4, 'OK'), V(5, 0), M(6, [M(301, gbc)]),
                     S(7, log_id), V(10, BASE_T), V(11, BASE_T + 30), S(14, 'srv;dur=12')])


def request(anchor):
    return d.encode([V(1, 301), V(2, 5), S(3, '1.1.3'), S(4, 'SECRET_TOKEN'), V(5, 3), V(6, 0), S(7, 'abc'),
                     M(8, [M(301, [S(1, CONV), V(2, 2), V(3, 999), V(4, 1), V(5, anchor), V(6, 50)])]),
                     S(9, '0'), S(11, 'web'), S(14, '1'), M(15, [S(1, 'session_aid'), S(2, '6383')]),
                     V(18, 1), S(21, 'douyin_web'), S(22, 'web_sdk')])


def page_for_anchor(anchor):
    # anchor 0 -> newest page (indices 101..150); next_cursor = lo - 1
    hi = 150 if anchor == 0 else anchor
    lo = max(1, hi - 49)
    return response(lo, hi, lo > 1, 'log_%d_%d' % (lo, hi))


def main():
    if sys.argv[1] == '--serve':
        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                ok = 'sessionid=fake' in (self.headers.get('Cookie') or '')
                req = d.decode(body, d.REQUEST)
                out = page_for_anchor(req['body']['get_by_conversation']['anchor']) if ok else b'{"err":"auth"}'
                self.send_response(200 if ok else 403)
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *a):
                pass
        HTTPServer(('127.0.0.1', int(sys.argv[2])), H).serve_forever()
        return

    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    dumps = []
    for anchor in (0, 100):  # two overlapping-free pages; second one repeated to test dedupe
        dumps.append({'url': 'http://127.0.0.1:8765/v1/message/get_by_conversation?x=1', 'ts': BASE_T,
                      'req': base64.b64encode(request(anchor)).decode(),
                      'res': base64.b64encode(page_for_anchor(anchor)).decode()})
    dumps.append(dict(dumps[-1]))
    with open(os.path.join(out, 'dumps.json'), 'w') as f:
        json.dump(dumps, f)
    with open(os.path.join(out, 'page1.bin'), 'wb') as f:
        f.write(page_for_anchor(0))
    print('wrote', out)


if __name__ == '__main__':
    main()
