#!/usr/bin/env python3
"""将《崩坏：星穹铁道》 BWiki 来源同步为本地 Markdown 知识库。"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import os
import re
import shutil
import shlex
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any


SITE_URL = "https://wiki.biligame.com/sr"
API_URL = f"{SITE_URL}/api.php"
GAME_NAME = "崩坏：星穹铁道"
SITE_LABEL = "崩坏：星穹铁道 BWiki"
PROJECT_SLUG = "star-rail"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "Chrome/150.0.0.0 Safari/537.36 star-rail-knowledge-sync/1.0"
)
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = REPO_ROOT / "knowledge"
HASHED_GENERATED_FILES = {"DEFAULT_INDEX.md", "INDEX.md", "REDIRECTS.md", "siteinfo.json"}
GENERATED_OUTPUT_NAMES = {
    "pages",
    "raw",
    "manifest.json",
    *HASHED_GENERATED_FILES,
}

CATEGORY_ORDER = [
    "角色",
    "武器装备",
    "道具材料",
    "时装外观",
    "地图地点",
    "玩法系统",
    "剧情世界观",
    "公告活动",
    "攻略资料",
    "媒体社区",
    "其他",
]

RETRIEVAL_TIER_ORDER = ["default", "reference", "archive"]
RETRIEVAL_TIER_LABELS = {
    "default": "默认检索",
    "reference": "按需参考",
    "archive": "归档",
}

DEFAULT_SOURCE_CATEGORIES = {'角色剧情', '世界观', '角色语音', '主线', '角色故事', '短信', '同行任务', '角色', '任务'}
DEFAULT_TITLE_ALLOWLIST = {'星穹铁道', '崩坏：星穹铁道'}
REFERENCE_KNOWLEDGE_CATEGORIES = {"武器装备", "道具材料", "时装外观", "地图地点", "玩法系统", "剧情世界观"}
ARCHIVE_SOURCE_CATEGORIES = {"公告", "活动", "攻略", "同人", "配音演员", "媒体", "赛事"}
CONTENT_KIND_BY_SOURCE_CATEGORY = {
    "角色": "角色主词条",
    "角色语音": "角色语音",
    "角色故事": "角色故事",
    "角色剧情": "角色剧情",
    "语音": "角色语音",
    "主线": "主线剧情",
    "世界任务": "世界任务",
    "同行任务": "同行任务",
    "传说任务": "传说任务",
    "短信": "短信资料",
    "配音演员": "配音演员资料",
    "公告": "历史公告",
    "活动": "历史活动",
    "攻略": "攻略资料",
}

MEDIA_FILE_EXTENSION_PATTERN = r"(?:avif|gif|jpe?g|m4a|mp3|mp4|ogg|png|svg|wav|webm|webp)"
MEDIA_REFERENCE_SUFFIX_PATTERN = (
    rf"\.{MEDIA_FILE_EXTENSION_PATTERN}"
    r"(?:[?#][^\s|]*)?"
    r"(?:\s*[（(][^）)\n]*[）)])?"
)
MEDIA_REFERENCE_CELL_PATTERN = re.compile(
    rf"(?:媒体文件|Media|文件|语音文件)\s*[:：]\s*.+?{MEDIA_REFERENCE_SUFFIX_PATTERN}",
    re.IGNORECASE,
)
EMPTY_SKILL_MEDIA_TABS_PATTERN = re.compile(r"(?!)")
KNOWN_OPTION_TEXT_REPAIRS: dict[str, str] = {}

FORBIDDEN_MARKDOWN_PATTERNS = {
    "MediaWiki 表格起始符": re.compile(r"(?m)^\s*\{\|"),
    "MediaWiki 表格行分隔符": re.compile(r"(?m)^\s*\|-"),
    "MediaWiki 表格结束符": re.compile(r"(?m)^\s*\|\}"),
    "未展开模板": re.compile(r"\{\{|\}\}"),
    "MediaWiki 魔术词": re.compile(r"__[A-Z]+__"),
    "MediaWiki 文件或分类链接": re.compile(r"\[\[(?:File|文件|分类):", re.IGNORECASE),
    "样式或脚本标签": re.compile(r"<(?:style|script)\b", re.IGNORECASE),
    "布局属性": re.compile(r"(?m)^\s*(?:class|style|rowspan|colspan)\s*="),
    "孤立空列表项": re.compile(r"(?m)^\s*-\s*$"),
    "媒体文件引用": re.compile(
        rf"(?im)(?:^|\|\s*)(?:媒体文件|Media|文件|语音文件)\s*[:：]\s*[^|\n]+?"
        rf"{MEDIA_REFERENCE_SUFFIX_PATTERN}(?=\s*(?:\||$))"
    ),
    "尾随选项分隔符": re.compile(r"(?m)^.*选项：.* /$"),
    "孤立界面关闭符": re.compile(r"(?m)^×$"),
}

CATEGORY_PATTERNS = {'角色': re.compile('角色|语音|配音|人物'), '武器装备': re.compile('武器|光锥|装备|圣遗物|遗器|命途'), '道具材料': re.compile('道具|材料|物品|食物|奇物|消耗品'), '时装外观': re.compile('时装|衣装|服装|皮肤|装扮'), '地图地点': re.compile('地图|地区|地点|区域|星球|国度'), '玩法系统': re.compile('玩法|机制|系统|战斗|模拟宇宙|深渊|忘却之庭'), '剧情世界观': re.compile('剧情|世界观|任务|主线|传说|同行|势力|阵营'), '公告活动': re.compile('公告|活动|版本|更新'), '攻略资料': re.compile('攻略|考据|配队|培养|指南|教程'), '媒体社区': re.compile('视频|媒体|同人|音乐|赛事|壁纸')}
BLOCK_MARKERS = ("请求已被站点的安全策略拦截", "Access Restricted", "statusCode>567")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="知识库输出目录")
    parser.add_argument("--batch-size", type=int, default=10, help="每次 API 请求处理的页面数")
    parser.add_argument("--delay", type=float, default=2.0, help="成功请求之间的等待秒数")
    parser.add_argument(
        "--resolve-ip",
        action="append",
        default=[],
        help="将 wiki.biligame.com 固定到指定 CDN IP，可重复传入",
    )
    parser.add_argument("--ssh-host", help="通过 SSH 主机转发 BWiki 请求，例如 aliyun-shanghai")
    parser.add_argument("--titles-file", type=Path, help="只同步此文件列出的主命名空间页面标题")
    parser.add_argument("--max-pages", type=int, help="仅抓取前 N 页，用于调试")
    parser.add_argument("--check", action="store_true", help="只做本地完整性校验，不访问网络")
    return parser.parse_args()

def discover_cdn_ips(explicit_ips: list[str]) -> list[str]:
    candidates: list[str] = []
    candidates.extend(explicit_ips)
    candidates.extend(filter(None, os.environ.get("BWIKI_RESOLVE_IP", "").split(",")))

    for endpoint in (
        "https://dns.google/resolve?name=wiki.biligame.com&type=A",
        "https://dns.alidns.com/resolve?name=wiki.biligame.com&type=A",
    ):
        try:
            request = urllib.request.Request(endpoint, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=15) as response:
                payload = json.load(response)
            for answer in payload.get("Answer", []):
                if answer.get("type") == 1:
                    candidates.append(answer["data"])
        except (OSError, ValueError, KeyError):
            continue

    try:
        candidates.extend(item[4][0] for item in socket.getaddrinfo("wiki.biligame.com", 443, socket.AF_INET))
    except OSError:
        pass

    unique: list[str] = []
    for candidate in candidates:
        candidate = candidate.strip()
        if candidate and candidate not in unique:
            unique.append(candidate)
    return unique


class BWikiClient:
    def __init__(self, ips: list[str], delay: float, ssh_host: str | None = None) -> None:
        self.ips = ips
        self.delay = max(0.0, delay)
        self.ssh_host = ssh_host
        self.request_count = 0

    def _command(self, params: dict[str, Any], ip: str | None) -> list[str]:
        curl = [
            "curl", "-4", "--http1.1", "-fsS", "--connect-timeout", "10", "--max-time", "120",
            "-A", USER_AGENT, "-H", "Accept: application/json",
        ]
        if ip and not self.ssh_host:
            curl.extend(["--resolve", f"wiki.biligame.com:443:{ip}"])
        for key, value in params.items():
            curl.extend(["--data-urlencode", f"{key}={value}"])
        curl.append(API_URL)
        if not self.ssh_host:
            return curl
        remote_command = " ".join(shlex.quote(arg) for arg in curl)
        return [
            "ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
            "-o", "ControlMaster=auto", "-o", "ControlPersist=120",
            "-o", f"ControlPath=/tmp/{PROJECT_SLUG}-bwiki-%C", self.ssh_host, remote_command,
        ]

    def api(self, params: dict[str, Any]) -> dict[str, Any]:
        last_error = "未知错误"
        attempts = 3
        nodes = self.ips or [None]
        candidates = [nodes[index % len(nodes)] for index in range(attempts)]

        for attempt, ip in enumerate(candidates, start=1):
            command = self._command(params, ip)
            try:
                result = subprocess.run(
                    command,
                    check=True,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="strict",
                )
                body = result.stdout
                if any(marker in body for marker in BLOCK_MARKERS):
                    raise RuntimeError("EdgeOne 567 安全策略拦截")
                payload = json.loads(body)
                if "error" in payload:
                    raise RuntimeError(json.dumps(payload["error"], ensure_ascii=False))
                if ip and self.ips and self.ips[0] != ip:
                    self.ips.remove(ip)
                    self.ips.insert(0, ip)
                self.request_count += 1
                if self.delay:
                    time.sleep(self.delay)
                return payload
            except (subprocess.CalledProcessError, UnicodeDecodeError, json.JSONDecodeError, RuntimeError) as exc:
                if isinstance(exc, subprocess.CalledProcessError):
                    detail = exc.stderr.strip() or f"curl/ssh 退出码 {exc.returncode}"
                else:
                    detail = str(exc)
                last_error = f"尝试 {attempt}/{attempts}，节点 {ip or (self.ssh_host or '系统 DNS')}：{detail}"
                if attempt < attempts:
                    time.sleep(10 * attempt)

        raise RuntimeError(f"BWiki API 请求失败：{last_error}")

def common_params() -> dict[str, Any]:
    return {
        "format": "json",
        "formatversion": 2,
        "maxlag": 5,
    }


def fetch_siteinfo(client: BWikiClient) -> dict[str, Any]:
    params = common_params()
    params.update(
        {
            "action": "query",
            "meta": "siteinfo",
            "siprop": "general|statistics|namespaces",
        }
    )
    return client.api(params)["query"]


def fetch_pages(
    client: BWikiClient,
    batch_size: int,
    max_pages: int | None,
    titles_file: Path | None = None,
) -> list[dict[str, Any]]:
    if titles_file is not None:
        if max_pages:
            raise RuntimeError("--titles-file 不能与 --max-pages 同时使用")
        titles = [line.strip() for line in titles_file.read_text(encoding="utf-8").splitlines() if line.strip() and not line.lstrip().startswith("#")]
        if not titles:
            raise RuntimeError(f"标题清单为空：{titles_file}")
        pages_by_id: dict[int, dict[str, Any]] = {}
        for start in range(0, len(titles), 20):
            params = common_params()
            params.update({
                "action": "query",
                "titles": "|".join(titles[start:start + 20]),
                "prop": "info|categories|revisions",
                "inprop": "url",
                "cllimit": "max",
                "rvprop": "ids|timestamp|content",
                "rvslots": "main",
            })
            payload = client.api(params)
            for page in payload.get("query", {}).get("pages", []):
                page_id = page.get("pageid")
                if not isinstance(page_id, int):
                    raise RuntimeError(f"标题不存在或不是正文页：{page.get('title', '未知')}")
                pages_by_id[page_id] = page
            print(f"已读取 {min(start + 20, len(titles))}/{len(titles)} 篇指定页面", flush=True)
        pages = sorted(pages_by_id.values(), key=lambda item: item["title"])
        for page in pages:
            source_revision(page)
        return pages

    params = common_params()
    params.update({
        "action": "query",
        "generator": "allpages",
        "gapnamespace": 0,
        "gapfilterredir": "nonredirects",
        "gaplimit": max(1, min(batch_size, 20)),
        "prop": "info|categories|revisions",
        "inprop": "url",
        "cllimit": "max",
        "rvprop": "ids|timestamp|content",
        "rvslots": "main",
    })

    pages_by_id: dict[int, dict[str, Any]] = {}
    continuation: dict[str, Any] = {}
    batch = 0

    while True:
        payload = client.api({**params, **continuation})
        batch += 1
        for page in payload.get("query", {}).get("pages", []):
            page_id = page["pageid"]
            existing = pages_by_id.setdefault(page_id, {})
            existing.update(page)
            if page.get("categories"):
                existing["categories"] = page["categories"]

        print(f"已读取 {len(pages_by_id)} 篇正文（批次 {batch}）", flush=True)
        if max_pages and len(pages_by_id) >= max_pages:
            break
        continuation = payload.get("continue", {})
        if not continuation:
            break

    pages = sorted(pages_by_id.values(), key=lambda item: item["title"])
    pages = pages[:max_pages] if max_pages else pages
    for page in pages:
        source_revision(page)
    return pages

def fetch_redirects(client: BWikiClient) -> list[dict[str, Any]]:
    params = common_params()
    params.update(
        {
            "action": "query",
            "generator": "allpages",
            "gapnamespace": 0,
            "gapfilterredir": "redirects",
            "gaplimit": "max",
            "prop": "revisions",
            "rvprop": "ids|timestamp|content",
            "rvslots": "main",
        }
    )
    redirects: list[dict[str, Any]] = []
    continuation: dict[str, Any] = {}
    while True:
        payload = client.api({**params, **continuation})
        for page in payload.get("query", {}).get("pages", []):
            revision, content = source_revision(page)
            match = re.search(r"#(?:REDIRECT|重定向)\s*\[\[([^\]#]+)(?:#([^\]]+))?\]\]", content, re.IGNORECASE)
            redirects.append(
                {
                    "page_id": page.get("pageid"),
                    "title": page.get("title"),
                    "to": match.group(1).strip() if match else "",
                    "tofragment": match.group(2).strip() if match and match.group(2) else "",
                    "revision_id": revision.get("revid"),
                }
            )
        continuation = payload.get("continue", {})
        if not continuation:
            break
    return sorted(redirects, key=lambda item: item.get("title", ""))


def category_names(page: dict[str, Any]) -> list[str]:
    return [item["title"].removeprefix("分类:") for item in page.get("categories", [])]


def choose_category(title: str, categories: list[str]) -> str:
    source_categories = set(categories)
    haystack = " ".join([title, *categories])
    if source_categories & {"角色", "角色语音", "角色故事", "角色剧情", "语音", "配音演员"} or re.search(r"(?:/语音|语音)$", title):
        return "角色"
    if source_categories & {"武器", "光锥", "命途", "装备", "圣遗物", "遗器"}:
        return "武器装备"
    if source_categories & {"时装", "衣装", "角色衣装", "服装"}:
        return "时装外观"
    if source_categories & {"道具", "材料", "消耗品", "食物", "奇物"}:
        return "道具材料"
    if source_categories & {"地图", "地区", "地点", "区域"}:
        return "地图地点"
    if source_categories & {"玩法", "机制", "系统", "战斗"}:
        return "玩法系统"
    if source_categories & {"主线", "世界任务", "传说任务", "同行任务", "剧情", "世界观", "任务"}:
        return "剧情世界观"
    if source_categories & {"公告", "活动", "版本更新", "常驻活动"}:
        return "公告活动"
    if source_categories & {"攻略", "角色攻略", "角色考据", "配队"}:
        return "攻略资料"
    if source_categories & {"媒体", "官方视频", "同人", "赛事"}:
        return "媒体社区"
    for category in CATEGORY_ORDER[1:-1]:
        if CATEGORY_PATTERNS.get(category, re.compile(r"(?!)")).search(haystack):
            return category
    return "其他"

def retrieval_metadata(title: str, categories: list[str], knowledge_category: str) -> dict[str, Any]:
    source_categories = set(categories)
    default_categories = source_categories & DEFAULT_SOURCE_CATEGORIES
    if default_categories:
        matched = sorted(default_categories)[0]
        tier = "default"
        basis = f"source_category:{matched}"
    elif title in DEFAULT_TITLE_ALLOWLIST:
        tier = "default"
        basis = f"title_allowlist:{title}"
    elif source_categories & ARCHIVE_SOURCE_CATEGORIES:
        matched = sorted(source_categories & ARCHIVE_SOURCE_CATEGORIES)[0]
        tier = "archive"
        basis = f"source_category:{matched}"
    elif knowledge_category in REFERENCE_KNOWLEDGE_CATEGORIES:
        tier = "reference"
        basis = f"knowledge_category:{knowledge_category}"
    else:
        tier = "archive"
        basis = f"knowledge_category:{knowledge_category}"

    content_kind = next(
        (CONTENT_KIND_BY_SOURCE_CATEGORY[name] for name in CONTENT_KIND_BY_SOURCE_CATEGORY if name in source_categories),
        knowledge_category,
    )
    return {
        "retrieval_tier": tier,
        "default_search": tier == "default",
        "content_kind": content_kind,
        "classification_basis": basis,
    }


def safe_filename(title: str, page_id: int) -> str:
    name = title.translate(str.maketrans({"/": "／", "\\": "＼", "\n": " ", "\r": " "})).strip(" .")
    name = re.sub(r"\s+", " ", name)
    if len(name) > 120:
        name = name[:117] + "..."
    return f"{page_id}-{name or '未命名'}.md"


def source_url(title: str) -> str:
    encoded = urllib.parse.quote(title.replace(" ", "_"), safe="")
    return f"{SITE_URL}/{encoded}"


def raw_wikitext(page: dict[str, Any]) -> str:
    return source_revision(page)[1]


def source_revision(page: dict[str, Any]) -> tuple[dict[str, Any], str]:
    title = str(page.get("title") or f"page_id={page.get('pageid', '未知')}")
    revisions = page.get("revisions")
    if not isinstance(revisions, list) or not revisions or not isinstance(revisions[0], dict):
        raise RuntimeError(f"页面缺少当前修订：{title}")
    revision = revisions[0]
    revision_id = revision.get("revid")
    if not isinstance(revision_id, int) or isinstance(revision_id, bool):
        raise RuntimeError(f"页面缺少有效 revision_id：{title}")
    slots = revision.get("slots")
    main_slot = slots.get("main") if isinstance(slots, dict) else None
    if not isinstance(main_slot, dict):
        raise RuntimeError(f"页面修订缺少 Wikitext 正文：{title}")
    content = main_slot.get("content", main_slot.get("*"))
    if not isinstance(content, str):
        raise RuntimeError(f"页面修订缺少 Wikitext 正文：{title}")
    return revision, content


class RenderedHTMLParser(HTMLParser):
    """将 MediaWiki 已渲染 HTML 提取成适合全文检索的文本。"""

    BLOCK_TAGS = {
        "article",
        "blockquote",
        "dd",
        "div",
        "dl",
        "dt",
        "figcaption",
        "figure",
        "footer",
        "header",
        "main",
        "p",
        "section",
    }
    VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
    SKIP_TAGS = {"audio", "canvas", "noscript", "script", "style", "svg", "video"}
    SKIP_CLASS_PARTS = {
        "breadcrumb",
        "catlinks",
        "klbq-navigation",
        "klbq-skin-group",
        "mw-collapsible-toggle",
        "mw-editsection",
        "mw-empty-elt",
        "navbox",
        "noprint",
        "reference",
        "resp-tabs-list",
        "toc",
    }
    SKIP_IDS = {"toc", "mw-navigation", "siteSub", "contentSub"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip_depth = 0
        self.table_depth = 0
        self.current_row: list[tuple[str, str]] | None = None
        self.current_cell: list[str] | None = None
        self.current_cell_tag = "td"
        self.option_label_depth = 0
        self.toggle_capture_depth = 0
        self.current_toggle_value: list[str] | None = None
        self.last_toggle_value = ""

    def _target(self) -> list[str]:
        if self.current_toggle_value is not None:
            return self.current_toggle_value
        return self.current_cell if self.current_cell is not None else self.parts

    def _write(self, value: str) -> None:
        self._target().append(value)

    def _newline(self) -> None:
        self._write("\n")

    @staticmethod
    def _attrs(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
        return {key: value or "" for key, value in attrs}

    def _should_skip(self, tag: str, attrs: dict[str, str]) -> bool:
        if tag in self.SKIP_TAGS:
            return True
        classes = set(attrs.get("class", "").split())
        if "textToggleDisplayButtonLabelText" in classes and "off" in classes:
            return True
        if "close" in classes:
            return True
        if any(part in class_name.lower() for class_name in classes for part in self.SKIP_CLASS_PARTS):
            return True
        return attrs.get("id", "") in self.SKIP_IDS

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if self.skip_depth:
            if tag not in self.VOID_TAGS:
                self.skip_depth += 1
            return

        attrs = self._attrs(attrs_list)
        if self._should_skip(tag, attrs):
            if tag not in self.VOID_TAGS:
                self.skip_depth = 1
            return
        if self.toggle_capture_depth:
            if tag == "br":
                self._newline()
            elif tag not in self.VOID_TAGS:
                self.toggle_capture_depth += 1
            return

        classes = set(attrs.get("class", "").split())
        if tag == "span" and "textToggleDisplay" in classes:
            self.current_toggle_value = []
            self.toggle_capture_depth = 1
            return

        if tag == "table":
            self.table_depth += 1
            self._newline()
        elif tag == "tr" and self.table_depth == 1:
            self.current_row = []
            self.last_toggle_value = ""
        elif tag in {"td", "th"} and self.table_depth == 1:
            self.current_cell = []
            self.current_cell_tag = tag
            self.last_toggle_value = ""
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.last_toggle_value = ""
            self._newline()
            self._write(f"{'#' * int(tag[1])} ")
        elif tag == "span" and "textToggleDisplayButtonLabelText" in attrs.get("class", "").split():
            self._write("选项：")
            self.option_label_depth += 1
        elif tag == "span" and "label" in attrs.get("class", "").split():
            target = self._target()
            if target and target[-1] and not target[-1].endswith(("\n", " ", "：", "、")):
                self._write("、")
        elif tag == "li":
            self.last_toggle_value = ""
            self._newline()
            self._write("- ")
        elif tag == "br":
            self._newline()
        elif tag == "hr":
            self._write("\n\n")
        elif tag in self.BLOCK_TAGS:
            self.last_toggle_value = ""
            self._newline()

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        previous_skip_depth = self.skip_depth
        self.handle_starttag(tag, attrs)
        if self.skip_depth > previous_skip_depth:
            self.skip_depth -= 1

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self.skip_depth:
            self.skip_depth -= 1
            return
        if self.toggle_capture_depth:
            self.toggle_capture_depth -= 1
            if not self.toggle_capture_depth:
                value = clean_text_fragment("".join(self.current_toggle_value or []))
                self.current_toggle_value = None
                self._emit_toggle_value(value)
            return

        if tag in {"td", "th"} and self.table_depth == 1 and self.current_cell is not None:
            value = clean_text_fragment("".join(self.current_cell))
            if self.current_row is not None and value:
                self.current_row.append((self.current_cell_tag, value))
            self.current_cell = None
        elif tag == "tr" and self.table_depth == 1:
            self._emit_table_row()
            self.current_row = None
        elif tag == "table" and self.table_depth:
            if self.table_depth == 1 and self.current_row:
                self._emit_table_row()
                self.current_row = None
            self.table_depth -= 1
            self._newline()
        elif tag == "span" and self.option_label_depth:
            self._write(" / ")
            self.option_label_depth -= 1
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6", "li"} or tag in self.BLOCK_TAGS:
            self._newline()
            self.last_toggle_value = ""

    def _emit_table_row(self) -> None:
        if not self.current_row:
            return
        cells = [
            (tag, value)
            for tag, value in self.current_row
            if value and not MEDIA_REFERENCE_CELL_PATTERN.fullmatch(value)
        ]
        if not cells:
            return
        if len(cells) == 2 and cells[0][0] == "th" and "\n" not in cells[0][1]:
            line = f"{cells[0][1]}：{cells[1][1]}"
        else:
            line = " | ".join(value for _, value in cells)
        if not self.parts or not self.parts[-1].endswith("\n"):
            self.parts.append("\n")
        self.parts.extend([line, "\n"])

    def _emit_toggle_value(self, value: str) -> None:
        if not value or value == self.last_toggle_value:
            return
        target = self._target()
        if self.last_toggle_value:
            target.append(" / ")
        target.append(value)
        self.last_toggle_value = value

    def handle_data(self, data: str) -> None:
        if not self.skip_depth and not (self.table_depth and self.current_cell is None and not data.strip()):
            if self.option_label_depth:
                data = KNOWN_OPTION_TEXT_REPAIRS.get(data, data)
            self._write(data)

    def markdown(self) -> str:
        return normalize_rendered_text("".join(self.parts))


def clean_text_fragment(value: str) -> str:
    value = html.unescape(value).replace("\xa0", " ").replace("\u200b", "").replace("\ufeff", "")
    lines = [re.sub(r"\s+", " ", line).strip() for line in value.splitlines()]
    return " ".join(line for line in lines if line)


def normalize_rendered_text(value: str) -> str:
    value = html.unescape(value).replace("\xa0", " ").replace("\u200b", "").replace("\ufeff", "")
    # 部分 BWiki 页面把未展开的参数占位符直接输出到 HTML；它们不是可检索正文。
    value = re.sub(r"\{\{\{[^{}\n]*\}\}\}|\{\{[^{}\n]*\}\}", "", value)
    value = value.replace("}}", "")
    ignored_lines = {"-", "[编辑]", "编辑", "目录", "展开", "折叠", "相关文件", "}}"}
    heading_line = re.compile(r"^#{1,6} ")
    cleaned: list[str] = []
    previous = ""
    for source_line in value.splitlines():
        line = re.sub(r"[ \t\r\f\v]+", " ", source_line).strip()
        line = re.sub(r"^([#]{1,6})\s+\1\s+", r"\1 ", line)
        broken_dialogue = re.fullmatch(r"\{\{卡丘通讯/对话\|(?:对话\|[^|]+|引航者)\|(.+)", line)
        if broken_dialogue:
            line = broken_dialogue.group(1)
        if "选项：" in line:
            line = line.rstrip(" /")
        if line in ignored_lines or MEDIA_REFERENCE_CELL_PATTERN.fullmatch(line):
            continue
        if re.fullmatch(r"MediaWiki:.+\.(?:css|js)", line, re.IGNORECASE):
            continue
        if not line:
            if cleaned and cleaned[-1]:
                cleaned.append("")
            previous = ""
            continue
        if line == previous:
            continue
        cleaned.append(line)
        previous = line

    while cleaned and not cleaned[-1]:
        cleaned.pop()
    without_empty_headings: list[str] = []
    for index, line in enumerate(cleaned):
        if heading_line.match(line):
            next_line = next((item for item in cleaned[index + 1 :] if item), "")
            if not next_line or heading_line.match(next_line):
                continue
        without_empty_headings.append(line)
    text = "\n".join(without_empty_headings).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return EMPTY_SKILL_MEDIA_TABS_PATTERN.sub("", text)


def rendered_html_to_markdown(rendered_html: str) -> str:
    parser = RenderedHTMLParser()
    parser.feed(rendered_html)
    parser.close()
    return parser.markdown()


def validate_rendered_body(title: str, body: str) -> None:
    if len(re.sub(r"\s+", "", body)) < 20:
        raise RuntimeError(f"默认检索页没有足够的已渲染正文：{title}")
    for description, pattern in FORBIDDEN_MARKDOWN_PATTERNS.items():
        if pattern.search(body):
            raise RuntimeError(f"默认检索页仍残留{description}：{title}")


def fetch_rendered_bodies(client: BWikiClient, pages: list[dict[str, Any]]) -> dict[int, str]:
    selected: list[dict[str, Any]] = []
    for page in pages:
        categories = category_names(page)
        category = choose_category(page["title"], categories)
        if retrieval_metadata(page["title"], categories, category)["default_search"]:
            selected.append(page)

    bodies: dict[int, str] = {}
    conversion_errors: list[str] = []
    for index, page in enumerate(selected, start=1):
        revision, _ = source_revision(page)
        params = common_params()
        params.update(
            {
                "action": "parse",
                "oldid": revision["revid"],
                "prop": "text|revid",
                "disableeditsection": 1,
                "disablelimitreport": 1,
                "redirects": 1,
            }
        )
        payload = client.api(params)
        parsed = payload.get("parse", {})
        if parsed.get("revid") != revision["revid"]:
            raise RuntimeError(
                f"渲染修订不一致：{page['title']}，请求 {revision['revid']}，返回 {parsed.get('revid')}"
            )
        rendered_html = parsed.get("text", "")
        body = rendered_html_to_markdown(rendered_html)
        try:
            validate_rendered_body(page["title"], body)
        except RuntimeError as exc:
            conversion_errors.append(str(exc))
            print(f"渲染质量检查失败 {index}/{len(selected)}：{page['title']}", file=sys.stderr, flush=True)
            continue
        bodies[page["pageid"]] = body
        print(f"已渲染 {index}/{len(selected)} 篇默认检索正文：{page['title']}", flush=True)
    if conversion_errors:
        details = "\n- ".join(conversion_errors)
        raise RuntimeError(f"{len(conversion_errors)} 篇默认检索页未通过渲染质量检查：\n- {details}")
    return bodies


def yaml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def page_markdown(
    page: dict[str, Any],
    category: str,
    body: str,
    retrieval: dict[str, Any],
    raw_path: str,
) -> tuple[str, dict[str, Any]]:
    title = page["title"]
    categories = category_names(page)
    revision, source_content = source_revision(page)
    url = page.get("fullurl") or source_url(title)

    frontmatter = [
        "---",
        f"title: {yaml_string(title)}",
        f"page_id: {page['pageid']}",
        f"source: {yaml_string(url)}",
        f"revision_id: {revision.get('revid', 'null')}",
        f"updated_at: {yaml_string(revision.get('timestamp', ''))}",
        f"knowledge_category: {yaml_string(category)}",
        f"source_categories: {json.dumps(categories, ensure_ascii=False)}",
        f"content_kind: {yaml_string(retrieval['content_kind'])}",
        f"retrieval_tier: {yaml_string(retrieval['retrieval_tier'])}",
        f"raw_path: {yaml_string(raw_path)}",
        "---",
        "",
        f"# {title}",
        "",
        f"> 来源：[{SITE_LABEL}]({url})",
        "",
        "## 可检索正文",
        "",
        body,
        "",
    ]
    content = "\n".join(frontmatter)
    record = {
        "page_id": page["pageid"],
        "title": title,
        "source": url,
        "revision_id": revision.get("revid"),
        "updated_at": revision.get("timestamp"),
        "knowledge_category": category,
        "source_categories": categories,
        **retrieval,
        "conversion_status": "rendered",
        "searchable_character_count": len(body),
        "source_character_count": len(source_content),
        "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        "raw_path": raw_path,
        "raw_sha256": hashlib.sha256(source_content.encode("utf-8")).hexdigest(),
    }
    return content, record


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    temporary.replace(path)


def clear_generated_tree(root: Path) -> None:
    if not root.exists():
        return
    for path in sorted(root.rglob("*"), reverse=True):
        if path.is_file():
            path.unlink()
    for path in sorted(root.rglob("*"), reverse=True):
        if path.is_dir():
            path.rmdir()


def escape_table(value: Any) -> str:
    return str(value or "").replace("|", "\\|").replace("\n", " ")


def write_knowledge_base(
    output: Path,
    pages: list[dict[str, Any]],
    rendered_bodies: dict[int, str],
    redirects: list[dict[str, Any]],
    siteinfo: dict[str, Any],
    fetched_at: str,
    request_count: int,
) -> None:
    pages_dir = output / "pages"
    raw_dir = output / "raw"
    clear_generated_tree(pages_dir)
    clear_generated_tree(raw_dir)

    grouped: dict[str, list[dict[str, Any]]] = {name: [] for name in CATEGORY_ORDER}
    manifest_pages: list[dict[str, Any]] = []

    for page in pages:
        categories = category_names(page)
        category = choose_category(page["title"], categories)
        retrieval = retrieval_metadata(page["title"], categories, category)
        filename = safe_filename(page["title"], page["pageid"])
        raw_path = (Path("raw") / category / filename).with_suffix(".wiki")
        revision, source_content = source_revision(page)
        atomic_write(output / raw_path, source_content)

        record: dict[str, Any] = {
            "page_id": page["pageid"],
            "title": page["title"],
            "source": page.get("fullurl") or source_url(page["title"]),
            "revision_id": revision.get("revid"),
            "updated_at": revision.get("timestamp"),
            "knowledge_category": category,
            "source_categories": categories,
            **retrieval,
            "conversion_status": "raw_only",
            "searchable_character_count": 0,
            "source_character_count": len(source_content),
            "path": None,
            "sha256": None,
            "raw_path": raw_path.as_posix(),
            "raw_sha256": hashlib.sha256(source_content.encode("utf-8")).hexdigest(),
        }
        if retrieval["default_search"]:
            body = rendered_bodies.get(page["pageid"])
            if body is None:
                raise RuntimeError(f"缺少默认检索页的渲染正文：{page['title']}")
            relative_path = Path("pages") / category / filename
            content, record = page_markdown(page, category, body, retrieval, raw_path.as_posix())
            atomic_write(output / relative_path, content)
            record["path"] = relative_path.as_posix()

        grouped[category].append(record)
        manifest_pages.append(record)

    tier_counts = {
        tier: sum(record["retrieval_tier"] == tier for record in manifest_pages) for tier in RETRIEVAL_TIER_ORDER
    }

    index_lines = [
        f"# {GAME_NAME} BWiki 全量来源索引",
        "",
        f"- 抓取时间：`{fetched_at}`",
        f"- 原始快照：`{len(manifest_pages)}` 篇",
        f"- 默认检索正文：`{tier_counts['default']}` 篇",
        f"- 重定向：`{len(redirects)}`",
        "- 范围：MediaWiki 主命名空间中的全部非重定向页面",
        "- 链接规则：默认检索页链接本地 Markdown，其余页面链接 BWiki 来源；每项均保留原始 Wikitext",
        "",
    ]
    for tier in RETRIEVAL_TIER_ORDER:
        index_lines.extend([f"## {RETRIEVAL_TIER_LABELS[tier]}（{tier_counts[tier]}）", ""])
        for category in CATEGORY_ORDER:
            records = [record for record in grouped[category] if record["retrieval_tier"] == tier]
            if not records:
                continue
            index_lines.extend([f"### {category}（{len(records)}）", ""])
            for record in records:
                title_link = urllib.parse.quote(record["path"], safe="/") if record["path"] else record["source"]
                raw_link = urllib.parse.quote(record["raw_path"], safe="/")
                index_lines.append(f"- [{record['title']}]({title_link}) · [原始 Wikitext]({raw_link})")
            index_lines.append("")
        index_lines.append("")
    index_content = "\n".join(index_lines).rstrip() + "\n"
    atomic_write(output / "INDEX.md", index_content)

    default_lines = [
        f"# {GAME_NAME} BWiki 默认检索索引",
        "",
        "这里收录角色主词条、角色语音、角色故事与世界观资料。",
        "武器、装备、地图和玩法资料按需从 `INDEX.md` 查询；公告、攻略和媒体资料不参与默认检索。",
        "",
        f"共 `{tier_counts['default']}` 篇。",
        "",
    ]
    for category in CATEGORY_ORDER:
        records = [record for record in grouped[category] if record["retrieval_tier"] == "default"]
        if not records:
            continue
        default_lines.extend([f"## {category}（{len(records)}）", ""])
        for record in records:
            link = urllib.parse.quote(record["path"], safe="/")
            default_lines.append(f"- [{record['title']}]({link})")
        default_lines.append("")
    default_index_content = "\n".join(default_lines)
    atomic_write(output / "DEFAULT_INDEX.md", default_index_content)

    redirect_lines = [
        f"# {GAME_NAME} BWiki 重定向表",
        "",
        "重定向页不重复保存正文，统一记录其目标页面。",
        "",
        "| 重定向页 | 目标页 | 片段 |",
        "|---|---|---|",
    ]
    for item in redirects:
        redirect_lines.append(
            f"| {escape_table(item.get('title'))} | {escape_table(item.get('to'))} | "
            f"{escape_table(item.get('tofragment'))} |"
        )
    redirect_lines.append("")
    redirects_content = "\n".join(redirect_lines)
    atomic_write(output / "REDIRECTS.md", redirects_content)

    siteinfo_content = json.dumps(siteinfo, ensure_ascii=False, indent=2) + "\n"
    atomic_write(output / "siteinfo.json", siteinfo_content)

    manifest = {
        "schema_version": 2,
        "site": SITE_URL,
        "fetched_at": fetched_at,
        "scope": {
            "namespace": 0,
            "redirects_stored_separately": True,
            "binary_assets_included": False,
            "raw_wikitext_page_count": len(manifest_pages),
            "rendered_markdown_tier": "default",
        },
        "statistics_at_fetch": siteinfo.get("statistics", {}),
        "request_count": request_count,
        "page_count": len(manifest_pages),
        "readable_page_count": tier_counts["default"],
        "redirect_count": len(redirects),
        "categories": {category: len(records) for category, records in grouped.items()},
        "retrieval_tiers": tier_counts,
        "generated_files": {
            "INDEX.md": hashlib.sha256(index_content.encode("utf-8")).hexdigest(),
            "DEFAULT_INDEX.md": hashlib.sha256(default_index_content.encode("utf-8")).hexdigest(),
            "REDIRECTS.md": hashlib.sha256(redirects_content.encode("utf-8")).hexdigest(),
            "siteinfo.json": hashlib.sha256(siteinfo_content.encode("utf-8")).hexdigest(),
        },
        "redirects": redirects,
        "pages": manifest_pages,
    }
    atomic_write(output / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")


def copy_preserved_output_entries(output: Path, staging: Path) -> None:
    if not output.exists():
        return
    if not output.is_dir():
        raise RuntimeError(f"知识库输出路径不是目录：{output}")
    for source in output.iterdir():
        if source.name in GENERATED_OUTPUT_NAMES:
            continue
        target = staging / source.name
        if source.is_symlink():
            target.symlink_to(os.readlink(source), target_is_directory=source.is_dir())
        elif source.is_dir():
            shutil.copytree(source, target, symlinks=True)
        else:
            shutil.copy2(source, target)


def write_checked_knowledge_base(
    output: Path,
    pages: list[dict[str, Any]],
    rendered_bodies: dict[int, str],
    redirects: list[dict[str, Any]],
    siteinfo: dict[str, Any],
    fetched_at: str,
    request_count: int,
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{output.name}.staging-", dir=output.parent) as temporary:
        staging = Path(temporary)
        if output.is_dir():
            shutil.copymode(output, staging)
        write_knowledge_base(staging, pages, rendered_bodies, redirects, siteinfo, fetched_at, request_count)
        copy_preserved_output_entries(output, staging)
        check_knowledge_base(staging)

        if not output.exists():
            staging.replace(output)
            return

        backup = output.with_name(f".{output.name}.backup-{os.getpid()}-{time.time_ns()}")
        output.replace(backup)
        try:
            staging.replace(output)
        except BaseException:
            backup.replace(output)
            raise
        shutil.rmtree(backup)


def validate_manifest_structure(manifest: Any) -> list[dict[str, Any]]:
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 2:
        raise RuntimeError("manifest schema_version 不是 2，请重新同步知识库")
    records = manifest.get("pages")
    page_count = manifest.get("page_count")
    if not isinstance(records, list) or not isinstance(page_count, int) or page_count != len(records):
        raise RuntimeError("manifest 的 page_count 与页面记录数不一致")
    scope = manifest.get("scope")
    if not isinstance(scope, dict) or scope.get("raw_wikitext_page_count") != page_count:
        raise RuntimeError("manifest 的原始快照范围计数不一致")
    redirects = manifest.get("redirects")
    if not isinstance(redirects, list) or manifest.get("redirect_count") != len(redirects):
        raise RuntimeError("manifest 的重定向计数不一致")
    generated_files = manifest.get("generated_files")
    if not isinstance(generated_files, dict) or set(generated_files) != HASHED_GENERATED_FILES:
        raise RuntimeError("manifest 的生成文件清单不完整")
    if any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value) for value in generated_files.values()):
        raise RuntimeError("manifest 的生成文件校验和格式错误")

    required_fields = {
        "page_id",
        "title",
        "source",
        "revision_id",
        "updated_at",
        "knowledge_category",
        "source_categories",
        "retrieval_tier",
        "default_search",
        "content_kind",
        "classification_basis",
        "conversion_status",
        "searchable_character_count",
        "source_character_count",
        "path",
        "sha256",
        "raw_path",
        "raw_sha256",
    }
    for record in records:
        if not isinstance(record, dict) or required_fields - set(record):
            raise RuntimeError("manifest 页面记录缺少必需字段")
        page_id = record["page_id"]
        revision_id = record["revision_id"]
        if (
            not isinstance(page_id, int)
            or isinstance(page_id, bool)
            or not isinstance(revision_id, int)
            or isinstance(revision_id, bool)
        ):
            raise RuntimeError(f"manifest 页面或修订编号无效：{record.get('title')}")
        string_fields = {
            "title",
            "source",
            "updated_at",
            "knowledge_category",
            "content_kind",
            "classification_basis",
            "conversion_status",
            "raw_path",
            "raw_sha256",
        }
        if any(not isinstance(record[field], str) for field in string_fields):
            raise RuntimeError(f"manifest 页面记录类型错误：{record.get('title')}")
        if record["knowledge_category"] not in CATEGORY_ORDER:
            raise RuntimeError(f"manifest 页面分类无效：{record.get('title')}")
        if record["retrieval_tier"] not in RETRIEVAL_TIER_ORDER or not isinstance(record["default_search"], bool):
            raise RuntimeError(f"manifest 页面检索层级无效：{record.get('title')}")
        if not isinstance(record["source_categories"], list) or any(
            not isinstance(value, str) for value in record["source_categories"]
        ):
            raise RuntimeError(f"manifest 来源分类格式错误：{record.get('title')}")
        if any(
            not isinstance(record[field], int) or isinstance(record[field], bool) or record[field] < 0
            for field in ("searchable_character_count", "source_character_count")
        ):
            raise RuntimeError(f"manifest 页面字符计数无效：{record.get('title')}")
        raw_path = Path(record["raw_path"])
        if raw_path.is_absolute() or ".." in raw_path.parts or raw_path.suffix != ".wiki":
            raise RuntimeError(f"manifest 原始快照路径无效：{record.get('title')}")
        if not re.fullmatch(r"[0-9a-f]{64}", record["raw_sha256"]):
            raise RuntimeError(f"manifest 原始快照校验和无效：{record.get('title')}")
        if record["default_search"]:
            path = record["path"]
            if not isinstance(path, str) or Path(path).is_absolute() or ".." in Path(path).parts or not path.endswith(".md"):
                raise RuntimeError(f"manifest 默认正文路径无效：{record.get('title')}")
            if not isinstance(record["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", record["sha256"]):
                raise RuntimeError(f"manifest 默认正文校验和无效：{record.get('title')}")
        elif record["path"] is not None or record["sha256"] is not None:
            raise RuntimeError(f"manifest 非默认页面不应登记 Markdown：{record.get('title')}")

    if len({record["page_id"] for record in records}) != len(records):
        raise RuntimeError("manifest 中存在重复 page_id")
    category_counts = {
        category: sum(record["knowledge_category"] == category for record in records) for category in CATEGORY_ORDER
    }
    if category_counts != manifest.get("categories"):
        raise RuntimeError("manifest 的知识分类计数不一致")
    tier_counts = {
        tier: sum(record["retrieval_tier"] == tier for record in records) for tier in RETRIEVAL_TIER_ORDER
    }
    if tier_counts != manifest.get("retrieval_tiers"):
        raise RuntimeError("manifest 的检索分层计数不一致")
    default_count = sum(record["default_search"] for record in records)
    if default_count != manifest.get("readable_page_count") or default_count != tier_counts["default"]:
        raise RuntimeError("manifest 的默认检索正文计数不一致")
    return records


def check_knowledge_base(output: Path) -> None:
    manifest_path = output / "manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError(f"缺少 {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    records = validate_manifest_structure(manifest)

    expected_pages = {record["path"] for record in records if record.get("path")}
    actual_pages = {
        path.relative_to(output).as_posix() for path in (output / "pages").rglob("*") if path.is_file()
    }
    expected_raw = {record["raw_path"] for record in records}
    actual_raw = {
        path.relative_to(output).as_posix() for path in (output / "raw").rglob("*") if path.is_file()
    }
    if expected_pages != actual_pages:
        missing = sorted(expected_pages - actual_pages)
        extra = sorted(actual_pages - expected_pages)
        raise RuntimeError(f"可检索正文不完整，缺少 {missing[:5]}，多出 {extra[:5]}")
    if expected_raw != actual_raw:
        missing = sorted(expected_raw - actual_raw)
        extra = sorted(actual_raw - expected_raw)
        raise RuntimeError(f"原始快照不完整，缺少 {missing[:5]}，多出 {extra[:5]}")

    if len(expected_pages) != manifest.get("readable_page_count"):
        raise RuntimeError("manifest 的默认检索正文计数不一致")

    for record in records:
        raw_path = output / record["raw_path"]
        raw_content = raw_path.read_text(encoding="utf-8")
        raw_digest = hashlib.sha256(raw_content.encode("utf-8")).hexdigest()
        if raw_digest != record.get("raw_sha256") or len(raw_content) != record.get("source_character_count"):
            raise RuntimeError(f"原始快照校验失败：{raw_path}")

        if not record.get("default_search"):
            if record.get("path") is not None or record.get("conversion_status") != "raw_only":
                raise RuntimeError(f"非默认检索页不应生成 Markdown：{record.get('title')}")
            continue
        if record.get("retrieval_tier") != "default" or record.get("conversion_status") != "rendered":
            raise RuntimeError(f"默认检索页的转换状态错误：{record.get('title')}")

        path = output / record["path"]
        content = path.read_text(encoding="utf-8")
        frontmatter, separator, _ = content.removeprefix("---\n").partition("\n---\n")
        expected_metadata = {
            f"title: {yaml_string(record['title'])}",
            f"page_id: {record['page_id']}",
            f"source: {yaml_string(record['source'])}",
            f"revision_id: {record['revision_id']}",
            f"updated_at: {yaml_string(record['updated_at'])}",
            f"knowledge_category: {yaml_string(record['knowledge_category'])}",
            f"source_categories: {json.dumps(record['source_categories'], ensure_ascii=False)}",
            f"content_kind: {yaml_string(record['content_kind'])}",
            f"retrieval_tier: {yaml_string(record['retrieval_tier'])}",
            f"raw_path: {yaml_string(record['raw_path'])}",
        }
        if not separator or not expected_metadata.issubset(set(frontmatter.splitlines())) or "## 可检索正文\n\n" not in content:
            raise RuntimeError(f"页面元数据不完整：{path}")
        if "## BWiki 源内容" in content:
            raise RuntimeError(f"Markdown 不应内嵌原始 Wikitext：{path}")
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        if digest != record.get("sha256"):
            raise RuntimeError(f"页面校验和不一致：{path}")
        body = content.split("## 可检索正文\n\n", 1)[1].strip()
        if len(body) != record.get("searchable_character_count"):
            raise RuntimeError(f"正文字符数不一致：{path}")
        validate_rendered_body(record["title"], body)

    for relative_path, expected_digest in manifest["generated_files"].items():
        generated_path = output / relative_path
        if not generated_path.is_file():
            raise RuntimeError(f"缺少生成文件：{generated_path}")
        digest = hashlib.sha256(generated_path.read_bytes()).hexdigest()
        if digest != expected_digest:
            raise RuntimeError(f"生成文件校验和不一致：{generated_path}")

    print(
        f"知识库检查通过：{len(records)} 篇原始快照，{len(expected_pages)} 篇默认检索正文，"
        f"{manifest.get('redirect_count', 0)} 条重定向。"
    )


def main() -> int:
    args = parse_args()
    output = args.output.resolve()
    if args.check:
        check_knowledge_base(output)
        return 0
    if args.max_pages and output == DEFAULT_OUTPUT.resolve():
        raise RuntimeError("--max-pages 必须配合非默认 --output，避免覆盖完整知识库")
    if args.titles_file and not args.titles_file.is_file():
        raise RuntimeError(f"标题清单不存在：{args.titles_file}")

    ips = [] if args.ssh_host else discover_cdn_ips(args.resolve_ip)
    if args.ssh_host:
        print(f"通过 SSH 主机转发 BWiki 请求：{args.ssh_host}", flush=True)
    elif not ips:
        print("警告：没有发现 CDN IP，将使用系统 DNS。", file=sys.stderr)
    else:
        print(f"发现 {len(ips)} 个候选 CDN 节点。", flush=True)

    client = BWikiClient(ips, args.delay, args.ssh_host)
    fetched_at = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    siteinfo = fetch_siteinfo(client)
    pages = fetch_pages(client, args.batch_size, args.max_pages, args.titles_file)
    redirects = [] if args.max_pages or args.titles_file else fetch_redirects(client)
    previous_manifest = output / "manifest.json"
    if not args.max_pages and previous_manifest.is_file():
        previous_count = json.loads(previous_manifest.read_text(encoding="utf-8")).get("page_count", 0)
        if previous_count and len(pages) < previous_count * 0.9:
            raise RuntimeError(f"本次只抓到 {len(pages)} 页，明显少于上次的 {previous_count} 页，拒绝覆盖")
    rendered_bodies = fetch_rendered_bodies(client, pages)
    write_checked_knowledge_base(output, pages, rendered_bodies, redirects, siteinfo, fetched_at, client.request_count)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
