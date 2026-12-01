"""模型注册表（Factory + Singleton）。

用法：
    from backend.ml.registry import model_registry

    model_registry.get("bert")        # 懒加载并返回 Predictor
    model_registry.get("ensemble")
    model_registry.names()            # ["bert", "textcnn", ...]

新模型接入方式：在 `_default_factories` 中登记工厂函数即可。
"""

import os
import threading
from typing import Callable, Dict, List, Optional

from backend.ml.base import Predictor


def _load_default_predictors() -> Dict[str, Callable[[], Predictor]]:
    """延迟导入各 Predictor 工厂，避免启动时无条件加载重模型。"""
    # 循环导入保护：各 predictor 模块 import base/registry 时不受影响
    from backend.ml.baseline_predictor import BaselinePredictor
    from backend.ml.bert_predictor import BertPredictor
    from backend.ml.ensemble import EnsemblePredictor
    from backend.ml.textcnn_predictor import TextCNNPredictor

    return {
        "bert": lambda: BertPredictor(),
        "textcnn": lambda: TextCNNPredictor(),
        "baseline": lambda: BaselinePredictor(),
        "ensemble": lambda: EnsemblePredictor(),
    }


class ModelRegistry:
    """模型注册表：按名称创建并缓存 Predictor 实例（单例复用）。"""

    def __init__(self):
        self._factories: Dict[str, Callable[[], Predictor]] = {}
        self._instances: Dict[str, Predictor] = {}
        self._lock = threading.RLock()
        self._defaults_loaded = False

    # ------------------------------------------------ factory registration
    def register(self, name: str, factory: Callable[[], Predictor]) -> None:
        """注册模型工厂（Strategy 注册点）。"""
        with self._lock:
            self._factories[name] = factory
            self._instances.pop(name, None)

    def _ensure_defaults(self) -> None:
        if self._defaults_loaded:
            return
        with self._lock:
            if self._defaults_loaded:
                return
            for name, factory in _load_default_predictors().items():
                self._factories.setdefault(name, factory)
            self._defaults_loaded = True

    # ---------------------------------------------------------------- usage
    def names(self) -> List[str]:
        self._ensure_defaults()
        return sorted(self._factories.keys())

    def default_name(self) -> str:
        """默认线上模型：PREDICT_DEFAULT_MODEL > is_online 标记 > ensemble。"""
        self._ensure_defaults()
        env_name = os.getenv("PREDICT_DEFAULT_MODEL", "").strip().lower()
        if env_name and env_name in self._factories:
            return env_name
        try:
            from backend.repositories.model_repository import model_repository

            online = model_repository.get_online_model_name()
            if online and online in self._factories:
                return online
        except Exception:
            pass
        return "ensemble" if "ensemble" in self._factories else "bert"

    def get(self, name: Optional[str] = None) -> Predictor:
        """获取（必要时懒加载）指定名称的 Predictor。

        name 为空时返回默认线上模型。
        """
        self._ensure_defaults()
        if not name:
            name = self.default_name()
        name = name.strip().lower()

        with self._lock:
            if name not in self._factories:
                raise KeyError(
                    f"未注册的模型: {name}，可选: {', '.join(sorted(self._factories))}"
                )
            if name not in self._instances:
                predictor = self._factories[name]()
                predictor.load()
                self._instances[name] = predictor
            return self._instances[name]

    def is_loaded(self, name: str) -> bool:
        with self._lock:
            return name.strip().lower() in self._instances

    def unload(self, name: str) -> None:
        """释放某模型实例（重训练切换前调用）。"""
        with self._lock:
            self._instances.pop(name.strip().lower(), None)


# 全局单例（Singleton）
model_registry = ModelRegistry()
