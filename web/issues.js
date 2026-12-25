"use strict"

// The issue board owns its data and form lifecycle independently of /api/state.
const Issues=(()=>{
 const types={feature:"需求",bug:"Bug"}
 const stages={triage:"待评估",planning:"规划中",designing:"设计中",developing:"开发中",testing:"测试中",pending_release:"待发布",published:"已上线",closed:"已关闭"}
 const historyStages={...stages,doing:"处理中",verify:"待验收",done:"已完成"}
 const stageIcons={triage:"Clock",planning:"Layers",designing:"PanelsTopLeft",developing:"CodeXml",testing:"ShieldCheck",pending_release:"Package",published:"Rocket",closed:"Archive"}
 const destinations={planning:"pool",designing:"product",developing:"dev",testing:"test",pending_release:"release"}
 const guidance={
  triage:"加入开发池后可以继续完善细节，确认范围后开始设计。",
  planning:"已加入开发池，可在池中修改内容、确认范围。",
  designing:"正在设计或评审产品方案和技术方案，可在对应方案中提交意见。",
  developing:"正在实现方案，需要调整时可在开发页提交反馈。",
  testing:"请到测试页查看自动测试和部署进度，部署成功后可验收或提交反馈。",
  pending_release:"测试验收已通过。请到发布页核对正式版本和发布进度。",
  published:"正式版本已发布。如需再次开发，可以重新打开并加入开发池。",
  closed:"此记录已关闭，重新打开后可加入开发池。"
 }
 const priorities={urgent:"紧急",high:"高",normal:"普通",low:"低"}
 const fields={app:"关联应用",priority:"优先级",owner:"负责人",title:"标题",audience:"用户",wish:"希望实现的功能",version:"出现问题的版本",steps:"复现步骤",actual:"实际结果",expected:"期望结果"}
 const defaults=()=>({q:"",kind:"",priority:"",status:"",page:1})
 const draftPrefix="cloudship.issue.draft."
 let board,filters,timer,cursor,serial=0,details=0,pooling=false
 const selected=new Set()
 const drafts=new Map()
 const label=(kind,id)=>types[kind]+" #"+id
 const appLabel=id=>id?(get("apps",id)?.name||"应用已移除"):"未关联应用"
 const url=id=>"#/"+ns+"/"+app().key+"/issues"+(id?"/"+id:"")
 const route=id=>history.replaceState(null,"",url(id))
 const icon=kind=>`<svg class="icon" aria-hidden="true" viewBox="0 0 24 24">${kind==="feature"?
   '<path d="M8.5 15.5C8.5 14 5 12.7 5 8.8a7 7 0 1 1 14 0c0 3.9-3.5 5.2-3.5 6.7zM9 19h6m-5 3h4m-2-7v-5m-2-2 2 2 2-2"/>':
   '<rect x="6" y="7" width="12" height="14" rx="6"/><path d="M9 7V6a3 3 0 0 1 6 0v1M7 9 3 6m14 3 4-3M6 13H2m16 0h4M7 17l-4 3m14-3 4 3M12 12v8"/>'}</svg>`
 const btn=(act,body,style="",value="",attrs="")=>`<button type="button" class="${style}" data-issue="${act}" data-value="${esc(value)}" ${attrs}>${body}</button>`
 const options=(items,sel)=>Object.entries(items).map(([v,k])=>option(v,k,sel)).join("")
 const stage=s=>`<span class="is-stage is-${s}">${ic(stageIcons[s])}${stages[s]}</span>`
 const priority=p=>`<span class="is-priority is-${p}"><i aria-hidden="true"></i>${priorities[p]}</span>`

 async function api(action,params={}){
  const res=await fetch("/api/issues",{method:"POST",headers:{"Content-Type":"application/json","X-Cloudship":"console"},
   body:JSON.stringify({...params,ns,action,app:aid})}).catch(()=>{throw Error("网络连接失败，请检查后重试")})
  if(res.status===401){load(true).catch(()=>{});throw Error("登录已失效，请重新登录")}
  const data=await res.json().catch(()=>{throw Error("服务暂时不可用，请稍后重试")})
  if(!res.ok)throw Object.assign(Error(data.error||"操作失败，请重试"),{status:res.status})
  return data
 }
 function reset(){
  clearTimeout(timer);serial++;details++;board=null;selected.clear();drafts.clear()
  try{for(const key of Object.keys(sessionStorage))if(key.startsWith(draftPrefix))sessionStorage.removeItem(key)}catch{}
 }
 function mount(){
  const el=$("#issue-board")
  if(el===board){
   if(el&&cursor!==S.issueCursor){
    cursor=S.issueCursor
    refresh()
    syncDetail()
   }
   return
  }
  cursor=S.issueCursor
  selected.clear();clearTimeout(timer);serial++;details++
  board=el
  if(!el)return
  const linkedId=location.hash.startsWith(url()+"/")?Number(location.hash.split("/")[4]):0
  filters=defaults()
  board.innerHTML=`<div class="is-head between"><div><h2>需求与 Bug</h2>
    <p>勾选记录加入开发池，状态随研发进度自动更新。</p></div>
    <div class="row">${btn("new",icon("bug")+"报告 Bug","is-report","bug")}
    ${btn("new",ic("Plus")+"新建需求","primary","feature")}</div></div>
   <section class="panel"><div id="is-tools"></div><div id="is-tabs" class="is-tabs" aria-label="按状态筛选"></div>
    <div id="is-list" aria-live="polite" aria-busy="true"><div class="is-empty">正在加载…</div></div></section>
    <div id="is-batch" class="between" hidden><div class="row"><strong id="is-count" role="status"></strong>${btn("deselect","取消选择","link")}</div>
     ${btn("pool","加入开发池"+ic("ArrowRight"),"primary")}</div>`
  controls();route();refresh()
  if(Number.isSafeInteger(linkedId)&&linkedId>0)read(linkedId)
 }
 function controls(){
  $("#is-tools").innerHTML=`<div class="is-tools">
    <div class="is-search">${ic("Search")}<input type="search" aria-label="搜索需求和 Bug" maxlength="120" placeholder="搜索编号、标题、用户或版本" value="${esc(filters.q)}" data-filter="q"></div>
    <select aria-label="筛选类型" data-filter="kind">${options({"":"全部类型",...types},filters.kind)}</select>
    <select aria-label="筛选优先级" data-filter="priority">${options({"":"全部优先级",...priorities},filters.priority)}</select>
    ${btn("clear",ic("RotateCcw"),"plain","","title=\"清除筛选\" aria-label=\"清除筛选\"")}</div>`
 }
 function stageFilters(counts){
  updateHTML($("#is-tabs"),Object.entries({"":"全部",...stages}).map(([k,v])=>
   btn("status",`${v}<span>${counts[k||"all"]}</span>`,"plain",k,`aria-pressed="${k===filters.status}"`)).join(""))
 }
 function example(kind){
  const bug=kind==="bug"
  const data=bug?[["版本与用户","1.3.2 · 值班工程师"],["复现步骤","筛选失败的发布记录，翻到第 2 页"],["实际结果","列表中出现了成功的记录"],["期望结果","翻页后仍只显示失败的记录"]]:
   [["目标用户","值班工程师"],["希望实现","按应用筛选并导出发布记录"],["期望结果","导出的 CSV 只包含所选应用的记录，行数与筛选结果一致"]]
  return btn("new",`<span class="is-example-title"><span class="is-type">${icon(kind)}</span>${bug?"反馈一个问题":"提出一个需求"}<small>示例</small></span>
    <span class="is-example-lines">${data.map(([k,v])=>`<span><small>${k}</small>${v}</span>`).join("")}</span>
    <span class="is-start">${bug?"报告 Bug":"新建需求"} ${ic("ArrowRight")}</span>`,"is-example is-"+kind,kind)
 }
 function eligible(r){
  return !r.inFlow&&r.status==="triage"
 }
 function item(r){
  const aidText=r.pooled?"已在开发池":r.blocked?stages[r.status]:eligible(r)?"勾选":"重新打开后可选"
  const summary=`<span class="is-type is-${r.kind}" title="${types[r.kind]}">${icon(r.kind)}</span>
   <span class="is-summary"><strong>${esc(r.title)}</strong><small>${label(r.kind,r.id)}<i>·</i>${esc(r.audience)}${r.kind==="bug"?"<i>·</i>"+esc(r.version):""}</small></span>
   ${priority(r.priority)}${stage(r.status)}<span class="is-owner">${esc(r.owner||"未分配")}</span>
   <time title="${esc(new Date(r.updated*1000).toLocaleString())}">${ago(r.updated)}</time>${ic("ChevronRight")}`
  return `<div class="is-row" data-key="issue-${r.id}"><label class="is-check" title="${aidText}">
   <input type="checkbox" data-pick="${r.id}" aria-label="${aidText} #${r.id} ${esc(r.title)}" ${eligible(r)?"":"disabled"}></label>
   ${btn("view",summary,"is-item",r.id)}</div>`
 }
 function selection(){
  if(!board)return
  const rows=Array.from(board.querySelectorAll("[data-pick]:enabled"))
  let n=0
  for(const el of rows){
   el.checked=selected.has(Number(el.dataset.pick))
   if(el.checked)n++
  }
  const all=$("#is-select-all")
  if(all){
   all.disabled=!rows.length
   all.checked=Boolean(n&&n===rows.length)
   all.indeterminate=Boolean(n&&n<rows.length)
  }
  $("#is-count").textContent="已选 "+selected.size+" 条"
  $("#is-batch").hidden=!selected.size
 }
 async function pool(ids){
  if(pooling||!ids.length)return
  pooling=true
  const el=board
  if(modal.open){if(!canLeaveNote()){pooling=false;return}close();route()}
  const action=$("#is-batch button.primary")
  if(action)action.disabled=true
  try{
   await Flow.pool(ids)
  }catch(err){toast(err.message)}
  finally{
   pooling=false
   if(action)action.disabled=false
   if(el===board)refresh()
  }
 }
 function results(data){
  if(data.total===0){
   if(Object.keys(filters).some(k=>k!=="page"&&filters[k]))
    return `<div class="is-empty">${ic("Search")}<h2>没有匹配的记录</h2>${btn("clear","清除筛选","link")}</div>`
   return `<div class="is-intro"><h2>还没有需求或 Bug</h2><p>选择一种类型开始记录。标题会根据内容自动生成，之后也可以修改。</p>
    <div class="is-examples">${example("feature")}${example("bug")}</div></div>`
  }
  const pages=Math.ceil(data.total/25)
  return `<div class="is-row is-header"><label class="is-check" title="全选本页可加入开发池的需求"><input type="checkbox" id="is-select-all" aria-label="全选本页"></label>
   <div class="is-cols"><span>标题</span><span>优先级</span><span>状态</span><span>负责人</span><span>最近更新</span></div></div>
   ${data.rows.map(item).join("")}<div class="is-foot between"><span>共 ${data.total} 条</span>
   ${pages>1?`<div class="row">${btn("page",ic("ChevronLeft"),"sm",data.page-1,'aria-label="上一页" '+(data.page===1?"disabled":""))}
   ${data.page} / ${pages}${btn("page",ic("ChevronRight"),"sm",data.page+1,'aria-label="下一页" '+(data.page===pages?"disabled":""))}</div>`:""}</div>`
 }
 async function refresh(){
  clearTimeout(timer)
  const id=++serial,list=$("#is-list")
  if(!list)return
  list.setAttribute("aria-busy","true")
  try{
   const data=await api("list",filters)
   if(id!==serial||!list.isConnected)return
   filters.page=data.page;stageFilters(data.counts)
   for(const row of data.rows)if(!eligible(row))selected.delete(row.id)
   updateHTML(list,results(data))
   selection()
  }catch(e){
   if(id===serial)list.innerHTML=`<div class="is-empty">${esc(e.message)}${btn("retry","重新加载")}</div>`
  }finally{if(id===serial)list.setAttribute("aria-busy","false")}
 }
 function filterBy(k,value){
  filters.page=1;filters[k]=value;serial++;clearTimeout(timer)
  if(k==="q")timer=setTimeout(refresh,220)
  else refresh()
 }
 function clearFilters(){filters=defaults();controls();refresh()}
 const draftKey=kind=>draftPrefix+ns+"."+aid+"."+kind
 function remember(kind,data){
  const key=draftKey(kind)
  if(data)drafts.set(key,data)
  else drafts.delete(key)
  try{
   if(data)sessionStorage.setItem(key,JSON.stringify(data))
   else sessionStorage.removeItem(key)
  }catch{}
 }
 function restore(kind){
  const key=draftKey(kind)
  if(drafts.has(key))return drafts.get(key)
  try{return JSON.parse(sessionStorage.getItem(key))}catch{return null}
 }
 function versionOptions(saved){
  const versions=new Map()
  const add=(v,source="")=>{
   if(v&&!versions.has(v))versions.set(v,source?v+" · "+source:v)
  }
  // Use the running version, falling back to the deployment record before the next probe.
  let current=""
  for(const env of ["test","prod"]){
   const list=instances(aid,env).sort((a,b)=>b.updated-a.updated)
   for(const i of list)add(i.observed,envName[env])
   for(const i of list)add(i.v,env==="test"?"测试部署记录":"正式部署记录")
   if(env==="test")current=versions.keys().next().value||""
  }
  for(const b of app().versions)add(b.v,"历史版本")
  add(saved)
  if(!current)add("版本待确认")
  const chosen=saved||current
  const placeholder=chosen?"":'<option value="" disabled selected>测试环境未部署，请选择</option>'
  return placeholder+Array.from(versions,([v,text])=>option(v,text,chosen)).join("")
 }
 function show(content,state,cls){
  details++
  overlay={type:"issue",...state}
  modal.className="is-dialog "+cls
  modal.innerHTML=content
  modal.setAttribute("aria-labelledby","is-heading")
  if(!modal.open)modal.showModal()
  modal.scrollTop=0
 }
 const dismiss=()=>btn("dismiss",ic("X"),"plain is-close","","aria-label=\"关闭\"")
 function editor(kind,item=null,fromPool=false){
  const bug=kind==="bug",prior=item?null:restore(kind)
  const d=item||prior||{priority:"normal"}
  const requestId=item?null:(prior?.requestId||crypto.randomUUID())
  function ask(num,name,text,example,rows=0){
   const attrs=`id="is-${name}" name="${name}" required aria-describedby="is-error-${name}"`
   const control=name==="version"?`<select ${attrs}>${versionOptions(d.version)}</select>`:
    rows?`<textarea ${attrs} placeholder="${example}" maxlength="3000" rows="${rows}">${esc(d[name])}</textarea>`:
    `<input ${attrs} placeholder="${example}" maxlength="120" value="${esc(d[name])}">`
   return `<div class="is-question"><label for="is-${name}"><span>${num}</span>${text}</label>${control}
    <small class="is-validation" id="is-error-${name}"></small></div>`
  }
  const questions=bug?`<div class="is-two">
   ${ask(1,"version","哪个版本出现了问题？")}
   ${ask(2,"audience","影响了哪些用户？","例如，值班工程师")}</div>
   ${ask(3,"steps","如何复现？","1. 打开发布记录，筛选失败的任务&#10;2. 翻到第 2 页",2)}
   ${ask(4,"actual","实际结果是什么？","例如，第 2 页出现了成功的任务",2)}
   ${ask(5,"expected","期望结果是什么？","例如，翻页后仍只显示失败的任务",2)}`:
   ask(1,"audience","谁会用这个功能？","例如，需要每周汇报发布情况的值班工程师")+
   ask(2,"wish","希望实现什么功能？","例如，在发布记录中按应用筛选，一键导出 CSV 文件",3)+
   ask(3,"expected","期望结果是什么？","写出可验收的结果，例如，导出的文件只包含所选应用，行数与筛选结果一致",3)
  const heading=item?"编辑"+label(kind,item.id):"快速录入"
  const caption=item?"保存修改":bug?"提交 Bug":"创建需求"
  show(`<form id="issue-form" novalidate autocomplete="off">
   <div class="dialoghead between"><div class="row"><h2 id="is-heading">${heading}</h2><small>${esc(get("namespaces",ns).name)}</small></div>${dismiss()}</div>
   <div class="dialogbody">
    <div class="is-setup">
     ${item?"":`<div class="seg" role="group" aria-label="记录类型">${Object.entries(types).map(([k,v])=>btn("switch",icon(k)+v,k===kind?"active is-"+k:"",k,`aria-pressed="${k===kind}"`)).join("")}</div>`}
     <span class="is-app" title="${esc(app().name)}">${ic("Box")}<span>${esc(app().name)}</span></span>
    </div>
    ${prior?`<div class="is-restored between">已恢复此标签页的草稿 ${btn("discard","清空草稿","link")}</div>`:""}
    ${questions}
    <details class="is-options" ${item||d.title||d.owner||d.priority!=="normal"?"open":""}>
     <summary>${ic("ChevronRight")}更多设置 <small>标题、优先级、负责人</small></summary>
     <label>标题 <small>留空时取${bug?"实际结果":"功能描述"}首行</small><input name="title" maxlength="100" value="${esc(d.title)}"></label>
     <div class="is-two">${select("优先级","priority",priorities,d.priority)}
     <label>负责人<input name="owner" maxlength="60" value="${esc(d.owner)}" placeholder="暂不分配"></label></div>
    </details>
   </div>
   <div class="error" role="alert"></div>
   <div class="actions row"><small id="is-hint">${item?"": "标题自动生成"}</small>
    ${btn("dismiss",item?"取消":"稍后再填")}<button type="submit" class="primary" title="⌘ / Ctrl + Enter" aria-keyshortcuts="Control+Enter Meta+Enter">${caption}</button></div>
   </form>`,{mode:"edit",item,kind,requestId,fromPool},"")
  const form=$("#issue-form")
  form.addEventListener("submit",e=>{e.preventDefault();save(form)})
  form.addEventListener("input",()=>{
   overlay.dirty=true
   if(!item){
    remember(kind,{...Object.fromEntries(new FormData(form)),requestId})
    $("#is-hint").textContent="草稿已暂存"
   }
   updateTitle()
  })
  function updateTitle(){
   const el=form.elements
   el.title.placeholder=Array.from(el[bug?"actual":"wish"].value.trim().split(/\r?\n/)[0]).slice(0,100).join("")||"自动生成，可自行修改"
   for(const input of form.querySelectorAll('[aria-invalid="true"]')){
    if(input.value.trim()){
     input.removeAttribute("aria-invalid")
     $("#is-error-"+input.name).textContent=""
    }
   }
  }
  updateTitle()
  form.querySelector("[required]").focus({preventScroll:true})
 }
 function validate(form){
  let first
  for(const input of form.querySelectorAll("[required]")){
   if(!input.value.trim()){
    input.setAttribute("aria-invalid","true")
    $("#is-error-"+input.name).textContent=input.name==="version"?"请选择版本":"请填写"+fields[input.name]
    first=first||input
   }
  }
  first?.focus()
  return !first
 }
 function canLeaveNote(){
  return !modal.querySelector("[name=note]")?.value.trim()||confirm("处理说明尚未保存，要放弃吗？")
 }
 function cancel(){
  if(overlay?.busy)return
  if(overlay?.mode==="edit"&&overlay.item){
   if(overlay.dirty&&!confirm("放弃这次修改？"))return
   if(overlay.fromPool)close()
   else detail(overlay.item)
   return
  }
  if(!canLeaveNote())return
  const hadDetail=Boolean(overlay.item)
  details++
  close();route()
  if(hadDetail)refresh()
 }
 async function save(form,status){
  const o=overlay
  if(o.busy||!validate(form))return
  const {item,kind,requestId}=o,data=Object.fromEntries(new FormData(form))
  const action=o.mode==="move"?"move":item?"edit":"create"
  const payload=item?{id:item.id,revision:item.revision}:{requestId}
  if(action==="move")payload.status=status
  else payload.kind=kind
  const error=form.querySelector(".error")
  error.textContent=""
  o.busy=true
  const inputs=Array.from(form.elements).filter(c=>!c.disabled)
  inputs.forEach(c=>c.disabled=true)
  try{
   const result=await api(action,{...data,...payload})
   if(o!==overlay)return
   if(o.fromPool){
    close()
    toast("已更新开发池中的需求")
    Flow.refresh()
    return
   }
   if(action==="create"){
    remember(kind,null)
    filters=defaults()
    controls()
   }
   detail(result,action==="create"?"已创建 "+label(kind,result.id):action==="edit"?"修改已保存":"状态已更新为「"+stages[result.status]+"」")
   refresh()
  }catch(e){
   if(o!==overlay)return
   error.textContent=e.message
   if(e.status===409&&item)error.insertAdjacentHTML("beforeend"," "+btn("reload","重新加载","link",item.id))
   error.scrollIntoView({block:"center"})
  }finally{inputs.forEach(c=>c.disabled=false);o.busy=false}
 }


 async function read(id){
  const seq=++details
  try{
   const result=await api("get",{id})
   if(seq!==details||result.app!==aid)return
   if(overlay?.fromPool){
    if(result.blocked){close();toast("研发已开始，无法直接修改需求");Flow.refresh()}
    else editor(result.kind,result,true)
   }else if(board?.isConnected&&(!modal.open||overlay?.type==="issue"))detail(result)
  }catch(e){
   if(seq!==details)return
   if(modal.open)modal.querySelector(".error").textContent=e.message
   else toast(e.message)
  }
 }
 async function syncDetail(){
  const o=overlay
  const viewing=()=>o===overlay&&modal.open&&o?.type==="issue"&&o.mode==="move"&&!o.busy&&!modal.querySelector("[name=note]")?.value.trim()
  if(!viewing())return
  try{
   const r=await api("get",{id:o.item.id})
   if(viewing()&&r.app===aid&&r.revision>o.item.revision){
    const body=modal.querySelector(".dialogbody"),scroll=body.scrollTop
    const expanded=modal.querySelector(".is-history").open
    detail(r)
    modal.querySelector(".is-history").open=expanded
    modal.querySelector(".dialogbody").scrollTop=scroll
   }
  }catch(e){if(viewing())toast(e.message)}
 }
 function activity(r){
  return r.events.map(ev=>{
   const title=ev.action==="create"?"创建"+types[r.kind]:ev.action==="move"?historyStages[ev.before]+" → "+historyStages[ev.after]:
    "修改了"+ev.fields.map(k=>fields[k]).join("、")
   return `<li><span>${esc(title)}</span><small>${esc(ev.actor)} · ${time(ev.time)}</small>
    ${ev.note?`<p>${esc(ev.note)}</p>`:""}</li>`
  }).join("")
 }
 function detail(r,notice=""){
  const bug=r.kind==="bug",s=r.status
  const dest=destinations[s]
  const mainAction=r.inFlow?btn("go","查看"+tabs[dest]+ic("ArrowRight"),"primary",dest):
   eligible(r)?btn("pool","加入开发池"+ic("ArrowRight"),"primary",r.id):
   btn("move","重新打开","primary","triage")
  const footer=r.inFlow?mainAction:`<details class="is-note"><summary>${ic("Plus")}添加处理说明 <small>选填，关闭或重新打开时保存</small></summary>
     <textarea name="note" aria-label="处理说明" rows="2" maxlength="1000" placeholder="记录关闭或重新打开的原因"></textarea></details>
    <div class="is-buttons row">${eligible(r)?btn("move","关闭记录","plain","closed"):""}${mainAction}</div>`
  const property=(name,text)=>`<div><small>${name}</small><div>${text}</div></div>`
  const section=(name,text,cls="")=>`<div class="is-block ${cls}"><h3>${name}</h3><p>${esc(text)}</p></div>`
  const description=bug?section("复现步骤",r.steps)+section("实际结果",r.actual,"is-observed"):section("希望实现的功能",r.wish)
  const meta=property("优先级",priority(r.priority))+property("负责人",esc(r.owner||"未分配"))+
   property("关联应用",esc(appLabel(r.app)))+(bug?property("出现问题的版本",esc(r.version)):"")
  route(r.id)
  show(`<form id="issue-move" autocomplete="off">
   <div class="dialoghead between">
    <div class="row"><span class="is-type is-${r.kind}">${icon(r.kind)}</span><h2 id="is-heading">${label(r.kind,r.id)}</h2></div>
    <div class="row">${btn("copy",ic("Copy"),"plain","","aria-label=\"复制链接\" title=\"复制链接\"")}${r.inFlow?"":btn("edit",ic("Pencil")+"编辑","sm")}${dismiss()}</div>
   </div>
   <div class="dialogbody">
    <div id="is-notice" role="status">${esc(notice)}</div>
    <h2 class="is-heading">${esc(r.title)}</h2>
    <div class="is-info">${meta}</div>
    <div class="is-guide">${stage(s)}<span>${guidance[s]}</span></div>
    ${section(bug?"受影响的用户":"目标用户",r.audience)}${description}
    ${section("期望结果",r.expected,"is-expected")}
    <details class="is-history" open><summary>${ic("History")}处理记录 <small>${r.events.length}</small></summary><ol>${activity(r)}</ol></details>
   </div>
   <div class="actions">
    <div class="error" role="alert"></div>
    ${footer}
   </div>
  </form>`,{mode:"move",item:r},"drawer")
  modal.querySelector(".is-note")?.addEventListener("toggle",e=>{
   if(e.target.open)modal.querySelector("[name=note]").focus()
  })
  modal.querySelector(".is-close").focus({preventScroll:true})
 }
 function move(status){
  const form=$("#issue-move")
  if(status==="closed"&&!confirm("关闭这条记录？之后可以重新打开。"))return
  save(form,status)
 }
 async function copyLink(){
  const dest=$("#is-notice")
  try{
   await navigator.clipboard.writeText(location.href)
   dest.textContent="链接已复制"
  }catch{dest.textContent="请从地址栏复制当前链接"}
 }

 document.addEventListener("click",e=>{
  const el=e.target.closest("[data-issue]")
  if(!el||(!board&&!overlay?.fromPool)||overlay?.busy)return
  const {issue:act,value}=el.dataset
  switch(act){
   case "new":editor(value);break
   case "switch":if(value!==overlay.kind)editor(value);break
   case "view":read(Number(value));break
   case "pool":pool(value?[Number(value)]:Array.from(selected));break
   case "go":close();tab=value;configEnv=tab==="release"?"prod":"test";render();break
   case "deselect":selected.clear();selection();break
   case "reload":if(confirm("将放弃未保存的修改，加载最新记录。继续吗？"))read(Number(value));break
   case "dismiss":cancel();break
   case "discard":
    if(confirm("清空当前草稿？")){remember(overlay.kind,null);editor(overlay.kind)}
    break
   case "edit":if(canLeaveNote())editor(overlay.item.kind,overlay.item);break
   case "move":move(value);break
   case "copy":copyLink();break
   case "clear":clearFilters();break
   case "retry":refresh();break
   case "status":filterBy("status",value);break
   case "page":filters.page=Number(value);refresh();board.scrollIntoView({block:"start"});break
  }
 })
 document.addEventListener("input",e=>{
  if(board?.contains(e.target)&&e.target.dataset.filter==="q"&&!e.isComposing)filterBy("q",e.target.value)
 })
 document.addEventListener("compositionend",e=>{
  if(board?.contains(e.target)&&e.target.dataset.filter==="q")filterBy("q",e.target.value)
 })
 document.addEventListener("change",e=>{
  if(!board?.contains(e.target))return
  const picked=e.target.dataset.pick
  if(picked||e.target.id==="is-select-all"){
   const set=e.target.checked?"add":"delete"
   const inputs=picked?[e.target]:board.querySelectorAll("[data-pick]:enabled")
   for(const el of inputs)selected[set](Number(el.dataset.pick))
   selection()
   return
  }
  const k=e.target.dataset.filter
  if(k&&k!=="q")filterBy(k,e.target.value)
 })
 document.addEventListener("cancel",e=>{
  if(e.target===modal&&overlay?.type==="issue"){e.preventDefault();cancel()}
 },true)
 document.addEventListener("keydown",e=>{
  if(!e.isComposing&&e.key==="Enter"&&(e.metaKey||e.ctrlKey)&&overlay?.mode==="edit"&&overlay.type==="issue"){
   e.preventDefault()
   $("#issue-form").requestSubmit()
  }
 })
 document.addEventListener("visibilitychange",()=>{
  if(!document.hidden&&board?.isConnected){refresh();syncDetail()}
 })
 function edit(item){
  if(item.app===aid&&item.ns===ns&&!item.blocked)editor(item.kind,item,true)
 }
 return {mount,edit,refresh,reset}
})()

