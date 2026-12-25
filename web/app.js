
"use strict"
const $ = q => document.querySelector(q)
const root = $("#root"), modal = $("#modal")
let S, ns, aid, page, tab="issues", configEnv="test", overlay=null
let formRev, timer, inFlight=false, loaded=0, stateTag=""
const envName={prod:"正式环境",test:"测试环境"}
const kinds={image:"容器化 · Docker 镜像",jar:"直接部署 · JAR",war:"直接部署 · WAR"}
const actions={build:"构建测试包",buildDeploy:"构建并部署到测试",buildProd:"构建并发布到正式",deploy:"发布部署",promote:"正式发布",rollback:"回滚",restart:"应用配置并重启"}
const statuses={up:"健康",down:"异常",unknown:"待核对",drift:"版本不符",success:"成功",running:"执行中",queued:"等待中",skipped:"未执行",failed:"失败"}
const tabs={issues:"需求",pool:"开发池",product:"产品方案",tech:"技术方案",dev:"开发",test:"测试",release:"发布"}
const pages={accounts:"云账号",domains:"域名管理",apps:"应用管理",team:"AI 研发成员",hosts:"服务器",middleware:"中间件",spaces:"命名空间",jobs:"任务记录",audit:"操作日志",cli:"AI 接入规范",docs:"接入指南"}
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))
const ic=name=>`<svg class="icon" aria-hidden="true"><use href="/icons.svg#${name}"/></svg>`
const time=t=>t?new Date(t*1000).toLocaleString('sv-SE',{hour12:false}).slice(5,16):"—"
const date=t=>new Date(t*1000).toLocaleDateString('sv-SE')
function ago(t){
 if(!t)return "尚无记录"
 const s=Math.max(0,Date.now()/1000-t)
 return s<60?"刚刚":s<3600?Math.floor(s/60)+" 分钟前":s<86400?Math.floor(s/3600)+" 小时前":time(t)
}
const button=(act,label,ico="",cls="",arg="")=>`<button type="button" data-act="${act}" data-id="${esc(arg)}" class="${cls}" aria-label="${esc(label)}">${ico?ic(ico):""}${esc(label)}</button>`
const iconBtn=(act,icon,label)=>`<button type="button" class="plain" data-act="${act}" aria-label="${label}" title="${label}">${ic(icon)}</button>`
const tag=(label,cls="")=>`<span class="tag ${cls}">${esc(label)}</span>`
function status(key){
 if(key==="up")return '<span class="status"><span class="dot"></span>健康</span>'
 return tag(statuses[key]||"未探测",({success:"green",failed:"red",down:"red",running:"blue",unknown:"amber",drift:"amber"})[key]||"")
}
const envTag=e=>e==="shared"?tag("通用"):e==="pending"?tag("待接入","amber"):tag(envName[e],e==="prod"?"blue":"purple")
const tile=(icon,cls="")=>`<div class="tile ${cls}">${ic(icon)}</div>`
const option=(v,label,sel)=>`<option value="${esc(v)}" ${sel===v?"selected":""}>${esc(label)}</option>`
const get=(key,id)=>S[key].find(x=>x.id===id)
const app=()=>get("apps",aid)
const host=id=>get("hosts",id)
const scoped=key=>S[key].filter(x=>x.ns===ns)
const instanceEnv=i=>i.env||host(i.host).env
const instances=(a=aid,e="")=>S.instances.filter(i=>i.app===a&&(!e||instanceEnv(i)===e))
const version=(v,a=app())=>a.versions.find(b=>b.v===v)
const config=e=>configHistory(e).at(-1)
const cells=(...list)=>list.map(x=>`<td>${x}</td>`).join("")
const row=(act,id,...data)=>`<tr tabindex="0" data-act="${act}" data-id="${esc(id)}">${cells(...data)}</tr>`
const empty=text=>`<div class="empty">${ic("Layers")}<p>${esc(text)}</p></div>`
const table=(head,body,msg="暂无记录")=>body?`<div class="table"><table><thead><tr>${head.split("|").map(x=>`<th>${x}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table></div>`:empty(msg)
const panel=(title,body,action="")=>`<section class="panel"><div class="headd between"><h2>${title}</h2>${action}</div>${body}</section>`
const title=(text,action="",desc="")=>`<div class="title between"><div><h1>${esc(text)}</h1><p class="meta">${esc(desc)}</p></div>${action}</div>`
const segment=(items,active,act)=>`<div class="seg">${Object.entries(items).map(([k,l])=>button(act,l,"",active===k?"active":"",k)).join("")}</div>`
const line=(key,value)=>`<div class="lineitem between"><span>${key}</span><span>${value}</span></div>`
const hint=(text,warn=false)=>`<div class="hint ${warn?"warning":""}">${text}</div>`
function toast(msg){
 if(Workspace.selected()&&!modal.open)return Workspace.notify(msg)
 $("#toast").textContent=msg;$("#toast").style.display="block";clearTimeout(timer)
 timer=setTimeout(()=>$("#toast").style.display="none",3100)
}
function nav(key,icon){
 return button("page",pages[key],icon,"nav "+((page==="app"?"apps":page)===key?"active":""),key)
}
function sidebar(){
 return `<aside><div class="brand"><svg viewBox="0 0 40 38" aria-hidden="true"><path d="M2 15 20 4l18 11-18 10Z" fill="#779fff"/><path d="m2 15 18 10v11L2 25Z" fill="#214cdc"/><path d="M38 15 20 25v11l18-11Z" fill="#4172f6"/><path d="m2 15 18 9 18-9-18 13Z" fill="#fff"/><path d="M20 1v17L8 12Z" fill="#315beb"/></svg>Cloudship</div>
 <div class="space">${tile("Layers")}<div><small>命名空间</small><strong>${esc(get("namespaces",ns)?.name||"创建空间")}</strong></div><span class="chev">${ic("ChevronDown")}</span>
 <select id="ns" aria-label="命名空间">${S.namespaces.map(n=>option(n.id,n.name,ns)).join("")}${option("+","＋ 新建命名空间")}</select></div>
 <div class="navhead">工作台</div>${nav("apps","LayoutGrid")}${nav("hosts","Server")}${nav("middleware","Database")}${nav("domains","Globe")}${nav("jobs","History")}
 <div class="navhead">管理</div>${nav("team","Workflow")}${nav("spaces","Layers")}${nav("accounts","Cloud")}${nav("audit","FileText")}${nav("cli","SquareTerminal")}${nav("docs","BookOpen")}
 ${S.signedIn?`<div class="bottom"><div class="avatar">管</div><div><strong>admin</strong><div class="row">${button("password","修改密码","","link")}${button("logout","退出","","plain")}</div></div></div>`:`<div class="bottom"><div class="avatar">管</div><div><strong>本机管理员</strong><div class="meta">${S.demo?"本地演示":"SSH 执行模式"}</div></div></div>`}</aside>`
}

// Merge only changed attributes/text and reorder keyed rows in place. Forms and
// expanded details keep their live state during background and manual refreshes.
function updateHTML(parent,html,preserve=false){
 const template=document.createElement("template")
 template.innerHTML=html
 const key=n=>n.nodeType===1?(n.id||n.dataset.key||(n.tagName==="TR"&&n.dataset.id?`${n.dataset.act}-${n.dataset.id}`:"")):""
 function merge(to,from){
  const keyed=new Map(Array.from(to.childNodes).filter(n=>key(n)).map(n=>[key(n),n]))
  let cur=to.firstChild
  for(const next of Array.from(from.childNodes)){
   const k=key(next)
   if(k&&keyed.has(k)&&keyed.get(k)!==cur)to.insertBefore(keyed.get(k),cur)
   if(k&&keyed.has(k))cur=keyed.get(k)
   if(!cur||cur.nodeName!==next.nodeName||key(cur)!==k){
    to.insertBefore(next,cur)
    continue
   }
   const old=cur
   cur=cur.nextSibling
   if(old.isEqualNode(next))continue
   if(old.nodeType!==1){old.nodeValue=next.nodeValue;continue}
   if(["issue-board","flow-page"].includes(old.id)||preserve&&["source","config"].includes(old.id))continue
   if(old.tagName==="ASIDE"&&old.classList.contains("open"))next.classList.add("open")
   if(old.tagName==="DETAILS")next.open=old.open
   for(const attr of Array.from(old.attributes))if(!next.hasAttribute(attr.name))old.removeAttribute(attr.name)
   for(const attr of Array.from(next.attributes))if(old.getAttribute(attr.name)!==attr.value)old.setAttribute(attr.name,attr.value)
   merge(old,next)
  }
  while(cur){const extra=cur;cur=cur.nextSibling;extra.remove()}
 }
 merge(parent,template.content)
}

function render(preserve=false){
 let newApp=false,openInstaller=false,openTool=null
 if(!ns||!get("namespaces",ns)){ns=S.namespaces[0]?.id}
 if(!page&&location.hash){
  const [,space,key,view]=location.hash.split("/")
  const linked=S.apps.find(a=>a.ns===space&&a.key===key)
  if(key==="team"&&!view&&get("namespaces",space)){
   ns=space;page="team"
  }else if(key==="issues"&&(!view||/^\d+$/.test(view))&&get("namespaces",space)){
   ns=space;aid=scoped("apps")[0]?.id;page=aid?"app":"apps";tab="issues"
   history.replaceState(null,"",aid?"#/"+ns+"/"+app().key+"/issues"+(view?"/"+view:""):location.pathname)
  }else if(key==="middleware"&&(!view||view==="install")&&get("namespaces",space)){
   ns=space;page="middleware";openInstaller=view==="install"
   history.replaceState(null,"",location.pathname)
  }else if(key==="apps"&&view==="new"&&get("namespaces",space)){
   ns=space;page="apps";newApp=true
   history.replaceState(null,"",location.pathname)
  }else if((space==="cli"&&!key)||(key==="cli"&&!view)||view==="cli"){
   // Old application-scoped bookmarks open the same standalone guide.
   if(get("namespaces",space))ns=space
   page="cli"
  }else if(linked){
   ns=space;aid=linked.id;page="app"
   if(["source","artifacts","configs","history"].includes(view))openTool=view
   tab=Object.hasOwn(tabs,view)?view:"issues"
   configEnv=tab==="release"||location.hash.split("/")[4]==="prod"?"prod":"test"
  }
 }
 if(!page){aid=scoped("apps")[0]?.id;page=aid?"app":scoped("hosts").length?"hosts":ns?"apps":"spaces"}
 if(page==="app"&&(!app()||app().ns!==ns))page="apps"
 const heading=(page==="app"?app().name:pages[page])+" · Cloudship"
 if(document.title!==heading)document.title=heading
 let out=({accounts:accountsPage,domains:domainsPage,app:detail,apps:appsPage,team:()=>ns?'<div id="flow-page"></div>':panel("AI 研发成员",empty("先创建命名空间，再配置研发团队。"),button("addSpace","创建命名空间","Plus","primary")),hosts:hostsPage,middleware:middlewarePage,spaces:spacesPage,jobs:jobsPage,audit:auditPage,cli:cliPage,docs:docsPage})[page]()
 updateHTML(root,`${sidebar()}<main><header><div class="row crumb">${iconBtn("menu","Menu","菜单").replace('class="plain"','class="plain mobile"')}${page==="app"?button("page","应用管理","","plain","apps")+ic("ChevronRight")+`<b>${esc(app().name)}</b>`:`<b>${pages[page]}</b>`}</div>
 <div class="row">${S.demo?'<span class="tag amber"><span class="dot"></span>演示模式</span>':'<span class="tag green">真实执行</span>'}<span class="tiny hideSmall">更新于 ${new Date().toTimeString().slice(0,8)}</span>${iconBtn("refresh","RefreshCw","刷新")}${iconBtn("docs","CircleHelp","接入指南")}</div></header>
 <div class="content" data-key="${esc([ns,page,page==='app'?aid:''].join('-'))}">${out}</div></main>`,preserve)
 Workspace.mount(openTool,preserve)
 if(typeof Issues!=="undefined")Issues.mount()
 if(typeof Flow!=="undefined")Flow.mount()
 if(newApp)registration("app")
 if(openInstaller)midDialog()
 if(page==="cli"||(page==="app"&&tab==="release"))preparePrompts()
}
function detail(){
 const body=tab==="issues"?'<div id="issue-board"></div>':tab==="release"?releasePage():'<div id="flow-page"></div>'
 return Workspace.pageHeader()+(tab==="test"&&!app().testReserved?Workspace.branchPanel():"")+body
}
function trend(samples,env,large=false){
 if(samples.length<2)return '<div class="meta">等待采样</div>'
 const color=env==="test"?"#8765ed":"#4277f6",id="grad"+env+(large?"big":"")
 const coords=index=>samples.map((x,j)=>`${(j/(samples.length-1))*200},${100-x[index]}`).join(" ")
 return `<svg class="${large?"chart":"spark"}" viewBox="0 0 200 100" preserveAspectRatio="none" role="img" aria-label="CPU 使用率趋势"><defs><linearGradient id="${id}" x2="0" y2="1"><stop offset="0%" stop-color="${color}" stop-opacity=".24"/><stop offset="100%" stop-color="${color}" stop-opacity=".01"/></linearGradient></defs>
 ${large?[0,25,50,75,100].map(x=>`<path d="M0 ${x}H200" stroke="#e5eaf4" stroke-width="1" vector-effect="non-scaling-stroke"/>`).join(""):""}
 <polygon points="0,100 ${coords(1)} 200,100" fill="url(#${id})"/>
 ${[1,...(large?[2]:[])].map(x=>`<polyline points="${coords(x)}" stroke="${x===1?color:"#9576e8"}" fill="none" stroke-linejoin="round" vector-effect="non-scaling-stroke" stroke-width="1.8"/>`).join("")}</svg>`
}
function measure(label,value,unit=""){
 return `<div><div class="tiny">${label}</div><div class="value">${value??"—"}${value!=null&&unit?`<small>${unit}</small>`:""}</div></div>`
}
function usage(v,cls=""){
 return v==null?"—":`${v}%<div class="bar ${cls}"><div style="width:${Math.max(0,Math.min(100,v))}%;${v>=85?"background:#f59b46":""}"></div></div>`
}
const hostCell=h=>`<div class="cell">${tile("Server")}<div><strong>${esc(h.name)}</strong><small>${esc(h.address)}</small></div></div>`
const scenes={test:"测试环境",prod:"正式环境"}
const sceneSwitch=()=>segment(scenes,configEnv,"configEnv")
const flowSteps=[
 ["pull","拉取代码","GitBranch"],["compile","编译","CodeXml"],["package","打包","Package"],
 ["upload","上传","Cloud"],["deploy","部署","Server"],["start","启动","Play"],["verify","验活","Activity"]
]
const jobVersion=j=>j.version||[...new Set(j.targets.map(t=>t.v))].join(" / ")
const appJobs=e=>S.jobs.filter(j=>j.app===aid&&j.env===e)
const artifact=v=>app().artifacts.find(b=>b.v===v)
const canPromote=a=>a.accepted===true&&Boolean(a.latest&&version(a.latest,a))&&
 !a.versions.some(b=>b.source===a.latest)&&!Object.values(a.retired||{}).includes(a.latest)
function flow(job,e){
 const t=job?.targets.find(x=>["running","failed","unknown"].includes(x.status))||
  job?.targets.find(x=>x.status==="queued")||job?.targets.at(-1)
 const compiled=job?["build","buildDeploy","buildProd"].includes(job.action):e==="test"
 const standalone=job?.action==="build"
 return `<ol class="pipeline" data-key="pipeline" aria-label="发布流程">${flowSteps.map(([key,label,icon],i)=>{
  const source=i<3, skip=source?!compiled:standalone
  const record=source?job:t
  const state=skip?"unused":!job?"idle":record?.steps?.[key]||
   (record?.status==="success"?"success":record?.status==="skipped"?"skipped":"unknown")
  const desc=skip?(source?"复用原包":"仅构建"):state==="idle"?"待发布":statuses[state]
  const glyph=state==="success"?"Check":state==="failed"?"X":state==="running"?"RefreshCw":icon
  return `<li class="flow-node ${state}" data-key="${key}"><span class="flow-dot">${ic(glyph)}</span><strong>${label}</strong><small>${desc}</small></li>`
 }).join("")}</ol>`
}
function queueNote(job){
 if(!job)return "选择目标服务器后按列表顺序发布，每台连续两次验活通过才继续。"
 if(!job.targets.length)return job.status==="failed"?"构建失败，原有测试包保持不变。":"本次仅构建测试包。部署到测试环境后可验证运行状态。"
 const current=job.targets.find(t=>t.status==="running")
 const stopped=job.targets.find(t=>["failed","unknown"].includes(t.status))
 const done=job.targets.filter(t=>t.status==="success").length
 return `${done} / ${job.targets.length} 台已通过验活　`+(stopped?`${esc(host(stopped.host).name)} 未通过，已停止后续操作`:
  current?`正在处理 ${esc(host(current.host).name)}，验活通过后继续`:
  job.status==="failed"?"任务已停止":job.status==="success"?"全部完成":"按顺序逐台执行")
}
function releasePage(){
 const a=app(), e="prod", list=instances(aid,e), job=appJobs(e)[0]
 const pending=a.pending[0], active=job?.status==="running"
 const runningVersions=[...new Set(list.map(i=>i.observed||i.v))]
 const headline=runningVersions.length>1?runningVersions.length+" 个版本运行中":runningVersions[0]||"尚未部署"
 const ready=canPromote(a)
 const subtitle=active?`正在执行 ${esc(actions[job.action])}　·　${esc(jobVersion(job))}`:
  pending?`待核对 ${esc(pending)}，请确认各实例状态后续发。`:
  ready?`${tag("人工验收通过","green")}　来源版本 <b>${esc(a.latest)}</b>　→　正式版本 <b>${esc(a.next.normal)}</b>。${a.releaseMembers?.length?"发布评审　"+esc(a.releaseMembers.join("、"))+" · ":""}请核对正式配置和目标服务器。`:
  "暂无已验收的新版本。确认方案并完成开发后，在「测试」中验收，再回到这里发布。"
 const actionsHTML=active?tag("执行中","blue"):
  (list.length?button("rollback","回滚","RotateCcw"):"")+
  (pending?button("publish","核对并续发","Rocket","primary",pending):
   ready?button("deploy","发布到正式","Rocket","primary","prod"):
   button("tab","查看产品方案","PanelsTopLeft","","product")+button("tab","前往验收","ArrowRight","primary","test"))
 const order=job?.targets||[]
 const ids=[...new Set([...order.map(t=>t.host),...list.map(i=>i.host)])]
 const serverRows=ids.map((id,index)=>{
  const t=order.find(x=>x.host===id), h=host(id), inst=list.find(i=>i.host===id)
  const current=flowSteps.find(([k])=>t?.steps?.[k]==="running")
  return row("host",id, t?String(index+1).padStart(2,"0"):"—",hostCell(h),
   `<b>${esc(inst?.observed||"—")}</b><small>${inst?"配置 "+esc(inst.config||"待核对"):"尚未部署"}</small>`,
   t?`${esc(t.v)}<small>配置 ${esc(t.c)}</small>`:"—",inst?status(inst.health):"—",
   t?(current?tag(current[1]+"中","blue"):status(t.status)):"—",ic("ChevronRight"))
 }).join("")
 return `<div class="release ${e}" data-key="release-${e}">
 <section class="panel release-top">
 <div class="between release-actions"><div class="cell">${tile("ShieldCheck")}<div><div class="tiny">正式环境 · ${list.length} 台实例，${list.filter(i=>i.health==="up").length} 台健康</div><h2>${esc(headline)}</h2></div></div>
 <div class="group">${actionsHTML}</div></div>
 <div class="between release-info"><span>${subtitle}</span><div class="group">${button("tool","正式配置","SlidersHorizontal","link","configs")}${button("tool","查看制品","Archive","link","artifacts")}</div></div>
 </section>
 <section class="panel progress-panel" data-key="progress">
 <div class="headd flow-head"><div class="group"><h2>发布流程</h2>${job?status(job.status):tag("暂无任务")}</div>${promptShortcuts()}${job?button("job","任务详情","FileText","link",job.id):""}</div>
 ${job?`<div class="flow-meta">${job.status==="running"?"正在执行":"最近任务"}　${esc(actions[job.action])} · ${esc(jobVersion(job))}${job.milestone?" · 里程碑":""}${job.config?" · 配置 "+esc(job.config):""}　${time(job.time)}${job.targets.length?"　·　逐台发布":""}</div>`:""}
 ${flow(job,e)}
 <div class="minor between"><span>${queueNote(job)}</span>${job?button("tool","查看记录","History","link","history"):""}</div>
 </section>
 ${panel("实例与发布顺序",table("顺序|目标服务器|实测版本|本次目标|当前活性|发布状态|",serverRows,"尚无部署实例，发布时选择本环境的服务器"),
   list.length?button("restart","应用配置并重启","RefreshCw","sm",e):"")}
 </div>`
}
function artifactStatus(b){
 const running=instances(aid,"prod").filter(i=>i.v===b.v).length
 if(running)return tag(running+" 台已部署","green")
 if(app().window.includes(b.v))return tag("可补发","blue")
 return tag(version(b.v)?"暂时保留":"包已清理")
}
function artifactPage(){
 const rows=app().artifacts.map(b=>row("artifact",b.v,
  `<div class="row"><strong>${esc(b.v)}</strong>${b.milestone?tag("里程碑","purple"):""}</div><small>${esc(b.note?.slice(0,22)||"")}</small>`,
  esc(b.src.branch)+`<small>${esc(b.commit.slice(0,10))}</small>`,
  `${b.kind.toUpperCase()} · ${(b.size/1048576).toFixed(1)} MB<small>${b.digest.slice(0,14)}…</small>`,
  time(b.time),artifactStatus(b),
  app().window.includes(b.v)?button("publish","补发","Rocket","link",b.v):ic("ChevronRight"))).join("")
 return `<div class="artifacts">${panel("正式制品",table("正式版本|分支 / 提交|类型 / SHA-256|首次发布时间|状态|",rows,"暂无制品，正式发布验活通过后会自动收录")+
  '<div class="minor">只展示最近 10 个正式制品。当前版和前 5 版可用，旧包清理后仍可查看发布信息。</div>',
  button("scene","进入正式发布","ArrowUpRight","link","prod"))}</div>`
}
const plainValues=cfg=>Object.entries(cfg.values).map(([k,v])=>k+"="+v).join("\n")
// The server materializes an immutable effective snapshot per environment.
// Only keys explicitly owned by the selected scope may be edited or sent back.
const configScopes={common:"通用配置",...scenes}
const initialCommon={c:"C1",values:{},privateKeys:[],changed:[],time:0}
const configHistory=e=>app().configs[e]||[initialCommon]
let showCommon=false
const editScope=()=>showCommon?"common":configEnv
const configKeys=c=>[...Object.keys(c.values),...(c.privateKeys||[])].sort()
const hasConfig=(c,k)=>Object.hasOwn(c.values,k)||!!c.privateKeys?.includes(k)
const ownsKey=(c,k)=>c.ownKeys?c.ownKeys.includes(k):hasConfig(c,k)
function ownConfig(c){
 return {values:Object.fromEntries(Object.entries(c.values).filter(([k])=>ownsKey(c,k))),
         privateKeys:(c.privateKeys||[]).filter(k=>ownsKey(c,k))}
}
function combineConfig(base,overrides){
 const values={...base.values,...overrides.values}
 const privateKeys=new Set([...(base.privateKeys||[]),...(overrides.privateKeys||[])])
 for(const k of Object.keys(overrides.values))privateKeys.delete(k)
 for(const k of privateKeys)delete values[k]
 return {values,privateKeys:[...privateKeys],ownKeys:configKeys(overrides)}
}
function configOrigin(e,c,k){
 if(e==="common")return "通用"
 if(!ownsKey(c,k))return "继承通用"
 return hasConfig(config("common"),k)?"环境覆盖":"仅本环境"
}
function configValue(c,k){
 if(c.privateKeys?.includes(k))return `<span class="cfg-mask">${ic("ShieldCheck")}••••••••</span>`
 if(!Object.hasOwn(c.values,k))return '<span class="tiny">未配置</span>'
 return c.values[k]===""?tag("空字符串","amber"):`<code>${esc(c.values[k])}</code>`
}
function configRow(e,c,k){
 const secret=c.privateKeys?.includes(k),own=ownsKey(c,k),origin=configOrigin(e,c,k)
 const common=e==="common",inBase=hasConfig(config("common"),k)
 const kind=secret?"私密":k.startsWith("BUILD_PUBLIC_")?"公开构建":"普通"
 const scope=common?Object.keys(scenes).filter(x=>ownsKey(config(x),k)).map(x=>x==="test"?"测试":"正式"):[]
 return `<tr data-name="${esc(k)}" data-origin="${origin}" data-type="${kind}">
 <td><code class="cfg-key">${esc(k)}</code></td>
 <td class="cfg-value">${configValue(c,k)}</td>
 <td>${tag(kind,secret?"purple":kind==="公开构建"?"amber":"")}</td>
 <td>${common?(scope.length?tag(scope.join("、")+"已覆盖","amber"):tag("两环境共享","green")):
 tag(origin,origin==="环境覆盖"?"blue":own?"purple":"green")}</td>
 <td><div class="row">${button("cfgEdit",own?(secret?"更新":"编辑"):"覆盖","","link sm",k)}
 ${own?button("cfgRemove",!common&&inBase?"取消覆盖":"移除","","plain sm",k):""}</div></td></tr>`
}
function configPage(){
 const e=editScope(),shared=e==="common",c=config(e),keys=configKeys(c)
 const pending=shared?[]:instances(aid,e).filter(i=>i.c!==c.c)
 const inherited=keys.filter(k=>!ownsKey(c,k)).length
 const filters=shared?["私密","普通","公开构建"]:["继承通用","环境覆盖","仅本环境","私密","普通","公开构建"]
 return `<div class="config-area" data-key="config-${e}-${c.c}">
 <div class="between scene-switch">${segment(configScopes,e,"cfgScope")}
 <div class="group">${button("cfgImport","导入","Download")}${button("cfgCompare","环境对比","PanelsTopLeft")}${shared?"":button("restart","应用配置并重启","RefreshCw","",e)}</div></div>
 <section class="panel config-current">
 <div class="between cfg-head"><div class="group"><h2>${shared?"通用配置":envName[e]+"配置"}</h2>${tag("最新 "+c.c,"blue")}
 <span class="tiny">${keys.length} 项${shared?" · 仅此应用共享":" · "+inherited+" 项继承 · "+pending.length+" 台待应用"}</span></div>
 <div class="group">${button("privateImport","导入私密 .env","Folder","sm")}${button("cfgBatch","批量编辑","CodeXml","sm")}${button("cfgEdit","新增配置","Plus","primary")}</div></div>
 <div class="cfg-order">${ic("Layers")}<span><b>同名键优先级</b>　环境配置　›　通用配置　›　项目本地配置</span>
 <span class="cfg-note">未配置的键保留项目原值</span>${shared?"":button("cfgPreview","模拟合并","Eye","link sm")}</div>
 <div class="between cfg-tools">
 <div class="row"><label class="cfg-search">${ic("Search")}<input type="search" id="cfgSearch" placeholder="搜索键名" aria-label="搜索配置键名" autocomplete="off"></label>
 <select id="cfgFilter" aria-label="筛选配置"><option value="">全部配置</option>${filters.map(k=>option(k,k,"")).join("")}</select></div>
 ${button("copyPrompt","复制配置接入规范","Copy","link sm","config")}</div>
 <div class="table"><table class="cfg-table"><thead><tr><th>配置键</th><th>云舟下发值</th><th>类型</th><th>${shared?"影响范围":"来源"}</th><th>操作</th></tr></thead>
 <tbody>${keys.map(k=>configRow(e,c,k)).join("")}</tbody></table></div>
 <div id="cfgEmpty" ${keys.length?"hidden":""}>${keys.length?"没有匹配的配置":shared?"此应用还没有通用项。添加后，测试和正式环境会自动继承。":"云舟尚未配置任何键，应用沿用项目本地配置。"}</div>
 <div class="minor">${ic("ShieldCheck")} 私密值保存后不再回显。${shared?"保存后分别到受影响的环境应用配置。":"保存生成新版本，部署或重启后生效。"}公开构建项需要重新打包。</div>
 </section>
 <section class="panel config-history"><div class="headd between"><h2>配置历史</h2><span class="tiny">恢复会生成新版本</span></div>
 ${[...configHistory(e)].reverse().map(v=>`<div class="between version-row"><div class="group"><strong>${esc(v.c)}</strong>${v===c?tag("当前","green"):""}<time class="tiny">${v.time?date(v.time)+" "+time(v.time).slice(6):"初始版本"}</time>
 ${v.importSource?tag("导入自 "+v.importSource,"blue"):""}${v.fromCommon?tag("通用配置 "+v.fromCommon,"blue"):""}${v.restoredFrom?tag("恢复自 "+v.restoredFrom,"purple"):""}<span class="tiny">${Object.keys(v.values).length} 项普通 · ${v.privateKeys?.length||0} 项私密</span></div>
 <div class="group">${button("configView","查看快照","Eye","link sm",v.c)}${v===c?"":button("configRestore","恢复","RotateCcw","sm",v.c)}</div></div>`).join("")}
 </section></div>`
}
function filterConfig(){
 const q=normalizedKey($("#cfgSearch").value),f=$("#cfgFilter").value
 let count=0
 for(const tr of document.querySelectorAll(".cfg-table tbody tr")){
  tr.hidden=!tr.dataset.name.includes(q)||!!(f&&tr.dataset.origin!==f&&tr.dataset.type!==f)
  if(!tr.hidden)count++
 }
 $("#cfgEmpty").hidden=count!==0
}
function cfgCompare(){
 const common=config("common"),t=config("test"),p=config("prod")
 const keys=[...new Set([common,t,p].flatMap(configKeys))].sort()
 const cell=(c,k)=>configValue(c,k)+(hasConfig(c,k)&&!ownsKey(c,k)?"<small>继承通用</small>":"")
 const rows=keys.map(k=>{
  const secret=t.privateKeys?.includes(k)||p.privateKeys?.includes(k)
  const label=!hasConfig(t,k)?"仅正式":!hasConfig(p,k)?"仅测试":!ownsKey(t,k)&&!ownsKey(p,k)?"均继承":
   secret?"私密值不可比":t.values[k]===p.values[k]?"相同":"不同"
  return `<tr>${cells(`<code>${esc(k)}</code>`,cell(common,k),cell(t,k),cell(p,k),tag(label,label.startsWith("仅")?"amber":label==="不同"?"blue":""))}</tr>`
 }).join("")
 dialog("环境对比",hint("对比云舟已保存的下发值。上线前请核对数据库、Redis、队列等依赖是否隔离。私密值只显示配置状态。")+
   table("配置键|通用|测试 "+t.c+"|正式 "+p.c+"|对比结果",rows,"暂无云舟配置"))
 modal.className="config-wide"
}
function mergePreview(e,names){
 const cfg=config(e),local=new Set(names)
 const runtime=new Set(configKeys(cfg).filter(k=>!k.startsWith("BUILD_PUBLIC_")||cfg.privateKeys?.includes(k)))
 const keys=[...new Set([...local,...runtime])].sort()
 return keys.map(key=>({key,local:local.has(key),cloud:runtime.has(key),
    source:!runtime.has(key)?"项目本地":ownsKey(cfg,key)?envName[e]:"通用配置"}))
}
function previewMergedKeys(){
 const input=$("#localNames")
 const keys=input.value.split(/[\n,，\s]+/).filter(Boolean).map(normalizedKey)
 if(keys.length>500||keys.some(k=>!/^[A-Z][A-Z0-9_]{0,63}$/.test(k))){
  $("#cfgPreviewRows").textContent="只填配置键名，按空格、逗号或换行分隔，请勿粘贴值。";return
 }
 const rows=mergePreview(configEnv,keys).map(x=>`<tr>${cells(`<code>${esc(x.key)}</code>`,esc(x.source),x.local&&x.cloud?tag("云舟覆盖","blue"):x.cloud?"云舟提供":"保留本地")}</tr>`).join("")
 $("#cfgPreviewRows").innerHTML=table("配置键|最终来源|合并结果",rows,"没有配置键")
}

function restoreDiff(current,target,history){
 const names=s=>new Set([...Object.keys(s.values),...(s.privateKeys||[])])
 const a=names(current), b=names(target)
 const touched=new Set(history.slice(1).flatMap(v=>v.changed||[]))
 const changes=[
  ["将新增",[...b].filter(k=>!a.has(k))],
  ["将移除",[...a].filter(k=>!b.has(k))],
  ["将更新",[...b].filter(k=>a.has(k)&&target.values[k]!==current.values[k])],
  ["来源变化",[...b].filter(k=>a.has(k)&&ownsKey(current,k)!==ownsKey(target,k))],
  ["私密值可能变更",(target.privateKeys||[]).filter(k=>current.privateKeys?.includes(k)&&touched.has(k))]
 ]
 return changes.filter(([,keys])=>keys.length).map(([label,keys])=>line(label,esc(keys.join("、")))).join("")
}
const secretName=k=>/PASSWORD|PASSWD|SECRET|TOKEN|PRIVATE_KEY|API_?KEY|ACCESS_?KEY|CREDENTIAL/.test(k)
const sensitiveValue=v=>/:\/\/[^/]*:[^/]*@|^sk-[\w-]{12,}|[?&](?:token|password|api[_-]?key)=/i.test(v)
const normalizedKey=s=>s.trim().replace(/([a-z0-9])([A-Z])/g,"$1_$2").replace(/[.-]/g,"_").toUpperCase()
function publicEntries(text,c){
 const values=Object.create(null)
 for(const [i,line] of text.split(/\r?\n/).entries()){
  if(!line.trim()||line.trimStart().startsWith("#"))continue
  const at="第 "+(i+1)+" 行",n=line.indexOf("="),k=line.slice(0,n).trim(),v=line.slice(n+1)
  if(n<1||!/^[A-Z][A-Z0-9_]{0,63}$/.test(k))throw Error(at+"应为大写键名=值")
  if(k in values)throw Error(at+"有重复键")
  if(secretName(k)||sensitiveValue(v)||c.privateKeys?.includes(k))throw Error(at+"请单独使用私密配置")
  if(k.startsWith("BUILD_PUBLIC_")&&(k==="BUILD_PUBLIC_"||!/^[A-Za-z0-9_./:@,+=%-]{0,512}$/.test(v)))throw Error(at+"公开构建参数格式错误")
  try{parsePrivate(k+"=x")}catch{throw Error(at+"键名无效或为保留变量")}
  if(v.trim()!==v||byteLength(v)>4096||/[\x00-\x1f\x7f-\x9f\u2028\u2029]/.test(v))throw Error(at+"值含首尾空白、控制字符或超过 4096 字节")
  values[k]=v
 }
 return values
}
function updateBatch(){
 const cfg=config(overlay.env),current=ownConfig(cfg),field=$("#cfgText"),summary=$("#batchDiff")
 const submit=modal.querySelector("button[type=submit]")
 submit.disabled=true
 try{
  const values=publicEntries(field.value,cfg)
  const added=Object.keys(values).filter(k=>!Object.hasOwn(current.values,k))
  const removed=Object.keys(current.values).filter(k=>!Object.hasOwn(values,k))
  const changed=Object.keys(values).filter(k=>Object.hasOwn(current.values,k)&&current.values[k]!==values[k])
  const changes=[["新增或覆盖",added],["修改",changed],["移除",removed]].filter(([,keys])=>keys.length)
  summary.innerHTML=changes.map(([title,keys])=>line(title,esc(keys.join("、")))).join("")||"暂无变更"
  submit.disabled=!changes.length
  return values
 }catch(err){summary.textContent=err.message}
}
function updateKeyHelp(){
 const k=normalizedKey($("#cfgName").value)
 const cfg=config(overlay.env),own=ownsKey(cfg,k),type=$("#cfgType")
 const force=secretName(k)||cfg.privateKeys?.includes(k)
 if(force)type.value="secret"
 type.disabled=!!force
 const secret=type.value==="secret",value=$("#cfgValue")
 value.type=secret?"password":"text"
 value.required=secret
 value.placeholder=secret?"输入新值，保存后不可查看":"允许空字符串"
 const note=overlay.env==="common"?Object.entries(scenes).map(([e,label])=>label+(ownsKey(config(e),k)?"已覆盖":"将继承")).join(" · "):
   hasConfig(config("common"),k)?"本环境优先，移除后恢复通用值":"仅影响"+envName[overlay.env]
 $("#cfgHelp").textContent=(k?"下发键 "+k+"　":"")+note
 $("#cfgSafety").textContent=secret?"仅在运行时注入。私密值不进入制品，旧版本中的普通值仍可见。":
    k.startsWith("BUILD_PUBLIC_")?"此值会进入构建流程，必须适合公开。":"普通值在云舟和历史中可见。API Key、密码等请使用私密配置。"
}

async function importConfig(){
 const env=editScope(),cfg=config(env),base=cfg.c,rev=S.rev,branch=app().src.branch
 const state=overlay={type:"config",act:"cfgImport",env,app:aid,base}
 const active=()=>overlay===state&&modal.open&&aid===state.app&&editScope()===env
 const title="导入"+configScopes[env]+(env==="common"?"":"配置")
 const header=source=>`<div class="between cfg-import-head"><div class="group"><strong>${esc(app().name)}</strong>
   ${tag(configScopes[env],env==="test"?"purple":env==="prod"?"blue":"green")}${tag(base)}</div>
   <small>${esc(source)}</small></div>`
 const show=(html,submit="")=>{
  dialog(title,html,submit)
  formRev=rev
  modal.classList.add("cfg-import")
  modal.querySelector("h2").id="import-title"
  modal.setAttribute("aria-labelledby","import-title")
 }
 const guide=`<div class="group">${button("copyPrompt","复制配置接入规范","Copy","sm","config")}
   <a href="/api/cli/config-kit" class="btn sm" download="cloudship-import.zip">${ic("Download")}下载脚本模板</a></div>`
 show(header(branch)+`<div role="status" class="cfg-import-wait">${ic("RefreshCw")} 正在读取项目配置…</div>`)
 try{
  const response=await fetch("/api/action",{method:"POST",headers:{"Content-Type":"application/json","X-Cloudship":"console"},
   body:JSON.stringify({action:"configImport",rev,ns,app:aid,env,base})})
  const result=await response.json()
  if(!active())return
  if(!response.ok)throw Error(result.error||"无法读取配置，请检查登录状态后重试。")
  if(result.scope!==env||S.rev!==rev)throw Error("应用或配置已变化，请重新导入。")
  state.preview=result.preview
  const keys=Object.keys(result.values).sort()
  const fresh=keys.filter(k=>!hasConfig(cfg,k))
  const updates=keys.filter(k=>hasConfig(cfg,k)&&cfg.values[k]!==result.values[k])
  const same=keys.length-fresh.length-updates.length
  const missing=result.privateKeys.filter(k=>!cfg.privateKeys?.includes(k))
  const privateNote=(missing.length?hint(`这些私密项尚未设置。请另行添加私密配置或使用「导入私密 .env」。<br><code>${missing.map(esc).join("、")}</code>`):"")+
   (result.protected.length?hint("已跳过与已有私密项同名的普通配置 · "+result.protected.map(esc).join("、"),true):"")
  const rows=[...fresh,...updates].map(k=>{
   const add=!hasConfig(cfg,k)
   return `<label class="cfg-import-row"><input type="checkbox" name="importKey" value="${esc(k)}" aria-label="${esc(k)}" ${add?"checked":""}>
    <span><code class="cfg-key">${esc(k)}</code>${k.startsWith("BUILD_PUBLIC_")?"<small>需重新构建</small>":""}</span>
    <span>${add?"—":configValue(cfg,k)}</span><span>${configValue(result,k)}</span>
    ${add?tag("新增","green"):tag(ownsKey(cfg,k)?"更新":"覆盖通用","amber")}</label>`
  }).join("")
  const context=header(result.source)
  if(!rows){
   const empty=!keys.length&&!result.protected.length&&!result.privateKeys.length
   return show(context+hint(empty?"此范围的配置清单为空。请在项目中补充公开默认值后重新导入。":
     same?`${same} 项普通配置与现有值一致，无需保存。`:"没有可导入的普通配置。")+privateNote+(empty?guide:""))
  }
  show(context+`<div class="between cfg-import-head"><strong>选择要导入的配置</strong>
    <small>新增 ${fresh.length} 项 · 变更 ${updates.length} 项${same?" · 相同 "+same+" 项已跳过":""}</small></div>
    <div class="cfg-import-list"><label class="cfg-import-row"><input type="checkbox" id="importAll" aria-label="全选可导入项">
    <span>配置键</span><span>当前值</span><span>导入值</span><span>变更</span></label>${rows}</div>`+
   privateNote+`<p class="tiny">${updates.length?"需手动勾选要覆盖的项。":""}${env==="common"?"两套环境都会继承未覆盖的通用项。":""}只保存勾选项，其余配置保持不变。保存后不会自动重启。</p>`,"导入并保存")
  selectImport()
 }catch(err){
  if(!active())return
  const message=err instanceof TypeError||err instanceof SyntaxError?"暂时无法连接云舟，请稍后重试。":err.message
  show(header(branch)+hint(esc(message),true)+
   `<div class="stack compact"><strong>首次接入</strong><p class="tiny">复制规范交给项目 AI，或下载模板并填写公开默认值。将脚本和清单一起提交到 <code>${esc(branch)}</code> 分支后重试。</p>${guide}</div>
   <div class="group">${button("cfgImport","重新读取","RefreshCw","primary sm")}</div>`)
 }
}
function selectImport(input){
 const all=$("#importAll"),items=[...modal.querySelectorAll("[name=importKey]")]
 if(input===all)for(const item of items)item.checked=all.checked
 const n=items.filter(item=>item.checked).length
 all.checked=n===items.length
 all.indeterminate=!!n&&!all.checked
 const save=modal.querySelector("[type=submit]")
 save.disabled=!n
 save.textContent=n?`导入并保存 ${n} 项`:"导入并保存"
}


function configDialog(act,id){
 const e=editScope(),cfg=config(e),common=e==="common",history=configHistory(e)
 overlay={type:"config",act,id,env:e,app:aid,base:cfg.c}
 const context=`<div class="group">${tag(configScopes[e],common?"green":e==="prod"?"blue":"purple")}<strong>${esc(app().name)}</strong>${tag("最新 "+cfg.c)}</div>`
 const note=(S.demo?hint("演示模式请只使用虚构数据。",true):"")+
   (common?hint("通用配置会同时更新测试与正式环境中未被覆盖的项。保存不会自动重启。",true):"")
 if(act==="cfgPreview"){
  dialog("模拟合并",context+`<label>项目本地键名<textarea id="localNames" spellcheck="false" autocomplete="off" placeholder="CHATGPT_API_KEY&#10;LOCAL_ONLY"></textarea></label>
  <p class="tiny">只输入键名，例如 chatgpt.apiKey。仅在浏览器内模拟运行时合并，不含公开构建项。不会读取项目文件或上传内容。</p><div id="cfgPreviewRows"></div>`)
  previewMergedKeys();return
 }
 if(act==="configView"||act==="configRestore"){
  const target=history.find(c=>c.c===id),restore=act==="configRestore"
  const next=restore&&!common?combineConfig(config("common"),ownConfig(target)):target
  const changes=restore?restoreDiff(cfg,next,history.slice(history.indexOf(target))):target.changed?.length?line("此版本变更",esc(target.changed.join("、"))):""
  const rows=configKeys(next).map(k=>`<tr>${cells(`<code>${esc(k)}</code>`,configValue(next,k),common?"通用":ownsKey(next,k)?"本环境":"继承通用")}</tr>`).join("")
  return dialog((restore?"恢复配置 ":"配置快照 ")+id,context+changes+
   table("配置键|云舟下发值|来源",rows,"此版本没有配置")+
   (target.fromCommon&&!restore?hint("此版本随通用配置更新。需要撤销时请检查通用配置历史。"):"")+
   (restore?hint(common?"恢复通用项并更新两套环境，保留各环境的覆盖项。":"仅恢复该版本的环境专属项，其余键继承最新通用配置。恢复后生成新版本，部署或重启后生效。",true):""),restore?"恢复为新版本":"")
 }
 if(act==="cfgRemove"){
  const fallback=!common&&hasConfig(config("common"),id)
  return dialog(fallback?"取消环境覆盖":"移除配置",context+line("配置键",esc(id))+note+
   hint(fallback?"移除后将使用通用配置，再次部署或重启后生效。":"移除后云舟不再提供该项，项目原有值仍可生效。若为必填项，请确认存在可用的回退值。",true),fallback?"确认取消覆盖":"确认移除")
 }
 if(act==="cfgBatch"){
  dialog("批量编辑普通配置",context+note+`<label>本范围的普通项 · 每行 KEY=VALUE<textarea class="code" name="values" id="cfgText" autocomplete="off" spellcheck="false">${esc(plainValues(ownConfig(cfg)))}</textarea></label>
  <p class="tiny">删除行会移除该项。未列出的继承项和私密项保持不变。新建同名键会覆盖通用值。不要粘贴密钥。</p>
  <div class="cfg-diff" aria-live="polite" id="batchDiff"></div>`,"保存配置")
  updateBatch();return
 }
 if(act==="cfgEdit"){
  const inherited=id&&!ownsKey(cfg,id),secret=cfg.privateKeys?.includes(id)
  const initial=secret?"":cfg.values[id]??""
  dialog(inherited?"覆盖通用配置":id?"编辑配置":"新增配置",context+note+
    `<label>配置键<input id="cfgName" autocomplete="off" spellcheck="false" required placeholder="例如 CHATGPT_API_KEY" value="${esc(id)}" ${id?"readonly":""}></label>
    <p class="tiny" id="cfgHelp"></p>
    <label>存储方式<select id="cfgType"><option value="plain">普通配置</option><option value="secret">私密配置 · 加密保存</option></select></label>
    <label>配置值<input id="cfgValue" autocomplete="new-password" spellcheck="false" value="${esc(initial)}"></label>
    <p id="cfgSafety" class="tiny"></p>`,"保存配置")
  updateKeyHelp();return
 }
 dialog("导入私密配置",context+note+
  `<label>本地 .env 文件<input id="privateFile" required type="file"></label>
  <p class="tiny">仅在浏览器中解析。每行一个 KEY=VALUE，使用 UTF-8，最多 48 KiB。只提交你勾选的项。</p>
  <div id="privatePreview" class="stack compact"></div>`,"导入并保存")
 modal.querySelector("button[type=submit]").disabled=true
}

const privateLimit=48*1024
const byteLength=value=>new TextEncoder().encode(value).length
function parsePrivate(text){
 const values=Object.create(null)
 for(const [i,s] of text.replace(/^\uFEFF/,"").split(/\r?\n/).entries()){
  if(!s.trim()||s.trimStart().startsWith("#"))continue
  const n=s.indexOf("="),k=s.slice(0,n),at="第 "+(i+1)+" 行"
  if(n<1||!/^[A-Z][A-Z0-9_]{0,63}$/.test(k)||/^(CS_|LD_|DYLD_)/.test(k)||
    ["SERVER_PORT","PATH","HOME","ENV","BASH_ENV","IFS","SHELLOPTS","BASHOPTS","JAVA_HOME","JRE_HOME",
     "JAVA_TOOL_OPTIONS","JAVA_OPTS","CATALINA_BASE","CATALINA_HOME","CATALINA_TMPDIR","CATALINA_PID",
     "CATALINA_OPTS","JDK_JAVA_OPTIONS","NODE_OPTIONS","PYTHONHOME","PYTHONPATH"].includes(k))
   throw Error(at+"键名无效或为保留变量")
  if(k in values)throw Error(at+"存在重复键")
  let v=s.slice(n+1)
  if(/^['"]|['"]$/.test(v)){
   if(v.length<2||v[0]!==v.at(-1))throw Error(at+"引号不匹配")
   v=v.slice(1,-1)
  }
  if(v!==v.trim()||/[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff\ufdd0-\ufdef\ufeff]/u.test(v)
     ||[...v].some(c=>(c.codePointAt(0)&65535)>=65534)||byteLength(v)>4096)
   throw Error(at+"含首尾空白、控制字符或值超出 4096 字节")
  values[k]=v
 }
 if(!Object.keys(values).length||Object.keys(values).length>100)throw Error("请提供 1 到 100 个键")
 // Match the controller's JSON size limit, including the space after each separator.
 if(byteLength(JSON.stringify(values))+2*Object.keys(values).length-1>privateLimit)
  throw Error("解析后的配置不能超过 48 KiB")
 return values
}
async function previewPrivate(input){
 const file=input.files[0],target=$("#privatePreview"),state=overlay
 const submit=modal.querySelector("button[type=submit]")
 state.values=null;submit.disabled=true;submit.textContent="导入并保存"
 target.replaceChildren()
 modal.querySelector(".error").textContent=""
 if(!file)return
 try{
  if(file.size>privateLimit)throw Error("请选择不超过 48 KiB 的文件")
  const bytes=await file.arrayBuffer()
  if(overlay!==state||input.files[0]!==file)return
  const values=parsePrivate(new TextDecoder("utf-8",{fatal:true,ignoreBOM:true}).decode(bytes))
  state.values=values
  const cfg=config(state.env)
  target.innerHTML=`<label class="row"><input type="checkbox" id="privateAll">全选 · ${Object.keys(values).length} 项</label>
   <div class="private-choices">${Object.keys(values).map(k=>`<label class="between check"><span class="row"><input type="checkbox" name="chosen" value="${esc(k)}"><code>${esc(k)}</code></span>${cfg.privateKeys?.includes(k)?tag("更新","amber"):k in cfg.values?tag("普通转私密","amber"):tag("新增","blue")}</label>`).join("")}</div>
   ${hint("同名键将被替换，未选键保持不变。转为私密配置后，旧版本的普通值仍明文可见。")}`
 }catch(err){
  if(overlay===state&&input.files[0]===file)
   modal.querySelector(".error").textContent=err instanceof TypeError?"无法读取文件，请检查 UTF-8 编码":err.message
 }
}
function selectPrivate(input){
 const all=$("#privateAll"), choices=[...modal.querySelectorAll("[name=chosen]")]
 if(input===all)for(const item of choices)item.checked=input.checked
 const n=choices.filter(item=>item.checked).length
 all.indeterminate=n>0&&n<choices.length
 all.checked=n===choices.length
 const submit=modal.querySelector("button[type=submit]")
 submit.disabled=!n
 submit.textContent=n?"导入并保存 "+n+" 项":"导入并保存"
}
function submitConfigDialog(fd){
 const {act,id,app,env,base}=overlay
 const data={action:"config",app,env,base}
 const cfg=config(env),own=ownConfig(cfg)
 try{
  if(act==="cfgImport"){
   const keys=fd.getAll("importKey")
   if(!overlay.preview||!keys.length)return
   return post({...data,action:"saveConfigImport",preview:overlay.preview,keys},formRev)
  }
  if(act==="configRestore"){
   data.action="restoreConfig";data.version=id
  }else if(act==="cfgRemove"){
   if(own.privateKeys.includes(id))data.removePrivate=[id]
   else{delete own.values[id];data.values=own.values}
  }else if(act==="privateImport"){
   const keys=fd.getAll("chosen")
   if(!overlay.values||!keys.length)return
   data.private=Object.fromEntries(keys.map(k=>[k,overlay.values[k]]))
  }else if(act==="cfgBatch"){
   const values=updateBatch()
   if(!values)return
   data.values=values
  }else if(act==="cfgEdit"){
   const k=normalizedKey($("#cfgName").value),v=$("#cfgValue").value
   if(!/^[A-Z][A-Z0-9_]{0,63}$/.test(k))throw Error("键名应以字母开头，最多 64 个大写字母、数字或下划线")
   if(!id&&ownsKey(cfg,k))throw Error("当前范围已存在此键，请在列表中编辑")
   if($("#cfgType").value==="secret")data.private={[k]:v}
   else data.values={...own.values,...publicEntries(k+"="+v,cfg)}
  }else return
  if(data.values)data.scopeOnly=true
  post(data,formRev)
 }catch(err){modal.querySelector(".error").textContent=err.message}
}

function githubSettings(repo){
 const found=/^git@github\.com:([a-zA-Z0-9][a-zA-Z0-9-]{0,38})\/([a-zA-Z0-9_.-]{1,100})\.git$/.exec(repo.trim())
 if(!found||[".",".."].includes(found[2]))return ""
 return `https://github.com/${found[1]}/${found[2]}/settings/keys`
}

function publicKeyBlock(meta,key,repo,bound){
 return `<input type="hidden" name="credential" value="@app">
 <input type="hidden" name="fingerprint" value="${esc(meta.fingerprint)}">
 <section class="keycard">
 <div class="between"><div class="group"><b>GitHub 仓库授权</b><span class="check-status" role="status">${tag("待检测")}</span></div>
 ${button("checkKey","重新检测","RefreshCw","link sm")}</div>
 <p class="key-message tiny" aria-live="polite"></p>
 <div class="key-values"><div class="between"><div class="group"><b>Title</b><code class="key-title">${esc(key)}-read</code></div>
 ${button("copyTitle","复制标题","Copy","sm")}</div>
 <div class="between"><div><b>Key</b>　SSH 公钥 · ${bound?"已绑定应用":"已自动生成"}</div>
 ${button("copyKey","复制公钥","Copy","sm")}</div></div>
 <textarea class="publickey" aria-label="SSH 公钥" readonly spellcheck="false" rows="2">${esc(meta.publicKey)}</textarea>
 <div class="between key-guide"><a class="key-url" target="_blank" rel="noopener noreferrer" href="${esc(githubSettings(repo))}">打开 GitHub 部署密钥设置 ${ic("ExternalLink")}</a>
 <details><summary>查看指纹</summary><code class="key-info">Ed25519 · ${esc(meta.fingerprint)}</code></details></div>
 <div class="key-help">点 <b>Add deploy key</b>，粘贴 Title 和 Key。<b>不勾选 Allow write access</b>，点 <b>Add key</b>。返回本页后自动检测。私钥仅由平台保管。</div></section>`
}
function sourceFields(a){
 const x=a?.src||{kind:"image",branch:"main"}
 return `<label>源码地址 · Git SSH<input required name="repo" placeholder="git@github.com:owner/project.git" value="${esc(x.repo)}" spellcheck="false"></label>
 <div class="grid"><label>分支<input required name="branch" value="${esc(x.branch)}"></label>
 <label>部署与打包方式<select name="kind">${Object.entries(kinds).map(([k,v])=>option(k,v,x.kind)).join("")}</select></label></div>
 <div class="repo-key stack compact" data-app="${esc(a?.id)}"></div>
 <p class="tiny">研发团队将在此仓库基础上开发。镜像需要 Dockerfile，直接部署需要 Maven 项目。</p>`
}
async function keyRequest(action,fields){
 const res=await fetch("/api/action",{method:"POST",headers:{"Content-Type":"application/json","X-Cloudship":"console"},
  body:JSON.stringify({action,...fields})})
 const out=await res.json()
 if(!res.ok)throw Error(out.error||"请求失败，请重试")
 return out
}
function activeSource(){
 return modal.open?modal.querySelector("form:has(.repo-key)"):$("#source")
}
function setupKeys(form,delay=400){
 const wrap=form.querySelector(".repo-key"), submit=form.querySelector('[type="submit"]')
 const a=get("apps",wrap.dataset.app)
 const key=form.elements.key?.value.trim()??a?.key
 const repo=form.elements.repo.value.trim()
 const fields={ns,key,repo,app:a?.id}
 const job={fields}
 clearTimeout(wrap.job?.timer)
 wrap.job=job
 const current=()=>wrap.isConnected&&wrap.job===job&&ns===fields.ns
 submit.disabled=true
 const prompt=msg=>wrap.innerHTML=`<div class="key-prompt">${msg}</div>`
 if(!a&&key){
  const used=scoped("apps").find(item=>item.key===key)
  if(used)return prompt(`<div class="between"><span>标识已用于「${esc(used.name)}」。${used.canRefill?"可保留原密钥，重新填写应用。":"请更换应用标识。"}</span>${used.canRefill?button("refillApp","从头填写","","sm",used.id):""}</div>`)
 }
 if(!repo)return prompt("填写应用标识和 GitHub SSH 地址后，平台会自动生成此应用的公钥和私钥。")
 if(!githubSettings(repo)){
  if(!repo.startsWith("git@github.com:")&&/^git@[\w.-]+:.+\.git$/.test(repo)&&a?.src.credential!=="@app"){
   const refs=S.inventory?Object.keys(S.inventory.sources).filter(k=>S.inventory.sources[k].namespace===ns):["trade-read","repo-readonly"]
   if(refs.length){
    wrap.innerHTML=select("已有仓库授权","credential",Object.fromEntries(refs.map(k=>[k,k])),a?.src.credential)
    submit.disabled=false
    return
   }
  }
  return prompt("请从 GitHub 仓库的 Code → SSH 复制完整地址，例如 git@github.com:owner/project.git")
 }
 if(!/^[a-z][a-z0-9-]{0,29}$/.test(key||""))return prompt("请填写应用标识，以小写字母开头，可包含数字和短横线，最多 30 个字符。")
 const bound=a?.src.credential==="@app"
 if(!wrap.managed&&a&&!bound&&a.src.repo===repo&&form.id==="source"&&a.src.credential){
  wrap.innerHTML=`<input type="hidden" name="credential" value="${esc(a.src.credential)}"><div class="key-prompt between">当前授权 · ${esc(a.src.credential)}${button("switchKeys","使用应用专属密钥","","sm")}</div>`
  submit.disabled=false
  return
 }
 prompt("正在准备应用专属 SSH 密钥对…")
 async function prepare(){
  if(!current())return
  try{
   const meta=bound?a.src:await keyRequest("sourceKey",fields)
   if(!current())return
   wrap.innerHTML=publicKeyBlock(meta,key,repo,bound)
   submit.disabled=false
   checkKey(form)
  }catch(e){
   if(current())prompt(`<div class="between"><span class="key-error">${esc(e.message)}</span>${button("retryKeys","重试","","sm")}</div>`)
  }
 }
 if(bound)prepare()
 else job.timer=setTimeout(prepare,delay)
}
const keyStates={
 pending:["等待授权","请在 GitHub 添加下方公钥，平台会自动重试。"],
 branch:["分支不存在","已能读取仓库，请核对分支名，空仓库需要先提交代码。"],
 repository:["仓库不可读","请核对仓库地址，并确认已将此公钥添加到该仓库。"],
 network:["连接失败","控制机暂时无法连接 GitHub，稍后自动重试。"],
 host:["主机校验失败","请管理员核对 GitHub 主机指纹。"],
 unavailable:["检测不可用","请管理员检查控制机的 Git 和 SSH 环境。"],
 unknown:["检测未通过","请核对仓库地址、GitHub 授权和网络后重试。"],
 demo:["演示模式","演示模式不会连接 GitHub，请在真实环境中验证。"]
}
async function checkKey(form,force=false){
 const wrap=form?.querySelector(".repo-key"),job=wrap?.job,card=wrap?.querySelector(".keycard")
 if(!card||!job||document.hidden||activeSource()!==form||(!force&&job.ready))return
 if(job.checking){if(force)job.again=true;return}
 clearTimeout(job.timer)
 const branch=form.elements.branch.value.trim()
 const status=card.querySelector(".check-status"), message=card.querySelector(".key-message")
 const show=(title,desc,color="amber")=>{status.innerHTML=tag(title,color);message.textContent=desc}
 if(!branch)return show("等待分支","请填写要检测的分支。")
 const retry=card.querySelector('[data-act="checkKey"]')
 job.checking=true;job.ready=false;retry.disabled=true
 if(!job.attempts||force)show("检测中","正在用此应用的密钥读取远端分支…","blue")
 try{
  const out=await keyRequest("sourceCheck",{...job.fields,branch,fingerprint:form.elements.fingerprint.value})
  if(!card.isConnected||job!==wrap.job||branch!==form.elements.branch.value.trim())return
  job.ready=out.state==="ready"
  if(job.ready)show("授权成功",`${branch} 分支可读 · 最新提交 ${out.commit.slice(0,8)}`,"green")
  else show(...(keyStates[out.state]||keyStates.unknown))
  job.attempts=(job.attempts||0)+1
  if(["pending","repository","network","branch"].includes(out.state)&&job.attempts<30){
   job.timer=setTimeout(()=>checkKey(form),out.state==="network"?25000:12000)
  }
 }catch(e){
  if(card.isConnected&&job===wrap.job)show("检测失败",e.message,"red")
 }finally{
  retry.disabled=false;job.checking=false
  if(job.again&&wrap.job===job){job.again=false;checkKey(form,true)}
 }
}
function resumeCheck(){
 const form=activeSource(),job=form?.querySelector(".repo-key")?.job
 if(job&&!document.hidden&&!job.checking&&!job.ready){
  job.attempts=0
  checkKey(form)
 }
}
window.addEventListener("focus",resumeCheck)
document.addEventListener("visibilitychange",resumeCheck)
async function copyKey(btn){
 const card=btn.closest(".keycard"),title=btn.dataset.act==="copyTitle"
 const field=card.querySelector(title?".key-title":"textarea")
 const value=title?field.textContent:field.value
 try{
  await navigator.clipboard.writeText(value)
  btn.textContent="已复制"
  setTimeout(()=>btn.innerHTML=ic("Copy")+(title?"复制标题":"复制公钥"),1800)
 }catch{
  if(title)window.getSelection().selectAllChildren(field)
  else{field.focus();field.select()}
  btn.textContent="请手动复制"
 }
}

const promptNames={auto:"全部复制",jar:"JAR",war:"WAR",image:"Docker",config:"配置"}
const promptTitles={auto:"完整接入规范",jar:"JAR 接入规范",war:"WAR 接入规范",image:"Docker 接入规范",config:"配置接入规范"}
let cliKind="auto", promptRequest=null
function promptShortcuts(){
 return `<div class="ai-tools" role="group" aria-label="复制 AI 接入规范">
 ${button("page","AI 接入","SquareTerminal","link sm","cli")}
 ${Object.entries(promptNames).map(([kind,name])=>`<button type="button" class="sm" data-act="copyPrompt" data-id="${kind}" title="复制${promptTitles[kind]}" aria-label="复制${promptTitles[kind]}">${ic("Copy")}${name}</button>`).join("")}</div>`
}
function preparePrompts(retry=false){
 if(promptRequest&&!(retry&&promptRequest.error))return promptRequest
 const request={}
 promptRequest=request
 request.ready=fetch("/api/prompts",{cache:"no-store"}).then(async res=>{
  if(!res.ok)throw Error()
  const data=await res.json()
  if(!Object.keys(promptNames).every(k=>typeof data[k]==="string"&&data[k].length))throw Error()
  request.data=data
 }).catch(()=>request.error=true).then(()=>{
  if(promptRequest!==request||page!=="cli")return
  const preview=$("#promptPreview")
  if(preview)preview.innerHTML=promptPreview()
 })
 return request
}
// Render only our headings, lines and escaped code blocks. Copy always uses the original Markdown.
function promptPreview(){
 if(promptRequest?.error)return "规范加载失败，请点击「全部复制」重试。"
 if(!promptRequest?.data)return "正在加载接入规范…"
 const source=promptRequest.data[cliKind]
 const blocks=source.split(/^```(?:json|sh|text|python)\n([\s\S]*?)\n```[ \t]*$/gm)
 const html=blocks.map((block,i)=>{
  if(i%2)return `<pre><code>${esc(block)}</code></pre>`
  return block.split("\n").filter(Boolean).map(line=>{
   const text=esc(line)
   if(line.startsWith("# "))return `<h2>${text.slice(2)}</h2>`
   if(line.startsWith("## "))return `<h3>${text.slice(3)}</h3>`
   if(line.startsWith("### "))return `<h4>${text.slice(4)}</h4>`
   if(line.startsWith("- "))return `<p class="spec-point">${text.slice(2)}</p>`
   return `<p>${text}</p>`
  }).join("")
 }).join("")
 const chapters=[...source.matchAll(/^## (.+)$/gm)]
 if(!chapters.length)return html
 const choices=chapters.map(([_,heading],i)=>option(String(i),heading,"")).join("")
 return `<div class="spec-index between"><label for="specChapter">规范目录</label>
 <select id="specChapter" aria-label="跳到规范章节"><option value="">跳到章节…</option>${choices}</select></div>`+html
}
async function copyText(value,name){
 try{
  await navigator.clipboard.writeText(value)
  if(modal.open&&overlay?.act==="cfgImport"){
   const btn=modal.querySelector("[data-act=copyPrompt]")
   if(btn)btn.innerHTML=ic("Check")+"已复制，可粘贴给项目 AI"
   return
  }
  toast("已复制"+name)
 }catch{
  if(modal.open&&overlay?.act==="cfgImport"){
   let box=modal.querySelector("textarea")
   if(!box){
    box=document.createElement("textarea")
    box.readOnly=true
    box.setAttribute("aria-label","手动复制配置接入规范")
    modal.querySelector(".dialogbody").append(box)
   }
   box.value=value;box.focus();box.select()
   return
  }
  if(modal.open||!S)return
  dialog("手动复制"+name,`<p class="muted">浏览器未允许写入剪贴板，请按 ⌘C 或 Ctrl+C 复制。</p><textarea class="code" spellcheck="false" aria-label="待复制内容" readonly>${esc(value)}</textarea>`)
  modal.querySelector("textarea").select()
 }
}
async function copyPrompt(kind){
 const request=preparePrompts(true)
 if(!request.data)await request.ready
 if(promptRequest!==request||!S)return
 if(!request.data?.[kind])return toast("获取规范失败，请刷新后重试")
 return copyText(request.data[kind],promptTitles[kind]+"，可粘贴给项目 AI")
}
function cliCommand(title,command){
 return `<div class="cli-command"><div class="between"><span>${esc(title)}</span>${button("copyCommand","复制","Copy","link sm")}</div><code>${esc(command)}</code></div>`
}
function cliPage(){
 const kind=cliKind
 const tools=`<a class="btn sm" href="/api/cli" download="cloudship.py">${ic("Download")}下载工具</a>`
 const doc=`<a class="btn" href="/api/cli/spec" download="cloudship-ai.md">${ic("FileText")}下载完整规范 .md</a>`
 const labels={...promptNames,auto:"完整规范",config:"配置接入"}
 const actions=`<div class="group cli-actions">${doc}${button("copyPrompt","全部复制","Copy","primary","auto")}</div>`
 return title("AI 接入规范",actions,"点击「全部复制」，把一份完整的改造要求复制给 AI。无需选择应用或下载工具。")+
 `<div class="cli-grid">
 <section class="panel cli-prompts">
 <div class="headd between"><div class="tabs" role="group" aria-label="选择接入方式">${Object.entries(labels).map(([k,name])=>
   `<button type="button" class="tab${kind===k?" active":""}" data-act="cliKind" data-id="${k}" aria-pressed="${kind===k}">${name}</button>`).join("")}</div>
 ${kind==="auto"?"":button("copyPrompt","复制本项","Copy","sm",kind)}</div>
 <article id="promptPreview" tabindex="0" data-key="${kind}" aria-label="规范预览">${promptPreview()}</article>
 <div class="minor">${ic("ShieldCheck")} 全部复制始终包含三种打包方式和一份标准脚本，不含应用数据或私密值。</div>
 </section>
 <div class="cli-side">
 <section class="panel cli-result"><h2>项目 AI 将交付</h2>
 <div>${ic("SlidersHorizontal")}<div><h3>配置归属清单</h3><p>程序配置随 GitHub 代码提交，动态业务参数存入数据库，云舟管理通用配置和环境配置。</p></div></div>
 <div>${ic("Package")}<div><h3>打包和部署说明</h3><p>确认兼容的 JAR、WAR 和 Docker 镜像。指定一种方式调用 <code>scripts/package</code>，本地输出到 <code>dist/cloudship/</code>。</p></div></div>
 <div>${ic("Activity")}<div><h3>上线核对表</h3><p>对照两套环境的数据库和中间件，验证干净环境启动、健康响应、日志与回滚。</p></div></div>
 </section>
 <section class="panel cli-editor">
 <div class="between"><h2>云舟托管配置</h2><a class="btn sm" href="/api/cli/config-example" download="cloudship-config.zip">${ic("Download")}合并示例</a></div>
 <p>在「应用配置」选择范围，点击「导入」调用 <code>scripts/cloudship-config</code>。只保存勾选项，私密值单独填写。</p>
 <div class="cli-tip">例如 <code>CHATGPT_API_KEY</code> 由云舟覆盖，本地模型名保持不变。可在环境页模拟合并。</div>

 </section>
 <section class="panel cli-commands"><div class="between"><h2>离线 CLI <small>可选</small></h2>${tools}</div>
 <p class="tiny">也可以下载 cloudship.py，在项目根目录用 Python 3.9+ 运行。</p>
 ${cliCommand("生成配置导入脚本和清单","python3 cloudship.py config init")}
 ${cliCommand("输出完整规范","python3 cloudship.py prompt all")}
 ${kind==="auto"?"":cliCommand("输出本项规范","python3 cloudship.py prompt "+kind)}
 ${kind==="config"?cliCommand("验证合并规则的示例","python3 cloudship.py config example"):
 kind==="auto"?"":cliCommand("生成标准打包脚本","python3 cloudship.py init "+kind)+cliCommand("检查已提交的文件","python3 cloudship.py check "+kind)}
 ${cliCommand("检查脱敏日志样本","python3 cloudship.py logs check < app.log")}
 </section></div></div>`
}

function sourcePage(){
 return `<form id="source" class="panel form stack">${sourceFields(app())}
 <div>${line("应用标识",esc(app().key))}${line("服务端口",app().port)}${line("探测路径",esc(app().path))}</div>
 <div class="ws-submit row">${app().canRefill?button("refillApp","从头填写","Pencil","sm",aid):""}
  <button type="submit" class="primary">保存构建设置</button></div></form>`
}
function jobsPage(local=false){
 const items=S.jobs.filter(j=>local?j.app===aid&&j.env===configEnv:get("apps",j.app).ns===ns)
 return panel(local?"发布记录":"任务记录",table("任务|环境|版本|成功 / 目标|状态|开始时间|耗时|",items.map(j=>row("job",j.id,
 `<strong>${actions[j.action]}</strong><small>${esc(get("apps",j.app).name)} · ${j.id.slice(0,7)}</small>`,envTag(j.env),
 esc(j.version||[...new Set(j.targets.map(t=>t.v))].join(", ")),j.targets.length?j.targets.filter(t=>t.status==="success").length+" / "+j.targets.length:"—",status(j.status),time(j.time),
 (j.end?Math.max(1,j.end-j.time)+" 秒":"—"),ic("ChevronRight"))).join("")))
}
function appsPage(){
 return title("应用管理",button("addApp","新建应用","Plus","primary"),`${get("namespaces",ns)?.name||""} · ${scoped("apps").length} 个应用`)+
 `<div class="panel">${table("应用|部署方式|分支|正式实例|测试实例|健康实例|",scoped("apps").map(a=>{
  const list=instances(a.id)
  return row("app",a.id,`<div class="cell">${tile("Box")}<div><strong>${esc(a.name)}</strong><small>${esc(a.key)}</small></div></div>`,
   kinds[a.src.kind],esc(a.src.branch),instances(a.id,"prod").length+" 台",instances(a.id,"test").length+" 台",
   tag(list.filter(i=>i.health==="up").length+" / "+list.length,list.every(i=>i.health==="up")?"green":"amber"),ic("ChevronRight"))
 }).join(""),"在此命名空间创建你的第一个应用")}</div>`
}
function hostUsage(h){
 if(h.env==="pending")return envTag("pending")
 const used=["test","prod"].filter(e=>S.apps.some(a=>a.ns===h.ns&&a.servers?.[e]?.includes(h.id)))
 return used.length?used.map(envTag).join(" "):tag("未分配")
}
function hostsPage(){
 return title("服务器",button("addHost","接入服务器","Plus","primary"))+
 `<div class="panel">${table("服务器|应用环境|云账号 / 地域|探测|CPU|内存|磁盘|应用|最后采集|",scoped("hosts").map(h=>row("host",h.id,hostCell(h),hostUsage(h),h.account?accountLabel(h.account)+"<small>"+(h.product==="swas"?"轻量 · ":"")+esc(h.region)+"</small>":"手动接入",h.missing?tag("云端缺失","red"):h.account&&h.address!==h.cloudAddress?tag("地址变化","amber"):h.cloudState&&h.cloudState.toLowerCase()!=="running"?tag(h.cloudState,"amber"):h.env==="pending"?tag("未探测"):h.stats.cpu!=null?tag("在线","green"):tag("未连通","amber"),
 usage(h.stats.cpu),usage(h.stats.memory,"mem"),usage(h.stats.disk),S.instances.filter(i=>i.host===h.id).length,ago(h.last),h.env==="pending"&&!h.missing?button("claim","接入","","sm",h.id):ic("ChevronRight"))).join(""),"尚未接入服务器")}</div>`
}
function spacesPage(){
 return title("命名空间",button("addSpace","创建命名空间","Plus","primary"))+
 `<div class="panel">${table("名称|标识|应用|服务器|中间件|域名|云账号|",S.namespaces.map(n=>row("space",n.id,`<strong>${esc(n.name)}</strong>`,esc(n.id),
 ...["apps","hosts","middleware","domains","accounts"].map(key=>S[key].filter(x=>x.ns===n.id).length),n.id===ns?tag("当前空间","blue"):"切换空间")).join(""),"先创建命名空间，再接入服务器和应用")}</div>`
}
function midStatus(x){
 if(!x.product)return tag("已登记")
 if(x.operation)return tag(({install:"安装中",check:"检测中",stop:"停止中",start:"启动中"})[x.operation],"blue")
 return x.status==="running"?tag("运行中","green"):x.status==="stopped"?tag("已停止"):status(x.status)
}
function middlewarePage(){
 const list=scoped("middleware")
 const actions=`<div class="group">${button("registerMiddleware","登记已有")}${button("addMiddleware","安装中间件","Plus","primary")}</div>`
 return title("中间件",actions,"集中管理 Redis、MySQL 和 PostgreSQL。按目标服务器的系统和架构自动安装。")+
 `<div class="panel">${table("中间件|目标服务器|环境|本机端口|最近状态|更新时间|操作",list.map(x=>{
  const target=host(x.host)
  const control=x.managed?(x.status==="stopped"?button("midStart","启动","","link",x.id):button("midStop","停止","","link",x.id)):""
  const manage=x.operation||target.middlewareAccess.error?"":button("midCheck","检测","","link",x.id)+control
  const info=x.product?`<div class="group">${manage}${button("midInfo","详情","","link",x.id)}</div>`:button("host","服务器详情","","link",x.host)
  return `<tr>${cells(`<div class="cell">${tile("Database")}<div><strong>${esc(x.name)}</strong><small>${esc(x.version||x.kind)}</small></div></div>`,hostCell(target),envTag(x.env),x.port||"—",midStatus(x),time(x.updated),info)}</tr>`
 }).join(""),"暂无中间件，点击「安装中间件」开始部署")}</div>`
}
function midDialog(selected=""){
 const targets=scoped("hosts").filter(h=>h.env!=="pending")
 if(!targets.length)return dialog("安装中间件",hint("请先在当前空间接入一台服务器。")+button("page","前往服务器","Server","primary","hosts"))
 const options=Object.fromEntries(targets.map(h=>[h.id,h.name+" · "+h.address]))
 const products=Object.fromEntries(Object.entries(S.middlewareCatalog).map(([key,c])=>[key,c.name]))
 overlay={action:"middlewareOperation",id:""}
 dialog("安装中间件",`<input type="hidden" name="operation" value="install">
 ${select("目标服务器","host",{"":"请选择服务器",...options},selected||(targets.length===1?targets[0].id:""))}
 ${select("中间件","product",{"":"请选择中间件",...products})}
 <div><label for="midVersion">版本号</label><div class="mid-version"><input id="midVersion" name="version" placeholder="选择或输入数字版本号" required maxlength="15" autocomplete="off" list="midOptions"><datalist id="midOptions"></datalist>${button("midLatest","查询最新","RefreshCw")}</div></div>
 <div id="midSummary"></div><div id="midHint"></div>`,"安装并启动")
 midUpdate()
}
function midOptions(versions){
 $("#midOptions").innerHTML=[...new Set(versions)].map(v=>option(v,v)).join("")
}
function midUpdate(change){
 const form=$("#dialog")
 if(!form||!$("#midVersion"))return
 const {host:server,product,version}=form.elements
 if(change==="host")product.value=""
 const h=host(server.value),c=S.middlewareCatalog[product.value],access=h?.middlewareAccess
 if(change){
  version.value=""
  midOptions(c?.versions||[])
  form.querySelector(".error").textContent=""
 }
 const querying=!!form.dataset.querying
 product.disabled=!h||querying
 server.disabled=querying
 version.disabled=!c||querying
 form.querySelector('[data-act="midLatest"]').disabled=!c||querying
 const item=h&&c&&scoped("middleware").find(x=>x.host===h.id&&x.product===product.value)
 const problem=access?.error||(item?.managed||item?.operation?"这台服务器已有关联实例，请在中间件列表中管理。":item?.status==="unknown"?"上次操作中断，请先检测该实例。":"")
 form.querySelector('[type="submit"]').disabled=!!problem||!h||!c||!version.value.trim()||querying
 const path=(access?.root||"/var/lib/cloudship-mid")+"/"+(c?product.value:"")
 $("#midSummary").innerHTML=line("固定目录",`<code>${esc(path)}</code>`)+(c?line("本机连接",`127.0.0.1:${c.port}`):"")
 const note=S.demo?"演示模式使用模拟版本和实例，不会连接目标机。":access?.local?"使用独立的中间件账号。端口仅绑定本机，初始密码保存在安装目录的 password 文件中。":"目标机需运行 Docker。自动适配 Linux 和 macOS，使用 x86_64 或 ARM64 镜像，端口仅绑定本机。"
 $("#midHint").innerHTML=hint(esc(problem||note),!!problem)
}
async function midLatest(btn){
 const form=btn.form,key=form.elements.product.value
 if(!key)return
 const label=btn.innerHTML
 form.dataset.querying="1"
 btn.textContent="查询中…"
 form.querySelector(".error").textContent=""
 midUpdate()
 try{
  const r=await fetch("/api/action",{method:"POST",headers:{"Content-Type":"application/json","X-Cloudship":"console"},
   body:JSON.stringify({action:"middlewareVersions",product:key,ns})})
  const out=await r.json()
  if(!r.ok)throw Error(out.error||"查询失败，请手动输入版本号")
  if(!form.isConnected)return
  midOptions([out.latest,...out.versions,...S.middlewareCatalog[key].versions])
  form.elements.version.value=out.latest
 }catch(err){form.querySelector(".error").textContent=err.message}
 finally{
  delete form.dataset.querying
  btn.innerHTML=label
  if(form.isConnected)midUpdate()
 }
}
function midInfo(id,refresh=false){
 const x=get("middleware",id)
 if(!x||x.ns!==ns)return close()
 const c=S.middlewareCatalog[x.product],h=host(x.host)
 overlay={type:"middleware",id}
 const prev=modal.querySelector("pre"),atEnd=!prev||prev.scrollHeight-prev.scrollTop-prev.clientHeight<8
 dialog("中间件详情",`<div class="between"><h2>${esc(x.kind)} ${esc(x.version)}</h2>${midStatus(x)}</div>
 <div>${line("目标服务器",esc(h.name)+" · "+esc(h.address))}${line("环境",envTag(x.env))}${line("系统与架构",esc(x.platform||"待检测"))}
 ${line("容器",esc("cloudship-mid-"+x.product))}${line("安装目录",`<code>${esc(x.path)}</code>`)}
 ${line("本机连接","127.0.0.1:"+x.port)}${line("默认账号",esc(c.user))}${line("初始密码文件",`<code>${esc(x.path)}/password</code>`)}</div>
 ${h.middlewareAccess.error?hint(esc(h.middlewareAccess.error),true):""}
 <h3>操作日志</h3><pre data-key="midLog" class="console mid-console">${x.events.map(e=>time(e.time)+"  "+esc(e.text)).join("\n")}</pre>`,"",true,refresh)
 const log=modal.querySelector("pre")
 if(atEnd)log.scrollTop=log.scrollHeight
}
function auditPage(){
 return panel("操作日志",table("时间|动作|内容|操作者",scoped("audit").map(x=>`<tr>${cells(time(x.time),esc(x.action),esc(x.detail),esc(x.actor||(S.signedIn?"admin":"本机管理员")))}</tr>`).join("")),button("page","查看部署任务","History","link","jobs"))
}
function docsPage(){
 return title("接入指南")+`<div class="panel form stack">${hint(S.demo?"当前为演示模式。构建、主机数据和发布均为模拟，不会连接真实服务器。":"当前为真实 SSH 模式。任务会更改已登记的服务器。",!S.demo)}
 <h3>1　登记资源</h3><p>默认在控制台所在服务器构建，无需登记构建机。先接入测试服务器，安排正式发布时再选择生产服务器。</p>
 <h3>2　创建应用并构建</h3><p>选择容器镜像、JAR 或 WAR。填写应用标识、GitHub SSH 地址和分支，平台自动生成密钥对。在仓库 Settings → Deploy keys → Add deploy key 粘贴公钥，保持只读，点击 Add key。返回本页自动检测，确认后自行保存应用。再点应用右上角的环境卡片，选择「＋ 添加服务器」。已添加的机器会自动隐藏，添加到哪个环境，就用于哪个环境。未部署的服务器可直接移至另一环境。</p>
 <h3>3　从需求到验收</h3><p>在「AI 研发成员」中配置团队。进入应用，勾选需求加入开发池，确认范围后生成产品和技术方案。可以提交修改意见，确认方案后再开始编码。开发完成会自动部署到测试环境，提交新的开发意见后会再次开发和部署。也可从「测试」直接将当前分支部署到全部测试服务器，独立于需求和正式发布。</p>
 <h3>4　正式发布</h3><p>在「测试」中人工验收，通过后到「发布」选择生产服务器并确认。每台连续两次验活通过才继续。正式发布复用已验收的版本，里程碑发布会升级大版本。制品库展示最近 10 个正式制品，最多可回滚前 5 个版本。</p>
 <div class="group">${button("page","AI 接入规范","SquareTerminal","primary","cli")}${[["guide","启动说明"],["design","架构设计"],["spec","打包与部署规范"]].map(([p,n])=>`<a target="_blank" href="/${p}" class="btn">${ic("BookOpen")}${n}</a>`).join("")}</div></div>`
}
function dialog(title,html,submit="",drawer=false,refresh=false){
 if(!refresh)formRev=S.rev
 if(!refresh)modal.className=drawer?"drawer":""
 const scroll=refresh?modal.scrollTop:0
 const markup=`<form id="dialog"><div class="dialoghead between"><h2>${esc(title)}</h2>${iconBtn("close","X","关闭")}</div>
 <div class="dialogbody stack">${html}</div><div class="error" role="alert"></div>
 ${submit?`<div class="actions row">${button("close","取消")}<button type="submit" class="primary">${esc(submit)}</button></div>`:""}</form>`
 if(refresh)updateHTML(modal,markup,true)
 else modal.innerHTML=markup
 if(!modal.open)modal.showModal()
 if(!refresh)modal.scrollTop=scroll
}
function hostDrawer(id,refresh=false){
 const h=host(id), s=h.stats, list=S.instances.filter(i=>i.host===id)
 const detail=Workspace.machine(id)
 overlay={type:"host",id}
 dialog("服务器详情",`<div class="between">${hostCell(h)}${hostUsage(h)}</div>
 ${h.account?"<div>"+line("云账号",accountLabel(h.account))+line("产品",h.product==="swas"?"轻量应用服务器":"云服务器")+line("实例 ID",esc(h.cloudId))+line("云端状态",esc(h.missing?"未找到":h.cloudState))+line("云端 IP",esc(h.cloudAddress))+"</div>":""}
 ${h.deployError?hint(esc(h.deployError),true):""}
 <div class="metrics">${[["CPU","cpu"],["内存","memory"],["磁盘","disk"]].map(([l,k])=>`<div class="metric">${measure(l,s[k],"%")}${s[k]!=null?`<small>${k==="cpu"?s.cores+" 核":s[k==="memory"?"ramGB":"totalGB"]+" GB"}</small>`:""}</div>`).join("")}</div>
 ${detail}
 <div>${line("一分钟负载",s.load??"—")}${line("最后采集",ago(h.last))}</div>
 <div><h3>资源使用率</h3><div class="legend"><span style="color:#4277f6">● CPU</span><span style="color:#9576e8">● 内存</span><span class="muted">0–100% · 最近 ${h.samples.length} 次采样</span></div>${trend(h.samples,"prod",true)}</div>
 ${h.middlewareAccess.error?"":button("addMiddleware","安装中间件","Database","",h.id)}
 <h3>运行应用 · ${list.length}</h3>${list.map(i=>{
  const a=get("apps",i.app), st=i.stats
  return `<div class="panel" style="padding:15px"><div class="between">${button("app",a.name,"Box","link",a.id)}${envTag(instanceEnv(i))}${status(i.health)}</div>
  ${line("实测 / 部署记录",`${esc(i.observed||"—")} / ${esc(i.v)}`)}${line("实测 / 目标配置",`${esc(i.config||"—")} / ${i.c}`)}${line("探测地址",`127.0.0.1:${a.port}${esc(a.path)}`)}
  ${line("近 1 分钟 QPS",st.rps??"—")}${line("近 1 分钟 P95",st.p95==null?"—":st.p95+" ms")}${line("错误率",st.errors==null?"—":Number(st.errors.toFixed(2))+"%")}${line("运行时间",st.uptime==null?"—":Math.floor(st.uptime/60)+" 分钟")}
  ${line("最近探测",ago(i.checked))}</div>`
 }).join("")}`, "", true,refresh)
}
function jobDrawer(id,refresh=false){
 const j=get("jobs",id)
 overlay={type:"job",id}
 const a=get("apps",j.app)
 dialog(j.branchTest?"无需求部署":actions[j.action],`<div class="between"><div class="row"><h2>${esc(a.name)}</h2>${envTag(j.env)}</div>${status(j.status)}</div>
 ${S.demo?hint("演示任务 · 所有构建和执行结果均为模拟数据。"):""}
 <div>${line("任务编号",j.id)}${line("开始时间",time(j.time))}${j.version?line("版本",esc(j.version)+(j.milestone?"　"+tag("里程碑","purple"):"")):""}${j.config?line("配置版本",esc(j.config)):""}${line("操作说明",esc(j.note)||"—")}</div>
 <div class="drawer-flow">${flow(j,j.env)}<div class="tiny">${queueNote(j)}</div></div>
 ${j.targets.length?`<h3>逐台执行结果</h3><div>${j.targets.map(t=>line(esc(host(t.host).name),`<span class="group">${esc(t.v)} / ${esc(t.c)} ${status(t.status)} ${t.status==="success"&&[t.v,t.before?.v].filter(Boolean).every(v=>version(v,a)&&!version(v,a).expired)?`<a href="/api/script?job=${j.id}&host=${t.host}" download>脚本</a>`:""}</span>`)).join("")}</div>`:""}
 <h3>任务日志</h3><pre class="console" data-key="log">${j.events.map(x=>new Date(x.time*1000).toTimeString().slice(0,8)+"  "+esc(x.text)).join("\n")||"等待执行…"}</pre>`, "",true,refresh)
}
function artifactDrawer(v){
 const b=artifact(v)
 dialog("制品详情",`<div class="between"><div class="row"><h2>${esc(b.v)}</h2>${b.milestone?tag("里程碑","purple"):""}</div>${artifactStatus(b)}</div><div>
 ${line("首次发布时间",time(b.time))}${line("发布来源",b.direct?"分支直接构建":"测试包 "+esc(b.source))}
 ${b.buildConfig?line("构建时配置",esc(envName[b.buildEnv])+" · "+esc(b.buildConfig)):""}
 ${line("源码地址",esc(b.src.repo))}${line("分支",esc(b.src.branch))}${line("提交号",`<code>${b.commit}</code>`)}${line("制品类型",kinds[b.kind])}${line("SHA-256",`<code>${b.digest}</code>`)}
 ${b.image?line("镜像 ID",`<code>${b.image}</code>`):""}${line("发布说明",esc(b.note)||"—")}</div>
 ${app().window.includes(v)?button("publish","补发此制品","Rocket","primary",v):hint("已超出可补发范围，仅供追溯。")}`,"",true)
}
const providers={aliyun:"阿里云",tencent:"腾讯云"}
const accountLabel=id=>esc(get("accounts",id)?.name||"—")
function accountsPage(){
 return title("云账号",button("addAccount","接入云账号","Plus","primary"),"按地域自动同步云服务器，约每 15 分钟更新一次")+
 `<div class="panel">${table("云账号|授权引用|地域|已关联|最近同步|",scoped("accounts").map(a=>`<tr>${cells(`<strong>${esc(a.name)}</strong><small>${providers[a.provider]}</small>`,esc(a.profile),esc(a.regions.join(", ")),
 scoped("hosts").filter(h=>h.account===a.id).length+" 台 · "+scoped("domains").filter(d=>Object.values(d.accounts).includes(a.id)).length+" 个域名",a.error?`<span class="tag red">${esc(a.error)}</span>`:a.last?time(a.last):"同步中",
 button("sync","同步","RefreshCw","sm",a.id))}</tr>`).join(""),"尚未绑定账号")}</div>
 <div style="margin-top:16px">${hint("通过本地 CLI 的只读授权配置发现云主机，不保存访问密钥。同步后到服务器页确认环境与 SSH 别名。"+(S.demo?" 演示模式每个地域模拟两台服务器。":""))}</div>`
}
function domainsPage(){
 return title("域名管理",button("addDomain","登记域名","Plus","primary"),"管理账号和应用归属，不修改云端 DNS 解析")+
 `<div class="panel">${table("域名|阿里云账号|腾讯云账号|关联应用|",scoped("domains").map(d=>row("addDomain",d.id,`<strong>${esc(d.name)}</strong>`,accountLabel(d.accounts.aliyun),accountLabel(d.accounts.tencent),esc(get("apps",d.app)?.name||"—"),ic("Pencil"))).join(""),"当前空间没有登记域名")}</div>`
}
const input=(label,key,value="",placeholder="",attrs="required")=>`<label>${esc(label)}<input ${attrs} name="${key}" value="${esc(value)}" placeholder="${esc(placeholder)}"></label>`
const select=(label,key,items,selected="")=>`<label>${esc(label)}<select name="${key}">${Object.entries(items).map(([k,v])=>option(k,v,selected)).join("")}</select></label>`
const choices=arr=>Object.fromEntries(arr.map(x=>[x.id,x.name]))
function registration(action,id){
 if(!ns&&action!=="namespace")return registration("namespace","")
 overlay={action,id}
 const name=input("名称","name")
 const identifier=(label,k)=>input(label,k,"","小写字母、数字、短横线",'required pattern="[a-z][a-z0-9\\-]{0,29}"')
 const alias=identifier("SSH 别名","name")
 if(action==="namespace")return dialog("创建命名空间",name+identifier("空间标识","ns"),"创建并切换")
 if(action==="host")return dialog("接入服务器",alias+input("主机 IP","address","","10.0.1.11")+hint("SSH 别名和地址须与清单一致。接入后，在应用中选择测试或正式环境。"),"接入")
 if(action==="claim"){
  const h=host(id)
  return dialog("接入云主机",hint(`${esc(h.cloudName)} · ${esc(h.region)} · ${esc(h.address)}`)+input("SSH 别名","name","vm-"+id.slice(0,6)),"确认接入")
 }
 if(action==="middleware"){
  const hosts=scoped("hosts").filter(h=>h.env!=="pending")
  if(!hosts.length)return toast("请先接入同一空间的服务器")
  return dialog("登记已有中间件",name+select("类型","kind",Object.fromEntries(["MySQL","PostgreSQL","Redis","RabbitMQ","Kafka","其他"].map(x=>[x,x])))+select("所在服务器","host",choices(hosts)),"登记")
 }

 if(action==="app"||action==="refillApp"){
  const current=action==="refillApp"?get("apps",id):null
  if(action==="refillApp"&&(!current?.canRefill||current.ns!==ns))return toast("应用已使用或不在当前空间，无法从头填写")
  const draft=current&&modal.open&&$("#dialog [name=key]")?new FormData($("#dialog")):null
  const key=current?input("应用标识","key",current.key,"","required readonly"):identifier("应用标识","key")
  const notice=current?hint(`将重新填写「${esc(current.name)}」，保留原应用标识和密钥。点击「确认更新」才会保存。`):""
  dialog(current?"从头填写应用":"新建应用",`${notice}<div class="grid">${name}${key}</div>${sourceFields()}<div class="grid">${input("服务端口","port","8080","","required type=number min=1024 max=65535")}${input("活性探测路径","path","/health")}</div>`,current?"确认更新":"创建应用")
  const form=$("#dialog")
  if(current)form.querySelector(".repo-key").dataset.app=current.id
  if(draft)for(const k of ["name","repo","branch","kind","port","path"])form.elements[k].value=draft.get(k)
  return setupKeys(form)
 }
 if(action==="account")return dialog("接入云账号",name+select("云厂商","provider",providers)+input("CLI 授权配置名","profile","","trade-ali")+input("同步地域 · 英文逗号分隔","regions","cn-hangzhou")+
 hint("请使用只读账号对应的 Profile 名称。不要填写 AccessKey 或 SecretKey。接入后会自动发现并关联云主机。"),"接入并同步")
 if(action==="domain"){
  const d=get("domains",id)
  return dialog(d?"编辑域名关联":"登记域名",input("域名","name",d?.name,"api.example.com",d?"readonly":"required")+
  Object.entries(providers).map(([p,n])=>select(n+"账号",p,{"":"不关联",...choices(scoped("accounts").filter(a=>a.provider===p))},d?.accounts[p])).join("")+
  select("关联应用","app",{"":"不关联",...choices(scoped("apps"))},d?.app)+hint("可分别关联两个云账号。管理归属不会变更 DNS 记录。"),"保存")
 }
}
function targets(e,op){
 const hosts=Workspace.targetsFor(e)
 const choices=hosts.map(h=>{
  const i=instances().find(x=>x.host===h.id)
  if(op==="restart"&&!i)return ""
  const info=i?i.v+" / "+i.c:"尚未部署"
  return `<label class="check between"><span class="row"><input type="checkbox" name="hosts" value="${h.id}" ${i?"checked":""}>${esc(h.name)}</span><small>${esc(info)}</small></label>`
 }).join("")
 return `<div class="stack compact"><div class="label">目标服务器 · 从上到下逐台验活，失败即停</div>${choices||(hint("应用尚无可用的目标服务器。",true)+button("manageTargets","管理应用服务器","Plus","sm",e))}</div>`
}
function productionDialog(){
 const a=app(), b=version(a.latest)
 if(!b||!canPromote(a))return toast("请先在测试阶段完成验收")
 const tests=instances(aid,"test")
 const ready=tests.filter(i=>i.health==="up"&&i.observed===a.latest&&i.v===a.latest&&i.c===config("test").c&&i.config===i.c&&i.digest===b.digest).length
 overlay={action:"promote",env:"prod",candidate:a.latest,next:a.next}
 dialog("发布到正式环境",`<div class="between"><b>${esc(a.name)}</b>${envTag("prod")}</div>
 <div class="number-preview">
  <div class="between"><span>正式版本</span><strong>${esc(a.cursor)} <span>→</span> <output id="releaseNumber" aria-live="polite">${a.next.normal}</output></strong></div>
  <label class="row"><input name="milestone" type="checkbox">里程碑发布<small>大版本升至 ${a.next.milestone}</small></label>
 </div><div>${line("已验收版本 / 提交",esc(a.latest)+" / "+esc(b.commit.slice(0,10)))}${line("SHA-256",`<code>${esc(b.digest.slice(0,20))}…</code>`)}
 ${line("验活检查",ready+" / "+tests.length+" 台通过")}${line("正式配置",config("prod").c)}</div>
 ${targets("prod",overlay.action)}
 ${hint("将已验收的版本发布给正式用户。按顺序逐台验活，失败即停。",true)}`,"确认正式发布")
 if(!tests.length||ready!==tests.length||!$("#dialog [name=hosts]")){
  $("#dialog [type=submit]").disabled=true
  $("#dialog .error").textContent=!tests.length||ready!==tests.length?"请先检查验收版本的运行状态和配置，等待所有实例通过健康检查。":"请先为本应用添加可部署的正式服务器。"
 }
}
function deployDialog(v){
 const b=version(v)
 if(!b)return toast("包已清理，请刷新后重试")
 const pending=app().pending.includes(b.v)
 overlay={action:"deploy",env:"prod",candidate:b.v}
 dialog(pending?"核对并续发":"补发正式制品",`<div class="between"><b>${esc(app().name)}</b>${envTag("prod")}</div>
 <div>${line("正式版本",esc(b.v))}${line("部署方式",kinds[b.kind])}${line("提交 / 配置",`${b.commit.slice(0,10)} / ${config("prod").c}`)}${line("SHA-256",`<code>${b.digest.slice(0,20)}…</code>`)}</div>
 ${targets("prod","deploy")}
 ${hint(pending?"上次发布未确认成功。请先核对实例状态，本次使用同一份包继续发布。":"使用原包和当前正式配置，版本号保持不变。逐台验活，失败即停。",true)}`,pending?"确认续发":"确认补发")
}

function rollbackChoices(){
 const selected=$("#dialog [name=version]").value
 const list=instances(aid,"prod")
 const html=list.map(i=>{
  const h=host(i.host)
  const snap=selected?i.rollbacks.find(x=>x.v===selected):i.previous
  const available=snap&&!Workspace.block(h)
  const next=available?` → ${snap.v} / ${snap.c}`:snap?" · 服务器不可用":" · 无对应快照"
  return `<label class="check between"><span class="row"><input type="checkbox" name="hosts" value="${esc(h.id)}" ${available?"checked":"disabled"}>${esc(h.name)}</span><small>${esc(i.v+" / "+i.c+next)}</small></label>`
 }).join("")
 $("#rollback-targets").innerHTML=html||hint("没有已部署的正式实例。",true)
 $("#dialog [type=submit]").disabled=!$("#rollback-targets input:enabled")
}
function restartDialog(op,e){
 overlay={action:op,env:e}
 const header=`<div class="between"><b>${esc(app().name)}</b>${envTag(e)}</div>`
 if(op==="rollback"){
  const list=instances(aid,"prod")
  const choices={"":"上一次成功快照 · 按各机恢复"}
  for(const v of app().window){
   const n=list.filter(i=>i.rollbacks.some(x=>x.v===v)).length
   if(n)choices[v]=`${v} · ${n} 台有快照`
  }
  dialog("正式环境回滚",header+select("回滚目标","version",choices)+
   `<div class="stack compact"><b>逐台恢复版本和对应配置</b><div class="stack compact" id="rollback-targets"></div></div>`+
   hint("每台机器只允许恢复实际运行成功的版本。逐台验活，失败即停。数据库变更不会自动撤销。",true),"确认回滚")
  rollbackChoices()
 }else dialog("应用配置并重启",header+targets(e,op)+
  hint(`保留各机当前版本，逐台应用 ${config(e).c} 并重启。单机服务会短暂中断。`,true),"确认重启")
}
async function load(force=false,keepEdits=true){
 const seq=++loaded
 const res=await fetch("/api/state",{headers:!force&&stateTag?{"If-None-Match":stateTag}:{}})
 if(seq!==loaded)return
 if(res.status===304)return
 if(res.status===401)return signIn((await res.json()).setup)
 if(!res.ok)throw Error("控制台连接失败")
 const data=await res.json()
 if(seq!==loaded)return
 // Cloud inventory refreshes can advance the revision while the user is in GitHub.
 if(modal.open&&formRev===S.rev){
  const sameApp=overlay?.action==="refillApp"&&JSON.stringify(get("apps",overlay.id))===
   JSON.stringify(data.apps.find(a=>a.id===overlay.id))
  if(overlay?.action==="app"||sameApp)formRev=data.rev
 }
 stateTag=res.headers.get("ETag")||""
 S=data;render(keepEdits)
 if(modal.open&&overlay?.type==="job")jobDrawer(overlay.id,true)
 if(modal.open&&overlay?.type==="host")hostDrawer(overlay.id,true)
 if(modal.open&&overlay?.type==="middleware")midInfo(overlay.id,true)
}
function close(){modal.close();modal.removeAttribute("aria-labelledby");modal.replaceChildren();overlay=null}
function changeNS(id){ns=id;page=["cli","team"].includes(page)?page:"apps";aid=null;tab="issues";render()}
async function post(data,rev=S.rev){
 if(inFlight)return
 inFlight=true
 try{
  const res=await fetch("/api/action",{method:"POST",headers:{"Content-Type":"application/json","X-Cloudship":"console"},body:JSON.stringify({rev,ns,...data})})
  const out=await res.json()
  if(!res.ok)throw Error(out.error)
  close()
  if(data.action==="app"||data.action==="refillApp"){
   aid=out.id;page="app";tab="issues";Workspace.dismiss()
  }
  if(out.job){Workspace.dismiss();tab=data.env==="prod"?"release":"test";configEnv=data.env}
  await load(true,false)
  if(out.job)return jobDrawer(out.job)
  if(out.middleware)return midInfo(out.middleware)
  if(data.action==="namespace")changeNS(out.id)
  if(["app","refillApp"].includes(data.action)&&data.credential==="@app")Workspace.tool("source")
  if(data.action==="source")Workspace.syncTool(true)
  if(out.sync)setTimeout(()=>load(true),600)
  if(data.action==="moveAppServers"){
   Workspace.tool("runtime",data.env==="prod"?"test":"prod")
   return toast("已移至"+envName[configEnv]+" · 未执行部署")
  }
  if(data.action==="addAppServers"||data.action==="removeAppServers")return toast(data.action==="addAppServers"?"已添加到"+envName[data.env]+" · 未执行部署":"已从应用移出")
  toast(out.sync?"已发起云资源同步":["config","restoreConfig","saveConfigImport"].includes(data.action)?"新配置版本已保存，部署或重启后生效":"已保存")
 }catch(e){
  if(modal.open)modal.querySelector(".error").textContent=e.message
  else toast(e.message)
 }finally{inFlight=false}
}
document.addEventListener("submit",e=>{
 e.preventDefault()
 const form=e.target, fd=new FormData(form), data=Object.fromEntries(fd)
 if(form.querySelector(".repo-key")&&!data.credential){
  form.querySelector(".repo-key").scrollIntoView({block:"center"})
  return
 }
 if(form.id==="signin")return loginAction("login",data,form)
 if(form.id==="dialog"&&overlay?.action==="password")return loginAction("password",data,form)
 if(form.id==="dialog"&&overlay?.type==="config")return submitConfigDialog(fd)
 if(form.id==="dialog"&&overlay?.type==="flow")return
 if(form.id==="dialog"){
  const {action,env,id}=overlay
  data.action=action;data.id=id
  if(action==="refillApp")data.app=id
  if(env){
   data.app=aid;data.env=env;data.hosts=fd.getAll("hosts")
   if(!data.hosts.length){modal.querySelector(".error").textContent="请至少选择一台服务器";return}
   if(overlay.candidate)data.version=overlay.candidate
   if(action==="promote")data.milestone=fd.has("milestone")
  }
  post(data,formRev)

 }else if(form.id==="source")post({action:"source",app:aid,...data})
})
document.addEventListener("input",e=>{
 const t=e.target
 if(t.id==="cfgSearch")return filterConfig()
 if(t.id==="cfgName")return updateKeyHelp()
 if(t.id==="cfgText")return updateBatch()
 if(t.id==="localNames")return previewMergedKeys()
 if(t.id==="midVersion")return midUpdate()


 if(!t.form?.querySelector(".repo-key"))return
 if(t.name==="key"||t.name==="repo")setupKeys(t.form)
 if(t.name==="branch"){
  const wrap=t.form.querySelector(".repo-key"),job=wrap.job
  if(!wrap.querySelector(".keycard"))return
  clearTimeout(job.timer)
  job.ready=false;job.attempts=0
  wrap.querySelector(".check-status").innerHTML=tag("待检测")
  wrap.querySelector(".key-message").textContent=""
  job.timer=setTimeout(()=>checkKey(t.form,true),450)
 }
})
document.addEventListener("change",e=>{
 const t=e.target
 if(t.id==="specChapter"&&t.value!==""){
  const preview=$("#promptPreview"),heading=preview.querySelectorAll("h3")[Number(t.value)]
  if(heading)preview.scrollTop+=heading.getBoundingClientRect().top-t.getBoundingClientRect().bottom-18
  t.value=""
  return
 }
 if(t.id==="cfgFilter")return filterConfig()
 if(t.id==="cfgType")return updateKeyHelp()
 if(t.id==="importAll"||t.name==="importKey")return selectImport(t)
 if(t.id==="privateFile")return previewPrivate(t)
 if(t.id==="privateAll"||t.name==="chosen")return selectPrivate(t)
 if(t.form?.id==="dialog"&&$("#midVersion"))return midUpdate(t.name==="version"?null:t.name)
 if(t.id==="ns"){if(t.value==="+"){t.value=ns||"+";registration("namespace")}else changeNS(t.value)}
 if(t.name==="version"&&overlay?.action==="rollback")rollbackChoices()
 if(t.name==="milestone")$("#releaseNumber").textContent=overlay.next[t.checked?"milestone":"normal"]
 if(t.name==="provider")$("[name=regions]").value=t.value==="aliyun"?"cn-hangzhou":"ap-guangzhou"
})
document.addEventListener("keydown",e=>{if(e.key==="Enter"&&e.target.matches("tr[data-act]"))e.target.click()})
document.addEventListener("click",e=>{
 const btn=e.target.closest("[data-act]")
 if(!btn){if(!e.target.closest("aside"))$("aside")?.classList.remove("open");return}
 const {act,id}=btn.dataset
 if(act==="copyPrompt")return copyPrompt(id)
 if(act==="copyCommand")return copyText(btn.closest(".cli-command").querySelector("code").textContent,"命令")
 if(act==="cliKind"){cliKind=id;render();$("#promptPreview").scrollTop=0;return}
 if(act==="refillApp")return registration("refillApp",id)
 if(act==="switchKeys"){btn.closest(".repo-key").managed=true;return setupKeys(btn.form,0)}
 if(act==="retryKeys")return setupKeys(btn.form,0)
 if(act==="checkKey")return checkKey(btn.form,true)
 if(act==="copyTitle"||act==="copyKey")return copyKey(btn)
 if(act==="logout")return loginAction("logout",{})
 if(act==="password"){overlay={action:"password"};return dialog("修改管理员密码",credentials(false,true),"保存新密码")}
 if(act==="menu")return $("aside").classList.toggle("open")
 if(act==="close")return close()
 if(act==="tool")return Workspace.tool(id)
 if(act==="runtime")return Workspace.tool("runtime",id)
 if(act==="branchTest")return post({action:"branchTest",app:aid,env:"test"})
 if(act==="bind")return Workspace.chooseServers(id)
 if(act==="moveServer")return post({action:"moveAppServers",app:aid,env:configEnv,hosts:[id]})
 if(act==="unbind")return Workspace.removeServer(id)
 if(act==="metricPeriod")return Workspace.setPeriod(id)
 if(act==="manageInventory"){close();Workspace.dismiss();page="hosts";return render()}
 if(act==="manageTargets"){close();return Workspace.tool("runtime",id)}
 if(act==="closeTool")return Workspace.dismiss()
 if(act==="refresh"&&page==="app"&&tab==="issues")Issues.refresh()
 if(act==="refresh"&&(page==="team"||page==="app"&&tab!=="issues"&&tab!=="release"))Flow.refresh()
 if(act==="refresh")return load(true).catch(err=>toast(err.message))
 if(act==="page"||act==="docs"){$("aside")?.classList.remove("open");page=id||"docs";cliKind="auto";close()}
 if(act==="space")return changeNS(id)
 if(act==="app"){close();Workspace.dismiss();page="app";aid=id;tab="issues";configEnv="test"}
 if(act==="scene"){close();Workspace.dismiss();tab="release";configEnv="prod"}
 if(act==="tab"&&Object.hasOwn(tabs,id))tab=id
 if(["tab","scene","page","app","configEnv","space"].includes(act))showCommon=false
 if(act==="cfgScope"){showCommon=id==="common";if(!showCommon)configEnv=id}
 if(act==="cfgImport")return importConfig()
 if(act==="cfgCompare")return cfgCompare()
 if(act==="configEnv")configEnv=id
 if(act==="addMiddleware")return midDialog(id)
 if(act==="midLatest")return midLatest(btn)
 if(act==="midInfo")return midInfo(id)
 if(act==="midCheck"||act==="midStart")return post({action:"middlewareOperation",id,operation:act==="midCheck"?"check":"start"})
 if(act==="midStop"){
  const x=get("middleware",id)
  overlay={action:"middlewareOperation",id}
  return dialog("停止中间件",`<input type="hidden" name="operation" value="stop">`+line("服务器",esc(host(x.host).name))+line("中间件",esc(x.kind+" "+x.version))+hint("停止后相关应用将无法连接该服务，数据目录会保留。",true),"确认停止")
 }
 if(act==="host")return hostDrawer(id)
 if(act==="job")return jobDrawer(id)
 if(act==="artifact")return artifactDrawer(id)
 if(act==="deploy")return productionDialog()
 if(act==="publish")return deployDialog(id)
 if(act==="rollback"||act==="restart")return restartDialog(act,id||"prod")
 if(act==="sync")return post({action:"sync",id})
 if(["privateImport","cfgEdit","cfgRemove","cfgBatch","cfgPreview","configView","configRestore"].includes(act))return configDialog(act,id)
 const registrationNames={addHost:"host",addApp:"app",addAccount:"account",addDomain:"domain",addSpace:"namespace",registerMiddleware:"middleware",claim:"claim"}
 if(registrationNames[act])return registration(registrationNames[act],id)
 render()
})
$("#workspace-dialog").addEventListener("cancel",e=>{e.preventDefault();Workspace.dismiss()})
modal.addEventListener("cancel",e=>{if(e.defaultPrevented)return;modal.replaceChildren();overlay=null})

function credentials(setup,edit=false){
 return `${edit?"":'<label>管理员账号<input name="user" value="admin" autocomplete="username" required></label>'}
 <label>${setup?"一次性激活码":edit?"当前密码":"密码"}<input type="password" name="password" maxlength="256" autocomplete="${setup?"one-time-code":"current-password"}" required placeholder="${setup?"输入迁移时生成的激活码":"请输入密码"}"></label>
 ${setup||edit?'<label>新密码<input type="password" name="new" minlength="12" maxlength="256" placeholder="至少 12 位" autocomplete="new-password" required></label><label>确认新密码<input type="password" name="repeat" minlength="12" maxlength="256" autocomplete="new-password" required></label>':""}`
}
function signIn(setup){
 const existing=document.getElementById("signin")
 if(existing&&existing.dataset.mode===String(setup))return
 close()
 Workspace.dismiss()
 if(typeof Issues!=="undefined")Issues.reset()
 if(typeof Flow!=="undefined")Flow.reset()
 showCommon=false;S=null;ns=null;aid=null;page=null;tab="issues";stateTag="";promptRequest=null;cliKind="auto"
 document.title="登录 · Cloudship 云舟"
 root.innerHTML=`<div class="login-shell"><div class="login-box">
 <div class="brand">${tile("Layers","appicon")}Cloudship</div>
 <form id="signin" class="panel stack" data-mode="${setup}">
 <div><h1>${setup?"激活管理员账号":"登录云舟"}</h1><p class="muted">${setup?"首次登录请设置新密码，激活码仅可使用一次。":"登录后管理云资源、构建和发布。"}</p></div>
 ${credentials(setup)}
 <p class="error" role="alert"></p><button type="submit" class="primary">${setup?"激活并登录":"登录"}</button>
 </form><div class="tiny">光和圆科技 · 运维管理平台</div></div></div>`
}
async function loginAction(action,data,form){
 const submit=form?.querySelector('[type="submit"]')
 if(submit)submit.disabled=true
 try{
  if("new" in data&&data.new!==data.repeat)throw Error("两次输入的新密码不一致")
  delete data.repeat
  const res=await fetch("/api/"+action,{method:"POST",headers:{"Content-Type":"application/json","X-Cloudship":"console"},body:JSON.stringify({user:"admin",...data})})
  const out=await res.json()
  if(!res.ok)throw Error(out.error||"登录失败，请稍后再试")
  if(action==="logout"){Issues.reset();location.reload();return}
  close()
  await load(true)
  if(action==="password")toast("密码已修改，其他设备需要重新登录")
 }catch(e){
  if(form)form.querySelector(".error").textContent=e.message
  else toast(e.message)
 }finally{if(submit)submit.disabled=false}
}


async function poll(){
 try{await load(!S)}catch(err){toast(err.message)}
 setTimeout(poll, S?.jobs.some(j=>j.status==="running")||S?.middleware.some(x=>x.operation)?600:5000)
}
poll()


