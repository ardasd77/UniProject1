const { chromium } = require('playwright');
const http = require('http'), fs = require('fs'), path = require('path');
const root = __dirname;  // рядом лежат scene.html и node_modules с three
const srv = http.createServer((q,s)=>{ const p=path.join(root,decodeURIComponent(q.url.split('?')[0]));
  fs.readFile(p,(e,d)=>{ if(e){s.writeHead(404);s.end();return;} s.writeHead(200,{'content-type':p.endsWith('.js')?'text/javascript':'text/html'}); s.end(d);});}).listen(8765);
(async()=>{
  const b = await chromium.launch({args:['--use-angle=swiftshader','--enable-unsafe-swiftshader','--ignore-gpu-blocklist']});
  const jobs = process.argv.slice(2).map(j=>j.split(':'));
  for (const [s,w,h] of jobs){
    const p = await b.newPage({viewport:{width:+w,height:+h}});
    p.on('console',m=>console.log(s,m.text())); p.on('pageerror',e=>console.log(s,'ERR',e.message));
    await p.goto(`http://localhost:8765/scene.html?s=${s}&w=${w}&h=${h}`);
    await p.waitForFunction('window.DONE',null,{timeout:120000});
    await p.locator('canvas').screenshot({path:`${root}/out/${s}.png`, omitBackground:true});
    await p.close(); console.log('ok',s);
  }
  await b.close(); srv.close();
})();
