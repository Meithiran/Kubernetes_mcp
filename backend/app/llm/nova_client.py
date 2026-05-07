"""
AWS Bedrock LLM Client
Replaces Nova Pro HTTP API with AWS Bedrock invoke_model.
Supports Nova, Claude, and Mistral model families.

"""

import json
import logging
import os
import re
from functools import lru_cache
from typing import Any, AsyncGenerator, Dict, List, Optional
from app.core.config import settings
from app.mcp.registry import tool_registry, ToolExecutionResult

logger = logging.getLogger(__name__)

_DEFAULT_REGION = "eu-central-1"
_DEFAULT_MODEL  = "eu.amazon.nova-pro-v1:0"


# ─── Bedrock Client Factory ────────────────────────────────────────────────

@lru_cache(maxsize=16)
def _build_client(access_key_id: str, secret_access_key: str, region: str):
    """Cached boto3 Bedrock runtime client per (key_id, region)."""
    import boto3
    client = boto3.client(
        "bedrock-runtime",
        region_name=region,
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
    )
    logger.info("Bedrock client: key=%s*** region=%s", access_key_id[:8], region)
    return client


def _get_client():
    """
    Resolve Bedrock client from environment variables.
    Falls back to boto3 default chain (IAM role / ~/.aws) if creds not set.
    """
    import boto3
    region = getattr(settings, "BEDROCK_REGION", _DEFAULT_REGION)
    akid   = getattr(settings, "AWS_ACCESS_KEY_ID", "")
    skey   = getattr(settings, "AWS_SECRET_ACCESS_KEY", "")


    if akid and skey:
        return _build_client(akid, skey, region)

    logger.info("Bedrock: using boto3 default credential chain (region=%s)", region)
    return boto3.client("bedrock-runtime", region_name=region)

    
    

# ─── Request / Response Formatting ────────────────────────────────────────

def _build_body(model_id: str, messages: List[Dict], max_tokens: int, temperature: float) -> str:
    """Build model-specific JSON request body."""
    mid = model_id.lower()

    if "amazon.nova" in mid:
        nova_msgs = []
        for m in messages:
            content = m["content"]
            if isinstance(content, str):
                content = [{"text": content}]
            nova_msgs.append({"role": m["role"], "content": content})
        return json.dumps({
            "messages": nova_msgs,
            "inferenceConfig": {"maxTokens": max_tokens, "temperature": temperature},
        })

    if "anthropic" in mid:
        return json.dumps({
            "anthropic_version": "bedrock-2023-05-31",
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": messages,
        })

    if "mistral" in mid or "devstral" in mid:
        return json.dumps({
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        })

    # Generic fallback
    return json.dumps({"messages": messages, "max_tokens": max_tokens, "temperature": temperature})


def _parse_response(model_id: str, result: dict) -> str:
    """Extract text from model-specific response structure."""
    mid = model_id.lower()
    try:
        if "amazon.nova" in mid:
            return result["output"]["message"]["content"][0]["text"].strip()
        if "anthropic" in mid:
            return result["content"][0]["text"].strip()
        if "mistral" in mid or "devstral" in mid:
            return result["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, TypeError):
        pass

    # Fallback: try all common shapes
    for path in [
        lambda r: r["output"]["message"]["content"][0]["text"],
        lambda r: r["content"][0]["text"],
        lambda r: r["choices"][0]["message"]["content"],
    ]:
        try:
            return path(result).strip()
        except Exception:
            continue
    return str(result)


# ─── Response Models ───────────────────────────────────────────────────────

class LLMResponse:
    def __init__(self, content: str, tool_calls: List[Dict] = None, usage: Dict = None):
        self.content    = content
        self.tool_calls = tool_calls or []
        self.usage      = usage or {}

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)


class AgentResponse:
    def __init__(self, content: str, tool_results: List[ToolExecutionResult],
                 iterations: int, usage: Dict):
        self.content      = content
        self.tool_results = tool_results
        self.iterations   = iterations
        self.usage        = usage

    @property
    def tools_used(self) -> List[str]:
        return [r.tool_name for r in self.tool_results]

    @property
    def had_tool_errors(self) -> bool:
        return any(not r.success for r in self.tool_results)


# ─── Main Client ──────────────────────────────────────────────────────────

class BedrockLLMClient:
    """
    AWS Bedrock client with agentic tool-calling loop.
    Drop-in replacement for the original NovaProClient —
    same .chat() and .stream_chat() interface, same singleton name.
    """

    SYSTEM_PROMPT = (
        "You are an AI assistant that manages Kubernetes infrastructure. "
        "When a user asks about pods, deployments, logs, or scaling, "
        "use the appropriate tool by responding with exactly:\n"
        "TOOL_CALL: {\"tool\": \"<name>\", \"args\": {<json args>}}\n\n"
        "Available tools:\n"
        "  k8s_pod_status       - check running pods\n"
        "  k8s_deploy           - deploy or update an app\n"
        "  k8s_fetch_logs       - get pod logs\n"
        "  k8s_scale            - scale replicas\n"
        "  k8s_list_deployments - list all deployments\n\n"
        "After receiving a tool result, summarize it clearly for the user. "
        "Never show raw JSON to the user."
    )

    def __init__(self):
        self.model_id    = getattr(settings, "BEDROCK_MODEL", _DEFAULT_MODEL)
        self.max_tokens  = int(getattr(settings, "BEDROCK_MAX_TOKENS", "2000") or "2000")
        self.temperature = float(getattr(settings, "BEDROCK_TEMPERATURE", "0.2") or "0.2")
        self._client     = None

    def _boto_client(self):
        if self._client is None:
            self._client = _get_client()
        return self._client

    # ── Core invoke (sync — runs in thread pool) ──────────────────────────

    def _invoke(self, messages: List[Dict]) -> LLMResponse:
        body = _build_body(self.model_id, messages, self.max_tokens, self.temperature)
        try:
            resp   = self._boto_client().invoke_model(
                modelId=self.model_id,
                contentType="application/json",
                accept="application/json",
                body=body,
            )
        except Exception as exc:
            raise RuntimeError(f"Bedrock invoke_model failed: {exc}") from exc

        raw    = json.loads(resp["body"].read())
        text   = _parse_response(self.model_id, raw)
        usage  = raw.get("usage", {})
        inp    = usage.get("inputTokens")  or usage.get("prompt_tokens",     "?")
        out    = usage.get("outputTokens") or usage.get("completion_tokens",  "?")
        logger.info("Bedrock %s in=%s out=%s chars=%d", self.model_id, inp, out, len(text))

        return LLMResponse(
            content=text,
            tool_calls=self._extract_tool_calls(text),
            usage={"input_tokens": inp, "output_tokens": out},
        )

    # ── Tool call parsing ─────────────────────────────────────────────────

    def _extract_tool_calls(self, text: str) -> List[Dict]:
        calls   = []
        pattern = r"TOOL_CALL:\s*(\{.*?\})"
        for i, m in enumerate(re.findall(pattern, text, re.DOTALL)):
            try:
                p = json.loads(m)
                calls.append({"id": f"tc_{i}", "name": p["tool"], "arguments": p.get("args", {})})
            except Exception as e:
                logger.warning("tool_call parse error: %s | %s", m, e)
        return calls

    def _strip_tool_calls(self, text: str) -> str:
        return re.sub(r"TOOL_CALL:\s*\{.*?\}\n?", "", text, flags=re.DOTALL).strip()

    # ── Agentic chat loop ─────────────────────────────────────────────────

    async def chat(
        self,
        messages: List[Dict],
        session_id: Optional[str] = None,
        include_tools: bool = True,
    ) -> AgentResponse:
        import asyncio

        tool_results: List[ToolExecutionResult] = []
        conversation = list(messages)
        max_iter = 5

        # Prepend system context (Nova needs user/assistant alternation)
        if not conversation or conversation[0].get("role") != "system":
            conversation.insert(0, {"role": "user",      "content": self.SYSTEM_PROMPT})
            conversation.insert(1, {"role": "assistant", "content": "Ready to help with your Kubernetes cluster."})

        loop = asyncio.get_event_loop()

        for iteration in range(1, max_iter + 1):
            llm_resp = await loop.run_in_executor(None, self._invoke, conversation)

            # No tool call → final answer
            if not llm_resp.has_tool_calls:
                return AgentResponse(
                    content=self._strip_tool_calls(llm_resp.content),
                    tool_results=tool_results,
                    iterations=iteration,
                    usage=llm_resp.usage,
                )

            # Append assistant turn
            conversation.append({"role": "assistant", "content": llm_resp.content})

            # Execute tools and inject results
            for tc in llm_resp.tool_calls:
                logger.info("Calling tool: %s args=%s", tc["name"], tc["arguments"])
                result = await tool_registry.execute_tool(tc["name"], tc["arguments"])
                tool_results.append(result)

                payload = result.result if result.success else {"error": result.error}
                conversation.append({
                    "role": "user",
                    "content": (
                        f"Tool '{tc['name']}' returned:\n"
                        f"{json.dumps(payload, indent=2)}\n"
                        f"Summarize this result for the user in plain English."
                    ),
                })
                logger.info("Tool '%s': success=%s time=%.0fms",
                            tc["name"], result.success, result.execution_time_ms)

        logger.warning("Max tool iterations (%d) reached for session %s", max_iter, session_id)
        return AgentResponse(
            content="I processed your request across multiple steps. Here is what I found.",
            tool_results=tool_results,
            iterations=max_iter,
            usage={},
        )

    # ── Streaming ─────────────────────────────────────────────────────────

    async def stream_chat(self, messages: List[Dict]) -> AsyncGenerator[str, None]:
        import asyncio, concurrent.futures

        conversation = list(messages)
        if not conversation or conversation[0].get("role") != "system":
            conversation.insert(0, {"role": "user",      "content": self.SYSTEM_PROMPT})
            conversation.insert(1, {"role": "assistant", "content": "Ready."})

        body   = _build_body(self.model_id, conversation, self.max_tokens, self.temperature)
        client = self._boto_client()

        def _stream():
            try:
                resp = client.invoke_model_with_response_stream(
                    modelId=self.model_id,
                    contentType="application/json",
                    accept="application/json",
                    body=body,
                )
                for event in resp["body"]:
                    chunk = event.get("chunk", {})
                    if chunk:
                        data  = json.loads(chunk.get("bytes", b"{}"))
                        delta = data.get("contentBlockDelta", {}).get("delta", {})
                        text  = delta.get("text", "")
                        if text:
                            yield text
            except Exception as exc:
                logger.warning("Streaming not supported, falling back: %s", exc)
                result = self._invoke(conversation)
                yield result.content

        loop = asyncio.get_event_loop()
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            gen = _stream()
            while True:
                try:
                    chunk = await loop.run_in_executor(pool, next, gen)
                    yield chunk
                except StopIteration:
                    break


# ─── Singleton — same name, zero import changes needed ────────────────────
nova_client = BedrockLLMClient()    