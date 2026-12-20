import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager


class BoundedThreadSensitiveExecutorPool:
    def __init__(self, size, thread_name_prefix):
        if size < 1:
            raise ValueError("Executor pool size must be positive.")
        self._executors = tuple(
            ThreadPoolExecutor(
                max_workers=1,
                thread_name_prefix=f"{thread_name_prefix}-{index}",
            )
            for index in range(size)
        )
        self._available = asyncio.LifoQueue(maxsize=size)
        for executor in self._executors:
            self._available.put_nowait(executor)

    @asynccontextmanager
    async def lease(self):
        executor = await self._available.get()
        try:
            yield executor
        finally:
            self._available.put_nowait(executor)

    def shutdown(self):
        for executor in self._executors:
            executor.shutdown(wait=True, cancel_futures=True)
