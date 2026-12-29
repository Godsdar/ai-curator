"""Names of events. A topic is also the name of its queue."""

PROCESS_MATERIAL = "materials.process"
REVIEW_HOMEWORK = "homework.review"
CREATE_DEAL = "crm.create_deal"
SEND_NOTIFICATION = "notifications.send"

# The scheduler creates a queue for each of them, the worker handles each of them.
ALL = (PROCESS_MATERIAL, REVIEW_HOMEWORK, CREATE_DEAL, SEND_NOTIFICATION)
