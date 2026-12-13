"""Seller view for HTMediaKey. Mount with the existing admin dependency."""
from fastapi import Depends
from fastapi.responses import HTMLResponse


def mount_skill_admin(app, require_admin):
    @app.get("/admin/skills", dependencies=[Depends(require_admin)], include_in_schema=False)
    def skill_admin():
        return HTMLResponse(PAGE, headers={"Cache-Control": "no-store"})


PAGE = """<!doctype html>
<html lang="vi"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bản quyền Skill · HTMediaKey</title>
<style>
*{box-sizing:border-box}body{background:#0c1220;color:#ecf2fc;font:15px/1.55 system-ui;margin:5vh auto;padding:0 24px;max-width:1150px}
a,small{color:#80dfcc}h1{margin:24px 0 4px}p,label{color:#b7c4da}form,section{background:#151f32;border:1px solid #2b3950;padding:22px;border-radius:16px;margin:20px 0;overflow:auto}
form{display:flex;align-items:end;gap:14px;flex-wrap:wrap}label{flex:1;min-width:140px}
input,button{font:inherit;padding:9px 12px;border-radius:8px;color:inherit;border:1px solid #3a4961;background:#10192a}
input{display:block;margin-top:6px;width:100%}button{cursor:pointer}button:hover{border-color:#80dfcc}button:disabled{opacity:.6}
form button{background:#80dfcc;color:#0c1220;font-weight:700}table{border-collapse:collapse;width:100%;white-space:nowrap}
td,th{text-align:left;padding:12px;border-bottom:1px solid #2b3950}td button{margin-right:5px;font-size:13px}
output{display:block;color:#ffd29d;overflow-wrap:anywhere}#secret{background:#153331;padding:15px;border-radius:10px}
</style>
<a href="/admin">← HTMediaKey</a>
<h1>Bản quyền Skill</h1>
<p>Chỉ cấp mã sau khi xác nhận thanh toán. Mỗi mã dùng cho một Skill trên một máy. MuseRouter có bản quyền riêng.</p>
<form id="issue">
<label>Mã Skill trong catalog<input name="packId" placeholder="video-drama" required pattern="[a-z0-9_][a-z0-9_\\-]{0,63}"></label>
<label>Khách hàng hoặc mã đơn<input name="customer" required maxlength="100"></label>
<label>Số ngày (0 là vĩnh viễn)<input name="days" type="number" min="0" max="36500" value="365" required></label>
<button>Cấp mã</button></form>
<output id="notice"></output>
<div hidden id="secret">Mã chỉ hiện lần này. Hãy lưu và gửi riêng cho khách.<input readonly id="key"><button id="hide">Đã lưu, ẩn mã</button></div>
<section><input id="search" aria-label="Tìm kiếm" placeholder="Tìm theo khách hàng, đơn hoặc mã Skill">
<table><thead><tr><th>Đơn / khách hàng</th><th>Skill</th><th>Hết hạn</th><th>Trạng thái</th><th>Thao tác</th></tr></thead><tbody></tbody></table></section>
<script>
const el=id=>document.getElementById(id), notice=el('notice');
let rows=[];
async function api(path='',body){
 const r=await fetch('/api/admin/skills'+path,{cache:'no-store',...(body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{})});
 if(!r.ok)throw Error(r.status===401?'Hãy đăng nhập lại tại /admin.':'Không xử lý được yêu cầu ('+r.status+'). Kiểm tra cấu hình và dữ liệu.');
 return r.json();
}
function draw(){
 const table=document.querySelector('tbody');table.replaceChildren();
 for(const item of rows){
  if(!(item.customer+' '+item.packId).toLowerCase().includes(el('search').value.toLowerCase()))continue;
  const tr=table.insertRow(), expires=item.expiresAt?new Date(item.expiresAt):null;
  for(const text of [item.customer,item.packId,expires?expires.toLocaleDateString('vi-VN'):'Vĩnh viễn',item.revoked?'Đã thu hồi':expires&&expires<=new Date()?'Hết hạn':item.bound?'Đã gắn máy':'Chưa gắn máy'])tr.insertCell().textContent=text;
  const cell=tr.insertCell();
  if(item.revoked)continue;
  for(const [action,label] of [['reset','Gỡ máy'],['revoke','Thu hồi']]){
   if(action==='reset'&&!item.bound)continue;
   const btn=document.createElement('button');btn.textContent=label;cell.append(btn);
   btn.onclick=async()=>{
    if(!confirm(label+' cho '+item.customer+' · '+item.packId+'?'))return;
    btn.disabled=true;
    try{await api('/'+item.id+'/'+action,{});await refresh()}catch(e){notice.textContent=e.message;btn.disabled=false}
   }
  }
 }
}
async function refresh(){rows=(await api()).items;draw()}
el('search').oninput=draw;
el('hide').onclick=()=>{el('key').value='';el('secret').hidden=true;el('issue').querySelector('button').disabled=false};
el('issue').onsubmit=async ev=>{
 ev.preventDefault();const form=ev.target, btn=form.querySelector('button');if(btn.disabled)return;
 btn.disabled=true;notice.textContent='';
 const data=Object.fromEntries(new FormData(form));data.days=Number(data.days);
 try{
  const result=await api('/issue',data);
  el('key').value=result.licenseKey;el('secret').hidden=false;el('key').select();form.reset();await refresh();
 }catch(e){notice.textContent=e.message;if(el('secret').hidden)btn.disabled=false}
};
refresh().catch(e=>notice.textContent=e.message)
</script></html>"""
