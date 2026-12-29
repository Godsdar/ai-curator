"""Names of events. A topic is also the name of its queue."""

PROCESS_MATERIAL = "materials.process"
CREATE_DEAL = "crm.create_deal"
SEND_NOTIFICATION = "notifications.send"

# The scheduler creates a queue for each of them, the worker handles each of them.
ALL = (PROCESS_MATERIAL, CREATE_DEAL, SEND_NOTIFICATION)
