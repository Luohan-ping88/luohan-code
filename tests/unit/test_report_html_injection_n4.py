"""N-4 回归防护：邮件 HTML 追加章节必须落在文档闭合标签之前。

背景（2026-09-22 复检发现）：
    ``src/app/email_sender.generate_html_report()`` 返回的是**已闭合**的完整 HTML
    文档（含 ``</body></html>``）。``analyze_and_send()`` 原先在三处用
    ``html_report += "<section>…"`` 追加「科研平台摘要 / 智能体知识简报 /
    三轮佐证共识」，会把它们追加到 ``</html>`` **之后** —— 属无效 HTML，
    邮件客户端按 ``</html>`` 截断后这三个章节实际不可见。

修复：新增 ``analyze_and_send._inject_section_before_close``，把片段插到
``</body>`` 之前。本文件是该修复的回归防护，覆盖：
    1. helper 四种输入形态（含 body / 仅 html / 无闭合标签 / 空片段）；
    2. 注入后 ``</html>`` 之后无残留；
    3. 对真实归档报告做字节级回放，证明**零字符丢失**（位置修正而非内容变更）。

第 3 项依赖归档报告文件是否存在，缺失时跳过（不影响 CI）。
"""

import collections
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
ARCHIVE_REPORT = ROOT / "data" / "archive" / "reports" / "email_2026255.html"


def _load_helper():
    """优先真实模块导入（验证生产路径），失败则从源码 AST 提取（避免包副作用）。"""
    try:
        from src.app.analyze_and_send import _inject_section_before_close
        return _inject_section_before_close
    except Exception:  # 诊断/降级：真实包不可用时仍需可验证 helper 语义
        import ast
        tree = ast.parse((ROOT / "src" / "app" / "analyze_and_send.py").read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "_inject_section_before_close":
                ns = {}
                exec(compile(ast.Module(body=[node], type_ignores=[]), "<helper>", "exec"), ns)
                return ns["_inject_section_before_close"]
        raise AssertionError("源码中未找到 _inject_section_before_close")


@pytest.fixture(scope="module")
def helper():
    return _load_helper()


FRAG = "<section>PAYLOAD</section>"


class TestInjectSectionBeforeClose:
    def test_inserts_before_body_close(self, helper):
        doc = "<html><body>A</body></html>"
        assert helper(doc, FRAG) == "<html><body>A" + FRAG + "</body></html>"

    def test_inserts_before_html_close_when_no_body(self, helper):
        doc = "<html>A</html>"
        assert helper(doc, FRAG) == "<html>A" + FRAG + "</html>"

    def test_appends_when_no_closing_tag(self, helper):
        assert helper("<html>A", FRAG) == "<html>A" + FRAG

    def test_empty_fragment_returns_unchanged(self, helper):
        doc = "<html><body>A</body></html>"
        assert helper(doc, "") is doc or helper(doc, "") == doc

    def test_nothing_remains_after_html_close(self, helper):
        doc = "<html><body>A</body></html>"
        out = helper(doc, FRAG)
        assert out.split("</html>", 1)[1] == ""

    def test_second_injection_is_predictable(self, helper):
        doc = "<html><body>A</body></html>"
        out = helper(helper(doc, FRAG), FRAG)
        assert out.count("<section") == 2


@pytest.mark.skipif(not ARCHIVE_REPORT.exists(), reason="归档报告缺失（已被归档清理）")
class TestRealReportReplay:
    """字节级回放：把 </html> 之后的 section 注入回主文档，必须零字符丢失。"""

    def test_sections_move_inside_body_without_information_loss(self, helper):
        raw = ARCHIVE_REPORT.read_text(encoding="utf-8")
        marker = "</html>"
        pos = raw.rindex(marker)
        main, tail = raw[: pos + len(marker)], raw[pos + len(marker):]
        if not tail.count("<section"):
            pytest.skip("该归档报告无 <section> 残留，已是修复后产物")

        repaired = helper(main, tail)

        assert repaired.endswith(marker)
        assert repaired.split(marker, 1)[1].strip() == ""
        body_open = repaired.index("<body")
        body_close = repaired.index("</body>")
        assert repaired.count("<section", body_open, body_close) == repaired.count("<section")
        # 零信息丢失：字符多重集完全一致
        assert collections.Counter(repaired) == collections.Counter(raw)
        assert len(repaired.encode("utf-8")) == len(raw.encode("utf-8"))
        for title in ("科研平台摘要", "智能体知识简报", "三轮佐证共识"):
            assert repaired.count(title) == raw.count(title)
