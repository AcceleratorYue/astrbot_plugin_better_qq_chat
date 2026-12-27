"""Dynamic LLM tool registration controlled by plugin config switches.

Disabled tools are never added to the LLM tool list (zero schema token usage, invisible to model).
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from astrbot import logger

LOG = "[better_qq_chat]"


def build_function_tool(
    name: str,
    func_args: list[dict[str, Any]],
    desc: str,
    handler: Callable[..., Awaitable[Any]],
) -> Any:
    """Build a standard AstrBot FuncTool via the built-in llm_tools spec converter."""
    from astrbot.core.star.register.star_handler import llm_tools

    return llm_tools.spec_to_func(name, func_args, desc, handler)


def register_dynamic_tools(context: Any, tools: list[Any]) -> list[str]:
    """Register a list of FunctionTool objects; return successfully registered names."""
    if not tools:
        return []
    names: list[str] = []
    add_fn = getattr(context, "add_llm_tools", None)
    if callable(add_fn):
        try:
            add_fn(*tools)
            names = [t.name for t in tools]
            return names
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"{LOG} context.add_llm_tools 失败，尝试逐个注册: {exc}")

    # Fallback for partial mock contexts in offline tests
    mgr = getattr(context, "provider_manager", None)
    fmgr = getattr(mgr, "llm_tools", None) if mgr is not None else None
    add_func = getattr(fmgr, "add_func", None)
    if callable(add_func):
        for t in tools:
            try:
                # extract flat arg spec from json schema
                props = (t.parameters or {}).get("properties") or {}
                req = set((t.parameters or {}).get("required") or [])
                args = [{"name": k, **v, **({"optional": True} if k not in req else {})} for k, v in props.items()]
                add_func(t.name, args, t.description, t.handler)
                names.append(t.name)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"{LOG} 注册工具 {t.name} 失败: {exc}")
    return names


def unregister_dynamic_tools(context: Any, names: list[str]) -> None:
    """Remove dynamically registered tools by name."""
    if not names:
        return
    reg = getattr(context, "unregister_llm_tool", None)
    for name in names:
        try:
            if callable(reg):
                reg(name)
            else:
                mgr = getattr(context, "provider_manager", None)
                fmgr = getattr(mgr, "llm_tools", None) if mgr is not None else None
                rem = getattr(fmgr, "remove_func", None)
                if callable(rem):
                    rem(name)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"{LOG} 注销工具 {name} 异常（忽略）: {exc}")
