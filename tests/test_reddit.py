"""Public Reddit posts via old.reddit.com JSON: links, parsing, video+audio merge, repost."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from bot import VideoBot
from link_utils import canonical_url, extract_urls, is_supported_url, source_log_key, to_embed_url
from media_cache import MediaCache
from mp4_info import inspect_mp4
from social_posts import fetch_social_post, parse_reddit_json
import test_repost_integration as base  # Module import: its tests are not collected twice.
from test_repost_integration import Response, Session as BaseSession

SOURCE = 'https://www.reddit.com/comments/1abc2de'
VIDEO = 'https://v.redd.it/vid123/DASH_720.mp4?source=fallback'


def listing(**data):
    post = {'id': '1abc2de', 'title': 'Cool clip', 'selftext': '', 'author': 'someone',
            'subreddit': 'nextfuckinglevel', **data}
    return [{'kind': 'Listing', 'data': {'children': [{'kind': 't3', 'data': post}]}},
            {'kind': 'Listing', 'data': {'children': []}}]


def video_post(has_audio=True):
    return listing(is_video=True, media={'reddit_video': {'fallback_url': VIDEO, 'has_audio': has_audio}})


def gallery_post(count=3):
    ids = [f'img{n}' for n in range(count)]
    return listing(is_gallery=True,
                   gallery_data={'items': [{'media_id': i} for i in reversed(ids)]},
                   media_metadata={i: {'status': 'valid', 'e': 'Image', 'm': 'image/jpg',
                                       's': {'u': f'https://preview.redd.it/{i}.jpg?width=640&s=abc'}} for i in ids})


class LinkTests(unittest.TestCase):
    def test_reddit_links(self):
        for link in ('https://www.reddit.com/r/nextfuckinglevel/comments/1abc2de/cool_clip/',
                     'https://old.reddit.com/r/nextfuckinglevel/comments/1abc2de/',
                     'https://reddit.com/comments/1abc2de', 'https://redd.it/1abc2de',
                     'https://m.reddit.com/r/x_y/comments/1abc2de/t/?utm_source=share'):
            with self.subTest(link=link):
                self.assertEqual(extract_urls(link), [SOURCE])
        self.assertEqual(source_log_key(SOURCE), 'reddit:1abc2de')
        self.assertEqual(to_embed_url(SOURCE), SOURCE)
        for bad in ('https://www.reddit.com/r/nextfuckinglevel/', 'https://www.reddit.com/user/x/',
                    'https://www.reddit.com/r/x/s/AbCdEf', 'https://evilreddit.com/comments/1abc2de'):
            with self.subTest(bad=bad):
                self.assertFalse(is_supported_url(bad))
        self.assertEqual(canonical_url('https://redd.it/1abc2de'), SOURCE)


class ParseTests(unittest.TestCase):
    def test_video_gets_audio_candidates(self):
        post = parse_reddit_json(video_post())
        self.assertEqual((post.platform, post.author, post.original), ('Reddit', 'u/someone', 'Cool clip'))
        self.assertEqual(post.video_url, VIDEO)
        self.assertEqual(post.audio_urls[0], 'https://v.redd.it/vid123/DASH_AUDIO_128.mp4')
        self.assertTrue(post.has_video and post.media_complete)
        self.assertEqual(parse_reddit_json(video_post(has_audio=False)).audio_urls, ())

    def test_gallery_keeps_order_and_title_plus_text(self):
        post = parse_reddit_json(gallery_post())
        self.assertEqual([u.split('/')[-1].split('?')[0] for u in post.image_urls], ['img2.jpg', 'img1.jpg', 'img0.jpg'])
        self.assertTrue(post.media_complete)
        text = parse_reddit_json(listing(selftext='Body text'))
        self.assertEqual(text.original, 'Cool clip\n\nBody text')
        self.assertFalse(text.has_media)

    def test_image_crosspost_and_rejections(self):
        image = parse_reddit_json(listing(post_hint='image', url='https://i.redd.it/pic.jpeg'))
        self.assertEqual(image.image_urls, ('https://i.redd.it/pic.jpeg',))
        cross = parse_reddit_json(listing(crosspost_parent_list=[video_post()[0]['data']['children'][0]['data']]))
        self.assertEqual(cross.video_url, VIDEO)
        self.assertIsNone(parse_reddit_json(listing(removed_by_category='moderator')))
        self.assertIsNone(parse_reddit_json({'error': 403}))
        self.assertIsNone(parse_reddit_json(gallery_post(31)))
        bad = gallery_post()
        bad[0]['data']['children'][0]['data']['media_metadata']['img1']['s']['u'] = 'https://evil.example/x.jpg'
        self.assertIsNone(parse_reddit_json(bad))
        link = parse_reddit_json(listing(post_hint='link', url='https://example.com/article'))
        self.assertFalse(link.has_media)


def sample(path, *, audio):
    inputs = ['-f', 'lavfi', '-i', 'color=c=red:s=64x64:d=1']
    if audio:
        inputs = ['-f', 'lavfi', '-i', 'sine=d=1']
    codec = ['-c:a', 'aac'] if audio else ['-c:v', 'libx264', '-pix_fmt', 'yuv420p']
    subprocess.run(['ffmpeg', '-v', 'error', '-y', *inputs, *codec, str(path)], check=True)
    return path.read_bytes()


@unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg required')
class RepostTests(unittest.IsolatedAsyncioTestCase):
    bot = base.RepostIntegrationTests.bot
    message = base.RepostIntegrationTests.message

    @classmethod
    def setUpClass(cls):
        folder = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, folder)
        cls.video = sample(folder / 'v.mp4', audio=False)
        cls.audio = sample(folder / 'a.mp4', audio=True)

    async def asyncSetUp(self):
        self.cache = MediaCache()
        self.addAsyncCleanup(self.cache.close)

    def session(self, page, *, audio=True):
        test = self

        class Session(BaseSession):
            def get(self, url, **kwargs):
                self.gets.append((url, kwargs.get('params')))
                if url == 'https://old.reddit.com/comments/1abc2de.json':
                    return Response(page)
                if 'DASH_720' in url:
                    return Response(test.video)
                if 'DASH_AUDIO_128' in url and audio:
                    return Response(test.audio)
                if 'preview.redd.it' in url:
                    return Response(b'\xff\xd8\xff' + url.encode())
                return Response({}, 403)
        return Session()

    async def fetch(self, session):
        with patch('social_posts.detect_source_language', return_value='ru'):
            return await fetch_social_post(session, SOURCE, translate=True)

    async def test_video_is_merged_with_its_audio(self):
        session = self.session(video_post())
        post = await self.fetch(session)
        self.assertEqual(session.gets[0], ('https://old.reddit.com/comments/1abc2de.json', {'raw_json': '1'}))
        msg, current, rights = self.message(SOURCE)
        with patch('bot.run_media', new_callable=AsyncMock) as worker:
            await VideoBot.repost_message(self.bot(session), msg, post, SOURCE, rights)
        worker.assert_not_awaited()
        _, uploads, _ = session.sent[0]
        with tempfile.NamedTemporaryFile(suffix='.mp4') as out:
            out.write(uploads[0][1])
            out.flush()
            info = inspect_mp4(Path(out.name))
        self.assertEqual((info.video_codecs, info.audio_codecs), (('avc1',), ('mp4a',)))
        current.delete.assert_awaited_once()

    async def test_missing_audio_sends_video_but_keeps_source(self):
        session = self.session(video_post(), audio=False)
        post = await self.fetch(session)
        msg, current, rights = self.message(SOURCE)
        await VideoBot.repost_message(self.bot(session), msg, post, SOURCE, rights)
        self.assertEqual(len(session.sent[0][1]), 1)
        current.delete.assert_not_awaited()

    async def test_gallery_reposts_all_images(self):
        session = self.session(gallery_post())
        post = await self.fetch(session)
        msg, current, rights = self.message(SOURCE)
        await VideoBot.repost_message(self.bot(session), msg, post, SOURCE, rights)
        self.assertEqual(len(session.sent[0][1]), 3)
        current.delete.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
