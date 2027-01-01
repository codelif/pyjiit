// ==UserScript==
// @name         pyjiit login
// @namespace    https://github.com/codelif/pyjiit
// @version      1.0.0
// @description  Signs in to the JIIT webportal with Google for a pyjiit program on this computer
// @license      MIT
// @homepageURL  https://github.com/codelif/pyjiit
// @updateURL    https://raw.githubusercontent.com/codelif/pyjiit/main/userscript/pyjiit-login.user.js
// @downloadURL  https://raw.githubusercontent.com/codelif/pyjiit/main/userscript/pyjiit-login.user.js
// @match        https://webportal.jiit.ac.in/studentportal/pyjiit-login*
// @include      https://webportal.jiit.ac.in:6011/studentportal/pyjiit-login*
// @run-at       document-end
// @noframes
// @connect      127.0.0.1
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_deleteValue
// @grant        window.close
// ==/UserScript==

// pyjiit opens /studentportal/pyjiit-login#port=…&key=…, a page the portal doesn't have.
// It is on the portal's origin though, which is all Google checks, so this script turns it
// into a sign-in page (like jportal-android's signin.html) and hands the portal's login
// response to the pyjiit program waiting on 127.0.0.1. It never runs on the real portal.

(() => {
  'use strict';

  const args = new URLSearchParams(location.hash.slice(1));
  const port = Number(args.get('port'));
  const key = args.get('key');
  history.replaceState(null, '', location.pathname); // keep the key out of the history

  document.title = 'pyjiit login';
  document.body.innerHTML = `
    <main style="font:16px system-ui,sans-serif;max-width:26rem;margin:18vh auto;padding:0 1rem;text-align:center;color:#1f2937">
      <h1 style="font-size:1.4rem">pyjiit login</h1>
      <p id="status" role="status"></p>
      <div id="button" style="display:flex;justify-content:center;min-height:44px"></div>
      <p><button id="other" hidden style="border:0;background:none;color:#4b5563;text-decoration:underline;cursor:pointer;font:inherit;font-size:.9rem">Use a different account</button></p>
    </main>`;
  document.documentElement.style.background = '#fff';
  const show = (text) => { document.getElementById('status').textContent = text; };

  if (!Number.isInteger(port) || port < 1 || port > 65535 || !key) {
    show('Nothing is waiting for this sign-in. Start it from your program with google_login().');
    return;
  }

  // Google's library and its callbacks live in the page's world, which not every userscript
  // manager lets us share objects with. So that half runs as a plain page script and talks
  // to this half in messages.
  const channel = crypto.randomUUID();
  function pageScript(channel, hint, choose) {
    const send = (type, data) => window.postMessage({ channel, type, data }, location.origin);
    const json = { 'Content-Type': 'application/json', Accept: 'application/json, text/plain, */*' };
    const API = 'https://webportal.jiit.ac.in:6011/StudentPortalAPI';

    const loadConfig = async () => {
      // without the (empty) bearer the portal answers 200 with no body
      const res = await fetch(API + '/token/getlogoClientWise', { headers: { ...json, Authorization: 'Bearer' } });
      const config = (await res.json()).response;
      if (config.loadGoogleButtonShow !== 'Y' || !config.loadGoogleClientId) throw new Error('switched off');
      return config;
    };
    const loadGoogle = () => new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = 'https://accounts.google.com/gsi/client';
      script.onload = () => (window.google?.accounts?.id ? resolve(window.google.accounts.id) : reject(new Error()));
      script.onerror = reject;
      document.head.append(script);
    });

    let busy = false;
    async function exchange(config, credential) {
      if (busy) return; // the silent sign-in and the button can both answer
      busy = true;
      send('exchanging');
      try {
        const res = await fetch(config.URLapiBase, {
          method: 'POST',
          headers: json,
          body: JSON.stringify({ googleToken: credential, modulename: 'studentportal' }),
        });
        const text = await res.text();
        let body = null;
        try { body = JSON.parse(text); } catch {}
        if (body?.status?.responseStatus !== 'Success') {
          const why = (body?.status?.errors ?? []).filter(Boolean).join('; ');
          send('refused', why);
        } else {
          let email = '';
          try {
            email = JSON.parse(atob(credential.split('.')[1].replace(/-/g, '+').replace(/_/g, '/'))).email ?? '';
          } catch {}
          send('response', { text, email });
        }
      } catch {
        send('failed', "Can't reach the portal to finish signing in. Try again.");
      } finally {
        busy = false;
      }
    }

    (async () => {
      let config, id;
      try { config = await loadConfig(); } catch {
        return send('failed', "Can't load the portal's sign-in settings. Reload to try again.");
      }
      try { id = await loadGoogle(); } catch {
        return send('failed', "Google sign-in didn't load. An ad or tracker blocker may be stopping accounts.google.com.");
      }
      id.initialize({
        client_id: config.loadGoogleClientId,
        callback: (r) => exchange(config, r.credential),
        ux_mode: 'popup',
        auto_select: !choose, // no click if Google knows which account it is
        ...(hint && { login_hint: hint }), // and with several accounts, this tells it
        itp_support: true,
        cancel_on_tap_outside: false,
        use_fedcm_for_prompt: true, // the only way Chrome still allows this
      });
      // The button is there from the start: browsers don't reliably say when a silent
      // sign-in isn't going to happen, so nothing may depend on hearing about it.
      id.renderButton(document.getElementById('button'), {
        theme: 'outline', size: 'large', shape: 'pill', text: 'continue_with', width: 280,
      });
      if (choose) id.disableAutoSelect();
      else id.prompt();
      send('ready');
    })();
  }

  let delivered = false;
  function deliver({ text, email }) {
    show('Handing the session to your program…');
    const failed = (why) => show(`Your program didn't take the session: ${why}`);
    GM_xmlhttpRequest({
      method: 'POST',
      url: `http://127.0.0.1:${port}/login`,
      headers: { 'Content-Type': 'application/json', 'X-Pyjiit-Key': key },
      data: text,
      anonymous: true,
      timeout: 15000,
      onload: (res) => {
        if (res.status !== 200) return failed(res.responseText || `HTTP ${res.status}`);
        delivered = true;
        if (email) GM_setValue('account', email);
        GM_deleteValue('choose');
        document.getElementById('button').remove();
        document.getElementById('other').hidden = true;
        show('Signed in. You can close this tab.');
        setTimeout(() => window.close(), 800);
      },
      onerror: () => failed('nothing is listening any more. Run it again.'),
      ontimeout: () => failed('it did not answer.'),
    });
  }

  // set when the last account was wrong, so a silent sign-in can't pick it again
  const choose = GM_getValue('choose', false);
  const chooseAccount = () => { GM_deleteValue('account'); GM_setValue('choose', true); };
  const account = GM_getValue('account', '');
  window.addEventListener('message', (event) => {
    const message = event.data;
    if (event.origin !== location.origin || message?.channel !== channel || delivered) return;
    if (message.type === 'ready') {
      setTimeout(() => {
        if (document.getElementById('status').textContent === 'Signing in…') {
          show('Google needs a click this time.');
        }
      }, 6000);
    } else if (message.type === 'exchanging') {
      show('Signing in to the portal…');
    } else if (message.type === 'response') {
      deliver(message.data);
    } else if (message.type === 'refused') {
      chooseAccount(); // most likely one the portal doesn't know
      show(`The portal didn't accept this Google account${message.data ? ` (${message.data})` : ''}. Use your college account.`);
    } else if (message.type === 'failed') {
      show(message.data);
    }
  });

  if (account) {
    const other = document.getElementById('other');
    other.hidden = false;
    other.addEventListener('click', () => {
      chooseAccount();
      location.hash = args; // reload() drops the arguments we removed above
      location.reload();
    });
  }

  show(choose ? 'Choose your college account.' : 'Signing in…');
  const script = document.createElement('script');
  script.textContent = `(${pageScript})(${JSON.stringify(channel)}, ${JSON.stringify(account).replace(/</g, '\\u003c')}, ${choose})`;
  document.head.append(script);
  script.remove();
})();
