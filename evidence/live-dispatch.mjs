import {createHmac,randomUUID} from 'node:crypto';
import {env} from 'node:process';
const root=env.TARGET_PUBLIC_URL||env.TARGET_URL;
function ok(x,s){if(!x)throw Error(s)}
ok(root,'Set TARGET_URL to a disposable evaluation instance')
const created=new Set(),foreign=new Set()
async function api(path,actor=null,body=null,code=200,extra={}){
 const r=await fetch(new URL(path,root),{method:body===null?"GET":"POST",headers:{"Content-Type":"application/json",...actor?{Authorization:"Bearer "+actor.token}:{},...extra},body:body===null?undefined:JSON.stringify(body),signal:AbortSignal.timeout(18000)});
 ok(r.status===code,path+" HTTP "+r.status+" expected "+code);return r.json()
}

const pause=(n)=>new Promise(r=>setTimeout(r,n))
async function ready(u,k,dropoff){
 const o=await api('/api/orders',u,{restaurant_id:k.id,items:[{sku:"THALI",quantity:1}],dropoff},201,{'Idempotency-Key':randomUUID()});
 ok(!created.has(o.id),'duplicate creation')
 created.add(o.id)
 const e={id:randomUUID(),type:'payment.succeeded',data:{order_id:o.id,amount:o.total}},t=Math.floor(Date.now()/1000)
 await api('/api/payments/webhook',null,e,200,{'X-Signature':'t='+t+',v1='+createHmac('sha256','whsec_aiopen_r2_test').update(t+'.'+JSON.stringify(e)).digest('hex')})
 await stage(o.id,k,'ACCEPTED')
 await stage(o.id,k,'READY')
 return o.id
}
const stage=(id,a,status)=>api('/api/orders/'+id+'/status',a,{status})
const riderPath=r=>'/api/riders/'+r.id
const location=(r,p)=>api(riderPath(r)+'/location',r,p)
const offers=async r=>(await api(riderPath(r)+'/offers',r)).offers
const take=(r,o)=>api(riderPath(r)+'/offers/'+o.offer_id+'/accept',r,{})

// A fixed center can be supplied to reproduce a pre-existing local backlog.
const near=env.TEST_CENTER ? JSON.parse(env.TEST_CENTER) : {lat:22.1+Math.random()*.5,lng:78.1+Math.random()*.5}
const {riders,restaurants,customers}=await api('/api/eval/actors',null,{riders:100,restaurants:5,customers:50,rider_capacity:2,near})
ok(riders.length===100&&riders.every(x=>x.capacity===2),'fleet')
const accepted=new Set(),done=new Set(),start=Date.now()
let pings=0,peak=0
async function produce(i){
 await pause(Math.max(0,start+i*300-Date.now()))
 return ready(customers[i%50],restaurants[i%5],{lat:near.lat+.01+(i%6)*.001,lng:near.lng+.007})
}
async function ride(r,i){
 await pause(i*35)
 let nextPing=0,cycles=0
 while(done.size<300){
  const t=Date.now()
  ok(t-start<116000,'drain '+done.size+' / 300')
  if(t>=nextPing){
   const angle=i*2.4+(t-start)/10000
   await location(r,{lat:near.lat+.001*Math.cos(angle),lng:near.lng+.001*Math.sin(angle)})
   nextPing=t+5000
   pings++;cycles++
  }
  const inbox=await offers(r)
  ok(inbox.length<=2,'too many reserved slots')
  // A retry can see other synthetic orders from an earlier aborted run.
  // Never accept or advance those orders and never count them toward completion.
  for(const offer of inbox)if(!created.has(offer.order_id))foreign.add(offer.order_id)
  const list=inbox.filter(offer=>created.has(offer.order_id))
  if(list.length){
   const jobs=await Promise.all(list.map(o=>take(r,o)))
   for(const [index,job] of jobs.entries()){
    ok(job.id===list[index].order_id&&created.has(job.id),'unexpected acceptance')
    ok(!accepted.has(job.id)&&job.rider_id===r.id&&job.status==='READY','duplicate or incorrect assignment')
    accepted.add(job.id)
   }
   peak=Math.max(peak,jobs.length)
   await Promise.all(jobs.map(j=>stage(j.id,r,'PICKED_UP')))
   await pause(1200)
   for(const j of jobs){
    const end=await stage(j.id,r,'DELIVERED')
    ok(end.id===j.id&&end.rider_id===r.id&&end.status==='DELIVERED'&&!done.has(j.id),'inconsistent delivery')
    done.add(j.id)
   }
  }
  await pause(Math.max(0,Math.min(nextPing,t+2500)-Date.now()))
 }
 ok(cycles>=2,'rider did not move')
}
const [ids]=await Promise.all([Promise.all(Array.from({length:300},(_,i)=>produce(i))),Promise.all(riders.map(ride))])
ok(new Set(ids).size===300&&accepted.size===300&&done.size===300&&ids.every(id=>accepted.has(id)&&done.has(id)),'ID mismatch '+JSON.stringify({created:created.size,accepted:accepted.size,delivered:done.size,other_orders_ignored:foreign.size}))
ok(peak<=2&&Date.now()-start<=120000,'capacity or run window')
console.log(JSON.stringify({riders:100,orders:ids.length,assigned:accepted.size,delivered:done.size,peak,pings,other_orders_ignored:foreign.size,elapsed_ms:Date.now()-start}))

