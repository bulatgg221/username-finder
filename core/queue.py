import asyncio


class WakeQueue:
    """The durable queue is in SQLite. This single-slot queue only wakes the worker."""

    def __init__(self):
        self.queue = asyncio.Queue(maxsize=1)

    def wake(self):
        if self.queue.empty():
            self.queue.put_nowait(None)

    async def wait(self, timeout=1):
        try:
            await asyncio.wait_for(self.queue.get(), timeout)
        except TimeoutError:
            pass
