import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.request import Request, urlopen

import ping_server as p


class Target(BaseHTTPRequestHandler):
    def reply(self, code):
        self.send_response(code)
        self.end_headers()

    def do_HEAD(self):
        if self.path.startswith('/slow/'):
            time.sleep(0.7)
        self.reply(405 if self.path.startswith('/fallback/') else 503 if self.path.startswith('/failed/') else 404 if self.path.startswith('/missing/') else 200)

    def do_GET(self):
        self.reply(503 if self.path.startswith('/failed/') else 200)

    def log_message(self, *args):
        pass


class Tests(unittest.TestCase):
    def test_discovery(self):
        env = {f'TARGET_URL_{i}': f'https://s{i}.example.com' for i in range(1, 201)}
        env.update(TARGET_URL='https://old.example.com', TARGET_URL_MINI='mini.example.com', TARGET_URL9='s9.example.com/keepalive', TARGET_URLS='s1.example.com;new.example.com,extra.example.com', TARGET_URL_EMPTY='', TARGET_URL_BAD='ftp://bad.example.com')
        targets, invalid = p.discover(env)
        self.assertEqual(len(targets), 204)
        self.assertEqual(invalid, ['TARGET_URL_BAD'])
        self.assertTrue(all(url.endswith('/keepalive') for url in targets.values()))

    def test_http_and_independence(self):
        with ThreadingHTTPServer(('127.0.0.1', 0), Target) as target:
            threading.Thread(target=target.serve_forever, daemon=True).start()
            base = f'http://127.0.0.1:{target.server_port}'
            with patch.dict(os.environ, {'TARGET_URL_1':base+'/slow', 'TARGET_URL_2':base+'/fallback', 'TARGET_URL_3':base+'/failed', 'TARGET_URL_4':base+'/missing'}, clear=True):
                w = p.Watchdog()
            slow = threading.Thread(target=w.ping_once, args=('TARGET_URL_1',))
            slow.start()
            self.assertTrue(w.ping_once('TARGET_URL_2'))
            self.assertTrue(slow.is_alive())
            self.assertFalse(w.ping_once('TARGET_URL_3'))
            self.assertTrue(w.ping_once('TARGET_URL_4'))
            self.assertFalse(w.states['TARGET_URL_4']['endpoint_ok'])
            slow.join(2)
            self.assertFalse(slow.is_alive())
            self.assertEqual(w.health()['ok_count'], 3)
            self.assertEqual(w.health()['fail_count'], 1)
            with ThreadingHTTPServer(('127.0.0.1', 0), p.Handler) as health:
                health.watchdog = w
                threading.Thread(target=health.serve_forever, daemon=True).start()
                root = f'http://127.0.0.1:{health.server_port}'
                for path in ('/', '/healthz', '/keepalive'):
                    with urlopen(root+path) as r:
                        self.assertEqual(json.load(r)['target_count'], 4)
                    with urlopen(Request(root+path, method='HEAD')) as r:
                        self.assertEqual(r.status, 200)
                        self.assertEqual(r.read(), b'')
                health.shutdown()
            target.shutdown()

    def test_disabled_and_empty(self):
        with patch.dict(os.environ, {'PING_ENABLED':'0', 'PING_INTERVAL_SECONDS':'bad'}, clear=True):
            w = p.Watchdog()
            w.start()
            self.assertFalse(w.enabled)
            self.assertEqual(w.interval, 600)
            self.assertFalse(w.health()['target_configured'])


if __name__ == '__main__':
    unittest.main()
