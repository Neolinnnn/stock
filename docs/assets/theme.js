/* 深淺色切換。放在 <head> 且不加 defer，畫面出現前就套用，避免先閃一下深色。 */
(function(){
  // github.io 同一帳號的所有專案共用 localStorage，故加上前綴
  const KEY='stock-theme', root=document.documentElement;
  let saved=null;
  try{ saved=localStorage.getItem(KEY); }catch{}      // 隱私模式可能禁止存取，用預設深色
  root.dataset.theme=saved==='light'?'light':'dark';

  // canvas 與圖表套件讀不到 CSS 變數：以 THEME.red、THEME['up-fill'] 即時取目前色票
  window.THEME=new Proxy({},{get:(_,k)=>getComputedStyle(root).getPropertyValue('--'+String(k)).trim()});

  document.addEventListener('DOMContentLoaded',()=>{
    const host=document.querySelector('header, .topbar');
    if(!host) return;
    const b=document.createElement('button');
    b.id='theme-toggle'; b.type='button';
    const label=()=>{
      const light=root.dataset.theme==='light';
      b.textContent=light?'🌙 深色':'☀️ 淺色';
      b.setAttribute('aria-label',light?'切換為深色':'切換為淺色');
    };
    b.onclick=()=>{
      root.dataset.theme=root.dataset.theme==='light'?'dark':'light';
      try{ localStorage.setItem(KEY,root.dataset.theme); }catch{}
      label();
      document.dispatchEvent(new Event('themechange'));   // 有圖表的頁面收到後重畫
    };
    label();
    const title=host.querySelector('h1, .title');
    title?title.after(b):host.append(b);
  });
})();
