import copy
import json
import unittest
from unittest.mock import patch

from post_images import post_content
from search_posts import parse_search_html, parse_search_page
from test_search_posts import api_body, html_body
from test_thread_gaps import page_data, page_html
from watcher import AuthorThreadClient, confirm_thread_gaps, parse_html_page, parse_thread_page


RAW = '[img]./mon_202612/10/example.jpg[/img]'
URL = 'https://img.nga.cn/attachments/mon_202612/10/example.jpg'


class PostImagesTests(unittest.TestCase):
    def test_pure_image_and_mixed_text_are_preserved_with_numbered_markers(self):
        self.assertEqual(post_content(RAW), {'content': '（图片 1）', 'images': [URL]})
        post = post_content('图前<br/>' + RAW + '<br/>图后<br/>' + RAW)
        self.assertEqual(post, {'content': '图前\n（图片 1）\n图后\n（图片 2）', 'images': [URL, URL]})

    def test_quote_images_stay_above_the_divider_and_reply_images_below_it(self):
        content = post_content('[quote][pid=999]引用[/pid]' + RAW + '[/quote]回复' + RAW)
        self.assertEqual(content['content'], '引用（图片 1）\n==================\n回复（图片 2）')
        self.assertEqual(content['images'], [URL, URL])

    def test_html_images_lazy_loading_and_old_attachment_domains(self):
        for markup in (f'<img src="{URL}"/>', f'<img src="loading.gif" data-src="{URL}"/>',
                       '[img=640,480]//img.nga.cn/attachments/mon_202612/10/example.jpg[/img]',
                       RAW.replace('./', 'http://img.nga.178.com/attachments/')):
            with self.subTest(markup=markup):
                self.assertEqual(post_content(markup), {'content': '（图片 1）', 'images': [URL]})
        parsed = post_content('<img src="https://example.com/a.png?a=1&amp;b=2"/>')
        self.assertEqual(parsed['images'], ['https://example.com/a.png?a=1&b=2'])

    def test_invalid_images_do_not_erase_the_rest_of_the_post(self):
        for url in ('javascript:alert(1)', 'file:///C:/secret', 'https://user:password@example.com/a.png'):
            parsed = post_content(f'文字[img]{url}[/img]回复')
            self.assertEqual(parsed['images'], [])
            self.assertIn('图片地址不可用', parsed['content'])
            self.assertTrue(parsed['content'].endswith('回复'))
            self.assertNotIn('password', parsed['content'])

    def test_both_thread_sources_agree_on_images_and_reject_a_different_attachment(self):
        source = page_data()
        for record in source['__R']:
            record['content'] = '[quote]引用' + RAW + '[/quote]回复' + RAW
        a = parse_thread_page(source, 1, 150058, 47288722, allow_gaps=True)
        b = parse_html_page(page_html(source), 1, 150058, 47288722, allow_gaps=True)
        self.assertEqual(a['posts'], b['posts'])
        self.assertEqual(a['posts'][0]['images'], [URL, URL])
        confirm_thread_gaps(a, b)
        changed = copy.deepcopy(b)
        changed['posts'][0]['images'][0] = 'https://example.com/different.jpg'
        with self.assertRaises(ValueError):
            confirm_thread_gaps(a, changed)

    def test_json_truncation_retains_images_in_html_fallback(self):
        source = page_data((0, 1, 2))
        for record in source['__R']:
            record['content'] = RAW
        client = AuthorThreadClient()
        with patch.object(client, 'request', side_effect=[(200, '{'), (200, '{'), (200, page_html(source))]), \
                patch.object(client.cancel_event, 'wait', return_value=False):
            parsed = client.page(1)
        self.assertEqual(parsed['source'], 'HTML')
        self.assertEqual(parsed['posts'][0]['images'], [URL])
        self.assertEqual(parsed['posts'][0]['content'], '（图片 1）')

    def test_search_json_and_html_both_extract_attachments(self):
        record = {'tid': 100, 'pid': 42, 'authorid': 60916468, 'postdate': 197, 'content': RAW}
        a = parse_search_page(json.loads(api_body([record]))['data'], 1)
        b = parse_search_html(html_body().replace('真实回复', RAW), 1)
        self.assertEqual(a['posts'][0]['images'], [URL])
        self.assertEqual(b['posts'][0]['images'], [URL])


if __name__ == '__main__':
    unittest.main()
