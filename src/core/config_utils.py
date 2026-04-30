"""配置加载与环境变量展开工具。"""

import os
import re
from pathlib import Path

import yaml


ENV_PATTERN = re.compile(r"\$\{([^}:]+)(?::-([^}]*))?\}")


def load_nearest_dotenv(path: str):
    """从配置文件路径向上查找最近的 .env 并加载。"""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return

    current = Path(path).resolve()
    candidates = [current.parent] + list(current.parents)
    for candidate in candidates:
        dotenv_path = candidate / '.env'
        if dotenv_path.exists():
            load_dotenv(dotenv_path, override=False)
            return


def resolve_env_placeholders(value):
    """递归展开 ${ENV_NAME} 或 ${ENV_NAME:-default}。"""
    if isinstance(value, str):
        def replace(match):
            env_name = match.group(1)
            default_value = match.group(2)
            return os.environ.get(
                env_name,
                default_value if default_value is not None else match.group(0),
            )

        return ENV_PATTERN.sub(replace, value)

    if isinstance(value, list):
        return [resolve_env_placeholders(item) for item in value]

    if isinstance(value, dict):
        return {
            key: resolve_env_placeholders(item)
            for key, item in value.items()
        }

    return value


def load_yaml_config(path: str) -> dict:
    """读取 YAML 配置并展开环境变量占位符。"""
    load_nearest_dotenv(path)
    with open(path, 'r', encoding='utf-8') as handle:
        data = yaml.safe_load(handle) or {}
    return resolve_env_placeholders(data)
