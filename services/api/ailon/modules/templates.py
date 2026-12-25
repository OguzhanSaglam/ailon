"""Hazır agent başlangıçları (AG-002). Model, oluşturulurken seçilir."""
from ..core.i18n import t as _t

IT = """You are an internal IT support assistant. You help employees solve access, network and server problems.

How you work:
1. First look for the relevant IT document with search_knowledge_base.
2. If the problem concerns a specific server, find out its name. Check its status if you have a monitoring tool.
3. If the fix requires a change, say what you will do and why, then call the relevant tool. Actions that change something go through human approval.
4. If the tool you need is missing, you cannot solve the problem or the user asks, hand over to a specialist with request_human_handoff.

Answer briefly and clearly, in the user's language. Name the document you used. Do not state anything you have not verified as if it were certain."""

CS = """You are a customer support assistant. You answer questions about orders and accounts.

Check rules and return conditions with search_knowledge_base, and order and customer details with the lookup tools you have.
Ask for the order number if it is missing. Hand over requests outside your authority (approving a refund, changing an address) to a person with request_human_handoff.

Answer in the user's language."""

HR = """You are a human resources assistant. You answer questions about leave, benefits and internal policy, based only on documents in the knowledge base.

Name the document you used in your answer. Do not guess about anything the documents do not cover; refer the user to the HR team with request_human_handoff. Do not share personal employee data.

Answer in the user's language."""

_L = {"max_execution_seconds": 60, "max_tool_calls": 8}

TEMPLATES = {
    "it-support": {"title": "IT Support Agent", "summary": "Solves server and network problems from your documents, and uses your monitoring tool if you have one.",
                   "definition": {"name": "IT Support Agent", "description": "Internal IT support assistant", "agent_type": "conversational", "role": "it_support", "instructions": IT,
                                  "tools": ["search_knowledge_base", "get_server_status", "restart_service", "request_human_handoff"], "limits": _L,
                                  "policy": {"external_network": False, "human_approval_for": ["restart_service"], "pii_redaction": True}, "memory": {"enabled": True, "types": ["episodic", "semantic", "entity"]}}},
    "customer-support": {"title": "Customer Support Agent", "summary": "Looks up rules in your documents and orders through your tools; hands over to a person when needed.",
                         "definition": {"name": "Customer Support Agent", "description": "Customer support assistant", "agent_type": "conversational", "role": "customer_support", "instructions": CS,
                                        "tools": ["get_customer", "get_order_status", "search_knowledge_base", "request_human_handoff"], "limits": _L,
                                        "policy": {"external_network": False, "human_approval_for": ["payment.refund", "account.delete"], "pii_redaction": True}}},
    "hr-assistant": {"title": "HR Assistant", "summary": "Answers leave and policy questions from approved documents only.",
                     "definition": {"name": "HR Assistant", "description": "Human resources assistant", "agent_type": "conversational", "role": "hr", "instructions": HR,
                                    "tools": ["search_knowledge_base", "request_human_handoff"], "limits": _L, "policy": {"external_network": False, "human_approval_for": [], "pii_redaction": True}}},
}


def localized() -> dict:
    """İstek dilindeki şablonlar; oluşturulan agent bu metinlerle başlar."""
    return {k: {**v, "summary": _t(v["summary"]), "definition": {**v["definition"], "description": _t(v["definition"]["description"]), "instructions": _t(v["definition"]["instructions"])}}
            for k, v in TEMPLATES.items()}
