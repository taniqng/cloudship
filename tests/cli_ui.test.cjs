const test=require("node:test")
const assert=require("node:assert/strict")
const vm=require("node:vm")
const fs=require("node:fs")
const path=require("node:path")

// Exercise the real console functions without a server, browser or external packages.
const source=new vm.Script(["workspace.js","app.js"].map(file=>fs.readFileSync(path.join(__dirname,"../web",file),"utf8")).join("\n"))
function consoleUI(hash="#/trade/orders/cli/prod"){
 const requests=[],copied=[]
 const prompts={auto:"generic <script>\n```sh\necho <hello>\n```",jar:"jar prompt",war:"war prompt",image:"image <script>",config:"private prompt"}
 const document={querySelector(q){return q==="#source"?null:{addEventListener(){}}},addEventListener(){}}
 const context=vm.createContext({
  document,window:document,location:{hash},URLSearchParams,TextEncoder,TextDecoder,
  navigator:{clipboard:{async writeText(text){copied.push(text)}}},
  fetch:url=>{
   if(url==="/api/state")return new Promise(()=>{})
   requests.push(url)
   return Promise.resolve({ok:true,json:async()=>prompts})
  },
  cfg:{c:"C2",values:{LOG_LEVEL:"DEBUG"},privateKeys:["DB_PASSWORD"],time:1000}
 })
 source.runInContext(context)
 const run=code=>vm.runInContext(code,context)
 run(`
  S={namespaces:[{id:"trade",name:"Trade"}],jobs:[],instances:[],hosts:[],apps:[{
   id:"a123",name:"Orders",ns:"trade",key:"orders",port:8080,path:"/health",window:[],pending:[],
   next:{test:"1.0.1",normal:"1.1"},src:{kind:"image",branch:"main"},
   configs:{test:[cfg],prod:[cfg]}
  }]}
  toast=()=>{}
  updateHTML=(_,html)=>document.html=html
  post=data=>document.sent=JSON.stringify(data)
  render()
 `)
 return {run,document,requests,copied}
}

test("one-click default is identical with an old bookmark, without applications and in a different space",async()=>{
 for(const url of ["#/trade/orders/cli/prod","#/trade/cli","#/cli"]){
  const {run,requests,copied,document}=consoleUI(url)
  await run("promptRequest.ready")
  run("render()")
  assert.deepEqual(requests,["/api/prompts"])
  assert.match(document.html,/generic &lt;script&gt;/)
  assert.match(document.html,/echo &lt;hello&gt;/)
  assert.doesNotMatch(document.html,/目标应用|cliApp|进入应用配置|测试环境|正式环境|a123|orders|<script>/)
  assert.match(document.html,/href="\/api\/cli"/)
  assert.match(document.html,/download="cloudship-ai.md"/)
  assert.match(document.html,/复制给 AI/)
  assert.match(document.html,/data-act="copyPrompt" data-id="auto"/)
  await run('copyPrompt("auto")')
  assert.equal(copied[0],"generic <script>\n```sh\necho <hello>\n```")
  run('S.apps=[];S.namespaces=[];configEnv="test";render()')
  await run('copyPrompt("auto")')
  assert.equal(copied[1],copied[0])
  for(const k of ["jar","war","image","config"]){
   run('cliKind="'+k+'";render()')
   await run('copyPrompt(cliKind)')
   assert.ok(document.html.includes('data-act="copyPrompt" data-id="'+k+'"'))
  }
  assert.deepEqual(copied.slice(2),["jar prompt","war prompt","image <script>","private prompt"])
  assert.deepEqual(requests,["/api/prompts"])
 }
})

test("copy all keeps the entire guide on every specialized tab",async()=>{
 const {document,run,copied}=consoleUI("#/cli")
 await run("promptRequest.ready")
 const all=fs.readFileSync(path.join(__dirname,"../docs/cloudship-ai.md"),"utf8").trimEnd()
 run("promptRequest.data.auto="+JSON.stringify(all))
 for(const kind of ["auto","jar","war","image","config"]){
  run('cliKind="'+kind+'";render()')
  const button=document.html.match(/<button [^>]*data-act="copyPrompt" data-id="([^"]+)"[^>]*aria-label="全部复制"/)
  assert.ok(button)
  assert.equal(button[1],"auto")
  assert.equal(document.html.includes("复制本项"),kind!=="auto")
  if(kind==="auto"){
   assert.match(document.html,/id="specChapter"/)
   assert.match(document.html,/运维上线核对与发布部署/)
   assert.match(document.html,/dist\/cloudship\/image.id/)
  }
  await run('copyPrompt("'+button[1]+'")')
  assert.equal(copied.at(-1),all)
 }
})

test("configuration guide previews JSON and shell safely and copies unchanged",async()=>{
 const {run,document,copied}=consoleUI("#/cli")
 await run("promptRequest.ready")
 const raw='## 配置\n```json\n{"a":"</code><script>"}\n```\n### 编辑\n```json\n{}\n```\n```sh\necho <hello>\n```'
 run('cliKind="config";promptRequest.data.config='+JSON.stringify(raw)+';render()')
 assert.equal(document.html.match(/<pre><code>/g).length,3)
 assert.match(document.html,/&lt;script&gt;/)
 assert.doesNotMatch(document.html,/<script>|```/)
 assert.match(document.html,/href="\/api\/cli\/config-example" download="cloudship-config.zip"/)
 assert.match(document.html,/cloudship\.py config example/)
 assert.match(document.html,/云舟托管配置/)
 assert.doesNotMatch(document.html,/VS Code|cloudship\.json/)
 await run('copyPrompt("config")')
 assert.deepEqual(copied,[raw])
})

test("release with no jobs exposes generic and format-specific shortcuts",()=>{
 const {document}=consoleUI("#/trade/orders/release/test")
 assert.match(document.html,/暂无任务/)
 assert.doesNotMatch(document.html,/仅构建测试包|重新部署到测试|切换测试|进入测试发布|data-act="deploy"/)
 assert.match(document.html,/查看产品方案/)
 assert.match(document.html,/前往验收/)
 for(const kind of ["auto","jar","war","image","config"]){
  assert.ok(document.html.includes('data-act="copyPrompt" data-id="'+kind+'"'))
 }
})

test("private parser keeps literal data and rejects invalid input without echoing it",()=>{
 const {run}=consoleUI()
 const parse=run("parsePrivate")
 const values=parse("\uFEFF# test\r\nEMPTY=\r\nDB_PASSWORD='fake#=value'\r\nVALUE=😎\r\n")
 assert.deepEqual({...values},{EMPTY:"",DB_PASSWORD:"fake#=value",VALUE:"😎"})
 const invalid=["A=x\nA=y","B= x","DB_PASSWORD='oops","DB_PASSWORD=x\tq","A=\uffff","A=x\u2028a",
  "CS_DIGEST=x","JAVA_HOME=x","BASHOPTS=x","CATALINA_TMPDIR=x","PYTHONPATH=x","PATH=x","X="+"a".repeat(4097)]
 for(const line of invalid){
  assert.throws(()=>parse("SENSITIVE=fake-marker\n"+line),err=>!String(err).includes("fake-marker"))
 }
 const huge=Array.from({length:12},(_,i)=>"K"+i+"="+"x".repeat(4086)).join("\n")
 assert.throws(()=>parse(huge),/48 KiB/)
})

test("private upload requires explicit selection, sends only checked keys and pins revision",async()=>{
 const {run,document}=consoleUI("#/trade/orders/configs/prod")
 assert.match(run("configPage()"),/DB_PASSWORD/)
 run(`overlay={type:"config",act:"privateImport",app:aid,env:configEnv,base:"C2"}
 const preview={replaceChildren(){}},submit={}
 document.querySelector=()=>preview
 modal.querySelector=()=>submit
 const file={size:42,async arrayBuffer(){return new TextEncoder().encode("DB_PASSWORD=fake-value\\nUNCHOSEN=other")}}
 `)
 await run("previewPrivate({files:[file]})")
 assert.doesNotMatch(run("preview.innerHTML"),/fake-value|other|checked/)
 assert.equal(run("submit.disabled"),true)
 run("submitConfigDialog({getAll:()=>[]})")
 assert.equal(document.sent,undefined)
 run('submitConfigDialog({getAll:()=>["DB_PASSWORD"]})')
 assert.deepEqual(JSON.parse(document.sent),{action:"config",base:"C2",env:"prod",app:"a123",private:{DB_PASSWORD:"fake-value"}})
 run('overlay={...overlay,act:"configRestore",id:"C1"}; submitConfigDialog({})')
 assert.deepEqual(JSON.parse(document.sent),{action:"restoreConfig",base:"C2",env:"prod",app:"a123",version:"C1"})
})

test("hosted merge preview preserves local-only keys and distinguishes inherited values from explicit overrides",()=>{
 const {run}=consoleUI("#/trade/orders/configs/prod")
 run(`
  app().configs.common=[{values:{EMPTY:"default",BRAND:"中央",BUILD_PUBLIC_NAME:"brand"},privateKeys:["CHATGPT_API_KEY"]}]
  app().configs.prod=[combineConfig(config("common"),{values:{EMPTY:"",ZERO:"0",FLAG:"false"},privateKeys:[]})]
 `)
 const rows=JSON.parse(run('JSON.stringify(mergePreview("prod",["chatgpt.apiKey","MODEL","EMPTY"].map(normalizedKey)))'))
 assert.deepEqual(rows.map(r=>r.key),["BRAND","CHATGPT_API_KEY","EMPTY","FLAG","MODEL","ZERO"])
 assert.deepEqual(rows.find(r=>r.key==="CHATGPT_API_KEY"),{key:"CHATGPT_API_KEY",local:true,cloud:true,source:"通用配置"})
 assert.equal(rows.find(r=>r.key==="MODEL").source,"项目本地")
 assert.equal(rows.find(r=>r.key==="EMPTY").source,"正式环境")
 assert.deepEqual({...run('ownConfig(config("prod")).values')},{EMPTY:"",ZERO:"0",FLAG:"false"})
 assert.doesNotMatch(JSON.stringify(rows),/中央|default/)
})

test("batch edit parses UTF-8 values and rejects duplicate, private or reserved keys with a line number",()=>{
 const {run}=consoleUI()
 const parse=run("publicEntries"),cfg={privateKeys:["PRIVATE_FIELD"]}
 assert.deepEqual({...parse('TITLE=你好 云舟\nDATA={"k":"x=y"}\nEMPTY=',cfg)},{TITLE:"你好 云舟",DATA:'{"k":"x=y"}',EMPTY:""})
 for(const line of ["CHATGPT_API_KEY=sensitive","X=sensitive","PRIVATE_FIELD=sensitive","CS_CONFIG_KEYS=A","PATH=bad"]){
  assert.throws(()=>parse("X=1\n"+line,cfg),err=>/第 2 行/.test(err.message)&&!err.message.includes("sensitive"))
 }
})


test("production only promotes a retained, human-accepted candidate once",()=>{
 const {run}=consoleUI("#/trade/orders/release")
 const release=()=>run("releasePage()")
 run('Object.assign(app(),{accepted:false,latest:"1.0.3",versions:[{v:"1.0.3"}]})')
 assert.doesNotMatch(release(),/data-act="deploy"|构建并发布|测试环境/)
 run("app().accepted=true")
 assert.match(release(),/data-act="deploy" data-id="prod"/)
 assert.match(release(),/人工验收通过.*来源版本.*1\.0\.3.*正式版本.*1\.1/)
 run('app().versions.push({v:"1.1",source:"1.0.3"})')
 assert.doesNotMatch(release(),/data-act="deploy"/)
 run('app().versions.pop();app().retired={"1.1":"1.0.3"}')
 assert.doesNotMatch(release(),/data-act="deploy"/)
 run("app().versions=[];app().retired={}")
 assert.doesNotMatch(release(),/data-act="deploy"/)
})

test("workspace weights response by requests, preserves extrema and hides incomplete data",()=>{
 const {run}=consoleUI("#/trade/orders/issues")
 run(`
  S.hosts=["h1","h2"].map(id=>({id,ns:"trade",env:"test",stats:{cpu:22,memory:40}}))
  S.instances=S.hosts.map((h,i)=>({app:aid,host:h.id,v:"1.0.9",observed:"1.0.7",
   stats:{windows:{"5m":i?{count:300,totalMs:6000,minMs:1,maxMs:220}:{count:900,totalMs:9000,minMs:3,maxMs:1540}}}}))
 `)
 const view=()=>run("Workspace.pageHeader()").split("ws-prod")[0]
 assert.doesNotMatch(view(),/1\.0\.9|CPU|内存|硬盘/)
 assert.match(view(),/1\.0\.7.*2 台实例/)
 assert.match(view(),/平均响应.*12\.5<small>ms.*QPS.*<strong>4<.*最慢请求.*1\.54<small>s.*最快请求.*1<small>ms/)
 run('S.instances[1].observed="1.0.6";S.instances[1].stats={}')
 assert.match(view(),/多个版本/)
 assert.equal(view().match(/<strong>—/g).length,4)
 run('S.instances.forEach(i=>{i.observed=null;i.stats={windows:{"5m":{count:0}},rps:1}})')
 assert.match(view(),/待探测/)
 assert.match(view(),/QPS.*<strong>0</)
 assert.equal(view().match(/<strong>—/g).length,3)
 run('Workspace.setPeriod("1m")')
 assert.match(view(),/近 1 分钟.*QPS.*<strong>2</s)
 assert.doesNotMatch(view(),/1\.0\.9/)
})

test("deployment choices follow app assignments and connection status",()=>{
 const {run}=consoleUI("#/trade/orders/release")
 run(`
 S.hosts=["web","other","monitor","test","pending"].map(id=>({id,ns:"trade",env:id==="test"||id==="pending"?id:"prod",monitorOnly:id==="monitor"}))
 app().servers={test:["monitor"],prod:["web","test","pending"]}
 S.instances=[{app:aid,host:"monitor",env:"test"}]
 `)
 assert.equal(run('Workspace.targetsFor("prod").map(h=>h.id).join()'),"web,test")
 assert.equal(run('Workspace.targetsFor("test").map(h=>h.id).join()'),"monitor")
 assert.equal(run('instances(aid,"test").length'),1)
 assert.equal(run('instances(aid,"prod").length'),0)
 assert.doesNotMatch(run('Workspace.branchPanel()'),/仅监控|权限|disabled/)
 run('host("monitor").deployError="本机部署服务未启动"')
 assert.match(run("Workspace.branchPanel()"),/本机部署服务未启动.*disabled/s)
 run('host("monitor").deployError="";host("monitor").missing=true')
 assert.equal(run('Workspace.targetsFor("test").length'),0)
})
