import socket,sqlite3,tempfile,unittest
from pathlib import Path
from instance_registry import *
class P:
 def verify(self,w,k):return k.startswith('ok')
def port():
 with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
class T(unittest.TestCase):
 def setUp(self):
  self.x=Path.cwd();self.d=sqlite3.connect(':memory:');self.r=InstanceRegistry(lambda:self.d,allowed_root=self.x,identity_probe=P())
  for n in 'ab':self.r.register_tenant(n,n)
  self.a=self.r.register_principal('a','tenant_admin')['principal_id'];self.b=self.r.register_principal('b','tenant_admin')['principal_id']
 def tearDown(self):self.d.close()
 def pair(self,t,n):
  q=self.x;return self.r.register_scrm(t,base_dir=str(q/('registry-'+n)),db_path=str(q/(n+'.registry.db')),listen_port=port()),self.r.register_weling('sub'+n,endpoint=n,credential_ref='credential:'+n)
 def bind(self,t,n,a):
  s,w=self.pair(t,n);v=self.r.validate(instance_id=s['instance_id'],weling_id=w['weling_id'],tenant_id=t,validation_key='ok'+n);return self.r.bind(tenant_id=t,instance_id=s['instance_id'],weling_id=w['weling_id'],account_id=n,client_id=n,validation=v,actor_id=a)
 def shared_bindings(self, rows):
  w=self.r.register_weling('sync-shared',endpoint='shared',credential_ref='credential:shared')
  result=[]
  for suffix,client_id,user_id in rows:
   s=self.r.register_scrm('a',base_dir=str(self.x/('sync-'+suffix)),db_path=str(self.x/('sync-'+suffix+'.db')),listen_port=port())
   v=self.r.validate(instance_id=s['instance_id'],weling_id=w['weling_id'],tenant_id='a',validation_key='ok-sync-'+suffix)
   result.append(self.r.bind(tenant_id='a',instance_id=s['instance_id'],weling_id=w['weling_id'],account_id=suffix,client_id=client_id,validation=v,actor_id=self.a,weling_user_id=user_id))
  return w,result
 def test_AC01_binding(self):self.assertEqual('active',self.bind('a','a',self.a)['state'])
 def test_AC02_parallel(self):self.assertNotEqual(self.bind('a','a',self.a)['binding_id'],self.bind('b','b',self.b)['binding_id'])
 def test_AC03_port_conflict(self):
  p=port();q=self.x;self.r.register_scrm('a',base_dir=str(q/'conflict-a'),db_path=str(q/'conflict-a.db'),listen_port=p)
  with self.assertRaisesRegex(RegistryError,ErrorCode.INSTANCE_CONFLICT):self.r.register_scrm('b',base_dir=str(q/'conflict-b'),db_path=str(q/'conflict-b.db'),listen_port=p)
 def test_AC04_dir_conflict(self):
  q=self.x;self.r.register_scrm('a',base_dir=str(q/'same'),db_path=str(q/'same-a.db'),listen_port=port())
  with self.assertRaises(RegistryError):self.r.register_scrm('b',base_dir=str(q/'same'),db_path=str(q/'same-b.db'),listen_port=port())
 def test_AC04_nested_dir_conflict(self):
  q=self.x;self.r.register_scrm('a',base_dir=str(q/'parent'),db_path=str(q/'parent-a.db'),listen_port=port())
  with self.assertRaisesRegex(RegistryError,ErrorCode.INSTANCE_CONFLICT):self.r.register_scrm('b',base_dir=str(q/'parent'/'child'),db_path=str(q/'child-b.db'),listen_port=port())
 def test_AC04_db_path_must_stay_under_allowed_root(self):
  with self.assertRaisesRegex(RegistryError,ErrorCode.PATH_OUTSIDE_ALLOWED_ROOT):self.r.register_scrm('a',base_dir=str(self.x/'safe'),db_path=str(self.x.parent/'outside.sqlite'),listen_port=port())
 def test_AC05_db_probe(self):
  s,w=self.pair('a','a');self.d.execute("UPDATE scrm_instances SET db_path=? WHERE instance_id=?",(str(self.x/'instance_registry.py'),s['instance_id']));self.assertFalse(self.r.validate(instance_id=s['instance_id'],weling_id=w['weling_id'],tenant_id='a',validation_key='okdb').checks['db_isolated'])
 def test_AC06_weling_conflict(self):
  self.r.register_weling('suba',endpoint='x',credential_ref='x')
  with self.assertRaises(RegistryError):self.r.register_weling('suba',endpoint='y',credential_ref='y')
 def test_AC09_pause_resume_audit(self):
  b=self.bind('a','a',self.a);self.assertEqual('paused',self.r.pause(b['binding_id'],self.a)['state']);self.assertEqual('active',self.r.resume(b['binding_id'],self.a)['state']);self.assertEqual(3,len(self.r.list_audit(b['binding_id'],self.a)))
 def test_AC11_tenant_denied(self):
  b=self.bind('a','a',self.a)
  with self.assertRaises(RegistryError):self.r.get_binding_for_principal(b['binding_id'],self.b)
 def test_AC12_key_once(self):
  s,w=self.pair('a','a');v=self.r.validate(instance_id=s['instance_id'],weling_id=w['weling_id'],tenant_id='a',validation_key='oka');self.r.bind(tenant_id='a',instance_id=s['instance_id'],weling_id=w['weling_id'],account_id='a',client_id='a',validation=v)
  with self.assertRaises(RegistryError):self.r.bind(tenant_id='a',instance_id=s['instance_id'],weling_id=w['weling_id'],account_id='a',client_id='a',validation=v)
 def test_AC13_redaction(self):
  b=self.bind('a','a',self.a);self.r.mark_error(b['binding_id'],self.a,'credential secret token');self.assertNotIn('secret',' '.join(x['reason'] for x in self.r.list_audit(b['binding_id'],self.a)))
 def test_AC18_delete_binding_keeps_instances(self):
  b=self.bind('a','a',self.a)
  with self.d:self.d.execute('DELETE FROM audit_events WHERE binding_id=?',(b['binding_id'],));self.d.execute('DELETE FROM bindings WHERE binding_id=?',(b['binding_id'],))
  self.assertTrue(self.r.get_scrm(b['instance_id']) and self.r.get_weling(b['weling_id']))

 def test_delete_binding_purges_orphaned_registry_resources(self):
  b=self.bind('a','a',self.a)
  result=self.r.delete_binding(b['binding_id'],self.a,purge_resources=True)
  self.assertEqual(b['binding_id'],result['binding']['binding_id'])
  self.assertEqual(b['instance_id'],result['purged']['instance_id'])
  self.assertEqual(b['weling_id'],result['purged']['weling_id'])
  self.assertEqual('a',result['purged']['tenant_id'])
  self.assertIsNone(self.r.get_binding(b['binding_id']))
  self.assertIsNone(self.r.get_scrm(b['instance_id']))
  self.assertIsNone(self.r.get_weling(b['weling_id']))
  with self.d:
   self.assertEqual(0,self.d.execute("SELECT COUNT(*) FROM audit_events WHERE binding_id=?",(b['binding_id'],)).fetchone()[0])
   self.assertEqual(0,self.d.execute("SELECT COUNT(*) FROM instance_tasks WHERE binding_id=?",(b['binding_id'],)).fetchone()[0])

 def test_delete_binding_keeps_shared_weling_and_other_tenant_data(self):
  q=self.x; w=self.r.register_weling('shared-delete',endpoint='shared',credential_ref='credential:shared')
  rows=[]
  for suffix,client in (('one','1'),('two','2')):
   s=self.r.register_scrm('a',base_dir=str(q/('delete-'+suffix)),db_path=str(q/('delete-'+suffix+'.db')),listen_port=port())
   v=self.r.validate(instance_id=s['instance_id'],weling_id=w['weling_id'],tenant_id='a',validation_key='ok-delete-'+suffix)
   rows.append(self.r.bind(tenant_id='a',instance_id=s['instance_id'],weling_id=w['weling_id'],account_id='delete-'+suffix,client_id=client,validation=v,actor_id=self.a))
  result=self.r.delete_binding(rows[0]['binding_id'],self.a,purge_resources=True)
  self.assertEqual(rows[0]['instance_id'],result['purged']['instance_id'])
  self.assertIsNone(result['purged']['weling_id'])
  self.assertIsNotNone(self.r.get_weling(w['weling_id']))
  self.assertIsNotNone(self.r.get_binding(rows[1]['binding_id']))

 def test_delete_binding_requires_tenant_authorization(self):
  b=self.bind('a','a',self.a)
  with self.assertRaisesRegex(RegistryError,ErrorCode.FORBIDDEN):
   self.r.delete_binding(b['binding_id'],self.b,purge_resources=True)
 def test_AC22_no_identity(self):
  s,w=self.pair('a','a');self.r.identity_probe=None;self.assertFalse(self.r.validate(instance_id=s['instance_id'],weling_id=w['weling_id'],tenant_id='a',validation_key='okx').checks['identity'])
 def test_shared_weling_allows_distinct_clients_but_rejects_duplicate_pair(self):
  q=self.x; w=self.r.register_weling('shared',endpoint='shared',credential_ref='credential:shared')
  s1=self.r.register_scrm('a',base_dir=str(q/'shared-a'),db_path=str(q/'shared-a.db'),listen_port=port())
  s2=self.r.register_scrm('a',base_dir=str(q/'shared-b'),db_path=str(q/'shared-b.db'),listen_port=port())
  v1=self.r.validate(instance_id=s1['instance_id'],weling_id=w['weling_id'],tenant_id='a',validation_key='ok-shared-1')
  v2=self.r.validate(instance_id=s2['instance_id'],weling_id=w['weling_id'],tenant_id='a',validation_key='ok-shared-2')
  first=self.r.bind(tenant_id='a',instance_id=s1['instance_id'],weling_id=w['weling_id'],account_id='a1',client_id='1',validation=v1,actor_id=self.a)
  second=self.r.bind(tenant_id='a',instance_id=s2['instance_id'],weling_id=w['weling_id'],account_id='a2',client_id='2',validation=v2,actor_id=self.a)
  self.assertNotEqual(first['binding_id'],second['binding_id'])
  s3=self.r.register_scrm('a',base_dir=str(q/'shared-c'),db_path=str(q/'shared-c.db'),listen_port=port())
  v3=self.r.validate(instance_id=s3['instance_id'],weling_id=w['weling_id'],tenant_id='a',validation_key='ok-shared-3')
  with self.assertRaisesRegex(RegistryError,ErrorCode.BINDING_CONFLICT):
   self.r.bind(tenant_id='a',instance_id=s3['instance_id'],weling_id=w['weling_id'],account_id='a3',client_id='1',validation=v3,actor_id=self.a)

 def test_client_sync_swaps_two_stable_accounts_atomically(self):
  w,rows=self.shared_bindings([('first','1','user-a'),('second','2','user-b')])
  report=self.r.sync_client_ids(w['weling_id'],[
   {'user_id':'user-a','client_id':'2'},
   {'user_id':'user-b','client_id':'1'},
  ])
  self.assertEqual([],report['conflicts'])
  self.assertEqual({'2','1'},{item['client_id'] for item in report['updated']})
  self.assertEqual('2',self.r.get_binding(rows[0]['binding_id'])['client_id'])
  self.assertEqual('1',self.r.get_binding(rows[1]['binding_id'])['client_id'])

 def test_client_sync_adopts_unambiguous_legacy_identity(self):
  w,rows=self.shared_bindings([('legacy','7','')])
  report=self.r.sync_client_ids(w['weling_id'],[
   {'user_id':'stable-user','client_id':'7'},
  ])
  self.assertEqual('stable-user',self.r.get_binding(rows[0]['binding_id'])['weling_user_id'])
  self.assertEqual('stable-user',report['adopted'][0]['weling_user_id'])

 def test_client_sync_conflict_keeps_every_binding_unchanged(self):
  w,rows=self.shared_bindings([('known','1','user-a'),('legacy','2','')])
  before=[self.r.get_binding(row['binding_id']) for row in rows]
  report=self.r.sync_client_ids(w['weling_id'],[
   {'user_id':'user-a','client_id':'2'},
   {'user_id':'user-b','client_id':'3'},
  ])
  after=[self.r.get_binding(row['binding_id']) for row in rows]
  self.assertTrue(report['conflicts'])
  self.assertEqual([],report['updated'])
  self.assertEqual(
   [(row['client_id'],row['weling_user_id'],row['version']) for row in before],
   [(row['client_id'],row['weling_user_id'],row['version']) for row in after],
  )

 def test_client_sync_rejects_duplicate_live_client_without_partial_update(self):
  w,rows=self.shared_bindings([('first','1','user-a'),('second','2','user-b')])
  report=self.r.sync_client_ids(w['weling_id'],[
   {'user_id':'user-a','client_id':'3'},
   {'user_id':'user-b','client_id':'3'},
  ])
  self.assertTrue(report['conflicts'])
  self.assertEqual(['1','2'],[self.r.get_binding(row['binding_id'])['client_id'] for row in rows])

 def test_legacy_weling_unique_constraint_is_migrated(self):
  # Build a minimal legacy registry in a file, then let the constructor migrate it.
  fd,path=tempfile.mkstemp(suffix='.db'); import os; os.close(fd)
  try:
   db=sqlite3.connect(path)
   db.executescript("""
    CREATE TABLE tenants(tenant_id TEXT PRIMARY KEY,display_name TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'active',created_at INTEGER NOT NULL DEFAULT(unixepoch()));
    CREATE TABLE scrm_instances(instance_id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,base_dir TEXT NOT NULL UNIQUE,db_path TEXT NOT NULL UNIQUE,listen_host TEXT NOT NULL,listen_port INTEGER NOT NULL,status TEXT NOT NULL DEFAULT 'registered',created_at INTEGER NOT NULL DEFAULT(unixepoch()),UNIQUE(listen_host,listen_port));
    CREATE TABLE weling_instances(weling_id TEXT PRIMARY KEY,provider_subject TEXT NOT NULL UNIQUE,endpoint TEXT NOT NULL,credential_ref TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'registered',created_at INTEGER NOT NULL DEFAULT(unixepoch()));
    CREATE TABLE bindings(binding_id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,instance_id TEXT NOT NULL UNIQUE,weling_id TEXT NOT NULL UNIQUE,account_id TEXT NOT NULL,client_id TEXT NOT NULL,version INTEGER NOT NULL DEFAULT 1,state TEXT NOT NULL,validated_at INTEGER,created_at INTEGER NOT NULL DEFAULT(unixepoch()),updated_at INTEGER NOT NULL DEFAULT(unixepoch()));
    CREATE TABLE audit_events(event_id TEXT PRIMARY KEY,binding_id TEXT REFERENCES bindings(binding_id),actor_id TEXT,operation TEXT NOT NULL,result TEXT NOT NULL,reason TEXT NOT NULL,created_at INTEGER NOT NULL DEFAULT(unixepoch()));
    CREATE TABLE instance_tasks(task_id TEXT PRIMARY KEY,binding_id TEXT NOT NULL REFERENCES bindings(binding_id),kind TEXT NOT NULL,dedupe_key TEXT NOT NULL,state TEXT NOT NULL,created_at INTEGER NOT NULL DEFAULT(unixepoch()),UNIQUE(binding_id,dedupe_key));
    CREATE TABLE principals(principal_id TEXT PRIMARY KEY,tenant_id TEXT,role TEXT NOT NULL,created_at INTEGER NOT NULL DEFAULT(unixepoch()));
    CREATE TABLE validations(validation_id TEXT PRIMARY KEY,instance_id TEXT NOT NULL,weling_id TEXT NOT NULL,tenant_id TEXT NOT NULL,validation_key_hash TEXT NOT NULL UNIQUE,checks_json TEXT NOT NULL,passed INTEGER NOT NULL,consumed_at INTEGER,created_at INTEGER NOT NULL DEFAULT(unixepoch()));
   """)
   db.execute("INSERT INTO tenants(tenant_id,display_name) VALUES('t','T')")
   db.execute("INSERT INTO weling_instances VALUES('w','subject','http://x','cred','registered',unixepoch())")
   db.execute("INSERT INTO scrm_instances VALUES('i','t',?,?, '127.0.0.1', 34567,'registered',unixepoch())",(str(self.x/'legacy'),str(self.x/'legacy.db')))
   db.execute("INSERT INTO bindings(binding_id,tenant_id,instance_id,weling_id,account_id,client_id,state) VALUES('b','t','i','w','a','1','active')")
   db.execute("INSERT INTO audit_events(event_id,binding_id,operation,result,reason) VALUES('e','b','x','success','ok')")
   db.execute("INSERT INTO instance_tasks(task_id,binding_id,kind,dedupe_key,state) VALUES('task','b','send','once','pending')")
   db.commit(); db.close()
   db=sqlite3.connect(path)
   try:
    r=InstanceRegistry(lambda:db,allowed_root=self.x,identity_probe=P())
    self.assertEqual('b',r.get_binding('b')['binding_id'])
    cols=[row[1] for row in db.execute('PRAGMA table_info(bindings)')]
    self.assertIn('client_id',cols)
    unique_columns=[]
    for row in db.execute('PRAGMA index_list(bindings)').fetchall():
     if row[2]: unique_columns.append([x[2] for x in db.execute(f"PRAGMA index_info('{row[1]}')").fetchall()])
    self.assertIn(['weling_id','client_id'],unique_columns)
    self.assertNotIn(['weling_id'],unique_columns)
    self.assertEqual(1,db.execute("SELECT COUNT(*) FROM audit_events WHERE binding_id='b'").fetchone()[0])
    self.assertEqual(1,db.execute("SELECT COUNT(*) FROM instance_tasks WHERE binding_id='b'").fetchone()[0])
    self.assertEqual([],db.execute('PRAGMA foreign_key_check').fetchall())
   finally:
    db.close()
  finally:
   os.unlink(path)

 def test_stale_task_payload_foreign_key_is_repaired(self):
  fd,path=tempfile.mkstemp(suffix='.db'); import os; os.close(fd)
  try:
   db=sqlite3.connect(path)
   db.executescript("""
    CREATE TABLE bindings(binding_id TEXT PRIMARY KEY);
    CREATE TABLE instance_tasks_legacy(task_id TEXT PRIMARY KEY,binding_id TEXT NOT NULL);
    CREATE TABLE instance_tasks(task_id TEXT PRIMARY KEY,binding_id TEXT NOT NULL);
    CREATE TABLE binding_task_payloads(task_id TEXT PRIMARY KEY REFERENCES instance_tasks_legacy(task_id),payload_json TEXT NOT NULL);
   """)
   db.execute("INSERT INTO instance_tasks VALUES('task','binding')")
   db.execute("INSERT INTO binding_task_payloads VALUES('task','{}')")
   db.commit(); db.close()
   db=sqlite3.connect(path)
   try:
    InstanceRegistry(lambda:db,allowed_root=self.x,identity_probe=P())
    self.assertEqual('instance_tasks',db.execute('pragma foreign_key_list(binding_task_payloads)').fetchone()[2])
    db.execute("DELETE FROM binding_task_payloads WHERE task_id='task'")
    self.assertEqual([],db.execute('pragma foreign_key_check').fetchall())
   finally:
    db.close()
  finally:
   os.unlink(path)
