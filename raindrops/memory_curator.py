"""兼容旧导入路径：MemoryCurator 已迁入记忆插件。"""

from .plugins.builtin.memory.curator import MemoryCurator

__all__ = ["MemoryCurator"]
