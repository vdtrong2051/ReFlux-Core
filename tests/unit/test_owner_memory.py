import gc, unittest, weakref
from scripts.owner_memory import OwnerMemory, real_manual


class Cycle:
    pass


class MemoryTests(unittest.TestCase):
    def tearDown(self):
        if OwnerMemory._holder:
            OwnerMemory._holder.release("test-cleanup")
        gc.enable()

    def test_preexisting_frozen(self):
        gc.freeze()
        p = OwnerMemory()
        p.prepare(True, "initial")
        self.assertTrue(gc.isenabled())
        self.assertGreater(gc.get_freeze_count(), 0)
        p.release("end")
        self.assertFalse(p.active)
        self.assertEqual(p.entries, p.releases)
        self.assertEqual(p.initial_threshold, gc.get_threshold())

    def test_dynamic_cycles_collected(self):
        p = OwnerMemory()
        p.prepare(True, "initial")
        x = Cycle()
        x.cycle = x
        r = weakref.ref(x)
        del x
        gc.collect(2)
        self.assertIsNone(r())
        p.release("end")

    def test_frozen_cycle_reclaimed_on_release(self):
        x = Cycle()
        x.cycle = x
        r = weakref.ref(x)
        p = OwnerMemory()
        p.prepare(True, "initial")
        del x
        gc.collect(2)
        self.assertIsNotNone(r())
        p.release("end")
        self.assertIsNone(r())

    def test_repeated_transitions(self):
        p = OwnerMemory()
        threshold = gc.get_threshold()
        for n in range(4):
            p.prepare(True, "map")
            p.prepare(True, "start")
            p.release("stop")
            p.release("disconnect")
        self.assertEqual((p.entries, p.releases), (4, 4))
        self.assertTrue(gc.isenabled())
        self.assertEqual(gc.get_threshold(), threshold)

    def test_noneligible(self):
        p = OwnerMemory()
        p.prepare(False, "sandbox")
        self.assertEqual(p.entries, 0)

    def test_second_owner_rejected(self):
        p = OwnerMemory()
        p.prepare(True, "first")
        q = OwnerMemory()
        with self.assertRaises(RuntimeError):
            q.prepare(True, "second")
        p.release("end")

    def test_disabled_rejected(self):
        gc.disable()
        p = OwnerMemory()
        try:
            with self.assertRaises(RuntimeError):
                p.prepare(True, "initial")
        finally:
            gc.enable()

    def test_real_manual(self):
        class C:
            urban = {"world_kind": "real_l1"}

        self.assertTrue(real_manual("manual", C()))
        self.assertFalse(real_manual("bench", C()))
        C.urban = None
        self.assertFalse(real_manual("manual", C()))


if __name__ == "__main__":
    unittest.main()
