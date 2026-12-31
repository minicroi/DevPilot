'use strict'
const el=id=>document.getElementById(id)
const icons={
 terminal:'M4 5l7 7-7 7M13 19h7',plus:'M5 12h14M12 5v14',close:'M6 6l12 12M18 6L6 18',
 folder:'M3 7V5a1 1 0 011-1h6l3 3h7a1 1 0 011 1v11a1 1 0 01-1 1H4a1 1 0 01-1-1zM3 10h18',
 right:'M9 6l6 6-6 6',up:'M12 20V4M5 11l7-7 7 7',menu:'M3 6h18M3 12h18M3 18h18',
 upload:'M4 16v4h16v-4M12 15V3M7 8l5-5 5 5',download:'M4 16v4h16v-4M12 3v12M7 10l5 5 5-5',
 offline:'M3 4h18v13H3zM7 21h10M12 17v4M7 8l2 2-2 2M12 12h4',
 retrieve:'M17 10a7 7 0 11-14 0 7 7 0 1114 0M15 15l6 6',
 rag:'M4 3h12l4 4v14H4zM15 3v5h5M8 12h8M8 16h5',
 model:'M3 4h18v13H9l-6 4zM7 9h10M7 13h6',
 edit:'M14 6l4 4M4 20l4-1L21 6l-4-4L4 15zM13 20h8',
 key:'M14 13a6 6 0 116-10 6 6 0 01-6 10zm-2-1L3 21v-5l7-7M6 14l3 3',
 more:'M5 12h.1M12 12h.1M19 12h.1'
}
function icon(name){
 const svg=document.createElementNS('http://www.w3.org/2000/svg','svg')
 svg.setAttribute('viewBox','0 0 24 24')
 svg.setAttribute('aria-hidden','true')
 svg.innerHTML='<path d="'+icons[name]+'" stroke="currentColor" fill="none" stroke-linecap="round" stroke-linejoin="round" stroke-width="'+(name==='more'?3:1.8)+'"/>'
 return svg
}
document.querySelectorAll('[data-icon]').forEach(n=>n.append(icon(n.dataset.icon)))
const modes={
 offline:['本地离线','查看项目结构，生成模块文档或语法测试。'],
 retrieve:['仅检索','对比关键词、语义和混合检索，直接查看源码片段。'],
 rag:['RAG 问答','先检索相关片段，再根据证据回答并标注来源。'],
 model:['Agent · 只读问答','自主检索、阅读多个文件，追踪代码调用过程。'],
 edit:['Agent · 修改与运行','运行 Python 入口，比较输出与耗时，生成可确认的修改草稿。']
}
const chat=el('chat'),modal=el('connection'),field=el('apiKey'),space=el('workspace')
let state=null,busy=false,deepseekKey='',saved=false,editing=null,noticeTimer
const inputs=new Map()
const selected=()=>state?.current?.id||null
const closeRail=()=>document.body.classList.remove('open')
function node(parent,tag,text='',cls=''){
 const n=document.createElement(tag)
 n.textContent=text
 n.className=cls
 parent.append(n)
 return n
}
function notice(text){
 const n=el('notice')
 clearTimeout(noticeTimer)
 n.textContent=text;n.hidden=false
 noticeTimer=setTimeout(()=>n.hidden=true,4800)
}
function updateModes(){
 el('keyState').textContent=deepseekKey?'DeepSeek 已连接':saved?'DeepSeek 已保存':'配置 DeepSeek'
 el('settings').classList.toggle('active',!!deepseekKey||saved)
}
el('settings').disabled=true
el('settings').onclick=()=>{
 el('clearKey').hidden=!deepseekKey
 el('forget').hidden=!saved
 el('remember').checked=true
 el('feedback').textContent=''
 field.placeholder=saved?'留空验证已保存的密钥，或粘贴新密钥':'粘贴 sk-…'
 el('remember').onchange()
 modal.showModal()
}
modal.onclose=()=>{field.value=''}
el('cancel').onclick=()=>modal.close()
el('clearKey').onclick=()=>{
 deepseekKey=''

 updateModes()
 modal.close()
}
el('forget').onclick=async()=>{
 if(!confirm('从本机删除已保存的 DeepSeek 密钥？'))return
 try{
  const x=await post({op:'forget'})
  if(x.saved!==false)throw Error(x.error||'删除失败')
  saved=false

  updateModes()
  modal.close()
 }catch(e){el('feedback').textContent=e.message}
}
async function post(data,signal){
 let r
 try{
  r=await fetch('/',{signal,method:'POST',headers:{'X-Token':sessionToken},body:JSON.stringify(data)})
 }catch(e){
  if(signal?.aborted)throw e
  throw new Error('浏览器无法连接 '+location.host+'。请确认 DevPilot 正在运行，且代理已排除 127.0.0.1。')
 }
 if(r.status===403)throw new Error('当前页面的会话已失效，请刷新页面后重新粘贴密钥。')
 if(!r.ok)throw new Error('本地请求失败（HTTP '+r.status+'），请检查本地服务或代理。')
 try{return await r.json()}
 catch{throw new Error('未收到完整的 DevPilot 响应，请刷新页面并检查本地代理设置。')}
}
el('remember').onchange=()=>{
 el('saveOnly').textContent=el('remember').checked?'仅保存':'仅本页使用'
 el('connect').textContent=el('remember').checked?'验证并保存':'验证并连接'
}
el('connectForm').onsubmit=async e=>{
 e.preventDefault()
 const verify=e.submitter!==el('saveOnly')
 const remember=el('remember').checked
 const key=field.value.trim()
 const feedback=el('feedback')
 if(!key&&!(verify&&saved)){feedback.textContent='请先粘贴 API Key。';return}
 if(key&&!/^[!-~]{1,512}$/.test(key)){feedback.textContent='请只粘贴密钥，不含空格或中文。';return}
 const pending=new AbortController()
 const controls=['saveOnly','connect','forget','remember','apiKey'].map(el)
 controls.forEach(c=>c.disabled=true)
 modal.onclose=()=>{pending.abort();field.value=''}
 let timer,clock,dataSaving=false
 async function request(data,seconds,label){
  dataSaving=data.op==='save_key'
  const started=Date.now()
  const tick=()=>{feedback.textContent=label+' · '+Math.floor((Date.now()-started)/1000)+' / '+seconds+' 秒'}
  tick()
  clock=setInterval(tick,500)
  timer=setTimeout(()=>pending.abort(),seconds*1000)
  try{
   const x=await post(data,pending.signal)
   if(x.error)throw Error(x.error)
   return x
  }finally{clearInterval(clock);clearTimeout(timer)}
 }
 try{
  if(verify){
   const x=await request({op:'verify',deepseek_key:key||undefined},12,'查询 DeepSeek 模型列表')
   if(!x.verified)throw Error('请重启新版 DevPilot 服务。')
  }
  if(pending.signal.aborted||!modal.open)return
  if(key&&remember){
   const x=await request({op:'save_key',deepseek_key:key},5,'正在保存到本机')
   if(!x.saved)throw Error('本地保存失败。')
   saved=true
  }
  deepseekKey=remember?'':key
  field.value=''
  updateModes()


  modal.close()
  notice(verify?'DeepSeek 身份验证通过。余额及模型可用性以实际调用为准。':
      (remember?'密钥已保存到本机。':'本页已启用密钥。')+'尚未联网验证。')
 }catch(error){
  if(modal.open)feedback.textContent=pending.signal.aborted?
    (dataSaving?'保存超时，请刷新确认是否已保存。':'验证超时，未更改原配置。可点击「仅保存」或稍后重试。'):error.message
 }finally{controls.forEach(c=>c.disabled=false)}
}
const duration=ms=>ms<1000?ms+' 毫秒':(ms/1000).toFixed(2)+' 秒'
const number=n=>n==null?'未知':Number(n).toLocaleString('zh-CN')
const methods={tfidf:'TF-IDF',semantic:'BGE',hybrid:'混合检索',python:'Python 混合检索',symbols:'函数定位'}
const actions={search:'搜索关键词',retrieve:'检索片段',read:'读取文件',edit:'暂存修改',run:'运行程序',ask:'询问用户',finish:'整理回答'}

function fold(parent,label,cls=''){
 const box=node(parent,'details','',cls)
 node(box,'summary',label)
 return box
}
function rawEvent(parent,e){
 const detail=fold(parent,e.title+(e.ms==null?'':' · '+duration(e.ms)),'rawItem')
 detail.ontoggle=()=>{
  if(!detail.open||detail.childElementCount>1)return
  for(const [k,v] of Object.entries(e.details)){
   node(detail,'small',k)
   if(k==='请求体'&&Array.isArray(v?.messages)){
    const {messages,...config}=v
    node(detail,'pre',JSON.stringify(config,null,2))
    for(const m of messages){
     node(detail,'small',({user:'用户或工具反馈',system:'系统指令',assistant:'模型输出'})[m.role]||m.role)
     node(detail,'pre',m.content)
    }
   }else node(detail,'pre',typeof v==='string'?v:JSON.stringify(v,null,2))
  }
 }
}
function step(parent,title,description='',warn=false){
 const row=node(parent,'div','','step'+(warn?' attention':''))
 node(row,'strong',title)
 if(description)node(row,'div',description,'explain')
 return row
}
function evidence(row,hits){
 for(const [i,h] of hits.entries()){
  const ref=h.ref||h.位置
  const ranks=Object.entries(h.ranks||{}).map(([k,v])=>(methods[k]||k)+' 第 '+v+' 名')
  const score=h.score==null?'得分 '+h.分数:(h.ranks&&!h.ranks.BGE?'融合分 ':'相似度 ')+h.score.toFixed(5)
  const line=fold(row,'','evidence')
  const head=line.firstChild
  node(head,'span',String(i+1),'place')
  node(head,'code',ref+(h.symbol?' · '+h.symbol:''))
  node(head,'span',score,'score')
  if(ranks.length)node(head,'span',ranks.join('  /  '),'ranks')
  if(h.选中!=null)node(head,'span',h.选中?'已选用':'未选用','ranks')
  node(line,'pre',h.原文??h.片段)
 }
}
function retrievalLabel(e){
 if(e.title.startsWith('AST · BGE'))return '函数定位 · AST + BGE'
 if(e.title==='混合检索 · RRF')return '混合检索 · TF-IDF + BGE'
 return e.title.split(' · ')[0]
}
function explorationStep(parent,d){
 const percent=v=>v==null?'未知':(v*100).toFixed(1)+'%'
 const row=step(parent,'置信度记录',d.提示说明,!!d.提示说明)
 const stats=node(row,'div','','exploreStats')
 for(const [name,value] of [['置信度 C',percent(d.置信度)],['预算比例 T',percent(d.预算比例)],
     ['探索鼓励度 E',d.探索鼓励度==null?'未知':d.探索鼓励度.toFixed(3)]]){
  const stat=node(stats,'div')
  node(stat,'span',name)
  node(stat,'strong',value)
 }
 node(row,'div','本轮 '+number(d.本轮Token)+' · 累计已知 '+number(d.累计已知Token)+' / '+number(d.Token预算)+' tokens','explain')
 if(d.信息缺口)node(row,'div','尚缺信息 · '+d.信息缺口,'explain')

}
function explainEvent(parent,e){
 const d=e.details,title=e.title
 if(title==='程序运行'){
  const row=step(parent,'运行 · '+d.entry+' · '+d.duration_ms+' ms',d.timeout?'已超时':'退出码 '+(d.exit_code??'未知'),e.warning)
  node(row,'pre',formatReport(d))
  return
 }
 if(title==='工具 · run'&&d.回传结果?.startsWith('{'))return
 if(title==="置信度记录")return explorationStep(parent,d)
 if(e.model_call){
  const u=d.用量
  const usage=u?'输入 '+number(u.prompt_tokens)+' / 输出 '+number(u.completion_tokens)+' tokens':'未返回用量'
  const row=step(parent,(d.请求体.model||'模型')+' · '+duration(e.ms),usage,e.warning)
  if(d.异常)node(row,'div',d.异常,'explain')
  if(d.结束原因==='length')node(row,'div','输出达到长度上限。','warn')
  rawEvent(row,{...e,title:'请求内容与模型原文'})
 }else if(d.命中){
  const row=step(parent,retrievalLabel(e)+' · 命中 '+d.命中.length+' 个片段',d.问题)
  if(title.includes('RRF'))node(row,'div','RRF 按各路排名融合，分数越高越靠前。展开文件位置可读原文。','explain')
  evidence(row,d.命中)
 }else if(title==='关键词检索'){
  const count=d.前五名.filter(h=>h.选中).length
  const row=step(parent,'关键词搜索 · 从 '+d.片段总数+' 个片段中选取 '+count+' 个',d.关键词.join('、')||'未提取到关键词')
  if(d.前五名.length)evidence(fold(row,'查看候选排名（前 '+d.前五名.length+' 条）'),d.前五名)
 }else if(title.startsWith('工具 · ')){
  const cmd=d.指令,a=cmd.action
  const note={read:(cmd.path||'')+' · 从第 '+(cmd.line||1)+' 行开始',edit:Object.keys(cmd.files||{}).join('、'),
   search:cmd.query,retrieve:(methods[cmd.method]||cmd.method)+' · '+cmd.query,run:'Docker'}
  const row=step(parent,(actions[a]||a)+' · '+duration(e.ms),note[a],e.warning)
  if(d.回传结果)node(fold(row,'查看工具返回内容'+(d.已截断?'（已截断）':'')),'pre',d.回传结果)
 }else if(title==='AST 结构解析'){
  step(parent,'分析项目结构','扫描 '+d.文件总数+' 个文件，解析了 '+d.Python文件数+' 个 Python 文件。')
 }else if(title==='简单问候'){
  step(parent,'直接回答问候','跳过代码检索和工具调用。')
 }else if(title==='上下文预算'){
  const cut=d.原始字符-d.发送字符
  step(parent,'准备模型输入',number(d.发送字符)+' 个字符'+(cut>0?' · 已压缩 '+number(cut)+' 个字符':'')+(d.保留总结轮?' · 最后一轮，仅允许总结':''))
 }else if(title==='终止性检查'){
  const [edits,left]=d.原排名.slice(-3),next=d.新排名?.slice(-3)
  if(!next)step(parent,'已停止','连续三轮没有新进展。',true)
  else if(d.动作==='ask'&&d.新排名[0]<d.原排名[0])step(parent,'已暂停询问','剩余 '+d.新排名[0]+' 次询问机会')
  else if(next[0]<edits)step(parent,'草稿已更新','剩余修改次数 '+next[0])
  else if(next[1]===left)step(parent,'本轮没有新进展','再连续 '+(next[2]+1)+' 轮没有进展将停止。',true)
  else if(['search','retrieve','read'].includes(d.动作))step(parent,'新增 '+(left-next[1])+' 行代码证据')
  else step(parent,'进度检查通过')
 }else if(title==='完成检查通过')step(parent,'完成检查通过','已允许返回回答。')
 else if(title==='询问用户')step(parent,'向你提问',d.问题)
 else if(title==='用户补充')step(parent,'已收到回答',d.回答)
 else if(title==='任务约束')step(parent,'本次修改约束',d.规则)

 else if(title==='检索范围 · Python 源码')step(parent,'只检索 Python 源码',d.文件数+' 个文件')
 else if(title==='AST · 函数检索')step(parent,'按函数和方法切分',d.片段数+' 个片段 · '+d.候选数+' 个候选 · 重新编码 '+d.重新编码文件数+' 个文件')
 else if(title.startsWith('LangChain · '))step(parent,(d.复用索引?'复用':'建立')+(d.维度?' BGE 向量索引':' TF-IDF 词频索引'),
  number(d.片段数)+' 个片段 · '+(d.维度?d.维度+' 维向量':number(d.词表大小)+' 个词项'))
 else if(e.warning)step(parent,title,d.原因||d.反馈|| (d.上限?'请求上限 '+d.上限+' 次':'请查看原始事件。'),true)
 else if(title==='本地离线')step(parent,'本地处理','未向模型发送数据。')
}
function showTrace(t){
 const calls=t.events.filter(e=>e.model_call),warnings=t.events.filter(e=>e.warning)
 const tools=t.events.filter(e=>e.title.startsWith('工具 · '))
 const hits=t.events.filter(e=>e.details.命中)
 const summary=[duration(t.ms),calls.length?calls.length+' 次模型请求':'未调用大模型']
 const strategy=t.events.find(e=>e.title==='置信度记录')
 if(strategy)summary.push('仅记录置信度')
 if(tools.length)summary.push(tools.length+' 次工具调用')
 if(hits.length===1)summary.push(retrievalLabel(hits[0])+' · '+hits[0].details.命中.length+' 个片段')
 if(warnings.length)summary.push(warnings.length+' 条提醒')
 const box=fold(chat,'','trace')
 const head=box.firstChild
 node(head,'strong','执行追踪')
 node(head,'span',summary.join('  ·  '),warnings.length?'flag':'')
 box.ontoggle=()=>{
  if(!box.open||box.childElementCount>1)return
  const body=node(box,'div','','traceBody')
  if(calls.length){
   const wait=calls.reduce((acc,e)=>acc+(e.ms||0),0)
   node(body,'div','模型请求耗时 '+duration(wait)+' / 总耗时 '+duration(t.ms),'timing')
   const bar=node(body,'div','','timeBar')
   node(bar,'span').style.width=Math.min(100,100*wait/Math.max(1,t.ms))+'%'
   const usage=t.input==null?'用量不完整':'输入 '+number(t.input)+' / 输出 '+number(t.output)+' tokens'
   node(body,'div',usage+(t.estimate==null?'':' · 估算 ¥'+t.estimate.toFixed(6)),'explain')
   if(t.estimate!=null)node(body,'div','按 Flash 高峰未命中缓存估算，以实际账单为准。','explain')
  }
  let group,round=0
  for(const e of t.events){
   if(['统一任务图','允许转移','RRF · 两路排名'].includes(e.title))continue
   if(e.title==='上下文预算'||(e.model_call&&!round)){
    round++
    group=fold(body,'第 '+round+' 轮','round')
    group.open=true
   }
   if(!group)group=node(body,'div','','preparation')
   explainEvent(group,e)
  }
  const raw=fold(body,'全部原始事件（'+t.events.length+'）','raw')
  raw.ontoggle=()=>{
   if(raw.open&&raw.childElementCount===1)t.events.forEach((e,i)=>rawEvent(raw,{...e,title:(i+1)+' · '+e.title}))
  }
  const bottom=node(body,'div','','traceEnd')
  node(bottom,'span','追踪含源码和对话。每条对话仅保留最近五条记录的完整追踪。')
  node(bottom,'button','导出 JSON').onclick=()=>{
   const a=document.createElement('a')
   a.href=URL.createObjectURL(new Blob([JSON.stringify(t,null,2)],{type:'application/json'}))
   a.download='devpilot-trace-'+Date.now()+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000)
  }
 }
}

async function streamAgent(data,editing){
 const label=editing?'修改与运行':'只读问答'
 el('activity').querySelector('strong').textContent='Agent · '+label
 const task=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('')
 const start=performance.now(),controller=new AbortController()
 const panel=el('activity'),stop=el('stopTask'),log=el('activityLog')
 let since=start,stopping=false,timeout
 const elapsed=ms=>Math.floor((performance.now()-ms)/1000)+' 秒'
 function tick(){el('elapsed').textContent='本步 '+elapsed(since)+' · 总计 '+elapsed(start)}
 function stage(text){
  since=performance.now()
  const row=document.createElement('div')
  node(row,'time',elapsed(start))
  node(row,'span',text.replace(/^工具 · (read|retrieve|search|edit|run) 已返回$/,(_,action)=>actions[action]+'完成'))
  log.append(row)
  log.scrollTop=log.scrollHeight
  tick()
 }
 panel.hidden=false
 log.replaceChildren()
 stage('连接本地工作区')
 stop.disabled=false
 stop.textContent='停止'
 el('hint').textContent=label+'执行中 · 已发送的模型请求可能产生费用'
 const clock=setInterval(tick,500)
 stop.onclick=async()=>{
  stopping=true
  stop.disabled=true
  stop.textContent='正在停止…'
  timeout=setTimeout(()=>controller.abort(),3500)
  try{await post({op:'stop',task})}catch{controller.abort()}
 }
 try{
  const response=await fetch('/',{method:'POST',signal:controller.signal,headers:{'X-Token':sessionToken},
     body:JSON.stringify({...data,op:editing?'edit_stream':'readonly',task})})
  if(!response.ok)throw Error('本地服务返回 HTTP '+response.status+'，请刷新页面。')
  if(!response.headers.get('Content-Type')?.includes('ndjson'))return await response.json()
  const reader=response.body.getReader(),decoder=new TextDecoder()
  let buffer=''
  while(true){
   const {value,done}=await reader.read()
   if(done)throw Error('进度连接中断，未收到任务结果。')
   buffer+=decoder.decode(value,{stream:true})
   const lines=buffer.split('\n')
   buffer=lines.pop()
   for(const line of lines){
    const item=JSON.parse(line)
    if(item.stage){
     stage(item.stage)
     if(stopping)await post({op:'stop',task})
    }
    if(item.result)return item.result
   }
  }
 }catch(e){
  if(stopping)return {error:'已断开连接，未收到后端停止确认。'}
  throw e
 }finally{
  clearInterval(clock)
  clearTimeout(timeout)
  stop.onclick=null
  panel.hidden=true
 }
}
function rememberInput(){
 if(selected())inputs.set(selected(),{text:el('q').value,rules:el('rules').value,engine:el('engine').value})
}
function sidebar(){
 el('threads').replaceChildren()
 el('total').textContent=state.chats.length
 if(!state.chats.length)node(el('threads'),'p','选择模式，开始第一条对话。')
 for(const c of state.chats){
  const row=node(el('threads'),'div','','thread'+(selected()===c.id?' current':''))
  const open=node(row,'button')
  open.title=c.title+' · '+modes[c.mode][0]+' · '+c.project
  open.append(icon(c.mode))
  node(open,'span',c.title==='新对话'?'新对话 · '+modes[c.mode][0]:c.title)
  if(c.waiting)node(open,'small','待回答')
  else if(c.draft)node(open,'small','草稿')
  open.onclick=()=>{if(!busy){rememberInput();closeRail();request('state',{chat:c.id})}}
  const more=node(row,'button','','plain')
  more.append(icon('more'))
  more.title='重命名或删除'
  more.setAttribute('aria-label','管理对话 '+c.title)
  more.onclick=()=>{
   if(busy)return
   editing=c
   el('chatName').value=c.title
   el('manageInfo').textContent=modes[c.mode][0]+' · '+c.project
   el('manage').showModal()
   el('chatName').select()
  }
 }
}
function chooseMode(){
 const wrap=node(chat,'div','','choose')
 const line=node(wrap,'div','','projectLine')
 line.append(icon('folder'),state.project+(state.files.length?' · '+state.files.length+' 个文件':''))
 node(wrap,'h1','选择对话模式')
 node(wrap,'p','每条对话独立记忆。选定后模式固定，切换模式请新建对话。')
 for(const [label,keys] of [['本地工具',['offline','retrieve']],['大模型',['rag','model','edit']]]){
  node(wrap,'div',label,'group')
  const group=node(wrap,'div','','modes')
  for(const key of keys){
   const button=node(group,'button','','option')
   node(button,'span','','icon '+key).append(icon(key))
   const words=node(button,'span')
   node(words,'strong',modes[key][0])
   node(words,'small',modes[key][1])
   button.append(icon('right'))
   button.onclick=()=>request('new',{mode:key})
  }
 }
}
function explorationSettings(){
 return {token_budget:el('tokenBudget').valueAsNumber}
}
el('tokenBudget').onchange=()=>{
 if(selected()&&el('tokenBudget').checkValidity())
  sessionStorage.setItem('explore-'+selected(),JSON.stringify(explorationSettings()))
}
function formatReport(r){
 return ['运行 '+r.run_id+' · '+(r.revision!=null?'草稿 v'+r.revision:'工作区 v'+r.workspace_revision+(r.draft?' + 草稿':'')),
  r.entry+' '+JSON.stringify(r.args), (r.timeout?'超时':'退出码 '+(r.exit_code??'未启动'))+' · '+r.duration_ms+' ms',
  '标准输出'+(r.stdout_truncated?'（仅末尾）':''),r.stdout||'（空）',
  '错误输出'+(r.stderr_truncated?'（仅末尾）':''),r.stderr||'（空）'].join('\n')
}
function configurePanel(x){
 const entries=x.files.filter(n=>n.endsWith('.py'))
 const cfg=x.run_config
 el('entry').replaceChildren(new Option(entries.length?'请选择入口文件':'未找到 Python 文件',''),
   ...entries.map(n=>new Option(n,n)))
 el('entry').value=cfg?.entry||''
 el('arguments').value=cfg?.arguments||''
 el('runTimeout').value=cfg?.timeout||45
 el('recommend').textContent='由 AI 推荐'
 el('runNotice').textContent=entries.length&&!cfg?'修改与运行模式需要先保存入口。':''
 el('runOutput').hidden=true
 for(const id of ['recommend','saveEntry','runNow'])el(id).disabled=!entries.length||!!x.waiting
 if(x.waiting)el('runNotice').textContent='当前任务等待回答，继续任务将沿用原配置。'
 el('runNow').textContent=x.diff?'保存并运行草稿':'保存并运行'
}
async function workspaceAction(kind){
 if(busy)return
 const info=el('runNotice')
 const payload=()=>({chat:selected(),version:state.version,revision:state.revision,config_id:state.config_id})
 async function call(op,fields={}){
  const result=await post({...payload(),op,...fields})
  if(result.error)throw Error(result.error)
  return result
 }
 if(kind==='recommend'&&!deepseekKey&&!saved&&!state.model){
  info.textContent='请先从侧栏配置 DeepSeek。';return
 }
 if(kind!=='recommend'&&(!el('entry').value||!el('runTimeout').reportValidity())){
  info.textContent='请选择运行入口，超时为 1 到 45 秒。';return
 }
 setBusy(true)
 const controls=space.querySelectorAll('button,input,select')
 const disabled=Array.from(controls,b=>b.disabled)
 controls.forEach(b=>b.disabled=true)
 el('runOutput').hidden=true
 try{
  if(kind==='recommend'){
   info.textContent='只读 Agent 正在查看项目说明和源码，最多 6 轮…'
   const result=await call('recommend',{deepseek_key:deepseekKey||undefined})
   el('entry').value=result.entry
   el('recommend').textContent='由 AI 推荐'
   info.textContent='已推荐 '+result.entry+'（'+result.calls+' 轮），请确认并保存。'
   return
  }
  const settings={entry:el('entry').value,arguments:el('arguments').value,timeout:el('runTimeout').valueAsNumber}
  if(!state.run_config||Object.keys(settings).some(k=>settings[k]!==state.run_config[k])){
   const updated=await call('configure',settings)
   state=updated
   el('arguments').value=updated.run_config.arguments
  }
  if(kind==='save'){space.close();return}
  info.textContent='正在 Docker 中运行 '+state.run_config.entry+'…'
  const result=await call('run')
  render(result.state)
  el('runOutput').textContent=formatReport(result.report)
  el('runOutput').hidden=false
  info.textContent='运行结束'
  el('runOutput').scrollIntoView({block:'nearest'})
 }catch(e){
  info.textContent=e.message
  if(kind==='recommend')el('recommend').textContent='重试推荐'
 }finally{
  controls.forEach((b,i)=>b.disabled=disabled[i])
  setBusy(false)
 }
}
space.oncancel=e=>{if(busy)e.preventDefault()}
el('recommend').onclick=()=>workspaceAction('recommend')
el('saveEntry').onclick=()=>workspaceAction('save')
el('runNow').onclick=()=>workspaceAction('run')
el('runDraft').onclick=()=>{configurePanel(state);space.showModal();if(state.run_config)workspaceAction('run')}
function renderQuestion(w){
 const card=node(chat,'section','','clarify')
 card.setAttribute('aria-live','polite')
 node(card,'strong',w.stale?'工作区已更新':'等待你的回答')
 node(card,'p',w.question)
 if(w.draft)node(fold(card,'查看已暂存的修改'),'pre',w.draft)
 if(!w.stale&&w.options.length){
  const options=node(card,'div','','choices')
  for(const text of w.options)node(options,'button',text).onclick=()=>{
   el('q').value=text
   el('q').focus()
  }
 }
 const cancel=node(card,'button','取消本次任务','plain')
 cancel.onclick=()=>{
  if(!w.draft||confirm('取消将放弃本次任务暂存的修改，确定取消吗？'))request('cancel_wait')
 }
 card.scrollIntoView({block:'nearest'})
}
function render(x){
 const previous=selected()
 state=x
 saved=x.saved
 const c=x.current,mode=c?.mode
 if(c)sessionStorage.setItem('currentChat',c.id)
 else sessionStorage.removeItem('currentChat')
 if(previous!==selected()){
  const draft=inputs.get(selected())
  el('q').value=draft?.text||''
  el('rules').value=draft?.rules||''
  el('engine').value=draft?.engine||(mode==='rag'?(x.files.some(n=>/\.py$/i.test(n))?'symbols':'dense'):'tf')
 }
 updateModes()
 sidebar()
 el('title').textContent=c?.title||'新建对话'
 el('badge').hidden=!c
 el('badge').textContent=c?modes[mode][0]:''
 el('count').textContent=x.files.length||'未导入'
 el('project').textContent=x.project+' · '+x.files.length+' 个文件'
 el('tree').replaceChildren()
 if(!x.files.length)el('tree').textContent='还没有文件，请导入项目或打开示例。'
 for(const name of x.files)node(el('tree'),'div',name)
 configurePanel(x)
 space.querySelectorAll('[data-op=download]').forEach(b=>b.disabled=!x.files.length)
 chat.replaceChildren()
 document.querySelector('footer').hidden=!c
 if(!c){chooseMode();return}
 el('rules').hidden=mode!=='edit'||!!x.waiting
 el('q').placeholder=x.waiting?'直接回答，或选择候选项后按 Enter 继续…':'输入问题，按 Enter 发送…'
 el('q').disabled=!!x.waiting?.stale
 el('engine').hidden=!['retrieve','rag'].includes(mode)
 const agent=['model','edit'].includes(mode)&&!!state.exploration_budget
 el('toolMode').textContent=!agent&&el('engine').hidden?modes[mode][0]:''
 el('exploreControls').hidden=!agent
 if(agent){
  const prefs=JSON.parse(sessionStorage.getItem('explore-'+c.id)||'{}')
  el('tokenBudget').value=x.waiting?.budget||prefs.token_budget||state.exploration_budget
 }
 el('delta').textContent=x.diff
 el('draft').hidden=!x.diff
 el('quick').replaceChildren()
 if(!x.messages.length){
  const hero=node(chat,'div','','welcome')
  node(hero,'span','','icon '+mode).append(icon(mode))
  node(hero,'h1',modes[mode][0])
  node(hero,'p',x.files.length?x.project+' · '+modes[mode][1]:'请先在工作区导入文件或打开示例。')
  if(!x.files.length)node(hero,'button','打开工作区','go').onclick=()=>space.showModal()
  else{
   const prompts=mode==='offline'?['查看项目结构','生成文档','生成测试']:
       mode==='edit'?['运行当前入口并解释输出','分析影响运行结果的因素并提出优化建议']:
       ['README 项目介绍','项目的入口在哪里？','错误处理']
   for(const text of prompts)node(el('quick'),'button',text).onclick=()=>{el('q').value=text;el('q').focus()}
  }
 }
 for(const m of x.messages){
  if(m.q)node(chat,'pre',m.q,'me')
  for(const exchange of m.exchanges||[]){
   node(chat,'pre',exchange.question)
   node(chat,'pre',exchange.reply,'me')
  }
  if(m.trace)showTrace(m.trace)
  if(m.stopped?.length){
   const detail=fold(chat,'已停止 · 查看已执行步骤','trace')
   const body=node(detail,'div','','traceBody')
   for(const e of m.stopped)step(body,e.title,e.details?.['开始时间（秒）']+' 秒')
  }
  if(m.error)node(chat,'pre',m.error,'warn')
  if(m.answer)node(chat,'pre',m.answer.replace(/^本地检索结果（未调用模型）/,'本地检索结果（未调用大模型）'))
 }
 if(x.waiting){renderQuestion(x.waiting);return}
 const last=chat.querySelectorAll('.me')
 const anchor=last[last.length-1]
 if(anchor)anchor.scrollIntoView({block:'start'})
 else chat.scrollTop=chat.scrollHeight
}
function hint(){
 if(!state?.current)return
 const mode=state.current.mode
 el('hint').textContent={
  offline:'本地处理，不调用模型。',retrieve:'本地检索，不调用模型。展开追踪可查看排名。',
  rag:'检索后回答，最多携带本对话最近四轮。相关源码与问答会发送到模型。',
  model:'只读分析 · 最多携带本对话最近四轮，相关源码与问答会发送到模型。',
  edit:'模型可读取相关源码和本对话最近四轮。确认后才会应用草稿。'
 }[mode]
 if(state.waiting){
  el('hint').textContent=state.waiting.stale?'项目已改变，不能在新版本上恢复。请先复制所需草稿再取消。':'暂停中 · 不消耗 Token。发送后继续原任务，勿提供密钥。'
  return
 }
 if(mode==='edit')el('hint').textContent=(state.run_config?'入口 '+state.run_config.entry:'请在工作区选择入口')+' · 运行结果和相关代码会发送给模型，草稿需确认后应用。'

}
function setBusy(flag){
 busy=flag
 for(const id of ['sendQuestion','settings','newChat','openSpace','engine','tokenBudget'])el(id).disabled=flag
 el('tokenBudget').disabled=flag||!!state?.waiting
 el('sendQuestion').disabled=flag||!!state?.waiting?.stale
 const card=chat.querySelector('.clarify')
 if(card)card.inert=flag
 el('threads').inert=flag
 el('quick').inert=flag
 el('draft').inert=flag
 if(flag)el('hint').textContent='处理中…'
 else hint()
}
async function request(op,data={}){
 if(busy)return
 const current=state?.current
 const body={op,chat:selected(),version:state?.version,revision:state?.revision,...data}
 setBusy(true)
 try{
  const streaming=op==='ask'&&(current.mode==='model'||(current.mode==='edit'&&state.stream_edit))
  const x=streaming?await streamAgent(body,current.mode==='edit'):await post(body)
  if(x.error)throw Error(x.error)
  if(x.zip){
   const a=document.createElement('a')
   a.href=URL.createObjectURL(new Blob([Uint8Array.from(atob(x.zip),c=>c.charCodeAt(0))]))
   a.download='DevPilot-workspace.zip';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000)
   return
  }
  if(!x.chats)throw Error('请使用新版 DevPilot 工作台。')
  if(op==='delete'){inputs.delete(data.chat);sessionStorage.removeItem('explore-'+data.chat)}

  render(x)
  if(x.current?.mode==='edit'&&!x.run_config&&!space.open){space.showModal();return}
  if((op==='new'||x.waiting)&&x.files.length)el('q').focus()
 }catch(e){
  if(op==='ask'&&state){
   render(state)
   if(!el('q').value)el('q').value=data.q
   else{
    const failed=node(chat,'div','','unsent')
    node(failed,'small','上次发送未确认，可复制原文重试。')
    node(failed,'pre',data.q)
    chat.scrollTop=chat.scrollHeight
   }
  }
  notice(e.message)
 }finally{setBusy(false)}
}
function ask(){
 const c=state?.current,q=el('q').value.trim()
 if(!q||busy||!c)return
 if(!state.files.length||(c.mode==='edit'&&!state.run_config)){space.showModal();return}
 if(state.diff){notice('请先处理当前对话的草稿。');return}
 const model=['rag','model','edit'].includes(c.mode)
 if(model&&!deepseekKey&&!saved&&!state.model){el('settings').click();return}
 const agent=!el('exploreControls').hidden
 if(agent&&!el('tokenBudget').reportValidity())return
 const engine=el('engine').value
 el('q').value=''
 inputs.delete(c.id)
 el('q').focus()
 el('quick').replaceChildren()
 chat.querySelector('.welcome')?.remove()
 node(chat,'pre',q,'me')
 chat.scrollTop=chat.scrollHeight
 request('ask',{q,resume:!!state.waiting,config_id:state.config_id,...(agent?explorationSettings():{}),constraints:c.mode==='edit'?el('rules').value:'',
  symbols:engine==='symbols',python_only:engine==='python',hybrid:engine==='hybrid',
  tfidf:engine==='tf',semantic:engine==='dense',deepseek_key:model&&deepseekKey||undefined})
}
el('newChat').onclick=()=>{
 if(busy||!state)return
 rememberInput()
 closeRail()
 chat.replaceChildren()
 document.querySelector('footer').hidden=true
 el('title').textContent='新建对话'
 el('badge').hidden=true
 el('threads').querySelector('.current')?.classList.remove('current')
 chooseMode()
}
el('menu').onclick=()=>document.body.classList.add('open')
el('hideMenu').onclick=el('shade').onclick=closeRail
el('openSpace').onclick=()=>{configurePanel(state);space.showModal()}
el('sendQuestion').onclick=ask
el('q').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){e.preventDefault();if(!e.repeat)ask()}}
document.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>b.closest('dialog').close())
el('manageForm').onsubmit=e=>{
 e.preventDefault()
 const title=el('chatName').value.trim()
 if(!title){el('chatName').focus();return}
 el('manage').close()
 rememberInput()
 manage('rename',{title})
}
function manage(op,data={}){
 const target=editing.id,active=selected()
 closeRail()
 request(op,{chat:target,active,...data})
}
el('remove').onclick=()=>{
 el('manage').close()
 el('removeText').textContent='将删除「'+editing.title+'」的消息、记忆和未应用草稿。已应用的文件改动会保留。此操作无法撤销。'
 el('confirmDelete').showModal()
}
el('deleteNow').onclick=()=>{
 el('confirmDelete').close()
 manage('delete')
}
for(const button of document.querySelectorAll('[data-op]'))button.onclick=()=>{
 const op=button.dataset.op
 if(op==='demo')rememberInput()
 space.close()
 request(op,{empty:!state.files.length,sample:button.dataset.sample})
}
function encode(f){return new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(r.result.split(',')[1]);r.onerror=reject;r.readAsDataURL(f)})}
for(const id of ['zip','folder']){
 el(id==='zip'?'chooseZip':'chooseFolder').onclick=()=>el(id).click()
 el(id).onchange=async e=>{
  const fs=[...e.target.files].filter(f=>!f.webkitRelativePath.split('/').some(p=>p.startsWith('.')||['venv','node_modules','__pycache__','build','dist'].includes(p)))
  e.target.value=''
  if(!fs.length||fs.length>1500||fs.reduce((n,f)=>n+f.size,0)>20000000){window.alert('请选择 20 MB 以内、最多 1500 个文件的项目');return}
  try{
   const name=id==='zip'?fs[0].name.replace(/\.zip$/i,''):fs[0].webkitRelativePath.split('/')[0]
   const data=id==='zip'?{zip:await encode(fs[0])}:{files:await Promise.all(fs.map(async f=>[f.webkitRelativePath,await encode(f)]))}
   space.close();rememberInput()
   request('import',{name,empty:!state.files.length,...data})
  }catch{window.alert('读取文件失败，请重新选择。')}
 }
}
request('state',{chat:sessionStorage.getItem('currentChat')})
