// Only ever run this against a fresh, isolated in-memory console.
const {chromium}=require("playwright")
const assert=require("node:assert/strict")
const path=require("node:path")
;(async()=>{
 const browser=await chromium.launch({channel:"chrome",headless:true})
 const url="http://127.0.0.1:"+(Number(process.env.CS_PREVIEW_PORT)||8788)
 const p=await browser.newPage({viewport:{width:1390,height:960}})
 const errors=[],dialog=p.locator("#modal")
 const click=(name,where=p)=>where.getByRole("button",{name,exact:true}).first().click()
 const shot=async name=>{
  await p.mouse.move(0,0)
  assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
  if(process.env.CS_ISSUE_SHOTS)await p.screenshot({path:path.join(process.env.CS_ISSUE_SHOTS,name+".png")})
 }
 const mobile=async name=>{
  await p.setViewportSize({width:390,height:850});await shot(name+"-mobile")
  await p.setViewportSize({width:1390,height:960})
 }
 p.on("pageerror",e=>{console.error(e);errors.push(e.message)})
 p.setDefaultTimeout(12000)
 try{
  await p.goto(url+"/#/trade/team")
  await p.getByText("演示模式",{exact:true}).first().waitFor()
  await click("一键创建团队");await click("确认创建",dialog)
  await p.getByText("团队已齐备").waitFor()
  assert.equal(await p.locator(".fl-member").count(),6)
  await shot("team");await mobile("team")
  await p.goto(url+"/#/trade/order-api/issues");await p.reload()
  await p.locator(".is-examples").waitFor()
  for(const item of [
   {audience:"区域经理",wish:"下载上月订单明细",expected:"下载表格的合计金额与订单列表一致"},
   {audience:"仓库主管",version:"1.2.3",steps:"查询第二页后点击导出",actual:"表格里只有第二页的数据",expected:"导出所有符合筛选条件的记录"}
  ]){
   await click("新建需求",p.locator("main"))
   if(item.version)await click("Bug",dialog)
   for(const [key,value] of Object.entries(item)){
    const field=dialog.locator('[name="'+key+'"]')
    if(key==="version")assert.equal(await field.inputValue(),value)
    else await field.fill(value)
   }
   await click(item.version?"提交 Bug":"创建需求",dialog)
   await p.locator("#issue-move").waitFor();await click("关闭",dialog)
  }
  // A second page stays on the issue board through the batch, without manual reloads.
  const board=await browser.newPage()
  board.on("pageerror",e=>errors.push(e.message))
  await board.goto(url+"/#/trade/order-api/issues")
  const stage=async (key,name)=>{
   await board.locator(".is-item .is-"+key).nth(1).waitFor({timeout:12000})
   await board.locator("#modal .is-"+key).waitFor({timeout:12000})
   assert.equal(await board.locator("#modal .is-guide .is-stage").innerText(),name)
   assert.equal(await board.locator('#is-tabs [data-value="'+key+'"] span').innerText(),"2")
   const dest={planning:"查看开发池",designing:"查看产品方案",developing:"查看开发",testing:"查看测试",pending_release:"查看发布"}
   if(dest[key])assert.equal(await board.locator('#modal [data-issue="go"]').innerText(),dest[key])
  }
  await board.locator(".is-item").first().click()
  await stage("triage","待评估")
  await p.locator("#is-select-all").check();await click("加入开发池",p.locator("#is-batch"))
  await p.locator(".fl-task summary").first().click()
  assert.equal(await p.locator(".fl-task").count(),2)
  await stage("planning","规划中")
  await shot("pool");await mobile("pool")
  await click("开始研发");await click("开始生成方案",dialog)
  await p.locator("#fl-feedback").waitFor()
  await stage("designing","设计中")
  await shot("product");await mobile("product")
  await p.locator("#fl-feedback").fill("增加导出进度提示")
  await click("提交意见并修订")
  await p.getByText("第 2 版方案已生成").waitFor()
  await p.locator("#fl-version").selectOption("1")
  assert(!(await p.locator(".fl-article").innerText()).includes("增加导出进度提示"))
  await p.locator("#fl-version").selectOption("2")
  await click("查看技术方案")
  await p.locator(".fl-article").getByText("增加导出进度提示",{exact:false}).waitFor()
  await click("确认方案，开始开发");await click("确认并开始开发",dialog)
  await p.getByText("测试版 1.2.4 已部署").waitFor({timeout:45000})
  await stage("testing","测试中")
  await click("前往验收")
  await p.locator("#fl-feedback").fill("同一订单的所有商品都要列出")
  await click("提交反馈")
  await p.getByText("测试版 1.2.5 已部署").waitFor({timeout:45000})
  await shot("verify");await mobile("verify")
  await click("验收完成");await click("确认验收",dialog);await click("前往发布")
  await p.getByRole("button",{name:"发布到正式",exact:true}).waitFor()
  await stage("pending_release","待发布")
  await shot("production")
  await click("发布到正式");await click("确认正式发布",dialog)
  await p.waitForFunction(()=>S.jobs[0].action==="promote"&&S.jobs[0].status==="success",undefined,{timeout:45000})
  await stage("published","已上线")
  const history=await board.locator("#modal .is-history li>span").allInnerTexts()
  assert.deepEqual(history.reverse().slice(1),["待评估 → 规划中","规划中 → 设计中","设计中 → 开发中","开发中 → 测试中",
   "测试中 → 开发中","开发中 → 测试中","测试中 → 待发布","待发布 → 已上线"])
  if(process.env.CS_ISSUE_SHOTS)await board.screenshot({path:path.join(process.env.CS_ISSUE_SHOTS,"published.png")})
  await board.close()
  await p.keyboard.press("Escape");await dialog.waitFor({state:"hidden"})
  await click("开发池",p.locator(".ws-stages"));await click("查看方案")
  await p.getByText("历史批次",{exact:false}).first().waitFor()
  await click("技术方案",p.locator(".ws-stages"))
  await p.locator(".fl-article").waitFor()
  assert.equal(await p.locator("#fl-feedback").count(),0)
  assert.deepEqual(errors,[])
  console.log("Flow UI • team, bulk, plan revisions, 2 auto test deployments, acceptance, manual production and archive passed in demo")
 } catch(e){
  console.error((await p.locator("main").innerText()).slice(-700),(await dialog.innerText().catch(()=>"")).slice(-300))
  throw e
 } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
