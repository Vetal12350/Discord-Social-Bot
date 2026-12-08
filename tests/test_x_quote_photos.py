"""Photos of a quoted tweet are reposted after the post's own photos."""
import unittest

from social_posts import parse_x_data


def photos(*names):
    return {'photos': [{'type': 'photo', 'url': f'https://pbs.twimg.com/media/{n}.jpg'} for n in names],
            'all': [{'type': 'photo'} for _ in names]}


def status(media=None, quote=None, text='Look at this'):
    data = {'text': text, 'lang': 'en', 'author': {'name': 'A', 'screen_name': 'a'}}
    if media:
        data['media'] = media
    if quote:
        data['quote'] = quote
    return {'code': 200, 'status': data}


class QuotePhotoTests(unittest.TestCase):
    def test_quote_photos_follow_own_photos(self):
        post = parse_x_data(status(photos('own'), status(photos('q1', 'q2'), text='quoted')['status']))
        self.assertEqual([u.rsplit('/', 1)[1] for u in post.image_urls], ['own.jpg', 'q1.jpg', 'q2.jpg'])
        self.assertTrue(post.media_complete)

    def test_text_post_quoting_photos_becomes_a_media_post(self):
        post = parse_x_data(status(quote=status(photos('q1'))['status']))
        self.assertTrue(post.has_media)
        self.assertEqual(len(post.image_urls), 1)

    def test_quote_with_video_keeps_the_source(self):
        quote = status({'videos': [{'type': 'video'}], 'all': [{'type': 'video'}]})['status']
        post = parse_x_data(status(photos('own'), quote))
        self.assertFalse(post.media_complete)
        self.assertEqual(len(post.image_urls), 1)


if __name__ == '__main__':
    unittest.main()
