"""Download post images without NGA cookies or Feishu credentials."""
from http.client import HTTPException
import ipaddress
import socket
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from post_images import image_url


MAX_IMAGE_BYTES = 10 * 1024 * 1024


class ImageUnavailable(RuntimeError):
    """A permanent image problem that should be shown as an original-image link."""


def public_image_url(url):
    try:
        url = image_url(url)
        parsed = urlsplit(url)
        if parsed.port not in (None, 80, 443):
            raise ValueError()
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == 'https' else 80),
                                       type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
            raise ValueError()
    except ValueError:
        raise ImageUnavailable('图片地址无法下载，请打开原帖查看') from None
    return url


class ImageRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, public_image_url(newurl))


def image_type(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png', 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'jpg', 'image/jpeg'
    if data.startswith((b'GIF87a', b'GIF89a')):
        return 'gif', 'image/gif'
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return 'webp', 'image/webp'
    if data.startswith(b'BM'):
        return 'bmp', 'image/bmp'
    if data.startswith((b'II*\x00', b'MM\x00*')):
        return 'tif', 'image/tiff'
    if data.startswith(b'\x00\x00\x01\x00'):
        return 'ico', 'image/x-icon'
    raise ImageUnavailable('图片格式无法上传，请打开原图查看')


def download_image(url):
    try:
        request = urllib.request.Request(public_image_url(url), headers={
            'User-Agent': 'Mozilla/5.0', 'Referer': 'https://ngabbs.com/'})
        with urllib.request.build_opener(ImageRedirect()).open(request, timeout=15) as response:
            declared = response.headers.get('Content-Length', '')
            if declared.isdigit() and int(declared) > MAX_IMAGE_BYTES:
                raise ImageUnavailable('图片超过飞书 10 MB 限制，请打开原图查看')
            chunks = []
            size = 0
            while True:
                chunk = response.read(min(65536, MAX_IMAGE_BYTES + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > MAX_IMAGE_BYTES:
                    raise ImageUnavailable('图片超过飞书 10 MB 限制，请打开原图查看')
        data = b''.join(chunks)
        extension, mime = image_type(data)
        return data, extension, mime
    except urllib.error.HTTPError as exc:
        if exc.code == 567:
            raise ImageUnavailable('图片服务器限制访问，请打开原图查看') from None
        if exc.code in (400, 401, 403, 404, 410):
            raise ImageUnavailable(f'图片访问失败（HTTP {exc.code}），请打开原图查看') from None
        raise RuntimeError('图片服务器暂时不可用，保留消息稍后重试') from None
    except (OSError, HTTPException):
        raise RuntimeError('图片下载失败或超时，保留消息稍后重试') from None
