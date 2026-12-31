# SPDX-License-Identifier: Apache-2.0
"""Check ADB multicast policy and NSD lifecycle without an Android device."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parent / "patches/adb_discovery.patch"


def postimage(section):
    return "\n".join(line[1:] for line in section.splitlines()
                     if line.startswith((" ", "+")) and not line.startswith("+++"))


def fragment(text, first, last):
    start = text.index(first)
    return text[start:text.index(last, start) + len(last)]


# Run the actual patched fields, constructor assignments, registration failure
# paths and policy methods. Supply only the surrounding framework plumbing.
PROBE = """
import java.util.*;
class AdbdServicesManager implements AdbdIServicesManager {
    static final String TAG = "test";
    static class Slog { static void e(String t, String m, Throwable... x) {} }
    static class Handler {
        final Queue<Runnable> tasks = new ArrayDeque<>();
        void post(Runnable task) { tasks.add(task); }
        void drain() { while (!tasks.isEmpty()) tasks.remove().run(); }
    }
    static class PowerManager {
        boolean interactive;
        boolean isInteractive() { return interactive; }
    }
    static class UserHandle { static final UserHandle SYSTEM = new UserHandle(); }
    static class Intent { static final String ACTION_SCREEN_ON = "on", ACTION_SCREEN_OFF = "off"; }
    static class IntentFilter {
        final Set<String> actions = new HashSet<>();
        IntentFilter(String action) { addAction(action); }
        void addAction(String action) { actions.add(action); }
    }
    abstract static class BroadcastReceiver {
        public abstract void onReceive(Context c, Intent i);
    }
    static class Context {
        PowerManager power = new PowerManager();
        BroadcastReceiver receiver;
        Handler handler;
        PowerManager getSystemService(Class<PowerManager> type) { return power; }
        void registerReceiverAsUser(BroadcastReceiver r, UserHandle user, IntentFilter f,
                                    String permission, Handler h) {
            assert receiver == null && user == UserHandle.SYSTEM;
            assert f.actions.equals(Set.of(Intent.ACTION_SCREEN_ON, Intent.ACTION_SCREEN_OFF));
            receiver = r;
            handler = h;
        }
        void unregisterReceiver(BroadcastReceiver r) {
            assert receiver != null && receiver == r;
            receiver = null;
        }
        void screen(boolean on) {
            power.interactive = on;
            BroadcastReceiver pending = receiver;
            handler.post(() -> pending.onReceive(this, new Intent()));
        }
    }
    static class Lock {
        boolean held;
        boolean isHeld() { return held; }
        void acquire() { assert !held; held = true; }
        void release() { assert held; held = false; }
    }
    static class NsdServiceInfo {}
    static class Callback {
        int failures;
        void onRegistrationFailed(NsdServiceInfo info, int error) { failures++; }
    }
    static class NsdManager {
        static final int PROTOCOL_DNS_SD = 1;
        boolean fail;
        void registerService(NsdServiceInfo s, int protocol, AdbdRegistrationListener listener) {
            if (fail) throw new IllegalStateException();
        }
    }
    final Lock mAdbMulticastLock = new Lock();
    final NsdManager mNsdManager = new NsdManager();
    final Map<String, AdbdRegistrationListener> mRegisteredServices = new HashMap<>();
    final Handler mHandler;
    %s

    %s
    }
    String keyForService(String name, String type) { return name + "." + type; }
    class AdbdRegistrationListener {
        final String mInstanceName, mServiceType;
        final Callback mRegistrationCallback = new Callback();
        AdbdRegistrationListener(String name, String type) {
            mInstanceName = name;
            mServiceType = type;
        }
        %s
    }
    AdbdRegistrationListener register(String name, String type) {
        String key = keyForService(name, type);
        AdbdRegistrationListener listener = new AdbdRegistrationListener(name, type);
        add(key, listener);
        return listener;
    }
    void add(String key, AdbdRegistrationListener listener) {
        NsdServiceInfo serviceInfo = new NsdServiceInfo();
        try {
            %s
        checkMulticastLock();
    }
    void remove(String name, String type) {
        mRegisteredServices.remove(keyForService(name, type));
        checkMulticastLock();
    }
    %s

    void check(boolean locked, boolean watching, int count) {
        assert mAdbMulticastLock.isHeld() == locked;
        assert (mContext.receiver != null) == watching;
        assert mRegisteredServices.size() == count;
    }
    public static void main(String[] args) {
        String type = "_adb-tls-connect._tcp";
        Handler h = new Handler();
        Context c = new Context();
        AdbdServicesManager m = new AdbdServicesManager(c, "comm", h);
        m.check(false, false, 0);
        m.register("tablet", type);
        m.check(true, false, 1);
        m.setWifiClientConnected(true);
        m.check(false, true, 1);
        m.setWifiClientConnected(true);
        c.screen(true);
        h.drain();
        m.check(true, true, 1);
        c.screen(false);
        h.drain();
        m.check(false, true, 1);
        c.screen(true);
        c.screen(false);
        m.setWifiClientConnected(false);
        h.drain();
        m.check(true, false, 1);
        m.remove("tablet", type);
        m.check(false, false, 0);

        // Connecting before registration must not install a receiver on its own.
        m.setWifiClientConnected(true);
        m.check(false, false, 0);
        m.mNsdManager.fail = true;
        m.register("failed", type);
        m.check(false, false, 0);
        m.mNsdManager.fail = false;
        m.register("tablet", type + ".");
        m.check(false, true, 1);
        for (String other : List.of("_adb-tls-pairing._tcp", "_different._tcp", type + ".extra")) {
            m.register("second", other);
            m.check(true, false, 2);
            m.remove("second", other);
            m.check(false, true, 1);
        }
        m.remove("tablet", type + ".");
        m.check(false, false, 0);

        // Delayed callbacks must never remove a newer instance of the same service.
        var old = m.register("same", type);
        old.onRegistrationFailed(new NsdServiceInfo(), 1);
        m.check(false, true, 1);
        m.remove("same", type);
        var replacement = m.register("same", type);
        h.drain();
        m.check(false, true, 1);
        assert old.mRegistrationCallback.failures == 1;
        m.setWifiClientConnected(false);
        replacement.onRegistrationFailed(new NsdServiceInfo(), 1);
        m.check(true, false, 1);
        h.drain();
        m.check(false, false, 0);
        assert replacement.mRegistrationCallback.failures == 1;

        for (String purpose : List.of("pair", "comm")) {
            Context fallback = new Context();
            if (purpose.equals("comm")) fallback.power = null;
            AdbdServicesManager other = new AdbdServicesManager(fallback, purpose, h);
            other.setWifiClientConnected(true);
            other.register("service", type);
            other.check(true, false, 1);
            other.remove("service", type);
            other.check(false, false, 0);
        }
    }
}
interface AdbdIServicesManager {
    %s
}
"""


class AdbDiscoveryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.debug, cls.interface, cls.manager = PATCH.read_text().split("diff --git ")

    def test_only_wifi_client_transitions_change_policy(self):
        changes = [line for line in self.debug.splitlines()
                   if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))]
        self.assertEqual(len(changes), 4)
        source = postimage(self.debug)
        for before, state, count in (("mWifiConnectedKeys.add(key)) {", "true", 1),
                                     ("mWifiConnectedKeys.isEmpty()) {", "false", 1),
                                     ("mWifiConnectedKeys.clear();", "false", 2)):
            pair = before + " mAdbdServicesManager.setWifiClientConnected(" + state + ");"
            self.assertEqual(" ".join(source.split()).count(pair), count)

    @unittest.skipUnless(shutil.which("java"), "requires a JDK with source-file launch")
    def test_discovery_lock_lifecycle(self):
        face, src = postimage(self.interface), postimage(self.manager)
        probe = PROBE % (
            fragment(src, "private final Context mContext;", "\n    };"),
            fragment(src, "AdbdServicesManager(Context context,", '"comm".equals(purpose);'),
            fragment(src, "public void onRegistrationFailed(", "\n        }"),
            fragment(src, "mNsdManager.registerService(", "mRegisteredServices.put(key, listener);"),
            "\n".join(fragment(src, signature, "\n    }") for signature in (
                "public void setWifiClientConnected(", "private boolean canPauseDiscovery(",
                "private void checkMulticastLock(")),
            fragment(face, "default void setWifiClientConnected(", "{}"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "AdbdServicesManager.java")
            path.write_text(probe)
            subprocess.run(["java", "-XX:-UsePerfData", "-ea", "-Djava.io.tmpdir=" + tmp,
                            str(path)], cwd=tmp, check=True)


if __name__ == "__main__":
    unittest.main()
