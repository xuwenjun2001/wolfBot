import unittest

from post_text import post_text


class PostTextTests(unittest.TestCase):
    def test_only_the_outer_quote_to_reply_boundary_gets_a_divider(self):
        quote = '[quote=引言]外层[QUOTE]内层[/QUOTE]外层续[/quote]'
        self.assertEqual(post_text(quote + '<br/><br/>回复<br/><br/>第二段'),
                         '外层\n内层\n外层续\n==================\n回复\n\n第二段')
        self.assertEqual(post_text(quote), '外层\n内层\n外层续')

    def test_adjacent_quotes_and_interleaved_replies(self):
        markup = '[quote]甲[/quote]<br/>[quote]乙[/quote]回复两人<blockquote>丙</blockquote>再回'
        self.assertEqual(post_text(markup), '甲\n乙\n==================\n回复两人\n丙\n==================\n再回')

    def test_reply_header_from_nga_and_a_header_inside_a_quote(self):
        header = '[b]Reply to [pid=42,100,1]Reply[/pid] Post by [uid=9]甲[/uid] (2026-12-02 09:00)[/b]'
        label = 'Reply to Reply Post by 甲 (2026-12-02 09:00)'
        self.assertEqual(post_text(header + '<br/><br/>乙的回复'), label + '\n==================\n乙的回复')
        self.assertEqual(post_text('[quote]' + header + '<br/>乙[/quote]丙'),
                         label + '\n乙\n==================\n丙')

    def test_plain_paragraphs_bold_mentions_and_escaped_markup_stay_plain(self):
        text = '首段<br/><br/>[b]Reply to 问题[/b] [uid=9]甲[/uid] &lt;blockquote&gt;'
        self.assertEqual(post_text(text), '首段\n\nReply to 问题 甲 <blockquote>')

    def test_quote_followed_only_by_an_emoji_or_image_has_a_visible_reply(self):
        for markup, expected in [('[s:ac:哭笑]', '（ac:哭笑）'), ('<img src="pic.jpg"/>', '（图片）')]:
            self.assertEqual(post_text('[quote]引文[/quote]<br/>' + markup),
                             '引文\n==================\n' + expected)
