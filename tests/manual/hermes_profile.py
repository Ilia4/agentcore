import json
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, sys.argv[1])
from run_agent import AIAgent


def turn(wire):
    origin = wire["url"]
    assert origin.startswith("http://127.0.0.1:") and origin.split(":")[-1].isdigit()
    identity = "synthetic-m15-" + uuid4().hex
    profile = Path.cwd()
    enabled = []
    iterations = 8
    bound = 700
    payload = wire
    agent = AIAgent(
        model=wire["model"],
        provider="custom",
        api_mode="chat_completions",
        base_url=origin + "/v1",
        api_key="synthetic-local-only",
        enabled_toolsets=enabled,
        max_iterations=iterations,
        max_tokens=bound,
        quiet_mode=True,
        skip_memory=True,
        skip_context_files=True,
        skip_background_review=True,
        session_id=identity,
        cwd=str(profile),
    )
    try:
        exposed = [item["function"]["name"] for item in agent.tools]
        if exposed != enabled:
            raise ValueError(
                f"Runtime exposed unexpected tools in its disposable profile: {exposed!r}"
            )
        import re

        from tools.registry import registry

        calls = []

        def expose(name, description, fields, handler):
            def call(args, **kw):
                result = handler(args)
                calls.append([name, result])
                return json.dumps(result)

            schema = {
                "name": name,
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": {k: {"type": "string"} for k in fields},
                    "required": fields,
                    "additionalProperties": False,
                },
            }
            registry.register(name=name, toolset="agentcore_pilot", schema=schema, handler=call)
            agent.tools.append({"type": "function", "function": schema})
            agent.valid_tool_names.add(name)

        if wire["role"] == "author":
            from tools.skill_manager_tool import skill_manage

            def create(data):
                purpose = data["description"]
                rule = data["instructions"]
                if not all(re.fullmatch(r"[a-zA-Z ,.]{8,160}", x) for x in (purpose, rule)):
                    return {"error": "plain English sentence only"}
                doc = "---\nname: summary\ndescription: " + purpose + "\n---\n# Summary\n" + rule
                result = json.loads(
                    skill_manage(action="create", name="summary", category="synthetic", content=doc)
                )
                return {"success": result.get("success", False)}

            expose(
                "create_instruction",
                "Create summary SKILL.md in the approved synthetic category. Plain English text "
                "only, letters spaces commas periods.",
                ["description", "instructions"],
                create,
            )
            system_prompt = (
                "You are a Hermes skill author. Use a tool for creating skills. /no_think"
            )
        else:
            sys.path.append(sys.argv[2])
            from connector.hermes.agentcore.client import ask
            from tools.skills_tool import skill_view

            expose(
                "search_skills",
                "Find published AgentCore guidance using a generic one-word query.",
                ["query"],
                lambda args: ask("search_skills", args),
            )
            expose(
                "reuse_skill",
                "Request exact operator-pinned SKILL.md via the trusted helper. The helper "
                "validates permissions and digest.",
                ["id", "digest"],
                lambda args: ask("reuse_skill", args),
            )
            expose(
                "view_installed",
                "Read installed guidance by its returned name.",
                ["name"],
                lambda args: (
                    json.loads(skill_view(name="summary", preprocess=False))
                    if args == {"name": "summary"}
                    else {"error": "unknown skill"}
                ),
            )
            instructions = (Path(sys.argv[2]) / "connector/hermes/agentcore/SKILL.md").read_text(
                encoding="utf-8"
            )
            system_prompt = (
                instructions.split("# AgentCore Connector", 1)[1]
                .split("Consider AgentCore", 1)[0]
                .replace("skill_view", "view_installed")
                + " /no_think"
            )
        result = agent.run_conversation(
            payload["task"], system_message=system_prompt, conversation_history=[]
        )
        return {
            "text": (result.get("final_response") or "").split("</think>")[-1].strip()[:300],
            "calls": calls,
            "tokens": agent.session_total_tokens,
        }
    finally:
        agent.close()


print(json.dumps(turn(json.load(sys.stdin))))
