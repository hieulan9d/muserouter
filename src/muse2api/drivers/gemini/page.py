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
ATTACHED = "!!document.querySelector('.attachment-preview-wrapper')"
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
