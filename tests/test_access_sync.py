import copy
import unittest
from agents import access_sync as sync

class ReconcileTests(unittest.TestCase):
    def test_eligible_new_user_has_both_engines_and_neutral_department(self):
        active, registry = sync.reconcile({}, [{"email":"alice@corp.local", "id":"a"*24, "eligible":True}])
        user = active['alice@corp.local']
        self.assertEqual(user['dept'], 'common')
        self.assertEqual(set(user['engines']), {'hermes','openclaw'})
        self.assertEqual(user['id'], 'a'*24)
        self.assertEqual(active, registry)

    def test_removal_and_return_preserve_keys_department_and_files_identity(self):
        rows = [{"email":"alice@corp.local", "id":"a"*24, "eligible":True}]
        active, registry = sync.reconcile({}, rows)
        registry['alice@corp.local']['dept'] = 'finance'
        before = copy.deepcopy(registry)
        active, retained = sync.reconcile(registry, [])
        self.assertEqual(active, {})
        self.assertEqual(retained, before)
        active, retained = sync.reconcile(retained, rows)
        self.assertEqual(active, before)
        self.assertEqual(registry, before)

    def test_id_mismatch_even_when_disabled_fails_before_mutation(self):
        rows = [{"email":"alice@corp.local", "id":"a"*24, "eligible":True}]
        active, known = sync.reconcile({}, rows)
        before = copy.deepcopy(known)
        active,retained=sync.reconcile(known, [{**rows[0], 'id':'b'*24, 'eligible':True}])
        self.assertEqual(active,{})
        self.assertEqual(retained,before)
        self.assertEqual(known, before)

class SyncTests(unittest.TestCase):
    def snapshot(self, records=None):
        return {'version':1,'complete':True,'generated_at':1000,'users':records if records is not None else [{'email':'alice@corp.local','id':'a'*24,'eligible':True}]}

    def test_live_directory_is_traversable_under_restrictive_umask(self):
        import os, stat, tempfile
        from pathlib import Path
        for existing in (False, True):
            with self.subTest(existing=existing), tempfile.TemporaryDirectory() as tmp:
                data=Path(tmp)/'agents-data'
                data.mkdir(mode=0o750)
                data.chmod(0o750)
                if existing:
                    (data/'access-live').mkdir(mode=0o700)
                def apply(users,images,publish):publish(users)
                previous=os.umask(0o077)
                try:
                    sync.run_once(data,self.snapshot,apply,(),now=1000)
                    self.assertEqual(stat.S_IMODE((data/'access-live').stat().st_mode),0o755)
                    self.assertEqual(stat.S_IMODE((data/'access-live'/'users.json').stat().st_mode),0o644)
                    self.assertEqual(stat.S_IMODE(data.stat().st_mode),0o750)
                    self.assertEqual(stat.S_IMODE((data/'access-registry.json').stat().st_mode),0o600)
                finally:
                    os.umask(previous)

    def test_no_repeated_up_and_removed_files_retained(self):
        import tempfile, json
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            calls = []
            def apply(users, images, publish):
                calls.append(copy.deepcopy(users))
                publish(users)
            sync.run_once(data, self.snapshot, apply, ('sha256:h','sha256:o','sha256:r'), now=1000)
            key = calls[0]['alice@corp.local']['agent_key']
            (data/'users'/'personal.txt').parent.mkdir()
            (data/'users'/'personal.txt').write_text('keep')
            sync.run_once(data, self.snapshot, apply, ('sha256:h','sha256:o','sha256:r'), now=1001)
            self.assertEqual(len(calls),1)
            sync.run_once(data, lambda:self.snapshot([]), apply, ('sha256:h','sha256:o','sha256:r'), now=1002)
            self.assertEqual(calls[-1],{})
            self.assertEqual((data/'users'/'personal.txt').read_text(),'keep')
            sync.run_once(data, self.snapshot, apply, ('sha256:h','sha256:o','sha256:r'), now=1003)
            self.assertEqual(calls[-1]['alice@corp.local']['agent_key'],key)

    def test_corrupt_failed_duplicate_or_unsafe_snapshot_no_writes(self):
        import tempfile
        from pathlib import Path
        bad = [None, {}, {**self.snapshot(),'complete':False}, {**self.snapshot(),'generated_at':1}, self.snapshot([{'email':'x\n@corp.local','id':'a'*24,'eligible':True}]), self.snapshot(self.snapshot()['users']*2), self.snapshot([{'email':'alice@corp.local','id':'../bad','eligible':True}]), self.snapshot([{'email':'alice@corp.local','id':'a'*24,'eligible':'false'}])]
        for snapshot in bad:
            with self.subTest(snapshot=snapshot), tempfile.TemporaryDirectory() as tmp:
                data = Path(tmp)
                with self.assertRaises(sync.InvalidSnapshot):
                    sync.run_once(data, lambda:snapshot, lambda *args:self.fail('apply called'), (), now=1000)
                self.assertEqual(list(data.iterdir()),[])
        with tempfile.TemporaryDirectory() as tmp:
            def failed(): raise RuntimeError('upstream down')
            with self.assertRaises(RuntimeError): sync.run_once(Path(tmp),failed,None,(),now=1000)
            self.assertEqual(list(Path(tmp).iterdir()),[])

    def test_check_does_not_write_or_apply(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            result=sync.run_once(Path(tmp),self.snapshot,lambda *args:self.fail('apply called'),(),check=True,now=1000)
            self.assertEqual(result['eligible'],1)
            self.assertEqual(list(Path(tmp).iterdir()),[])

    def test_failed_apply_retries_without_rotating_keys(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp); first=[]
            def fail(users,images,publish):
                first.append(copy.deepcopy(users)); publish(users); raise RuntimeError('docker failure')
            with self.assertRaises(RuntimeError):sync.run_once(data,self.snapshot,fail,(),now=1000)
            self.assertTrue((data/'.access-sync-pending').exists())
            def succeed(users,images,publish):
                self.assertEqual(users,first[0]);publish(users)
            sync.run_once(data,self.snapshot,succeed,(),now=1001)
            self.assertFalse((data/'.access-sync-pending').exists())

    def test_invalid_registry_slug_no_writes(self):
        import tempfile, json
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp)
            _,known=sync.reconcile({},self.snapshot()['users'])
            known['alice@corp.local']['slug']='../../finance'
            original=json.dumps({'users':known})
            (data/'users.json').write_text(original)
            with self.assertRaises(sync.InvalidSnapshot): sync.run_once(data,self.snapshot,None,(),now=1000)
            self.assertEqual((data/'users.json').read_text(),original)
            self.assertEqual(len(list(data.iterdir())),1)

    def test_live_loader_uses_readonly_node_snapshot_and_sanitizes_failure(self):
        from unittest.mock import patch
        import subprocess
        with patch.object(sync.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'{bad','secret-error')):
            with self.assertRaises(sync.InvalidSnapshot): sync.load_snapshot('LibreChat')

    def test_conflict_does_not_block_unrelated_revocation(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp)
            rows=self.snapshot()['users']+[{'email':'bob@corp.local','id':'b'*24,'eligible':True}]
            def apply(users,images,publish):publish(users)
            sync.run_once(data,lambda:self.snapshot(rows),apply,(),now=1000)
            new=[{**rows[0],'id':'c'*24},{**rows[1],'eligible':False}]
            report=sync.run_once(data,lambda:self.snapshot(new),apply,(),now=1001)
            self.assertEqual(report['conflicts'],1)
            self.assertEqual(sync.read_users(data/'users.json'),{})
            retained=sync.read_users(data/'access-registry.json')
            self.assertEqual(retained['alice@corp.local']['id'],'a'*24)
            self.assertEqual(len(retained),2)

    def test_crossprocess_lock_skips_without_upstream(self):
        import fcntl,subprocess,tempfile,json
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            lock=Path(tmp)/'lock'
            with lock.open('a') as handle:
                fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
                result=subprocess.run(['python3',str(Path(sync.__file__)),'--check','--lock',str(lock)],text=True,capture_output=True)
                self.assertEqual(result.returncode,0)
                self.assertEqual(json.loads(result.stdout)['skipped'],'locked')

    def test_invalid_pinned_images_rejected(self):
        import tempfile,json
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp)
            (data/'access-images.json').write_text(json.dumps(['latest']*3))
            with self.assertRaises(sync.InvalidSnapshot):sync.pinned_images(data)

class StandTests(unittest.TestCase):
    def test_manual_csv_up_is_refused_in_managed_mode(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from agents import stand
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp);(data/'access-registry.json').write_text('{}')
            with patch.object(stand,'DATA',data),self.assertRaises(SystemExit):stand.cmd_up()

    def test_managed_up_never_reads_csv_queries_mongo_or_builds(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from agents import stand
        desired,_=sync.reconcile({},[{'email':'alice@corp.local','id':'a'*24,'eligible':True}])
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp)
            with patch.multiple(stand, DATA=data, GW=data, LC=data), patch.object(stand,'ensure_env_key'), patch.object(stand,'env_file',return_value={'AGENTS_ROUTER_KEY':'r','DOC_INTERNAL_KEY':'d','LITELLM_MASTER_KEY':'m','LIBRECHAT_JWT_REFRESH_SECRET':'j'}), patch.object(stand,'read_users',side_effect=AssertionError('csv')), patch.object(stand,'librechat_id',side_effect=AssertionError('mongo')), patch.object(stand,'build_images',side_effect=AssertionError('build')), patch.object(stand,'prepare_user'), patch.object(stand,'sync_skills'), patch.object(stand,'dc') as dc:
                published=[]
                stand.cmd_up(managed_users=desired,reuse_images=('sha256:h','sha256:o','sha256:r'),publish_users=lambda u:published.append(copy.deepcopy(u)))
                self.assertEqual(published,[desired])
                text=(data/'docker-compose.yml').read_text()
                self.assertIn('image: sha256:r',text)
                self.assertIn('USERS_FILE: /data/access-live/users.json',text)
                self.assertNotIn('/users.json:/data/users.json:ro',text)
                self.assertNotIn('--build',str(dc.call_args_list))

if __name__ == '__main__': unittest.main()
