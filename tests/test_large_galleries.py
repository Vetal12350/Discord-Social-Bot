"""Galleries over Discord's 10-file limit go out as several webhook messages, all or nothing."""
import unittest
from unittest.mock import AsyncMock

from bot import VideoBot
from media_cache import MediaCache
from social_posts import SocialPost
from tiktok_photos import MAX_SLIDES
import test_repost_integration as base  # Module import: its tests are not collected twice.
from test_repost_integration import Response, Session as BaseSession
from webhook_repost import WebhookFailure

SOURCE = 'https://x.com/i/status/2121543668607942804'


def gallery(count, *, original='Twenty photos'):
    return SocialPost(platform='X / Twitter', author='A', handle='a', original=original,
                      translation=None, has_media=True, language='ru',
                      image_urls=tuple(f'https://pbs.twimg.com/media/{n}.jpg' for n in range(1, count + 1)))


class Session(BaseSession):
    def __init__(self, *, fail_part=None, size=100):
        super().__init__()
        self.fail_part, self.size, self.deleted = fail_part, size, []

    def get(self, url, **kwargs):
        return Response(b'\xff\xd8\xff' + b'x' * self.size)

    def post(self, endpoint, **kwargs):
        self.failure = '403' if len(self.sent) + 1 == self.fail_part else None
        response = super().post(endpoint, **kwargs)
        response.body = response.body.replace(b'"id": "123"', b'"id": "%d"' % (100 + len(self.sent)))
        return response

    def delete(self, endpoint, **kwargs):
        self.deleted.append((endpoint.rsplit('/', 1)[-1], kwargs.get('params')))
        return Response(b'', 204)


class LargeGalleryTests(unittest.IsolatedAsyncioTestCase):
    bot = base.RepostIntegrationTests.bot
    message = base.RepostIntegrationTests.message

    async def asyncSetUp(self):
        self.cache = MediaCache()
        self.addAsyncCleanup(self.cache.close)

    async def test_23_photos_are_three_messages_and_only_the_first_has_text(self):
        session = Session()
        msg, current, rights = self.message(SOURCE)
        await VideoBot.repost_message(self.bot(session), msg, gallery(23), SOURCE, rights)
        self.assertEqual([len(uploads) for _, uploads, _ in session.sent], [10, 10, 3])
        contents = [p['content'] for p, _, _ in session.sent]
        self.assertIn('Twenty photos', contents[0])
        self.assertEqual(contents[1:], ['', ''])
        self.assertEqual(session.sent[2][1][-1][0], 'photo_23.jpg')
        current.delete.assert_awaited_once()

    async def test_failed_later_part_removes_sent_parts_and_keeps_source(self):
        session = Session(fail_part=3)
        msg, current, rights = self.message(SOURCE)
        with self.assertRaises(WebhookFailure) as caught:
            await VideoBot.repost_message(self.bot(session), msg, gallery(23), SOURCE, rights)
        self.assertEqual([m for m, _ in session.deleted], ['101', '102'])
        self.assertFalse(caught.exception.uncertain)
        current.delete.assert_not_awaited()

    async def test_parts_also_split_by_upload_size(self):
        session = Session(size=4 * 1024 * 1024)  # 19 MiB per message -> 4 photos each.
        msg, current, rights = self.message(SOURCE)
        await VideoBot.repost_message(self.bot(session), msg, gallery(9), SOURCE, rights)
        self.assertEqual([len(uploads) for _, uploads, _ in session.sent], [4, 4, 1])

    async def test_more_than_three_messages_is_refused_before_sending(self):
        session = Session(size=10 * 1024 * 1024)  # One photo per message.
        msg, current, rights = self.message(SOURCE)
        with self.assertRaises(WebhookFailure):
            await VideoBot.repost_message(self.bot(session), msg, gallery(4), SOURCE, rights)
        self.assertEqual(session.sent, [])

    def test_cap_is_thirty(self):
        self.assertEqual(MAX_SLIDES, 30)


if __name__ == '__main__':
    unittest.main()
