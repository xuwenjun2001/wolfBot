import copy
import json
import unittest
from unittest.mock import Mock, patch

from monitor_state import AUTHORS, THREADS, merge_author_result, monitor_url, prepare_monitors
from test_monitor_state import legacy_state
import test_watcher
from watcher import (App, AuthorThreadClient, Client, NGAAccessError,
                     PollCancelled, parse_html_page, parse_thread_page, poll)


AUTHOR = 150058
TID = 47288722


def record(pid, author=AUTHOR, tid=TID):
    return {'pid': pid, 'tid': tid, 'authorid': author,
            'postdate': '2026-10-14 09:00', 'content': '[quote][pid=999]引用[/pid][/quote]实际发言'}


def data(pids=(41, 42), number=1, rows=2, size=20):
    return {'__T': {'tid': TID, 'subject': '主题'}, '__R': [record(pid) for pid in pids],
            '__R__ROWS': len(pids), '__ROWS': rows, '__R__ROWS_PAGE': size, '__PAGE': number}


def body(pids=(41, 42), number=1, rows=2, size=20):
    return json.dumps({'data': data(pids, number, rows, size)})


def html_body():
    return test_watcher.WatcherTests().html_body(AUTHOR).replace('tid=47559481&authorid=60916468', f'tid={TID}&authorid={AUTHOR}')


class ThreadTests(unittest.TestCase):
    def client(self, pages):
        client = AuthorThreadClient()
        def page(number):
            value = pages[number]
            if isinstance(value, Exception):
                raise value
            return parse_thread_page(value, number, AUTHOR, TID)
        client.page = Mock(side_effect=page)
        return client

    def test_scope_switch_carries_verified_pid_and_preserves_other_user_and_queues(self):
        for author, tid, other in ((60916468, 47908854, AUTHOR), (63513284, 47908854, AUTHOR), (AUTHOR, TID, 60916468)):
            with self.subTest(author=author):
                state = prepare_monitors(legacy_state())
                known = dict(record(42, author, tid), timestamp=197, date='2026-10-14 09:00', page=1)
                prior = {'monitor': 'author_search', 'search_watermark': 180,
                         'search_seen': [f'{tid}:42'],
                         'recent': [known, dict(known, tid=100, pid=999), dict(known, authorid=other, pid=1000)], 'page': 1}
                state['authors'][str(author)] = prior
                before = copy.deepcopy(state)
                updated = prepare_monitors(state)
                progress = updated['authors'][str(author)]
                self.assertEqual(progress['monitor'], 'author_thread')
                self.assertEqual(progress['thread_id'], tid)
                self.assertEqual(progress['watermark'], 42)
                self.assertEqual(progress['page'], 1)
                self.assertEqual(progress['recent'], [known])
                self.assertEqual(updated['previous_monitors'][f'{author}:author_search'], prior)
                self.assertEqual(updated['authors'][str(other)], before['authors'][str(other)])
                self.assertEqual(updated['pending'], before['pending'])
                self.assertEqual(updated['feishu_outbox'], before['feishu_outbox'])
                self.assertEqual(state, before)
                self.assertEqual(prepare_monitors(updated), updated)

    def test_client_factory_and_open_link_use_the_requested_thread(self):
        app = App.__new__(App)
        app.state = prepare_monitors(legacy_state())
        app.events = Mock()
        for author, tid in THREADS.items():
            with self.subTest(author=author):
                client = app.make_client(author, '')
                self.assertIsInstance(client, AuthorThreadClient)
                self.assertEqual((client.author, client.tid), (author, tid))
                self.assertEqual(monitor_url(author), f'https://ngabbs.com/read.php?tid={tid}&authorid={author}')
                self.assertEqual(client.url, monitor_url(author))

    def test_thread_switch_baselines_new_topic_then_notifies_only_new_posts(self):
        author, old_tid, new_tid = 60916468, 47812645, 47908854
        state = prepare_monitors(legacy_state())
        old = dict(record(999, author, old_tid), timestamp=197, date='2026-10-14 09:00', page=7)
        prior = {'monitor': 'author_thread', 'thread_id': old_tid, 'page': 7,
                 'watermark': 999, 'recent': [old], 'last_success': 197}
        state['authors'][str(author)] = prior
        before = copy.deepcopy(state)
        migrated = prepare_monitors(state)
        progress = migrated['authors'][str(author)]
        self.assertEqual((progress['thread_id'], progress['page'], progress['watermark']), (new_tid, 1, None))
        self.assertEqual(progress['recent'], [])
        self.assertEqual(migrated['previous_monitors'][f'{author}:author_thread'], prior)
        self.assertEqual(migrated['authors'][str(AUTHOR)], before['authors'][str(AUTHOR)])
        self.assertEqual(state, before)

        client = AuthorThreadClient(author=author, tid=new_tid)
        initial = {'__T': {'tid': new_tid}, '__R': [record(42, author, new_tid)],
                   '__ROWS': 1, '__R__ROWS': 1, '__R__ROWS_PAGE': 20, '__PAGE': 1}
        with patch.object(client, 'page', return_value=parse_thread_page(initial, 1, author, new_tid)):
            baseline, fresh, is_baseline = poll(client, progress)
        self.assertTrue(is_baseline)
        self.assertEqual(baseline['watermark'], 42)
        self.assertEqual(fresh, [])
        committed = merge_author_result(migrated, author, baseline, fresh, True)
        self.assertEqual(committed['pending'], before['pending'])
        self.assertEqual(committed['feishu_outbox'], before['feishu_outbox'])

        later = dict(initial, __R=[record(42, author, new_tid), record(43, author, new_tid)], __ROWS=2, __R__ROWS=2)
        with patch.object(client, 'page', return_value=parse_thread_page(later, 1, author, new_tid)):
            updated, fresh, is_baseline = poll(client, committed['authors'][str(author)])
        self.assertFalse(is_baseline)
        self.assertEqual([p['pid'] for p in fresh], [43])
        committed = merge_author_result(committed, author, updated, fresh, True)
        for queue in ('pending', 'feishu_outbox'):
            self.assertEqual(committed[queue], before[queue] + fresh)

    def test_new_author_and_changed_topic_have_separate_baselines(self):
        state = prepare_monitors(legacy_state())
        previous_author = copy.deepcopy(state['authors'][str(AUTHOR)])
        for author, pid in ((60916468, 42), (63513284, 157)):
            client = AuthorThreadClient(author=author, tid=47908854)
            sample = {'__T': {'tid': 47908854}, '__R': [record(pid, author, 47908854)],
                      '__ROWS': 1, '__R__ROWS': 1, '__R__ROWS_PAGE': 20, '__PAGE': 1}
            with patch.object(client, 'page', return_value=parse_thread_page(sample, 1, author, 47908854)):
                baseline, fresh, first_run = poll(client, state['authors'][str(author)])
            self.assertTrue(first_run)
            self.assertEqual(fresh, [])
            self.assertEqual(baseline['watermark'], pid)
            state = merge_author_result(state, author, baseline, fresh, True)
        self.assertEqual(state['authors'][str(AUTHOR)], previous_author)
        self.assertEqual(set(state['authors']), {str(uid) for uid in AUTHORS})
        self.assertEqual(prepare_monitors(state), state)

    def test_two_additional_authors_baseline_then_deliver_only_their_new_replies(self):
        original = prepare_monitors(legacy_state())
        new_uids = (67142257, 67374580)
        for uid in new_uids:
            del original['authors'][str(uid)]
        state = prepare_monitors(original)
        for uid in new_uids:
            client = App.make_client(Mock(), uid, '')
            self.assertEqual((client.author, client.tid), (uid, 47288722))
            source = data((uid,), rows=1)
            source['__R'][0]['authorid'] = uid
            with patch.object(client, 'page', return_value=parse_thread_page(source, 1, uid, TID)):
                initial, fresh, baseline = poll(client, state['authors'][str(uid)])
            self.assertTrue(baseline)
            self.assertEqual(fresh, [])
            state = merge_author_result(state, uid, initial, fresh, True)
        self.assertEqual(state['feishu_outbox'], original['feishu_outbox'])
        self.assertEqual(state['pending'], original['pending'])
        for uid in new_uids:
            client = AuthorThreadClient(author=uid, tid=TID)
            source = data((uid, uid + 1), rows=2)
            for item in source['__R']:
                item['authorid'] = uid
            with patch.object(client, 'page', return_value=parse_thread_page(source, 1, uid, TID)):
                updated, fresh, baseline = poll(client, state['authors'][str(uid)])
            self.assertFalse(baseline)
            self.assertEqual([(p['authorid'], p['pid'], p['content']) for p in fresh],
                             [(uid, uid + 1, '引用\n==================\n实际发言')])
            state = merge_author_result(state, uid, updated, fresh, True)
        self.assertEqual([p['authorid'] for p in state['feishu_outbox'][-2:]], list(new_uids))
        for uid, old_progress in original['authors'].items():
            self.assertEqual(state['authors'][uid], old_progress)

    def test_json_validates_author_topic_and_all_fields_including_pid_zero(self):
        parsed = parse_thread_page(data((0, 42)), 1, AUTHOR, TID)
        self.assertEqual([p['pid'] for p in parsed['posts']], [0, 42])
        self.assertTrue(all(p['authorid'] == AUTHOR and p['tid'] == TID for p in parsed['posts']))
        cases = []
        for key in ('postdate', 'authorid', 'pid', 'content', 'tid'):
            changed = data()
            del changed['__R'][0][key]
            cases.append(changed)
        changed = data()
        changed['__T']['tid'] = 999
        cases.append(changed)
        changed = data()
        changed['__R'][0]['authorid'] = 60916468
        cases.append(changed)
        cases.extend([data(rows=3), data((42, 42)), data((42, 41)), data(number=2)])
        for changed in cases:
            with self.subTest(changed=changed), self.assertRaises((ValueError, KeyError)):
                parse_thread_page(changed, 1, AUTHOR, TID)

    def test_html_checks_uid_tid_and_ignores_quote_pid(self):
        parsed = parse_html_page(html_body(), 1, AUTHOR, TID)
        self.assertEqual((parsed['posts'][0]['tid'], parsed['posts'][0]['pid'], parsed['posts'][0]['authorid']), (TID, 42, AUTHOR))
        for author, tid in ((60916468, TID), (AUTHOR, 999)):
            with self.assertRaises(ValueError):
                parse_html_page(html_body(), 1, author, tid)

    def test_thread_json_truncation_recovers_through_html(self):
        client = AuthorThreadClient()
        with patch.object(client, 'request', side_effect=[(200, '{'), (200, '{'), (200, html_body())]) as request, patch.object(client.cancel_event, 'wait', return_value=False):
            parsed = client.page(1)
        self.assertEqual(parsed['source'], 'HTML')
        self.assertEqual(parsed['posts'][0]['tid'], TID)
        self.assertEqual(request.call_count, 3)
        self.assertTrue(all('rand=' not in call.args[0] for call in request.call_args_list))

    def test_html_does_not_decode_entities_twice_or_remove_literal_text(self):
        original = '[quote][pid=999]wrong[/pid][/quote]<br/>new <b>post</b>'
        content = '[quote][pid=999]wrong[/pid][/quote]<br/>new &amp;#160;post &lt;value&gt;'
        page = html_body().replace(original, content)
        source = data((42,), rows=1)
        source['__R'][0]['content'] = content
        expected = parse_thread_page(source, 1, AUTHOR, TID)['posts'][0]['content']
        actual = parse_html_page(page, 1, AUTHOR, TID)['posts'][0]['content']
        self.assertEqual(actual, expected)
        self.assertEqual(actual, 'wrong\n==================\nnew &#160;post <value>')

    def test_html_quote_cannot_supply_a_post_identity_or_content_field(self):
        body = html_body().replace('[pid=999]wrong[/pid]',
                                   "<a id='pid999Anchor'></a><b id='postcontent99'>wrong</b>")
        posts = parse_html_page(body, 1, AUTHOR, TID)['posts']
        self.assertEqual([(p['pid'], p['content']) for p in posts],
                         [(42, 'wrong\n==================\nnew post')])

    def test_both_sources_truncated_leave_thread_progress_unchanged(self):
        client = AuthorThreadClient()
        state = {'watermark': 40, 'page': 1, 'recent': [], 'pending': []}
        before = copy.deepcopy(state)
        with patch.object(client, 'request', side_effect=[(200, '{'), (200, '{'), (200, html_body()[:-7])]), patch.object(client.cancel_event, 'wait', return_value=False):
            with self.assertRaises(ValueError):
                poll(client, state)
        self.assertEqual(state, before)

    def test_thread_busy_retries_every_half_second_but_login_does_not(self):
        for text, expected in (('服务器忙,请稍后重试', 2), ('你必须登录', 1)):
            client = AuthorThreadClient()
            error = (200, json.dumps({'error': ['2048:' + text]}))
            with patch.object(Client, 'request', side_effect=[error, (200, body())]) as request, patch.object(client.cancel_event, 'wait', return_value=False) as wait:
                if expected == 1:
                    with self.assertRaises(NGAAccessError):
                        client.page(1)
                    wait.assert_not_called()
                else:
                    client.page(1)
                    wait.assert_called_once_with(0.5)
                self.assertEqual(request.call_count, expected)

    def test_thread_busy_retry_can_be_cancelled(self):
        client = AuthorThreadClient()
        error = (503, '')
        with patch.object(Client, 'request', return_value=error), patch.object(client.cancel_event, 'wait', return_value=True):
            with self.assertRaises(PollCancelled):
                client.page(1)

    def test_baseline_reads_latest_page_without_alerting_history(self):
        client = self.client({1: data((0, 1), rows=6, size=2), 3: data((4, 5), number=3, rows=6, size=2)})
        updated, fresh, baseline = poll(client, {'watermark': None})
        self.assertTrue(baseline)
        self.assertEqual(fresh, [])
        self.assertEqual(updated['watermark'], 5)
        self.assertEqual(updated['page'], 3)
        self.assertEqual([call.args[0] for call in client.page.call_args_list], [1, 3])

    def test_catchup_walks_back_across_pages_then_deduplicates(self):
        client = self.client({1: data((1, 2), rows=6, size=2), 2: data((3, 4), number=2, rows=6, size=2), 3: data((5, 6), number=3, rows=6, size=2)})
        updated, fresh, _ = poll(client, {'watermark': 3, 'recent': []})
        self.assertEqual([p['pid'] for p in fresh], [4, 5, 6])
        self.assertEqual([call.args[0] for call in client.page.call_args_list], [1, 3, 2])
        repeated, fresh, _ = poll(client, updated)
        self.assertEqual(fresh, [])
        self.assertEqual(len(repeated['pending']), 3)

    def test_saved_page_checks_latest_without_requiring_older_read_pages(self):
        client = self.client({1: ValueError('旧页楼层缺失'),
                              3: data((5, 6), number=3, rows=6, size=2)})
        updated, fresh, baseline = poll(client, {'watermark': 5, 'page': 3})
        self.assertFalse(baseline)
        self.assertEqual([p['pid'] for p in fresh], [6])
        self.assertEqual((updated['page'], updated['watermark']), (3, 6))
        self.assertEqual([call.args[0] for call in client.page.call_args_list], [3])

    def test_saved_page_catchup_checks_newer_pages_then_reuses_verified_page(self):
        client = self.client({1: ValueError('旧页楼层缺失'),
                              2: data((3, 4), number=2, rows=6, size=2),
                              3: data((5, 6), number=3, rows=6, size=2)})
        updated, fresh, _ = poll(client, {'watermark': 3, 'page': 2})
        self.assertEqual([p['pid'] for p in fresh], [4, 5, 6])
        self.assertEqual((updated['page'], updated['watermark']), (3, 6))
        self.assertEqual([call.args[0] for call in client.page.call_args_list], [2, 3])

    def test_saved_page_does_not_skip_failed_page_with_unread_posts(self):
        client = self.client({2: TimeoutError(),
                              3: data((5, 6), number=3, rows=6, size=2)})
        state = {'watermark': 3, 'page': 3, 'recent': [], 'pending': []}
        before = copy.deepcopy(state)
        with self.assertRaises(TimeoutError):
            poll(client, state)
        self.assertEqual(state, before)
        self.assertEqual([call.args[0] for call in client.page.call_args_list], [3, 2])

    def test_catchup_failure_never_advances_watermark_or_enqueues_partial_posts(self):
        client = self.client({1: data((1, 2), rows=6, size=2), 2: TimeoutError(), 3: data((5, 6), number=3, rows=6, size=2)})
        state = {'watermark': 3, 'page': 2, 'recent': [], 'pending': []}
        before = copy.deepcopy(state)
        with self.assertRaises(TimeoutError):
            poll(client, state)
        self.assertEqual(state, before)

    def test_appended_page_during_catchup_is_also_checked(self):
        client = self.client({1: data((1, 2), rows=4, size=2), 2: data((3, 4), number=2, rows=6, size=2), 3: data((5, 6), number=3, rows=6, size=2)})
        updated, fresh, _ = poll(client, {'watermark': 3})
        self.assertEqual([p['pid'] for p in fresh], [4, 5, 6])
        self.assertEqual(updated['watermark'], 6)
        self.assertEqual(updated['page'], 3)


if __name__ == '__main__':
    unittest.main()
