"use strict"
const Flow=(()=>{
 const roles={
  product:["产品经理","FileText","梳理用户场景，明确边界和验收条件"],
  ui:["UI 设计师","PanelsTopLeft","设计视觉层级、组件和界面状态"],
  ux:["UX 设计师","Workflow","精简操作路径，处理异常与无障碍体验"],
  architect:["架构师","Layers","设计数据和接口，审查代码与发布风险"],
  developer:["研发工程师","CodeXml","实现确认的方案，按反馈修改代码"],
  qa:["测试工程师","ShieldCheck","编写自动化用例，检查回归风险和发布条件"]
 }
 const engines={codex:"Codex CLI",claude:"Claude Code",antigravity:"Antigravity CLI",demo:"演示引擎"}
 const names={planning:"生成方案中",review:"待确认方案",coding:"开发中",deploying:"自动测试与部署中",testing:"待人工验收",accepted:"已验收",published:"已发布",cancelled:"已取消",failed:"需要处理"}
 const step=s=>({planning:"product",review:"product",coding:"dev",deploying:"test",testing:"test",accepted:"release"})[s]||"dev"
 const active=s=>["planning","coding","deploying"].includes(s)
 const mark=(s)=>tag(names[s],s==="failed"?"red":active(s)?"blue":["accepted","published"].includes(s)?"green":"amber")
 const btn=(act,text,icon="",css="",id="",off=false)=>`<button type="button" data-flow="${act}" data-value="${esc(id)}" class="${css}" ${off?"disabled":""}>${icon?ic(icon):""}${esc(text)}</button>`
 const go=(k,label,css="primary")=>btn("go",label,"ArrowRight",css,k)
 const tip=(title,desc,act="",cls="")=>`<section class="panel fl-banner ${cls}"><div><h2>${title}</h2><p>${esc(desc)}</p></div>${act}</section>`
 const head=(label,act="")=>`<div class="fl-head between"><h2>${label}</h2><div class="group">${act}</div></div>`
 const participant=r=>roles[r][0]
 const engineName=id=>engines[id]||"引擎不可用"
 const memberIcon=r=>`<span class="fl-icon fl-${r}">${ic(roles[r][1])}</span>`
 let el,key,data,seq=0,clock,busy=false,returnApp=null,archive="",docVersion=0
 const notes=new Map()
 function goto(k){
  if(k==="team"){returnApp=aid;page="team"}
  else if(k==="hosts"){page="hosts"}
  else{page="app";tab=k;configEnv=k==="release"?"prod":"test"}
  render()
 }
 async function api(action,params={}){
  const res=await fetch("/api/workflow",{method:"POST",headers:{"Content-Type":"application/json","X-Cloudship":"console"},
   body:JSON.stringify({action,ns,app:aid,...params})}).catch(()=>{throw Error("连接中断，请检查网络后重试")})
  if(res.status===401){load(true).catch(()=>{});throw Error("请重新登录")}
  const out=await res.json().catch(()=>{throw Error("研发服务暂时不可用，请稍后重试")})
  if(!res.ok)throw Object.assign(Error(out.error||"请稍后重试"),{status:res.status})
  return out
 }
 function mount(){
  const target=$("#flow-page"),next=[ns,page,aid,tab].join("/")
  if(el===target&&key===next)return
  if(!key?.startsWith([ns,"app",aid,""].join("/"))||page!=="app"||!["product","tech","dev","test"].includes(tab))archive=""
  clearTimeout(clock);seq++;el=target;key=next;data=null;docVersion=0
  if(!el)return
  el.innerHTML=empty(page==="team"?"正在检测云端引擎…":"正在读取研发进度…")
  refresh()
 }
 async function refresh(){
  clearTimeout(clock)
  if(!el?.isConnected||busy)return
  const ticket=++seq
  try{
   const out=await api(page==="team"?"team":archive?"history":"view",archive?{run:archive}:{})
   if(ticket!==seq||!el?.isConnected)return
   data=out
   draw()
  }catch(e){
   if(ticket!==seq||!el?.isConnected)return
   if(data)toast(e.message)
   else el.innerHTML=tip("读取失败",e.message,btn("reload","重试","RefreshCw"))
   if(data&&active(data.active?.status))clock=setTimeout(refresh,6000)
  }
 }
 function draw(){
  clearTimeout(clock)
  if(!data||!el?.isConnected)return
  const r=data.archive||data.active
  const html=page==="team"?team():tab==="pool"?poolPage():r?work(r):emptyStage()
  updateHTML(el,html)
  const select=$("#fl-version")
  if(select)select.value=String(docVersion||r.docs.at(-1).version)
  if(!archive&&active(r?.status))clock=setTimeout(refresh,2400)
 }
 async function pool(ids){
  const appId=aid
  await api("pool",{ids})
  if(aid===appId&&tab==="issues"&&page==="app")goto("pool")
 }
 function current(){return data.archive||data.active}
 function error(text){
  const target=modal.open?modal.querySelector(".error"):$("#fl-error")
  if(target){target.textContent=text;target.scrollIntoView({block:"nearest"})}
  else toast(text)
 }
 async function act(action,params={}){
  if(busy)return
  const r=data.active,origin=key,sourceTab=tab
  const ticket=++seq
  let failure=""
  clearTimeout(clock);busy=true
  const buttons=[...document.querySelectorAll("[data-flow]:not(:disabled)")];buttons.forEach(b=>b.disabled=true)
  try{
   const extra=r?{run:r.id,revision:r.revision}:{}
   const out=await api(action,{...extra,...params})
   if(ticket!==seq||key!==origin)return
   data=out
   if(action==="comment"){
    notes.delete(r.id+sourceTab)
    const field=$("#fl-feedback")
    if(field)field.value=""
   }
   if(modal.open&&overlay?.type==="flow")close()
   docVersion=0
   if(action==="plan")goto("product")
   else if(action==="develop"||action==="retry")goto(step(out.active.status))
   else if(action==="cancel")goto("pool")
   else {
    if(action==="accept"){await load(true);toast("已验收，正式发布需要你手动确认")}
    if(action==="comment")toast(out.active.pending?"意见已记录，本轮部署成功后继续处理":"意见已提交，AI 将按反馈修订")
    if(action==="allMembers"||action==="member")toast("已保存 AI 研发成员")
   }
  }catch(e){
   if(key===origin){
    if(e.status===409){
     if(modal.open&&overlay?.type==="flow")close()
     toast(e.message);setTimeout(refresh,100)
    }else failure=e.message
   }
  }finally{
   busy=false;buttons.forEach(b=>b.disabled=false)
   if(key===origin&&data)draw()
   else if(el&&!data)refresh()
   if(failure)error(failure)
  }
 }
 function checks(){
  const missing=Object.keys(roles).filter(r=>!data.members.some(m=>m.role===r))
  if(missing.length)return "还缺 "+missing.length+" 个角色，先在「AI 研发成员」补齐团队。"
  const offline=data.members.find(m=>!data.engines[m.engine]||data.ready?.[m.engine]===false)
  return offline?engineName(offline.engine)+" 尚未就绪，请检查云端安装与账号授权。":""
 }
 const warnings=()=>'<div class="fl-error" id="fl-error" role="alert"></div>'
 function team(){
  const installed=Object.keys(data.engines),back=get("apps",returnApp)
  const cards=Object.entries(roles).map(([k,[title,,desc]])=>{
   const member=data.members.find(m=>m.role===k)
   const labels=Object.keys(data.assignments).filter(s=>data.assignments[s].includes(k)).map(t=>tabs[t]).join(" · ")
   const info=member?(member.name===title?"":esc(member.name)+" · ")+engineName(member.engine):"尚未创建"
   return `<article class="panel fl-member">
    <div class="row">${memberIcon(k)}<div><h2>${title}</h2><div class="meta">${info}</div></div></div>
    <p>${desc}</p><div class="between"><small>${labels}</small>
    ${btn("member",member?"编辑":"创建",member?"Pencil":"Plus","sm",k,!installed.length)}</div></article>`
  }).join("")
  const list=Object.entries(engines).filter(([k])=>S.demo?k==="demo":k!=="demo").map(([k,v])=>{
   const version=data.engines[k]
   return `<div class="fl-engine"><b>${v}</b> ${version?tag(data.ready[k]===false?"已安装 · 待授权":"已安装",data.ready[k]===false?"amber":"green"):tag("未安装")}<small>${esc(version||"不可选")}</small></div>`
  }).join("")
  const login=data.ready.codex===false?`<details class="fl-login"><summary>如何授权云端 Codex？</summary><p>请管理员在云端以研发账号执行下方命令，按提示完成登录，再点击「重新检测」。无需在这里填写密码或密钥。</p><code>runuser -u cloudship-ai -- /opt/cloudship-ai/bin/codex login --device-auth</code></details>`:""
  return title("AI 研发成员",`<div class="group">${back?.ns===ns?btn("back","返回开发池","ArrowLeft"):""}
    ${btn("all",data.members.length===6?"团队已齐备":"一键创建团队",data.members.length===6?"Check":"Plus","primary","",!installed.length||data.members.length===6)}</div>`,
    "按空间配置六个角色。开始研发时，系统按阶段分配成员。")+
   `<section class="panel fl-engines">${head(S.demo?"演示引擎":"云端引擎",btn("reload","重新检测","RefreshCw","sm"))}
    <div class="fl-detected">${list}</div>${data.connectionError?hint(esc(data.connectionError),true):login}</section>
    ${warnings()}${head("研发团队 "+tag(data.members.length+" / 6","blue"))}<div class="fl-grid">${cards}</div>
    <div class="fl-caption">${ic("ShieldCheck")} <span>仅可选择已安装的引擎。每个角色都使用独立的职责与质量要求，成员变更从下一批生效。正式发布始终由你确认。</span></div>`
 }
 function memberDialog(role){
  const member=data.members.find(m=>m.role===role)
  const options=Object.entries(data.engines).map(([k,version])=>option(k,engineName(k)+" · "+version+(data.ready[k]===false?"（待授权）":""),member?.engine)).join("")
  const header=role?(member?"编辑":"创建")+participant(role):"一键创建团队"
  overlay={type:"flow"}
  dialog(header,`<div id="fl-member" class="fl-form">
   ${role?`<label>成员名称<input maxlength="50" name="member" value="${esc(member?.name||participant(role))}"></label>`:hint("为缺少的角色统一指定引擎。已经创建的成员和设置会保留。")}
   <label>AI 引擎<select name="engine">${options}</select></label>
   <div class="fl-caption">开始任务后，所选引擎会处理需求、反馈和必要的项目代码片段。请勿在需求中填写密钥。</div>
   <div class="group">${btn("saveMember",role?"保存成员":"确认创建","Check","primary",role)}</div></div>`)
 }
 function taskRow(issue,editable){
  const bug=issue.kind==="bug"
  const fields=[[bug?"受影响的用户":"目标用户",issue.audience],...(bug?[["版本",issue.version],["复现步骤",issue.steps],["实际结果",issue.actual]]:[["期望功能",issue.wish]]),["期望结果",issue.expected]]
  return `<div class="fl-task" data-key="issue-${issue.id}"><details><summary>${ic("ChevronRight")}${tag((bug?"Bug":"需求")+" #"+issue.id,bug?"red":"blue")}<b>${esc(issue.title)}</b></summary>
    <dl>${fields.map(([k,v])=>`<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl></details>
    ${editable?`<div class="row">${btn("edit","编辑","Pencil","sm",issue.id)}${btn("remove","移出","","plain",issue.id)}</div>`:""}</div>`
 }
 function history(){
  return !data.history.length?"":`<section class="panel fl-panel">${head("历史批次")}
   ${data.history.map(r=>`<div class="fl-log between"><span>${mark(r.status)}　${time(r.updated)} · ${r.count} 条需求 ${r.release?" · 正式版 "+esc(r.release):""}</span>${btn("archive","查看方案","FileText","link",r.id)}</div>`).join("")}</section>`
 }
 function poolPage(){
  const r=data.active,why=checks()
  const next=r?tip("正在推进的批次 "+mark(r.status),r.issues[0].title+" · "+r.issues.length+" 条需求。下方可准备下一批。",go(step(r.status),"查看进度")):""
  return next+warnings()+`<section class="panel fl-panel">
   ${head("开发池 "+tag(data.pool.length+" 条"),go("issues","选择需求","sm"))}
   ${data.pool.length?`<p class="fl-description">展开查看每条需求，确认使用场景与验收条件。开始后，AI 将按这份内容编写两份方案。</p>
    ${data.pool.map(i=>taskRow(i,true)).join("")}
    <div class="fl-bottom between"><span>${r?"完成或取消当前批次后可开始下一批":why||"下一步会生成产品方案和技术方案，确认后再写代码。"}</span>
    ${!r&&why?go("team","配置研发团队"):btn("plan","开始研发","Play","primary","",!!r)}</div>`:
   `<div class="fl-empty">${memberIcon("architect")}<h2>先选出这次要做的需求</h2><p>在「需求」中勾选一条或多条记录，加入开发池后可以继续完善。</p>${go("issues","前往需求")}</div>`}</section>
   ${r?`<section class="panel fl-panel">${head("本批需求")}${r.issues.map(i=>taskRow(i,false)).join("")}</section>`:""}${history()}`
 }
 function emptyStage(){
  if(tab==="test")return tip("需求验收","暂时没有待验收的需求。AI 完成开发并部署后，可在这里验收或提交反馈。",go("pool","查看开发池",""))+history()
  return tip("从开发池开始","选好需求并确认范围，AI 会先生成产品和技术方案。",go("pool","查看开发池"))+history()
 }

 function markdown(value){
  const blocks=[]
  let fenced=false,code=[]
  for(const line of value.split("\n")){
   if(line.trim().startsWith("```")){
    if(fenced){blocks.push("<pre>"+esc(code.join("\n"))+"</pre>");code=[]}
    fenced=!fenced;continue
   }
   if(fenced){code.push(line);continue}
   const h=line.match(/^#{1,6}\s+(.+)/)
   if(h)blocks.push("<h3>"+esc(h[1])+"</h3>")
   else if(line.trim())blocks.push("<p>"+esc(line).replace(/\*\*([^*]+)\*\*/g,"<b>$1</b>").replace(/^[-*] /,"• ")+"</p>")
  }
  if(code.length)blocks.push("<pre>"+esc(code.join("\n"))+"</pre>")
  return blocks.join("")
 }
 function documentView(r){
  const items=r.docs.filter(d=>d.stage===tab).reverse()
  const doc=items.find(d=>d.version===docVersion)||items[0]
  if(!doc)return tip(active(r.status)?"正在整理需求与验收条件":"尚未生成文档","可在右侧查看分工和当前进度。")
  const versions=items.map(d=>option(String(d.version),"第 "+d.version+" 版",String(doc.version))).join("")
  return `<article class="panel fl-panel">${head(tabs[tab],`<select id="fl-version" aria-label="方案版本">${versions}</select>`+btn("download","下载文档","Download","sm",doc.version))}
    <small>${time(doc.time)} · ${doc.version===items[0].version?"最新版本":"历史版本，反馈会应用到最新版本"}</small>
    <div class="fl-article" data-key="doc-${tab}-${doc.version}">${markdown(doc.text)}</div></article>`
 }
 function feedback(r){
  const stage=tab==="product"||tab==="tech",design=r.status==="review"||r.failedStage==="planning"
  const canComment=(!archive&&stage===design&&!["planning","cancelled","published"].includes(r.status))
  const title=stage?"评审意见":"开发与测试反馈"
  const notesList=r.comments.filter(c=>stage?["product","tech"].includes(c.stage):["dev","test"].includes(c.stage))
  if(!canComment&&!notesList.length)return ""
  return `<section class="panel fl-panel" data-key="feedback-${tab}-${r.id}">${head(title)}
   ${canComment?`<textarea rows="4" maxlength="4000" id="fl-feedback" aria-label="${title}" placeholder="${stage?"例如，导出前要能预览记录条数":"描述发现的问题和期望结果，例如，第二页仍有重复记录"}">${esc(notes.get(r.id+tab)||"")}</textarea>
    <div class="fl-caption">${stage?"提交后 AI 将修订两份方案，保留历史版本。":r.status==="accepted"?"提交后将撤销验收，修改并重新部署测试版本。":active(r.status)?"本轮成功后，AI 会继续处理新反馈。":"AI 修改并测试通过后，会自动部署新测试版。"}</div>
    ${btn("comment",stage?"提交意见并修订":"提交反馈","ArrowRight","primary")}`:""}
    ${notesList.slice().reverse().map(c=>`<div class="fl-note"><small>${tabs[c.stage]} · ${time(c.time)} ${c.pending?"· 待处理":""}</small><p>${esc(c.text)}</p></div>`).join("")}</section>`
 }
 function runPanel(r){
  const job=r.job&&S.jobs.find(j=>j.id===r.job)
  const url=r.testUrl&&/^https?:\/\//i.test(r.testUrl)?`<a href="${esc(r.testUrl)}" class="btn sm" rel="noopener noreferrer" target="_blank">打开测试环境 ${ic("ExternalLink")}</a>`:""
  const code=r.hasSource?`<a class="btn sm" href="/api/workflow/source?${new URLSearchParams({ns,app:aid,run:r.id})}">${ic("Download")}下载源码</a>`:""
  const jobState=job?`<div class="fl-deploy"><div class="between"><h3>测试版本 ${esc(r.version)}　${status(job.status)}</h3>${button("job","查看任务","History","link",r.job)}</div>
    <p>${esc(job.events.at(-1)?.text||"等待构建")} · ${job.targets.filter(t=>t.status==="success").length} / ${job.targets.length} 台实例已通过</p></div>`:""
  return `<section class="panel fl-panel">${head(tab==="dev"?"开发与测试报告":"测试验收",code+url)}
   ${jobState}
   ${r.report?`<div class="fl-article">${markdown(r.report)}</div>`:'<p class="fl-description">开始开发后，研发工程师和架构师将修改代码，测试工程师补充自动化用例。测试通过后自动部署。</p>'}
   ${tab==="test"?`<div class="fl-list"><h3>请按以下条件逐项验收</h3>${r.issues.map(i=>`<div><strong>#${i.id}　${esc(i.title)}</strong>
   ${i.steps?`<p>复现步骤　${esc(i.steps)}</p>`:""}<p>期望结果　${esc(i.expected)}</p></div>`).join("")}</div>`:""}
   </section>`
 }
 function nextAction(r){
  const s=r.status
  if(archive)return tip("历史批次 "+mark(s),"只读查看方案、意见和研发记录。",go("pool","返回开发池",""))
  const last=r.docs.at(-1)?.version
  if(s==="failed")return tip("本轮需要处理",r.error,btn("retry","重试","RefreshCw","primary"),"fl-warn")
  if(active(s))return tip(ic("RefreshCw")+" "+names[s],s==="planning"?"六位成员正在协作生成方案，完成后等你确认。":s==="coding"?"AI 正在实现方案并补充测试。你可以继续提交意见。":"编译、自动化测试、部署与验活将依次执行。全部通过后可人工验收。",
   s==="planning"||tab===step(s)?"":go(s==="coding"?"dev":"test",s==="coding"?"查看开发":"查看测试",""),"fl-running")
  if(s==="review"){
   const next=tab==="product"?go("tech","查看技术方案"):tab==="tech"&&!oldDoc(r)?btn("develop","确认方案，开始开发","Play","primary"):go("product","查看产品方案")
   return tip("第 "+last+" 版方案已生成","请检查两份文档。提交意见可继续修改，确认后才会开始写代码。",next)
  }
  if(s==="testing")return tip("测试版 "+esc(r.version)+" 已部署","请在测试环境核对结果。若有问题，提交反馈后会自动生成新的测试版本。",
   tab==="test"?btn("accept","验收完成","CircleCheck","primary"):go("test","前往验收"))
  return tip("测试版 "+esc(r.version)+" 已验收","正式发布必须由你在发布页单独确认。",go("release","前往发布"))
 }
 function oldDoc(r){return docVersion&&docVersion!==r.docs.at(-1)?.version}
 function work(r){
  const design=["product","tech"].includes(tab)
  const rolesHere=r.assignments[tab]
  const actors=rolesHere.map(k=>{
   const m=r.members.find(m=>m.role===k)
   return `<div class="fl-person row">${memberIcon(k)}<div><b>${esc(m.name)}</b><small>${m.name===participant(k)?"":participant(k)+" · "}${engineName(m.engine)}</small></div></div>`
  }).join("")
  const events=r.events.slice().reverse().map(e=>`<li>${esc(e.note)}<small>${time(e.time)} · ${esc(e.actor)}</small></li>`).join("")
  return warnings()+nextAction(r)+`<div class="fl-columns"><div>
    ${design?documentView(r):runPanel(r)}
    <section class="panel fl-panel">${head("本批需求 "+tag(r.issues.length+" 条"))}${r.issues.map(i=>taskRow(i,false)).join("")}</section>
   </div><div>${feedback(r)}
    <section class="panel fl-panel">${head("本阶段成员")}${actors}</section>
    <section class="panel fl-panel">${head("进度记录")}<ol class="fl-timeline">${events}</ol>
     ${!archive&&!active(r.status)?btn("cancel","取消批次，退回开发池","","plain"):""}</section>
   </div></div>`
 }
 function confirmStep(action){
  const r=data.active
  const choices={plan:["确认开始研发","AI 将读取本批 "+data.pool.length+" 条需求和仓库源码，生成产品与技术方案。你确认方案后才会开发。","开始生成方案"],
   develop:["确认方案并开发","确认最新的两份方案后，AI 将修改代码并执行自动化测试。通过后自动部署到所选测试服务器。","确认并开始开发"],
   accept:["确认验收结果","确认已按每条需求的期望结果完成测试版 "+r?.version+" 的验收。确认后才可发起正式发布。","确认验收"],
   retry:["重试本轮任务",r?.failedStage==="deploying"?"使用本轮源码快照重新执行构建、测试和部署。":"保留本批需求与反馈，重新执行失败的任务。","开始重试"],
   cancel:["取消当前批次","本批需求将退回开发池，已生成的方案和处理记录会保留。测试机上现有的版本保持不变。","确认取消"]}
  const [title,desc,cta]=choices[action]
  const dev=action==="develop"||action==="retry"&&r.failedStage!=="planning"
  let body="",off=false
  if(dev){
   const previous=instances(aid,"test").map(i=>i.host)
   const hosts=Workspace.targetsFor("test")
   off=!hosts.length||previous.some(id=>!hosts.some(h=>h.id===id))
   body=off?hint("请在本应用的测试环境中添加服务器，或检查现有实例的连接状态。",true):`<div class="fl-targets"><h3>自动部署到</h3>
    ${hosts.map(h=>`<label class="row"><input type="checkbox" name="target" value="${esc(h.id)}" ${previous.includes(h.id)?"checked disabled":!r.hosts.length||r.hosts.includes(h.id)?"checked":""}>${esc(h.name)} <small>${esc(h.address)}</small></label>`).join("")}
   </div><label>测试地址（可选）<input type="url" id="fl-url" maxlength="2048" value="${esc(r.testUrl)}" placeholder="https://test.example.com"></label>`
  }
  overlay={type:"flow",scope:data.pool.map(i=>[i.id,i.revision]),members:data.members}
  dialog(title,`<div class="fl-form"><p>${esc(desc)}</p>${body}
   <div class="group">${btn("dismiss","返回")}${off?button("manageTargets","管理测试服务器","Plus","primary","test"):btn("confirm",cta,"","primary",action)}</div></div>`)
 }
 function exportDoc(r,v){
  const doc=r.docs.find(d=>d.stage===tab&&d.version===Number(v))
  const link=document.createElement("a")
  link.download=app().key+"-"+tabs[tab]+"-v"+doc.version+".md"
  link.href=URL.createObjectURL(new Blob([doc.text],{type:"text/markdown;charset=utf-8"}))
  link.click();setTimeout(()=>URL.revokeObjectURL(link.href),5000)
 }
 document.addEventListener("click",async e=>{
  const b=e.target.closest("[data-flow]")
  if(!b||busy||!el)return
  const {flow:k,value:v}=b.dataset
  if(k==="go"){if(overlay?.type==="flow")close();goto(v)}
  else if(k==="reload")refresh()
  else if(k==="dismiss")close()
  else if(k==="back"){aid=returnApp;goto("pool")}
  else if(k==="all"||k==="member")memberDialog(v)
  else if(k==="saveMember")act(v?"member":"allMembers",{role:v,name:$("#fl-member input")?.value,engine:$("#fl-member select").value})
  else if(k==="edit")Issues.edit(data.pool.find(i=>i.id===Number(v)))
  else if(k==="remove")act("remove",{ids:[Number(v)]})
  else if(k==="archive"){goto("product");archive=v;refresh()}
  else if(k==="download")exportDoc(current(),v)
  else if(k==="comment"){
   const input=$("#fl-feedback")
   if(!input.value.trim()){input.focus();return error("请先写下具体的修改意见")}
   act("comment",{stage:tab,text:input.value})
  }else if(k==="confirm"){
   const hosts=[...modal.querySelectorAll('[name=target]:checked')].map(x=>x.value)
   if($("#fl-url")&&!hosts.length)return error("请至少选择一台测试服务器")
   act(v,v==="plan"?{scope:overlay.scope,members:overlay.members}:$("#fl-url")?{hosts,testUrl:$("#fl-url").value.trim()}:{})
  }else confirmStep(k)
 })
 document.addEventListener("input",e=>{
  if(e.target.id==="fl-feedback"&&data?.active)notes.set(data.active.id+tab,e.target.value)
 })
 document.addEventListener("change",e=>{
  if(e.target.id==="fl-version"){docVersion=Number(e.target.value);draw()}
 })
 document.addEventListener("submit",e=>{
  if(e.target.id!=="dialog"||overlay?.type!=="flow")return
  e.preventDefault();e.stopImmediatePropagation()
  modal.querySelector('[data-flow="saveMember"]')?.click()
 },true)
 function reset(){
  clearTimeout(clock);seq++;el=null;key=null;data=null;returnApp=null;notes.clear();archive=""
 }
 return {mount,refresh,pool,reset}
})()
