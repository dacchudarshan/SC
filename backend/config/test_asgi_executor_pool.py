import asyncio
import threading
import time
import unittest

from asgiref.sync import ThreadSensitiveContext, sync_to_async

from config.asgi_executor_pool import BoundedThreadSensitiveExecutorPool


class BoundedThreadSensitiveExecutorPoolTests(unittest.IsolatedAsyncioTestCase):
    async def test_reuses_thread_and_bounds_concurrent_requests(self):
        pool = BoundedThreadSensitiveExecutorPool(
            size=2,
            thread_name_prefix="test-http",
        )
        active = 0
        max_active = 0
        active_lock = threading.Lock()

        def observe_worker():
            nonlocal active, max_active
            with active_lock:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.02)
            with active_lock:
                active -= 1
            return threading.get_ident()

        async def request():
            async with pool.lease() as executor:
                async with ThreadSensitiveContext(executor=executor):
                    async with ThreadSensitiveContext():
                        return await sync_to_async(observe_worker)()

        try:
            first_thread = await request()
            second_thread = await request()
            self.assertEqual(first_thread, second_thread)

            thread_ids = await asyncio.gather(*(request() for _ in range(6)))
            self.assertEqual(max_active, 2)
            self.assertLessEqual(len(set(thread_ids)), 2)
        finally:
            pool.shutdown()
