"""Low-FPS X GIFs keep every source frame (a short '6' frame was dropped by fps=15)."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from animation import PROFILES, SourceInfo, conversion_command, convert_animation


def source_video(folder: Path, durations_ms) -> Path:
    """A real GIF with per-frame delays converted to H.264 MP4, as X serves GIFs."""
    from PIL import Image
    frames = [Image.new('RGB', (560, 500), color) for color in ('red', 'blue', 'green', 'yellow')]
    gif = folder / 'source.gif'
    frames[0].save(gif, save_all=True, append_images=frames[1:len(durations_ms)],
                   duration=list(durations_ms), loop=0)
    video = folder / 'source.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(gif), '-fps_mode', 'vfr',
                    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(video)], check=True)
    return video


class LowFpsTests(unittest.TestCase):
    def test_low_fps_source_is_not_resampled(self):
        source = SourceInfo(0.49, 560, 500, frame_count=4, frame_rate=8.16)
        self.assertTrue(source.preserve_frames)
        command, _, _ = conversion_command('ffmpeg', Path('/tmp/s.mp4'), source, gif=False, profile=PROFILES[0])
        self.assertNotIn('fps=', command[command.index('-vf') + 1])
        self.assertFalse(SourceInfo(6.0, 1920, 1080, frame_rate=30).preserve_frames)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg required')
class ConversionTests(unittest.IsolatedAsyncioTestCase):
    async def test_reported_gif_keeps_all_four_frames_and_its_length(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            video = source_video(folder, (150, 40, 160, 140))
            source = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                           '-of', 'csv=p=0', str(video)], capture_output=True, text=True,
                                          check=True).stdout)
            _, result = await convert_animation(video, folder, 19 * 1024 * 1024)
        self.assertEqual(result['frames'], 4)
        # Before the fix: 0.399 s for every such clip (as logged on the VPS), the tail was cut.
        self.assertAlmostEqual(result['duration'], source, delta=0.02)


if __name__ == '__main__':
    unittest.main()
