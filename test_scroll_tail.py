# SPDX-License-Identifier: Apache-2.0
"""Exercise the gesture listener's fallback with real patch code and synthetic input."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).with_name("patches") / "scroll_tail.patch"


def listener():
    hunks = PATCH.read_text().split("\n@@ ")[1:]

    def extract(marker, prefixes=("+",)):
        hunk, = (part for part in hunks if marker in part)
        return "\n".join(line[1:] for line in hunk.splitlines() if line.startswith(prefixes))

    pointer = extract("onPointerEvent", (" ", "+")).split("switch (")[0]
    return HOST % (extract("class ScrollTail"), pointer, extract("mLastFlingTime = now"))


class ScrollTailPatch(unittest.TestCase):
    @unittest.skipUnless(shutil.which("java"), "requires Java source-file launch")
    def test_listener(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "Listener.java")
            path.write_text(listener())
            subprocess.run(["java", "-XX:-UsePerfData", "-ea", str(path)], check=True)


HOST = """
package android.os;
class Listener {
    static final int DOWN = 0, UP = 1, MOVE = 2, CANCEL = 3;
    static class InputDevice { static final int SOURCE_TOUCHSCREEN = 0x1002; }
    static class SystemClock {
        static long now;
        static long uptimeMillis() { return now; }
    }
    record MotionEvent(int getActionMasked, long getEventTime, float getY, MotionEvent... history) {
        static final int ACTION_DOWN = DOWN, ACTION_MOVE = MOVE, ACTION_UP = UP;
        static final int TOOL_TYPE_FINGER = 1, FLAG_CANCELED = 32;
        boolean isTouchEvent() { return true; }
        boolean isFromSource(int source) { return touchscreen && source == InputDevice.SOURCE_TOUCHSCREEN; }
        int getPointerCount() { return pointers; }
        int getToolType(int index) { return tool; }
        int getFlags() { return flags; }
        int getHistorySize() { return history.length; }
        long getHistoricalEventTime(int i) { return history[i].getEventTime(); }
        float getHistoricalY(int i) { return history[i].getY(); }
    }
    static boolean touchscreen = true;
    static int pointers = 1, tool = 1, flags;
    boolean mSwipeFireable = true;
    int mDownPointers = 1, standard, hints, age;
    final Listener mCallbacks = this, mGestureDetector = this;
    %s
    %s }
    void onTouchEvent(MotionEvent event) {
        if (event.getActionMasked() == UP && standard != 0) {
            int duration = standard;
            %s
            mCallbacks.onFling(duration);
        }
    }
    void onFling(int duration) {
        assert duration == 360 || duration == standard;
        hints++;
    }
    Listener(float density) {
        mDensity = density;
        Trace.count = 0;
    }
    void send(int action, long time, float y, MotionEvent... history) {
        SystemClock.now = time + age;
        onPointerEvent(new MotionEvent(action, time, y, history));
    }
    void expect(int count) {
        assert hints == count && Trace.count == count : hints + " hints, " + Trace.count + " traces";
    }
    static Listener drag(float density) {
        Listener h = new Listener(density);
        h.send(DOWN, 0, 0);
        for (int t = 20; t <= 60; t += 20) h.send(MOVE, t, t * 2);
        return h;
    }
    static Listener sustainedDrag(int sign, int moves) {
        Listener h = new Listener(1);
        h.send(DOWN, 0, 0);
        for (int i = 1; i <= moves; i++) h.send(MOVE, i * 20, sign * i * 40);
        return h;
    }
    static void tail(int gap, float advance, int expected) {
        Listener h = drag(1);
        h.send(UP, 60 + gap, 120 + advance);
        h.expect(expected);
    }
    static void motion() {
        for (int sign : new int[]{-1, 1}) {
            for (int step : new int[]{8, 16, 32, 40}) {
                Listener h = new Listener(1.75f);
                h.send(DOWN, 0, 0);
                for (int t = step; t < 320; t += step) h.send(MOVE, t, sign * 660 * t / 320f);
                h.send(UP, 320, sign * 660);
                h.send(UP, 321, sign * 660);
                h.expect(1);
            }
            Listener h = new Listener(1);
            h.send(DOWN, 0, 0);
            h.send(MOVE, 16, sign * 100);
            h.send(MOVE, 32, sign * 300);
            h.send(MOVE, 48, sign * 180);
            h.send(UP, 64, sign * 310);
            h.expect(0);
        }
        for (float distance : new float[]{63, 64}) {
            Listener h = new Listener(2);
            h.send(DOWN, 0, 0);
            for (int t = 20; t <= 60; t += 20) h.send(MOVE, t, t * 2);
            h.send(UP, 76, distance * 2);
            h.expect(distance == 64 ? 1 : 0);
        }
        for (int velocity : new int[]{599, 600}) {
            Listener h = new Listener(1);
            h.send(DOWN, 0, 0);
            for (int t = 40; t <= 160; t += 40) h.send(MOVE, t, velocity * t / 1000f);
            h.send(UP, 170, 120);
            h.expect(velocity == 600 ? 1 : 0);
        }
        tail(-1, 30, 0);
        tail(0, 0, 1);
        tail(16, -4, 1);
        tail(16, -5, 0);
        tail(20, 7, 0);
        tail(20, 8, 1);
        tail(80, 11, 0);
        tail(80, 12, 1);
        tail(150, 23, 1);
        tail(151, 100, 0);
        tail(139, 1, 0); // Near-stationary lift after a fast drag.
        Listener held = drag(1);
        held.send(MOVE, 76, 120);
        held.send(UP, 80, 120);
        held.expect(0);
        for (int gap : new int[]{150, 151}) {
            Listener h = drag(1);
            h.send(MOVE, 80, 160);
            h.send(MOVE, 80 + gap, 300);
            h.send(UP, 90 + gap, 310);
            h.expect(gap == 150 ? 1 : 0);
        }
    }
    static void guards() {
        Listener invalid = new Listener(1);
        invalid.send(DOWN, 0, Float.POSITIVE_INFINITY);
        for (int t = 20; t <= 60; t += 20) invalid.send(MOVE, t, 140 - 2 * t);
        invalid.send(UP, 70, 0);
        invalid.expect(0);
        for (int age : new int[]{-1, 0, 80, 81}) {
            Listener h = drag(1);
            h.age = age;
            h.send(UP, 70, 140);
            h.expect(age == 0 || age == 80 ? 1 : 0);
        }
        for (float d : new float[]{0, -1, Float.NaN, Float.POSITIVE_INFINITY}) {
            Listener h = drag(d);
            h.send(UP, 70, 140);
            h.expect(0);
        }
        for (int i = 0; i < 7; i++) {
            Listener h = drag(1);
            touchscreen = i != 0;
            pointers = i == 1 ? 2 : 1;
            tool = i == 2 ? 2 : 1;
            flags = i == 3 ? MotionEvent.FLAG_CANCELED : 0;
            h.send(i == 4 ? CANCEL : MOVE, 65, 130);
            touchscreen = true;
            pointers = tool = 1;
            flags = 0;
            h.mDownPointers = i == 5 ? 2 : 1;
            h.mSwipeFireable = i != 6;
            h.send(UP, 70, 140);
            h.expect(0);
        }
        Listener h = drag(1);
        h.standard = 626;
        h.send(UP, 70, 140);
        assert h.hints == 1 && Trace.count == 0;
        h.standard = 0;
        h.send(DOWN, 100, 0);
        h.send(MOVE, 132, 60, new MotionEvent(MOVE, 116, 30));
        h.send(UP, 164, 120, new MotionEvent(MOVE, 148, 90));
        assert h.hints == 2 && Trace.count == 1;
    }
    static void incomplete() {
        Listener h = new Listener(1);
        h.send(UP, 0, 100);
        h.send(DOWN, 0, 0);
        h.send(UP, 1, 0);
        h.send(DOWN, 10, 0);
        h.send(MOVE, 30, 40);
        h.send(MOVE, 30, 50);
        h.send(MOVE, 20, 55);
        h.send(MOVE, 60, 100);
        h.send(UP, 70, 120);
        h.expect(0);
    }
    static void sustained() {
        int[][] accepted = {{151, 70}, {200, 90}, {250, 110}};
        for (int sign : new int[]{-1, 1}) {
            for (int[] c : accepted) {
                Listener h = sustainedDrag(sign, 6);
                h.send(UP, 120 + c[0], sign * (240 + c[1]));
                h.expect(1);
            }
            Listener h = sustainedDrag(sign, 6);
            h.send(UP, 371, sign * 440);
            h.expect(0);
            h = sustainedDrag(sign, 5);
            h.send(UP, 300, sign * 300);
            h.expect(0);
            h = new Listener(1);
            h.send(DOWN, 0, 0);
            int elapsed = 0;
            for (float y : new float[]{10, 20, 30, 40, 60, 120}) {
                elapsed += 20;
                h.send(MOVE, elapsed, sign * y);
            }
            h.send(UP, 320, sign * 220);
            h.expect(0);
            h = new Listener(1);
            h.send(DOWN, 0, 0);
            int t = 0;
            for (float y : new float[]{40, 80, 160, 200, 213, 226}) {
                t += 20;
                h.send(MOVE, t, sign * y);
            }
            h.send(UP, 320, sign * 326);
            h.expect(0);
            h = sustainedDrag(sign, 6);
            h.send(UP, 320, sign * 260);
            h.expect(0);
            h = sustainedDrag(sign, 6);
            h.send(MOVE, 140, sign * 240);
            h.send(UP, 340, sign * 240);
            h.expect(0);
            h = sustainedDrag(sign, 6);
            h.send(UP, 320, sign * 220);
            h.expect(0);
            h = sustainedDrag(sign, 6);
            h.send(UP, 320, -sign * 100);
            h.expect(0);
            h = sustainedDrag(sign, 6);
            pointers = 2;
            h.send(MOVE, 140, sign * 260);
            pointers = 1;
            h.send(UP, 340, sign * 360);
            h.expect(0);
            h = sustainedDrag(sign, 6);
            h.age = 81;
            h.send(UP, 320, sign * 330);
            h.age = 0;
            h.expect(0);
            h = new Listener(1);
            h.send(DOWN, 0, 0);
            for (int i = 1; i <= 6; i++) h.send(MOVE, i * 20, sign * i * 1e37f);
            h.send(UP, 320, sign * 7e37f);
            h.expect(0);
            for (boolean accept : new boolean[]{false, true}) {
                h = new Listener(1);
                float low = sign * (accept ? -2.3e38f : -3.3e38f);
                h.send(DOWN, 0, sign * -2.0e38f);
                for (int i = 1; i <= 5; i++) h.send(MOVE, i * 20, low);
                h.send(MOVE, 120, sign * -1.0e37f);
                h.send(UP, 370, sign * 3.4e38f);
                h.expect(accept ? 1 : 0);
            }
        }
    }
    public static void main(String[] args) {
        motion();
        guards();
        sustained();
        incomplete();
    }
}
class Trace {
    static final int TRACE_TAG_INPUT = 1;
    static int count;
    static void instant(int tag, String name) {
        assert tag == TRACE_TAG_INPUT && name.equals("Scroll tail fallback");
        count++;
    }
}
"""


if __name__ == "__main__":
    unittest.main()
