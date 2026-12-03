import os
import re
import textwrap
import smtplib
import mimetypes
import requests
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from flask import Flask, request, jsonify
from urllib.parse import unquote

# Configuration
CFG_TOKEN = os.environ.get('CFG_TOKEN')  # MAX bot access token
CFG_OWNER_ID = os.environ.get('CFG_OWNER_ID')  # MAX user ID of the bot owner
CFG_WEBHOOK_URL = os.environ.get('CFG_WEBHOOK_URL')  # Public HTTPS URL for MAX webhooks
CFG_SMTP_LOGIN = os.environ.get('CFG_SMTP_LOGIN')  # SMTP login, e.g. Yandex
CFG_SMTP_PASS = os.environ.get('CFG_SMTP_PASS')  # SMTP password
CFG_SMTP_FROM = os.environ.get('CFG_SMTP_FROM')  # From email address
CFG_SMTP_TO = os.environ.get('CFG_SMTP_TO')  # To email address

API_BASE = 'https://platform-api2.max.ru'

app = Flask(__name__)


def send_message(user_id, text):
    """Send a text message to a MAX user."""
    url = f'{API_BASE}/messages'
    headers = {
        'Authorization': CFG_TOKEN,
        'Content-Type': 'application/json',
    }
    params = {'user_id': user_id}
    body = {'text': text}
    response = requests.post(url, headers=headers, params=params, json=body, timeout=30)
    response.raise_for_status()


def _detect_extension_by_content(content):
    """Return a file extension based on magic bytes when Content-Type is generic."""
    if content.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if content.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if content[:4] in (b'GIF8', b'GIF9'):
        return '.gif'
    if content.startswith(b'RIFF') and content[8:12] == b'WEBP':
        return '.webp'
    if content.startswith(b'%PDF'):
        return '.pdf'
    if content.startswith(b'PK'):
        return '.zip'
    if content.startswith(b'\x25\x50\x44\x46'):
        return '.pdf'
    return ''


def _filename_from_response(response, index=0):
    """Extract a sensible filename from response headers or URL.

    MAX may percent-encode non-ASCII filenames, so we unquote the result.
    """
    # Prefer filename from Content-Disposition header
    cd = response.headers.get('Content-Disposition', '')
    if cd:
        # Look for filename* (RFC 5987) first, then filename
        match = re.search(r"filename\*=([^']+)'[^']*'([^;]+)", cd, re.IGNORECASE)
        if match:
            try:
                return unquote(match.group(2))
            except Exception:
                pass
        match = re.search(r'filename="([^"]+)"', cd, re.IGNORECASE)
        if match:
            return unquote(match.group(1))
        match = re.search(r"filename=([^;]+)", cd, re.IGNORECASE)
        if match:
            return unquote(match.group(1).strip().strip('"\''))

    # Fall back to URL path
    url = response.url
    basename = os.path.basename(url.split('?')[0]) or f'attachment{index}'
    return unquote(basename)


def download_attachment(attachment, index=0):
    """Download an attachment from MAX by URL if available.

    Returns (filename, content) or None on failure.
    """
    atype = attachment.get('type', 'file')
    payload = attachment.get('payload', {})
    url = payload.get('url')
    if not url:
        print(f'[WARN] attachment has no download url: {attachment}')
        return None

    try:
        response = requests.get(url, timeout=60)
        response.raise_for_status()
    except Exception as err:
        print(f'[ERROR] failed to download attachment from {url}: {err}')
        return None

    content = response.content
    ctype = response.headers.get('Content-Type', 'application/octet-stream').split(';')[0].strip()
    ext_from_ctype = mimetypes.guess_extension(ctype) or ''
    ext_from_magic = _detect_extension_by_content(content)

    # MAX provides a clean filename directly in the attachment object; prefer it
    filename = unquote(attachment.get('filename', '')).strip()
    if not filename:
        filename = _filename_from_response(response, index)
    name, existing_ext = os.path.splitext(filename)

    # If the filename already has a known extension, keep it; otherwise pick one
    if existing_ext and existing_ext.lower() in ('.jpg', '.jpeg', '.png', '.gif', '.webp', '.pdf', '.zip', '.txt', '.doc', '.docx', '.xls', '.xlsx'):
        ext = existing_ext
    else:
        ext = ext_from_ctype or ext_from_magic

    # MAX URLs often return meaningless names like 'i'; use a readable fallback
    if len(name) <= 2 or name.lower() in ('attachment', 'file', 'image', 'download'):
        prefix = 'image' if atype == 'image' else 'file'
        name = f'{prefix}{index or ""}'

    filename = f'{name}{ext}'
    return filename, content


def collect_attachments(message):
    """Collect downloadable image/file attachments from a MAX message."""
    body = message.get('body', {})
    attachments = body.get('attachments', []) or []
    total = len([a for a in attachments if a.get('type') in ('image', 'file')])
    collected = []
    for idx, attachment in enumerate(attachments, start=1):
        atype = attachment.get('type')
        if atype not in ('image', 'file'):
            continue
        # Number files only if there are several attachments; otherwise keep a simple name
        index = idx if total > 1 else 0
        result = download_attachment(attachment, index=index)
        if result:
            collected.append(result)
    return collected


def process_message(update):
    """Process a single message_created update from MAX."""
    if update.get('update_type') != 'message_created':
        return

    message = update.get('message', {})
    sender = message.get('sender', {})
    body = message.get('body', {})
    link = message.get('link', {})

    user_id = sender.get('user_id')
    text = body.get('text', '') or ''

    # For forwarded messages MAX puts the text in link.message.text
    if not text and link.get('type') == 'forward':
        text = link.get('message', {}).get('text', '') or ''

    # Only the configured owner may use the bot
    if str(user_id) != str(CFG_OWNER_ID):
        return

    # Ping
    if text.strip() == 'ping':
        send_message(user_id, 'pong')
        return

    # Collect attachments (images and files)
    attachments = collect_attachments(message)

    # Send a message to Outlook (or any SMTP mailbox) as a task
    # Check if Subject is too long
    txt = text
    if len(txt) > 40:
        txt = textwrap.shorten(txt, width=40, placeholder='...')
        email_body_text = text
    elif txt:
        email_body_text = 'Задача из мессенджера'
    else:
        email_body_text = 'Задача из мессенджера'

    # Check whether forwarded from another user
    if 'forward_sender_name' in message:
        txt = f'[{message["forward_sender_name"]}] {txt}'
    elif 'forward_from' in message:
        txt = f'[{message["forward_from"]["first_name"]}] {txt}'

    # Build multipart email
    msg = MIMEMultipart()
    msg['From'] = CFG_SMTP_FROM
    msg['To'] = CFG_SMTP_TO
    msg['Subject'] = f'[TASK] {txt}'

    body_part = MIMEText(email_body_text, 'plain', 'utf-8')
    msg.attach(body_part)

    for filename, content in attachments:
        ctype, _ = mimetypes.guess_type(filename)
        if ctype is None:
            ctype = 'application/octet-stream'
        maintype, subtype = ctype.split('/', 1)

        part = MIMEBase(maintype, subtype)
        part.set_payload(content)
        encoders.encode_base64(part)
        # Use the keyword form so Python encodes non-ASCII filenames via RFC 2231
        part.add_header('Content-Disposition', 'attachment', filename=filename)
        msg.attach(part)

    try:
        server = smtplib.SMTP_SSL('smtp.yandex.ru:465')
        server.login(CFG_SMTP_LOGIN, CFG_SMTP_PASS)
        server.sendmail(CFG_SMTP_FROM, CFG_SMTP_TO, msg.as_string())
        send_message(user_id, 'Задача отправлена в Outlook')
        server.quit()
    except Exception as err:
        # Send the error text back to the owner
        send_message(user_id, f'При отправке сообщения произошла ошибка: {err}')


def subscribe_webhook():
    """Subscribe the bot to MAX webhook events."""
    if not CFG_WEBHOOK_URL:
        print('[WARN] CFG_WEBHOOK_URL is not set, skipping webhook subscription')
        return

    url = f'{API_BASE}/subscriptions'
    headers = {
        'Authorization': CFG_TOKEN,
        'Content-Type': 'application/json',
    }
    body = {
        'url': CFG_WEBHOOK_URL,
        'update_types': ['message_created'],
    }
    try:
        response = requests.post(url, headers=headers, json=body, timeout=30)
        response.raise_for_status()
        print(f'[INFO] subscribed to webhook: {CFG_WEBHOOK_URL}')
    except Exception as err:
        print(f'[ERROR] failed to subscribe webhook: {err}')


@app.route('/webhook', methods=['POST'])
def webhook():
    """Receive updates from MAX."""
    update = request.get_json(silent=True) or {}
    try:
        process_message(update)
    except Exception as err:
        print(f'[ERROR] failed to process update: {err}')
    return jsonify({'status': 'ok'}), 200


@app.route('/health', methods=['GET'])
def health():
    """Simple health check."""
    return jsonify({'status': 'ok'}), 200


if __name__ == '__main__':
    subscribe_webhook()
    app.run(host='0.0.0.0', port=8080)
