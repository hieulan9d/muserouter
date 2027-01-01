"""DOM selectors and in-page scripts for the muse.ai web client.

All knowledge about the page structure lives here. When muse.ai ships a UI
change, this is normally the only file that needs updating. Scripts return
JSON-serialisable values and never throw (errors are reported in the payload).
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

INPUT = "textarea"
AGENT_BUBBLE = 'div[class*="hatch-agent-bubble-bg"]'
ATTACHMENT = '[data-testid^="hatch-chat-attachment-presentation-"]'
STOP_BUTTON = 'button[aria-label*="Stop" i]'
# The agent asks before acting on the user's behalf (e.g. uploading the result to
# muse.ai/files as a public link). Nobody answers it here, so it would block for minutes.
APPROVAL_CARD = '[data-testid="hatch-inline-approval-card"]'
FILE_INPUT = 'input[type="file"]'

# Observation only: visible, explicitly labelled controls local to the fresh
# composer. No opening menus, reading history, or returning arbitrary strings.
# A closed menu with "Auto" selected is NOT proof that no other model exists.
MEDIA_CONTROLS = r"""(() => {
  if (!['https://muse.ai','https://www.muse.ai'].includes(location.origin) ||
      location.pathname !== '/thread/new') return null;
  const visible = n => !!n && n.getClientRects().length > 0 &&
    getComputedStyle(n).visibility !== 'hidden' && !n.closest('[hidden],[aria-hidden=true]');
  const usable = n => !n.matches(':disabled,[readonly],[aria-disabled="true"]');
  const composers = [...document.querySelectorAll('textarea')].filter(n => visible(n) && usable(n));
  if (composers.length !== 1) return null;
  const ta = composers[0];
  const scope = ta.closest('form,[role="form"]') || ta.parentElement;
  if (!scope || scope === document.body) return null;
  const models = new Set(), ratios = new Set(), durations = new Set(), fileInputs = new Set();
  let autoOnly = false;
  const text = n => (n.innerText || n.textContent || '').trim().replace(/\s+/g,' ');
  const model = value => {
    if (/^muse[ -]image[ -]2(?:\.0)?$/i.test(value)) models.add('muse-image-2.0');
    if (/^muse[ -]video[ -]2(?:\.0)?$/i.test(value)) models.add('muse-video-2.0');
  };
  for (const el of scope.querySelectorAll('select,button,[role="combobox"],[role="radio"]')) {
    if (!visible(el) || !usable(el)) continue;
    const label = (el.getAttribute('aria-label') || el.getAttribute('name') ||
      (el.labels && el.labels.length === 1 && text(el.labels[0])) || '').trim();
    const native = el.tagName === 'SELECT';
    const values = native ? [...el.options].filter(n => usable(n) && !n.hidden).map(text) : [text(el)];
    if (/^(model|choose model|select model|mô hình|chọn mô hình)$/i.test(label)) {
      values.forEach(model);
      if (native && values.length === 1 && /^auto$/i.test(values[0])) autoOnly = true;
    } else if (!native) {
      model(text(el));
    }
    if (/^(duration|seconds|thời lượng)$/i.test(label)) {
      for (const v of values) {
        const m = /^(\d{1,2})(?:\s*(?:s|sec|seconds?|giây))?$/i.exec(v);
        if (m && Number(m[1]) >= 4 && Number(m[1]) <= 30) durations.add(Number(m[1]));
      }
    }
    if (/^(aspect ratio|ratio|tỷ lệ|tỉ lệ)$/i.test(label))
      values.forEach(v => { if (/^(9:16|16:9|1:1|4:3|3:4|21:9)$/.test(v)) ratios.add(v); });
  }
  for (const input of scope.querySelectorAll('input[type="file"]')) {
    if (!usable(input)) continue;
    for (const value of (input.accept || '').toLowerCase().split(',')) {
      const match = /^(image|video|audio)\//.exec(value.trim());
      if (match) fileInputs.add(match[1]);
    }
  }
  return {composer:true,models:[...models],autoOnly:autoOnly && models.size === 0,
          durations:[...durations],ratios:[...ratios],fileInputs:[...fileInputs]};
})()"""

# Return only an opaque thread id, never links, query strings or page text.
# A thread id cannot be used as a verified generation id for reconciliation.
MEDIA_THREAD_ID = r"""(() => {
  if (!['https://muse.ai','https://www.muse.ai'].includes(location.origin)) return null;
  const match = /^\/thread\/([A-Za-z0-9_-]{1,128})\/?$/.exec(location.pathname);
  return match && match[1] !== 'new' ? match[1] : null;
})()"""

# Never enter a name or accept account setup on someone's behalf. Match only
# the actual visible blocking form, never a message discussing that screen.
PROFILE_REQUIRED = r"""(() => {
  if (!['https://muse.ai','https://www.muse.ai'].includes(location.origin)) return false;
  const visible = n => !!n && n.getClientRects().length > 0 && getComputedStyle(n).visibility !== 'hidden';
  return [...document.querySelectorAll('[role=dialog],[aria-modal=true],dialog[open]')].some(d => {
    if (!visible(d) || !/(add your full name|first and last name|thêm họ và tên)/i.test(d.innerText || '')) return false;
    const fields = [...d.querySelectorAll('input')].filter(n => visible(n) && !n.disabled);
    return fields.length >= 2 && [...d.querySelectorAll('button,[role=button]')]
      .some(n => visible(n) && /^(continue|tiếp tục)$/i.test((n.innerText || '').trim()));
  });
})()"""

# Ignore incidental "log in" text in a conversation or sidebar.
LOGIN_REQUIRED = r"""(() => {
  if (!['https://muse.ai','https://www.muse.ai'].includes(location.origin) ||
      !['/login','/signin','/sign-in','/auth/login','/'].includes(location.pathname)) return false;
  const visible = n => !!n && n.getClientRects().length > 0 && getComputedStyle(n).visibility !== 'hidden';
  return ![...document.querySelectorAll('textarea,[role=textbox],[contenteditable=true]')].some(visible) &&
    [...document.querySelectorAll('button,a')].some(n => visible(n) &&
      /^(sign in|log in|continue with google|đăng nhập|tiếp tục với google)$/i.test((n.innerText || '').trim()));
})()"""
QUOTA_HINTS = (
    "out of credits", "usage limit", "limit reached", "token limit",
    "weekly limit", "weekly quota", "weekly video", "video limit", "video quota",
    "video_daily_budget_exhausted", "video_limit_reached", "last 7 days", "7 ngày",
    "quota exceeded", "out of quota",
    "reached your limit", "hit your limit", "giới hạn tuần", "giới hạn hàng tuần",
    "giới hạn tạo video", "giới hạn video", "hết hạn mức", "hết lượt", "đạt giới hạn", "vượt giới hạn",
)
STALL_HINTS = ("Still sending", "Connecting...")


def q(value: str) -> str:
    """JSON-quote a Python string for safe interpolation into JS."""
    return json.dumps(value)


PAGE_STATE = f"""(() => {{
  if (!['https://muse.ai','https://www.muse.ai'].includes(location.origin)) return {{ready:false}};
  const body = document.body ? document.body.innerText : '';
  const hydration = document.querySelector('[data-hatch-shell-hydration-state]');
  const input = document.querySelector({q(INPUT)});
  const profileRequired = {PROFILE_REQUIRED};
  const loginRequired = {LOGIN_REQUIRED};
  return {{
    ready: !profileRequired && !loginRequired && document.readyState === 'complete' && !!document.querySelector({q(INPUT)})
           && (!hydration || hydration.getAttribute('data-hatch-shell-hydration-state') === 'hydrated')
           && !body.includes('Connecting...'),
    hasInput: !!input,
    inputEnabled: !!input && !input.matches(':disabled,[aria-disabled="true"]'),
    readyState: document.readyState,
    hydration: !hydration ? 'absent' : hydration.getAttribute('data-hatch-shell-hydration-state') === 'hydrated' ? 'hydrated' : 'pending',
    connecting: body.includes('Connecting...'),
    path: location.pathname,
    profileRequired, loginRequired,
  }};
}})()"""

# Read-only companion to PAGE_STATE. Do not return text, full URLs,
# identifiers or arbitrary DOM values.
PROBE_SNAPSHOT = r"""(() => {
  const u = location;
  if (!['https://muse.ai', 'https://www.muse.ai'].includes(u.origin)) return {host:'',path:''};
  const visible = n => !!n && !!n.getClientRects().length && getComputedStyle(n).visibility !== 'hidden';
  const exact = /^(sign in|log in|continue with google|đăng nhập|tiếp tục với google)$/i;
  const account = [...document.querySelectorAll('button,a')].some(
    n => visible(n) && exact.test((n.innerText || '').trim()));
  const challenge = [...document.querySelectorAll('iframe[src]')].some(n =>
    visible(n) && /^https:\/\/(challenges\.cloudflare\.com|www\.google\.com)\/(?:cdn-cgi\/challenge|recaptcha\/(?:api2|enterprise)\/bframe)/i.test(n.src));
  const target = document.querySelector(INPUT_SELECTOR);
  const alternatives = [...document.querySelectorAll('textarea,[role="textbox"],[contenteditable="true"]')]
    .filter(n => n !== target && visible(n));
  const safePaths = ['/thread/new','/login','/signin','/sign-in','/auth/login','/'];
  return {host:u.hostname,path:safePaths.includes(u.pathname) ? u.pathname : '',account,challenge,
          targetVisible:visible(target),targetEditable:!!target&&!target.matches(':disabled,[readonly],[aria-disabled="true"]'),
          alternatives:Math.min(5,alternatives.length)};
})()""".replace("INPUT_SELECTOR", q(INPUT))

# Open a blank thread through the page's own Next.js router. A full Page.navigate
# reloads the app, and the first reply on a reloaded page waits for the workspace
# connection to be re-established. Returns false when the router is not available.
SOFT_NEW_THREAD = """(() => {
  if (!['https://muse.ai','https://www.muse.ai'].includes(location.origin)) return false;
  const router = window.next && window.next.router;
  if (!router || typeof router.push !== 'function') return false;
  router.push('/thread/new');
  return true;
})()"""

# The soft navigation has landed: a ready, empty /thread/new page.
FRESH_THREAD = f"""(() => {{
  const page = {PAGE_STATE};
  return page.ready && page.path === '/thread/new'
         && document.querySelectorAll({q(AGENT_BUBBLE)}).length === 0;
}})()"""

# Snapshot of the conversation used to detect new output after sending.
CHAT_STATE = f"""(() => {{
  const scrollers = [...document.querySelectorAll('*')].filter(e => {{
    const s = getComputedStyle(e);
    return (s.overflowY === 'auto' || s.overflowY === 'scroll') && e.scrollHeight > e.clientHeight + 50;
  }});
  scrollers.forEach(e => {{ e.scrollTop = e.scrollHeight; }});
  const bubbles = [...document.querySelectorAll({q(AGENT_BUBBLE)})];
  const last = bubbles.length ? (bubbles[bubbles.length - 1].innerText || '').trim() : '';
  const lastHtml = bubbles.length ? (bubbles[bubbles.length - 1].innerHTML || '') : '';
  const atts = [...document.querySelectorAll({q(ATTACHMENT)})].map(a => {{
    const v = a.querySelector('video'), i = a.querySelector('img');
    const wrap = a.querySelector('[data-hatch-video-wrapper]');
    const m = v || i;
    return {{
      tid: a.getAttribute('data-testid') || '',
      kind: v ? 'video' : (i ? 'image' : 'unknown'),
      src: m ? (m.currentSrc || m.src || '') : '',
      w: m ? (m.videoWidth || m.naturalWidth || 0) : 0,
      h: m ? (m.videoHeight || m.naturalHeight || 0) : 0,
      lazyVideo: !v && !!wrap,
    }};
  }});
  const tail = document.body ? document.body.innerText.slice(-600) : '';
  const visible = e => e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const subagentWorking = [...document.querySelectorAll('[role=progressbar],[aria-busy=true],.animate-spin')]
    .some(e => visible(e) && !e.closest('form'));
  return {{ agentCount: bubbles.length, lastText: last, lastHtml, threadId: {MEDIA_THREAD_ID},
            profileRequired: {PROFILE_REQUIRED},
            generating: !!document.querySelector({q(STOP_BUTTON)}),
            subagentWorking,
            approval: !!document.querySelector({q(APPROVAL_CARD)}),
            attachments: atts, tail }};
}})()"""


def open_video_card(index: int) -> str:
    """Click a lazy-loaded video attachment card to mount its lightbox <video>."""
    return f"""(() => {{
  const a = document.querySelectorAll({q(ATTACHMENT)})[{int(index)}];
  const btn = a && (a.querySelector('[data-hatch-video-wrapper]') || a.querySelector('[role=button]') || a);
  if (!btn) return false;
  btn.click();
  return true;
}})()"""


DIALOG_VIDEO = """(() => {
  for (const d of document.querySelectorAll('[role=dialog],[aria-modal=true]')) {
    const vids = [...d.querySelectorAll('video')];
    const ready = vids.find(v => (v.currentSrc || v.src) && (v.videoWidth > 0 || v.readyState >= 1));
    const v = ready || vids.find(x => !!(x.currentSrc || x.src));
    if (v) {
      return {
        src: v.currentSrc || v.src || '',
        w: v.videoWidth || 0,
        h: v.videoHeight || 0,
        ready: v.readyState || 0,
      };
    }
  }
  return null;
})()"""


CLOSE_DIALOG = """(() => {
  const btn = document.querySelector(
    '[role=dialog] button[aria-label="Close" i], [aria-modal=true] button[aria-label="Close" i]'
  );
  if (!btn) return false;
  btn.click();
  return true;
})()"""




DIAGNOSE_ATTACHMENTS = f"""(() => {{
  const nodes = [...document.querySelectorAll({q(ATTACHMENT)})].slice(-2);
  return nodes.map(n => (n.outerHTML || '').slice(0, 600)).join('\\n---\\n');
}})()"""


# Click "Deny" on every pending approval card; the agent then carries on without
# the action (and the result stays private instead of becoming a public link).
DENY_APPROVALS = f"""(() => {{
  const denied = [];
  for (const card of document.querySelectorAll({q(APPROVAL_CARD)})) {{
    const btn = [...card.querySelectorAll('button,[role=button]')]
      .find(b => /^(deny|decline|reject|don.t allow)$/i.test((b.innerText || '').trim()));
    if (btn && !btn.disabled) {{
      btn.click();
      denied.push(card.getAttribute('aria-label') || 'approval request');
    }}
  }}
  return denied;
}})()"""


# Media links that the assistant delivered as a text bubble / anchor / <video>
# element rather than as an inline attachment presentation. Scans the last agent
# bubble for every candidate URL (anchor hrefs, media element srcs incl. blob:,
# and bare URLs in the text) and returns the bubble HTML for diagnostics.
LAST_BUBBLE_MEDIA = f"""(() => {{
  const bubbles = [...document.querySelectorAll({q(AGENT_BUBBLE)})];
  const b = bubbles.length ? bubbles[bubbles.length - 1] : null;
  if (!b) return {{ links: [], html: '' }};
  const urls = [];
  const push = (u) => {{ if (u && !urls.includes(u)) urls.push(u); }};
  b.querySelectorAll('video, source').forEach(m => push(m.currentSrc || m.src || ''));
  b.querySelectorAll('a[href]').forEach(a => push(a.href || ''));
  b.querySelectorAll('img').forEach(m => push(m.currentSrc || m.src || ''));
  const text = b.innerText || '';
  const re = /https?:\\/\\/[^\\s)<>"']+/g;
  let mm; while ((mm = re.exec(text))) push(mm[0]);
  return {{ links: urls, html: (b.outerHTML || '').slice(0, 2000) }};
}})()"""


def fill_input(text: str) -> str:
    """Set the textarea value through the native setter so React picks it up."""
    return f"""(() => {{
  if (!['https://muse.ai','https://www.muse.ai'].includes(location.origin)) return {{ok:false,err:'wrong-origin'}};
  if ({PROFILE_REQUIRED}) return {{ ok: false, err: 'profile-required' }};
  const ta = document.querySelector({q(INPUT)});
  if (!ta) return {{ ok: false, err: 'no-input' }};
  ta.focus();
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
  const expected = {q(text)}.replace(/\\r\\n?/g, '\\n');
  setter.call(ta, expected);
  ta.dispatchEvent(new Event('input', {{ bubbles: true }}));
  return {{ ok: true, matches: ta.value === expected,
            len: ta.value.length, expectedLen: expected.length }};
}})()"""


CLICK_SEND = """(() => {
  if (!['https://muse.ai','https://www.muse.ai'].includes(location.origin)) return 'wrong-origin';
  if (PROFILE_BLOCK) return 'profile-required';
  const btn = [...document.querySelectorAll('button,[role=button]')]
    .filter(b => b.offsetParent !== null)
    .find(b => /send|发送|發送|submit/i.test((b.getAttribute('aria-label') || '') + ' ' + (b.getAttribute('data-testid') || '')));
  if (!btn) return 'missing';
  if (btn.disabled) return 'disabled';
  btn.click();
  return 'clicked';
})()""".replace("PROFILE_BLOCK", PROFILE_REQUIRED)

INPUT_EMPTY = f"!(document.querySelector({q(INPUT)}) || {{value: ''}}).value"


# Count rendered attachment controls, never input.files (the local selection).
# Limit the search to the composer so an earlier assistant result cannot count.
COMPOSER_FILES = r"""(() => {
  if (!['https://muse.ai','https://www.muse.ai'].includes(location.origin)) return null;
  const visible = el => el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
  const inputs = [...document.querySelectorAll('textarea')].filter(visible);
  if (inputs.length !== 1) return null;
  let root = inputs[0].parentElement;
  for (let depth=0; root && root !== document.body && depth < 10; depth++,root=root.parentElement) {
    if (root.querySelector('[data-testid^="hatch-chat-attachment-presentation-"],[class*="hatch-agent-bubble-bg"]')) break;
    const remove = [...root.querySelectorAll('button,[role=button]')].filter(b =>
      visible(b) && /^(?:remove|delete|gỡ|xóa|xoá|移除|删除)(?:$|[ _-](?:file|attachment|image|audio|video|photo|tệp|ảnh|input_))/i.test(
        (b.getAttribute('aria-label') || b.title || b.getAttribute('data-testid') || '').trim()));
    if (!remove.length) continue;
    const busy = [...root.querySelectorAll('[role=progressbar],[aria-busy=true]')].some(visible);
    const error = [...root.querySelectorAll('[role=alert],[data-state=error]')].some(visible);
    return {count:remove.length, busy, error};
  }
  return {count:0};
})()"""


def guarded_send(count: int) -> str:
    """Check again in the same JS turn that clicks. Never fall back to Enter."""
    return CLICK_SEND.replace("btn.click();", f"""
      const files = {COMPOSER_FILES};
      if (!files || files.error || files.count !== {int(count)}) return 'missing-files';
      if (files.busy) return 'disabled';
      btn.click();""")


def attach_file(b64: str, mime: str, filename: str) -> str:
    return f"""(() => {{
  try {{
    if (!['https://muse.ai','https://www.muse.ai'].includes(location.origin)) return {{ok:false,err:'wrong-origin'}};
    if ({PROFILE_REQUIRED}) return {{ok:false,err:'profile-required'}};
    const input = document.querySelector({q(FILE_INPUT)});
    if (!input) return {{ ok: false, err: 'no-file-input' }};
    const bin = atob({q(b64)});
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    const dt = new DataTransfer();
    dt.items.add(new File([bytes], {q(filename)}, {{ type: {q(mime)} }}));
    input.files = dt.files;
    input.dispatchEvent(new Event('change', {{ bubbles: true }}));
    return {{ ok: true }};
  }} catch (e) {{ return {{ ok: false, err: String(e) }}; }}
}})()"""


def fetch_as_base64(url: str, origin: str, limit: int) -> str:
    """Bound decoded bytes in-page too; never follow a new, unverified origin."""
    return rf"""(async () => {{
  try {{
    const u = new URL({q(url)});
    if (!['https://muse.ai','https://www.muse.ai'].includes(location.origin) ||
        u.origin !== {q(origin)} || (u.protocol === 'blob:' && u.origin !== location.origin))
      return {{ok:false}};
    const r = await fetch(u, {{redirect:'error',referrerPolicy:'no-referrer',credentials:'same-origin'}});
    const limit = {int(limit)};
    if (r.status !== 200 || r.redirected || !r.body ||
        Number(r.headers.get('content-length') || 0) > limit) {{
      if (r.body) await r.body.cancel();
      return {{ok:false}};
    }}
    const reader = r.body.getReader(), parts = [];
    let size = 0, carry = '';
    while (true) {{
      const {{done,value}} = await reader.read();
      if (done) break;
      size += value.length;
      if (size > limit) {{ await reader.cancel(); return {{ok:false}}; }}
      for (let i=0; i<value.length; i+=24576) {{
        const s = carry + String.fromCharCode.apply(null, value.subarray(i,i+24576));
        const cut = s.length - s.length % 3;
        parts.push(btoa(s.slice(0,cut)));
        carry = s.slice(cut);
      }}
    }}
    if (carry) parts.push(btoa(carry));
    const mime = (r.headers.get('content-type') || '').split(';')[0].trim().toLowerCase();
    return {{ok:size>0, mime:/^(image|video)\/[a-z0-9.+-]+$/.test(mime) ? mime : '', b64:parts.join('')}};
  }} catch {{ return {{ok:false}}; }}
}})()"""


# ---------------------------------------------------------------- quota
# The quota lives in the dock's Settings menu -> Settings -> General -> Usage:
#   Usage / Free plan / Weekly limit resets on Sep 30 / 1% used /
#   Additional tokens / Never expires / 0% used (2B tokens left) / Language
# Labels are matched in English, simplified and traditional Chinese.
SETTINGS_LABELS = ("Settings", "設定", "设置", "Cài đặt")
SETTINGS_DOCK = '[data-testid="hatch-dock-more"]'

_VISIBLE = ("const visible = e => e.getClientRects().length > 0"
            " && getComputedStyle(e).visibility !== 'hidden';")
_CENTER = ("if (!b) return null; const r = b.getBoundingClientRect();"
           " return {x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)};")

# Centre of the dock's Settings ("more") button, or null.
QUOTA_SETTINGS_ENTRY = f"""(() => {{
  {_VISIBLE}
  const labels = {json.dumps(list(SETTINGS_LABELS), ensure_ascii=False)};
  const b = [...document.querySelectorAll({q(SETTINGS_DOCK)})].find(visible)
    || [...document.querySelectorAll('button,[role=button]')].find(e =>
         visible(e) && labels.includes((e.getAttribute('aria-label') || '').trim()));
  {_CENTER}
}})()"""

# Centre of the "Settings" item in the menu that entry opens, or null. Items can
# carry a shortcut suffix (e.g. "設定Ctrl+,"), so a child with the exact label counts.
QUOTA_MENU_ITEM = f"""(() => {{
  {_VISIBLE}
  const labels = {json.dumps(list(SETTINGS_LABELS), ensure_ascii=False)};
  const exact = e => labels.includes((e.textContent || '').trim());
  const b = [...document.querySelectorAll('[role=menuitem]')].find(e =>
      visible(e) && (exact(e) || [...e.querySelectorAll('span,div')].some(exact)))
    || [...document.querySelectorAll('[role=menu] button,[role=menu] span,[role=menu] div')]
         .find(e => visible(e) && exact(e));
  {_CENTER}
}})()"""

# Text of the visible settings dialog ('' when none is open).
QUOTA_DIALOG_TEXT = """(() => {
  const d = [...document.querySelectorAll('[role=dialog],[aria-modal=true]')]
    .find(e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden');
  return d ? (d.innerText || '') : '';
})()"""

# Best-effort read of Muse's task/subagent error detail modal (e.g. "Error code: integrity_check_failed").
# Only called AFTER a media generation failure is already confirmed; always closes any modal it opens.
READ_MUSE_ERROR_DETAIL = """(async () => {
  try {
    const visible = e => e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
    const sleep = ms => new Promise(r => setTimeout(r, ms));
    const hasStructuredCode = t => /error\\s*code|mã\\s*lỗi|kind\\s*[:=]|integrity_check_failed|outcome_unknown|video_daily_budget_exhausted|video_limit_reached|quota_exceeded|service_overloaded|model_overloaded|overloaded_error/i.test(t || '');
    const hasCode = t => hasStructuredCode(t) || /media\\.generate_|weekly\\s*(?:video\\s*)?limit|video\\s*limit|last\\s+7\\s+days|out\\s*of\\s*(?:credits|quota)|service\\s+(?:is|was)\\s+(?:overloaded|busy|unavailable)|generation\\s+(?:is|was)\\s+(?:busy|overloaded|unavailable)|overloaded|quá\\s*tải|đang\\s*bận|giới\\s*hạn|hạn\\s*mức|hết\\s*lượt/i.test(t || '');
    const getDialog = () => [...document.querySelectorAll('[role=dialog],[aria-modal=true]')].find(visible);

    const bodyText = document.body ? (document.body.innerText || '') : '';
    if (hasStructuredCode(bodyText)) return bodyText.slice(-3000);

    let dlg = getDialog();
    let opened = false;
    if (!dlg) {
      const btns = [...document.querySelectorAll('button,[role=button]')].filter(visible);
      const failCard = btns.filter(b => {
        const t = (b.innerText || '').trim();
        return t.length >= 6 && t.length <= 240
          && /(?:failed|retry|blocked|overloaded|quá\\s*tải|thất bại|không tạo được|error|(?:generate|recreate|create) .*video|tạo video)/i.test(t)
          && !/(?:send|gửi|stop|dừng|settings|cài đặt|new chat|đoạn chat mới|call|gọi|invite|mời)/i.test(t);
      });
      const target = failCard.find(b => /(?:failed|retry|blocked|overloaded|quá\\s*tải|thất bại|error)/i.test(b.innerText || ''))
        || failCard[failCard.length - 1];
      if (!target) return '';
      target.click();
      opened = true;
      for (let i = 0; i < 6; i++) {
        await sleep(100);
        dlg = getDialog();
        if (dlg) break;
      }
    }
    if (!dlg) return '';

    const initialText = dlg.innerText || '';
    let text = initialText;
    if (!hasStructuredCode(text)) {
      const steps = [...dlg.querySelectorAll('button,[role=button],li,div')].filter(e => {
        if (!visible(e)) return false;
        const t = (e.innerText || '').trim();
        return t.length >= 4 && t.length <= 140
          && /(?:failed|thất\\s*bại|vượt\\s*giới\\s*hạn|hết\\s*lượt|limit|overload|quá\\s*tải|error|lỗi|blocked)/i.test(t)
          && !/\\n/.test(t);
      });
      const step = steps[steps.length - 1];
      if (step) {
        step.click();
        await sleep(300);
        const stepText = dlg.innerText || '';
        text = hasStructuredCode(stepText)
          ? stepText
          : (stepText && stepText !== initialText ? (stepText + '\\n' + initialText) : (stepText || initialText));
      }
    }

    if (opened) {
      const closeBtn = [...dlg.querySelectorAll('button,[role=button]')].find(b =>
        visible(b) && (/(?:close|đóng)/i.test(b.getAttribute('aria-label') || '') || (b.innerText || '').trim() === '×'));
      if (closeBtn) closeBtn.click();
      else document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
    }
    return text.slice(0, 3000);
  } catch {
    return '';
  }
})()"""

_USAGE_HEADINGS = ("usage", "用量", "使用量", "mức sử dụng")
_LANGUAGE_HEADINGS = ("language", "语言", "語言", "ngôn ngữ")
_PLAN = re.compile(r"(?:\bplan\b|計劃|计划|方案|\bgói\b)", re.IGNORECASE)
_RESET_EN = re.compile(r"Weekly limit resets? on ([^\n]+)", re.IGNORECASE)
_RESET_ZH = re.compile(r"(?:每(?:週|周|星期)|週|周)(?:上限|限額|限额|額度|额度)"
                       r"(?:會|会|將|将)?(?:於|于|在)\s*([^\n]*?)\s*(?:重設|重置)\b")
_RESET_VI = re.compile(r"Giới hạn hàng tuần sẽ đặt lại vào\s+([^\n]+)", re.IGNORECASE)
_EXTRA = re.compile(r"^(?:(?:Additional|Extra)\s+tokens|Token bổ sung|(?:額外|额外)(?:的)?"
                    r"(?:符元|符記|代幣|代币|令牌|憑證|凭证|tokens))", re.IGNORECASE)
_PCT_USED = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*(?:used|已用|已使用)", re.IGNORECASE)
_USED_PCT = re.compile(r"(?:已(?:使)?用|Đã dùng)\s*(\d+(?:\.\d+)?)\s*%", re.IGNORECASE)


def _used_pct(line: str) -> float | None:
    m = _PCT_USED.search(line) or _USED_PCT.search(line)
    if not m:
        return None
    value = float(m.group(1))
    return value if 0 <= value <= 100 else None


def _usage_section(text: str | None) -> list[str]:
    """Return the dialog lines between the Usage and Language headings."""
    normalized = unicodedata.normalize("NFKC", text or "")
    lines = [ln.strip() for ln in normalized.splitlines() if ln.strip()]
    start = next((i + 1 for i, ln in enumerate(lines) if ln.lower() in _USAGE_HEADINGS), 0)
    lines = lines[start:]
    end = next((i for i, ln in enumerate(lines) if ln.lower() in _LANGUAGE_HEADINGS), len(lines))
    return lines[:end]


def _extra_tokens_left(lines: list[str]) -> str | None:
    """Extract the leftover 'additional tokens' reading from a line list."""
    for ln in lines:
        if m := re.search(r"\(([^)]+)\)", ln):
            return m.group(1).strip()
        if _used_pct(ln) is not None:
            continue
        if re.search(r"\b\d+[A-Z]?\s+(?:tokens?|令牌|憑證|代幣)"
                     r"(?:\s+(?:left|remaining))?\b", ln, re.IGNORECASE):
            return ln.strip()
    return None


def parse_usage_text(text: str | None) -> dict[str, Any]:
    """Parse the settings dialog's Usage section (English / zh-CN / zh-TW).

    Returns ``plan``, ``weekly_used_pct``, ``resets_at``, ``extra_left`` (each None when
    absent) and ``found``, which is True only when the weekly usage percentage was
    read: a plan label alone, or only the extra-token line, is not a quota reading."""
    lines = _usage_section(text)
    joined = "\n".join(lines)

    out: dict[str, Any] = {"plan": None, "weekly_used_pct": None, "resets_at": None,
                           "extra_left": None}
    out["plan"] = next((ln for ln in lines if _PLAN.search(ln)), None)
    if reset := (_RESET_EN.search(joined) or _RESET_ZH.search(joined) or _RESET_VI.search(joined)):
        out["resets_at"] = reset.group(1).strip()
    extra_at = next((i for i, ln in enumerate(lines) if _EXTRA.match(ln)), len(lines))
    out["weekly_used_pct"] = next(
        (v for ln in lines[:extra_at] if (v := _used_pct(ln)) is not None), None)
    out["extra_left"] = _extra_tokens_left(lines[extra_at:])
    extra_pct = next(
        (v for ln in lines[extra_at:] if (v := _used_pct(ln)) is not None), None)
    if extra_pct is not None:
        out["extra_used_pct"] = extra_pct
    out["found"] = out["weekly_used_pct"] is not None
    return out
