# SPDX-License-Identifier: Apache-2.0
"""Check the J706F batched-input cutoff independently of the animation clock."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parent / "patches" / "short_buffer_waits.patch"


def additions(section):
    return "\n".join(line[1:] for line in section.splitlines()
                     if line.startswith("+") and not line.startswith("+++"))


def method(code, declaration):
    start = code.index(declaration)
    end = code.index("{", start) + 1
    depth = 1
    while depth:
        depth += (code[end] == "{") - (code[end] == "}")
        end += 1
    return code[start:end]


class BatchedInput(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.choreographer, cls.root = PATCH.read_text().split("diff --git ")
        cls.code = additions(cls.choreographer)
        cls.binding = additions(cls.root)

    def test_only_the_short_recovery_epoch_opts_in(self):
        detector = method(self.code, "private void checkReleaseWaits")
        self.assertIn("if (isStuffed.compareAndSet(false, true)) {", detector)
        self.assertIn("mShortWaitRecovery = true;", detector)
        self.assertEqual(self.code.count("mShortWaitRecovery = true;"), 1)
        self.assertIn("mShortWaitRecovery = false;", self.code)
        self.assertIn("mBufferStuffingState.isRecovering && mFPSDivisor == 1", self.code)
        self.assertNotIn("scheduleVsync", self.code)
        self.assertNotIn("RecoveryAction.", self.code)

    def test_capture_uses_the_resynced_unshifted_vsync(self):
        self.assertIn("long inputVsyncNanos = frameTimeNanos;", self.code)
        self.assertRegex(self.choreographer,
                         r"\+\s+inputVsyncNanos = frameTimeNanos;\n +frameTimeNanos -= frameIntervalNanos;")
        self.assertIn("mFrameData.setBatchedInputTime(inputVsyncNanos, startNanos, frameIntervalNanos,",
                      self.code)
        self.assertLess(self.choreographer.index("frameTimeNanos -= frameIntervalNanos;"),
                        self.choreographer.index("mFrameData.setBatchedInputTime("))
        self.assertNotIn("System.nanoTime()", self.code)
        self.assertNotRegex(self.code, r"\bmFrameTimeNanos\s*=(?!=)")

    def test_retries_only_enter_the_existing_multi_recovery_path(self):
        self.assertIn("if (multi || repeat)", self.code)
        self.assertIn("isStuffed.getAndSet(false) || repeat", self.code)
        self.assertIn("mShortWaitRecovery && mBufferStuffingState.isRecovering", self.code)
        self.assertIn("mBufferStuffingState.noteDelay();", self.code)
        self.assertIn("mReleaseSource = releaseSource;", self.binding)
        self.assertRegex(self.root, r"mThreadedRenderer\.draw\(mView, mAttachInfo, this\);\n"
                         r"\+ +mChoreographer\.noteRootDraw\(mReleaseSource\);")

    def test_only_view_root_input_uses_this_time(self):
        self.assertIn("final class ConsumeBatchedInputCallback", self.root)
        self.assertIn("private long mLastBatchTimeNanos = Long.MIN_VALUE;", self.binding)
        self.assertEqual(self.binding.count("frameData.getBatchedInputTimeNanos()"), 1)
        self.assertEqual(self.binding.count("doConsumeBatchedInput("), 1)
        self.assertNotIn("doConsumeBatchedInput(-1)", self.root)
        self.assertNotIn("public long getBatchedInputTimeNanos", self.code)

    @unittest.skipUnless(shutil.which("java"), "requires a JDK with source-file launch")
    def test_real_patch_methods_on_host(self):
        # Run the actual detector, timestamp selection and duplicate handling from the patch.
        # Only Android callback plumbing and the event source are stubbed out.
        detector = self.code[self.code.index("private final AtomicReference<Object> mPendingRelease"):
                             self.code.index("mPendingRelease.set(null);")]
        setters = (method(self.code, "private void setBatchedInputTime") + "\n"
                   + method(self.code, "long getBatchedInputTimeNanos"))
        after = "\n".join(line[1:] for line in self.choreographer.splitlines()
                          if line.startswith((" ", "+")))
        release = method(after, "void onWaitForBufferRelease(long durationNanos, Object source)")
        callback = self.binding[self.binding.index("final long cutoff ="):]
        probe = """
import java.util.concurrent.atomic.*;
class DragProbe {
    static final long PERIOD = 16_515_000L;
    static class Trace {
        static int TRACE_TAG_VIEW;
        static void instant(int tag, String msg) {}
    }
    static class BufferStuffingState {
        final BufferStuffingState mBufferStuffingState = this;
        volatile long mLastFrameIntervalNanos = PERIOD;
        AtomicBoolean isStuffed = new AtomicBoolean();
        boolean isRecovering;
        long accumulatedDelayNanos;
        static final long MAX_BUFFER_STUFFING_DELAY_NS = 100_000_000L;
        %s
        %s
        void reset() {
            isStuffed.set(false);
            %s
            isRecovering = false;
            accumulatedDelayNanos = 0;
        }
        boolean tick(Object root, Object wait, boolean multi) {
            noteRootDraw(root);
            mPendingRelease.set(wait);
            boolean retry = checkRecurringWaits(PERIOD, PERIOD, true, multi);
            if (retry) {
                accumulatedDelayNanos += PERIOD;
                noteDelay();
            }
            return retry;
        }
        void runPressureTests(Object root, boolean multi) {
            isStuffed.set(false);
            isRecovering = true;
            accumulatedDelayNanos = PERIOD;
            noteDelay();
            // A single intervention can leave a second buffer in flight. If
            // that intervention also fails, a persistent wait cannot loop.
            for (int i = 1; i <= 1200; ++i) {
                assert tick(root, root, multi) == (i == 24);
            }
            assert mReportedPersistent;
            Object sibling = new Object();
            for (int i = 0; i < 30; ++i) {
                assert !tick(sibling, null, multi);
                assert !tick(root, OTHER_RELEASE, multi);
            }
            assert !mRearmed;
            for (int i = 0; i < 7; ++i) assert !tick(root, null, multi);
            assert !mRearmed;
            assert !tick(root, null, multi);
            assert mRearmed;
            for (int i = 0; i < 20; ++i) {
                assert !tick(root, i %% 2 == 0 ? root : sibling, multi);
            }
            for (int i = 1; i <= 4; ++i) {
                assert tick(root, root, multi) == (i == 4);
            }
            assert accumulatedDelayNanos == 3 * PERIOD;
            // The budget is cumulative across drain attempts, even after a
            // quiet interval. The stock idle reset restores it.
            for (int j = 0; j < 10; ++j) {
                for (int i = 0; i < 24; ++i) assert !tick(root, null, multi);
                for (int i = 1; i <= 4; ++i) {
                    assert tick(root, root, multi) == (j < 3 && i == 4);
                }
            }
            assert accumulatedDelayNanos == 6 * PERIOD;
            reset();
            assert !mRearmed && !mExtraUsed && !mShortWaitRecovery && mRecoverySource == null;
            assert !mReportedPersistent && mDrawsSinceDelay == 0;
        }
        void enter(Object root) {
            for (int k = 0; k < 4; ++k) {
                mPendingRelease.set(root);
                checkReleaseWaits(PERIOD, PERIOD, true);
                assert mShortWaitRecovery == (k == 3);
            }
            assert isStuffed.get();
        }
        void replay(Object root, int cleanFrames, long... waits) {
            enter(root);
            isRecovering = true;
            isStuffed.set(false);
            noteDelay();
            for (int i = 0; i < cleanFrames; ++i) assert !tick(root, null, false);
            for (int i = 0; i < waits.length; ++i) {
                noteRootDraw(root);
                onWaitForBufferRelease(waits[i], root);
                assert checkRecurringWaits(PERIOD, PERIOD, true, false)
                        == (i == waits.length - 1);
            }
            reset();
        }
    }
    static class FrameData {
        long mFrameTimeNanos;
        long mBatchedInputTimeNanos;
        boolean active = true;
        void checkInCallback() { if (!active) throw new IllegalStateException(); }
        long getFrameTimeNanos() { return mFrameTimeNanos; }
        %s
    }
    static class Root {
        long mLastBatchTimeNanos = Long.MIN_VALUE;
        int consumed, scheduled;
        long last;
        boolean doConsumeBatchedInput(long t) { consumed++; last = t; return false; }
        void scheduleConsumeBatchedInput() { scheduled++; }
        void onVsync(FrameData frameData) {
            %s
                scheduleConsumeBatchedInput();
            }
        }
    }
    public static void main(String[] args) {
        Object source = new Object();
        BufferStuffingState s = new BufferStuffingState();
        // 5659 Home draw streaks followed by measured native release waits (ns).
        // Native section durations approximate the Java callbacks.
        s.replay(source, 54, 4_433_959L, 9_179_791L, 8_535_834L, 5_379_791L);
        s.replay(source, 160, 2_737_240L, 3_495_625L, 5_130_209L, 4_527_552L, 4_260_208L);
        s.enter(source);
        s.runPressureTests(source, false);
        s.enter(source);
        s.runPressureTests(source, true);
        s.enter(source);
        s.isRecovering = true;
        s.isStuffed.set(false);
        for (int i = 0; i < 32; ++i) assert !s.tick(source, null, true);
        for (int i = 0; i < 3; ++i) assert !s.tick(source, source, true);
        s.isStuffed.set(true);
        assert !s.tick(source, source, true);
        assert s.isStuffed.get();
        s.reset();
        assert !s.mShortWaitRecovery;
        s.isStuffed.set(true);
        s.mPendingRelease.set(source);
        s.checkReleaseWaits(PERIOD, PERIOD, true);
        assert !s.mShortWaitRecovery;

        FrameData f = new FrameData();
        Root a = new Root(), b = new Root();
        long t = 380_575_592_400L;
        f.mFrameTimeNanos = t - PERIOD;
        f.setBatchedInputTime(t, t + 1000, PERIOD, true);
        a.onVsync(f);
        b.onVsync(f);
        assert a.last == t && b.last == t;
        assert f.getFrameTimeNanos() == t - PERIOD;
        a.onVsync(f);
        assert a.consumed == 1 && a.scheduled == 1;
        f.mFrameTimeNanos -= PERIOD;
        f.setBatchedInputTime(t - PERIOD, t, PERIOD, true);
        a.onVsync(f);
        assert a.consumed == 1 && a.scheduled == 2;
        f.mFrameTimeNanos = t + PERIOD;
        f.setBatchedInputTime(t + 2 * PERIOD, t + 2 * PERIOD, PERIOD, true);
        a.onVsync(f);
        assert a.consumed == 2 && a.last == t + 2 * PERIOD;
        for (long interval : new long[]{0, 8_333_333L, 15_999_999L, 17_000_001L, 33_333_333L}) {
            f.mFrameTimeNanos = t - interval;
            f.setBatchedInputTime(t, t, interval, true);
            assert f.getBatchedInputTimeNanos() == t - interval;
        }
        for (long interval : new long[]{16_000_000L, PERIOD, 16_666_666L, 17_000_000L}) {
            f.mFrameTimeNanos = t - interval;
            f.setBatchedInputTime(t, t, interval, true);
            assert f.getBatchedInputTimeNanos() == t;
            f.setBatchedInputTime(t, t, interval, false);
            assert f.getBatchedInputTimeNanos() == t - interval;
            f.setBatchedInputTime(t, t - 1, interval, true);
            assert f.getBatchedInputTimeNanos() == t - interval;
            f.setBatchedInputTime(t + interval, t + interval, interval, true);
            assert f.getBatchedInputTimeNanos() == t - interval;
        }
        f.active = false;
        try { f.getBatchedInputTimeNanos(); throw new AssertionError(); }
        catch (IllegalStateException expected) {}
    }
}
""" % (detector, release, self.code[self.code.index("mPendingRelease.set(null);"):
                           self.code.index("mShortWaitRecovery = false;") + len("mShortWaitRecovery = false;")],
       setters, callback)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "DragProbe.java")
            path.write_text(probe)
            subprocess.run(["java", "-XX:-UsePerfData", "-ea", "-Djava.io.tmpdir=" + tmp,
                            str(path)], cwd=tmp, check=True)


if __name__ == "__main__":
    unittest.main()
