// Paste into the DevTools console of your logged-in douyin.com tab, then scroll the chat upward.
// Passive: it only copies bytes the page already sends/receives. Nothing is replayed or modified.
// Block-scoped with const/arrow functions only (no `var`/`function` declarations) so nothing
// leaks into or collides with the page's global scope, except the window.__im* names below.
{
  const IMD_PATH = '/v1/message/get_by_conversation';
  const imdWin = window;

  if (imdWin.__imDumpInstalled) {
    console.log('[imdump] already installed,', (imdWin.__imDumps || []).length, 'captured');
  } else {
    imdWin.__imDumpInstalled = true;
    imdWin.__imDumps = imdWin.__imDumps || [];

    const imdAbs = (u) => { try { return new URL(String(u), location.href).href; } catch (e) { return String(u); } };
    const imdMatch = (u) => typeof u === 'string' && u.indexOf(IMD_PATH) !== -1;

    const imdB64 = (buf) => {
      const u8 = buf instanceof Uint8Array ? buf : new Uint8Array(buf);
      let s = '';
      for (let i = 0; i < u8.length; i += 0x8000) s += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000));
      return btoa(s);
    };

    // Copy request bodies synchronously (the caller could reuse its buffer after send()).
    const imdSnap = (b) => {
      if (b == null) return null;
      if (b instanceof ArrayBuffer) return b.slice(0);
      if (ArrayBuffer.isView(b)) return b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength);
      return b;
    };
    const imdEnc = async (b) => {
      if (b == null) return null;
      if (b instanceof ArrayBuffer) return imdB64(b);
      if (b instanceof Blob) return imdB64(await b.arrayBuffer());
      return imdB64(new TextEncoder().encode(String(b)));
    };

    const imdPush = (rec) => {
      imdWin.__imDumps.push(rec);
      console.log('[imdump] #' + imdWin.__imDumps.length, rec.via, rec.status,
        rec.res ? Math.floor(rec.res.length * 3 / 4) + ' bytes' : rec.note);
    };

    // --- XMLHttpRequest ---
    const imdXP = XMLHttpRequest.prototype;
    const imdOrigOpen = imdXP.open;
    const imdOrigSend = imdXP.send;
    const imdXhrUrl = new WeakMap();

    imdXP.open = function (method, url) {
      try { imdXhrUrl.set(this, imdAbs(url)); } catch (e) {}
      return imdOrigOpen.apply(this, arguments);
    };

    imdXP.send = function (body) {
      const url = imdXhrUrl.get(this);
      if (imdMatch(url)) {
        const reqSnap = imdSnap(body);
        const ts = Date.now();
        this.addEventListener('loadend', () => {
          const rec = { url, ts, via: 'xhr', status: this.status, req: null, res: null };
          Promise.resolve()
            .then(() => imdEnc(reqSnap)).then((r) => { rec.req = r; })
            .then(() => {
              const r = this.response;
              if (r instanceof ArrayBuffer) rec.res = imdB64(r);
              else if (r instanceof Blob) return r.arrayBuffer().then((b) => { rec.res = imdB64(b); });
              else if (typeof r === 'string') {
                rec.res_text = r;
                rec.note = 'responseType was "' + this.responseType + '": text is lossy, use DevTools base64 instead';
              } else rec.note = 'no response body';
            })
            .catch((e) => { rec.note = 'capture error: ' + e; })
            .then(() => imdPush(rec));
        });
      }
      return imdOrigSend.apply(this, arguments);
    };

    // --- fetch (in case the SDK uses it) ---
    const imdOrigFetch = imdWin.fetch;
    imdWin.fetch = function (input, init) {
      const url = imdAbs(typeof input === 'string' || input instanceof URL ? input : (input && input.url));
      if (!imdMatch(url)) return imdOrigFetch.apply(this, arguments);
      const ts = Date.now();
      let reqP = Promise.resolve(null);
      try {
        if (init && init.body != null) reqP = imdEnc(imdSnap(init.body));
        else if (input instanceof Request) reqP = input.clone().arrayBuffer().then(imdB64);
      } catch (e) {}
      const p = imdOrigFetch.apply(this, arguments);
      p.then((resp) => {
        const rec = { url, ts, via: 'fetch', status: resp.status, req: null, res: null };
        Promise.all([reqP, resp.clone().arrayBuffer()])
          .then(([r, b]) => { rec.req = r; rec.res = imdB64(b); })
          .catch((e) => { rec.note = 'capture error: ' + e; })
          .then(() => imdPush(rec));
      }, () => {});
      return p;
    };

    // Save helper: downloads dumps.json (works even where `copy` is unavailable).
    imdWin.__imDumpSave = (name) => {
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([JSON.stringify(imdWin.__imDumps)], { type: 'application/json' }));
      a.download = name || 'dumps.json';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    };

    console.log('[imdump] installed. Scroll the chat up to page, then run ONE of:\n' +
      '  copy(JSON.stringify(__imDumps))   // clipboard -> paste into dumps.json\n' +
      '  __imDumpSave()                    // downloads dumps.json');
  }
}
