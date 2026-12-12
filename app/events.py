"""Durable event publication with bounded, recoverable live subscriptions."""
import asyncio
import time


class EventBus:
    def __init__(self, store, queue_size=512):
        self.store = store
        self.subs = {}
        self.queue_size = max(1, queue_size)

    async def emit(self, mid, typ, data):
        seq = self.store.event(mid, typ, data)
        msg = {'seq': seq, 'type': typ, 'data': data, 'ts': time.time()}
        for queue in tuple(self.subs.get(mid, ())):
            try:
                queue.put_nowait(msg)
            except asyncio.QueueFull:
                # A slow socket replays durable history from its last cursor.
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait({'seq': 0, 'type': 'stream.resync_required',
                                  'data': {'reason': 'slow_consumer'}, 'ts': time.time()})
        return msg

    def subscribe(self, mid):
        queue = asyncio.Queue(maxsize=self.queue_size)
        self.subs.setdefault(mid, []).append(queue)
        return queue

    def unsubscribe(self, mid, queue):
        subscribers = self.subs.get(mid, [])
        if queue in subscribers:
            subscribers.remove(queue)
        if not subscribers:
            self.subs.pop(mid, None)
