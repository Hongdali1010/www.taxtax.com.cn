#!/usr/bin/env python3
"""
每日抓取中国国家税务总局 (chinatax.gov.cn) 最新税收政策，
自动提炼「速记口诀 + 核心要点」并生成「政策填空自测题」，输出为 policies.json。

可选环境变量（推荐配置，用于高质量总结与出题）：
  LLM_API_URL   如 https://api.deepseek.com/v1/chat/completions
  LLM_API_KEY   你的 API Key
  LLM_MODEL     如 deepseek-chat（默认）
未配置 LLM 时自动使用内置正则引擎提取百分比、天数、金额阈值生成填空题。
"""

import argparse
import datetime
import json
import os
import re
import urllib.parse
import urllib.request
from typing import Dict, List, Tuple

STA_LIST_URLS = [
    "https://fgk.chinatax.gov.cn/zcfgk/c100012/list.html",
    "https://www.chinatax.gov.cn/chinatax/n810341/n810755/index.html",
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
}


def fetch_html(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        for enc in ("utf-8", "gb18030", "gbk"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="ignore")


def strip_html(html_text: str) -> str:
    text = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", html_text, flags=re.I)
    text = re.sub(r"<br\s*/?>|</p>|</div>|</li>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"&nbsp;|&#160;", " ", text)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines() if ln.strip()]
    return "\n".join(lines)


def detect_tax_type(text: str) -> str:
    for tax, kws in [
        ("增值税", ["增值税", "进项税额", "一般纳税人", "小规模", "发票"]),
        ("个人所得税", ["个人所得税", "个税", "离岸信托", "经营所得", "综合所得"]),
        ("企业所得税", ["企业所得税", "汇算清缴", "税前扣除", "研发费用"]),
        ("房产税", ["房产税"]),
        ("印花税", ["印花税"]),
    ]:
        if any(k in text for k in kws):
            return tax
    return "综合税政"


def parse_candidates_from_list(list_url: str, limit: int = 8) -> List[Tuple[str, str]]:
    html = fetch_html(list_url)
    found: List[Tuple[str, str]] = []
    seen = set()
    for href, title in re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>([^<]{8,120})</a>', html, flags=re.I):
        title_clean = re.sub(r"\s+", "", title)
        if not any(k in title_clean for k in ("公告", "通知", "办法", "税", "发票")):
            continue
        full_url = urllib.parse.urljoin(list_url, href)
        if full_url not in seen and "chinatax.gov.cn" in full_url:
            seen.add(full_url)
            found.append((title_clean, full_url))
        if len(found) >= limit:
            break
    return found


def build_rule_based_memory(title: str, body: str, url: str) -> Dict:
    doc_match = re.search(r"((?:财政部\s*)?(?:国家)?税务总局公告\s*20\d{2}年第\d+号|财税〔20\d{2}〕\d+号)", body)
    doc_no = doc_match.group(1) if doc_match else "国家税务总局最新政策"
    date_match = re.search(r"(20\d{2}年\d{1,2}月\d{1,2}日)", body)
    eff_date = date_match.group(1) if date_match else datetime.date.today().isoformat()
    tax_type = detect_tax_type(title + body)

    # Extract concise sentences with numbers/dates/rates for keyPoints & blanks
    sentences = [s.strip() for s in re.split(r"[。\n]", body) if 18 <= len(s.strip()) <= 110]
    key_sents = [s for s in sentences if re.search(r"\d+(?:\.\d+)?%|\d+万元|\d+个工作日|\d+日|\d+年|不得|除外|视同", s)][:8]
    if not key_sents:
        key_sents = sentences[:3]

    pitfalls = [
        f"易错提醒：重点核对本文件适用边界、例外情形与施行起始时间（{eff_date}），避免沿用旧口径"
    ]
    quizzes = []
    for idx, sent in enumerate(key_sents):
        m = re.search(r"(\d+(?:\.\d+)?%|\d+万元|\d+个工作日|\d+天|\d+年\d{1,2}月\d{1,2}日)", sent)
        if m:
            ans = m.group(1)
            quizzes.append({
                "id": f"auto-fill-{abs(hash(url + str(idx))) % 10**8}",
                "type": "fill",
                "focus": "政策重点",
                "template": sent.replace(ans, "___", 1) + "。",
                "answers": [ans],
                "hint": f"重点记忆该条款中的核心数字/日期（{tax_type}）",
                "explanation": f"原文要点：{sent}。",
            })
    if key_sents:
        j_sent = key_sents[0]
        if "不得" in j_sent:
            quizzes.append({
                "id": f"auto-judge-{abs(hash(url + 'j')) % 10**8}",
                "type": "judge",
                "focus": "易错坑点",
                "template": f"判断：{j_sent.replace('不得', '可以', 1)}。",
                "answers": ["错误"],
                "hint": "注意原文中的禁止性或限制性表述",
                "explanation": f"错误！原文明确规定：{j_sent}。",
            })
        else:
            quizzes.append({
                "id": f"auto-judge-{abs(hash(url + 'j')) % 10**8}",
                "type": "judge",
                "focus": "实务关注",
                "template": f"判断：{j_sent}。",
                "answers": ["正确"],
                "hint": "核对该条款是否为新政策原文核心要求",
                "explanation": f"正确！依据原文：{j_sent}。",
            })

    return {
        "id": f"sta-{abs(hash(url)) % 10**9}",
        "docNo": doc_no,
        "title": title,
        "taxType": tax_type,
        "issueDate": datetime.date.today().isoformat(),
        "effectiveDate": eff_date,
        "sourceUrl": url,
        "mnemonic": f"【速记口诀】{title}（{doc_no}），重点掌握下方 {len(key_sents)} 条核心数字、实务关注点与易错边界。",
        "keyPoints": key_sents or [title],
        "pitfalls": pitfalls,
        "quizzes": quizzes,
    }


def enrich_with_llm(item: Dict, body: str) -> Dict:
    api_url = os.getenv("LLM_API_URL")
    api_key = os.getenv("LLM_API_KEY")
    model = os.getenv("LLM_MODEL", "deepseek-chat")
    if not api_url or not api_key:
        return item

    prompt = (
        "你是资深注册税务师实务与考试辅导专家。请深入解读以下国家税务总局新政策，重点提炼："
        "①新政策想表达的核心变化与重点；②实务操作中着重关注的口径与期限；③最容易踩坑、混淆的易错点。"
        "请总结成方便快速记忆的要点，并不限题目数量，根据该政策的条款密度与实务复杂度，将所有重点关注点与易错坑点全部通过「填空题 + 判断题」相结合的方式出题覆盖（短政策可出3-5题，复杂/重磅政策可出6-12题甚至更多，确保每个易错点和核心口径都有对应自测题）。"
        "严格返回JSON对象（不要markdown代码块），字段为："
        "docNo（文号）、taxType（增值税/企业所得税/个人所得税/房产税/印花税/综合税政）、effectiveDate（施行日期）、"
        "mnemonic（【速记口诀】开头的一句顺口溜，70字以内）、"
        "keyPoints（3-5条核心重点与实务关注要点数组，突出关键数字/条件/申报口径）、"
        "pitfalls（2-3条高频易错避坑提醒数组，以「易错点1：...」开头）、"
        "quizzes（不限数量，按需全覆盖的题目数组，每题含 id, type（'fill' 表示填空题，'judge' 表示判断题）, focus（'易错坑点'/'政策重点'/'实务关注' 之一）, "
        "template（填空题用 ___ 表示每个填空；判断题以「判断：」开头写出带常见误区或核心规则的陈述句）, "
        "answers（填空题为对应答案字符串数组；判断题为 ['正确'] 或 ['错误']）, "
        "hint（简短记忆提示）, explanation（直指法条依据与避坑原理解析））。\n"
        f"标题：{item['title']}\n正文全文/节选：\n{body[:8000]}"
    )
    is_gemini_native = ("generativelanguage.googleapis.com" in api_url) or api_key.startswith("AQ.")
    if is_gemini_native:
        target_model = model if model.startswith("gemini") else "gemini-2.5-flash"
        target_url = f"https://generativelanguage.googleapis.com/v1beta/models/{target_model}:generateContent"
        payload = json.dumps({
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2},
        }).encode("utf-8")
        req = urllib.request.Request(
            target_url,
            data=payload,
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
            method="POST",
        )
    else:
        payload = json.dumps({
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
        }).encode("utf-8")
        req = urllib.request.Request(
            api_url,
            data=payload,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            method="POST",
        )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if is_gemini_native:
                raw_txt = data["candidates"][0]["content"]["parts"][0]["text"].strip()
            else:
                raw_txt = data["choices"][0]["message"]["content"].strip()
            txt = re.sub(r"^```json\s*|\s*```$", "", raw_txt)
            ai = json.loads(txt)
            for k in ("docNo", "taxType", "effectiveDate", "mnemonic", "keyPoints", "pitfalls", "quizzes"):
                if ai.get(k):
                    item[k] = ai[k]
    except Exception as exc:
        print(f"[WARN] LLM 政策总结失败，已使用内置规则提取: {exc}")
    return item


def main():
    parser = argparse.ArgumentParser(description="每日抓取国家税务总局新政并生成填空题")
    parser.add_argument("--output", default="policies.json")
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()

    existing: List[Dict] = []
    if os.path.exists(args.output):
        with open(args.output, "r", encoding="utf-8") as f:
            raw = json.load(f)
            existing = raw if isinstance(raw, list) else raw.get("policies", [])

    known_urls = {p.get("sourceUrl") for p in existing}
    known_titles = {p.get("title") for p in existing}
    added = 0

    for list_url in STA_LIST_URLS:
        try:
            candidates = parse_candidates_from_list(list_url, limit=args.limit)
        except Exception as exc:
            print(f"[WARN] 拉取目录失败 {list_url}: {exc}")
            continue
        for title, url in candidates:
            if url in known_urls or title in known_titles:
                continue
            try:
                body = strip_html(fetch_html(url))
                item = build_rule_based_memory(title, body, url)
                item = enrich_with_llm(item, body)
                if item.get("quizzes"):
                    existing.insert(0, item)
                    known_urls.add(url)
                    known_titles.add(title)
                    added += 1
            except Exception as exc:
                print(f"[WARN] 解析政策详情失败 {url}: {exc}")

    payload = {
        "lastFetchedAt": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
        "policies": existing[:50],
    }
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"国税新政同步完成：新增 {added} 篇，当前共 {len(existing)} 篇 -> {args.output}")


if __name__ == "__main__":
    main()
