const tg = Telegram.WebApp; tg.ready(); tg.expand();
let S = null, tab = 'play', busy = false;
const $ = s => document.querySelector(s), view = $('#view');
const ERR = {no_funds:'Недостаточно монет', not_subscribed:'Подписка не найдена', already_claimed:'Бонус уже получен',
  not_available:'Недоступно', bad_init_data:'Откройте приложение через бота'};

async function api(p, body) {
  const r = await fetch('/api/' + p, {method: body ? 'POST' : 'GET',
    headers: {'Content-Type': 'application/json', 'X-Init-Data': tg.initData}, body: body ? JSON.stringify(body) : undefined});
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw j.detail || 'error'; return j;
}
function toast(t) { const e = $('#toast'); e.textContent = ERR[t] || t; e.classList.add('show'); setTimeout(() => e.classList.remove('show'), 2200); }
async function load() {
  try { S = await api('state'); render(); }
  catch (e) {
    if (e === 'not_subscribed') {
      const ch = await api('channels').catch(() => []);
      view.innerHTML = `<div class="card"><h3>Нужна подписка</h3><p class="mut">Подпишитесь на каналы, затем нажмите «Проверить».</p>
        ${ch.map(c => `<p><a href="${c.url}" target="_blank" style="color:#ffb020">📢 ${c.title}</a></p>`).join('')}
        <button class="btn" onclick="load()">Проверить подписку</button></div>`;
    } else view.innerHTML = `<div class="card">${ERR[e] || 'Ошибка загрузки'}</div>`;
  }
}
const setBal = b => { S.user.balance = b; $('#bal').textContent = b + ' 🪙'; };

function render() {
  $('#bal').textContent = S.user.balance + ' 🪙';
  document.querySelectorAll('nav button').forEach(b => b.classList.toggle('on', b.dataset.t === tab));
  ({play, tasks, inv, top, help})[tab]();
}
document.querySelectorAll('nav button').forEach(b => b.onclick = () => { tab = b.dataset.t; S ? render() : load(); });

function play() {
  view.innerHTML = '<div class="grid">' + S.cases.map(c => `<div class="card case" onclick="openCase('${c.id}')">
    <div class="e">${c.emoji}</div><b>${c.title}</b><div>${c.price} 🪙</div><small>RTP ${c.rtp}%</small></div>`).join('') + '</div>';
}
function openCase(id) {
  const c = S.cases.find(x => x.id === id), tw = c.items.reduce((a, i) => a + i.weight, 0);
  const m = $('#modal'); m.classList.remove('hidden');
  m.innerHTML = `<div><div class="row"><b>${c.title}</b><button class="btn sm alt" onclick="closeM()">✕</button></div>
    <div class="win"><div class="strip" id="strip">${c.items.concat(c.items).map(i => `<div class="cell">${i.emoji}<small>${i.value}</small></div>`).join('')}</div></div>
    <button class="btn" id="go" onclick="spin('${id}')">Открыть за ${c.price} 🪙</button>
    <p class="mut">Шансы: ${c.items.map(i => `${i.emoji} ${(i.weight / tw * 100).toFixed(1)}%`).join(' · ')}<br>RTP ${c.rtp}%. Результат определяется сервером.</p>
    <div id="res"></div></div>`;
}
function closeM() { if (!busy) $('#modal').classList.add('hidden'); }
async function spin(id) {
  if (busy) return; busy = true; $('#go').disabled = true; $('#res').innerHTML = '';
  try {
    const r = await api('open', {case: id}), strip = $('#strip');
    strip.style.transition = 'none'; strip.style.transform = 'translateX(0)';
    strip.innerHTML = r.reel.map(i => `<div class="cell">${i.emoji}<small>${i.name}</small></div>`).join('');
    strip.offsetWidth;
    const w = strip.parentElement.clientWidth, x = r.win_index * 104 + 52 - w / 2 + (Math.random() * 60 - 30);
    strip.style.transition = 'transform 5s cubic-bezier(.1,.7,.1,1)'; strip.style.transform = `translateX(${-x}px)`;
    await new Promise(res => setTimeout(res, 5200));
    $('#res').innerHTML = `<div class="prize"><div class="e">${r.prize.emoji}</div>${r.prize.name} (${r.prize.value} 🪙)<p class="mut">${r.prize.type === 'coins' ? 'Монеты зачислены' : 'Приз в инвентаре'}</p></div>`;
    setBal(r.balance); S.inventory = (await api('state')).inventory;
  } catch (e) { toast(e); }
  busy = false; $('#go').disabled = false;
}
function tasks() {
  view.innerHTML = '<h3>Задания</h3>' + S.tasks.map(t => `<div class="card row"><div><b>${t.title}</b><div class="mut">+${t.reward} 🪙 за подписку</div></div>
    <div>${t.done ? '✅' : `<button class="btn sm alt" onclick="tg.openTelegramLink('${t.url}')">Открыть</button> <button class="btn sm" onclick="claim('${t.id}')">Проверить</button>`}</div></div>`).join('');
}
async function claim(id) { try { const r = await api('tasks/claim', {task_id: id}); toast(`+${r.reward} 🪙`); S = await api('state'); render(); } catch (e) { toast(e); } }
function inv() {
  view.innerHTML = '<h3>Инвентарь</h3>' + (S.inventory.map(i => `<div class="card row"><div>${i.emoji} <b>${i.name}</b><div class="mut">${i.value} 🪙${i.status === 'withdraw_pending' ? ' · заявка на вывод' : ''}</div></div>
    ${i.status === 'owned' ? `<div><button class="btn sm alt" onclick="sell(${i.id})">Обменять</button> ${i.value >= S.min_withdraw ? `<button class="btn sm" onclick="wd(${i.id})">Вывести</button>` : ''}</div>` : ''}</div>`).join('') || '<p class="mut">Пока пусто</p>');
}
async function sell(id) { try { const r = await api('inventory/sell', {id}); toast(`+${r.coins} 🪙`); S = await api('state'); render(); } catch (e) { toast(e); } }
async function wd(id) { if (!confirm('Создать заявку на вывод?')) return; try { await api('inventory/withdraw', {id}); toast('Заявка отправлена администратору'); S = await api('state'); render(); } catch (e) { toast(e); } }
function top() {
  view.innerHTML = `<h3>Пополнение</h3><div class="card"><b>⭐ Telegram Stars</b><p class="mut">1 ⭐ = 1 🪙</p><div class="grid">
    ${S.packs.map(p => `<button class="btn" onclick="pay(${p})">${p} ⭐</button>`).join('')}</div></div>
    <div class="card"><b>🎁 NFT / Подарки</b><p class="mut">Отправьте свой Telegram Gift или NFT на аккаунт ${S.nft_receiver}, затем создайте заявку. Администратор проверит поступление и зачислит эквивалент.</p>
    <textarea id="nc" placeholder="Что отправили (название подарка / ссылка на NFT)"></textarea><button class="btn" onclick="nft()">Я отправил — создать заявку</button></div>`;
}
async function pay(a) {
  try { const r = await api('stars/invoice', {amount: a});
    tg.openInvoice(r.link, async st => { if (st === 'paid') { toast('Оплачено ✅'); setTimeout(async () => { S = await api('state'); render(); }, 1200); } }); }
  catch (e) { toast(e); }
}
async function nft() { try { const r = await api('nft/request', {comment: $('#nc').value}); toast(`Заявка #${r.id} создана`); } catch (e) { toast(e); } }
function help() {
  view.innerHTML = `<div class="card"><h3>Поддержка</h3><p class="mut">Вопросы по пополнению, выводу и заданиям.</p>
    <button class="btn" onclick="tg.openTelegramLink('${S.support}')">Написать @barsikhdidh</button></div>`;
}
load();
