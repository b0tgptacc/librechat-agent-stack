#!/usr/bin/env python3
"""Reconcile an authoritative complete LDAP/Mongo snapshot. Standard library only."""
import copy
import hashlib
import re
import secrets
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

EMAIL = re.compile(r'[a-z0-9.!#$%&*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?')

def validate_records(records):
    if not isinstance(records, list):
        raise InvalidSnapshot('users must be a complete list')
    emails, ids = set(), set()
    for row in records:
        if not isinstance(row, dict) or set(row) != {'email','id','eligible'}:
            raise InvalidSnapshot('invalid identity schema')
        email, uid = row['email'], row['id']
        if not isinstance(email,str) or len(email)>254 or not EMAIL.fullmatch(email) or not isinstance(uid,str) or not re.fullmatch('[0-9a-f]{24}',uid) or type(row['eligible']) is not bool:
            raise InvalidSnapshot('invalid identity value')
        if email in emails or uid in ids:
            raise InvalidSnapshot('duplicate identity')
        emails.add(email); ids.add(uid)

def validate_registry(users):
    if not isinstance(users,dict):
        raise InvalidSnapshot('invalid registry')
    slugs, ids = set(), set()
    for email,u in users.items():
        if not isinstance(email,str) or not EMAIL.fullmatch(email) or not isinstance(u,dict):
            raise InvalidSnapshot('invalid registry identity')
        if not isinstance(u.get('slug'),str) or not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}',u['slug']) or u['slug'] in slugs:
            raise InvalidSnapshot('unsafe or duplicate slug')
        slugs.add(u['slug'])
        uid=u.get('id','')
        if uid and (not isinstance(uid,str) or not re.fullmatch('[0-9a-f]{24}',uid) or uid in ids):
            raise InvalidSnapshot('unsafe or duplicate registry id')
        if uid: ids.add(uid)
        if not isinstance(u.get('dept'),str) or not re.fullmatch('[a-z0-9-]{2,30}',u['dept']) or u['dept'] in ('company','tools'):
            raise InvalidSnapshot('unsafe department')
        if not isinstance(u.get('agent_key'),str) or not re.fullmatch('[a-zA-Z0-9_-]{16,200}',u['agent_key']):
            raise InvalidSnapshot('invalid agent key')
        if not isinstance(u.get('engines'),dict) or set(u['engines'])-set(ENGINES):
            raise InvalidSnapshot('invalid engines')
        for value in u['engines'].values():
            if not isinstance(value,dict) or not isinstance(value.get('key'),str) or not re.fullmatch('[a-zA-Z0-9_-]{16,200}',value['key']):
                raise InvalidSnapshot('invalid engine key')

def atomic_json(path, value, mode=0o600):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.'+path.name,dir=path.parent)
    try:
        with os.fdopen(fd,'w') as handle:
            json.dump(value,handle,ensure_ascii=False,indent=2)
            handle.flush(); os.fsync(handle.fileno())
        os.chmod(tmp,mode)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def read_users(path):
    if not path.exists(): return {}
    try:
        payload=json.loads(path.read_text())
        users=payload['users']
        validate_registry(users)
        return users
    except (ValueError,KeyError,TypeError) as exc:
        raise InvalidSnapshot('corrupt local registry') from exc

def run_once(data, snapshot_loader, apply, images, check=False, now=None):
    now=time.time() if now is None else now
    snapshot=snapshot_loader()  # no filesystem writes before successful complete validation
    if not isinstance(snapshot,dict) or snapshot.get('version')!=1 or snapshot.get('complete') is not True:
        raise InvalidSnapshot('incomplete upstream snapshot')
    stamp=snapshot.get('generated_at')
    if type(stamp) not in (int,float) or not (0 <= now-stamp <= 60):
        raise InvalidSnapshot('stale upstream snapshot')
    validate_records(snapshot.get('users'))
    current=read_users(data/'users.json')
    registry=read_users(data/'access-registry.json') if (data/'access-registry.json').exists() else current
    for email,user in current.items():
        if email in registry and registry[email] != user:
            saved=registry[email]
            if any(user.get(k) != saved.get(k) for k in ('slug','agent_key','dept')) or (user.get('id') and user.get('id') != saved.get('id')) or any(saved.get('engines',{}).get(e) != v for e,v in user['engines'].items()):
                raise InvalidSnapshot('registry and active identities differ')
        if email not in registry: registry[email]=copy.deepcopy(user)
    desired,retained=reconcile(registry,snapshot['users'])
    validate_registry(retained)
    changed=desired!=current or (data/'.access-sync-pending').exists()
    conflicts=sum(bool(registry.get(row['email'],{}).get('id')) and registry[row['email']]['id'] != row['id'] for row in snapshot['users'])
    report={'mongo_users':len(snapshot['users']),'eligible':len(desired),'retained':len(retained),'conflicts':conflicts,'changed':changed,'check':check}
    if check: return report
    data.mkdir(parents=True,exist_ok=True)
    def publish(users):
        # Directory bind mount, not file bind: replacement is visible to existing router.
        (data/'access-live').mkdir(exist_ok=True)
        (data/'access-live').chmod(0o755)  # Router UID must traverse even with umask 077.
        atomic_json(data/'access-live'/'users.json',{'users':users},0o644)
        atomic_json(data/'users.json',{'users':users},0o644)
    if changed:
        atomic_json(data/'access-registry.json',{'users':retained})
        atomic_json(data/'.access-sync-pending',{'pending':True})
        apply(desired,images,publish)
        (data/'.access-sync-pending').unlink()
    return report

def load_snapshot(container='LibreChat'):
    script=Path(__file__).with_name('access_snapshot.cjs').read_text()
    result=subprocess.run(['docker','exec','-i',container,'node'],input=script,text=True,capture_output=True,timeout=45)
    if result.returncode:
        raise InvalidSnapshot('LDAP/Mongo snapshot failed; no grants changed')
    try: return json.loads(result.stdout)
    except ValueError as exc: raise InvalidSnapshot('malformed upstream JSON') from exc

def pinned_images(data):
    path=data/'access-images.json'
    if path.exists():
        images=json.loads(path.read_text())
    else:
        result=subprocess.run(['docker','ps','-a','--format','{{.Names}}'],check=True,text=True,capture_output=True)
        names=result.stdout.splitlines()
        groups=[[name for name in names if name.startswith('agent-'+engine+'-')] for engine in ENGINES]+[['agents-router']]
        images=[]
        for group in groups:
            if not group: raise InvalidSnapshot('no existing engine image; pin approved image IDs first')
            r=subprocess.run(['docker','inspect','--format','{{.Image}}',*group],check=True,text=True,capture_output=True)
            ids=set(r.stdout.splitlines())
            if len(ids)!=1: raise InvalidSnapshot('ambiguous existing engine images')
            images.append(ids.pop())
    if not isinstance(images,list) or len(images)!=3 or any(not isinstance(i,str) or not re.fullmatch('sha256:[0-9a-f]{64}',i) for i in images):
        raise InvalidSnapshot('invalid pinned image IDs')
    return tuple(images)

def main():
    import argparse
    import contextlib
    import fcntl
    import io
    import sys
    import stand
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check',action='store_true',help='read-only nonsecret counts')
    parser.add_argument('--data',type=Path,default=stand.DATA)
    parser.add_argument('--container',default='LibreChat')
    parser.add_argument('--lock',type=Path,default=Path('/run/lock/avtom1cgl-agents.lock'))
    args=parser.parse_args()
    try:
        with args.lock.open('a') as lock:
            try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                print(json.dumps({'ok':True,'skipped':'locked'}));return 0
            # Resolve LDAP/Mongo before any state-changing write.
            snapshot=load_snapshot(args.container)
            images=pinned_images(args.data)
            stand.DATA=args.data
            def apply(users, image_ids, publish):
                subprocess.run(['docker','image','inspect',*image_ids],check=True,capture_output=True)
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    stand.cmd_up(managed_users=users,reuse_images=image_ids,publish_users=publish)
            report=run_once(args.data,lambda:snapshot,apply,images,check=args.check)
            if not args.check and not (args.data/'access-images.json').exists():
                atomic_json(args.data/'access-images.json',list(images))
            print(json.dumps({'ok':True,**report},sort_keys=True))
            return 0
    except Exception as exc:
        # Never expose subprocess stderr, env, identities, or keys.
        print(json.dumps({'ok':False,'error':type(exc).__name__,'state':'unchanged_or_retry_pending'}),file=sys.stderr)
        return 1

ENGINES = ('hermes', 'openclaw')

class InvalidSnapshot(ValueError):
    pass

def reconcile(known, records):
    """Pure apart from new identity secrets. Never transfer existing data to another ID."""
    registry = copy.deepcopy(known)
    active = {}
    for row in records:
        email = row['email']
        user = copy.deepcopy(registry.get(email, {}))
        if user.get('id') and user['id'] != row['id']:
            continue  # quarantine reused email: never inherit old identity data/keys
        if not row['eligible']:
            continue
        user.setdefault('slug', 'u-' + hashlib.sha256(email.encode()).hexdigest()[:24])
        user.setdefault('agent_key', 'ak-' + secrets.token_hex(24))
        user.setdefault('dept', 'common')
        user['id'] = row['id']
        engines = user.setdefault('engines', {})
        for engine in ENGINES:
            if engine not in engines:
                engines[engine] = {'key': secrets.token_hex(24)}
        registry[email] = user
        active[email] = user
    return active, registry

if __name__ == "__main__":
    raise SystemExit(main())
