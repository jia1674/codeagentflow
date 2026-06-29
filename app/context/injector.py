from __future__ import annotations


class PromptInjector:
    """
    Build the full LLM prompt from four context layers.
    Fixed order: global → long → short → instant → task instruction
    """

    ORDER = ["global", "long", "short", "instant"]

    def build(
        self,
        layers: dict,
        task_instruction: str,
        disabled_layers: set[str] | None = None,
    ) -> str:
        disabled = disabled_layers or set()
        parts: list[str] = []

        if "global" not in disabled:
            global_layer = layers.get("global")
            if global_layer:
                text = self._extract_text(global_layer)
                if text.strip():
                    parts.append(f"【全局静态配置】\n{text}")

        if "long" not in disabled:
            long_layer = layers.get("long")
            if long_layer:
                text = self._extract_text(long_layer)
                if text.strip():
                    parts.append(f"【长期知识库上下文】\n{text}")

        if "short" not in disabled:
            short_layer = layers.get("short")
            if short_layer:
                text = self._extract_text(short_layer)
                if text.strip():
                    parts.append(f"【短期任务历史】\n{text}")

        if "instant" not in disabled:
            instant_layer = layers.get("instant")
            if instant_layer:
                text = self._extract_text(instant_layer)
                if text.strip():
                    parts.append(f"【当前瞬时会话】\n{text}")

        parts.append(f"【任务指令】\n{task_instruction}")

        return "\n\n".join(parts)

    def _extract_text(self, layer) -> str:
        if isinstance(layer, dict):
            text = layer.get("text", layer.get("full_text", ""))
            if text.strip():
                return text
            # Global layer: assemble from fixed_prompt + code_standards + tech_constraints
            if "fixed_prompt" in layer or "code_standards" in layer:
                parts = [
                    layer.get("fixed_prompt", ""),
                    layer.get("code_standards", ""),
                    layer.get("tech_constraints", ""),
                ]
                combined = " ".join(p for p in parts if p)
                return combined
            # Long layer: spec_text
            extra = layer.get("spec_text", "")
            if isinstance(extra, str) and extra.strip():
                return extra
            return ""
        if hasattr(layer, "text"):
            return layer.text or ""
        if hasattr(layer, "full_text"):
            return layer.full_text or ""
        return ""
