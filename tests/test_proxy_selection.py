import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app.ninja import Ninja
from app.proxy_selection import MEDIA_GROUP, MediaSelector
from app.settings import Settings, SettingsError


class FakeNinja:
    proxy = 'http://test-proxy'

    def __init__(self):
        self.log = Mock()
        self.now = 'manual'
        self.mode = 'rule'
        self.connections = None
        self.calls = []
        self.delays = {'slow': [50, 55], 'fast': [80, 82], 'flaky': [20, 0]}
        self.rules = [{'type': 'DomainSuffix', 'payload': host, 'proxy': MEDIA_GROUP}
                      for host in ('youtube.com', 'googlevideo.com', 'tiktok.com')]

    def _call(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if path == '/api/mode':return {'mode': self.mode}
        if path == '/api/nodes':
            return {'proxies': {MEDIA_GROUP: {'type': 'Selector', 'now': self.now,
                      'all': ['manual', 'slow', 'fast', 'flaky', 'DIRECT']},
                      **{n: {'type': 'Shadowsocks'} for n in ('slow', 'fast', 'flaky')},
                      'manual': {'type': 'URLTest', 'all': ['slow']}, 'DIRECT': {'type': 'Direct'}}}
        if path == '/api/rules':return {'rules': self.rules}
        if path == '/api/connections':return {'connections': self.connections}
        if path == '/api/nodes/test':
            values = self.delays[payload['name']]
            return {'delay': values.pop(0) if len(values) > 1 else values[0]}
        if path == '/api/nodes/select':
            assert payload['group'] == MEDIA_GROUP
            self.now = payload['name']
            return {}
        raise AssertionError(path)


class SelectionTests(unittest.TestCase):
    def make(self):
        n = FakeNinja()
        s = MediaSelector(n, {}, clock=lambda: 10000)
        s._probe = lambda site='youtube': {'slow': 1e6, 'fast': 4e6}[n.now]
        return n, s

    def test_stability_then_throughput_not_ping_only_and_restore(self):
        n, s = self.make()
        s.select()
        self.assertEqual(n.now, 'fast')
        self.assertEqual(s.public()['state'], 'selected')
        selected = [p['name'] for m, url, p in n.calls if url == '/api/nodes/select']
        self.assertNotIn('flaky', selected)
        self.assertNotIn('DIRECT', selected)
        s.restore()
        self.assertEqual(n.now, 'manual')
        self.assertFalse(any('/close' in url or url in ('/api/mode', '/api/rules') and m != 'GET'
                             for m, url, _ in n.calls))

    def test_cache_reused_and_failure_cools_node(self):
        n, s = self.make();s.select();s.restore();n.calls.clear()
        s.select()
        self.assertEqual(n.now, 'fast')
        self.assertFalse(any(url == '/api/nodes/test' for _, url, _ in n.calls))
        s.report(failed=True);s.restore();s.select()
        self.assertEqual(n.now, 'slow')
        self.assertGreater(s.nodes['fast']['cooldown'], 10000)

    def test_actual_download_speed_affects_next_selection(self):
        n, s = self.make();s.select();s.report(bps=10000);s.restore()
        s.cache={};s.select()
        self.assertEqual(n.now, 'slow')

    def test_active_external_connection_never_switches(self):
        n, s = self.make();n.connections=[{'id': 'external'}]
        s.select()
        self.assertEqual(n.now, 'manual')
        self.assertEqual(s.public()['state'], 'deferred')
        self.assertFalse(any(method == 'POST' for method, _, _ in n.calls))

    def test_all_transfer_probes_fail_restores_original(self):
        n, s = self.make();s._probe=Mock(side_effect=OSError('unavailable'))
        s.select()
        self.assertEqual(n.now, 'manual')
        self.assertIsNone(s.held)
        self.assertEqual(s.public()['state'], 'deferred')

    def test_manual_switch_during_probe_is_preserved(self):
        n, s = self.make()
        def probe(site='youtube'):
            n.now='user-picked'
            return 4e6
        s._probe=probe;s.select()
        self.assertEqual(n.now, 'user-picked')
        self.assertIsNone(s.held)

    def test_restore_waits_for_external_connection(self):
        n, s = self.make();s.select();n.connections=[{'id': 'external'}];s.restore()
        self.assertEqual(n.now,'fast');self.assertIsNotNone(s.pending_restore)
        n.connections=None;s.restore()
        self.assertEqual(n.now,'manual');self.assertIsNone(s.pending_restore)

    def test_unsupported_route_or_disabled_never_mutates(self):
        for case in ('global', 'rule_mismatch', 'unknown_rule', 'disabled', 'twitter'):
            n,s=self.make()
            if case=='global':n.mode='global'
            if case=='rule_mismatch':n.rules[0]['proxy']='shared'
            if case=='unknown_rule':n.rules.insert(0,{'type':'RuleSet','payload':'test','proxy':'shared'})
            if case=='disabled':s.settings={'proxy_auto_select':False}
            s.select('twitter' if case=='twitter' else 'youtube')
            self.assertFalse(any(method=='POST' for method,_,_ in n.calls),case)

    def test_persistence_contains_no_tokens_or_urls(self):
        n,s=self.make()
        with tempfile.TemporaryDirectory() as tmp:
            s.path=Path(tmp)/'history.json';s.select();s.report(bps=2e6)
            data=s.path.read_text()
            self.assertNotIn('http',data)
            loaded=MediaSelector(n,{},s.path,clock=lambda:10000)
            self.assertEqual(loaded.cache,s.cache)
            self.assertEqual(loaded.nodes,s.nodes)
            loaded.restore()
            self.assertEqual(n.now,'manual')

    def test_applied_switch_with_lost_response_is_restored(self):
        n,s=self.make();original=n._call
        def call(method,path,payload=None):
            result=original(method,path,payload)
            if path=='/api/nodes/select' and payload['name']=='slow':
                raise OSError('response lost after applying node')
            return result
        n._call=call;s.select()
        self.assertEqual(n.now,'manual')

    def test_standard_ip_rules_do_not_prevent_domain_selection(self):
        n,s=self.make()
        n.rules.insert(0,{'type':'IPCIDR','payload':'192.168.0.0/16','proxy':'DIRECT'})
        n.rules.insert(0,{'type':'ProcessName','payload':'com.viu.phone','proxy':MEDIA_GROUP})
        s.select()
        self.assertEqual(n.now,'fast')

    def test_probe_caps_transfer_bytes_when_server_ignores_range(self):
        from app.proxy_selection import LIMIT
        n,s=self.make();del s._probe
        reads=[]
        class Response:
            status=200
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,count):return b'User-agent: *'
            def geturl(self):return 'https://www.youtube.com/'
            def read1(self,count):reads.append(count);return b'<html>'+b'x'*(count-6)
        opener=Mock();opener.open.side_effect=lambda *a,**k:Response()
        with patch('app.proxy_selection.urllib.request.build_opener',return_value=opener):
            self.assertGreater(s._probe(),0)
        self.assertEqual(sum(reads),2*LIMIT)
        self.assertEqual(opener.open.call_count,4)

    def test_tiktok_rechecks_instead_of_using_youtube_cache(self):
        n,s=self.make();s.select();s.restore();n.calls.clear();s.select('tiktok')
        self.assertTrue(any(url=='/api/nodes/test' for _,url,_ in n.calls))
        self.assertEqual(s.cache['site'],'tiktok')

    def test_concurrent_leases_pin_node_until_last_release(self):
        n=Ninja('http://api','token','http://proxy',log=Mock())
        n.proxy_works=Mock(return_value=True);n.selector=Mock();n.selector.pending_restore=None
        n.acquire();n.acquire('tiktok')
        n.selector.select.assert_called_once_with('youtube')
        n.release();n.selector.restore.assert_not_called()
        n.release();n.selector.restore.assert_called_once()

    def test_settings_validate_boolean(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=Settings(tmp,{'BA_DOWNLOAD_DIR':tmp})
            self.assertTrue(s.get('proxy_auto_select'))
            s.update({'proxy_auto_select':False});self.assertFalse(s.get('proxy_auto_select'))
            with self.assertRaises(SettingsError):s.update({'proxy_auto_select':'false'})


if __name__=='__main__':unittest.main()
