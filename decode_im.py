#!/usr/bin/env python3
"""Decode Douyin web IM get_by_conversation (cmd 301) protobuf dumps into JSON + a transcript.

Stdlib only, Python 3.7+. Field names are inferred (no .proto); see README.md.

Inputs (any mix):
  *.bin            raw protobuf response   (*.req.bin = raw request body)
  *.b64 / *.txt    base64 response, e.g. copied from DevTools
  *.json           dumps.json from capture_snippet.js / fetch_im.py: [{url, ts, req, res}, ...]

Usage: python3 decode_im.py dumps.json [more inputs...] [-o im_out] [--raw]
"""
import argparse
import base64
import json
import os
import re
import struct
import sys
from collections import Counter, OrderedDict
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo('Asia/Singapore')
except Exception:  # Python < 3.9; Singapore has been a fixed UTC+8 since 1982
    TZ = timezone(timedelta(hours=8), 'Asia/Singapore')

WARNINGS = []


# ---------------------------------------------------------------- wire format

class DecodeError(Exception):
    pass


def read_varint(buf, pos):
    result = shift = 0
    while True:
        if pos >= len(buf):
            raise DecodeError('truncated varint at %d' % pos)
        b = buf[pos]
        pos += 1
        result |= (b & 0x7f) << shift
        if not b & 0x80:
            return result, pos
        shift += 7
        if shift >= 70:
            raise DecodeError('varint too long at %d' % pos)


def walk(buf):
    """Split one message into [(field_no, wire_type, value)].
    value is int for wire types 0/1/5 and bytes for 2. Raises unless every byte is consumed."""
    out, pos, n = [], 0, len(buf)
    while pos < n:
        key, pos = read_varint(buf, pos)
        fno, wt = key >> 3, key & 7
        if fno == 0:
            raise DecodeError('field number 0 at %d' % pos)
        if wt == 0:
            val, pos = read_varint(buf, pos)
        elif wt in (1, 5):
            size = 8 if wt == 1 else 4
            if pos + size > n:
                raise DecodeError('truncated fixed%d at %d' % (size * 8, pos))
            val = int.from_bytes(buf[pos:pos + size], 'little')
            pos += size
        elif wt == 2:
            ln, pos = read_varint(buf, pos)
            if pos + ln > n:
                raise DecodeError('length %d overruns buffer at %d' % (ln, pos))
            val = bytes(buf[pos:pos + ln])
            pos += ln
        else:
            raise DecodeError('unsupported wire type %d at %d' % (wt, pos))
        out.append((fno, wt, val))
    return out


def encode_varint(v):
    if v < 0:
        v += 1 << 64
    out = bytearray()
    while True:
        b = v & 0x7f
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def encode(fields):
    """Inverse of walk() (canonical varints)."""
    out = bytearray()
    for fno, wt, val in fields:
        out += encode_varint(fno << 3 | wt)
        if wt == 0:
            out += encode_varint(val)
        elif wt == 1:
            out += val.to_bytes(8, 'little')
        elif wt == 5:
            out += val.to_bytes(4, 'little')
        else:
            out += encode_varint(len(val)) + val
    return bytes(out)


def s64(v):
    return v - (1 << 64) if v >= 1 << 63 else v


def looks_like_text(s):
    return not any(ord(c) < 32 and c not in '\t\n\r' for c in s)


def guess_len(b):
    """Schema-less length-delimited value: text, else nested message, else bytes."""
    try:
        s = b.decode('utf-8')
        if looks_like_text(s):
            return s
    except UnicodeDecodeError:
        pass
    if b:
        try:
            return generic(b)
        except DecodeError:
            pass
    return {'bytes_b64': base64.b64encode(b).decode()}


def scalar(wt, v):
    if wt == 0:
        return s64(v)
    if wt == 1:
        return {'fixed64': v, 'double': struct.unpack('<d', v.to_bytes(8, 'little'))[0]}
    if wt == 5:
        return {'fixed32': v, 'float': struct.unpack('<f', v.to_bytes(4, 'little'))[0]}
    return guess_len(v)


def generic(buf):
    """Fully schema-less decode; keys are raw field numbers, values are always lists."""
    d = OrderedDict()
    for fno, wt, v in walk(buf):
        d.setdefault(str(fno), []).append(scalar(wt, v))
    return d


# ---------------------------------------------------------------- schema (inferred)

def F(name, kind='auto', sub=None, rep=False):
    return (name, kind, sub, rep)


KV = {1: F('key', 'str'), 2: F('value', 'str')}
CURSOR_INFO = {1: F('min_index_v2'), 2: F('max_index_v2'), 3: F('min_index'), 4: F('max_index'),
               5: F('conversation_short_id'), 6: F('conversation_id', 'str')}
REACTION_USER = {1: F('user_uid'), 3: F('time')}
REACTION = {1: F('key', 'str'), 2: F('detail', 'msg', {1: F('users', 'msg', REACTION_USER, True)})}
REPLY_TO = {1: F('server_message_id'), 2: F('info', 'str'), 3: F('type'),
            8: F('index_in_conversation'), 9: F('index_in_conversation_v2')}
MESSAGE = {
    1: F('conversation_id', 'str'), 2: F('conversation_type'), 3: F('server_message_id'),
    4: F('index_in_conversation'), 5: F('conversation_short_id'), 6: F('message_type'),
    7: F('sender'), 8: F('content', 'str'), 9: F('ext', 'msg', KV, True), 10: F('create_time_ms'),
    11: F('version'), 12: F('status'), 13: F('order_in_conversation'), 14: F('sec_sender', 'str'),
    15: F('reactions', 'msg', REACTION, True), 17: F('index_in_conversation_v2'),
    18: F('reply_to', 'msg', REPLY_TO),
}
GBC_RESPONSE = {1: F('messages', 'msg', MESSAGE, True), 2: F('next_cursor'), 3: F('has_more', 'bool'),
                5: F('cursor_info', 'msg', CURSOR_INFO)}
RESPONSE = {
    1: F('cmd'), 2: F('sequence_id'), 3: F('status_code'), 4: F('error_desc', 'str'),
    5: F('inbox_type'), 6: F('body', 'msg', {301: F('get_by_conversation', 'msg', GBC_RESPONSE)}),
    7: F('log_id', 'str'), 10: F('start_time_ms'), 11: F('end_time_ms'), 14: F('server_timing'),
}
GBC_REQUEST = {1: F('conversation_id', 'str'), 2: F('conversation_type'), 3: F('conversation_short_id'),
               4: F('direction'), 5: F('anchor'), 6: F('limit')}
REQUEST = {
    1: F('cmd'), 2: F('sequence_id'), 3: F('sdk_version', 'str'), 4: F('token', 'str'), 5: F('refer'),
    6: F('inbox_type'), 7: F('build_number', 'str'),
    8: F('body', 'msg', {301: F('get_by_conversation', 'msg', GBC_REQUEST)}),
    9: F('device_id', 'str'), 11: F('device_platform', 'str'), 14: F('version_code', 'str'),
    15: F('headers', 'msg', KV, True), 18: F('auth_type'), 21: F('biz', 'str'), 22: F('access', 'str'),
}

MESSAGE_TYPES = {7: 'text', 5: 'sticker', 27: 'image'}


def convert(wt, v, kind, sub):
    if wt != 2:
        return bool(v) if (wt == 0 and kind == 'bool') else scalar(wt, v)
    if kind == 'msg':
        try:
            return decode(v, sub)
        except DecodeError as e:
            WARNINGS.append('expected a message, kept raw value (%s)' % e)
            return {'_not_a_message': guess_len(v)}
    if kind == 'str':
        try:
            return v.decode('utf-8')
        except UnicodeDecodeError:
            return guess_len(v)
    return guess_len(v)


def decode(buf, schema):
    """Schema-directed decode. Unlisted fields go to unknown_fields (raw numbers, recursive)."""
    d, unknown = OrderedDict(), OrderedDict()
    for fno, wt, v in walk(buf):
        spec = schema.get(fno)
        if spec is None:
            unknown.setdefault(str(fno), []).append(scalar(wt, v))
            continue
        name, kind, sub, rep = spec
        val = convert(wt, v, kind, sub)
        if rep:
            d.setdefault(name, []).append(val)
        else:
            d[name] = val  # protobuf semantics: last one wins
    if unknown:
        d['unknown_fields'] = unknown
    return d


# ---------------------------------------------------------------- post-processing

def iso(ms):
    try:
        return datetime.fromtimestamp(ms / 1000.0, TZ).isoformat(timespec='milliseconds')
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def maybe_json(s):
    if isinstance(s, str) and s.strip()[:1] in ('{', '['):
        try:
            return json.loads(s)
        except ValueError:
            pass
    return s


def kv_dict(pairs):
    d = OrderedDict()
    for p in pairs:
        k, v = p.get('key'), maybe_json(p.get('value'))
        if k in d:
            d[k] = d[k] if isinstance(d[k], list) else [d[k]]
            d[k].append(v)
        else:
            d[k] = v
    return d


def finish_message(m, checks):
    if isinstance(m.get('content'), str):
        try:
            m['content'] = json.loads(m['content'])
        except ValueError:
            checks['content_not_json'].append(m.get('server_message_id'))
    if 'ext' in m:
        m['ext'] = kv_dict(m['ext'])
    if 'create_time_ms' in m:
        m['create_time_local'] = iso(m['create_time_ms'])
    rt = m.get('reply_to')
    if isinstance(rt, dict) and isinstance(rt.get('info'), str):
        rt['info'] = maybe_json(rt['info'])
    for r in m.get('reactions', []):
        detail = r.pop('detail', None) or {}
        r['users'] = detail.pop('users', [])
        for u in r['users']:
            if isinstance(u.get('time'), int):
                u['time_local'] = iso(u['time'] * 1000)
        if detail:
            r['detail'] = detail
    return m


def gbc(resp):
    body = resp.get('body')
    return body.get('get_by_conversation') if isinstance(body, dict) else None


def decode_response(raw):
    checks = {'all_bytes_consumed': True, 'content_not_json': []}
    resp = decode(raw, RESPONSE)  # raises DecodeError if any byte is left over
    g = gbc(resp)
    if g:
        msgs = [finish_message(m, checks) for m in g.get('messages', [])]
        ci = g.get('cursor_info') or {}
        checks['message_count'] = len(msgs)
        if isinstance(ci.get('min_index_v2'), int) and isinstance(ci.get('max_index_v2'), int):
            expected = ci['max_index_v2'] - ci['min_index_v2'] + 1
            checks['expected_from_cursor_info'] = expected
            checks['count_matches_cursor_info'] = expected == len(msgs)
        if ci.get('conversation_id'):
            checks['conversation_id_mismatch'] = sorted(
                {m.get('conversation_id') for m in msgs} - {ci['conversation_id']})
    return resp, checks


def decode_request(raw):
    req = decode(raw, REQUEST)
    if 'token' in req:  # don't write the auth token to disk
        req['token'] = '<redacted, %d chars>' % len(req['token']) if isinstance(req['token'], str) else '<redacted>'
    if 'headers' in req:
        req['headers'] = kv_dict(req['headers'])
    return req


# ---------------------------------------------------------------- transcript

def find_key(o, keys):
    if isinstance(o, dict):
        for k in keys:
            if o.get(k) not in (None, '', [], {}):
                return o[k]
        for v in o.values():
            r = find_key(v, keys)
            if r is not None:
                return r
    elif isinstance(o, list):
        for v in o:
            r = find_key(v, keys)
            if r is not None:
                return r
    return None


def one_line(s, limit=None):
    s = re.sub(r'\s*\n\s*', ' ⏎ ', str(s))
    return s if limit is None or len(s) <= limit else s[:limit] + '…'


def message_text(m):
    mt, c = m.get('message_type'), m.get('content')
    if mt == 7:
        return one_line(c.get('text', '') if isinstance(c, dict) else c)
    if mt == 5:
        name = find_key(c, ('display_name', 'name', 'sticker_name', 'desc'))
        sid = find_key(c, ('sticker_id', 'id', 'uri'))
        return '[sticker %s]' % one_line(' / '.join(str(x) for x in (name, sid) if x is not None) or '?')
    if mt == 27:
        return '[image %s]' % (find_key(c, ('oid',)) or find_key(c, ('uri', 'md5')) or '?')
    text = find_key(c, ('text',)) if isinstance(c, (dict, list)) else c
    if text is None:
        text = json.dumps(c, ensure_ascii=False)
    return '[type %s] %s' % (mt, one_line(text, 160))


def notes_for(m):
    notes = []
    rt = m.get('reply_to')
    if isinstance(rt, dict):
        info = rt.get('info') if isinstance(rt.get('info'), dict) else {}
        who = info.get('nickname') or info.get('refmsg_uid') or rt.get('server_message_id')
        what = maybe_json(info.get('content') or info.get('refmsg_content') or '')
        if isinstance(what, dict):
            what = what.get('text') or json.dumps(what, ensure_ascii=False)
        notes.append('reply to %s: "%s"' % (who, one_line(what, 60)))
    if m.get('reactions'):
        notes.append('reactions: ' + ', '.join(
            '%s×%d' % (r.get('key'), max(1, len(r.get('users', [])))) for r in m['reactions']))
    ext = m.get('ext') or {}
    if 's:edit_info' in ext:
        info = ext['s:edit_info']
        notes.append('edited' + ('' if isinstance(info, (dict, list)) else ': ' + one_line(info, 60)))
    return notes


def transcript_lines(msgs):
    lines, day = [], None
    for m in msgs:
        ms = m.get('create_time_ms')
        dt = datetime.fromtimestamp(ms / 1000.0, TZ) if isinstance(ms, int) else None
        if dt and dt.date() != day:
            day = dt.date()
            lines.append('--- %s ---' % day.isoformat())
        line = '%s  %s  %s' % (dt.strftime('%H:%M:%S') if dt else '??:??:??', m.get('sender'), message_text(m))
        notes = notes_for(m)
        if notes:
            line += '  // ' + '; '.join(notes)
        lines.append(line)
    return lines


# ---------------------------------------------------------------- inputs / outputs

def load_inputs(paths):
    """Yield dicts {source, url, ts, req: bytes|None, res: bytes|None}."""
    for p in paths:
        name = os.path.basename(p)
        if p.endswith('.json'):
            with open(p, encoding='utf-8') as f:
                data = json.load(f)
            for i, e in enumerate(data if isinstance(data, list) else [data]):
                if e.get('res') is None and e.get('res_text') is not None:
                    WARNINGS.append('%s[%d]: only lossy text response captured, skipped' % (name, i))
                    continue
                yield {'source': '%s[%d]' % (name, i), 'url': e.get('url'), 'ts': e.get('ts'),
                       'req': base64.b64decode(e['req']) if e.get('req') else None,
                       'res': base64.b64decode(e['res']) if e.get('res') else None}
        else:
            with open(p, 'rb') as f:
                raw = f.read()
            if p.endswith(('.b64', '.txt')):
                raw = base64.b64decode(b''.join(raw.split()))
            is_req = '.req.' in name
            yield {'source': name, 'url': None, 'ts': None,
                   'req': raw if is_req else None, 'res': None if is_req else raw}


def safe_name(s):
    return re.sub(r'[^A-Za-z0-9._-]+', '_', str(s))[:120]


def dump(obj, path):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def sort_key(m):
    return (m.get('index_in_conversation_v2') or 0, m.get('index_in_conversation') or 0, m.get('create_time_ms') or 0)


def run(paths, out_dir, raw=False, quiet=False):
    os.makedirs(out_dir, exist_ok=True)
    resp_dir = os.path.join(out_dir, 'responses')
    os.makedirs(resp_dir, exist_ok=True)
    pages, errors, n_written = [], [], 0

    for n, item in enumerate(load_inputs(paths)):
        rec = OrderedDict([('source', item['source']), ('url', item['url']), ('captured_ts', item['ts'])])
        if item['req'] is not None:
            try:
                rec['request'] = decode_request(item['req'])
            except DecodeError as e:
                rec['request_error'] = str(e)
        resp = None
        if item['res'] is not None:
            try:
                resp, checks = decode_response(item['res'])
                rec['response'], rec['checks'] = resp, checks
            except DecodeError as e:
                rec['response_error'] = str(e)
                errors.append('%s: %s' % (item['source'], e))
        log_id = (resp or {}).get('log_id') or 'item%03d' % n
        fname = safe_name(log_id)
        if os.path.exists(os.path.join(resp_dir, fname + '.json')):
            fname += '_%03d' % n
        dump(rec, os.path.join(resp_dir, fname + '.json'))
        if raw:
            raw_req = generic(item['req']) if item['req'] else None
            if raw_req and '4' in raw_req:
                raw_req['4'] = ['<redacted token>']
            dump({'request': raw_req,
                  'response': generic(item['res']) if item['res'] and 'response' in rec else None},
                 os.path.join(resp_dir, fname + '.raw.json'))
        n_written += 1
        if resp and gbc(resp):
            pages.append((item, resp, rec['checks']))

    # merge: dedupe by (conversation_id, server_message_id); keep the highest version
    convs = OrderedDict()
    for _, resp, _ in pages:
        for m in gbc(resp).get('messages', []):
            c = convs.setdefault(m.get('conversation_id'), {})
            key = m.get('server_message_id')
            old = c.get(key)
            if old is None or (m.get('version') or 0) >= (old.get('version') or 0):
                c[key] = m

    merged, lines, summaries = [], [], []
    for cid, by_id in convs.items():
        msgs = sorted(by_id.values(), key=sort_key)
        conv_pages = [(r, ch) for _, r, ch in pages
                      if any(m.get('conversation_id') == cid for m in gbc(r).get('messages', []))]
        s = summarize(cid, msgs, conv_pages)
        summaries.append(s)
        merged.append(OrderedDict([('conversation_id', cid), ('summary', s), ('messages', msgs)]))
        if len(convs) > 1:
            lines.append('=== conversation %s ===' % cid)
        lines += transcript_lines(msgs)

    dump({'conversations': merged}, os.path.join(out_dir, 'merged.json'))
    with open(os.path.join(out_dir, 'transcript.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')

    if not quiet:
        print('decoded %d item(s) -> %s' % (n_written, out_dir))
        for s in summaries:
            print_summary(s)
        for e in errors:
            print('ERROR', e)
        for w in sorted(set(WARNINGS)):
            print('WARN ', w)
    return summaries, errors


def summarize(cid, msgs, conv_pages):
    types = Counter(m.get('message_type') for m in msgs)
    times = [m['create_time_ms'] for m in msgs if isinstance(m.get('create_time_ms'), int)]
    idx = [m['index_in_conversation_v2'] for m in msgs if isinstance(m.get('index_in_conversation_v2'), int)]
    s = OrderedDict()
    s['conversation_id'] = cid
    s['message_count'] = len(msgs)
    s['type_counts'] = OrderedDict(('%s (%s)' % (t, MESSAGE_TYPES.get(t, 'unknown')), n)
                                   for t, n in types.most_common())
    s['time_range'] = [iso(min(times)), iso(max(times))] if times else None
    s['pages'] = len(conv_pages)
    s['all_bytes_consumed'] = all(ch.get('all_bytes_consumed') for _, ch in conv_pages)
    s['content_not_json'] = [x for _, ch in conv_pages for x in ch['content_not_json']]
    s['page_count_checks'] = [
        {'log_id': r.get('log_id'), 'count': ch.get('message_count'),
         'expected': ch.get('expected_from_cursor_info'), 'match': ch.get('count_matches_cursor_info')}
        for r, ch in conv_pages]
    cis = [gbc(r).get('cursor_info') or {} for r, _ in conv_pages]
    mins = [c['min_index_v2'] for c in cis if isinstance(c.get('min_index_v2'), int)]
    maxs = [c['max_index_v2'] for c in cis if isinstance(c.get('max_index_v2'), int)]
    if mins and maxs:
        expected = max(maxs) - min(mins) + 1
        s['merged_expected_from_cursor_info'] = expected
        s['merged_count_matches'] = expected == len(msgs)
        if idx and expected <= 1000000:
            s['missing_index_v2_count'] = len(set(range(min(mins), max(maxs) + 1)) - set(idx))
    # has_more as reported by the page that reached furthest back
    oldest = min(conv_pages, key=lambda p: (gbc(p[0]).get('cursor_info') or {}).get('min_index_v2') or 0)
    s['has_more_at_oldest_page'] = gbc(oldest[0]).get('has_more', False) if conv_pages else None
    s['next_cursor_at_oldest_page'] = gbc(oldest[0]).get('next_cursor') if conv_pages else None
    return s


def print_summary(s):
    print('\nconversation %s' % s['conversation_id'])
    print('  messages: %d over %d page(s)' % (s['message_count'], s['pages']))
    print('  types:    ' + ', '.join('%s=%d' % kv for kv in s['type_counts'].items()))
    if s['time_range']:
        print('  time:     %s .. %s' % tuple(s['time_range']))
    print('  has_more: %s (next_cursor %s)' % (s['has_more_at_oldest_page'], s['next_cursor_at_oldest_page']))
    print('  all bytes consumed: %s; content not JSON: %d' % (s['all_bytes_consumed'], len(s['content_not_json'])))
    bad = [c for c in s['page_count_checks'] if c['match'] is False]
    print('  per-page count vs cursor_info: %d/%d match' % (len(s['page_count_checks']) - len(bad), len(s['page_count_checks'])))
    for c in bad:
        print('    page %s: %s messages, cursor_info implies %s (deleted/recalled messages?)' % (c['log_id'], c['count'], c['expected']))
    if 'merged_count_matches' in s:
        print('  merged count vs cursor_info range: %d vs %d (%s)%s' % (
            s['message_count'], s['merged_expected_from_cursor_info'],
            'match' if s['merged_count_matches'] else 'MISMATCH',
            '; missing index_v2: %d' % s['missing_index_v2_count'] if 'missing_index_v2_count' in s else ''))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('inputs', nargs='+')
    ap.add_argument('-o', '--out', default='im_out', help='output directory (default: im_out)')
    ap.add_argument('--raw', action='store_true', help='also write <log_id>.raw.json with raw field numbers only')
    a = ap.parse_args(argv)
    _, errors = run(a.inputs, a.out, raw=a.raw)
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
