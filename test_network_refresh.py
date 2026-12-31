# SPDX-License-Identifier: Apache-2.0
"""Check the network preference's real Flow pipeline with in-memory capability callbacks."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parent / "patches" / "network_refresh.patch"


def display_methods():
    # Include unchanged context, not just additions, when exercising the dispatch rules.
    post = "\n".join(line[1:] for line in PATCH.read_text().splitlines()
                     if line.startswith((" ", "+")) and not line.startswith("+++"))
    return post[post.index("    data class DisplayInfo"):post.index("    private fun wifiDisplayInfoFlow")]


class NetworkRefresh(unittest.TestCase):
    def test_compare_only_the_final_rendered_state(self):
        code = display_methods()
        self.assertIn("data class DisplayInfo(val summary: String, @DrawableRes val iconResId: Int)", code)
        self.assertLess(code.index(".distinctUntilChanged {"), code.index(".flatMapLatest"))
        self.assertLess(code.index(".flowOn("), code.index(".distinctUntilChanged()"))
        self.assertNotIn(".debounce(", code)
        self.assertNotIn(".sample(", code)

    def test_wifi_callbacks_and_lifecycle(self):
        compiler = shutil.which("kotlinc")
        java = shutil.which("java")
        if not (compiler and java):
            self.skipTest("host Kotlin and Java required")
        lib = Path(compiler).resolve().parents[1] / "lib"
        coroutines = lib / "kotlinx-coroutines-core-jvm.jar"
        if not coroutines.is_file():
            self.skipTest("Kotlin distribution does not include coroutines")
        probe = r"""
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.*

@Target(AnnotationTarget.VALUE_PARAMETER)
annotation class DrawableRes
class WifiInfo(val isCarrierMerged: Boolean)
class NetworkCapabilities(
    val transportTypes: IntArray,
    val transportInfo: Any? = null,
    val internet: Boolean = true,
    val validated: Boolean = true,
) {
    companion object {
        const val NET_CAPABILITY_INTERNET = 1
        const val NET_CAPABILITY_VALIDATED = 2
        const val TRANSPORT_WIFI = 3
        const val TRANSPORT_CELLULAR = 4
        const val TRANSPORT_ETHERNET = 5
    }
    fun hasCapability(cap: Int) = when (cap) {
        NET_CAPABILITY_INTERNET -> internet
        NET_CAPABILITY_VALIDATED -> validated
        else -> error("unexpected capability")
    }
}
object Log { fun i(tag: String, text: String) = Unit }

@OptIn(ExperimentalCoroutinesApi::class)
class Probe {
    private val TAG = "test"
    private val connectivityRepository = this
    val caps = Channel<NetworkCapabilities>()
    val wifi = Channel<DisplayInfo>()
    val starts = AtomicInteger()
    val stops = AtomicInteger()
    fun networkCapabilitiesFlow() = caps.receiveAsFlow()
    private fun wifiDisplayInfoFlow() = wifi.receiveAsFlow()
        .onStart { starts.incrementAndGet() }
        .onCompletion { stops.incrementAndGet() }
    private fun cellularDisplayInfoFlow() = flowOf(DisplayInfo("cell", 3))
    private fun ethernetDisplayInfoFlow() = flowOf(DisplayInfo("wire", 4))
    private fun defaultDisplayInfoFlow() = flowOf(DisplayInfo("fallback", 5))

%s
}

fun main() = runBlocking {
    withTimeout(10000) {
        val r = Probe()
        val out = Channel<Probe.DisplayInfo>(Channel.UNLIMITED)
        val wifi = NetworkCapabilities.TRANSPORT_WIFI
        val cell = NetworkCapabilities.TRANSPORT_CELLULAR
        val eth = NetworkCapabilities.TRANSPORT_ETHERNET
        val session = r.displayInfoFlow()
        fun start() = launch { session.collect { out.send(it) } }
        suspend fun expect(text: String, icon: Int) {
            val state = out.receive()
            check(state == Probe.DisplayInfo(text, icon)) { state }
        }
        val first = start()
        r.caps.send(NetworkCapabilities(intArrayOf(wifi), WifiInfo(false)))
        r.wifi.send(Probe.DisplayInfo("connected", 1))
        expect("connected", 1)
        repeat(50) {
            r.caps.send(NetworkCapabilities(intArrayOf(wifi), WifiInfo(false)))
            r.wifi.send(Probe.DisplayInfo("connected", 1))
        }
        r.wifi.send(Probe.DisplayInfo("new network", 1))
        expect("new network", 1)
        r.wifi.send(Probe.DisplayInfo("new network", 2))
        expect("new network", 2)
        check(r.starts.get() == 1 && r.stops.get() == 0)

        r.caps.send(NetworkCapabilities(intArrayOf(wifi), WifiInfo(true)))
        expect("cell", 3)
        check(r.stops.get() == 1)
        r.caps.send(NetworkCapabilities(intArrayOf(99, eth, wifi)))
        expect("wire", 4)
        r.caps.send(NetworkCapabilities(intArrayOf(wifi), validated = false))
        expect("fallback", 5)
        r.caps.send(NetworkCapabilities(intArrayOf(cell)))
        expect("cell", 3)
        r.caps.send(NetworkCapabilities(intArrayOf(wifi), internet = false))
        expect("fallback", 5)
        r.caps.send(NetworkCapabilities(intArrayOf(wifi)))
        r.wifi.send(Probe.DisplayInfo("new network", 2))
        expect("new network", 2)
        first.cancelAndJoin()
        check(r.starts.get() == 2 && r.stops.get() == 2)

        val second = start()
        r.caps.send(NetworkCapabilities(intArrayOf(wifi)))
        r.wifi.send(Probe.DisplayInfo("new network", 2))
        expect("new network", 2)
        second.cancelAndJoin()
        check(r.starts.get() == 3 && r.stops.get() == 3)
    }
}
""" % display_methods()
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "Probe.kt"
            jar = Path(tmp) / "probe.jar"
            src.write_text(probe)
            subprocess.run([compiler, str(src), "-classpath", str(coroutines), "-d", str(jar)],
                           check=True, timeout=90)
            classpath = os.pathsep.join(map(str, (jar, coroutines, lib / "kotlin-stdlib.jar")))
            subprocess.run([java, "-cp", classpath, "ProbeKt"], check=True, timeout=25)


if __name__ == "__main__":
    unittest.main()
