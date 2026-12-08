import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


PLUGIN = Path(__file__).resolve().parents[1]
SUBSCRIBE = '''#!/bin/sh
case "$5" in
    */services)
        if [ -f "$PLUGIN_DATA_DIR/service-available" ]; then
            state=disconnected
            [ ! -s "$PLUGIN_DATA_DIR/request" ] || state=connected
            printf '"connectionState": "%s",\\n"type": "baiduCarlifeWireless"\\n' "$state"
        fi ;;
    */devices)
        if [ -f "$PLUGIN_DATA_DIR/device-present" ]; then
            printf '"type": "baiduCarlifeWireless",\\n"uri": "/phoneconnectionmanager/devices/fake-phone"\\n'
        fi ;;
    */connections) printf '[]\\n' ;;
esac
exec sleep 300
'''
SEND = '''#!/bin/sh
printf '%s\\n' "$3" >"$PLUGIN_DATA_DIR/request"
'''


@unittest.skipUnless(sys.platform == "linux" and shutil.which("flock"), "Linux and flock required")
class LifecycleTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.data = self.root / "data"
        self.data.mkdir()
        self.tmp = self.root / "tmp"
        self.ready = self.tmp / "ready"
        self.receipt = self.tmp / "cleanup.status"
        self.environment = dict(os.environ, PLUGIN_ID="carlife-autoconnect", PLUGIN_DIR=str(PLUGIN),
                                PLUGIN_DATA_DIR=str(self.data), PLUGIN_TMP_DIR=str(self.tmp),
                                PLUGIN_LOG_DIR=str(self.root / "log"), PLUGIN_CONFIG=str(PLUGIN / "config.json"),
                                RSI_SUB=self.fixture("subscribe", SUBSCRIBE), RSI_SEND=self.fixture("send", SEND),
                                TRIGGER_MODE="rsi", POLL_INTERVAL="1", DEVICE_URI="")
        self.manager = None
        self.addCleanup(self.stop)

    def fixture(self, name, content):
        path = self.root / name
        path.write_text(content, encoding="ascii")
        path.chmod(0o755)
        return str(path)

    def start(self):
        self.manager = subprocess.Popen([PLUGIN / "run.sh"], env=self.environment, stdin=subprocess.DEVNULL)

    def cleanup_entry(self):
        return subprocess.run([PLUGIN / "cleanup.sh"], env=self.environment, timeout=15, check=True)

    def stop(self):
        if self.manager is None:
            return
        if self.manager.poll() is None:
            self.manager.terminate()
            try:
                self.manager.wait(timeout=14)
            except subprocess.TimeoutExpired:
                self.manager.kill()
                self.manager.wait(timeout=5)
        self.cleanup_entry()

    def await_condition(self, predicate, description):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if predicate():
                return
            if self.manager.poll() is not None:
                self.fail(f"Manager exited before {description}: {self.manager.returncode}")
            time.sleep(0.1)
        self.fail(f"Timed out waiting for {description}")

    def test_ready_connection_single_instance_and_stop(self):
        self.start()
        status = self.data / "status"
        self.await_condition(lambda: status.is_file() and "state=unknown\n" in status.read_text(), "unknown state")
        self.assertFalse(self.ready.exists())
        (self.data / "service-available").touch()
        self.await_condition(self.ready.is_file, "ready")
        original_receipt = self.ready.read_text()
        duplicate = subprocess.run([PLUGIN / "run.sh"], env=self.environment, timeout=8)
        self.assertNotEqual(duplicate.returncode, 0)
        self.assertEqual(self.ready.read_text(), original_receipt)
        (self.data / "device-present").touch()
        self.await_condition(lambda: "state=connected\n" in status.read_text(), "connected state")
        self.assertIn('"device":"/phoneconnectionmanager/devices/fake-phone"', (self.data / "request").read_text())
        self.manager.terminate()
        self.assertEqual(self.manager.wait(timeout=14), 0)
        self.assertEqual(self.receipt.read_text(), "CLEAN\n")
        self.assertFalse(self.ready.exists())

    def test_independent_cleanup_after_manager_kill(self):
        (self.data / "service-available").touch()
        self.start()
        self.await_condition(self.ready.is_file, "ready")
        watcher_record = self.data / "processes" / "watcher"
        pid, tick, _ = watcher_record.read_text().split()
        self.manager.kill()
        self.manager.wait(timeout=5)
        self.cleanup_entry()
        self.cleanup_entry()
        self.assertEqual(self.receipt.read_text(), "CLEAN\n")
        self.assertFalse(self.ready.exists())
        self.assertFalse(watcher_record.exists())
        try:
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()
        except FileNotFoundError:
            return
        self.assertTrue(fields[0] == "Z" or fields[19] != tick, "Recorded watcher is still running")
