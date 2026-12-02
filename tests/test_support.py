import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from app.connections import Connections
from app.events import Events
from app.ninja import Ninja
from app.recovery import failure_policy
from app.settings import Settings,SettingsError
from app.store import Store
from app.support import Support


class SupportTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.connections=Connections(self.root,{})
        self.store=Store(self.root/'tasks.sqlite');self.addCleanup(self.store.db.close)
        self.events=Events(self.root/'events.json');self.support=Support(self.store,self.events,self.connections)
        self.tid=self.store.add('https://youtu.be/aqz-KE-bpKQ',{'items':['video']});self.store.next_task()

    def failure(self):
        self.store.fail_or_retry(self.tid,['HTTP Error 403 https://cdn.example/x?token=secret'],failure_policy(['HTTP Error 403'],0))
        return self.store.pending_repairs()[0]['id']

    def test_default_off_keeps_durable_incident(self):
        self.failure()
        with patch.object(self.support,'request') as request:self.support._publish()
        request.assert_not_called();self.assertEqual(len(self.store.pending_repairs()),1)
        self.assertFalse(self.support.status()['configured'])

    def test_llm_receipt_is_not_download_success_and_no_secrets_in_body(self):
        self.connections.update({'repair_mode':'llm','llm_base_url':'https://api.example/v1','llm_model':'model','llm_api_key':'fixture-key'})
        identifier=self.failure()
        with patch.object(self.support,'request',return_value={'choices':[{'message':{'content':'请检查账号权限'}}]}) as request:
            self.support._publish()
        self.assertEqual(self.support.receipt(identifier)['state'],'agent_finished')
        self.assertEqual(self.store.get(self.tid)['status'],'failed')
        body=json.dumps(request.call_args.args[1]);self.assertNotIn('secret',body);self.assertNotIn('fixture-key',body)
        self.assertFalse(self.store.pending_repairs())

    def test_webhook_idempotency_and_manual_resend(self):
        self.connections.update({'repair_mode':'webhook','webhook_url':'http://localhost:9000/incidents'})
        identifier=self.failure()
        with patch.object(self.support,'request',return_value={}) as request:
            self.support._publish();self.support._publish()
            request.assert_called_once();self.assertTrue(request.call_args.args[3].startswith(identifier+':'))
            self.support.retry_delivery(identifier);self.support._publish();self.assertEqual(request.call_count,2)

    def test_failed_delivery_stays_pending_and_receipt_cannot_claim_resolved(self):
        self.connections.update({'repair_mode':'webhook','webhook_url':'http://localhost:9000'})
        identifier=self.failure()
        with patch.object(self.support,'request',side_effect=OSError()):self.support._publish()
        self.assertTrue(self.store.pending_repairs())
        with self.assertRaises(ValueError):self.support.save_receipt(identifier,'resolved','done')

    def test_file_outbox_is_portable_and_closed_incident_rejects_stale_receipt(self):
        self.connections.update({'repair_mode':'file'});identifier=self.failure();self.support._publish()
        self.assertTrue((self.root/'support/outbox'/(identifier+'.json')).is_file())
        self.store.requeue(self.tid)
        with self.assertRaises(ValueError):self.support.save_receipt(identifier,'agent_finished','late')

    def test_secrets_redacted_persisted_and_clear_explicitly(self):
        public=self.connections.update({'proxy_url':'socks5h://user:pass@127.0.0.1:1080','llm_api_key':'secret'})
        self.assertNotIn('secret',json.dumps(public));self.assertNotIn('pass@',json.dumps(public))
        reloaded=Connections(self.root,{});self.assertEqual(reloaded.snapshot()['llm_api_key'],'secret')
        reloaded.update({'llm_model':'other'});self.assertEqual(reloaded.snapshot()['llm_api_key'],'secret')
        reloaded.update({'llm_api_key':''});self.assertFalse(reloaded.public()['llm_api_key_configured'])

    def test_proxy_address_only_does_not_require_ninja(self):
        n=Ninja('','','socks5h://localhost:1080')
        with patch.object(n,'proxy_works',side_effect=AssertionError('should use target requests')):
            self.assertEqual(n.acquire(),'socks5h://localhost:1080')
            with self.assertRaises(ValueError):n.set_proxy('')
            n.release();n.set_proxy('');self.assertEqual(n.users,0)

    def test_root_boundary_uses_platform_separator(self):
        import os
        roots=[self.root/'a',self.root/'b'];[p.mkdir() for p in roots]
        settings=Settings(self.root,{'BA_DOWNLOAD_DIR':str(roots[0]),'BA_ALLOWED_ROOTS':os.pathsep.join(map(str,roots))})
        self.assertEqual(settings.check_dir(str(roots[1]/'视频')),roots[1]/'视频')
        with self.assertRaises(SettingsError):settings.check_dir(str(self.root/'outside'))

    def test_policy_bounded_and_permanent_failures_not_retried(self):
        self.assertEqual(failure_policy(['HTTP Error 403'],99)['delays'],(60,300,900))
        for error in ('no space left','Private video','cookies are no longer valid'):
            self.assertFalse(failure_policy([error])['retryable'])

    def test_real_webhook_http_and_close_notification(self):
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        import threading
        received=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def do_POST(self):
                received.append((self.headers.get('Idempotency-Key'),json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                self.send_response(200);self.end_headers();self.wfile.write(b'{"state":"dispatched"}')
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            self.connections.update({'repair_mode':'webhook','webhook_url':f'http://127.0.0.1:{server.server_port}/incidents'})
            identifier=self.failure();self.support._publish()
            self.assertEqual(received[0][0],identifier+':1')
            self.assertEqual(received[0][1]['state'],'open')
            self.store.requeue(self.tid);self.support._publish()
            self.assertEqual(received[1][1]['state'],'superseded')
            self.assertFalse(self.store.pending_repairs())
        finally:
            server.shutdown();server.server_close();thread.join(timeout=3)
