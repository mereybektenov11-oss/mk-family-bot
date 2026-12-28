"use strict";
const $ = id => document.getElementById(id);
const tabs = [...document.querySelectorAll('[role=tab]')];
const mobile = matchMedia('(max-width:900px)');
const sheet = $('sheet'), list = $('list'), card = $('card');
const statuses = {new:'Новый',accepted:'Принят',cooking:'Готовится',handed_over:'Передан',cancelled:'Отменён'};
const next = {new:['accepted','Принять заказ'],accepted:['cooking','Начать готовить'],cooking:['handed_over','Передать заказ']};
const payments = {cash:'Наличные',card:'Карта',kaspi:'Kaspi'};
const money = n => n == null ? '—' : n.toLocaleString('ru-RU',{maximumFractionDigits:0})+' ₸';
const percent = n => n == null ? '—' : n.toLocaleString('ru-RU',{style:'percent',maximumFractionDigits:1});
const date = text => text.slice(8,10)+'.'+text.slice(5,7)+'.'+text.slice(0,4)+' · '+text.slice(11,16);
const waiting = n => n == null ? '—' : Math.floor(n/60)+' мин '+n%60+' с';
let section='orders', generation=0, selected=null, last=0, detailVersion=0, loading=false;
let rows=new Map(), currentStatus;
function el(tag,cls='',text){
  const node=document.createElement(tag);
  node.className=cls;
  if(text!=null) node.textContent=text;
  return node;
}
function box(cls,...children){
  const node=el('div',cls);
  node.append(...children);
  return node;
}
function button(label,action,cls='ghost'){
  const node=el('button',cls,label);
  node.onclick=action;
  return node;
}
const panel=(title,...children)=>box('glass col',el('h2','',title),...children);
const note=text=>el('p','muted',text);
const pair=(a,b)=>box('row sp line',el('span','',a),el('strong','',b));
const footer=d=>el('footer','',d.period.label+' · Заказов в выборке: '+d.sample_size+' · '+date(d.calculated_at)+' (UTC+5)');
const skeleton=()=>box('glass col',...Array.from({length:3},()=>box('inner skeleton')));
const retry=(e,action)=>box('inner empty',el('p','',e.message),button('Повторить',action));
function empty(title,description){
  return box('empty',$(section).querySelector('svg').cloneNode(true),el('h3','',title),note(description));
}
function filters(){
  const query=new URLSearchParams({period:$('period').value,tests:$('tests').checked?'show':'hide'});
  if($('restaurant').value) query.set('restaurant',$('restaurant').value);
  return '?'+query;
}
function lock(){
  generation++;
  closeOrder();
  $('workspace').hidden=true;
  $('login').hidden=false;
  $('password').value='';
  list.replaceChildren();
  $('items').replaceChildren();
  $('report').replaceChildren();
  rows.clear();
}
async function api(path,body,method='POST'){
  const options=body?{method,headers:{'Content-Type':'application/json','X-Dashboard':'1'},body:JSON.stringify(body)}:{};
  let response,data;
  try{
    response=await fetch('/api/'+path,{...options,signal:AbortSignal.timeout(15000)});
    data=await response.json();
  }catch{throw Error('Не удалось получить данные.')}
  if(response.status===401 && path!=='login') lock();
  if(!response.ok) throw Error(data.detail||'Не удалось получить данные.');
  return data;
}
function move(){
  const b=$(section), pill=document.querySelector('.pill');
  pill.style.width=b.offsetWidth+'px';
  pill.style.transform='translateX('+b.offsetLeft+'px)';
}
new ResizeObserver(move).observe(document.querySelector('.tabs'));
function activate(b){
  section=b.id;
  for(const t of tabs){
    const active=t===b;
    t.setAttribute('aria-selected',active);
    t.tabIndex=active?0:-1;
    $(t.getAttribute('aria-controls')).hidden=!active;
  }
  move();
  refresh();
}
tabs.forEach((b,i)=>{
  b.onclick=()=>activate(b);
  b.onkeydown=e=>{
    const index={ArrowLeft:(i+tabs.length-1)%tabs.length,ArrowRight:(i+1)%tabs.length,Home:0,End:tabs.length-1}[e.key];
    if(index==null)return;
    e.preventDefault();
    tabs[index].focus();
    activate(tabs[index]);
  };
});
function shape(tag,attributes){
  const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
  for(const [name,value] of Object.entries(attributes))node.setAttribute(name,value);
  return node;
}
function spark(hours){
  const known=Object.keys(hours).map(h=>+h.slice(0,2));
  const from=Math.min(10,...known),to=Math.max(23,...known),top=Math.max(1,...Object.values(hours));
  const points=[];
  for(let h=from;h<=to;h++){
    const value=hours[String(h).padStart(2,'0')+':00']||0;
    points.push([(h-from)/(to-from)*300,64-value/top*56]);
  }
  const line='M'+points.map(p=>p.map(n=>n.toFixed(1)).join(' ')).join('L');
  const svg=shape('svg',{viewBox:'0 0 300 66',preserveAspectRatio:'none',class:'spark',role:'img',
    'aria-label':'Заказы по часам'});
  svg.append(shape('path',{d:line+'L300 66L0 66Z',class:'area'}),shape('path',{d:line,class:'stroke'}));
  return svg;
}
function stats(d){
  function metric(label,value,hero=false){
    return box('metric inner'+(hero?' lead':''),note(label),el(hero?'b':'strong',hero?'hero':'',value));
  }
  const lead=metric('Новые заказы',d.new,true);
  lead.append(spark(d.hours||{}));
  return box('stats',lead,metric('Сумма заказов',d.count?money(d.amount):'Нет заказов за период'),
    metric('Средний чек',money(d.average)));
}
function mark(){
  for(const [number,b] of rows) b.setAttribute('aria-pressed',number===selected);
}
function closeOrder(){
  selected=null;
  detailVersion++;
  if(sheet.open) sheet.close();
  sheet.replaceChildren();
  card.replaceChildren(empty('Карточка заказа','Выберите заказ из очереди.'));
  mark();
}
sheet.oncancel=e=>{e.preventDefault();closeOrder();};
mobile.onchange=()=>{if(selected) openOrder(selected);};
function status(o){return el('span','chip '+o.status,statuses[o.status]);}
function fulfil(o){return o.slot.fulfilment==='pickup'?'Самовывоз':'Доставка';}
async function openOrder(number,success=false){
  const version=++detailVersion;
  selected=number;
  mark();
  const target=mobile.matches?sheet:card;
  if(target===card && sheet.open)sheet.close();
  const close=button('Закрыть',closeOrder);
  const content=box('col',skeleton().firstChild);
  target.replaceChildren(close,content);
  if(target===sheet && !sheet.open)sheet.showModal();
  if(!success){
    target.classList.remove('arrive');
    void target.offsetWidth;
    target.classList.add('arrive');
  }
  try{
    const o=await api('orders/'+number+filters());
    if(version!==detailVersion)return;
    currentStatus=o.status;
    const title=box('row sp',el('h2','','№ '+number+(o.is_test?' · тест':'')),status(o));
    if(success){
      const tick=document.createElementNS('http://www.w3.org/2000/svg','svg');
      tick.setAttribute('viewBox','0 0 24 24');
      tick.setAttribute('class','tick');
      const path=document.createElementNS(tick.namespaceURI,'path');
      path.setAttribute('d','M4 12l5 5L20 6');
      tick.append(path);
      title.prepend(tick);
    }
    content.replaceChildren(title,el('h3','',o.restaurant),note(date(o.created_at)+' · '+(o.channel==='web'?'Веб-чат':'WhatsApp')+' · '+o.lang.toUpperCase()));
    if(o.phone)content.append(note(o.phone));
    if(o.allergy)content.append(el('strong','cancelled','У гостя аллергия'));
    for(const text of o.operator_notes)content.append(el('p','inner',text));
    const bill=box('inner');
    for(const line of o.lines)bill.append(pair(line.name+' × '+line.qty,money(line.amount)));
    bill.append(pair('Итого',money(o.total)));
    content.append(bill,pair(fulfil(o),date(o.slot.at)));
    if(o.slot.branch)content.append(pair('Филиал',o.slot.branch));
    if(o.address)content.append(pair('Адрес',o.address));
    if(o.delivery)content.append(note('Стоимость курьера уточнит оператор.'));
    content.append(note(payments[o.payment]+' · '+o.payment_label));
    const actions=box('row');
    async function change(value){
      for(const b of actions.children)b.disabled=true;
      try{
        await api('orders/'+number+'/status'+filters(),{expected:o.status,status:value},'PATCH');
        if(version!==detailVersion)return;
        currentStatus=value;
        openOrder(number,true);
        refresh(true);
      }catch(e){
        if(version===detailVersion)actions.replaceChildren(retry(e,()=>openOrder(number)));
      }
    }
    if(next[o.status] && o.role==='owner'){
      const [value,label]=next[o.status];
      const cancel=button('Отменить',()=>{cancel.textContent='Подтвердить отмену';cancel.onclick=()=>change('cancelled');});
      actions.append(button(label,()=>change(value),'sun'),cancel);
      content.append(actions);
    }
    content.append(el('h3','','История статусов'));
    for(const h of o.history)content.append(pair(statuses[h.status],date(h.at)));
    content.append(el('h3','','Сообщения гостя'));
    for(const msg of o.messages)content.append(el('p','inner',msg));
    if(!o.messages.length)content.append(note(o.role==='jury'?'Скрыты: их видит только владелец.':'Нет сообщений'));
  }catch(e){if(version===detailVersion)content.replaceChildren(retry(e,()=>openOrder(number)));}
}
function queue(d,poll){
  if(!poll || !$('entries')){
    rows.clear();
    const entries=box('col'); entries.id='entries';
    const totals=box('glass');totals.id='totals';
    const log=panel('Очередь',entries,el('footer'));
    list.replaceChildren(totals,log);
  }
  $('totals').replaceChildren(stats(d));
  if(d.forgotten)$('totals').append(box('row sp',note('Не приняты с прошлых дней: '+d.forgotten),
    button('Показать все',()=>{$('period').value='all';refresh();})));
  list.querySelector('footer').replaceWith(footer(d));
  const entries=$('entries');
  entries.querySelector('.empty')?.remove();
  const ids=new Set(d.orders.map(o=>o.number));
  for(const [id,b] of rows)if(!ids.has(id)){b.remove();rows.delete(id);}
  if(selected && !ids.has(selected))closeOrder();
  if(!ids.size)entries.append(empty('Заказов пока нет','Первый заказ из WhatsApp или веб-чата появится здесь сам.'));
  let previous=null;
  for(const o of d.orders){
    let b=rows.get(o.number);
    if(!b){
      b=button('',()=>openOrder(o.number),'inner entry'+(poll?' fresh':''));
      rows.set(o.number,b);
      entries.insertBefore(b,previous?previous.nextSibling:entries.firstChild);
    }
    previous=b;
    b.replaceChildren(el('strong','','№ '+o.number+(o.is_test?' · тест':'')+' · '+o.restaurant),status(o),
      el('small','',fulfil(o)+' · '+o.slot.at.slice(11,16)+(o.allergy?' · Аллергия':'')),el('strong','',money(o.total)));
    if(o.status==='new') b.append(el('small','','Ожидание · '+waiting(o.waiting_seconds)));
    if(selected===o.number && currentStatus!==o.status && !document.activeElement.closest('#card,dialog'))openOrder(o.number,true);
  }
  mark();
  last=Date.now();
  age();
}
function bars(title,values,blank,d){
  const result=panel(title);
  const max=Math.max(1,...Object.values(values));
  for(const [name,value] of Object.entries(values)){
    const bar=el('b');
    bar.style.width=value/max*100+'%';
    result.append(box('bar',el('span','',name),bar,el('span','',value)));
  }
  if(!Object.keys(values).length)result.append(note(blank));
  result.append(footer(d));
  return result;
}
function report(d,i){
  const insights=panel('Выводы');
  if(i.note)insights.append(note(i.note));
  for(const item of i.insights)insights.append(box('inner col',el('p','',item.text),
    note(i.period.label+' · Заказов: '+i.count+' · '+item.formula+(item.by==='model'?' · Текст: ИИ, цифры из базы':' · Текст по шаблону'))));
  const comparison=panel('Все рестораны');
  for(const r of d.restaurants)comparison.append(box('inner',pair(r.restaurant,money(r.amount)),
    note('Заказов без отмен: '+r.count+' · Средний чек: '+money(r.average)+' · В меню: '+r.menu_size)));
  comparison.append(footer(d));
  const totals=panel('Заказы',stats(d),pair('Ожидание дольше всего',waiting(d.waiting_seconds)),
    pair('Допродажи',d.offered?percent(d.upsell_rate)+' · '+d.accepted+' из '+d.offered:'Ещё не предлагали'),
    pair('Увидели варианты и заказали',percent(d.conversion)+' · '+d.converted+' из '+d.dialogs),footer(d));
  if(!d.sample_size)totals.prepend(empty('Нет заказов за период',''));
  const missing=bars('Искали и не нашли',d.missing,'Таких запросов нет',d);
  missing.append(note('Включая запросы по отдельным ресторанам и неизвестным заведениям.'));
  return box('grid',box('col',totals,bars('По часам',d.hours,'Нет заказов за период',d),
    bars('По дням',Object.fromEntries(Object.entries(d.days).map(([k,v])=>[date(k+'T00:00').slice(0,10),v])),'Нет заказов за период',d),comparison),
    box('col',insights,bars('Часто ищут',d.popular,'Запросов пока нет',d),missing));
}
function products(d){
  function group(title,items,blank){
    const result=panel(title);
    if(!items.length)result.append(empty(blank,''));
    const max=Math.max(1,...items.map(p=>p.sold||p.proposed));
    for(const p of items){
      const bar=el('b');
      bar.style.width=(p.sold||p.proposed)/max*100+'%';
      result.append(box('inner',pair(p.name,money(p.price)),note(p.restaurant),
        box('bar',el('span','',p.sold?'Продано':'Предложено'),bar,el('span','',p.sold||p.proposed))));
    }
    result.append(footer(d));
    return result;
  }
  const unsold=group('Не продаются',d.unsold,d.product_note||'Нет таких блюд');
  if(d.unsold_total>d.unsold.length)unsold.lastChild.before(note('Показаны '+d.unsold.length+' из '+d.unsold_total+', сначала те, что бот предлагал чаще.'));
  return box('grid',box('col',group('Часто продаются',d.sold,'Продаж пока нет'),
    group('Предложены, но не выбраны',d.unchosen,'Нет таких предложений')),
    box('col',unsold));
}
async function refresh(poll=false){
  if(poll && (loading || document.hidden || section!=='orders'))return;
  const version=++generation;
  loading=true;
  const target={orders:list,analytics:$('report'),products:$('items')}[section];
  if(!poll){
    closeOrder();
    target.replaceChildren(skeleton());
    $('age').textContent='';
    last=0;
  }
  try{
    const query=filters();
    const [d,i]=await Promise.all([api(section+query),section==='analytics'?api('insights'+query):null]);
    if(version!==generation)return;
    $('login').hidden=true;
    $('workspace').hidden=false;
    $('jury').hidden=d.role!=='jury';
    $('testsLabel').hidden=d.role==='jury';
    move();
    if(section==='orders'){
      if($('restaurant').options.length===1)for(const name of d.restaurants)$('restaurant').add(new Option(name,name));
      queue(d,poll);
    }else target.replaceChildren(section==='analytics'?report(d,i):products(d));
    $('pollError')?.remove();
  }catch(e){
    if(version!==generation)return;
    if($('workspace').hidden){
      $('warning').textContent=e.message;
      return;
    }
    const error=retry(e,()=>refresh());
    if(poll){
      error.id='pollError';
      if(!$('pollError'))target.append(error);
    }else target.replaceChildren(error);
  }finally{if(version===generation)loading=false;}
}
$('login').onsubmit=async e=>{
  e.preventDefault();
  $('warning').textContent='';
  try{
    await api('login',{password:$('password').value});
    $('password').value='';
    activate($('orders'));
  }catch(err){$('warning').textContent=err.message;}
};
$('logout').onclick=async()=>{
  try{await api('logout',{});lock();}
  catch(e){$('age').textContent=e.message;}
};
for(const id of ['tests','period','restaurant'])$(id).onchange=()=>refresh();
function age(){
  if(last && section==='orders')$('age').textContent='обновлено '+Math.floor((Date.now()-last)/1000)+' с назад';
}
function poll(){if(!$('workspace').hidden && !document.hidden)refresh(true);}
document.addEventListener('visibilitychange',poll);
setInterval(poll,5000);
setInterval(age,1000);
refresh();
