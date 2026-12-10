"""Direct messages from a Feishu enterprise app bot. Standard library only."""
from __future__ import annotations

from http.client import HTTPException
import json
import logging
from pathlib import Path
import re
import time
import urllib.error
import urllib.request
import uuid

from post_text import feishu_preview, QUOTE_DIVIDER
from post_images import IMAGE_MARKER
from image_transfer import download_image, ImageUnavailable

DEFAULT_CONFIG = {'enabled': False, 'app_id': '', 'app_secret': '',
                  'receive_id_type': 'email', 'receive_id': ''}
API = 'https://open.feishu.cn/open-apis'
LOG = logging.getLogger('nga-watcher')


def validate_config(value):
    if not isinstance(value, dict):
        raise ValueError('飞书配置格式不正确')
    result = {key: value.get(key, default) for key, default in DEFAULT_CONFIG.items()}
    if not isinstance(result['enabled'], bool) or any(not isinstance(result[key], str) for key in DEFAULT_CONFIG if key != 'enabled'):
        raise ValueError('飞书配置格式不正确')
    for key in result:
        if key != 'enabled':
            result[key] = result[key].strip()
    if result['receive_id_type'] not in ('email', 'open_id', 'user_id'):
        raise ValueError('请选择邮箱、Open ID 或 User ID 作为接收人类型')
    if result['enabled']:
        if not result['app_id'].startswith('cli_') or not result['app_secret']:
            raise ValueError('请填写企业自建应用的 App ID 和 App Secret')
        if not result['receive_id'] or any(c.isspace() for c in result['receive_id']):
            raise ValueError('请填写你的飞书邮箱或用户 ID')
        if result['receive_id_type'] == 'email' and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', result['receive_id']):
            raise ValueError('接收人类型为邮箱，请填写该飞书账号的完整邮箱')
        if result['receive_id_type'] == 'open_id' and not result['receive_id'].startswith('ou_'):
            raise ValueError('Open ID 通常以 ou_ 开头，并且必须属于当前应用')
    return result


def read_config(path: Path):
    if not path.exists():
        return dict(DEFAULT_CONFIG)
    return validate_config(json.loads(path.read_text(encoding='utf-8')))


def post_key(post):
    # A thread's first post has PID 0, so PID alone is not unique across threads.
    return f'{int(post.get("tid", 47559481))}:{int(post["pid"])}'


def post_url(post):
    return f'https://ngabbs.com/read.php?tid={int(post.get("tid", 47559481))}&pid={int(post["pid"])}'


def enqueue_posts(state, posts):
    """Queue independently of desktop acknowledgements, deduplicated by PID."""
    queued = {post_key(p): p for p in state.get('feishu_outbox', [])}
    for post in posts:
        queued.setdefault(post_key(post), dict(post))
    return dict(state, feishu_outbox=list(queued.values()))


def build_payload(config, post=None, images=None):
    if post is None:
        text = 'NGA 发言提醒 · 飞书单聊连接测试\n收到这条消息，说明机器人已能私聊你。\n监控：应用中已启用的用户发言搜索页'
        message_uuid = str(uuid.uuid4())
    else:
        content = feishu_preview(str(post.get('content', '')))
        subject = str(post.get('subject', '')).strip()
        text = (f'NGA 新发言提醒 · UID {int(post.get("authorid", 60916468))}\n'
                f'时间：{post["date"]}  |  PID：{int(post["pid"])}\n\n'
                + (f'主题：{subject[:300]}\n\n' if subject else '') +
                f'{content or "（图片或无文本发言，请打开原帖）"}\n\n'
                f'原帖：{post_url(post)}')
        identity = f'nga:{post_key(post)}:{config["app_id"]}:{config["receive_id_type"]}:{config["receive_id"]}'
        message_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, identity))
    payload = {'receive_id': config['receive_id'], 'msg_type': 'text',
               'content': json.dumps({'text': text}, ensure_ascii=False), 'uuid': message_uuid}
    if post and post.get('images'):
        rows = [[{'tag': 'text', 'text': line}] for line in text.split('\n\n', 1)[0].splitlines()]
        if subject:
            rows.append([{'tag': 'text', 'text': f'主题：{subject[:300]}'}])
        rendered = set()

        def add_image(index):
            url = post['images'][index - 1]
            uploaded = (images or {}).get(url, {})
            if uploaded.get('image_key'):
                rows.append([{'tag': 'img', 'image_key': uploaded['image_key']}])
            else:
                reason = uploaded.get('error', '请查看原图')
                rows.append([{'tag': 'a', 'text': f'图片 {index} · {reason}', 'href': url}])
            rendered.add(index)

        sections = str(post.get('content', '')).split(QUOTE_DIVIDER)
        budgets = [1200]
        if len(sections) > 1:
            reply_budget = max(800, 1200 - sum(len(section) for section in sections[:-1]))
            quote_budget = 1200 - min(reply_budget, len(sections[-1]))
            budgets = [quote_budget // (len(sections) - 1)] * (len(sections) - 1) + [reply_budget]
        shortened = False
        for section_index, (section, budget) in enumerate(zip(sections, budgets)):
            if section_index:
                rows.append([{'tag': 'text', 'text': QUOTE_DIVIDER.strip()}])
            for piece in re.split(r'(（图片 \d+）)', section):
                marker = IMAGE_MARKER.fullmatch(piece)
                if marker and 1 <= int(marker[1]) <= len(post['images']):
                    add_image(int(marker[1]))
                    continue
                # Truncate text only. Pictures retain their positions relative to quotes and replies.
                if len(piece) > budget:
                    piece = piece[:budget].rstrip() + ('…' if budget else '')
                    shortened = True
                budget = max(0, budget - len(piece))
                rows.extend([{'tag': 'text', 'text': line}] for line in piece.splitlines() if line)
        for index in range(1, len(post['images']) + 1):
            if index not in rendered:
                rows.append([{'tag': 'text', 'text': f'正文省略部分的图片 {index}'}])
                add_image(index)
        if shortened:
            rows.append([{'tag': 'text', 'text': '…正文较长，点击原帖查看完整内容'}])
        rows.append([{'tag': 'a', 'text': '打开原帖', 'href': post_url(post)}])
        payload.update(msg_type='post', content=json.dumps({'zh_cn': {'title': 'NGA 新发言提醒',
                                                                    'content': rows}}, ensure_ascii=False))
    return payload


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class FeishuClient:
    def __init__(self, config):
        self.config = validate_config(config)
        self.token = ''
        self.token_until = 0
        self.images = {}

    def request(self, route, body, token='', content_type='application/json; charset=utf-8'):
        headers = {'Content-Type': content_type}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode('utf-8')
        request = urllib.request.Request(API + route, data=data, headers=headers, method='POST')
        try:
            try:
                response = urllib.request.build_opener(NoRedirect()).open(request, timeout=10)
            except urllib.error.HTTPError as exc:
                # Feishu returns actionable API errors as JSON with HTTP 400.
                # Parse that body exactly like a successful HTTP response.
                response = exc
            with response:
                status = response.status
                raw = response.read(65537)
        except (OSError, HTTPException):
            raise RuntimeError('飞书网络请求失败或超时，将保留消息重试') from None
        if len(raw) > 65536:
            raise RuntimeError('飞书响应异常，未确认发送成功')
        try:
            reply = json.loads(raw)
        except (ValueError, UnicodeError):
            raise RuntimeError(f'飞书返回无效响应（HTTP {status}），未确认发送成功') from None
        code = reply.get('code') if isinstance(reply, dict) else None
        if status != 200 or type(code) is not int or code != 0:
            label = f'（错误码 {code}）' if type(code) is int else ''
            detail = reply.get('error') if isinstance(reply, dict) else None
            violations = detail.get('permission_violations', []) if isinstance(detail, dict) else []
            scopes = []
            for item in violations if isinstance(violations, list) else []:
                subject = item.get('subject') if isinstance(item, dict) else None
                if isinstance(subject, str) and re.fullmatch(r'[a-z_]+:[a-z_.]+(?::[a-z_]+)?', subject) and len(subject) <= 100:
                    scopes.append(subject)
            if code == 99991672 and scopes:
                required = ', '.join(dict.fromkeys(scopes[:10]))
                raise RuntimeError(f'飞书权限不足{label}：请开通 {required}，再发布应用新版本')
            # Do not include response text or exception text: either can echo
            # credentials. API codes suffice for diagnosing permissions.
            raise RuntimeError(f'飞书未确认成功{label}（HTTP {status}）：请检查应用凭证、发送消息权限、发布状态和接收人可用范围')
        return reply

    def access_token(self):
        if self.token and time.monotonic() < self.token_until:
            return self.token
        reply = self.request('/auth/v3/tenant_access_token/internal',
                             {'app_id': self.config['app_id'], 'app_secret': self.config['app_secret']})
        token, expiry = reply.get('tenant_access_token'), reply.get('expire')
        if not isinstance(token, str) or not token or type(expiry) is not int or expiry <= 0:
            raise RuntimeError('飞书未返回有效应用令牌，请检查 App ID 和 App Secret')
        self.token = token
        self.token_until = time.monotonic() + max(0, expiry - 60)
        return token

    def upload_image(self, url, token):
        if url in self.images:
            return self.images[url]
        try:
            data, extension, mime = download_image(url)
        except ImageUnavailable as exc:
            LOG.warning('NGA image unavailable reason=%s', exc)
            return {'error': str(exc)}
        boundary = 'NGAWatcher' + uuid.uuid4().hex
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="image_type"\r\n\r\nmessage\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="image.{extension}"\r\n'
                f'Content-Type: {mime}\r\n\r\n').encode('ascii') + data + f'\r\n--{boundary}--\r\n'.encode('ascii')
        reply = self.request('/im/v1/images', body, token,
                             content_type='multipart/form-data; boundary=' + boundary)
        result = reply.get('data')
        if not isinstance(result, dict) or not isinstance(result.get('image_key'), str) or not result['image_key']:
            raise RuntimeError('飞书未返回图片标识，保留消息稍后重试')
        uploaded = {'image_key': result['image_key']}
        if len(self.images) >= 256:
            self.images.pop(next(iter(self.images)))
        self.images[url] = uploaded
        LOG.info('Feishu image uploaded bytes=%s', len(data))
        return uploaded

    def send(self, post=None):
        validate_config(dict(self.config, enabled=True))
        token = self.access_token()
        try:
            images = {url: self.upload_image(url, token) for url in dict.fromkeys(post.get('images', []) if post else [])}
            reply = self.request('/im/v1/messages?receive_id_type=' + self.config['receive_id_type'],
                                 build_payload(self.config, post, images), token=token)
            data = reply.get('data')
            if not isinstance(data, dict) or not isinstance(data.get('message_id'), str) or not data['message_id']:
                raise RuntimeError('飞书未返回消息 ID，未确认发送成功')
        except RuntimeError:
            self.token = ''
            self.token_until = 0
            raise
