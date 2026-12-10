"""Extract NGA attachments before converting a post to plain text."""
import html
from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit, urlunsplit

from post_text import post_text


ATTACHMENTS = 'https://img.nga.cn/attachments/'
IMAGE_TAG = re.compile(r'\[img(?:=[^\]]*)?\](.*?)\[/img\]|<img\b[^>]*>', re.I | re.S)
IMAGE_MARKER = re.compile(r'（图片 (\d+)）')


def image_url(value):
    value = html.unescape(value).strip()
    if any(ord(char) < 32 for char in value):
        raise ValueError('图片地址无效')
    if value.startswith(('./mon_', 'mon_', '/attachments/')):
        value = urljoin(ATTACHMENTS, value)
    elif value.startswith('//'):
        value = 'https:' + value
    parsed = urlsplit(value)
    if (parsed.scheme.lower() not in ('https', 'http') or not parsed.hostname
            or parsed.username is not None or parsed.password is not None):
        raise ValueError('图片地址无效')
    # NGA also returns protocol-relative and old HTTP attachment URLs.
    scheme = 'https' if parsed.hostname in ('img.nga.cn', 'img.nga.178.com') else parsed.scheme.lower()
    netloc = 'img.nga.cn' if parsed.hostname == 'img.nga.178.com' else parsed.netloc
    return urlunsplit((scheme, netloc, parsed.path, parsed.query, ''))


class ImageTag(HTMLParser):
    def __init__(self):
        super().__init__()
        self.url = ''

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.url = attrs.get('data-src') or attrs.get('src', '')


def post_content(markup):
    images = []

    def replace(match):
        value = match[1]
        if value is None:
            parser = ImageTag()
            parser.feed(match[0])
            value = parser.url
        try:
            url = image_url(value)
        except ValueError:
            return '（图片地址不可用，请打开原帖）'
        images.append(url)
        return f'（图片 {len(images)}）'

    text = post_text(IMAGE_TAG.sub(replace, markup))
    return {'content': text, 'images': images}
