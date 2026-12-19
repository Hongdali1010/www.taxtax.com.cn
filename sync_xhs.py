#!/usr/bin/env python3
"""
税个好觉 (@税个好觉🥕, UID: 69b9663c000000003301e646) 每24小时小红书笔记自动同步与归类脚本
支持 3 种数据源（按优先级自动读取）：
1. 环境变量 XHS_RSS_URL 或 --rss（例如自建 RSSHub：https://你的域名/xiaohongshu/user/69b9663c000000003301e646/notes）
2. 环境变量 XHS_FEED_JSON_URL 或 --json-url（例如飞书多维表格 / Notion 同步出的 JSON 列表）
3. 本地文件 --input raw_notes.txt（多条分享文案用 --- 分隔）

支持可选大模型 API（环境变量 LLM_API_URL + LLM_API_KEY + LLM_MODEL）精准归类，未配置时自动使用内置五大税种规则引擎。
"""

import argparse
import datetime
import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from typing import Dict, List

TAXONOMY = {
    "企业所得税": ["汇算清缴", "税务合规", "税前扣除", "资产损失", "税务风险", "税务稽查"],
    "个人所得税": ["汇算清缴", "税务合规", "税务风险", "税务稽查"],
    "增值税": ["纳税申报", "进项转出"],
    "房产税": [],
    "印花税": [],
}

L1_KEYWORDS = {
    "企业所得税": ["企业所得税", "企税", "税前扣除", "资产损失", "跨境", "小微企业", "研发费用", "利润", "成本票", "加计扣除"],
    "个人所得税": ["个人所得税", "个税", "工资", "薪金", "年终奖", "劳务报酬", "专项附加扣除", "综合所得"],
    "增值税": ["增值税", "进项转出", "进项", "销项", "开票", "发票", "专票", "普票", "数电票", "税目", "纳税申报", "代扣代缴自然人增值税", "红冲"],
    "房产税": ["房产税", "从价计征", "从租计征", "房产原值", "自有房产", "出租房产"],
    "印花税": ["印花税", "应税凭证", "合同印花税", "借款合同", "买卖合同", "租赁合同", "实收资本"],
}

L2_KEYWORDS = {
    "企业所得税": {
        "汇算清缴": ["汇算清缴", "年度申报", "A10", "纳税调整"],
        "税务合规": ["合规", "跨境", "征管", "新模式", "培训", "政策"],
        "税前扣除": ["税前扣除", "扣除", "白条", "凭证", "招待费", "广宣费", "福利费"],
        "资产损失": ["资产损失", "坏账", "报废", "盘亏", "呆账", "留存备查"],
        "税务风险": ["风险", "预警", "红线", "避坑", "靠得住", "异常"],
        "税务稽查": ["稽查", "检查", "约谈", "补税", "滞纳金", "罚款", "虚开"],
    },
    "个人所得税": {
        "汇算清缴": ["汇算清缴", "年度汇算", "退税", "补税", "专项附加扣除", "年终奖"],
        "税务合规": ["合规", "申报", "扣缴", "代扣代缴", "筹划"],
        "税务风险": ["风险", "公转私", "私户", "避坑", "预警"],
        "税务稽查": ["稽查", "检查", "补税", "滞纳金", "偷税", "罚款"],
    },
    "增值税": {
        "进项转出": ["进项转出", "进项税额转出", "不得抵扣", "集体福利", "个人消费", "非正常损失"],
        "纳税申报": ["纳税申报", "申报", "开票", "税目", "代扣代缴", "代开发票", "免税", "留抵"],
    },
}


def extract_post_url(text: str) -> str:
    m = re.search(
        r"https?://(?:www\.)?(?:xiaohongshu\.com/(?:explore|discovery/item)/[A-Za-z0-9]+[^\s，。！!）】]*|xhslink\.com/[A-Za-z0-9/_-]+[^\s，。！!）】]*|rednote\.com/(?:explore|discovery/item)/[A-Za-z0-9]+[^\s，。！!）】]*)",
        text or "",
        re.IGNORECASE,
    )
    return m.group(0) if m else ""


def classify_item(title: str, content: str, post_url: str, likes: int = 0) -> Dict:
    full = f"{title}\n{content}"
    tags: List[str] = []
    for m in re.findall(r"#([^\s#\[【]+)", full):
        if len(m) <= 14 and m not in tags:
            tags.append(m)

    best_l1, max_l1 = "增值税", 0
    for l1, kws in L1_KEYWORDS.items():
        score = 0
        for kw in kws:
            if kw in full:
                score += 2 if len(kw) >= 4 else 1
                if kw not in tags and len(tags) < 3:
                    tags.append(kw)
        if score > max_l1:
            max_l1, best_l1 = score, l1

    subs = TAXONOMY[best_l1]
    best_l2 = ""
    if subs:
        best_l2, max_l2 = subs[0], 0
        for l2, kws in L2_KEYWORDS.get(best_l1, {}).items():
            score = sum(1 for kw in kws if kw in full)
            if score > max_l2:
                max_l2, best_l2 = score, l2

    cleaned_content = re.sub(r"<[^>]+>|https?://\S+|#[^\s#]+", "", content or "").strip()
    summary = (cleaned_content or title)[:140]

    item = {
        "id": f"xhs-{abs(hash(title + post_url)) % 10**9}",
        "title": title[:60],
        "level1": best_l1,
        "level2": best_l2,
        "summary": summary,
        "likes": likes,
        "postUrl": post_url,
        "tags": tags[:3],
        "date": datetime.date.today().isoformat(),
    }
    return enrich_with_llm(item)


def enrich_with_llm(item: Dict) -> Dict:
    api_url = os.getenv("LLM_API_URL")
    api_key = os.getenv("LLM_API_KEY")
    model = os.getenv("LLM_MODEL", "deepseek-chat")
    if not api_url or not api_key:
        return item

    prompt = (
        "你是资深注册税务师。请根据以下小红书笔记标题与摘要，返回严格JSON（不要markdown代码块），字段："
        "level1（企业所得税/个人所得税/增值税/房产税/印花税 选1个），"
        "level2（企业所得税选：汇算清缴/税务合规/税前扣除/资产损失/税务风险/税务稽查；"
        "个人所得税选：汇算清缴/税务合规/税务风险/税务稽查；增值税选：纳税申报/进项转出；房产税和印花税填空字符串），"
        "summary（50-90字中文核心结论），tags（2-3个关键词数组）。\n"
        f"标题：{item['title']}\n摘要：{item['summary']}"
    )
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.1,
    }).encode("utf-8")
    req = urllib.request.Request(
        api_url,
        data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            text = re.sub(r"^```json\s*|\s*```$", "", data["choices"][0]["message"]["content"].strip())
            ai = json.loads(text)
            if ai.get("level1") in TAXONOMY:
                item["level1"] = ai["level1"]
                valid_subs = TAXONOMY[item["level1"]]
                item["level2"] = ai.get("level2", "") if ai.get("level2") in valid_subs else (valid_subs[0] if valid_subs else "")
            if ai.get("summary"):
                item["summary"] = str(ai["summary"])[:140]
            if isinstance(ai.get("tags"), list) and ai["tags"]:
                item["tags"] = [str(t) for t in ai["tags"][:3]]
    except Exception as exc:
        print(f"[WARN] LLM 归类失败，已回退规则引擎: {exc}")
    return item


def fetch_rss(rss_url: str) -> List[Dict]:
    req = urllib.request.Request(rss_url, headers={"User-Agent": "ShuigehaojueSyncBot/2.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        root = ET.fromstring(resp.read())
    results = []
    for node in root.findall(".//item"):
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        desc = (node.findtext("description") or "").strip()
        if title and link:
            results.append(classify_item(title, desc, link))
    return results


def fetch_json_feed(feed_url: str) -> List[Dict]:
    req = urllib.request.Request(feed_url, headers={"User-Agent": "ShuigehaojueSyncBot/2.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    rows = data if isinstance(data, list) else data.get("items", [])
    results = []
    for row in rows:
        title = str(row.get("title", "")).strip()
        link = str(row.get("postUrl") or row.get("url") or "").strip()
        content = str(row.get("summary") or row.get("content") or "").strip()
        likes = int(row.get("likes") or 0)
        if title:
            results.append(classify_item(title, content, link, likes))
    return results


def parse_txt(path: str) -> List[Dict]:
    with open(path, "r", encoding="utf-8") as f:
        blocks = [b.strip() for b in re.split(r"\n\s*---+\s*\n|\n{2,}", f.read()) if b.strip()]
    results = []
    for block in blocks:
        url = extract_post_url(block)
        cleaned = re.sub(r"https?://\S+", "", block)
        cleaned = re.sub(r"\d+\s+\S+发布了一篇小红书笔记，快来看吧！", "", cleaned)
        cleaned = re.sub(r"复制本条信息，打开【小红书】App查看精彩内容！", "", cleaned).strip()
        lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
        title = lines[0] if lines else "小红书财税笔记"
        body = "\n".join(lines[1:]) if len(lines) > 1 else title
        results.append(classify_item(title, body, url))
    return results


def main():
    parser = argparse.ArgumentParser(description="税个好觉 每24小时小红书自动同步与归类脚本")
    parser.add_argument("--rss", default=os.getenv("XHS_RSS_URL", ""))
    parser.add_argument("--json-url", default=os.getenv("XHS_FEED_JSON_URL", ""))
    parser.add_argument("--input", default="")
    parser.add_argument("--output", default="notes.json")
    args = parser.parse_args()

    existing: List[Dict] = []
    if os.path.exists(args.output):
        with open(args.output, "r", encoding="utf-8") as f:
            raw = json.load(f)
            existing = raw if isinstance(raw, list) else raw.get("notes", [])

    incoming: List[Dict] = []
    if args.rss:
        incoming.extend(fetch_rss(args.rss))
    if args.json_url:
        incoming.extend(fetch_json_feed(args.json_url))
    if args.input and os.path.exists(args.input):
        incoming.extend(parse_txt(args.input))

    by_title = {n["title"]: n for n in existing}
    added, updated = 0, 0
    for item in incoming:
        if item["title"] in by_title:
            if item["postUrl"]:
                by_title[item["title"]]["postUrl"] = item["postUrl"]
            by_title[item["title"]]["level1"] = item["level1"]
            by_title[item["title"]]["level2"] = item["level2"]
            updated += 1
        else:
            existing.insert(0, item)
            by_title[item["title"]] = item
            added += 1

    payload = {
        "lastSyncedAt": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
        "notes": existing,
    }
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"同步完成：新增 {added} 篇，更新 {updated} 篇，共 {len(existing)} 篇 -> {args.output}")


if __name__ == "__main__":
    main()
