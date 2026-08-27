from __future__ import annotations

import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "sync_bwiki.py"
SPEC = importlib.util.spec_from_file_location("sync_bwiki", SCRIPT_PATH)
assert SPEC and SPEC.loader
sync_bwiki = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync_bwiki)


class ClientTests(unittest.TestCase):
    @mock.patch.object(sync_bwiki.time, "sleep")
    @mock.patch.object(sync_bwiki.subprocess, "run")
    def test_retries_truncated_response(self, run: mock.Mock, sleep: mock.Mock) -> None:
        run.side_effect = [
            UnicodeDecodeError("utf-8", b"\xe4", 0, 1, "unexpected end of data"),
            subprocess.CompletedProcess([], 0, stdout='{"query": {}}', stderr=""),
        ]
        result = sync_bwiki.BWikiClient([], delay=0).api({"action": "query"})
        self.assertEqual(result, {"query": {}})
        self.assertEqual(run.call_count, 2)
        sleep.assert_called_once_with(10)

    @mock.patch.object(sync_bwiki.subprocess, "run")
    def test_ssh_command_quotes_pipe_in_titles(self, run: mock.Mock) -> None:
        run.return_value = subprocess.CompletedProcess([], 0, stdout='{"query": {}}', stderr="")
        client = sync_bwiki.BWikiClient([], delay=0, ssh_host="aliyun-shanghai")
        client.api({"action": "query", "titles": "角色一|角色二"})
        command = run.call_args.args[0]
        self.assertEqual(command[0], "ssh")
        self.assertIn("角色一|角色二", command[-1])
        self.assertIn("'titles=角色一|角色二'", command[-1])


class RevisionTests(unittest.TestCase):
    def test_source_revision_rejects_missing_fields(self) -> None:
        cases = [
            {"title": "无修订", "revisions": []},
            {"title": "无编号", "revisions": [{"slots": {"main": {"*": "正文"}}}]},
            {"title": "无正文", "revisions": [{"revid": 1, "slots": {"main": {}}}]},
        ]
        for page in cases:
            with self.subTest(page=page["title"]), self.assertRaisesRegex(RuntimeError, page["title"]):
                sync_bwiki.raw_wikitext(page)

    def test_rendering_is_locked_to_fetched_revision(self) -> None:
        page = {
            "pageid": 1,
            "title": "测试角色",
            "categories": [{"title": "分类:角色"}],
            "revisions": [{"revid": 42, "slots": {"main": {"*": "原始正文"}}}],
        }
        class Client:
            def __init__(self) -> None:
                self.requests: list[dict[str, object]] = []
            def api(self, params: dict[str, object]) -> dict[str, object]:
                self.requests.append(params)
                return {"parse": {"revid": 42, "text": "<p>这是足够长的服务端渲染正文，用于修订一致性测试。</p>"}}
        client = Client()
        result = sync_bwiki.fetch_rendered_bodies(client, [page])
        self.assertIn(1, result)
        self.assertEqual(client.requests[0]["oldid"], 42)

    def test_rendering_rejects_mismatched_revision(self) -> None:
        page = {
            "pageid": 1,
            "title": "测试角色",
            "categories": [{"title": "分类:角色"}],
            "revisions": [{"revid": 42, "slots": {"main": {"*": "原始正文"}}}],
        }
        class Client:
            def api(self, params: dict[str, object]) -> dict[str, object]:
                return {"parse": {"revid": 43, "text": "<p>另一个修订的正文足够长。</p>"}}
        with self.assertRaisesRegex(RuntimeError, "渲染修订不一致"):
            sync_bwiki.fetch_rendered_bodies(Client(), [page])


class ConversionTests(unittest.TestCase):
    def test_html_parser_keeps_text_and_removes_layout_noise(self) -> None:
        source = """
<div id="toc">目录</div><script>bad</script>
<table><tr><th>属性</th><td>冰</td></tr><tr><td>媒体文件:voice.mp3</td><td>真正的台词。</td></tr></table>
<p>后续正文。</p>
"""
        result = sync_bwiki.rendered_html_to_markdown(source)
        self.assertIn("属性：冰", result)
        self.assertIn("真正的台词。", result)
        self.assertIn("后续正文。", result)
        self.assertNotIn("voice.mp3", result)
        self.assertNotIn("目录", result)

    def test_quality_gate_rejects_unrendered_wikitext(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "MediaWiki 表格起始符"):
            sync_bwiki.validate_rendered_body("坏页面", "这是足够长的正文。\n{| class=bad")

    def test_normalize_removes_broken_server_template_placeholders(self) -> None:
        result = sync_bwiki.normalize_rendered_text("正常正文 {{{参数}}} 和 {{ |日_}}，尾部}}。")
        self.assertEqual(result, "正常正文 和 ，尾部。")


class KnowledgeBaseTests(unittest.TestCase):
    def test_generation_failure_preserves_existing_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "knowledge"
            output.mkdir()
            sentinel = output / "sentinel.txt"
            sentinel.write_text("旧快照", encoding="utf-8")
            with mock.patch.object(sync_bwiki, "write_knowledge_base", side_effect=RuntimeError("写入失败")):
                with self.assertRaisesRegex(RuntimeError, "写入失败"):
                    sync_bwiki.write_checked_knowledge_base(output, [], {}, [], {}, "2026-01-01", 0)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "旧快照")

    def test_retrieval_tiers_keep_character_pages_default(self) -> None:
        result = sync_bwiki.retrieval_metadata("测试角色", ["角色"], "角色")
        self.assertEqual(result["retrieval_tier"], "default")
        self.assertTrue(result["default_search"])

    def test_page_markdown_does_not_embed_raw_wikitext(self) -> None:
        page = {
            "pageid": 1,
            "title": "测试页",
            "fullurl": "https://example.test/page",
            "categories": [{"title": "分类:角色"}],
            "revisions": [{"revid": 2, "timestamp": "2026-01-01T00:00:00Z", "slots": {"main": {"*": "{{模板|正文}}"}}}],
        }
        retrieval = sync_bwiki.retrieval_metadata("测试页", ["角色"], "角色")
        content, _ = sync_bwiki.page_markdown(page, "角色", "正文", retrieval, "raw/角色/1-测试页.wiki")
        self.assertIn("正文", content)
        self.assertNotIn("{{模板|正文}}", content)
        self.assertNotIn("fetched_at:", content)


if __name__ == "__main__":
    unittest.main()
