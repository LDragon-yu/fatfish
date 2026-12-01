from __future__ import annotations

from raindrops.character.behavior import EVENT_LABELS
from raindrops.plugins.builtin.autonomy.plugin import (
    AUTONOMY_REASON,
    AutonomyPlugin,
)


def test_autonomy_plugin_defaults():
    plugin = AutonomyPlugin()
    schema = {field.key: field for field in plugin.settings_schema}
    assert schema["interval_minutes"].default == 30
    assert schema["seed_minutes"].default == 15
    assert schema["delay_minutes"].default == 1
    assert plugin.default_enabled is True
    assert "browse_douyin" in AUTONOMY_REASON
    assert "record_autonomy_request" in AUTONOMY_REASON
    assert EVENT_LABELS["autonomy_trigger"] == "安排自主时间"
    assert EVENT_LABELS["autonomy_request"] == "自主能力请求"
    assert EVENT_LABELS["douyin_skip"] == "刷抖音跳过"


def test_autonomy_has_blocked_request_tool():
    plugin = AutonomyPlugin()
    names = {
        item["function"]["name"]
        for item in plugin.tools()
        if item.get("type") == "function"
    }
    assert names == {"record_autonomy_request"}
