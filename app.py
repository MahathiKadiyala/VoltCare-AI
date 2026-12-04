import os
import logging
import uuid

from dotenv import load_dotenv
from langgraph.errors import GraphRecursionError
from langgraph.types import Command

load_dotenv()
if os.getenv("GROQ_API_KEY"):
    print("Groq key loaded.")
else:
    print("Groq key is missing.")

from graph import graph
from team import team_graph


logging.basicConfig(
    filename="team.log",
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logging.info("VoltCare AI team workflow started.")


print("\n===== VOLTCARE AI =====")
print("Automotive and EV Service Management\n")

while True:

    message = input("\nCustomer enquiry (type exit to stop): ")

    if message.lower() == "exit":
        print("VoltCare AI stopped.")
        break

    # Create a unique ID for this request
    config = {
        "configurable": {
            "thread_id": str(uuid.uuid4())
        },
        "recursion_limit": 15
    }

    try:

        # Start the workflow
        result = team_graph.invoke(
            {"message": message},
            config=config
        )

        # Check whether owner approval is required
        if "__interrupt__" in result:

            approval_data = result["__interrupt__"][0].value

            print("\n===== OWNER APPROVAL REQUIRED =====")
            print("Customer:", approval_data["request"]["customer_name"])
            print("Vehicle:", approval_data["request"]["vehicle_model"])
            print("Service:", approval_data["request"]["service_type"])
            print("Estimated Cost:", approval_data["request"]["estimated_cost"])
            print("Preferred Date:", approval_data["request"]["preferred_date"])

            answer = input("\nApprove this request? (yes/no): ")
            decision_text = "approved" if answer.strip().lower() in ("yes", "y") else "rejected"
            logging.info("Owner %s service request.", decision_text)

            # Resume the workflow
            result = team_graph.invoke(
                Command(resume=answer),
                config=config
            )

        print("\n===== VOLTCARE AI RESPONSE =====")
        print(result.get("reply", "Workflow completed."))
        logging.info("Workflow completed.")

    except GraphRecursionError:
        message_text = "Workflow stopped: recursion limit reached."
        print("\nError:", message_text)
        logging.error(message_text)
    except Exception as e:
        print("\nError:", e)
        logging.error("Workflow error (%s).", type(e).__name__)