# SPDX-License-Identifier: Apache-2.0
"""Run the patched Choreographer and ViewRootImpl hooks against a deterministic frame clock."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).with_name("patches") / "short_buffer_waits.patch"


def harness():
    hunks = PATCH.read_text().split("\n@@ ")[1:]

    def extract(marker, context=False):
        hunk, = (part for part in hunks if marker in part)
        prefixes = ("+", " ") if context else ("+",)
        return "\n".join(line[1:] for line in hunk.splitlines()
                         if line.startswith(prefixes) and not line.startswith("+++"))

    return HOST % (
        extract("class ReleaseProbe"), extract("void publishRelease"),
        extract("isStuffed.set(false)", True), extract("void noteRootDraw", True),
        extract("boolean multi = bufferStuffingMultiRecovery"),
        extract("accumulatedDelayNanos +=", True).split("scheduleVsyncLocked")[0],
        extract("private long mBatchedInputTimeNanos"), extract("long getBatchedInputTimeNanos"),
        extract("mFrameData.setBatchedInputTime"), extract("updateRendererSurfaceControlAndBbq", True),
        extract("private long mLastBatchTimeNanos"), extract("final long cutoff ="),
    )


class DragTiming(unittest.TestCase):
    @unittest.skipUnless(shutil.which("java"), "requires Java source-file launch")
    def test_frame_sequences(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "Choreographer.java")
            path.write_text(harness())
            subprocess.run(["java", "-XX:-UsePerfData", "-ea", str(path)], check=True)


HOST = """
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.LongConsumer;

class Choreographer {
    static final long T = 16_515_000L, PEAK = T / 5, STRONG = T / 8, QUIET = -1;
    static final int DOWN = 0, UP = 1, MOVE = 2, CANCEL = 3;
    static class MotionEvent {
        static final int ACTION_DOWN = DOWN, ACTION_UP = UP, ACTION_MOVE = MOVE, ACTION_CANCEL = CANCEL;
    }
    static class Trace {
        static final int TRACE_TAG_VIEW = 1;
        static String last;
        static void instant(int tag, String name) { last = name; }
    }
    static class SystemClock {
        static long now;
        static long uptimeNanos() { return now; }
    }
    static class HardwareRenderer {
        static final int SYNC_OK = 0;
        interface FrameDrawingCallback {
            void onFrameDraw(long frame);
            FrameCommitCallback onFrameDraw(int result, long frame);
        }
        interface FrameCommitCallback { void onFrameCommit(boolean produced); }
    }
    %s
    static class BufferStuffingState {
        final AtomicBoolean isStuffed = new AtomicBoolean();
        static final long MAX_BUFFER_STUFFING_DELAY_NS = 100_000_000L;
        long accumulatedDelayNanos;
        boolean isRecovering;
        %s
        void reset() {
            %s
            accumulatedDelayNanos = 0;
        }
    }
    final BufferStuffingState mBufferStuffingState = new BufferStuffingState();
    final Object mLock = new Object();
    final ReleaseProbe root = new ReleaseProbe(), sibling = new ReleaseProbe();
    long mLastNoOffsetFrameTimeNanos = 100 * T, mLastFrameIntervalNanos = T;
    long deadline = T, layout = 1, jitter, commit = T / 2;
    int mFPSDivisor = 1, samples;
    boolean mFrameScheduled = true, multiEnabled;
    boolean bufferStuffingMultiRecovery() { return multiEnabled; }
    long getFrameDeadline() { return mLastNoOffsetFrameTimeNanos + deadline; }
    %s
    }

    // The patch selects the stock single- or multi-recovery branch.
    record Vsync(long frameInterval) {}
    boolean delay(long frameTimeNanos, Vsync vsyncEventData) {
        %s
                return true;
            }
            return false;
        }
        return !state.isRecovering && state.isStuffed.getAndSet(false);
    }
    boolean advance(long elapsed) {
        final long frameIntervalNanos = mLastFrameIntervalNanos;
        long next = mLastNoOffsetFrameTimeNanos + elapsed;
        SystemClock.now = next + jitter;
        Trace.last = null;
        boolean delayed = delay(next, new Vsync(frameIntervalNanos));
        mLastNoOffsetFrameTimeNanos = next;
        if (delayed) {
            mBufferStuffingState.isRecovering = true;
            %s
        }
        return delayed;
    }
    void draw(ReleaseProbe source) {
        long vsync = mLastNoOffsetFrameTimeNanos;
        SystemClock.now = vsync + layout;
        noteRootDraw(source, SystemClock.now);
        if (beginReleaseProbe(source)) {
            samples++;
            if (commit >= 0) {
                SystemClock.now = vsync + commit;
                source.onFrameDraw(0, samples).onFrameCommit(true);
            }
        }
    }
    boolean tick(long wait) {
        draw(root);
        if (wait != QUIET) onWaitForBufferRelease(wait, root);
        return advance(mLastFrameIntervalNanos);
    }
    void quiet(int n) { for (int i = 0; i < n; i++) assert !tick(QUIET); }
    void pressure(int n) { for (int i = 0; i < n; i++) assert !tick(PEAK) : i; }
    void recover() { pressure(3); assert tick(PEAK); }
    void touch(ReleaseProbe source, int action, int y) {
        touch(source, action, y, mLastNoOffsetFrameTimeNanos);
    }
    void touch(ReleaseProbe source, int action, int y, long time) {
        if (source.touch(action, y, 8, time)) onDragBoundary(source, action);
    }
    boolean midVsyncTouch(int action, int y) {
        draw(root);
        onWaitForBufferRelease(PEAK, root);
        touch(root, action, y, mLastNoOffsetFrameTimeNanos + 3 * T / 4);
        return advance(T);
    }
    void drag() { touch(root, DOWN, 0); touch(root, MOVE, 60); }
    void lift() { touch(root, UP, (int) root.mExtremeY); }
    boolean dragTick(long wait) {
        touch(root, MOVE, (int) root.mExtremeY + 1);
        return tick(wait);
    }
    void dragPressure(int n) { for (int i = 0; i < n; i++) assert !dragTick(PEAK) : i; }
    void rearm() {
        drag();
        quiet(8);
        lift();
    }

    static void windows() throws InterruptedException {
        long[] values = {QUIET, 0, 1, STRONG - 1, STRONG, PEAK - 1, PEAK};
        for (boolean repeat : new boolean[]{false, true}) {
            for (long a : values) for (long b : values)
            for (long c : values) for (long d : values) {
                var h = new Choreographer();
                if (repeat) { h.recover(); h.rearm(); }
                int strong = 0;
                long min = PEAK, max = 0;
                for (long w : new long[]{a, b, c, d}) {
                    if (w >= STRONG) strong++;
                    min = Math.min(min, w);
                    max = Math.max(max, w);
                }
                assert !h.tick(a) && !h.tick(b) && !h.tick(c);
                assert h.tick(d) == (min > 0 && strong >= 3 && d >= STRONG && max >= PEAK);
            }
        }
        var h = new Choreographer();
        for (long w : new long[]{PEAK, STRONG, STRONG, 1, STRONG}) assert !h.tick(w);
        assert h.tick(PEAK); // The old peak aged out before the final wait.
        for (boolean mixed : new boolean[]{false, true}) {
            var test = new Choreographer();
            test.draw(test.root);
            Thread left = new Thread(() -> test.onWaitForBufferRelease(PEAK, test.root));
            Thread right = new Thread(() -> test.onWaitForBufferRelease(1,
                    mixed ? test.sibling : test.root));
            left.start(); right.start(); left.join(); right.join();
            assert !test.advance(T);
            assert !test.tick(STRONG) && !test.tick(STRONG);
            assert test.tick(STRONG) == !mixed;
        }
    }

    static void retries() {
        for (boolean repeat : new boolean[]{false, true}) {
            for (int misses = 1; misses <= 3; misses++) {
                var h = new Choreographer();
                if (repeat) { h.recover(); h.rearm(); }
                int before = h.samples;
                h.commit = T + 1;
                h.pressure(3 + misses);
                assert h.samples == before + misses;
                h.commit = T;
                if (misses == 3) {
                    h.pressure(3);
                    assert h.samples == before + 3;
                }
                assert h.tick(PEAK);
            }
        }
        var h = new Choreographer();
        h.commit = -1; // A pending callback cannot register again or pay for a later vsync.
        h.pressure(6);
        assert h.samples == 1;
        h.root.onFrameDraw(0, 1).onFrameCommit(true);
        h.commit = T / 2;
        h.recover();
        for (String issue : new String[]{"missing", "sibling", "stale", "unscheduled", "skipped"}) {
            h = new Choreographer();
            h.commit = T + 1;
            h.pressure(4);
            h.commit = T / 2;
            if (!issue.equals("missing")) h.draw(h.root);
            h.onWaitForBufferRelease(PEAK, issue.equals("sibling") ? h.sibling : h.root);
            if (issue.equals("stale")) h.jitter = T / 2;
            h.mFrameScheduled = !issue.equals("unscheduled");
            assert !h.advance(issue.equals("skipped") ? 2 * T : T) : issue;
            h.jitter = 0;
            h.mFrameScheduled = true;
            h.recover();
        }
    }

    static void dragTiming() {
        for (long first : new long[]{PEAK - 1, PEAK}) {
            for (long second : new long[]{STRONG - 1, STRONG}) {
                for (int late : new int[]{0, 1}) {
                    var h = new Choreographer();
                    h.drag();
                    assert !h.tick(first);
                    h.commit = T - T / 6 + late;
                    boolean early = first == PEAK && second == STRONG && late == 0;
                    assert h.tick(second) == early;
                    if (!early) { h.pressure(1); assert h.tick(PEAK); }
                }
            }
        }
        for (int i = 0; i < 3; i++) {
            var h = new Choreographer();
            h.drag();
            h.pressure(1);
            long now = h.mLastNoOffsetFrameTimeNanos;
            SystemClock.now = now + 1;
            if (i == 0) h.deadline = 1;
            if (i == 1) assert h.root.begin(now - T, now, T);
            if (i == 2) h.mFPSDivisor = 2;
            assert !h.beginReleaseProbe(h.root);
            if (i == 1) h.root.onFrameDraw(1L);
            h.deadline = T;
            h.mFPSDivisor = 1;
            assert h.tick(PEAK); // Failed registration did not spend the cooldown.
        }
        for (int action : new int[]{UP, CANCEL, MOVE}) {
            var h = new Choreographer();
            h.drag();
            h.pressure(1);
            h.touch(h.root, action, 50); // MOVE reverses beyond slop.
            h.pressure(1);
            assert h.samples == 0;
        }
        var held = new Choreographer();
        held.touch(held.root, DOWN, 0);
        held.touch(held.root, MOVE, 8);
        held.pressure(2);
        held.quiet(1);
        held.touch(held.root, MOVE, 60);
        held.mLastNoOffsetFrameTimeNanos += 2 * T;
        held.pressure(2);
        assert held.samples == 0;
        for (boolean owner : new boolean[]{false, true}) {
            var h = new Choreographer();
            h.drag();
            h.commit = T;
            h.pressure(2);
            h.quiet(1);
            if (owner) h.drag(); else h.touch(h.sibling, DOWN, 0);
            h.touch(h.root, MOVE, 65);
            h.commit = T / 2;
            h.pressure(1);
            assert h.tick(PEAK) == owner;

            h = new Choreographer();
            h.drag();
            h.layout = T;
            h.pressure(1);
            h.layout = 1;
            if (owner) h.drag(); else h.touch(h.sibling, DOWN, 0);
            h.pressure(1);
            assert h.tick(PEAK) == owner; // Only a new drag here clears the layout block.
        }
    }

    static void repeats() {
        for (boolean multi : new boolean[]{false, true}) {
            var h = new Choreographer();
            h.multiEnabled = multi;
            h.recover();
            h.drag();
            h.dragPressure(23);
            assert h.dragTick(PEAK);
            h.touch(h.sibling, DOWN, 0);
            h.dragPressure(48);
            h.lift();
            h.drag();
            h.dragPressure(1);
            h.lift();
            h.pressure(15);
            assert h.tick(PEAK);
            for (int n = 0; n < 5; n++) {
                h.rearm();
                h.pressure(3);
                assert h.tick(PEAK) == (n < 3); // Six periods fit in 100 ms.
            }
            h.mBufferStuffingState.reset();
            h.recover();
            h.drag();
            h.quiet(7);
            h.dragPressure(16);
            assert h.dragTick(PEAK);
        }
        var shared = new Choreographer();
        shared.recover();
        shared.drag();
        shared.lift();
        for (int n = 0; n < 8; n++) {
            shared.draw(shared.sibling);
            assert !shared.advance(T);
        }
        shared.pressure(12);
        for (long period : new long[]{15_999_999L, 16_000_000L, 17_000_000L, 17_000_001L}) {
            var h = new Choreographer();
            h.mLastFrameIntervalNanos = period;
            h.pressure(3);
            assert h.tick(4_000_000L) == (period == 16_000_000L || period == 17_000_000L);
        }
    }

    static void shortStockTicks() {
        for (int action : new int[]{MOVE, UP}) {
            for (long elapsed : new long[]{-1, 0, T / 2 - 1}) {
                var h = new Choreographer();
                var state = h.mBufferStuffingState;
                assert h.tick(T / 2 + 1);
                h.drag();
                h.pressure(1); // Stock recovery captures the moving root.
                for (int i = 0; i < 8; i++) assert !h.dragTick(QUIET);
                assert state.isRecovering && !state.mShortWaitRecovery;
                assert state.mRecoverySource == h.root && state.mDrawsSinceDelay == 8;
                // Timestamp the latest MOVE or UP exactly at the probed vsync.
                h.touch(h.root, action, 69);
                h.draw(h.root);
                assert !h.advance(elapsed);
                assert state.mRecoverySource == h.root : action + " elapsed=" + elapsed;
                assert state.mDrawsSinceDelay == 8 && state.mRearmed;
                assert state.isRecovering && state.accumulatedDelayNanos == T;
            }
        }
    }

    static void midVsyncLift() {
        var h = new Choreographer();
        var state = h.mBufferStuffingState;
        assert h.tick(T / 2 + 1);
        assert state.isRecovering && !state.mShortWaitRecovery;
        h.touch(h.root, DOWN, 0);
        assert !h.midVsyncTouch(MOVE, 60);
        assert state.mRecoverySource == h.root;
        for (int i = 0; i < 6; i++) assert !h.dragTick(QUIET);
        assert !h.midVsyncTouch(MOVE, 67);
        assert state.mCleanBurst;
        assert !h.midVsyncTouch(UP, 67);
        assert state.mRecoverySource == h.root && state.mCleanBurst;
        h.pressure(3);
        assert h.tick(PEAK);
        assert "Fling refill buffer release waits".equals(Trace.last);
    }

    static void midVsyncMoves() {
        for (boolean carry : new boolean[]{false, true}) {
            var h = carry ? carriedDrag(20) : new Choreographer();
            if (carry) h.dragPressure(3);
            else { h.drag(); h.pressure(1); }
            int before = h.samples;
            // A newer MOVE arrives after probe registration and before the decision.
            assert h.midVsyncTouch(MOVE, (int) h.root.mExtremeY + 1) : carry;
            assert h.samples == before + 1;
            assert "Drag buffer release waits".equals(Trace.last);
            assert h.mBufferStuffingState.mExtraUsed == carry;
        }
    }

    static void liftExpiry() {
        for (int quiet : new int[]{0, 3, 8}) {
            String kind = quiet == 0 ? "Sustained" : quiet == 3 ? "Fling refill" : "Recurrent";
            int draws = quiet == 0 ? 24 : 12;
            for (long age : new long[]{583_000_000L, 583_000_001L, 593_000_000L}) {
                var h = new Choreographer();
                h.drag();
                h.lift();
                // Align the last probe with the target age, keeping recovery itself gapless.
                h.mLastNoOffsetFrameTimeNanos += age - (4 + draws - 1) * T;
                h.recover();
                h.quiet(quiet);
                h.pressure(draws - quiet - 1);
                assert h.mLastNoOffsetFrameTimeNanos - h.root.mLiftTime == age;
                int before = h.samples;
                h.draw(h.root);
                assert h.samples == before + 1 : kind;
                h.onWaitForBufferRelease(PEAK, h.root);
                // 600 ms is inclusive. A probe at 593 ms cannot authorize a drain at 610 ms.
                boolean valid = age + 17_000_000L <= 600_000_000L;
                assert h.advance(17_000_000L) == valid : kind + " at " + age;
                if (valid) assert (kind + " buffer release waits").equals(Trace.last);
                else assert Trace.last == null;
                assert h.root.mRefillUsed == (valid && quiet == 3);
            }
        }
        var h = new Choreographer();
        h.recover(); // An animation with no gesture stays in recovery without extra drains.
        int before = h.samples;
        h.pressure(48);
        h.quiet(8);
        h.pressure(24);
        assert h.samples == before;
    }

    static Choreographer carriedDrag(int draws) {
        var h = new Choreographer();
        h.drag();
        assert !h.dragTick(PEAK);
        assert h.dragTick(PEAK);
        h.dragPressure(draws - 1);
        assert !h.dragTick(QUIET); // Start a fresh wait window without rearming.
        return h;
    }

    static void dragRetries() {
        for (int late : new int[]{0, 1}) {
            var h = carriedDrag(20);
            int before = h.samples;
            h.commit = T - T / 6 + late;
            assert !h.dragTick(PEAK);
            assert !h.dragTick(STRONG);
            assert !h.dragTick(STRONG);
            assert h.samples == before;
            assert h.dragTick(STRONG) == (late == 0);
            assert h.samples == before + 1;
            if (late == 0) {
                assert "Drag buffer release waits".equals(Trace.last);
                assert h.mBufferStuffingState.mExtraUsed;
                h.dragPressure(19);
                assert !h.dragTick(QUIET);
                h.dragPressure(4);
                assert h.samples == before + 1; // The same drag already spent its extra drain.
            }
        }
        for (int weak = 0; weak < 4; weak++) {
            var h = carriedDrag(20);
            int before = h.samples;
            for (int i = 0; i < 4; i++) assert !h.dragTick(i == weak ? STRONG - 1 : PEAK);
            assert h.samples == before + (weak == 3 ? 1 : 0);
            // A weak oldest wait shifts out before the next commit is consumed.
            assert h.dragTick(STRONG) == (weak == 0);
        }
        var h = carriedDrag(19);
        int before = h.samples;
        h.dragPressure(4);
        assert h.samples == before; // Four strong waits by draw 23 are too early.
        assert h.dragTick(PEAK);

        h = carriedDrag(20);
        for (int i = 0; i < 4; i++) assert !h.dragTick(STRONG);
        assert h.dragTick(PEAK);

        for (int over : new int[]{0, 1}) {
            h = carriedDrag(20);
            h.mBufferStuffingState.accumulatedDelayNanos = 100_000_000L - T + over;
            h.dragPressure(3);
            assert h.dragTick(PEAK) == (over == 0);
        }
    }

    void lateDraws() {
        var h = new Choreographer();
        h.recover();
        h.drag();
        h.quiet(8);
        var state = h.mBufferStuffingState;
        assert state.mRearmed && state.mCleanBurst && state.mClearDraws == 8;
        h.onWaitForBufferRelease(PEAK, h.root);
        h.layout = T;
        h.draw(h.root);
        h.layout = 1;
        assert !state.mRearmed && !state.mCleanBurst && state.mClearDraws == 0;
        assert state.mPendingRelease == null;
        assert state.mRecoverySource == h.root && h.root.mBlockedUntil > 0;
        assert !h.advance(T);
        assert !h.tick(QUIET);
        h.dragPressure(15);
        h.commit = T; // At 16 waits the full elapsed budget applies even during a drag.
        assert h.dragTick(PEAK);
        assert "Sustained buffer release waits".equals(Trace.last);

        h = new Choreographer();
        h.touch(h.sibling, DOWN, 0);
        h.touch(h.sibling, MOVE, 60);
        h.recover();
        h.rearm();
        state = h.mBufferStuffingState;
        long draws = state.mDrawsSinceDelay;
        h.draw(h.root);
        h.onWaitForBufferRelease(PEAK, h.root);
        h.layout = T;
        h.draw(h.sibling);
        h.layout = 1;
        assert state.mRecoverySource == h.root && state.mRearmed && state.mCleanBurst
                && state.mClearDraws == 8 && state.mDrawsSinceDelay == draws;
        assert h.root.mBlockedUntil == 0 && h.sibling.mBlockedUntil > 0;
        assert state.mPendingRelease == h.root;
        assert !h.advance(T);
        h.pressure(2);
        assert h.tick(PEAK);
        assert "Recurrent buffer release waits".equals(Trace.last);

        for (int action : new int[]{DOWN, CANCEL, MOVE}) {
            h = new Choreographer();
            h.recover();
            h.drag();
            h.quiet(8);
            state = h.mBufferStuffingState;
            assert state.mRearmed;
            h.touch(h.root, action, action == MOVE ? 50 : 60);
            assert !state.mRearmed && !state.mCleanBurst && state.mClearDraws == 0;
        }
        h = new Choreographer();
        h.recover();
        h.quiet(8);
        state = h.mBufferStuffingState;
        assert state.mRearmed;
        var a = h.new Root();
        a.mReleaseSource = h.root;
        a.updateRendererSurfaceControlAndBbq(null, new BLASTBufferQueue());
        assert !state.mRearmed && state.mRecoverySource == null;
    }

    static void refill() {
        for (boolean stock : new boolean[]{false, true}) {
            for (int action : new int[]{UP, CANCEL, MOVE}) {
                var h = new Choreographer();
                if (stock) assert h.tick(T / 2 + 1); else h.recover();
                h.drag();
                if (stock) h.pressure(1); // Track the moving owner without changing input policy.
                for (int i = 0; i < 8; i++) {
                    h.touch(h.root, MOVE, 60 + i);
                    assert !h.tick(i < 6 ? QUIET : PEAK);
                }
                h.onWaitForBufferRelease(PEAK, h.root);
                h.touch(h.root, action, action == MOVE ? 30 : 68);
                h.pressure(3);
                assert h.tick(PEAK) == (action == UP);
                h.quiet(3);
                h.pressure(12);
            }
        }
        for (String leg : new String[]{"fresh", "expired", "late", "busy"}) {
            var h = new Choreographer();
            h.recover();
            h.drag();
            h.touch(h.root, UP, 60);
            if (leg.equals("expired")) h.mLastNoOffsetFrameTimeNanos += 600_000_000L;
            if (leg.equals("late")) h.commit = T - T / 6 + 1;
            int quiet = leg.equals("busy") ? 2 : 3;
            h.quiet(quiet);
            h.pressure(11 - quiet);
            assert h.tick(PEAK) == leg.equals("fresh") : leg;
        }
    }

    static class FrameData {
        long mFrameTimeNanos;
        long getFrameTimeNanos() { return mFrameTimeNanos; }
        void checkInCallback() {}
        %s
        %s
    }
    FrameData mFrameData = new FrameData();
    void input(long inputVsyncNanos, long startNanos, long frameIntervalNanos) {
        %s
    }
    static class BLASTBufferQueue {}
    static class SurfaceControl {}
    class Root {
        Choreographer mChoreographer = Choreographer.this;
        Root mAttachInfo = this, mThreadedRenderer = this;
        Object mHardwareRendererCornerRadiiCallback;
        LongConsumer callback;
        void setSurfaceControl(SurfaceControl sc, BLASTBufferQueue bq) {}
        void setCornerRadiiCallback(Object cb) {}
        void setWaitForBufferReleaseCallback(LongConsumer cb) { callback = cb; }
        %s
        long consumed;
        int scheduled;
        boolean doConsumeBatchedInput(long t) { consumed = t; return false; }
        void scheduleConsumeBatchedInput() { scheduled++; }
        %s
        void onVsync(FrameData frameData) {
            %s
                scheduleConsumeBatchedInput();
            }
        }
    }
    void receipts() throws InterruptedException {
        Root a = new Root();
        var queue = new BLASTBufferQueue();
        a.updateRendererSurfaceControlAndBbq(null, queue);
        var token = a.mReleaseSource;
        long t = 10 * T;
        assert token.begin(t, t + T, T);
        a.updateRendererSurfaceControlAndBbq(null, queue);
        assert token == a.mReleaseSource && !token.begin(t + T, t + 2 * T, T);
        SystemClock.now = t + T;
        Thread worker = new Thread(() -> token.onFrameDraw(0, 1).onFrameCommit(true));
        worker.start(); worker.join();
        assert token.delivered(t, T) && !token.delivered(t, T - 1) && !token.delivered(t + T, T);
        a.updateRendererSurfaceControlAndBbq(null, new BLASTBufferQueue());
        assert token != a.mReleaseSource && !token.delivered(t, T);
        var next = a.mReleaseSource;
        assert next.begin(t, t + T, T);
        a.mThreadedRenderer = null;
        a.updateRendererSurfaceControlAndBbq(null, null);
        next.onFrameDraw(0, 1).onFrameCommit(true);
        assert !next.delivered(t, T);
        assert root.begin(t, t + T, T) && root.onFrameDraw(9, 1) == null;
        assert root.begin(t + T, t + 2 * T, T);
        root.onFrameDraw(0, 2).onFrameCommit(false);
        assert !root.delivered(t + T, T);
        assert root.begin(t + 2 * T, t + 2 * T + 1, T);
        SystemClock.now = t + 2 * T + 2;
        root.onFrameDraw(0, 3).onFrameCommit(true);
        assert !root.delivered(t + 2 * T, T);
    }
    void replaceDuringRecovery() {
        Root a = new Root();
        a.mReleaseSource = root;
        recover();
        drag();
        dragPressure(23);
        assert dragTick(PEAK);
        assert mBufferStuffingState.mExtraUsed;
        onReleaseSourceChanged(sibling);
        assert mBufferStuffingState.mExtraUsed;
        onWaitForBufferRelease(PEAK, root);
        a.updateRendererSurfaceControlAndBbq(null, new BLASTBufferQueue());
        assert !mBufferStuffingState.mExtraUsed && mBufferStuffingState.mRecoverySource == null;
        touch(a.mReleaseSource, DOWN, 0);
        touch(a.mReleaseSource, MOVE, 60);
        // The replacement can claim recovery, drain for eight draws and repeat without idle.
        for (int i = 0; i <= 12; i++) {
            touch(a.mReleaseSource, MOVE, 61 + i);
            draw(a.mReleaseSource);
            if (i == 0 || i > 8) a.callback.accept(PEAK);
            assert advance(T) == (i == 12);
        }
    }
    void inputCutoff() {
        long t = 100 * T;
        Root a = new Root(), b = new Root();
        a.mReleaseSource = root;
        b.mReleaseSource = sibling;
        mFrameData.mFrameTimeNanos = t - T;
        multiEnabled = true;
        recover();
        input(t, t, T);
        a.onVsync(mFrameData);
        b.onVsync(mFrameData);
        assert a.consumed == t && b.consumed == t && mFrameData.getFrameTimeNanos() == t - T;
        a.onVsync(mFrameData);
        assert a.scheduled == 1 && b.scheduled == 0;
        assert tick(T / 2 + 1); // Stock takeover restores the touch-only cutoff.
        touch(root, DOWN, 0);
        input(t, t, T);
        assert mFrameData.getBatchedInputTimeNanos(root) == t;
        assert mFrameData.getBatchedInputTimeNanos(sibling) == t - T;
        input(t, t - 1, T);
        assert mFrameData.getBatchedInputTimeNanos(root) == t - T;
        input(t, t, T / 2);
        assert mFrameData.getBatchedInputTimeNanos(root) == t - T;
        mFPSDivisor = 2;
        input(t, t, T);
        assert mFrameData.getBatchedInputTimeNanos(root) == t - T;
    }
    public static void main(String[] args) throws InterruptedException {
        windows();
        retries();
        dragTiming();
        repeats();
        shortStockTicks();
        midVsyncLift();
        midVsyncMoves();
        liftExpiry();
        dragRetries();
        new Choreographer().lateDraws();
        refill();
        new Choreographer().receipts();
        new Choreographer().replaceDuringRecovery();
        new Choreographer().inputCutoff();
    }
}
"""


if __name__ == "__main__":
    unittest.main()
