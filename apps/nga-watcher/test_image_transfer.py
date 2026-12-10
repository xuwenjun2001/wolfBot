import base64
from email.message import Message
import io
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.request

from image_transfer import download_image, ImageRedirect, ImageUnavailable


URL = 'https://img.nga.cn/attachments/mon_202612/10/example.jpg'
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+kK8sAAAAASUVORK5CYII=')
PUBLIC_ADDRESS = [(2, 1, 6, '', ('8.8.8.8', 443))]


class ImageTransferTests(unittest.TestCase):
    def response(self, data):
        response = io.BytesIO(data)
        response.headers = Message()
        return response

    def test_download_validates_actual_type_and_sends_no_credentials(self):
        response = self.response(PNG)
        response.headers['Content-Type'] = 'image/jpeg'
        opener = Mock()
        opener.open.return_value = response
        with patch('image_transfer.socket.getaddrinfo', return_value=PUBLIC_ADDRESS), \
                patch('image_transfer.urllib.request.build_opener', return_value=opener):
            self.assertEqual(download_image(URL), (PNG, 'png', 'image/png'))
        request = opener.open.call_args.args[0]
        self.assertIsNone(request.get_header('Cookie'))
        self.assertIsNone(request.get_header('Authorization'))
        self.assertEqual(request.get_header('Referer'), 'https://ngabbs.com/')

    def test_oversized_files_and_html_errors_become_image_links(self):
        for raw in (b'x' * 65, b'<html>access denied</html>'):
            with self.subTest(raw=raw), patch('image_transfer.MAX_IMAGE_BYTES', 64), \
                    patch('image_transfer.socket.getaddrinfo', return_value=PUBLIC_ADDRESS), \
                    patch('image_transfer.urllib.request.build_opener') as builder:
                builder.return_value.open.return_value = self.response(raw)
                with self.assertRaises(ImageUnavailable):
                    download_image(URL)

    def test_network_failure_retries_but_access_restrictions_fall_back_to_links(self):
        for code in (403, 404, 567, 503):
            error = urllib.error.HTTPError(URL, code, 'error', {}, io.BytesIO())
            with self.subTest(code=code), patch('image_transfer.socket.getaddrinfo', return_value=PUBLIC_ADDRESS), \
                    patch('image_transfer.urllib.request.build_opener') as builder:
                builder.return_value.open.side_effect = error
                expected = ImageUnavailable if code != 503 else RuntimeError
                with self.assertRaises(expected) as caught:
                    download_image(URL)
                if code == 503:
                    self.assertNotIsInstance(caught.exception, ImageUnavailable)

    def test_redirect_to_a_local_address_is_rejected_before_sending_a_request(self):
        private = [(2, 1, 6, '', ('127.0.0.1', 443))]
        with patch('image_transfer.socket.getaddrinfo', return_value=private):
            with self.assertRaises(ImageUnavailable):
                ImageRedirect().redirect_request(urllib.request.Request(URL), None, 302, '', {},
                                                 'https://localhost/private.png')


if __name__ == '__main__':
    unittest.main()
