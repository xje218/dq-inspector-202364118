#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
由分析结果生成单文件 Web 应用 index.html（无需任何第三方库）。
学号：202364118  姓名：徐巾儿

用法：python build_app.py --delivery-root <交付包根目录>
"""
import argparse
import csv
import json
import os


def load_csv(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read_text(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--delivery-root", required=True)
    args = ap.parse_args()
    root = args.delivery_root
    mid = os.path.join(root, "02_分析", "中间结果")
    vis = os.path.join(root, "02_分析", "可视化结果")

    summary = json.load(open(os.path.join(mid, "summary.json"), encoding="utf-8"))
    rules1 = load_csv(os.path.join(mid, "03_质量规则清单_v1.csv"))
    rules2 = load_csv(os.path.join(mid, "03_质量规则清单_v2.csv"))
    changes = load_csv(os.path.join(mid, "07_v1_v2差异表.csv"))
    dictionary = load_csv(os.path.join(mid, "08_数据字典.csv"))
    scores = load_csv(os.path.join(mid, "06_质量分与敏感性.csv"))
    recon = load_csv(os.path.join(mid, "05_对账表.csv"))
    svg1 = read_text(os.path.join(vis, "图1_质量维度得分对比.svg"))
    svg2 = read_text(os.path.join(vis, "图2_按表记录数与问题数对比.svg"))
    svg3 = read_text(os.path.join(vis, "图3_变更前后关键规则命中数对比.svg"))

    v2map = {r["规则编号"]: int(r["命中记录数"]) for r in rules2}
    for r in rules1:
        r["v1命中"] = int(r["命中记录数"])
        r["v2命中"] = v2map.get(r["规则编号"], 0)
    for r in rules2:
        if r["规则编号"] not in {x["规则编号"] for x in rules1}:
            nr = dict(r)
            nr["v1命中"] = 0
            nr["v2命中"] = int(r["命中记录数"])
            rules1.append(nr)

    payload = {
        "summary": summary,
        "rules": rules1,
        "changes": changes,
        "dictionary": dictionary,
        "scores": scores,
        "recon": recon,
    }
    data_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")

    html = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>数据资产目录与质量巡检助手｜202364118-徐巾儿</title>
<style>
  :root{--bg:#f5f7fb;--card:#ffffff;--ink:#1f2937;--muted:#6b7280;--line:#e5e7eb;--blue:#2563eb;--amber:#d97706;--red:#dc2626;--green:#059669}
  *{box-sizing:border-box}body{margin:0;font-family:"Microsoft YaHei","PingFang SC",Arial,sans-serif;background:var(--bg);color:var(--ink)}
  header{background:linear-gradient(120deg,#1e3a8a,#2563eb);color:#fff;padding:20px 32px}
  header h1{margin:0;font-size:22px}header p{margin:6px 0 0;font-size:13px;opacity:.85}
  .wrap{max-width:1240px;margin:0 auto;padding:24px}
  .card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:20px;margin-bottom:18px;box-shadow:0 2px 8px rgba(15,23,42,.04)}
  .login{max-width:420px;margin:80px auto}.login h2{margin-top:0}
  label{display:block;font-size:13px;margin:12px 0 6px;color:var(--muted)}
  input,select{width:100%;padding:10px 12px;border:1px solid var(--line);border-radius:6px;font-size:14px;background:#fff}
  button{background:var(--blue);color:#fff;border:0;border-radius:6px;padding:10px 18px;font-size:14px;cursor:pointer;margin-top:16px}
  button.ghost{background:#fff;color:var(--blue);border:1px solid var(--blue)}
  button:hover{opacity:.9}
  .err{color:var(--red);font-size:13px;margin-top:10px;min-height:18px}
  .hint{font-size:12px;color:var(--muted);background:#f3f4f6;border-radius:6px;padding:10px 12px;margin-top:14px}
  .kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:14px}
  .kpi{background:#f8fafc;border:1px solid var(--line);border-radius:8px;padding:16px}
  .kpi b{display:block;font-size:26px;color:var(--blue)}.kpi span{font-size:12px;color:var(--muted)}
  h2{font-size:18px;margin:0 0 14px;border-left:4px solid var(--blue);padding-left:10px}
  table{width:100%;border-collapse:collapse;font-size:13px}th,td{border-bottom:1px solid var(--line);padding:9px 8px;text-align:left;vertical-align:top}
  th{background:#f1f5f9;position:sticky;top:0}.scroll{max-height:420px;overflow:auto;border:1px solid var(--line);border-radius:6px}
  .tag{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;background:#dbeafe;color:#1e40af}
  .tag.amber{background:#fef3c7;color:#92400e}.tag.red{background:#fee2e2;color:#991b1b}.tag.green{background:#d1fae5;color:#065f46}
  .tabs{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px}
  .tabs button{background:#fff;color:var(--ink);border:1px solid var(--line);margin:0;padding:8px 14px}
  .tabs button.on{background:var(--blue);color:#fff;border-color:var(--blue)}
  .section{display:none}.section.on{display:block}
  .chart{width:100%;overflow:auto}.chart svg{width:100%;height:auto;min-width:900px}
  .note{font-size:12px;color:var(--muted);line-height:1.7}
  code{background:#f1f5f9;padding:2px 6px;border-radius:4px;font-size:12px}
</style>
</head>
<body>
<header><h1>企业数据资产目录与质量巡检助手 · v2</h1><p>学号 202364118 ｜ 徐巾儿 ｜ 23级大数据（数据管理方向）班 ｜ 数据快照 2026-12-01 ｜ 演示数据，仅用于课程分析</p></header>

<div id="loginView" class="wrap login card">
  <h2>登录巡检控制台</h2>
  <label>用户名</label><input id="user" value="202364118" autocomplete="username">
  <label>密码</label><input id="pass" type="password" value="A20261015" autocomplete="current-password">
  <button onclick="doLogin()">登录</button>
  <div class="err" id="err"></div>
  <div class="hint">演示账号：<b>202364118</b> ／ 密码：<b>A20261015</b>。本系统为课程离线演示工具，不做真实身份管理，登录状态仅保存在本机浏览器。</div>
</div>

<div id="appView" class="wrap" style="display:none">
  <div class="card">
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px">
      <div><b id="hello"></b><div class="note" id="logintime"></div></div>
      <button class="ghost" onclick="doLogout()">退出登录</button>
    </div>
  </div>
  <div class="tabs">
    <button class="on" onclick="tab('overview',this)">总览</button>
    <button onclick="tab('catalog',this)">资产目录</button>
    <button onclick="tab('rules',this)">质量巡检</button>
    <button onclick="tab('charts',this)">可视化</button>
    <button onclick="tab('change',this)">变更响应</button>
    <button onclick="tab('run',this)">运行说明</button>
  </div>

  <div id="overview" class="section on">
    <div class="card"><h2>关键指标</h2><div class="kpis" id="kpis"></div></div>
    <div class="card"><h2>人工台账与机器巡检对账（种子 20261015，40 行）</h2><div class="scroll"><table id="reconTable"></table></div>
      <p class="note">检出率按“命中÷人工标记行数”计算；误报为机器命中但人工未标记的行数。严格日期格式口径在样本内未产生额外命中，全表层面 R06 命中 792 条属于格式统一问题。</p></div>
  </div>

  <div id="catalog" class="section">
    <div class="card"><h2>数据资产目录（39 字段 × 11 属性）</h2>
      <input id="q" placeholder="输入表名、字段名或业务含义检索，例如：pay_amount / 渠道 / 客户" oninput="renderCatalog()">
      <p class="note" style="margin:10px 0">支持按主题域（表）、字段、业务含义检索；字段含义附判断依据，无法确认项在数据字典中标注“待确认”。</p>
      <div class="scroll"><table id="catalogTable"></table></div>
    </div>
  </div>

  <div id="rules" class="section">
    <div class="card"><h2>质量规则与命中（v1 17 条 / v2 21 条）</h2>
      <select id="dimFilter" onchange="renderRules()"><option value="">全部维度</option></select>
      <div class="scroll" style="margin-top:12px"><table id="ruleTable"></table></div>
    </div>
  </div>

  <div id="charts" class="section">
    <div class="card"><h2>图1 质量维度得分</h2><div class="chart">__SVG1__</div><p class="note">六个维度加权得 0—100 分；v2 因渠道映射与新增规则，有效性得分上升、完整性得分下降。</p></div>
    <div class="card"><h2>图2 按表记录数与问题数</h2><div class="chart">__SVG2__</div><p class="note">问题行数为该表至少命中 1 条规则的去重行数；左轴记录数，右轴问题行数。</p></div>
    <div class="card"><h2>图3 变更前后关键规则命中</h2><div class="chart">__SVG3__</div><p class="note">R05 从 1587 降到 0 是渠道口径统一的结果，不代表质量问题消失。</p></div>
  </div>

  <div id="change" class="section">
    <div class="card"><h2>v1 → v2 差异表</h2><div class="scroll"><table id="changeTable"></table></div>
      <p class="note">被推翻的历史结论：①“渠道只有三种”实际 v1 有 7 种写法；②“订单号是主键、一单一行”实际 25997 行仅 18000 个订单号；③“成本金额不会空”实际 1327 行为空；④“客户编号绝大多数能对上”实际 277 行孤儿；⑤“注册日期格式统一”实际 683 行非标准格式。</p></div>
  </div>

  <div id="run" class="section">
    <div class="card"><h2>一键复现</h2>
      <p class="note">环境：Python 3.10+，仅使用标准库，无需安装依赖。</p>
      <p><code>python quality_inspection.py --data-root &lt;材料包目录&gt; --output-root &lt;交付包目录&gt;</code></p>
      <p class="note">脚本按随机种子 20261015 抽取 40 行人工基准，输出规则命中明细、对账表、质量分、敏感性表、v1/v2 差异、数据字典与三张 SVG 图。本页数据由 build_app.py 从上述中间结果自动生成。</p>
      <p class="note">登录入口：<code>index.html</code> 双击即可离线打开；在线版见仓库 Pages 链接。</p>
    </div>
  </div>
</div>

<script>
const DATA = __DATA__;
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}
function doLogin(){
  const u=document.getElementById('user').value.trim(), p=document.getElementById('pass').value;
  if(u==='202364118' && p==='A20261015'){
    const now=new Date().toLocaleString('zh-CN');
    localStorage.setItem('dq_session',JSON.stringify({user:u,time:now}));
    showApp();
  }else{document.getElementById('err').textContent='用户名或密码错误，请使用页面提示的演示账号。';}
}
function doLogout(){localStorage.removeItem('dq_session');document.getElementById('appView').style.display='none';document.getElementById('loginView').style.display='block';}
function showApp(){
  const s=JSON.parse(localStorage.getItem('dq_session')||'{}');
  if(!s.user)return;
  document.getElementById('loginView').style.display='none';
  document.getElementById('appView').style.display='block';
  document.getElementById('hello').textContent='欢迎，'+s.user+'（数据治理专员）';
  document.getElementById('logintime').textContent='登录时间：'+s.time+'　|　仅课程演示，不含真实个人信息';
  renderAll();
}
function tab(id,btn){
  document.querySelectorAll('.section').forEach(e=>e.classList.remove('on'));
  document.querySelectorAll('.tabs button').forEach(e=>e.classList.remove('on'));
  document.getElementById(id).classList.add('on');btn.classList.add('on');
}
function renderAll(){renderKpis();renderRecon();renderCatalog();renderRules();renderChanges();}
function renderKpis(){
  const s=DATA.summary, items=[
    ['三表+增量行数', s['行数'].products+s['行数'].customers+s['行数'].orders+s['行数'].refunds],
    ['v1 质量总分', s['v1总分']],['v2 质量总分', s['v2总分']],
    ['v1 规则数', Object.keys(s['v1规则命中']).length],['v2 规则数', Object.keys(s['v2规则命中']).length],
    ['人工样本问题行', s['人工样本问题数']+'/40'],
    ['重复订单行', s['重复组合键多余行数']],['字典字段数', s['数据字典字段数']]
  ];
  document.getElementById('kpis').innerHTML=items.map(x=>'<div class="kpi"><b>'+esc(x[1])+'</b><span>'+esc(x[0])+'</span></div>').join('');
}
function renderRecon(){
  const cols=['问题类型','对应规则','人工标记行数','机器命中行数','命中','漏报','误报','差异说明'];
  document.getElementById('reconTable').innerHTML='<tr>'+cols.map(c=>'<th>'+c+'</th>').join('')+'</tr>'+
    DATA.recon.map(r=>'<tr>'+cols.map(c=>'<td>'+esc(r[c])+'</td>').join('')+'</tr>').join('');
}
function renderCatalog(){
  const q=(document.getElementById('q')?.value||'').trim().toLowerCase();
  const rows=DATA.dictionary.filter(r=>!q||[r['表名'],r['字段名'],r['业务含义'],r['取值范围或约束']].join(' ').toLowerCase().includes(q));
  const cols=['表名','字段名','业务含义','数据类型','是否必填','取值范围或约束','来源系统','敏感级别','判断依据'];
  document.getElementById('catalogTable').innerHTML='<tr>'+cols.map(c=>'<th>'+c+'</th>').join('')+'</tr>'+
    (rows.length?rows.map(r=>'<tr>'+cols.map(c=>'<td>'+esc(r[c])+'</td>').join('')+'</tr>').join(''):'<tr><td colspan="9">无匹配字段</td></tr>');
}
function renderRules(){
  const sel=document.getElementById('dimFilter');
  if(sel.options.length===1){[...new Set(DATA.rules.map(r=>r['质量维度']))].forEach(d=>{const o=document.createElement('option');o.value=d;o.textContent=d;sel.appendChild(o);});}
  const dim=sel.value;
  const rows=DATA.rules.filter(r=>!dim||r['质量维度']===dim);
  const cols=['规则编号','规则名称','质量维度','判定条件','严重级别','v1命中','v2命中','证据行号(前10)'];
  document.getElementById('ruleTable').innerHTML='<tr>'+cols.map(c=>'<th>'+c+'</th>').join('')+'</tr>'+
    rows.map(r=>'<tr>'+cols.map(c=>'<td>'+esc(r[c])+'</td>').join('')+'</tr>').join('');
}
function renderChanges(){
  const cols=['规则编号','v1命中','v2命中','变化','变化原因'];
  document.getElementById('changeTable').innerHTML='<tr>'+cols.map(c=>'<th>'+c+'</th>').join('')+'</tr>'+
    DATA.changes.map(r=>'<tr>'+cols.map(c=>'<td>'+esc(r[c])+'</td>').join('')+'</tr>').join('');
}
if(localStorage.getItem('dq_session'))showApp();
</script>
</body>
</html>
"""
    html = html.replace("__DATA__", data_json).replace("__SVG1__", svg1).replace("__SVG2__", svg2).replace("__SVG3__", svg3)
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print("生成", out, "大小", len(html))


if __name__ == "__main__":
    main()
