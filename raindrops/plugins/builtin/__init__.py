from .anti_ai import AntiAIPlugin
from .autonomy import AutonomyPlugin
from .claude_bridge import ClaudeBridgePlugin
from .douyin import DouyinPlugin
from .memory import MemoryPlugin
from .memewiki import MemeWikiPlugin
from .proactive import ProactivePlugin
from .role import RolePlugin
from .study import StudyPlugin
from .voice import VoicePlugin
from .web import NetworkPlugin


def builtin_plugins():
    return [
        MemoryPlugin(),
        VoicePlugin(),
        NetworkPlugin(),
        RolePlugin(),
        AntiAIPlugin(),
        ProactivePlugin(),
        AutonomyPlugin(),
        StudyPlugin(),
        DouyinPlugin(),
        MemeWikiPlugin(),
        ClaudeBridgePlugin(),
    ]
