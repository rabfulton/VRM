"""Retry attachment, never replay a command whose delivery is uncertain."""
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest

from vrm_overlay.companion import CompanionClient, CompanionDisconnected, CompanionUnavailable


class CompanionTransportTests(unittest.TestCase):
    def test_short_attach_retry_sends_a_side_effect_exactly_once(self):
        with tempfile.TemporaryDirectory() as directory:
            path=str(Path(directory)/'companion.sock')
            requests=[]
            errors=[]
            def server():
                try:
                    time.sleep(.12)
                    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as listener:
                        listener.bind(path)
                        listener.listen(1)
                        listener.settimeout(2)
                        peer,_=listener.accept()
                        with peer:
                            peer.settimeout(2)
                            request=json.loads(peer.makefile('rb').readline())
                            requests.append(request)
                            peer.sendall(json.dumps(dict(id=request['id'],result=dict(id='job',state='queued'))).encode()+b'\n')
                except Exception as error:errors.append(error)
            thread=threading.Thread(target=server,daemon=True)
            thread.start()
            client=CompanionClient(path,connect_timeout=.6)
            try:
                self.assertEqual(client.call('avatar_present',dict(text='Only once.'))['id'],'job')
            finally:
                client.close()
                thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertFalse(errors)
            self.assertEqual(len(requests),1)

    def test_missing_companion_is_distinct_and_sends_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            client=CompanionClient(str(Path(directory)/'absent.sock'),connect_timeout=0)
            with self.assertRaises(CompanionUnavailable) as caught:
                client.call('avatar_say',dict(text='Hi.'))
            self.assertEqual(caught.exception.code,'companion_unavailable')
            self.assertIsNone(client.socket)

    def test_disconnect_after_send_reports_uncertainty_without_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            path=str(Path(directory)/'companion.sock')
            listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            listener.bind(path)
            listener.listen(2)
            requests=[]
            def server():
                peer,_=listener.accept()
                with peer:requests.append(json.loads(peer.makefile('rb').readline()))
            thread=threading.Thread(target=server,daemon=True)
            thread.start()
            client=CompanionClient(path)
            try:
                with self.assertRaises(CompanionDisconnected) as caught:
                    client.call('avatar_say',dict(text='Do not replay.'))
                self.assertIn('may have run',str(caught.exception))
                self.assertIsNone(client.socket)
                thread.join(2)
                self.assertEqual(len(requests),1)
                listener.settimeout(.05)
                with self.assertRaises(TimeoutError):listener.accept()
            finally:
                client.close()
                listener.close()
