import asyncio
import unittest
from desk.infra.free_router import Provider, FreeReadRouter

class FreeRouterTests(unittest.TestCase):
    def test_failover_and_budget(self):
        async def run():
            async def broken(method, params):
                raise RuntimeError("429")
            async def healthy(method, params):
                return {"value": 42}
            a = Provider("a", broken, 1, 3600, {"getBalance": 1})
            b = Provider("b", healthy, 1, 3600, {"getBalance": 1})
            router = FreeReadRouter([a, b])
            self.assertEqual(await router.read("getBalance", []), {"value": 42})
            self.assertEqual(a.failures, 1)
            with self.assertRaises(RuntimeError):
                await router.read("getBalance", [])
            with self.assertRaises(ValueError):
                await router.read("sendTransaction", [])
        asyncio.run(run())

    def test_unknown_cost_is_denied(self):
        async def run():
            async def unexpected(method, params):
                self.fail("Unknown cost must not call provider")
            router = FreeReadRouter([Provider("a", unexpected, 100, 3600, {})])
            with self.assertRaises(RuntimeError):
                await router.read("getBalance", [])
        asyncio.run(run())
