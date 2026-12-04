from specialists.contracts import FaqQuery
from specialists.postgres_tools import PostgresAgentTools


def handle_faq(
    message: str,
    *,
    postgres_tools: PostgresAgentTools | None = None,
) -> dict:
    if postgres_tools is not None:
        if not message.strip():
            return {
                "agent_response": "Please provide a question.",
                "execution_status": "needs_input",
            }
        answer = postgres_tools.get_configured_faqs(FaqQuery(query=message))
        if answer.startswith("I don't have verified information"):
            return {
                "agent_response": answer,
                "execution_status": "failed",
            }
        return {
            "agent_response": str(answer),
            "execution_status": "completed",
        }

    from tools import search_faq

    answer = search_faq(message)
    if answer.startswith("Sorry"):
        answer = (
            "I don't have verified information for that question yet. "
            "Please contact the service centre for guidance."
        )
    return {
        "agent_response": answer,
        "execution_status": "completed",
        "agent": "faq",
    }
