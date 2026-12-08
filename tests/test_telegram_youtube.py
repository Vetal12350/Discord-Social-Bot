"""Public Telegram channel posts and YouTube Shorts: parsing and webhook repost."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from bot import VideoBot
from link_utils import canonical_url, extract_urls, is_supported_url, source_log_key, to_embed_url
from media_cache import MediaCache
from social_posts import fetch_social_post, parse_telegram_html
import test_repost_integration as base  # Module import: its tests are not collected twice.
from test_repost_integration import Response, Session as BaseSession, mp4

TG = 'https://t.me/somechannel/1234'
SHORT = 'https://www.youtube.com/shorts/aqz-KE-bpKQ'
CDN = 'https://cdn4.telesco.pe/file/'

# Shape of t.me/<channel>/<id>?embed=1 (tgme_widget_message_*), trimmed.
TG_HTML = f'''<html><body>
<div class="tgme_widget_message js-widget_message" data-post="somechannel/1234">
 <div class="tgme_widget_message_bubble">
  <div class="tgme_widget_message_author accent_color"><a class="tgme_widget_message_owner_name" href="https://t.me/somechannel"><span dir="auto">Some &amp; Channel</span></a></div>
  <div class="tgme_widget_message_grouped_wrap"><div class="tgme_widget_message_grouped">
   <a class="tgme_widget_message_photo_wrap grouped_media_wrap" href="https://t.me/somechannel/1234?single" style="width:100%;background-image:url('{CDN}a1.jpg')"></a>
   <a class="tgme_widget_message_photo_wrap grouped_media_wrap" href="https://t.me/somechannel/1235?single" style="background-image:url(&quot;{CDN}a2.jpg&quot;)"></a>
   <a class="tgme_widget_message_video_player grouped_media_wrap" href="https://t.me/somechannel/1236?single">
    <i class="tgme_widget_message_video_thumb" style="background-image:url('{CDN}thumb.jpg')"></i>
    <div class="tgme_widget_message_video_wrap"><video src="{CDN}v1.mp4?token=x" class="tgme_widget_message_video js-message_video" muted playsinline></video></div>
   </a>
  </div></div>
  <div class="tgme_widget_message_text js-message_text" dir="auto">Hello <b>world</b><br/>line two <i class="emoji" style="background-image:url('//telegram.org/img/emoji.png')"><b>🔥</b></i> <a href="https://example.com">link</a></div>
  <a class="tgme_widget_message_link_preview" href="https://example.com"><i class="link_preview_right_image" style="background-image:url('{CDN}preview.jpg')"></i><div class="link_preview_description">Preview text</div></a>
 </div>
</div></body></html>'''


class TelegramParseTests(unittest.TestCase):
    def test_album_text_author_and_ordered_media(self):
        post = parse_telegram_html(TG_HTML, 'somechannel')
        self.assertEqual(post.platform, 'Telegram')
        self.assertEqual(post.author, 'Some & Channel')
        self.assertEqual(post.original, 'Hello world\nline two 🔥 link')
        self.assertEqual(post.image_urls, (CDN + 'a1.jpg', CDN + 'a2.jpg'))
        self.assertEqual(post.video_url, CDN + 'v1.mp4?token=x')
        self.assertTrue(post.has_media and post.has_video and post.media_complete)

    def test_unknown_media_keeps_the_source_and_errors_are_rejected(self):
        doc = TG_HTML.replace('tgme_widget_message_link_preview', 'tgme_widget_message_document_wrap')
        self.assertFalse(parse_telegram_html(doc, 'somechannel').media_complete)
        self.assertIsNone(parse_telegram_html('<div class="tgme_widget_message_error">Post not found</div>', 'x'))
        self.assertIsNone(parse_telegram_html('<html></html>', 'somechannel'))

    def test_two_videos_or_unsafe_cdn_are_never_published_partially(self):
        two = TG_HTML.replace('</a>\n  </div></div>', f'</a><video src="{CDN}v2.mp4" class="tgme_widget_message_video"></video>\n  </div></div>')
        self.assertIsNone(parse_telegram_html(two, 'somechannel'))
        evil = TG_HTML.replace(CDN + 'a2.jpg', 'https://evil.example/a2.jpg')
        self.assertIsNone(parse_telegram_html(evil, 'somechannel'))

    def test_too_big_video_without_src_is_still_a_video(self):
        big = TG_HTML.replace(f'<video src="{CDN}v1.mp4?token=x"', '<video')
        post = parse_telegram_html(big, 'somechannel')
        self.assertTrue(post.has_video)
        self.assertEqual(post.video_url, '')


class LinkTests(unittest.TestCase):
    def test_telegram_and_shorts_links(self):
        for link in ('https://t.me/somechannel/1234', 'https://t.me/s/somechannel/1234?single',
                     'https://telegram.me/somechannel/1234/'):
            with self.subTest(link=link):
                self.assertEqual(extract_urls(link), [TG])
        self.assertEqual(source_log_key(TG), 'telegram:1234')
        self.assertEqual(to_embed_url(TG), TG)
        for link in ('https://youtube.com/shorts/aqz-KE-bpKQ?si=abc', 'https://m.youtube.com/shorts/aqz-KE-bpKQ'):
            with self.subTest(link=link):
                self.assertEqual(extract_urls(link), [SHORT])
        self.assertEqual(source_log_key(SHORT), 'youtube:aqz-KE-bpKQ')
        self.assertEqual(to_embed_url(SHORT), SHORT)
        self.assertEqual(canonical_url(SHORT), SHORT)
        for bad in ('https://t.me/c/123456/7', 'https://t.me/joinchat/abc', 'https://t.me/somechannel',
                    'https://t.me/+abcdef/1', 'https://www.youtube.com/watch?v=aqz-KE-bpKQ',
                    'https://www.youtube.com/shorts/short'):
            with self.subTest(bad=bad):
                self.assertFalse(is_supported_url(bad))


class Session(BaseSession):
    def __init__(self, html=TG_HTML):
        super().__init__()
        self.html = html

    def get(self, url, **kwargs):
        self.gets.append((url, kwargs.get('params')))
        if 'youtube.com/oembed' in url:
            return Response({'title': 'My short #fun', 'author_name': 'Tuber'})
        if url.startswith('https://t.me/'):
            return Response(self.html.encode())
        if url.endswith('.jpg'):
            return Response(b'\xff\xd8\xff' + url.encode())
        if '.mp4' in url:
            return Response(mp4())
        return Response({}, 404)


class RepostTests(unittest.IsolatedAsyncioTestCase):
    bot = base.RepostIntegrationTests.bot
    message = base.RepostIntegrationTests.message

    async def asyncSetUp(self):
        self.cache = MediaCache()
        self.addAsyncCleanup(self.cache.close)

    async def fetch(self, session, source):
        with patch('social_posts.detect_source_language', return_value='ru'):
            return await fetch_social_post(session, source, translate=True)

    async def test_telegram_album_reposts_all_media_like_x(self):
        session = Session()
        post = await self.fetch(session, TG)
        self.assertEqual(session.gets[0], ('https://t.me/somechannel/1234', {'embed': '1', 'mode': 'tme'}))
        msg, current, rights = self.message(TG)
        with patch('bot.run_media', new_callable=AsyncMock) as worker:
            await VideoBot.repost_message(self.bot(session), msg, post, TG, rights)
        worker.assert_not_awaited()
        payload, uploads, _ = session.sent[0]
        self.assertIn('Hello world', payload['content'])
        self.assertEqual([name for name, _ in uploads], ['video.mp4', 'photo_1.jpg', 'photo_2.jpg'])
        current.delete.assert_awaited_once()

    async def test_telegram_video_failure_falls_back_to_post_link_without_worker(self):
        session = Session(f'''<div class="tgme_widget_message_owner_name"><span>Chan</span></div>
<video class="tgme_widget_message_video"></video>
<div class="tgme_widget_message_text">Big video</div>''')
        post = await self.fetch(session, TG)
        self.assertEqual(post.image_urls, ())
        msg, current, rights = self.message(TG)
        with patch('bot.run_media', new_callable=AsyncMock) as worker:
            await VideoBot.repost_message(self.bot(session), msg, post, TG, rights)
        worker.assert_not_awaited()
        payload, uploads, _ = session.sent[0]
        self.assertEqual(uploads, [])
        self.assertTrue(payload['content'].endswith('\n' + TG))
        self.assertEqual(payload['flags'], 0)

    async def test_shorts_post_title_with_native_player_and_no_download(self):
        session = Session()
        post = await self.fetch(session, SHORT)
        self.assertEqual((post.platform, post.author, post.original), ('YouTube', 'Tuber', 'My short #fun'))
        msg, current, rights = self.message(SHORT)
        with patch('bot.run_media', new_callable=AsyncMock) as worker:
            await VideoBot.repost_message(self.bot(session), msg, post, SHORT, rights)
        worker.assert_not_awaited()
        payload, uploads, _ = session.sent[0]
        self.assertEqual(uploads, [])
        self.assertIn('My short #fun', payload['content'])
        self.assertTrue(payload['content'].endswith('\n' + SHORT))
        self.assertEqual(payload['flags'], 0)
        current.delete.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
