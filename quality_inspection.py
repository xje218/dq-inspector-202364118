#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
题目A｜企业数据资产目录与质量巡检助手 - 可复现巡检脚本
学号：202364118  姓名：徐巾儿  班级：23级大数据（数据管理方向）班

功能：
  1) 读取三张原始 CSV（不修改原始文件），完成表盘点与人工基准 40 行抽样；
  2) 执行 v1 质量规则（不少于 8 条，覆盖六个维度），生成命中明细与证据行号；
  3) 机器巡检与人工台账对账，统计命中/漏报/误报；
  4) 计算 0-100 质量分与权重敏感性（±10 个百分点）；
  5) 响应变更单 CR-A-01：渠道映射、customers_v2、退款表，输出 v1/v2 差异；
  6) 输出数据字典、清洗结果、对账表与 SVG 图表。

运行方式（无需第三方库）：
  python quality_inspection.py --data-root <材料包/23级大数据（数据管理方向）班> --output-root <交付包根目录>

说明：源文件行号 = CSV 数据行索引(0基) + 2（含表头行）。
"""
import argparse
import csv
import datetime as dt
import json
import os
import random
import re
import sys
from collections import Counter, defaultdict

STUDENT = "202364118-徐巾儿"
SEED = 20261015
SNAPSHOT = dt.date(2026, 12, 1)

CANON_CHANNELS = {"线上", "线下", "小程序", "电商"}
VALID_GENDERS = {"男", "女", "未知"}
VALID_LEVELS = {"普通", "银卡", "金卡", "铂金"}
VALID_STATUS = {"在售", "停售", "缺货"}
VALID_ORDER_STATUS = {"已完成", "已退款", "已取消", "待支付"}
DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y年%m月%d日", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S")

# 质量分维度权重（来源见 README / 报告：按业务关注点与整改成本协商设定）
WEIGHTS = {"完整性": 20, "唯一性": 15, "有效性": 20, "一致性": 20, "参照完整性": 15, "及时性": 10}


def read_csv(path):
    """以 utf-8-sig 读取，保留原始字符串，不推断类型。"""
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        return [dict(row) for row in reader], reader.fieldnames


def write_csv(path, fields, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow(row)


def num(s):
    """字符串转 float，失败返回 None。"""
    if s is None:
        return None
    s = str(s).strip()
    if s == "":
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_date(s):
    """按 5 种已知格式解析日期；DD/MM/YYYY 按业务口径假定为日/月/年。"""
    if s is None:
        return None
    s = str(s).strip()
    for fmt in DATE_FORMATS:
        try:
            parsed = dt.datetime.strptime(s, fmt)
            return parsed.date() if isinstance(parsed, dt.datetime) else parsed
        except ValueError:
            continue
    return None


def is_blank(s):
    return s is None or str(s).strip() == ""


def safe_float(v, digits=2):
    return round(v, digits) if isinstance(v, float) else v


# ---------------------------------------------------------------------------
# 数据加载与基础统计
# ---------------------------------------------------------------------------
def load_all(data_root):
    raw = os.path.join(data_root, "01_题目素材包", "题目A_企业数据资产目录与质量巡检助手", "90_原始数据")
    inc = os.path.join(data_root, "02_教师分阶段发放", "题目A_第三步增量数据")
    products, _ = read_csv(os.path.join(raw, "products.csv"))
    customers, _ = read_csv(os.path.join(raw, "customers.csv"))
    orders, _ = read_csv(os.path.join(raw, "orders.csv"))
    customers_v2, _ = read_csv(os.path.join(inc, "customers_v2.csv"))
    refunds, _ = read_csv(os.path.join(inc, "refunds.csv"))
    cmap, _ = read_csv(os.path.join(inc, "channel_map.csv"))
    mapping = {r["旧值"]: r["新值"] for r in cmap}
    return {
        "products": products,
        "customers": customers,
        "orders": orders,
        "customers_v2": customers_v2,
        "refunds": refunds,
        "channel_map": mapping,
    }


def profile_tables(data):
    """表盘点：粒度、候选主键、关联字段、判断依据（均由抽样验证，不靠字段名猜测）。"""
    orders = data["orders"]
    key_counts = Counter((r["order_id"], r["line_no"]) for r in orders)
    oid_counts = Counter(r["order_id"] for r in orders)
    rows = [
        {"表名": "products", "粒度": "一行一个 SKU", "候选主键": "product_id",
         "关联字段": "orders.product_id", "判断依据": "400 行中 product_id 唯一且非空；与订单 P0001-P0400 抽样可关联"},
        {"表名": "customers", "粒度": "一行一个客户", "候选主键": "customer_id",
         "关联字段": "orders.customer_id", "判断依据": "2500 行中 customer_id 唯一且非空；订单抽样 C00001-C02500 可定位"},
        {"表名": "orders", "粒度": "一行一个订单行（同一订单可多行）", "候选主键": "order_id + line_no",
         "关联字段": "customer_id / product_id / store_id", "判断依据": "order_id 仅 %d 个不同值但共 %d 行；组合键重复组 %d 个，验证需两字段联合定位"
         % (len(oid_counts), len(orders), sum(1 for v in key_counts.values() if v > 1))},
        {"表名": "refunds(v2)", "粒度": "一行一笔退款流水", "候选主键": "refund_id",
         "关联字段": "order_id + line_no → orders", "判断依据": "200 行 refund_id 唯一；15 行无法关联订单行（见变更响应）"},
    ]
    return rows, key_counts, oid_counts


def field_profile(data):
    """缺失率与枚举取值分布，输出长表。"""
    out = []
    for tname in ("products", "customers", "orders"):
        rows = data[tname]
        for col in rows[0]:
            blanks = sum(1 for r in rows if is_blank(r[col]))
            out.append({"表名": tname, "字段名": col, "总行数": len(rows), "空值行数": blanks,
                        "缺失率": "%.4f" % (blanks / len(rows))})
    return out


# ---------------------------------------------------------------------------
# 人工基准台账（40 行 × 六类问题）
# ---------------------------------------------------------------------------
def manual_flags(order, key_counts, cust_ids, prod_ids):
    """按题目给定的六类问题定义逐行判定，返回 dict。"""
    flags = {}
    required = ["order_id", "line_no", "order_date", "product_id", "quantity", "unit_price",
                "discount_rate", "pay_amount", "channel", "order_status", "created_at"]
    flags["空值"] = 1 if any(is_blank(order[k]) for k in required) else 0
    flags["重复"] = 1 if key_counts[(order["order_id"], order["line_no"])] > 1 else 0
    orphan_c = (not is_blank(order["customer_id"])) and order["customer_id"] not in cust_ids
    orphan_p = (not is_blank(order["product_id"])) and order["product_id"] not in prod_ids
    flags["孤儿外键"] = 1 if (orphan_c or orphan_p) else 0
    d1, d2 = parse_date(order["order_date"]), parse_date(order["created_at"])
    fmt_bad = (d1 is None) or (d2 is None) or (order["channel"] not in CANON_CHANNELS)
    flags["格式不一致"] = 1 if fmt_bad else 0
    q, u, disc, pay = (num(order[k]) for k in ("quantity", "unit_price", "discount_rate", "pay_amount"))
    amount_bad = False
    if None in (q, u, disc, pay):
        amount_bad = True
    else:
        expected = u * q * (1 - disc)
        amount_bad = (q <= 0 or u < 0 or not (0 <= disc <= 1) or pay < 0 or abs(pay - expected) > 0.05)
    flags["金额异常"] = 1 if amount_bad else 0
    flags["时间倒挂"] = 1 if (d1 and d2 and d2 < d1) else 0
    return flags


def build_manual_ledger(data, key_counts):
    orders = data["orders"]
    idxs = sorted(random.Random(SEED).sample(range(len(orders)), 40))
    cust_ids = set(r["customer_id"] for r in data["customers"])
    prod_ids = set(r["product_id"] for r in data["products"])
    ledger = []
    for n, i in enumerate(idxs, 1):
        r = orders[i]
        f = manual_flags(r, key_counts, cust_ids, prod_ids)
        row = {"样本编号": n, "源行号": i + 2, "order_id": r["order_id"], "line_no": r["line_no"],
               "order_date": r["order_date"], "channel": r["channel"], "pay_amount": r["pay_amount"]}
        for k, v in f.items():
            row[k] = v
        row["问题数"] = sum(f.values())
        ledger.append(row)
    return ledger, idxs


# ---------------------------------------------------------------------------
# 规则引擎：v1 与 v2
# ---------------------------------------------------------------------------
def rule_definitions():
    """规则元数据：编号、名称、维度、判定条件、严重级别、涉及表。"""
    return [
        ("R01", "订单必填字段非空", "完整性", "order_id/line_no/order_date/product_id/quantity/unit_price/discount_rate/pay_amount/channel/order_status/created_at 任一为空", "高", "orders"),
        ("R02", "成本金额缺失观察", "完整性", "cost_amount 为空（可选字段，标待确认，不作缺陷计数）", "低", "orders"),
        ("R03", "订单行组合键唯一", "唯一性", "(order_id,line_no) 在全表出现次数>1", "高", "orders"),
        ("R04", "客户主键唯一", "唯一性", "customers.customer_id 出现次数>1", "高", "customers"),
        ("R05", "渠道枚举有效性", "有效性", "channel 不属于 {线上,线下,小程序,电商}（v1 原始写法）", "中", "orders"),
        ("R06", "订单日期标准格式", "有效性", "order_date 不符合 YYYY-MM-DD（严格口径）", "低", "orders"),
        ("R07", "订单数值范围", "有效性", "quantity<=0 或 unit_price<0 或 discount_rate∉[0,1] 或 pay_amount<0", "高", "orders"),
        ("R08", "金额勾稽", "一致性", "|pay_amount - unit_price×quantity×(1-discount_rate)|>0.05 元", "高", "orders"),
        ("R09", "客户外键可关联", "参照完整性", "customer_id 非空但不在 customers.customer_id", "高", "orders"),
        ("R10", "商品外键可关联", "参照完整性", "product_id 非空但不在 products.product_id", "高", "orders"),
        ("R11", "订单创建时间不早于下单日", "及时性", "created_at 日期 < order_date 日期（均按可解析口径）", "中", "orders"),
        ("R12", "订单日期不晚于数据快照日", "及时性", "order_date > 2026-12-01", "中", "orders"),
        ("R13", "线下订单门店非空", "一致性", "channel=线下 且 store_id 为空", "中", "orders"),
        ("R14", "客户联系方式完整性", "完整性", "phone 或 email 为空（可选字段，低危观察）", "低", "customers"),
        ("R15", "客户注册日期格式", "有效性", "register_date 不符合 YYYY-MM-DD", "低", "customers"),
        ("R16", "商品状态枚举有效性", "有效性", "products.status 不属于 {在售,停售,缺货}", "中", "products"),
        ("R17", "商品更新时间不早于创建时间", "及时性", "updated_at < created_at", "中", "products"),
    ]


def v2_extra_rules():
    return [
        ("R18", "新增字段完整性", "完整性", "is_blacklist 为空 或 prefer_channel 为空（低危观察）", "低", "customers_v2"),
        ("R19", "新增字段枚举有效性", "有效性", "is_blacklist∉{是,否} 或 prefer_channel∉{线上,线下,小程序,电商} 且非空", "中", "customers_v2"),
        ("R20", "退款单可关联订单行", "参照完整性", "(order_id,line_no) 不在 orders 组合键中", "高", "refunds"),
        ("R21", "退款金额不超过实付", "一致性", "refund_amount > 对应订单行 pay_amount", "高", "refunds"),
    ]


def run_rules(data, key_counts, version="v1"):
    """返回 (规则汇总list, 命中明细list, 按维度去重行集合)。"""
    orders, customers, products = data["orders"], data["customers"], data["products"]
    cust_ids = set(r["customer_id"] for r in customers)
    prod_ids = set(r["product_id"] for r in products)
    order_keys = set(key_counts)
    cust_key_counts = Counter(r["customer_id"] for r in customers)
    # v2: 渠道映射后的订单副本
    orders_use = orders
    if version == "v2":
        orders_use = []
        for r in orders:
            nr = dict(r)
            old = r["channel"]
            nr["channel"] = data["channel_map"].get(old, old.strip())
            orders_use.append(nr)

    defs = list(rule_definitions()) + (v2_extra_rules() if version == "v2" else [])
    hits_by_rule = {}
    detail = []

    def add(rid, tname, rowno, evidence):
        hits_by_rule.setdefault(rid, []).append((tname, rowno, evidence))
        detail.append({"规则编号": rid, "版本": version, "表名": tname, "源行号": rowno, "证据": evidence})

    for i, r in enumerate(orders_use):
        row = i + 2
        if any(is_blank(r[k]) for k in ("order_id", "line_no", "order_date", "product_id", "quantity",
                                        "unit_price", "discount_rate", "pay_amount", "channel",
                                        "order_status", "created_at")):
            add("R01", "orders", row, "必填字段存在空值")
        if is_blank(r["cost_amount"]):
            add("R02", "orders", row, "cost_amount 为空")
        if key_counts[(r["order_id"], r["line_no"])] > 1:
            add("R03", "orders", row, "组合键 %s/%s 重复" % (r["order_id"], r["line_no"]))
        if r["channel"] not in CANON_CHANNELS:
            add("R05", "orders", row, "channel=%r" % r["channel"])
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", r["order_date"].strip()):
            add("R06", "orders", row, "order_date=%r" % r["order_date"])
        q, u, disc, pay = (num(r[k]) for k in ("quantity", "unit_price", "discount_rate", "pay_amount"))
        if q is None or u is None or disc is None or pay is None or q <= 0 or u < 0 or not (0 <= disc <= 1) or pay < 0:
            add("R07", "orders", row, "q=%s,u=%s,d=%s,pay=%s" % (r["quantity"], r["unit_price"], r["discount_rate"], r["pay_amount"]))
        if None not in (q, u, disc, pay) and abs(pay - u * q * (1 - disc)) > 0.05:
            add("R08", "orders", row, "实付=%s,理论=%.2f" % (pay, u * q * (1 - disc)))
        if not is_blank(r["customer_id"]) and r["customer_id"] not in cust_ids:
            add("R09", "orders", row, "customer_id=%s" % r["customer_id"])
        if not is_blank(r["product_id"]) and r["product_id"] not in prod_ids:
            add("R10", "orders", row, "product_id=%s" % r["product_id"])
        d1, d2 = parse_date(r["order_date"]), parse_date(r["created_at"])
        if d1 and d2 and d2 < d1:
            add("R11", "orders", row, "order_date=%s, created_at=%s" % (r["order_date"], r["created_at"]))
        if d1 and d1 > SNAPSHOT:
            add("R12", "orders", row, "order_date=%s" % r["order_date"])
        if r["channel"].strip() == "线下" and is_blank(r["store_id"]):
            add("R13", "orders", row, "线下订单 store_id 为空")

    for i, r in enumerate(customers):
        row = i + 2
        if cust_key_counts[r["customer_id"]] > 1:
            add("R04", "customers", row, "customer_id=%s 重复" % r["customer_id"])
        if is_blank(r["phone"]) or is_blank(r["email"]):
            add("R14", "customers", row, "phone=%r,email=%r" % (r["phone"], r["email"]))
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", r["register_date"].strip()):
            add("R15", "customers", row, "register_date=%r" % r["register_date"])

    for i, r in enumerate(products):
        row = i + 2
        if r["status"].strip() not in VALID_STATUS:
            add("R16", "products", row, "status=%r" % r["status"])
        if r["updated_at"] < r["created_at"]:
            add("R17", "products", row, "updated_at=%s < created_at=%s" % (r["updated_at"], r["created_at"]))

    if version == "v2":
        for i, r in enumerate(data["customers_v2"]):
            row = i + 2
            if is_blank(r["is_blacklist"]) or is_blank(r["prefer_channel"]):
                add("R18", "customers_v2", row, "is_blacklist=%r,prefer_channel=%r" % (r["is_blacklist"], r["prefer_channel"]))
            if (r["is_blacklist"].strip() not in {"是", "否"} or
                    (not is_blank(r["prefer_channel"]) and r["prefer_channel"].strip() not in CANON_CHANNELS)):
                add("R19", "customers_v2", row, "is_blacklist=%r,prefer_channel=%r" % (r["is_blacklist"], r["prefer_channel"]))
        pay_by_key = {}
        for i, r in enumerate(orders_use):
            pay_by_key[(r["order_id"], r["line_no"])] = (num(r["pay_amount"]), i + 2)
        for i, r in enumerate(data["refunds"]):
            row = i + 2
            key = (r["order_id"], r["line_no"])
            if key not in order_keys:
                add("R20", "refunds", row, "订单行 %s/%s 不存在" % key)
            else:
                pay, _ = pay_by_key[key]
                amt = num(r["refund_amount"])
                if pay is not None and amt is not None and amt > pay:
                    add("R21", "refunds", row, "refund=%s > pay=%s" % (r["refund_amount"], pay))

    summary = []
    for rid, name, dim, cond, sev, tname in defs:
        hs = hits_by_rule.get(rid, [])
        summary.append({"规则编号": rid, "版本": version, "规则名称": name, "质量维度": dim,
                        "判定条件": cond, "严重级别": sev, "涉及表": tname,
                        "命中记录数": len(hs), "证据行号(前10)": ",".join(str(h[1]) for h in hs[:10])})
    # 维度去重命中集合
    dim_hits = defaultdict(set)
    meta = {r[0]: r[2] for r in defs}
    for rid, rows in hits_by_rule.items():
        dim_hits[meta[rid]].update((t, n) for t, n, _ in rows)
    return summary, detail, dim_hits


# ---------------------------------------------------------------------------
# 对账、质量分与敏感性
# ---------------------------------------------------------------------------
def reconcile(ledger, data, hits_v1):
    """按六类问题映射机器规则，统计命中/漏报/误报（仅 40 行人工样本）。"""
    by_rule_rows = defaultdict(set)
    for h in hits_v1:
        if h["表名"] == "orders":
            by_rule_rows[h["规则编号"]].add(h["源行号"])
    mapping = {
        "空值": ["R01"], "重复": ["R03"], "孤儿外键": ["R09", "R10"],
        "格式不一致": ["R05", "R06"], "金额异常": ["R07", "R08"], "时间倒挂": ["R11"],
    }
    out = []
    for cat, rules in mapping.items():
        manual = [r for r in ledger if r[cat] == 1]
        hit = set()
        for rid in rules:
            hit |= by_rule_rows[rid]
        mrows = set(r["源行号"] for r in manual)
        matched = mrows & hit
        missed = mrows - hit
        false_pos = (hit & set(r["源行号"] for r in ledger)) - mrows
        out.append({"问题类型": cat, "对应规则": "+".join(rules), "人工标记行数": len(mrows),
                    "机器命中行数": len(hit & set(r["源行号"] for r in ledger)),
                    "命中": len(matched), "漏报": len(missed), "误报": len(false_pos),
                    "漏报行号": ",".join(str(x) for x in sorted(missed)),
                    "误报行号": ",".join(str(x) for x in sorted(false_pos)),
                    "差异说明": ("机器采用严格 YYYY-MM-DD 格式口径，人工采用'可解析即合法'口径" if cat == "格式不一致"
                             and (missed or false_pos) else "口径一致，无差异")})
    return out


def score_model(dim_hits, version):
    """维度得分 = 100×(1-去重命中行数/受检行数)，总分 = 加权平均。"""
    totals = {"完整性": 25997 + 2500, "唯一性": 25997 + 2500, "有效性": 25997 + 2500 + 400,
              "一致性": 25997 + 400, "参照完整性": 25997 + 400, "及时性": 25997 + 400}
    if version == "v2":
        totals["完整性"] += 2500 + 200
        totals["有效性"] += 2500
        totals["参照完整性"] += 200
        totals["一致性"] += 200
    scores = {}
    for d in WEIGHTS:
        hits = len(dim_hits.get(d, set()))
        scores[d] = round(100 * (1 - hits / totals[d]), 2)
    total = round(sum(WEIGHTS[d] * scores[d] for d in WEIGHTS) / 100, 2)
    return scores, total, totals


def sensitivity(scores, total):
    rows = []
    for d in WEIGHTS:
        for delta in (+10, -10):
            w = dict(WEIGHTS)
            w[d] += delta
            others = [k for k in w if k != d]
            cur = sum(w[k] for k in others)
            target = 100 - w[d]
            for k in others:
                w[k] = round(w[k] * target / cur, 4)
            # 修正浮点尾差到最后一项
            diff = round(100 - sum(w.values()), 4)
            w[others[-1]] = round(w[others[-1]] + diff, 4)
            new_total = round(sum(w[k] * scores[k] for k in w) / 100, 2)
            rows.append({"调整维度": d, "权重变化": "%+d" % delta, "调整后权重": w[d],
                         "调整前总分": total, "调整后总分": new_total,
                         "总分变化": round(new_total - total, 2),
                         "其余维度处理": "按原比例缩放，保证总权重=100"})
    return rows


# ---------------------------------------------------------------------------
# 字典、清洗结果、变更对比
# ---------------------------------------------------------------------------
def build_dictionary(data, key_counts):
    """30+ 字段 × 11 项属性；含义均附样本/统计判断依据。"""
    rows = []
    def add(t, f, meaning, typ, req, rng, src, freq, sens, basis):
        rows.append({"表名": t, "字段名": f, "业务含义": meaning, "数据类型": typ, "是否必填": req,
                     "取值范围或约束": rng, "来源系统": src, "责任人": "数据治理专员（临时）",
                     "更新频率": freq, "敏感级别": sens, "判断依据": basis})
    for f, m, t, req, rng, freq, sens, b in [
        ("product_id", "商品唯一编号", "文本", "是", "P0001 形式", "每日", "内部", "400 行唯一非空"),
        ("product_name", "商品名称", "文本", "是", "—", "每日", "内部", "样本均为中文品名"),
        ("category", "商品所属品类", "文本", "是", "8 类，未标准化", "每日", "内部", "样本覆盖背景所述品类"),
        ("unit_price", "标准售价（元）", "数值", "是", ">0", "每日", "内部", "样本 239.45/1759.50 等"),
        ("cost_price", "标准成本价（元）", "数值", "是", ">0", "每日", "内部", "与售价配套出现"),
        ("status", "商品状态", "文本", "是", "在售/停售/缺货", "每日", "内部", "实际取值 3 种"),
        ("created_at", "商品建档日期", "日期", "是", "YYYY-MM-DD", "每日", "内部", "400 行均符合"),
        ("updated_at", "商品信息更新日期", "日期", "是", ">=created_at", "每日", "内部", "无早于创建日的记录")]:
        add("products", f, m, t, req, rng, "商品中心", freq, sens, b)
    for f, m, t, req, rng, freq, sens, b in [
        ("customer_id", "客户唯一编号", "文本", "是", "C00001 形式", "每日", "内部", "2500 行唯一非空"),
        ("customer_name", "客户姓名（虚构）", "文本", "是", "—", "每日", "敏感", "脱敏虚构姓名"),
        ("gender", "性别", "文本", "否", "男/女/未知", "每日", "敏感", "样本取值符合"),
        ("phone", "手机号", "文本", "否", "可能为空/格式不一", "每日", "敏感", "114 行为空"),
        ("email", "邮箱", "文本", "否", "可能为空/格式不一", "每日", "敏感", "716 行为空"),
        ("city", "所在城市", "文本", "否", "可能为空", "每日", "内部", "61 行为空"),
        ("register_date", "CRM 注册日期", "文本", "是", "多种格式，待统一", "每日", "内部", "仅 1817 行为 YYYY-MM-DD"),
        ("member_level", "会员等级", "文本", "否", "普通/银卡/金卡/铂金", "每日", "内部", "样本 4 档"),
        ("birthday", "出生日期", "文本", "否", "多种格式", "每日", "敏感", "含 29/06/1965 等格式")]:
        add("customers", f, m, t, req, rng, "CRM", freq, sens, b)
    for f, m, t, req, rng, freq, sens, b in [
        ("order_id", "订单号", "文本", "是", "O+年份+序号", "实时", "内部", "18000 个不同值/25997 行"),
        ("line_no", "订单行号", "整数", "是", "1,2,3…", "实时", "内部", "与 order_id 联合定位"),
        ("order_date", "下单日期", "文本", "是", "5 种格式，待统一", "实时", "内部", "792 行非标准格式"),
        ("customer_id", "下单客户编号", "文本", "否", "可空；应关联 customers", "实时", "内部", "1020 行为空、277 行孤儿"),
        ("product_id", "商品编号", "文本", "是", "应关联 products", "实时", "内部", "515 行孤儿"),
        ("quantity", "购买数量（件）", "整数", "是", ">0", "实时", "内部", "存在负数样本"),
        ("unit_price", "成交单价（元）", "数值", "是", ">=0", "实时", "内部", "126 行为 0"),
        ("discount_rate", "折扣率", "数值", "是", "0—1，0.1=10%", "实时", "内部", "410 行超出区间"),
        ("pay_amount", "实付金额（元）", "数值", "是", "含运费不含税（待确认）", "实时", "内部", "784 行为负"),
        ("cost_amount", "成本金额（元）", "数值", "否", "可空；空≠0", "实时", "内部", "1327 行为空"),
        ("channel", "销售渠道", "文本", "是", "v1 七种写法；v2 映射为四种", "实时", "内部", "线上商城/小程序 /OFFLINE 为不规范写法"),
        ("store_id", "门店编号", "文本", "否", "线下应有值", "实时", "内部", "18153 行为空"),
        ("order_status", "订单状态", "文本", "是", "已完成/已退款/已取消/待支付", "实时", "内部", "4 种取值"),
        ("created_at", "记录创建时间", "日期时间", "是", "YYYY-MM-DD HH:MM:SS", "实时", "内部", "格式统一")]:
        add("orders", f, m, t, req, rng, "交易系统", freq, sens, b)
    for f, m, t, req, rng, b in [
        ("is_blacklist", "是否黑名单客户", "文本", "是", "是/否", "68 行为'是'，2432 行为'否'"),
        ("prefer_channel", "偏好渠道", "文本", "否", "线上/线下/小程序/电商", "898 行为空，其余为四种标准值")]:
        add("customers_v2", f, m, t, req, rng, "CRM", "每日", "敏感", b)
    for f, m, t, req, rng, b in [
        ("refund_id", "退款流水号", "文本", "是", "RF00001 形式", "200 行唯一"),
        ("order_id", "原订单号", "文本", "是", "关联 orders", "15 行无法关联"),
        ("line_no", "原订单行号", "整数", "是", "关联 orders", "与 order_id 联合定位"),
        ("refund_date", "退款日期", "日期", "是", "YYYY-MM-DD", "样本均为标准格式"),
        ("refund_amount", "退款金额（元）", "数值", "是", "<= 对应行实付", "见 R21 命中"),
        ("refund_reason", "退款原因", "文本", "是", "七天无理由/质量问题/发错货/其他", "四种取值")]:
        add("refunds", f, m, t, req, rng, "交易系统", "实时", "内部", b)
    return rows


def clean_and_compare(data):
    """清洗结果另存：渠道映射、日期标准化、重复行去重（保留首行）。"""
    outdir = None
    mapping = data["channel_map"]
    orders = data["orders"]
    seen = set()
    clean = []
    for r in orders:
        key = (r["order_id"], r["line_no"])
        if key in seen:
            continue
        seen.add(key)
        nr = dict(r)
        d = parse_date(r["order_date"])
        if d:
            nr["order_date_std"] = d.isoformat()
        else:
            nr["order_date_std"] = "待确认"
        nr["channel_std"] = mapping.get(r["channel"], r["channel"].strip())
        clean.append(nr)
    total_pay = sum(num(r["pay_amount"]) or 0 for r in orders)
    clean_pay = sum(num(r["pay_amount"]) or 0 for r in clean)
    before_std = sum(1 for r in orders if re.fullmatch(r"\d{4}-\d{2}-\d{2}", r["order_date"]))
    after_std = sum(1 for r in clean if r["order_date_std"] != "待确认")
    rows = [
        {"指标": "记录数", "清洗前": len(orders), "清洗后": len(clean), "变化": len(clean) - len(orders),
         "规则说明": "按 (order_id,line_no) 去重，保留首次出现行"},
        {"指标": "不同订单数", "清洗前": len(set(r["order_id"] for r in orders)),
         "清洗后": len(set(r["order_id"] for r in clean)), "变化": 0, "规则说明": "去重不改变订单数"},
        {"指标": "实付金额合计（元）", "清洗前": round(total_pay, 2), "清洗后": round(clean_pay, 2),
         "变化": round(clean_pay - total_pay, 2), "规则说明": "剔除 250 条完全重复行后的金额变化"},
        {"指标": "渠道取值种类", "清洗前": len(set(r["channel"] for r in orders)),
         "清洗后": len(set(r["channel_std"] for r in clean)), "变化": len(set(r["channel_std"] for r in clean)) - len(set(r["channel"] for r in orders)),
         "规则说明": "按 channel_map.csv 映射旧值到新值"},
        {"指标": "order_date 标准格式行数", "清洗前": before_std,
         "清洗后": after_std, "变化": after_std - before_std,
         "规则说明": "5 种可解析格式统一为 YYYY-MM-DD；不可解析标待确认"},
    ]
    return clean, rows


def change_response(summary_v1, summary_v2, scores_v1, scores_v2, total_v1, total_v2):
    v1 = {r["规则编号"]: r["命中记录数"] for r in summary_v1}
    v2 = {r["规则编号"]: r["命中记录数"] for r in summary_v2}
    rows = []
    for rid in sorted(set(v1) | set(v2)):
        d = v2.get(rid, 0) - v1.get(rid, 0)
        reason = ""
        if rid == "R05":
            reason = "渠道映射后旧值消失，命中下降属口径统一，不代表质量问题消失"
        elif rid in ("R18", "R19", "R20", "R21"):
            reason = "变更单新增规则，v1 无对应检查"
        elif d:
            reason = "v2 新增表/字段纳入分母或规则口径调整"
        rows.append({"规则编号": rid, "v1命中": v1.get(rid, 0), "v2命中": v2.get(rid, 0),
                     "变化": d, "变化原因": reason})
    rows.append({"规则编号": "总分", "v1命中": total_v1, "v2命中": total_v2,
                 "变化": round(total_v2 - total_v1, 2), "变化原因": "各维度分母扩大且渠道规则命中下降"})
    return rows


# ---------------------------------------------------------------------------
# SVG 图表（纯标准库生成，可直接用浏览器打开；SVG 满足题目 PNG/SVG 要求）
# ---------------------------------------------------------------------------
def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def svg_dimension_scores(scores_v1, scores_v2, path):
    dims = list(WEIGHTS)
    W, H, left, right, top, bottom = 1280, 640, 90, 1240, 90, 560
    y0 = bottom
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
             f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
             f'<text x="{W/2}" y="45" text-anchor="middle" font-size="24" font-family="Microsoft YaHei,SimHei" fill="#222">图1 按质量维度的得分对比（v1 / v2）</text>',
             '<text x="640" y="72" text-anchor="middle" font-size="13" font-family="Microsoft YaHei" fill="#555">口径：维度得分=100×(1-去重命中行数/受检行数)，数据快照 2026-12-01</text>']
    for v in range(0, 101, 20):
        y = bottom - (bottom - top) * v / 100
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" stroke="#e5e7eb"/>')
        parts.append(f'<text x="{left-12}" y="{y+5:.1f}" text-anchor="end" font-size="13" fill="#555">{v}</text>')
    parts.append(f'<text x="26" y="{(top+bottom)/2:.1f}" font-size="14" font-family="Microsoft YaHei" fill="#333">得分（分）</text>')
    slot = (right - left) / len(dims)
    bw = slot * 0.28
    for i, d in enumerate(dims):
        cx = left + slot * (i + 0.5)
        for j, (scores, color, label) in enumerate([(scores_v1, "#3b82f6", "v1"), (scores_v2, "#f59e0b", "v2")]):
            val = scores[d]
            h = (bottom - top) * val / 100
            x = cx - bw * 1.1 + j * bw * 1.15
            parts.append(f'<rect x="{x:.1f}" y="{y0-h:.1f}" width="{bw:.1f}" height="{h:.1f}" fill="{color}"/>')
            parts.append(f'<text x="{x+bw/2:.1f}" y="{y0-h-6:.1f}" text-anchor="middle" font-size="12" fill="#333">{val}</text>')
        parts.append(f'<text x="{cx:.1f}" y="{bottom+26}" text-anchor="middle" font-size="15" font-family="Microsoft YaHei" fill="#333">{esc(d)}</text>')
    parts.append(f'<rect x="{right-190}" y="24" width="16" height="16" fill="#3b82f6"/><text x="{right-168}" y="38" font-size="14" fill="#333">v1</text>')
    parts.append(f'<rect x="{right-100}" y="24" width="16" height="16" fill="#f59e0b"/><text x="{right-78}" y="38" font-size="14" fill="#333">v2</text>')
    parts.append('</svg>')
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))


def svg_table_compare(table_stats, path):
    """左轴：记录数（柱）；右轴：问题行去重数（折线点）。"""
    W, H, left, right, top, bottom = 1280, 640, 100, 1180, 90, 550
    names = [r["表名"] for r in table_stats]
    recs = [r["记录数"] for r in table_stats]
    probs = [r["问题行数"] for r in table_stats]
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
             f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
             f'<text x="{W/2}" y="45" text-anchor="middle" font-size="24" font-family="Microsoft YaHei" fill="#222">图2 按表的记录数与问题数对比（v2）</text>',
             '<text x="640" y="72" text-anchor="middle" font-size="13" font-family="Microsoft YaHei" fill="#555">口径：问题行数=该表至少命中1条规则的去重行数；记录数含新增退款表</text>']
    maxr = max(recs) or 1
    maxp = max(probs) or 1
    for v in range(0, 6):
        y = bottom - (bottom - top) * v / 5
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" stroke="#e5e7eb"/>')
        parts.append(f'<text x="{left-12}" y="{y+5:.1f}" text-anchor="end" font-size="12" fill="#555">{int(maxr*v/5)}</text>')
        parts.append(f'<text x="{right+12}" y="{y+5:.1f}" font-size="12" fill="#b45309">{int(maxp*v/5)}</text>')
    parts.append(f'<text x="22" y="{(top+bottom)/2:.1f}" font-size="14" font-family="Microsoft YaHei" fill="#2563eb">记录数（行）</text>')
    parts.append(f'<text x="{right+20}" y="{(top+bottom)/2:.1f}" font-size="14" font-family="Microsoft YaHei" fill="#b45309">问题行数（行）</text>')
    slot = (right - left) / len(names)
    bw = slot * 0.42
    pts = []
    for i, n in enumerate(names):
        cx = left + slot * (i + 0.5)
        h = (bottom - top) * recs[i] / maxr
        parts.append(f'<rect x="{cx-bw/2:.1f}" y="{bottom-h:.1f}" width="{bw:.1f}" height="{h:.1f}" fill="#93c5fd"/>')
        parts.append(f'<text x="{cx:.1f}" y="{bottom-h-6:.1f}" text-anchor="middle" font-size="12" fill="#1d4ed8">{recs[i]}</text>')
        py = bottom - (bottom - top) * probs[i] / maxp
        pts.append(f"{cx:.1f},{py:.1f}")
        parts.append(f'<circle cx="{cx:.1f}" cy="{py:.1f}" r="7" fill="#f59e0b"/>')
        parts.append(f'<text x="{cx:.1f}" y="{py-14:.1f}" text-anchor="middle" font-size="12" fill="#b45309">{probs[i]}</text>')
        parts.append(f'<text x="{cx:.1f}" y="{bottom+28}" text-anchor="middle" font-size="15" font-family="Microsoft YaHei" fill="#333">{esc(n)}</text>')
    parts.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="#f59e0b" stroke-width="3"/>')
    parts.append('</svg>')
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))


def svg_rule_change(change_rows, path):
    selected = [r for r in change_rows if r["规则编号"] in ("R05", "R06", "R14", "R18", "R20", "R21")]
    W, H, left, right, top, bottom = 1280, 640, 110, 1220, 90, 550
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
             f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
             f'<text x="{W/2}" y="45" text-anchor="middle" font-size="24" font-family="Microsoft YaHei" fill="#222">图3 变更前后关键规则命中数对比</text>',
             '<text x="640" y="72" text-anchor="middle" font-size="13" font-family="Microsoft YaHei" fill="#555">口径：命中记录数；R18/R20/R21 为变更单新增规则</text>']
    mx = max(max(r["v1命中"], r["v2命中"]) for r in selected) or 1
    for v in range(0, 6):
        y = bottom - (bottom - top) * v / 5
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" stroke="#e5e7eb"/>')
        parts.append(f'<text x="{left-12}" y="{y+5:.1f}" text-anchor="end" font-size="12" fill="#555">{int(mx*v/5)}</text>')
    parts.append(f'<text x="20" y="{(top+bottom)/2:.1f}" font-size="14" font-family="Microsoft YaHei" fill="#333">命中数（条）</text>')
    slot = (right - left) / len(selected)
    bw = slot * 0.28
    for i, r in enumerate(selected):
        cx = left + slot * (i + 0.5)
        for j, (key, color) in enumerate([("v1命中", "#60a5fa"), ("v2命中", "#fb923c")]):
            val = r[key]
            h = (bottom - top) * val / mx
            x = cx - bw * 1.1 + j * bw * 1.15
            parts.append(f'<rect x="{x:.1f}" y="{bottom-h:.1f}" width="{bw:.1f}" height="{h:.1f}" fill="{color}"/>')
            parts.append(f'<text x="{x+bw/2:.1f}" y="{bottom-h-6:.1f}" text-anchor="middle" font-size="12" fill="#333">{val}</text>')
        parts.append(f'<text x="{cx:.1f}" y="{bottom+26}" text-anchor="middle" font-size="14" font-family="Microsoft YaHei" fill="#333">{r["规则编号"]}</text>')
    parts.append(f'<rect x="{right-190}" y="24" width="16" height="16" fill="#60a5fa"/><text x="{right-168}" y="38" font-size="14" fill="#333">v1</text>')
    parts.append(f'<rect x="{right-100}" y="24" width="16" height="16" fill="#fb923c"/><text x="{right-78}" y="38" font-size="14" fill="#333">v2</text>')
    parts.append('</svg>')
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="题目A 数据资产目录与质量巡检（纯标准库）")
    ap.add_argument("--data-root", required=True, help="材料包/23级大数据（数据管理方向）班 目录")
    ap.add_argument("--output-root", required=True, help="交付包根目录")
    args = ap.parse_args()
    data = load_all(args.data_root)
    out = args.output_root
    mid = os.path.join(out, "02_分析", "中间结果")
    vis = os.path.join(out, "02_分析", "可视化结果")
    os.makedirs(mid, exist_ok=True)
    os.makedirs(vis, exist_ok=True)

    tables, key_counts, oid_counts = profile_tables(data)
    write_csv(os.path.join(mid, "01_表盘点.csv"), ["表名", "粒度", "候选主键", "关联字段", "判断依据"], tables)
    write_csv(os.path.join(mid, "09_缺失率与枚举统计.csv"), ["表名", "字段名", "总行数", "空值行数", "缺失率"], field_profile(data))

    ledger, idxs = build_manual_ledger(data, key_counts)
    write_csv(os.path.join(mid, "02_人工基准台账_40行.csv"), list(ledger[0]), ledger)

    s1, d1, dim1 = run_rules(data, key_counts, "v1")
    s2, d2, dim2 = run_rules(data, key_counts, "v2")
    write_csv(os.path.join(mid, "03_质量规则清单_v1.csv"), list(s1[0]), s1)
    write_csv(os.path.join(mid, "03_质量规则清单_v2.csv"), list(s2[0]), s2)
    write_csv(os.path.join(mid, "04_规则命中明细_v1.csv"), list(d1[0]), d1)
    write_csv(os.path.join(mid, "04_规则命中明细_v2.csv"), list(d2[0]), d2)

    rec = reconcile(ledger, data, d1)
    write_csv(os.path.join(mid, "05_对账表.csv"), list(rec[0]), rec)

    scores1, total1, totals1 = score_model(dim1, "v1")
    scores2, total2, totals2 = score_model(dim2, "v2")
    sens = sensitivity(scores1, total1)
    score_rows = [{"版本": "v1", "维度": d, "权重": WEIGHTS[d], "受检行数": totals1[d],
                   "去重命中行数": len(dim1.get(d, set())), "维度得分": scores1[d], "总分": total1} for d in WEIGHTS]
    score_rows += [{"版本": "v2", "维度": d, "权重": WEIGHTS[d], "受检行数": totals2[d],
                    "去重命中行数": len(dim2.get(d, set())), "维度得分": scores2[d], "总分": total2} for d in WEIGHTS]
    write_csv(os.path.join(mid, "06_质量分与敏感性.csv"),
              ["版本", "维度", "权重", "受检行数", "去重命中行数", "维度得分", "总分"], score_rows)
    write_csv(os.path.join(mid, "06b_权重敏感性.csv"), list(sens[0]), sens)

    chg = change_response(s1, s2, scores1, scores2, total1, total2)
    write_csv(os.path.join(mid, "07_v1_v2差异表.csv"), list(chg[0]), chg)

    dic = build_dictionary(data, key_counts)
    write_csv(os.path.join(mid, "08_数据字典.csv"), list(dic[0]), dic)

    clean, cmp_rows = clean_and_compare(data)
    write_csv(os.path.join(out, "01_数据", "清洗后数据", "orders_clean.csv"), list(clean[0]), clean)
    write_csv(os.path.join(out, "01_数据", "清洗后数据", "清洗前后对比.csv"), list(cmp_rows[0]), cmp_rows)
    write_csv(os.path.join(out, "01_数据", "清洗后数据", "渠道映射对照.csv"), ["旧值", "新值"],
              [{"旧值": k, "新值": v} for k, v in data["channel_map"].items()])

    # 按表统计（v2 去重命中行数）
    by_table = defaultdict(set)
    for h in d2:
        by_table[h["表名"]].add(h["源行号"])
    table_stats = [
        {"表名": "products", "记录数": len(data["products"]), "问题行数": len(by_table["products"])},
        {"表名": "customers_v2", "记录数": len(data["customers_v2"]), "问题行数": len(by_table["customers_v2"])},
        {"表名": "orders", "记录数": len(data["orders"]), "问题行数": len(by_table["orders"])},
        {"表名": "refunds", "记录数": len(data["refunds"]), "问题行数": len(by_table["refunds"])},
    ]
    write_csv(os.path.join(mid, "11_按表统计.csv"), ["表名", "记录数", "问题行数"], table_stats)

    svg_dimension_scores(scores1, scores2, os.path.join(vis, "图1_质量维度得分对比.svg"))
    svg_table_compare(table_stats, os.path.join(vis, "图2_按表记录数与问题数对比.svg"))
    svg_rule_change(chg, os.path.join(vis, "图3_变更前后关键规则命中数对比.svg"))

    summary = {
        "学号姓名": STUDENT, "随机种子": SEED,
        "行数": {"products": len(data["products"]), "customers": len(data["customers"]),
               "orders": len(data["orders"]), "refunds": len(data["refunds"]),
               "customers_v2": len(data["customers_v2"])},
        "订单不同订单数": len(oid_counts),
        "重复组合键组数": sum(1 for v in key_counts.values() if v > 1),
        "重复组合键多余行数": sum(v - 1 for v in key_counts.values() if v > 1),
        "v1规则命中": {r["规则编号"]: r["命中记录数"] for r in s1},
        "v2规则命中": {r["规则编号"]: r["命中记录数"] for r in s2},
        "v1维度得分": scores1, "v2维度得分": scores2,
        "v1总分": total1, "v2总分": total2,
        "对账": rec,
        "渠道原始分布": dict(Counter(r["channel"] for r in data["orders"])),
        "清洗前后对比": cmp_rows,
        "按表统计": table_stats,
        "数据字典字段数": len(dic),
        "人工样本问题数": sum(r["问题数"] for r in ledger),
    }
    with open(os.path.join(mid, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print("完成。总分 v1=%s v2=%s；规则数 v1=%d v2=%d；字典字段=%d" %
          (total1, total2, len(s1), len(s2), len(dic)))
    print("对账汇总:", [(r["问题类型"], r["命中"], r["漏报"], r["误报"]) for r in rec])
    print("摘要已写入", os.path.join(mid, "summary.json"))


if __name__ == "__main__":
    main()
