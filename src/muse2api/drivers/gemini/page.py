"""Selectors and in-page scripts for gemini.google.com (surveyed 2026-12-23).

Everything that breaks when Google changes the page lives here. Labels are matched
in Vietnamese (the page is opened with ``hl=vi``) and English.
"""

from __future__ import annotations

import json

HOME = "https://gemini.google.com/app?hl=vi"

_EDITOR = '.ql-editor, [role="textbox"][contenteditable="true"]'
_SEND = 'button[aria-label="Gửi tin nhắn"], button[aria-label="Send message"]'
_STOP = ('button[aria-label^="Ngừng tạo"], button[aria-label^="Stop"]')
_REPLY = 'model-response, [data-test-id="model-response"]'
_QUERY = 'user-query, [data-test-id="user-query"]'
_MODE_BUTTON = '[data-test-id="bard-mode-menu-button"]'
FILE_INPUT = 'input[type="file"][accept*="image/"]'

MODES = {
    "gemini-web": "8c46e95b1a07cecc",
    "gemini-web-fast": "56fdd199312815e2",
    "gemini-web-thinking": "e6fa609c3fa255c0",
}
"""Model id -> ``data-mode-id`` in the page's mode menu (auto, everyday, deeper)."""



def _q(value: str) -> str:
    return json.dumps(value)


PAGE = f"""(() => ({{
  url: location.href,
  editor: !!document.querySelector({_q(_EDITOR)}),
  files: !!document.querySelector({_q(FILE_INPUT)}),
  account: [...document.querySelectorAll('a[aria-label],button[aria-label]')]
    .some(e => /^(Tài khoản Google|Google Account)/i.test(e.getAttribute('aria-label'))),
}}))()"""

# Notices outside the reply. The reply itself is never searched for error words:
# an ordinary answer may well contain "limit".
_NOTICE = """[...document.querySelectorAll('[role="dialog"],[role="alertdialog"],[role="alert"],simple-snack-bar,mat-snack-bar-container')]
    .filter(e => e.getClientRects().length && !e.closest('model-response'))
    .map(e => e.innerText.replace(/\\s+/g, ' ').trim()).filter(Boolean).join(' | ').slice(0, 300)"""

STATE = f"""(() => {{
  const replies = document.querySelectorAll({_q(_REPLY)});
  const last = replies[replies.length - 1];
  const body = last && last.querySelector('message-content');
  return {{
    url: location.href,
    asked: document.querySelectorAll({_q(_QUERY)}).length,
    html: body ? body.innerHTML : '',
    complete: !!(last && last.querySelector('.response-footer.complete')),
    stopping: [...document.querySelectorAll({_q(_STOP)})].some(e => e.getClientRects().length),
    notice: {_NOTICE},
  }};
}})()"""


def set_prompt(text: str) -> str:
    """Fill the editor and return what it now holds.

    Quill's own ``setText`` is exact and instant; ``Input.insertText`` hangs the page on
    long multi-line prompts and a synthetic paste sometimes lands twice. The newer
    Lexical editor has no such API, so there the paste is the only option.
    """
    return f"""(async () => {{
  const editor = document.querySelector({_q(_EDITOR)});
  if (!editor) return null;
  const text = {_q(text)};
  editor.focus();
  let host = editor;
  while (host && !host.__quill) host = host.parentElement;
  if (host) {{
    host.__quill.setText(text, 'user');
  }} else {{
    const data = new DataTransfer();
    data.setData('text/plain', text);
    editor.dispatchEvent(new ClipboardEvent('paste',
      {{clipboardData: data, bubbles: true, cancelable: true}}));
    await new Promise(r => setTimeout(r, 800));
  }}
  return [...editor.children].map(p => p.textContent).join('\\n');
}})()"""


SEND = f"""(() => {{
  const b = document.querySelector({_q(_SEND)});
  if (!b) return 'missing';
  if (b.disabled || b.getAttribute('aria-disabled') === 'true') return 'disabled';
  b.click();
  return 'clicked';
}})()"""

HAS_SEND = f"!!document.querySelector({_q(_SEND)})"
# One per file. The wrapper around them shows up earlier, still empty.
ATTACHED = "document.querySelectorAll('.attachment-preview-wrapper uploader-file-preview').length"
UPLOADING = """[...document.querySelectorAll('input-area-v2 [role="progressbar"], input-area-v2 mat-progress-spinner')]
  .some(e => e.getClientRects().length)"""


def select_mode(mode_id: str) -> str:
    """Open the mode menu and pick ``mode_id``. Returns ``ok``, ``no-button`` or ``no-mode``.

    The page remembers the last mode per account, so the default one is selected
    explicitly too.
    """
    return f"""(async () => {{
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  let button = null;
  for (let i = 0; i < 50; i++) {{
    button = document.querySelector({_q(_MODE_BUTTON)});
    if (button) break;
    await sleep(100);
  }}
  if (!button) return 'no-button';
  const find = () => document.querySelector('gem-menu-item[data-mode-id={_q(mode_id)}]');
  for (let i = 0; i < 3 && !find(); i++) {{
    if (button.getAttribute('aria-expanded') !== 'true') button.click();
    for (let k = 0; k < 15 && !find(); k++) await sleep(100);
  }}
  const item = find();
  if (!item) return 'no-mode';
  if (item.getAttribute('aria-checked') === 'true') button.click();
  else item.click();
  await sleep(200);
  return 'ok';
}})()"""


USAGE = "https://gemini.google.com/usage?hl=vi"
USAGE_TEXT = """location.pathname === '/usage' ? (document.querySelector('main') || document.body).innerText : ''"""

# ---- video tool (surveyed 2026-12-23) ----
_TOOLS = ('button[aria-label="Nội dung tải lên và công cụ"], button[aria-label^="Mở trình đơn của ô nhập"], '
          'button[aria-label="Upload & tools"], button[aria-label^="Upload"][aria-haspopup="menu"]')
_ITEMS = """[...document.querySelectorAll('gem-menu-item, .cdk-overlay-container [role^=menuitem]')]
    .filter(e => e.getClientRects().length)"""
_LINE = "(e, re) => e.innerText.split('\\n').some(l => re.test(l.trim()))"
_VIDEO_ITEM = "/^(Tạo video|Create videos?)$/i"
_MORE_ITEM = "/^(Các công cụ khác|More tools)$/i"
_RATIO_BUTTON = 'button[aria-label^="Tỷ lệ khung hình"], button[aria-label^="Aspect ratio"]'

OPEN_TOOLS = f"""(() => {{
  if ({_ITEMS}.length) return true;
  const b = document.querySelector({_q(_TOOLS)});
  b?.click();
  return !!b;
}})()"""


def _tool_item(label: str, checked: str) -> str:
    """Pick the tool named ``label``: ``ok``, ``locked``, or ``checked`` if it already was on.

    A tool can sit in a submenu that opens for a real mouse pointer only; then this
    returns where to point.
    """
    return f"""(() => {{
  const has = {_LINE}, items = {_ITEMS};
  const tool = items.find(e => has(e, {label}));
  if (tool) {{
    if (tool.getAttribute('aria-disabled') === 'true' || tool.hasAttribute('data-disabled')) return 'locked';
    if (tool.getAttribute('aria-checked') === 'true') return {_q(checked)};
    tool.click();
    return 'ok';
  }}
  const more = items.find(e => has(e, {_MORE_ITEM}));
  if (!more) return null;
  const r = more.getBoundingClientRect();
  return [r.x + r.width / 2, r.y + r.height / 2];
}})()"""


VIDEO_ITEM = _tool_item(_VIDEO_ITEM, "ok")

VIDEO_ON = """[...document.querySelectorAll('button')]
  .some(e => /^(Bỏ chọn Video|Deselect Video)/i.test(e.getAttribute('aria-label') || ''))"""

# The introduction shown the first time an account uses the tool. One that asks for
# consent is left to the user.
VIDEO_INTRO = """(() => {
  const d = [...document.querySelectorAll('[role="dialog"]')].find(e => e.getClientRects().length);
  if (!d) return 'none';
  if (/điều khoản|đồng ý|chấp nhận|terms|agree|accept/i.test(d.innerText)) return 'consent';
  const b = [...d.querySelectorAll('button')].find(e => /^(Dùng thử|Try it|Try it out|Try now)$/i.test(e.innerText.trim()));
  b?.click();
  return b ? 'closed' : 'unknown';
})()"""


def select_ratio(ratio: str) -> str:
    """Pick a ratio such as ``9:16``; returns the button's label, which names the chosen one."""
    return f"""(async () => {{
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const button = () => document.querySelector({_q(_RATIO_BUTTON)});
  const label = () => button()?.getAttribute('aria-label') || '';
  for (let i = 0; i < 30 && !button(); i++) await sleep(100);
  if (!button() || label().includes({_q(ratio)})) return label();
  button().click();
  for (let i = 0; i < 30; i++) {{
    const item = [...document.querySelectorAll('[role="menuitemradio"]')]
      .find(e => e.getClientRects().length && e.innerText.includes({_q(ratio)}));
    if (item) {{ item.click(); break; }}
    await sleep(100);
  }}
  for (let i = 0; i < 20 && !label().includes({_q(ratio)}); i++) await sleep(100);
  return label();
}})()"""


VIDEO_STATE = f"""(() => {{
  const last = [...document.querySelectorAll({_q(_REPLY)})].pop();
  const v = last && last.querySelector('video');
  return {{
    url: location.href,
    src: v ? v.currentSrc || v.src || v.querySelector('source')?.src || '' : '',
    complete: !!(last && last.querySelector('.response-footer.complete')),
    text: (last?.querySelector('message-content')?.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 300),
    notice: {_NOTICE},
  }};
}})()"""

# ---- image tool (menu, components and addresses surveyed signed out, 2026-12-24) ----
_IMAGE_ITEM = "/^(Tạo hình ảnh|Tạo ảnh|Hình ảnh|Create images?|Images?)$/i"
IMAGE_ITEM = _tool_item(_IMAGE_ITEM, "on")
# The chip's wording was not seen on a signed-in page; the menu's check mark decides without it.
IMAGE_ON = """[...document.querySelectorAll('button')]
  .some(e => /^(Bỏ chọn|Deselect) .*(ảnh|image)/i.test(e.getAttribute('aria-label') || ''))"""

# ``pending``: the reply holds an image that has not loaded yet.
IMAGE_STATE = f"""(() => {{
  const last = [...document.querySelectorAll({_q(_REPLY)})].pop();
  const shown = last ? [...last.querySelectorAll('generated-image, single-image.generated-image')] : [];
  const img = shown.flatMap(e => [...e.querySelectorAll('img')])
    .find(e => /^(https|blob):/.test(e.currentSrc || e.src) && e.complete && e.naturalWidth >= 128);
  return {{
    url: location.href,
    src: img ? img.currentSrc || img.src : '',
    pending: shown.length > 0,
    complete: !!(last && last.querySelector('.response-footer.complete')),
    stopping: [...document.querySelectorAll({_q(_STOP)})].some(e => e.getClientRects().length),
    text: (last?.querySelector('message-content')?.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 300),
    notice: {_NOTICE},
  }};
}})()"""


def read_image(src: str) -> str:
    """The image the page shows, at its own size, as base64 PNG.

    It is drawn rather than fetched: Gemini revokes the ``blob:`` address once the image has loaded.
    """
    return f"""(async () => {{
  const img = [...document.querySelectorAll('img')].find(e => (e.currentSrc || e.src) === {_q(src)});
  if (!img) return '';
  await img.decode();
  const canvas = document.createElement('canvas');
  canvas.width = img.naturalWidth;
  canvas.height = img.naturalHeight;
  canvas.getContext('2d').drawImage(img, 0, 0);
  return canvas.toDataURL('image/png').split(',')[1] || '';
}})()"""
