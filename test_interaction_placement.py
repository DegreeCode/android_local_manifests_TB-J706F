# SPDX-License-Identifier: Apache-2.0
"""Exercise the HAL's timed fallback against a recording HintManager."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parent / "patches" / "interaction_placement.patch"


class InteractionPlacement(unittest.TestCase):
    @unittest.skipUnless(shutil.which("c++"), "host C++ compiler unavailable")
    def test_timed_fallback(self):
        text = PATCH.read_text()
        self.assertIn("if (!kDisplayIdleSupport || mState == INTERACTION_STATE_UNINITIALIZED)", text)
        body = text.split("void InteractionHandler::Acquire(int32_t duration) {", 1)[1]
        added = "\n".join(line[1:] for line in body.splitlines() if line.startswith("+"))
        probe = r"""
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <string>

struct HintManager {
    bool supported = true, allowed = true;
    int now = 0, floor = 0, placement = 0;
    static HintManager* GetInstance() {
        static HintManager hints;
        return &hints;
    }
    bool IsHintSupported(const std::string& hint) {
        assert(hint == "INTERACTION_PLACEMENT");
        return supported;
    }
    int& timer(const std::string& hint) {
        if (hint == "INTERACTION") return floor;
        assert(IsHintSupported(hint));
        return placement;
    }
    bool DoHint(const std::string& hint, std::chrono::milliseconds ms) {
        if (!allowed && hint == "INTERACTION") return false;
        assert(ms.count() > 0);
        // RequestGroup retains the latest expiry for the same hint and value.
        auto& expiry = timer(hint);
        expiry = std::max(expiry, now + static_cast<int>(ms.count()));
        return true;
    }
    void EndHint(const std::string& hint) { timer(hint) = 0; }
};

void acquire(int32_t duration) {
    const int finalDuration = std::clamp<int>(duration, 120, 240);
%s
}

int main() {
    auto& h = *HintManager::GetInstance();
    for (int d : {0, 1, 120, 180, 240, 241, 440, 720, 780, INT32_MAX}) {
        h = {};
        acquire(d);
        assert(h.floor == std::clamp(d, 120, 240));
        assert(h.placement == (d > 240 ? std::min(d, 720) : 0));
        acquire(-1);
        assert(h.floor == 0 && h.placement == 0);
    }
    // Repeated touches refresh the strong hint without extending a fling.
    acquire(780);
    h.now = 300;
    acquire(0);
    assert(h.floor == 420 && h.placement == 720);
    // A shorter fling can only extend the existing deadline if it ends later.
    h.now = 320;
    acquire(300);
    assert(h.floor == 560 && h.placement == 720);
    h.now = 500;
    acquire(300);
    assert(h.floor == 740 && h.placement == 800);
    acquire(-1);
    assert(h.floor == 0 && h.placement == 0);
    h = {};
    h.supported = false;
    acquire(780);
    assert(h.floor == 240 && h.placement == 0);
    acquire(-1);
    assert(h.floor == 0);
    h.supported = true;
    h.allowed = false;
    acquire(780);
    assert(h.floor == 0 && h.placement == 0);
}
""" % added
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp, "interaction")
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Werror", "-x", "c++", "-",
                            "-o", str(binary)], input=probe, text=True, cwd=tmp, check=True)
            subprocess.run([str(binary)], cwd=tmp, check=True)


if __name__ == "__main__":
    unittest.main()
