from __future__ import annotations

import asyncio
import json
import sys
import time

from raindrops import users
from raindrops.agent_runner import (
    ADAPTERS,
    AgentAdapter,
    AgentConfig,
    AgentRunResult,
    detect_available_backends,
    execute_agent_task,
    normalize_agent_output,
    register_adapter,
    resolve_backend,
)
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.models import LLMResponse, LLMToolCall
from raindrops.plugins.base import PluginContext
from raindrops.plugins.builtin.claude_bridge import ClaudeBridgePlugin


async def _setup(tmp_path, *, allow_actions=False):
    settings = Settings.for_test(tmp_path)
    db = Database(settings.db_path)
    await db.connect()
    user = await users.create_user(db, "10006")
    user_id = int(user["id"])
    plugin = ClaudeBridgePlugin()
    await plugin.start(
        PluginContext(
            db=db,
            settings=settings,
            user_id=user_id,
            values={"allow_research": True, "allow_actions": allow_actions, "daily_limit": 8},
        )
    )
    return settings, db, user_id, plugin


def test_research_task_enqueues_and_context_delivers(tmp_path):
    async def scenario():
        settings, db, user_id, plugin = await _setup(tmp_path)
        try:
            result = await plugin.handle_tool(
                "ask_claude",
                {"kind": "research", "title": "了解一个话题", "goal": "查一下这个话题"},
                PluginContext(db=db, settings=settings, user_id=user_id),
            )
            assert result and result["ok"] is True
            assert result["status"] == "pending"
            task_id = int(result["task_id"])
            task = await db.get_agent_task(task_id)
            assert task is not None and task["kind"] == "research"
            claimed = await db.claim_agent_task("worker", ("research", "learn"))
            assert claimed is not None and int(claimed["id"]) == task_id
            await db.complete_agent_task(
                task_id,
                result='{"summary":"这是结果","sources":["https://example.com"]}',
            )
            blocks = await plugin.context_blocks(
                PluginContext(db=db, settings=settings, user_id=user_id)
            )
            assert blocks and "这是结果" in blocks[0]
            assert await db.unseen_agent_results(user_id) == []
        finally:
            await db.close()

    asyncio.run(scenario())


def test_action_requires_approval_and_worker_skips_it(tmp_path):
    async def scenario():
        settings, db, user_id, plugin = await _setup(tmp_path, allow_actions=True)
        try:
            result = await plugin.handle_tool(
                "ask_claude",
                {"kind": "action", "title": "改一个页面", "goal": "实现一个功能"},
                PluginContext(db=db, settings=settings, user_id=user_id),
            )
            assert result and result["ok"] is True
            assert result["status"] == "waiting_approval"
            task_id = int(result["task_id"])
            assert await db.claim_agent_task("worker") is None
            await db.approve_agent_task(task_id)
            task = await db.get_agent_task(task_id)
            assert task is not None and task["status"] == "pending"
            assert await db.claim_agent_task("worker") is None
        finally:
            await db.close()

    asyncio.run(scenario())


def test_action_disabled_returns_error(tmp_path):
    async def scenario():
        settings, db, user_id, plugin = await _setup(tmp_path)
        try:
            result = await plugin.handle_tool(
                "ask_claude",
                {"kind": "action", "title": "改一个页面", "goal": "实现一个功能"},
                PluginContext(db=db, settings=settings, user_id=user_id),
            )
            assert result and result["ok"] is False
            assert await db.list_agent_tasks(user_id) == []
        finally:
            await db.close()

    asyncio.run(scenario())


def test_normalize_agent_output_variants():
    claude_wrapped = json.dumps(
        {
            "type": "result",
            "result": json.dumps(
                {"summary": "Claude 总结", "key_points": ["要点A"], "sources": ["https://a.test"]},
                ensure_ascii=False,
            ),
        },
        ensure_ascii=False,
    )
    parsed_claude = json.loads(normalize_agent_output(claude_wrapped))
    assert parsed_claude["summary"] == "Claude 总结"
    assert parsed_claude["key_points"] == ["要点A"]

    gemini_wrapped = json.dumps(
        {
            "response": '好的，结果如下：\n```json\n{"summary":"Gemini 总结","sources":["https://g.test"]}\n```'
        },
        ensure_ascii=False,
    )
    parsed_gemini = json.loads(normalize_agent_output(gemini_wrapped))
    assert parsed_gemini["summary"] == "Gemini 总结"
    assert parsed_gemini["sources"] == ["https://g.test"]

    structured = json.dumps(
        {"structured_output": {"summary": "结构化输出", "key_points": ["k1"]}},
        ensure_ascii=False,
    )
    parsed_structured = json.loads(normalize_agent_output(structured))
    assert parsed_structured["summary"] == "结构化输出"

    plain = json.loads(normalize_agent_output("一段纯文本调研结论"))
    assert plain["summary"] == "一段纯文本调研结论"


def test_custom_cli_agent_via_stdin_and_prompt_file(tmp_path):
    stdin_script = tmp_path / "agent_stdin.py"
    stdin_script.write_text(
        "import json, os, sys\n"
        "prompt = sys.stdin.read()\n"
        "tag = os.environ.get('TEST_AGENT_TAG', '')\n"
        "assert '调研自定义 Agent' in prompt\n"
        "print(json.dumps({'summary': f'stdin:{tag}', 'key_points': ['ok']}, ensure_ascii=False))\n",
        encoding="utf-8",
    )
    file_script = tmp_path / "agent_file.py"
    file_script.write_text(
        "import json, pathlib, sys\n"
        "text = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
        "assert '文件模式任务' in text\n"
        "print(json.dumps({'summary': 'from-prompt-file', 'sources': ['https://custom.test']}, ensure_ascii=False))\n",
        encoding="utf-8",
    )

    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10007")
            user_id = int(user["id"])

            # 1) stdin 模式 + 环境变量覆盖
            task1_id = await db.add_agent_task(
                user_id,
                "research",
                "调研自定义 Agent",
                "验证 stdin 接入",
                context="无",
            )
            task1 = await db.claim_agent_task("test-worker", ("research", "learn"))
            assert task1 is not None and int(task1["id"]) == task1_id
            cfg1 = AgentConfig(
                backend="custom",
                command=f'"{sys.executable}" "{stdin_script}"',
                env_text="TEST_AGENT_TAG=custom-ok",
                timeout=30,
            )
            res1 = await execute_agent_task(db, settings, task1, cfg1)
            assert res1.ok is True
            assert res1.backend == "custom"
            saved1 = await db.get_agent_task(task1_id)
            assert saved1 is not None and saved1["status"] == "done"
            assert json.loads(saved1["result"])["summary"] == "stdin:custom-ok"
            assert json.loads(saved1["meta"])["backend"] == "custom"

            # 2) {prompt_file} 占位符模式
            task2_id = await db.add_agent_task(
                user_id,
                "learn",
                "文件模式任务",
                "验证 prompt_file 接入",
                context="无",
            )
            task2 = await db.claim_agent_task("test-worker", ("research", "learn"))
            assert task2 is not None and int(task2["id"]) == task2_id
            cfg2 = AgentConfig(
                backend="custom",
                command=f'"{sys.executable}" "{file_script}" "{{prompt_file}}"',
                timeout=30,
            )
            res2 = await execute_agent_task(db, settings, task2, cfg2)
            assert res2.ok is True
            saved2 = await db.get_agent_task(task2_id)
            assert saved2 is not None and saved2["status"] == "done"
            assert json.loads(saved2["result"])["summary"] == "from-prompt-file"
        finally:
            await db.close()

    asyncio.run(scenario())


def test_builtin_agent_and_plugin_embedded_worker(tmp_path):
    class FakeWeb:
        def __init__(self):
            self.queries: list[str] = []

        async def search(self, query: str, count: int | None = None):
            self.queries.append(query)
            return [{"title": "示例结果", "url": "https://example.org/info", "snippet": "核心事实"}]

        async def fetch(self, url: str):
            return {"url": url, "text": "页面正文"}

    class FakeLLM:
        def __init__(self):
            self.calls = 0

        async def chat(self, messages, tools=None, temperature=None, max_tokens=None):
            self.calls += 1
            if self.calls == 1 and tools:
                return LLMResponse(
                    content=None,
                    tool_calls=[
                        LLMToolCall(
                            id="call_web_1",
                            name="web_search",
                            arguments={"query": "内置 Agent 测试", "count": 3},
                        )
                    ],
                )
            return LLMResponse(
                content=json.dumps(
                    {
                        "summary": "内置联网 Agent 已完成查证",
                        "key_points": ["支持零外部 CLI", "自动托管运行"],
                        "sources": ["https://example.org/info"],
                    },
                    ensure_ascii=False,
                ),
                tool_calls=[],
            )

    class FakeRegistry:
        def __init__(self, web):
            self._web = web

        def get(self, plugin_id: str):
            if plugin_id == "web":
                return self._web
            return None

    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        plugin = ClaudeBridgePlugin()
        fake_llm = FakeLLM()
        fake_web = FakeWeb()
        fake_web.available = True
        try:
            user = await users.create_user(db, "10008")
            user_id = int(user["id"])
            await plugin.start(
                PluginContext(
                    db=db,
                    settings=settings,
                    llm=fake_llm,
                    registry=FakeRegistry(fake_web),
                    user_id=user_id,
                    values={
                        "auto_start_worker": True,
                        "agent_backend": "builtin",
                        "poll_interval": 2,
                        "allow_research": True,
                        "daily_limit": 8,
                    },
                )
            )
            status = await plugin.status_snapshot()
            assert status["worker_alive"] is True
            assert status["mode"] == "plugin"
            assert status["resolved_backend"] == "builtin"

            enqueued = await plugin.handle_tool(
                "ask_claude",
                {"kind": "research", "title": "测试内置托管", "goal": "查证内置 Agent"},
                PluginContext(db=db, settings=settings, user_id=user_id),
            )
            assert enqueued and enqueued["ok"] is True
            task_id = int(enqueued["task_id"])

            deadline = time.time() + 5.0
            task = None
            while time.time() < deadline:
                task = await db.get_agent_task(task_id)
                if task and task["status"] in {"done", "failed"}:
                    break
                await asyncio.sleep(0.05)

            assert task is not None and task["status"] == "done"
            assert fake_web.queries == ["内置 Agent 测试"]
            assert json.loads(task["result"])["summary"] == "内置联网 Agent 已完成查证"
            assert json.loads(task["meta"])["backend"] == "builtin"

            blocks = await plugin.context_blocks(
                PluginContext(db=db, settings=settings, user_id=user_id)
            )
            assert blocks and "内置联网 Agent 已完成查证" in blocks[0]

            # 热关闭自动托管
            await plugin.on_settings_changed(
                {"auto_start_worker": False, "agent_backend": "builtin", "allow_research": True}
            )
            assert plugin._task is None
        finally:
            await plugin.stop()
            await db.close()

    asyncio.run(scenario())


def test_pluggable_adapter_registration_and_probe(tmp_path):
    class DemoPluggableAdapter(AgentAdapter):
        id = "demo_agent"
        name = "Demo 可插拔 Agent"
        description = "测试动态注册任意第三方 Agent 后端"

        def probe(self, settings, config=None):
            return True, "演示后端就绪", "demo-cli"

        async def run(self, task, *, bot_name, settings, config, llm=None, web=None):
            return AgentRunResult(
                ok=True,
                backend=self.id,
                result=json.dumps({"summary": f"demo:{task['title']}"}, ensure_ascii=False),
            )

    register_adapter(DemoPluggableAdapter())

    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            cfg = AgentConfig.from_values({"agent_backend": "demo_agent"})
            assert cfg.backend == "demo_agent"
            assert resolve_backend(cfg, settings) == "demo_agent"

            detected = {item["id"]: item for item in detect_available_backends(settings, cfg)}
            assert "demo_agent" in detected
            assert detected["demo_agent"]["available"] is True
            assert detected["demo_agent"]["binary"] == "demo-cli"

            user = await users.create_user(db, "10009")
            user_id = int(user["id"])
            task_id = await db.add_agent_task(
                user_id,
                "research",
                "第三方插件 Agent",
                "验证动态注册后端",
            )
            task = await db.claim_agent_task("test-worker", ("research", "learn"))
            assert task is not None
            res = await execute_agent_task(db, settings, task, cfg)
            assert res.ok is True
            saved = await db.get_agent_task(task_id)
            assert saved is not None and saved["status"] == "done"
            assert json.loads(saved["result"])["summary"] == "demo:第三方插件 Agent"
            assert json.loads(saved["meta"])["backend"] == "demo_agent"
        finally:
            await db.close()

    try:
        asyncio.run(scenario())
    finally:
        ADAPTERS.pop("demo_agent", None)
