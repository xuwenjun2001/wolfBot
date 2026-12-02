"""Plain text shared by the NGA feeds, desktop views and Feishu messages."""
import html
import re


QUOTE_DIVIDER = '\n==================\n'
QUOTE_TAG = re.compile(r'(\[/?quote(?:[=\s][^\]]*)?\]|</?blockquote\b[^>]*>)', re.I)
# NGA's "reply to this floor" header names a post without embedding its text.
REPLY_HEADER = re.compile(
    r'\[b\]\s*Reply\s+to\s+\[(?P<link>pid|tid)=[^\]]+\][^\[<]*\[/(?P=link)\]'
    r'\s+Post\s+by\s+\[uid=[^\]]+\][^\r\n<]*?\[/uid\][^\[<]*\[/b\]', re.I)


def plain(markup):
    text = re.sub(r'<br\s*/?>|\[/?(?:quote|collapse)[^\]]*\]', '\n', str(markup), flags=re.I)
    return html.unescape(re.sub(r'<[^>]*>|\[[^\]]*\]', '', text)).strip()


def post_text(markup):
    markup = REPLY_HEADER.sub(r'[quote]\g<0>[/quote]', markup)
    chunks = QUOTE_TAG.split(markup)
    if len(chunks) == 1:
        return plain(markup)
    parts = []
    depth = 0
    previous_quoted = False
    for index, part in enumerate(chunks):
        if index % 2:  # The captured delimiter alternates with ordinary markup.
            depth = max(0, depth - 1) if part[1] == '/' else depth + 1
            continue
        # Emoji and images can constitute the author's entire reply.
        part = re.sub(r'\[s:([^\]]+)\]', r'（\1）', part, flags=re.I)
        part = re.sub(r'<img\b[^>]*>', '（图片）', part, flags=re.I)
        text = plain(part)
        if text:
            if parts:
                parts.append(QUOTE_DIVIDER if previous_quoted and not depth else '\n')
            parts.append(text)
            previous_quoted = depth > 0
    return ''.join(parts)


def feishu_preview(content):
    limit = 1200
    if len(content) <= limit:
        return content
    quote, divider, reply = content.rpartition(QUOTE_DIVIDER)
    if divider:
        available = limit - len(divider)
        # Leave room for the reply, even when the quoted post alone exceeds the limit.
        quote_limit = max(available // 3, available - len(reply))
        if len(quote) > quote_limit:
            quote = quote[:quote_limit - 1].rstrip() + '…'
        content = quote + divider + reply
    return content[:limit] + '\n…正文较长，点击原帖查看完整内容'
