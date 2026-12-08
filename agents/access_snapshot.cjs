'use strict';
/* Read-only: run with docker exec -i LibreChat node < access_snapshot.cjs.
 * No credentials leave this process. Existing app dependencies only. */
function policyFilter(env) {
  const filter=env.LDAP_SEARCH_FILTER;
  if (typeof filter!=='string' || filter.split('{{username}}').length!==2 || !filter.includes('sAMAccountName={{username}}')) throw Error('unsupported login policy');
  return filter.replace('{{username}}','*');
}
function scalar(value) {
  if (Array.isArray(value)) {if(value.length!==1) throw Error('ambiguous LDAP attribute'); return String(value[0]);}
  return value == null ? '' : String(value);
}
function normal(entry) {
  const out={}; for(const [k,v] of Object.entries(entry)) out[k.toLowerCase()]=v; return out;
}
function merge(mongo, ldap, env, now=Date.now()) {
  const map=new Map();
  for (const raw of ldap) {
    const obj=normal(raw);
    const id=scalar(obj[(env.LDAP_ID||'').toLowerCase()] || obj.uid || obj.samaccountname || obj.mail);
    if (!id || map.has(id)) throw Error('missing or duplicate LDAP identity');
    const email=scalar(obj[(env.LDAP_EMAIL||'').toLowerCase()]||obj.mail).toLowerCase();
    const uac=scalar(obj.useraccountcontrol);
    if (!/^\d+$/.test(uac)) throw Error('missing AD account state');
    const expires=scalar(obj.accountexpires);
    let expired=false;
    if (expires && expires!=='0' && expires!=='9223372036854775807') {
      if(!/^\d+$/.test(expires)) throw Error('bad account expiry');
      expired=BigInt(expires)<=BigInt(Math.floor(now))*10000n+116444736000000000n;
    }
    map.set(id,{email,enabled:(Number(uac)&2)===0&&!expired});
  }
  return mongo.map(u=>{
    const email=scalar(u.email).toLowerCase();
    const found=map.get(scalar(u.ldapId));
    const banned=u.banned===true || u.disabled===true || u.active===false || (u.banExpires && new Date(u.banExpires).getTime()>now);
    return {email,id:String(u._id),eligible:!!(u.provider==='ldap' && found && found.enabled && found.email===email && !banned)};
  });
}
async function snapshot() {
  require('dotenv').config({path:'/app/.env',quiet:true});
  const env=process.env, fs=require('fs'), ldapjs=require('ldapjs'), mongoose=require('mongoose');
  const filter=policyFilter(env);
  for(const key of ['LDAP_URL','LDAP_BIND_DN','LDAP_BIND_CREDENTIALS','LDAP_USER_SEARCH_BASE','MONGO_URI']) if(!env[key]) throw Error('missing configuration');
  const tls={rejectUnauthorized:/^(true|1)$/i.test(env.LDAP_TLS_REJECT_UNAUTHORIZED||'')};
  if(env.LDAP_CA_CERT_PATH) tls.ca=[fs.readFileSync(env.LDAP_CA_CERT_PATH)];
  const client=ldapjs.createClient({url:env.LDAP_URL,tlsOptions:tls,timeout:12000,connectTimeout:12000,reconnect:false});
  const connection=mongoose.createConnection(env.MONGO_URI,{serverSelectionTimeoutMS:10000});
  // Client errors must fail the whole snapshot, never publish a partial list.
  let clientFailure=null;
  client.on('error',()=>{clientFailure=Error('LDAP transport failed');});
  try {
    await connection.asPromise();
    if(/^(true|1)$/i.test(env.LDAP_STARTTLS||'')) await new Promise((resolve,reject)=>client.starttls(tls,[],e=>e?reject(e):resolve()));
    await new Promise((resolve,reject)=>client.bind(env.LDAP_BIND_DN,env.LDAP_BIND_CREDENTIALS,e=>e?reject(e):resolve()));
    const entries=await new Promise((resolve,reject)=>client.search(env.LDAP_USER_SEARCH_BASE,{scope:'sub',filter,paged:{pageSize:500,pagePause:false},attributes:[...new Set(['uid','sAMAccountName','mail','userAccountControl','accountExpires',env.LDAP_ID,env.LDAP_EMAIL].filter(Boolean))]},(err,res)=>{
      if(err)return reject(err); const rows=[];
      res.on('searchEntry',entry=>rows.push(entry.object));
      res.on('error',reject);
      res.on('end',result=>Number(result.status)===0?resolve(rows):reject(Error('incomplete LDAP search')));
    }));
    if(clientFailure) throw clientFailure;
    const mongo=await connection.db.collection('users').find({},{projection:{_id:1,email:1,ldapId:1,provider:1,banned:1,disabled:1,active:1,banExpires:1}}).toArray();
    const users=merge(mongo,entries,env);
    return {version:1,complete:true,generated_at:Math.floor(Date.now()/1000),users};
  } finally {
    client.destroy(); await connection.close();
  }
}
if (require.main===module || !process.argv[1]) {
  snapshot().then(value=>process.stdout.write(JSON.stringify(value)+'\n')).catch(()=>{process.stderr.write('access snapshot failed (details suppressed)\n');process.exitCode=1;});
}
module.exports={policyFilter,merge,snapshot};
