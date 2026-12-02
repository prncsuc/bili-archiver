"""Publishing checks use only temporary local files, never a GitHub account."""
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import urllib.error

spec=importlib.util.spec_from_file_location('publish',Path(__file__).parents[1]/'scripts/publish_github.py')
publish=importlib.util.module_from_spec(spec);spec.loader.exec_module(publish)


class PublisherTest(unittest.TestCase):
    def test_dotenv_does_not_execute_expansions_or_read_unrelated_values(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'.env'
            path.write_text('UNRELATED=password\nexport GITHUB_API_8845="fixture-$(not-executed)"\n',encoding='utf-8')
            with patch.dict(os.environ,{},clear=True):
                self.assertEqual(publish.load_key(path),'fixture-$(not-executed)')

    def test_allowlist_excludes_runtime_and_private_history(self):
        files=publish.source_files()
        self.assertIn('.github/workflows/ci.yml',files)
        for prefix in ('data/','downloads/','reference/','deliveries/','research/','hermes/'):
            self.assertFalse(any(name.startswith(prefix) for name in files))
        self.assertNotIn('.env',files);self.assertNotIn('config.json',files)

    def test_missing_credential_message_does_not_contain_environment_values(self):
        with patch.dict(os.environ,{'OTHER_SECRET':'sensitive'},clear=True):
            with self.assertRaises(ValueError) as error:publish.load_key(None)
        self.assertNotIn('sensitive',str(error.exception))

    def test_403_exposes_permission_header_but_not_raw_response_or_token(self):
        error=urllib.error.HTTPError('https://api.github.com/user/repos',403,'Forbidden',
            {'X-Accepted-GitHub-Permissions':'administration=write'},
            io.BytesIO(json.dumps({'message':'Resource not accessible by personal access token',
                                  'debug':'fixture-private-value'}).encode()))
        gh=publish.GitHub('fixture-private-value')
        with patch.object(publish.urllib.request,'urlopen',side_effect=error):
            with self.assertRaises(publish.GitHubError) as caught:gh.api('/user/repos',{'name':'test'})
        text=str(caught.exception)
        self.assertIn('administration=write',text)
        self.assertIn('Resource not accessible',text)
        self.assertNotIn('fixture-private-value',text)
        self.assertEqual(caught.exception.status,403)
        self.assertTrue(error.fp.closed)

    def test_unrecognized_error_body_never_echoed(self):
        error=publish.GitHubError(403,'POST','/user/repos',
            json.dumps({'message':'unexpected text with fixture-private-value'}).encode())
        self.assertNotIn('fixture-private-value',str(error))
        self.assertIn('HTTP 403',str(error))

    def test_manually_created_empty_repository_initialized_then_ref_read(self):
        gh=Mock();ref={'object':{'sha':'new-commit'}}
        gh.api.side_effect=[None,[],{'content':{}},ref]
        self.assertEqual(publish.ensure_default_ref(gh,'owner/bili-archiver','main',{'README.md':b'public readme'}),ref)
        calls=gh.api.call_args_list
        self.assertEqual(calls[1].args[0],'/repos/owner/bili-archiver/commits?per_page=1')
        self.assertEqual(calls[2].args[0],'/repos/owner/bili-archiver/contents/README.md')
        self.assertEqual(calls[2].kwargs['method'],'PUT')
        self.assertEqual(calls[2].args[1]['branch'],'main')

    def test_existing_ref_requires_no_initialization(self):
        gh=Mock();ref={'object':{'sha':'existing'}};gh.api.return_value=ref
        self.assertEqual(publish.ensure_default_ref(gh,'owner/repo','main',{}),ref)
        gh.api.assert_called_once()

    def test_missing_branch_in_nonempty_repository_does_not_create_commit(self):
        gh=Mock();gh.api.side_effect=[None,[{'sha':'other-branch'}]]
        with self.assertRaisesRegex(ValueError,'non-empty'):
            publish.ensure_default_ref(gh,'owner/repo','main',{'README.md':b'public'})
        self.assertEqual(gh.api.call_count,2)

    def test_only_specific_empty_repository_409_is_treated_as_empty(self):
        for message,empty in [('Git Repository is empty.',True),('Unrelated conflict',False)]:
            gh=publish.GitHub('fixture-token')
            error=urllib.error.HTTPError('url',409,'Conflict',{},io.BytesIO(json.dumps({'message':message}).encode()))
            with patch.object(publish.urllib.request,'urlopen',side_effect=error):
                if empty:self.assertEqual(gh.api('/repos/o/r/commits',empty=True),[])
                else:
                    with self.assertRaises(publish.GitHubError):gh.api('/repos/o/r/commits',empty=True)

    def test_creation_refused_message_has_concrete_recovery_instructions(self):
        error=publish.GitHubError(403,'POST','/user/repos')
        text=publish.creation_help('prncsuc/bili-archiver',error)
        for expected in ('https://github.com/new','prncsuc/bili-archiver',
                         'Contents=Read and write','Workflows=Read and write','same publish command'):
            self.assertIn(expected,text)

    def test_creation_403_stops_before_source_or_release_upload(self):
        import hashlib
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);dist=root/'dist';dist.mkdir()
            sources={'README.md':b'public fixture'}
            manifest={'README.md':hashlib.sha256(sources['README.md']).hexdigest()}
            (dist/'SOURCE-MANIFEST.json').write_text(json.dumps(manifest))
            for name in ('bili-archiver-source.zip','bili-archiver-windows-x64.zip'):
                (dist/name).write_bytes(b'fixture')
            (dist/'SHA256SUMS').write_text(''.join(
                hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.name+'\n'
                for p in dist.iterdir()))
            gh=Mock()
            gh.api.side_effect=[{'login':'prncsuc'},None,
                                publish.GitHubError(403,'POST','/user/repos')]
            with patch.object(publish,'ROOT',root),patch.object(publish,'source_files',return_value=sources), \
                 patch.object(publish,'load_key',return_value='fixture-token'), \
                 patch.object(publish,'GitHub',return_value=gh), \
                 patch.object(publish.sys,'argv',['publish_github.py']):
                with self.assertRaisesRegex(ValueError,'https://github.com/new'):
                    publish.main()
            self.assertEqual(gh.api.call_count,3)
            gh.upload.assert_not_called()
            self.assertFalse((dist/'PUBLISH-RESULT.json').exists())
