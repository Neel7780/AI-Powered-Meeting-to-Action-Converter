"""LangChain Bedrock extraction and refinement with schema validation and one repair attempt (BE-3)."""

import hashlib
import time
from dataclasses import dataclass

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from app.services.llm.bedrock import StructuredOutputError, create_structured_model
from app.services.llm.prompt import PROMPT, REFINE_PROMPT, LLMExtraction


@dataclass
class LLMCall:
    """One Bedrock invocation, logged as one llm_runs row."""

    input_tokens: int | None
    output_tokens: int | None
    latency_ms: int
    payload_hash: str
    error_code: str | None = None
    provider: str | None = None
    model_version: str | None = None


def _structured_model():
    return create_structured_model(LLMExtraction, include_raw=True)


def _payload_hash(messages: list[BaseMessage]) -> str:
    return hashlib.sha256("\n".join(str(m.content) for m in messages).encode()).hexdigest()


def _invoke_structured(messages: list[BaseMessage]) -> tuple[LLMExtraction | None, list[LLMCall]]:
    model = _structured_model()
    calls: list[LLMCall] = []

    for _ in range(2):  # first try + one repair
        started = time.monotonic()
        call = LLMCall(None, None, 0, _payload_hash(messages))
        calls.append(call)
        try:
            out = model.invoke(messages)
        except StructuredOutputError as exc:
            # The provider fallback has already run. Keep its parse failure eligible for repair.
            out = exc.result
        except Exception as exc:
            call.latency_ms = int((time.monotonic() - started) * 1000)
            call.error_code = type(exc).__name__
            return None, calls
        call.latency_ms = int((time.monotonic() - started) * 1000)

        raw: AIMessage | None = out.get("raw")
        usage = getattr(raw, "usage_metadata", None) or {}
        call.input_tokens = usage.get("input_tokens")
        call.output_tokens = usage.get("output_tokens")
        call.provider = out.get("provider")
        call.model_version = out.get("model_version")

        if out.get("parsed") is not None:
            return out["parsed"], calls

        call.error_code = "schema_mismatch"
        messages = [
            *messages,
            HumanMessage(
                content="The previous reply could not be parsed. Call the LLMExtraction tool with a valid "
                "items array. Put concrete action items first and keep each item concise."
            ),
        ]

    return None, calls


def extract(prompt_inputs: dict) -> tuple[LLMExtraction | None, list[LLMCall]]:
    """Run initial meeting extraction. Returns (result or None, list of LLMCall)."""
    messages = PROMPT.format_messages(**prompt_inputs)
    return _invoke_structured(messages)


def refine(prompt_inputs: dict) -> tuple[LLMExtraction | None, list[LLMCall]]:
    """Run candidate refinement using manager feedback. Returns (result or None, list of LLMCall)."""
    messages = REFINE_PROMPT.format_messages(**prompt_inputs)
    return _invoke_structured(messages)
