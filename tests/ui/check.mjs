// 介面檢查：假資料、無畫面瀏覽器。由 mac/check.zsh 執行；規則見 docs/design/holdings-page.md
// 用法：node tests/ui/check.mjs [截圖資料夾]
import {spawn} from "child_process"; import {readFileSync,mkdtempSync,writeFileSync,rmSync,mkdirSync} from "fs"; import {tmpdir} from "os"; import {join} from "path";
const ROOT=new URL("../../",import.meta.url).pathname,BASE="http://127.0.0.1:8797",SHOTS=process.argv[2],profile=mkdtempSync(join(tmpdir(),"holdings-ui-"));
const OVERLAP=readFileSync(new URL("overlap.js",import.meta.url),"utf8");
const wait=ms=>new Promise(r=>setTimeout(r,ms)); let bad=0,good=0;
const check=(ok,name,more="")=>{ok?good++:(bad++,console.log(`✗ ${name}${more?`\n    - ${more}`:""}`))};
const server=spawn(join(ROOT,".venv/bin/python"),["tests/ui/fake_server.py"],{cwd:ROOT,stdio:["ignore","ignore","inherit"]});
const chrome=spawn("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",["--headless=new","--remote-debugging-port=9344",`--user-data-dir=${profile}`,"--no-first-run","about:blank"],{stdio:"ignore"});
const until=async(fn,what,ms=15000)=>{const end=Date.now()+ms;for(;;){try{const v=await fn();if(v)return v}catch(e){if(Date.now()>end)throw e}if(Date.now()>end)throw Error("等不到 "+what);await wait(40)}};
const WIDTHS=[360,393,744,1024,1440,1920],TABS=["home","hold","watch","plan","alert","news","etf"];
try{
  await until(()=>fetch(BASE+"/mode/ok").then(r=>r.ok),"假伺服器");
  const page=await until(async()=>(await (await fetch("http://127.0.0.1:9344/json")).json()).find(x=>x.type==="page"),"Chrome");
  const ws=new WebSocket(page.webSocketDebuggerUrl);await new Promise(r=>ws.onopen=r); let id=0;const waiting={},errors=[];
  ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.id)waiting[m.id](m.result);if(m.method==="Runtime.exceptionThrown")errors.push(m.params.exceptionDetails.exception?.description?.split("\n")[0]||m.params.exceptionDetails.text)};
  const cdp=(method,params={})=>new Promise(r=>{waiting[++id]=r;ws.send(JSON.stringify({id,method,params}))});
  const ev=async x=>{const r=await cdp("Runtime.evaluate",{expression:x,awaitPromise:true,returnByValue:true});if(r.exceptionDetails)throw Error(x.slice(0,80)+" → "+(r.exceptionDetails.exception?.description||"").split("\n")[0]);return r.result.value};
  const mode=m=>fetch(`${BASE}/mode/${m}`);
  // getAnimations() 不包含展開收合（::details-content），所以另外看高度停了沒
  const quiet=()=>until(()=>ev(`(async()=>{const f=()=>new Promise(r=>requestAnimationFrame(r)),h=()=>[...document.querySelectorAll("#app details")].map(e=>e.getBoundingClientRect().height).join();await f();await f();const a=h();for(let i=0;i<4;i++)await f();return a===h()})().then(ok=>ok&&!document.querySelector(".busy,.skel")&&!/載入中|重試中/.test(document.querySelector("#app").innerText)&&!document.getAnimations().some(a=>a.playState==="running"))`),"畫面安靜");
  const size=(w,h=900)=>cdp("Emulation.setDeviceMetricsOverride",{width:w,height:h,deviceScaleFactor:1,mobile:w<1000});
  const theme=t=>cdp("Emulation.setEmulatedMedia",{features:[{name:"prefers-color-scheme",value:t}]});
  const open=async()=>{await cdp("Page.navigate",{url:`${BASE}/?${++id}`});await until(()=>ev(`typeof loadData==="function"&&document.readyState==="complete"&&(!!D||!!document.querySelector("[data-retry]"))`),"網頁");await quiet()};
  const show=async t=>{await ev(t==="plan"?`(go("watch"),document.querySelector('[data-k="wv"][data-v="plan"]').click())`:t==="watch"?`(go("watch"),document.querySelector('[data-k="wv"][data-v="list"]').click())`:`go("${t}")`);await quiet()};
  const shot=async name=>{if(!SHOTS)return;mkdirSync(SHOTS,{recursive:true});const [w,h]=await ev("[innerWidth,document.documentElement.scrollHeight]"),r=await cdp("Page.captureScreenshot",{format:"png",captureBeyondViewport:true,clip:{x:0,y:0,width:w,height:Math.min(h,2600),scale:1}});writeFileSync(join(SHOTS,name+".png"),Buffer.from(r.data,"base64"))};
  await cdp("Runtime.enable");await cdp("Page.enable");
  const measure=`(()=>{const W=document.documentElement.clientWidth,seen=e=>{const r=e.getBoundingClientRect();return r.width&&r.height&&getComputedStyle(e).visibility!=="hidden"},name=e=>e.tagName+"."+e.className+" "+(e.innerText||"").slice(0,16).replace(/\\n/g," ");
    const all=[...document.querySelectorAll("body *")].filter(seen);
    const rgb=c=>{const m=c.match(/[\\d.]+/g).map(Number);if(c.startsWith("color("))for(let i=0;i<3;i++)m[i]*=255;return[m[0],m[1],m[2],m[3]??1]},over=(a,b)=>[0,1,2].map(i=>a[i]*a[3]+b[i]*(1-a[3])).concat(1);
    const lum=c=>{const v=c.slice(0,3).map(x=>(x/=255)<=.03928?x/12.92:((x+.055)/1.055)**2.4);return .2126*v[0]+.7152*v[1]+.0722*v[2]};
    const back=e=>{const st=[];for(let n=e;n;n=n.parentElement){const c=rgb(getComputedStyle(n).backgroundColor);st.push(c);if(c[3]===1)break}return st.reverse().reduce((b,c)=>over(c,b),[255,255,255,1])};
    const low=all.filter(e=>!e.closest("svg,:disabled")&&[...e.childNodes].some(n=>n.nodeType===3&&n.textContent.trim())).map(e=>{const b=back(e),f=over(rgb(getComputedStyle(e).color),b),[x,y]=[lum(f),lum(b)].sort((p,q)=>q-p);return[(x+.05)/(y+.05),e]}).filter(([r])=>r<4.5).map(([r,e])=>r.toFixed(2)+" "+name(e));
    return{scroll:document.documentElement.scrollWidth-W,out:all.filter(e=>{const r=e.getBoundingClientRect();return(r.right>W+1||r.left<-1)&&!e.closest(".seg,svg,.cols")}).slice(0,3).map(name),
      small:all.filter(e=>e.matches("button,summary,select")).filter(e=>{const r=e.getBoundingClientRect();return r.height<33.5||r.width<33.5}).slice(0,3).map(e=>name(e)+" "+Math.round(e.getBoundingClientRect().height)),
      cut:all.filter(e=>e.matches("button")&&!e.closest(".switch")&&e.scrollWidth>e.clientWidth+1).slice(0,3).map(name),
      unnamed:all.filter(e=>e.matches("button")&&!e.innerText.trim()&&!e.getAttribute("aria-label")).length,low:[...new Set(low)].slice(0,4)}})()`;

  // 1. 每個寬度、每個分頁、深淺色：不超出畫面、按得到、看得清楚
  for(const w of WIDTHS)for(const t of ["light","dark"]){
    await size(w);await theme(t);await open();
    for(const tab of TABS){await show(tab);
      await ev(`document.querySelectorAll("#app details").forEach((e,i)=>{if(i<2)e.open=true})`),await quiet();
      const o=await ev(OVERLAP);check(!o.length,`${w} ${t} ${tab} 文字沒有打架`,o.join(" | "));
      const m=await ev(measure),at=`${w} ${t} ${tab}`;
      check(m.scroll<=0,`${at} 不能左右捲動`,`多 ${m.scroll}px`);check(!m.out.length,`${at} 沒有超出畫面`,m.out.join(" | "));check(!m.small.length,`${at} 可以按的至少 34`,m.small.join(" | "));
      check(!m.cut.length,`${at} 按鈕文字沒有被截斷`,m.cut.join(" | "));check(!m.unnamed,`${at} 圖示按鈕都有名稱`);check(!m.low.length,`${at} 文字對比至少 4.5`,m.low.join(" | "));
      if(w===393||w===1440)await shot(`${w}-${t}-${tab}`)}}

  // 1b. 手機字體放大三成、只有幾天的實際紀錄
  const big=`(()=>{const s=document.createElement("style");s.textContent=[...document.styleSheets[0].cssRules].map(r=>r.cssText).join("\\n").replace(/font-size: ([\\d.]+)px/g,(m,v)=>"font-size: "+v*1.3+"px").replace(/font: 15px/,"font: 19.5px");document.head.append(s)})()`;
  for(const w of [360,384]){await size(w);await theme("dark");await open();await ev(big);
    for(const tab of TABS){await show(tab);await ev(`document.querySelectorAll("#app details").forEach((e,i)=>{if(i<2)e.open=true})`);await quiet();const o=await ev(OVERLAP),x=await ev("document.documentElement.scrollWidth-document.documentElement.clientWidth");check(!o.length&&x<=0,`${w} 字體放大三成 ${tab} 不打架、不超出`,o.join(" | ")+` 多 ${x}px`)}}
  for(const w of [360,1440])for(const n of [0,1,2,3]){await size(w);await open();await ev(`(D.history=D.history.slice(0,${n}),S.mode="history",render())`);const o=await ev(OVERLAP);check(!o.length&&await ev('$("#chart").innerText.trim().length>0||!!$("#chart svg")'),`${w} 實際紀錄 ${n} 天：有畫面、日期不重疊`,o.join(" | "))}

  // 1c. 價格要寫是哪一天的；定期定額提醒只在總覽、持股；寬螢幕持股右邊不留一大塊空白
  await size(393);await theme("dark");await open();
  await show("watch");check(await ev(`/台股價格 12\\/23 收盤，1 檔較舊/.test($("#app").innerText)`),"追蹤清單寫出價格日期");
  await show("etf");check(await ev(`/台股價格 12\\/23 收盤/.test($("#app").innerText)&&!document.querySelector("#app .name .pill.hot")`),"成分股寫出價格日期，持有不用警示色");
  await ev("D.dca_pending=2");
  for(const t of TABS){await show(t);check(await ev(`/定期定額扣款還沒/.test($("#app").innerText)`)===["home","hold"].includes(t),`${t} 定期定額提醒只在總覽、持股`)}
  await size(1440);await open();await show("hold");check(await ev(`(()=>{const r=s=>document.querySelector(s).getBoundingClientRect(),h=r(".c-hold"),c=[...document.querySelectorAll(".rail .card")].map(e=>e.getBoundingClientRect());return c.length>=4&&c.every(x=>x.left>=h.right)&&Math.abs(c[0].top-h.top)<2})()`),"1440 持股：比重、報酬、壓力測試排在表格右邊");

  // 1d. 籌碼和基本面：列表看得到連買連賣、點開有四塊、失敗要說出來；電腦版點名稱展開
  await size(393);await open();await show("hold");await until(()=>ev("!!H"),"籌碼");await quiet();
  check(await ev(`/外資連賣 6 天/.test(document.querySelector('.mlist details[data-key*="1101"] summary').innerText)`),"持股列表直接看得到連續買賣超");
  await ev(`document.querySelector('.mlist details[data-key*="1101"]').open=true`);await quiet();
  check(await ev(`["重點","三大法人","融資融券","大戶持股","基本面"].every(t=>document.querySelector('.mlist details[open]').innerText.includes(t))`),"點開持股有籌碼和基本面");
  check(await ev(`/融資融券抓不到/.test(document.querySelector('.mlist details[data-key*="3303"]').textContent)`),"少一項時寫出抓不到哪一項");await shot("deep-393");
  await show("watch");await ev(`document.querySelector('.wgrid details').open=true`);await until(()=>ev(`/三大法人/.test(document.querySelector('.wgrid details').innerText)`),"追蹤清單籌碼");await quiet();check(!(await ev(OVERLAP)).length,"追蹤清單展開不打架");await shot("deep-watch");
  await size(1440);await open();await show("hold");await until(()=>ev(`!!document.querySelector("[data-x]")`),"電腦版籌碼");
  await ev(`document.querySelector("[data-x]").click()`);await quiet();check(await ev(`!!document.querySelector(".xrow .deep")&&document.querySelector("[data-x]").getAttribute("aria-expanded")==="true"`),"電腦版點名稱展開");
  {const m=await ev(measure),o=await ev(OVERLAP);check(m.scroll<=0&&!m.out.length&&!m.low.length&&!o.length,"電腦版展開後不超出、看得清楚",[...m.out,...m.low,...o].join(" | "))}await shot("deep-1440");
  await ev(`document.querySelector("[data-x]").click()`);check(await ev(`!document.querySelector(".xrow")`),"再點一次收起");

  // 2. 失敗：說出來、可以重試、重試後恢復；不能顯示成沒有資料
  await size(393);await theme("dark");await mode("fail");await open();
  check(await ev(`!!document.querySelector('[data-retry="data"]')&&/連不上/.test($("#app").innerText)`),"第一次就連不上：有原因和重試");await shot("fail-first");
  await mode("ok");await ev(`document.querySelector("[data-retry]").click()`);await until(()=>ev("!!D"),"重試後恢復");await quiet();
  for(const [tab,key] of [["watch","watch"],["plan","plan"],["news","news"]]){
    await open();await mode("fail");await show(tab);await until(()=>ev(`!!document.querySelector('[data-retry="${key}"]')`),tab+" 的重試").catch(()=>{});
    check(await ev(`!!document.querySelector('#app [role=alert]')&&!!document.querySelector('[data-retry="${key}"]')`),`${tab} 失敗時有原因和重試`);
    await mode("ok");await ev(`document.querySelector('[data-retry="${key}"]')?.click()`);
    check(await until(()=>ev(`!!document.querySelector("#app details")`),"恢復").catch(()=>false),`${tab} 重試後恢復`)}
  await show("watch");await mode("fail");await ev("loadWatch()");check(await ev(`document.querySelectorAll("#app details").length===40&&/顯示上次的內容/.test($("#app").innerText)`),"更新失敗時保留已載入的清單並說明");
  await ev("loadData(true)");check(await ev(`!!document.querySelector('[data-retry="data"]')`),"總覽資料更新失敗時有重試");
  await ev("loadLive()");await ev("loadLive()");await show("home");check(await ev(`/即時價抓不到/.test($("#app").innerText)`),"即時價連續失敗兩次要說");
  await mode("ok");await open();await ev(`(D.days=[],D.days_error=true,render())`);check(await ev(`/重要日子讀不到/.test($("#app").innerText)`),"總覽：行事曆讀不到要說");
  await show("alert");check(await ev(`/讀不到行事曆/.test($("#app").innerText)`),"提醒：行事曆讀不到要說");

  // 3. 沒有內容
  await mode("empty");await open();for(const t of TABS){await show(t);check((await ev(`$("#app").innerText.trim().length`))>20,`沒有內容時 ${t} 有說明`)}await mode("ok");

  // 4. 更新不打斷：展開的列、讀到一半的內容、捲動位置
  await open();await show("watch");await ev(`(document.querySelectorAll("#app details")[12].open=true,document.querySelectorAll("#app details")[12].scrollIntoView())`);await quiet();
  const y=await ev("Math.round(scrollY)");await ev("loadData(true)");await until(()=>ev(`!$("#refresh").classList.contains("busy")`),"更新完");await quiet();
  check(await ev(`document.querySelectorAll("#app details")[12].open&&/近 1 個月/.test(document.querySelectorAll("#app details")[12].innerText)`),"更新後展開的列還開著，內容還在");
  check(Math.abs(await ev("scrollY")-y)<2,"更新後停在原本的位置",`${y} → ${await ev("scrollY")}`);
  await show("home");await ev(`go("watch")`);await quiet();check(Math.abs(await ev("scrollY")-y)<2,"切回分頁時回到原本的位置",`${y} → ${await ev("scrollY")}`);

  // 4b. 資料過期：先顯示上次的內容，背景更新完再換
  await mode("stale");await cdp("Page.navigate",{url:`${BASE}/?stale`});
  check(await until(()=>ev(`typeof D!=="undefined"&&!!D&&/淨資產/.test($("#app").innerText)&&$("#refresh").classList.contains("busy")`),"先顯示",3000).catch(()=>false),"更新中就先看得到上次的內容");
  await mode("ok");check(await until(()=>ev(`!D.refreshing&&!$("#refresh").classList.contains("busy")`),"更新完",6000).catch(()=>false),"背景更新完會換成新的內容");

  // 5. 回應晚到、連點
  await open();await mode("slow");await ev(`(go("news"),go("hold"))`);await until(()=>ev("!!N"),"晚到的公告");check(await ev(`S.tab==="hold"&&!!document.querySelector(".c-hold")`),"等的時候換分頁，晚到的回應不會切走畫面");
  await ev(`(window.n=0,window.f0=fetch,window.fetch=(...a)=>(String(a[0]).startsWith("/api/data")&&n++,f0(...a)),$("#refresh").click(),$("#refresh").click())`);await until(()=>ev(`!$("#refresh").classList.contains("busy")`),"更新完");check(await ev("n")===1,"連點重新整理只送一次");

  // 5b. 動畫：真的有播、方向對、只動允許的屬性
  await mode("ok");await size(393);await theme("dark");await open();
  const frame="new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))",running=`document.getAnimations().filter(a=>a.playState==="running")`;
  const props=`[...new Set(document.getAnimations().flatMap(a=>a.transitionProperty||(a.effect.getKeyframes?.()||[]).flatMap(k=>Object.keys(k).filter(x=>!["offset","easing","composite","computedOffset"].includes(x)))))]`;
  check(await ev(`(go("hold"),${frame}.then(()=>getComputedStyle($("#app")).getPropertyValue("--from").trim()==="28px"&&${running}.some(a=>a.animationName==="en")))`),"往右換分頁：內容從右邊滑入");
  check(await ev(`${running}.some(a=>a.effect.target?.className==="bubble")`),"分頁底色會滑過去");await quiet();
  check(await ev(`(go("home"),$("#app").style.getPropertyValue("--from")==="-28px")`),"往左換分頁：內容從左邊滑入");await quiet();
  const bubble=async()=>ev(`(()=>{const a=$(".bubble").getBoundingClientRect(),b=$("#nav [aria-current]").getBoundingClientRect();return Math.max(Math.abs(a.left-b.left),Math.abs(a.top-b.top),Math.abs(a.width-b.width))})()`);
  for(const w of [360,1024,1440,2200]){await size(w);await wait(200);/* 改視窗大小有 100ms 的延遲 */await quiet();check(await bubble()<1.5,`${w} 分頁底色對齊選中的分頁`,`差 ${await bubble()}px`)}
  await size(393);await open();await show("hold");await until(()=>ev("!!H"),"籌碼");await quiet();await ev(`document.querySelector(".mlist").scrollIntoView()`);check(await ev(`(document.querySelector('.mlist [data-sort="pnl"]').click(),${running}.filter(a=>a.effect.target?.matches?.("details")).length>=2)`),"排序後列會滑到新位置");
  check(await ev(`document.getAnimations().filter(a=>a.effect.target?.matches?.("details")&&a.effect.getKeyframes().some(k=>/translateY/.test(k.transform))).every(a=>!/rgba\\(0, 0, 0, 0\\)/.test(getComputedStyle(a.effect.target).backgroundColor))`),"移動中的列有底色，交錯時文字不會疊在一起");
  check((await ev(props)).every(x=>["transform","opacity","color","background-color","backgroundColor","visibility"].includes(x)),"排序和換頁只動位移、透明度、顏色",(await ev(props)).join(","));await quiet();
  const tall=`document.querySelector("#app .mlist details").offsetHeight`,h0=await ev(tall);await ev(`document.querySelector("#app .mlist details").open=true`);const mid=await ev(`new Promise(r=>setTimeout(()=>r(${tall}),90))`);await quiet();const h1=await ev(tall);
  check(h0<mid&&mid<h1,"展開時高度慢慢長出來",`${h0} → ${mid} → ${h1}`);await ev(`document.querySelector("#app .mlist details").open=false`);const back=await ev(`new Promise(r=>setTimeout(()=>r(${tall}),90))`);await quiet();check(back>h0&&back<h1&&await ev(tall)===h0,"收合時高度慢慢縮回去",`${h1} → ${back} → ${await ev(tall)}`);
  await show("watch");check(!await ev(`$("#totop").classList.contains("on")`),"在最上面時沒有回到頂端");await ev("scrollTo(0,2000)");await until(()=>ev(`$("#totop").classList.contains("on")`),"回到頂端").catch(()=>{});await quiet();
  check(await ev(`(()=>{const r=$("#totop").getBoundingClientRect(),n=$("#nav").getBoundingClientRect();return r.width===44&&r.bottom<=n.top-4&&document.elementFromPoint(r.x+22,r.y+22)?.closest("#totop")!=null})()`),"往下捲後出現回到頂端，不壓到分頁列");
  await ev(`$("#totop").click()`);check(await until(()=>ev("scrollY===0"),"捲回去",4000).catch(()=>false),"按了會回到最上面");

  // 5c. 提醒：先看到提醒價位，已觸及排前面，維持率也算一條
  await show("alert");check(await ev(`document.querySelector("#app .card").innerText.includes("提醒價位")&&[...document.querySelectorAll("#app .card")].every((e,i,a)=>!i||e.getBoundingClientRect().top>=a[0].getBoundingClientRect().top)`),"提醒分頁最上面是提醒價位");
  check(await ev(`(()=>{const a=alerts().map(x=>x.hit);return a.lastIndexOf(true)<(a.indexOf(false)+1||99)&&alerts().some(x=>x.name.startsWith("整戶維持率"))&&alerts().length===D.rules.length+1})()`),"已觸及排前面，維持率也列進去");
  await ev(`localStorage.removeItem("seenHits")`);await open();const hits=await ev("alerts().filter(x=>x.hit).length");
  check(hits>0&&await ev(`+$("#nav em")?.textContent`)===hits,"沒看過的提醒會顯示數字");
  await show("alert");check(await ev(`!$("#nav em")&&[...document.querySelectorAll(".c-rule .pill.buy")].length===${hits}`),"打開提醒分頁：數字消失，新的標「新」");
  await show("home");check(await ev(`!$("#nav em")&&!document.querySelector(".pill.buy")`),"看過就不再顯示數字");await open();check(await ev(`!$("#nav em")`),"重新打開也不再顯示看過的");
  await ev(`(()=>{const x=D.rules.find(x=>x.hit);window.r0={...x};x.hit=false;x.gap=.05;render();Object.assign(x,window.r0);render()})()`);check(await ev(`$("#nav em")?.textContent`)==="1","離開提醒價後再碰到，才又算新的");

  // 5e. 股數和成本不用點開就看得到
  await show("hold");check(await ev(`[...document.querySelectorAll(".mlist summary")].every(e=>/[張股] · 成本/.test(e.innerText))&&document.querySelectorAll(".mlist summary").length===D.positions.length`),"手機列表直接顯示股數和成本");
  // 5d. 持股分頁的風險與報酬
  await show("hold");for(const t of ["持股交易狀態","真正的比重","報酬與股利","融資壓力測試"])check(await ev(`[...document.querySelectorAll("#app h2")].some(e=>e.textContent===${JSON.stringify(t)})`),`持股有「${t}」`);
  await ev(`(D.flags={items:[],error:true},D.ledger=null,D.exposure=null,render())`);check(await ev(`/不代表沒有/.test($("#app").innerText)&&document.querySelectorAll('#app .card [role=alert]').length>=2`),"抓不到注意股、算不出報酬時要說，不能當成沒有");

  // 6. 新版本、減少動態效果
  await mode("newpage");await open();check(await ev(`!!document.querySelector("[data-reload]")`),"網頁有新版本時會提示");await mode("ok");
  await cdp("Emulation.setEmulatedMedia",{features:[{name:"prefers-reduced-motion",value:"reduce"}]});await open();await until(()=>ev("!!H"),"籌碼");await ev(`(go("hold"),document.querySelector("#app .mlist details").open=true,document.querySelector('.mlist [data-sort="pnl"]').click())`);const still0=await ev(`document.querySelector("#app .mlist details[open]").offsetHeight`);await quiet();check(still0===await ev(`document.querySelector("#app .mlist details[open]").offsetHeight`)&&await ev("document.getAnimations().length")===0,"減少動態效果時沒有動畫");
  check(!errors.length,"沒有程式錯誤",[...new Set(errors)].slice(0,3).join(" | "));
}catch(e){check(false,"檢查中斷",e.message)}
finally{const gone=new Promise(r=>chrome.on("exit",r));chrome.kill();server.kill();await Promise.race([gone,wait(3000)]);try{rmSync(profile,{recursive:true,force:true})}catch(e){console.log("暫存資料夾沒刪掉："+e.code)}}
console.log(`${bad?"✗":"✓"} 介面檢查：通過 ${good}，沒通過 ${bad}`);process.exit(bad?1:0);
