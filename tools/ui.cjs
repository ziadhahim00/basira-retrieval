const {chromium}=require('playwright-core'),fs=require('fs'),path=require('path');
(async()=>{
 const [url,mode]=process.argv.slice(2),token=fs.readFileSync(0,'utf8').trim();
 const browser=await chromium.launch({channel:'chrome',headless:true});
 try{
 const page=await browser.newPage({viewport:{width:1440,height:1030},deviceScaleFactor:1.25});
 await page.addInitScript(k=>sessionStorage.setItem('basira-reader-token',k),token);await page.goto(url);
 await page.waitForFunction(()=>document.querySelector('#connection').textContent.includes('متصل'));
 if(await page.inputValue('#engine')!==mode)throw Error('default');
 const snap=async n=>page.screenshot({path:path.resolve(process.cwd(),'..',mode+'-'+n+'.png')});
 await page.fill('#query','فضل الصدقة');
 const doQuery=async()=>{let p=page.waitForResponse(r=>r.url().endsWith('/retrieve'),{timeout:180000});await page.click('#submit');let json=await (await p).json();if(json.engine.used!==mode||json.engine.fallback)throw Error('route');await page.waitForSelector('#results .controls');console.log('UI',json.engine.engine_id);};
 await doQuery();await snap('search');
 await page.locator('#results .controls button').first().click();await page.getByText('المرجع متاح ولم يتغير',{exact:true}).first().waitFor();await page.locator('#results details summary').first().click();await page.locator('#results').evaluate(e=>e.scrollIntoView());await snap('receipt');
 await page.evaluate(()=>window.scrollTo(0,0));await page.selectOption('#kind','quran_text');await page.fill('#query','2:256');await doQuery();await snap('reference');
 }finally{await browser.close()}
})().catch(e=>{console.error(e.message);process.exitCode=1});
