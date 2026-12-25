"use strict"

// Workspace tools stay open underneath a detail or confirmation dialog. Updating
// service metrics must never replace a partially completed form or editor.
const Workspace=(()=>{
 const tools={
  artifacts:["制品库","Package","查看正式版本、构建信息与补发选项"],
  configs:["应用配置","SlidersHorizontal","管理通用、测试和正式配置"],
  source:["构建设置","Settings","管理仓库、分支与构建方式"],
  history:["发布记录","History","查看版本、执行结果和任务日志"]
 }
 const icons={issues:"FileText",pool:"Layers",product:"PanelsTopLeft",tech:"Workflow",dev:"CodeXml",test:"ShieldCheck",release:"Rocket"}
 let current=null,appId=null,tipTimer
 const shell=()=>$("#workspace-dialog")
 const path=()=>"#/"+ns+"/"+app().key+"/"
 const selected=()=>Boolean(shell()?.open)
 function toolIcon([key,[name,glyph,tip]]){
  return `<button type="button" class="plain ws-icon" data-act="tool" data-id="${key}" aria-label="${name}" aria-description="${tip}" aria-haspopup="dialog">
    ${ic(glyph)}<span class="ws-tooltip" aria-hidden="true"><b>${name}</b>${tip}</span>
   </button>`
 }
 const spans={"1m":60,"5m":300,"15m":900}
 const options={"1m":"近 1 分钟","5m":"近 5 分钟","15m":"近 15 分钟"}
 let period="5m"
 const number=(value,n=1)=>!Number.isFinite(value)?"—":value>0&&value<10**-n?"<"+10**-n:String(Number(value.toFixed(n)))
 const speed=ms=>ms>=1000?[number(ms/1000,2),"s"]:[number(ms,ms<1?2:1),"ms"]
 const elapsed=ms=>!Number.isFinite(ms)?"—":esc(speed(ms).join(" "))
 const metric=(label,value,unit="")=>`<span><small>${label}</small><strong>${esc(value)}${value==="—"||!unit?"":`<small>${unit}</small>`}</strong></span>`
 const mean=sample=>sample?.count>0&&Number.isFinite(sample.totalMs)?sample.totalMs/sample.count:null
 function summary(list){
  const rows=list.map(i=>{
   const s=i.stats||{}
   const point=s.windows?.[period]
   if(point)return point
   if(period==="1m"&&Number.isFinite(s.rps))return {count:s.rps*60,source:"legacy",p95:s.p95}
   return null
  })
  const valid=rows.filter(x=>Number.isFinite(x?.count))
  const full=list.length>0&&valid.length===list.length
  const total=full?valid.reduce((n,r)=>n+r.count,0):null
  const used=valid.filter(r=>r.count>0)
  const agg=(k,fn)=>total>0&&used.every(x=>Number.isFinite(x[k]))?fn(used.map(x=>x[k])):null
  return {rows,full,total,available:valid.length,estimate:valid.some(x=>x.source!=="window"),
   average:agg("totalMs",xs=>xs.reduce((a,b)=>a+b,0)/total),max:agg("maxMs",xs=>Math.max(...xs)),min:agg("minMs",xs=>Math.min(...xs)),
   qps:full?total/spans[period]:null,shares:rows.map(r=>total>0?r.count*100/total:null)}
 }
 function snapshot(env){
  const list=instances(aid,env),stat=summary(list)
  const measured=list.map(i=>i.observed).filter(Boolean)
  const versions=new Set(measured)
  const version=!list.length?"未部署":!measured.length?"待探测":versions.size>1?"多个版本":measured[0]+(measured.length<list.length?" · 部分":"")
  const subtitle=options[period]+"。平均响应按请求数加权，QPS 为环境每秒请求总数。点击管理服务器、查看实例流量。"
  return `<button type="button" class="ws-env ws-${env}" data-act="runtime" data-id="${env}" aria-label="查看${envName[env]}实例" aria-haspopup="dialog"
    title="${subtitle}">
   <span class="ws-env-head"><span class="ws-badge">${ic(env==="test"?"CodeXml":"Globe")}${envName[env]}</span>
    <strong>${esc(version)}</strong><span><span class="ws-period">${options[period]} · </span>${list.length} 台实例 ${ic("ChevronRight")}</span></span>
   <span class="ws-metrics">${metric("平均响应",...speed(stat.average))}${metric("QPS",number(stat.qps,2))}${metric("最慢请求",...speed(stat.max))}${metric("最快请求",...speed(stat.min))}</span>
  </button>`
 }
 function pageHeader(){
  const a=app()
  return `<div class="ws-overview">
   <div class="ws-identity">${tile("Box","appicon")}<div><h1 title="${esc(a.name)}">${esc(a.name)}</h1>
    <div class="ws-meta"><span title="${esc(a.key)}">${esc(a.key)}</span>${ic("GitBranch")}<span title="${esc(a.src.branch)}">${esc(a.src.branch)}</span>${ic(a.src.kind==="image"?"Container":"Package")}<span>${a.src.kind==="image"?"Docker":a.src.kind.toUpperCase()}</span>${ic("Network")}${esc(a.port)}</div>
    <div class="ws-actions" role="group" aria-label="应用工具">${Object.entries(tools).map(toolIcon).join("")}</div>
   </div></div>
   <div class="ws-environments">${snapshot("test")}${snapshot("prod")}</div>
  </div>
  <nav class="ws-stages" aria-label="研发流程">${Object.entries(tabs).map(([key,name])=>
   `<button type="button" class="plain ws-stage" data-act="tab" data-id="${key}" ${key===tab?'aria-current="step"':""}>${ic(icons[key])}${name}</button>`).join(ic("ChevronRight"))}</nav>`
 }
 const assigned=env=>app().servers?.[env]||instances(aid,env).map(i=>i.host)
 const vendor=h=>providers[h.provider||S.accounts?.find(a=>a.id===h.account)?.provider]||"手动接入"
 const capacity=(h,k)=>{
  const v=k==="cpu"?h.cloudCores||h.stats.cores:h.cloudRamGB||h.stats.ramGB
  return Number.isFinite(v)&&v>0?number(v,1)+(k==="cpu"?" 核":" GB"):"—"
 }
 const publicIp=h=>h.publicAddress||"—"
 function block(h){
  if(!h||h.ns!==ns)return "服务器不可用"
  if(h.missing)return "云端缺失"
  if(h.env==="pending")return "待接入"
  if(h.account&&h.cloudAddress!==h.address)return "地址变更"
  if(h.cloudState&&h.cloudState.toLowerCase()!=="running")return "已停机"
  return h.deployError||""
 }
 function targetsFor(e){
  return assigned(e).map(host).filter(h=>!block(h))
 }
 const percentage=n=>n==null?"—":number(n,1)+"%"
 const qps=r=>r?number(r.count/spans[period],2):"—"
 const metricColumns=["流量占比","QPS","平均响应","最慢请求","最快请求","慢请求"]
 const labelled=(name,value)=>`<span data-label="${name}">${value}</span>`
 function requestCells(sample,pct){
  const bar=`<span class="rt-share"><strong>${esc(percentage(pct))}</strong>${pct==null?"":`<span><i style="width:${pct}%"></i></span>`}</span>`
  const slow=sample?.slow?tag(number(sample.slow,0)+" 次","amber"):esc(sample?.slow??"—")
  return [bar,esc(qps(sample)),elapsed(mean(sample)),elapsed(sample?.maxMs),elapsed(sample?.minMs),slow]
   .map((value,n)=>labelled(metricColumns[n],value))
 }
 function servers(env,list){
  const hosts=assigned(env).map(host).filter(Boolean)
  const stat=summary(list)
  // Traffic samples and shares follow instance order, independent of the inventory order.
  const byHost=new Map(list.map((inst,n)=>[inst.host,{inst,sample:stat.rows[n],share:stat.shares[n]}]))
  const columns=["服务器","外网 IP","CPU / 内存",...(list.length?metricColumns:[]),"状态"]
  const rows=hosts.map(h=>{
   const {inst,sample,share}=byHost.get(h.id)||{}
   const warning=block(h)
   const sub=esc(vendor(h))+(inst?" · 版本 "+esc(inst.observed||"—"):"")
   const identity=`<div class="cell">${tile("Server")}<div><strong>${esc(h.name)}</strong><small>${sub}</small></div></div>`
   const state=warning?tag(warning,"amber"):inst?status(inst.health):tag("待部署")
   const manage=inst?"":button("moveServer",env==="test"?"移至正式":"移至测试","","link",h.id)+button("unbind","移出","","link",h.id)
   return row("host",h.id,identity,labelled(columns[1],esc(publicIp(h))),
    labelled(columns[2],esc(capacity(h,"cpu")+" / "+capacity(h,"memory"))),
    ...(list.length?requestCells(sample,share):[]),
    `<div class="row rt-state">${state}${manage}${ic("ChevronRight")}</div>`)
  }).join("")
  const add=button("bind","添加服务器","Plus","primary",env)
  const info=!list.length?"":!stat.full?`${stat.available} / ${list.length} 台实例已上报`:
    stat.total===0?"此时段没有请求":`${stat.estimate?"约 ":""}${Math.round(stat.total).toLocaleString("zh-CN")} 次请求　·　${esc(number(stat.qps,2))} QPS`
  const notes=[]
  if(list.length)notes.push("流量占比按时段内请求数计算，耗时 ≥ 1 秒计为慢请求。点击服务器查看资源和慢请求详情。")
  if(list.length&&!stat.full)notes.push("所有实例上报后才计算占比。")
  if(stat.available<list.length||stat.rows.some(r=>r?.count>0&&r.maxMs==null))
   notes.push("缺少指标时显示横线。请按「AI 接入规范」提供 /metrics，累计计数器需要采满所选时段。")
  return `<section class="panel rt-servers">
   <div class="headd between"><h2>应用服务器 <small>${hosts.length} 台</small></h2>
    ${info?`<small class="rt-total">${info}</small>`:""}${list.length?segment(options,period,"metricPeriod"):""}${add}</div>
   ${rows?table(columns.join("|"),rows):
      `<div class="rt-empty">${tile("Server")}<h3>还没有添加${envName[env]}服务器</h3><p>从当前空间的服务器列表中选择。添加后不会立即部署。</p></div>`}
   ${notes.length?`<div class="minor">${notes.join(" ")}</div>`:""}
   </section>`
 }
 function chooseServers(env){
  const used=new Set([...assigned("prod"),...assigned("test")])
  const candidates=scoped("hosts").filter(h=>!used.has(h.id))
   .sort((a,b)=>Number(!!block(a))-Number(!!block(b)))
  const rows=candidates.map(h=>{
   const note=block(h)
   return `<label class="rt-choice">
    <input type="checkbox" name="hosts" value="${esc(h.id)}" ${note?"disabled":""}>
    <span><b>${esc(h.name)}</b><small>${esc(vendor(h))} · 外网 IP ${esc(publicIp(h))}</small></span>
    <span>${capacity(h,"cpu")}　${capacity(h,"memory")}<small>${note?tag(note,"amber"):""}</small></span></label>`
  }).join("")
  overlay={action:"addAppServers",env}
  dialog("添加服务器",`<div class="between"><b>${esc(app().name)}</b>${envTag(env)}</div>
  ${rows?`<input id="rt-search" type="search" aria-label="搜索服务器" placeholder="搜索名称、供应商或外网 IP">
  <div class="rt-choices">${rows}<p hidden id="rt-none">没有匹配的服务器</p></div>
  <div class="rt-hint">可多选。添加后用于本应用的${envName[env]}，不会自动部署。</div>`:
  `<div class="rt-empty">${tile("Server")}<h3>${scoped("hosts").length?"当前空间的服务器均已加入本应用":"当前空间还没有服务器"}</h3>
   <p>已有服务器可在原环境中移动。也可到「服务器」接入新机器。</p>${button("manageInventory","前往服务器","ArrowRight","sm")}</div>`}`,rows?"确认添加":"")
  if(rows){
   const submit=$("#dialog [type=submit]"),search=$("#rt-search")
   submit.disabled=true
   search.addEventListener("input",()=>{
    const q=search.value.trim().toLowerCase()
    let matches=0
    for(const label of modal.querySelectorAll(".rt-choice")){
     label.hidden=!label.textContent.toLowerCase().includes(q)
     if(!label.hidden)matches++
    }
    $("#rt-none").hidden=!!matches
   })
   $(".rt-choices").addEventListener("change",()=>{
    const count=modal.querySelectorAll("[name=hosts]:checked").length
    submit.disabled=!count
    submit.textContent=count?"确认添加（"+count+"）":"确认添加"
   })
   search.focus()
  }
 }
 function removeServer(id){
  overlay={action:"removeAppServers",env:configEnv}
  dialog("移出服务器",`<div class="between">${hostCell(host(id))}${envTag(configEnv)}</div>
    <input type="hidden" name="hosts" value="${esc(id)}">
    <p>仅从「${esc(app().name)}」的${envName[configEnv]}移出，空间中的服务器及其他应用不受影响。</p>`,"确认移出")
 }
 function setPeriod(p){
  if(Object.hasOwn(spans,p)){period=p;render()}
 }
 function branchPanel(inDialog=false){
  const a=app(),ids=assigned("test"),job=appJobs("test").find(j=>j.branchTest)
  const busy=S.jobs.some(j=>j.status==="running")
  const unavailable=ids.map(host).filter(block)
  const reason=a.testReserved?"研发批次正在使用测试环境，已暂停分支部署。":
   busy?job?.status==="running"?"正在部署，请在任务中查看进度。":"已有任务执行中，请等待完成。":
   !ids.length?"请先添加测试服务器。":
   unavailable.length?unavailable.map(h=>h?h.name+"（"+block(h)+"）":"服务器不可用").join("、")+"。请在「服务器」检查状态，或移出不可用的机器。":""
  const latest=job?`<div class="rt-last row">最近部署　${esc(job.version)} ${status(job.status)}
    <small>${time(job.time)}</small>${button("job","查看任务","History","link",job.id)}</div>`:""
  const manage=inDialog?"":button("runtime","管理测试服务器","Server","link","test")
  const message=reason||"拉取最新提交，构建一次并依次部署到全部测试服务器。仅用于测试。"
  return `<section class="panel rt-branch" data-key="branch-test">
    <div><div class="row rt-source"><h2>无需求部署</h2>
     <span>${ic("GitBranch")} ${esc(a.src.branch)}</span><span>${esc(kinds[a.src.kind])}</span>
     <span>${ids.length} 台测试服务器</span></div>
     <p class="${reason&&!busy?"rt-warn":""}">${esc(message)}</p>${latest}</div>
    <div class="rt-branch-actions">
     <button type="button" class="primary" data-act="branchTest" ${reason?"disabled":""}>${ic("Rocket")}${job?.status==="running"?"正在部署":"一键部署到测试"}</button>
     ${manage}</div></section>`
 }
 function runtime(){
  const env=configEnv,list=instances(aid,env)
  return servers(env,list)+(env==="test"?branchPanel(true):"")
 }
 function machine(id){
  if(!selected()||current!=="runtime")return ""
  const list=instances(aid,configEnv),n=list.findIndex(i=>i.host===id)
  if(n<0)return hint("该应用尚未部署到这台服务器，部署后可查看请求指标。")
  const stat=summary(list),r=stat.rows[n],inst=list[n]
  const brief=`<div class="between"><h3>${esc(app().name)}</h3><small>${options[period]} · ${esc(inst.observed||"待探测")}</small></div>`
  const item=(k,v)=>`<div><small>${k}</small><b>${v}</b></div>`
  const entries=r?.top?.map(t=>`<div class="between rt-req"><span>${tag(t.method,"blue")} ${esc(t.op)}</span><b>${elapsed(t.ms)}</b></div>`).join("")
  return `<section class="rt-detail" data-key="detail-${id}">${brief}
    <div class="rt-numbers">${item("流量占比",esc(percentage(stat.shares[n])))}${item("QPS",esc(qps(r)))}${item("平均响应",elapsed(mean(r)))}
    ${item("最慢请求",elapsed(r?.maxMs))}${item("最快请求",elapsed(r?.minMs))}${item("响应 P95",elapsed(r?.p95))}</div>
    <div class="between"><h3>慢请求 <small>≥ 1 秒</small></h3>${r?.slow==null?tag("未上报"):tag(number(r.slow,0)+" 次",r.slow?"amber":"green")}</div>
    ${entries?`<p>按接口最慢响应排序 · 最多 5 项</p>${entries}`:`<p>${r?.slow===0?"该时段没有慢请求":"暂无接口耗时明细，请按接入规范上报慢请求指标。"}</p>`}
    <p>最近探测　${ago(inst.checked)}</p></section>`
 }
 function toolBody(){
  if(current==="runtime")return runtime()
  if(current==="history")return `<div class="ws-switch">${sceneSwitch()}</div>`+jobsPage(true)
  return ({artifacts:artifactPage,configs:configPage,source:sourcePage})[current]()
 }
 function syncTool(force=false){
  if(!current||!selected())return
  const area=$("#ws-body")
  if(current==="source"&&!force&&area.querySelector("#source"))return
  const content=toolBody()
  if(force)area.innerHTML=content
  else updateHTML(area,content,true)
  if($("#cfgSearch"))filterConfig()
  if($("#source"))setupKeys($("#source"))
 }
 function tool(key,env){
  if(!app()||(!Object.hasOwn(tools,key)&&key!=="runtime"))return
  current=key;appId=aid;showCommon=false
  configEnv=env||(tab==="release"?"prod":"test")
  const [name,glyph]=tools[key]||[envName[configEnv],configEnv==="test"?"CodeXml":"Globe"]
  const dialog=shell()
  dialog.dataset.tool=key
  dialog.innerHTML=`<div class="dialoghead between"><div class="row">${ic(glyph)}<h2 id="ws-title">${name}</h2><small>${esc(app().name)}</small></div>
   ${iconBtn("closeTool","X","关闭工具")}</div>
   <div id="ws-body"></div><div id="ws-notice" role="status"></div>`
  if(!dialog.open)dialog.showModal()
  dialog.scrollTop=0
  syncTool(true)
  if(key==="configs")preparePrompts()
 }
 function dismiss(){
  const dialog=shell()
  if(dialog?.open)dialog.close()
  dialog?.replaceChildren()
  current=null;appId=null;showCommon=false
 }
 function notify(msg){
  const output=$("#ws-notice")
  if(!output)return
  output.textContent=msg
  clearTimeout(tipTimer)
  tipTimer=setTimeout(()=>output.textContent="",3100)
 }
 function mount(openTool,keepEdits){
  if(typeof history==="undefined")return
  if(selected()&&(page!=="app"||appId!==aid))dismiss()
  if(page==="app"){
   const target=path()+tab
   if(location.hash!==target&&!(tab==="issues"&&location.hash.startsWith(target+"/")))history.replaceState(null,"",target)
   if(openTool)tool(openTool,configEnv)
   else if(selected())syncTool(!keepEdits&&current!=="source")
  }else if(page==="team"&&ns){
   const target="#/"+ns+"/team"
   if(location.hash!==target)history.replaceState(null,"",target)
  }else if(/^#\/[^/]+\/(?:team|[^/]+\/(?:issues|pool|product|tech|dev|test|release)(?:\/\d+)?)$/.test(location.hash)){
   history.replaceState(null,"",location.pathname+location.search)
  }
 }
 return {pageHeader,branchPanel,tool,mount,dismiss,selected,syncTool,notify,block,targetsFor,chooseServers,removeServer,setPeriod,machine}
})()
