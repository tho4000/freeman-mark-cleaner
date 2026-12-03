from collections import OrderedDict
from io import BytesIO
from queue import Queue
from threading import Condition, Thread

from PIL import Image

from video import preview


class Thumbnails:
    """Decode visible samples off the Tk thread and supersede work on zoom or seek."""

    def __init__(self):
        self.results = Queue()
        self.condition = Condition()
        self.pending = None
        self.current = None
        self.closed = False
        Thread(target=self.run, daemon=True).start()

    def request(self, generation, clip, media, frames, width):
        with self.condition:
            self.current = generation
            self.pending = generation, clip, media, frames, width
            self.condition.notify()

    def supersede(self, generation):
        with self.condition:
            self.current = generation
            self.pending = None

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify()

    def run(self):
        cache = OrderedDict()
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.closed or self.pending is not None)
                if self.closed:
                    return
                generation, clip, media, frames, width = self.pending
                self.pending = None
            for frame in dict.fromkeys(frames):
                with self.condition:
                    if self.closed or self.current != generation:
                        break
                key = clip, frame, width
                if key not in cache:
                    try:
                        data = preview(media, float(frame / media.rate), max_width=width)
                        with Image.open(BytesIO(data)) as image:
                            cache[key] = image.convert("RGB")
                    except (OSError, RuntimeError):
                        continue
                    if len(cache) > 120:
                        cache.popitem(last=False)
                cache.move_to_end(key)
                self.results.put((generation, frame, cache[key]))
            self.results.put((generation, None, None))
