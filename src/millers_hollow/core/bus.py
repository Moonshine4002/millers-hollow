import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class Output:
    channel: str
    content: str
    stream: bool = False
    end: bool = False
    structured: bool = False
    field: str = ''
    speaker: UUID | None = None


@dataclass(frozen=True)
class Subscription:
    handler: Callable[[Output], Awaitable[None]]
    queue: asyncio.Queue[Output]
    task: asyncio.Task[None]


class OutputBus:
    def __init__(self) -> None:
        self.subscribers: dict[str, Subscription] = {}

    def restart(self) -> None:
        pass

    @staticmethod
    async def consume(
        handler: Callable[[Output], Awaitable[None]],
        queue: asyncio.Queue[Output],
    ) -> None:
        while True:
            try:
                output = await queue.get()
            except asyncio.QueueShutDown:
                break
            try:
                await handler(output)
            finally:
                queue.task_done()

    def subscribe(
        self,
        name: str,
        handler: Callable[[Output], Awaitable[None]],
    ) -> None:
        queue = asyncio.Queue[Output]()
        task = asyncio.create_task(self.consume(handler, queue))
        self.subscribers[name] = Subscription(handler, queue, task)

    async def unsubscribe(self, name: str) -> None:
        sub = self.subscribers.pop(name)
        sub.queue.shutdown()
        await sub.task

    def publish(self, output: Output) -> None:
        for sub in self.subscribers.values():
            sub.queue.put_nowait(output)

    async def flush(self) -> None:
        await asyncio.gather(*(sub.queue.join() for sub in self.subscribers.values()))

    async def close(self) -> None:
        subscribers = self.subscribers
        self.subscribers = {}
        for sub in subscribers.values():
            sub.queue.shutdown()
        await asyncio.gather(*(subscriber.task for subscriber in subscribers.values()))
